import { useEffect, useRef, useState } from 'react'
import { getAlerts, markAlertRead } from '../api'
import { requestEventStream } from '../api/client'
import type { Alert } from '../types/alerts'

type AlertStreamEvent = Alert & { type: 'new_alert' | 'alert_updated' }
type AlertControlEvent = { type: 'ready' | 'heartbeat' | 'resync' }

function version(alert: Alert): number {
  const value = alert.updatedAt
  const utc = /(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`
  const microseconds = Number((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3, 6))
  return Date.parse(utc) * 1000 + microseconds
}

function mergeAlerts(current: Alert[], incoming: Alert[]): Alert[] {
  const merged = new Map(current.map((alert) => [alert.id, alert]))
  for (const alert of incoming) {
    const previous = merged.get(alert.id)
    if (!previous || version(alert) >= version(previous)) merged.set(alert.id, alert)
  }
  return [...merged.values()].sort((left, right) => right.id - left.id)
}

async function readAlertStream(
  response: Response,
  signal: AbortSignal,
  onEvent: (event: AlertStreamEvent | AlertControlEvent) => void,
) {
  const reader = response.body?.getReader()
  if (!reader) throw new Error('Alert stream is unavailable')
  const decoder = new TextDecoder()
  let buffer = ''
  let idleTimer: ReturnType<typeof setTimeout> | undefined
  let timedOut = false
  const resetIdleTimer = () => {
    clearTimeout(idleTimer)
    idleTimer = setTimeout(() => {
      timedOut = true
      void reader.cancel().catch(() => undefined)
    }, 45000)
  }
  const cancel = () => { void reader.cancel().catch(() => undefined) }
  signal.addEventListener('abort', cancel, { once: true })
  resetIdleTimer()
  try {
    while (!signal.aborted) {
      const { done, value } = await reader.read()
      if (timedOut) throw new Error('Alert stream heartbeat timed out')
      resetIdleTimer()
      buffer += decoder.decode(value, { stream: !done })
      buffer = buffer.replace(/\r\n/g, '\n')
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''
      if (done && buffer) blocks.push(buffer)
      for (const block of blocks) {
        const data = block.split('\n').filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trim()).join('\n')
        if (data) onEvent(JSON.parse(data) as AlertStreamEvent | AlertControlEvent)
      }
      if (done) return
    }
  } finally {
    clearTimeout(idleTimer)
    signal.removeEventListener('abort', cancel)
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

export function useAlerts() {
  const [alerts, setAlerts] = useState<Alert[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [pendingIds, setPendingIds] = useState<number[]>([])
  const pendingRequests = useRef(new Map<number, Promise<void>>())
  const alive = useRef(false)

  useEffect(() => {
    alive.current = true
    let active = true
    const controller = new AbortController()
    let retryTimer: ReturnType<typeof setTimeout> | undefined
    let resolveDelay: (() => void) | undefined
    let refreshing = false
    let refreshAgain = false

    const refresh = async () => {
      if (refreshing) { refreshAgain = true; return }
      refreshing = true
      try {
        const records = await getAlerts(undefined, controller.signal)
        // Versioned merging preserves events and read acknowledgements received during this request.
        if (active) {
          setAlerts((previous) => mergeAlerts(previous, records))
          setError(null)
        }
      } catch (failure) {
        if (active) setError(failure instanceof Error ? failure.message : 'Failed to load alerts')
      } finally {
        refreshing = false
        if (active) setLoading(false)
        if (active && refreshAgain) { refreshAgain = false; void refresh() }
      }
    }

    const connect = async () => {
      let failures = 0
      while (active) {
        try {
          const response = await requestEventStream('/api/alerts/sse', { signal: controller.signal })
          await readAlertStream(response, controller.signal, (event) => {
            if (!active) return
            if (event.type === 'ready' || event.type === 'resync') {
              failures = 0
              void refresh()
            } else if (event.type === 'new_alert' || event.type === 'alert_updated') {
              setAlerts((previous) => mergeAlerts(previous, [event]))
            }
          })
        } catch (failure) {
          if (active) setError(failure instanceof Error ? failure.message : 'Alert stream disconnected')
        }
        if (!active) break
        // Refresh even if a proxy drops the connection before delivering a ready event.
        void refresh()
        const delay = Math.min(1000 * 2 ** Math.min(failures++, 5), 30000)
        await new Promise<void>((resolve) => {
          resolveDelay = resolve
          retryTimer = setTimeout(resolve, delay)
        })
        resolveDelay = undefined
      }
    }

    void refresh()
    void connect()
    return () => {
      active = false
      alive.current = false
      controller.abort()
      clearTimeout(retryTimer)
      resolveDelay?.()
    }
  }, [])

  const markRead = (id: number): Promise<void> => {
    const pending = pendingRequests.current.get(id)
    if (pending) return pending
    setPendingIds((previous) => [...previous, id])
    const request = markAlertRead(id).then((alert) => {
      if (alive.current) {
        setAlerts((previous) => mergeAlerts(previous, [alert]))
        setError(null)
      }
    }).catch((failure: unknown) => {
      if (alive.current) setError(failure instanceof Error ? failure.message : 'Failed to mark alert read')
      throw failure
    }).finally(() => {
      pendingRequests.current.delete(id)
      if (alive.current) setPendingIds((previous) => previous.filter((value) => value !== id))
    })
    pendingRequests.current.set(id, request)
    return request
  }

  const unreadAlerts = alerts.filter((alert) => !alert.isRead)
  return { alerts, unreadAlerts, unreadCount: unreadAlerts.length, loading, error, pendingIds, markRead }
}
