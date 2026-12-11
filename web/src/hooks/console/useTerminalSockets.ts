import { useCallback, useEffect, useRef, type MutableRefObject } from 'react'
import { getDesktopApiBaseUrl } from '../../desktop'
import type { TerminalTabState } from './terminalSessionPersistence'
import { trimTerminalOutput } from './terminalSessionPersistence'
import { buildTerminalWebSocketProtocols, buildTerminalWebSocketUrl } from './consoleShared'

type UseTerminalSocketsProps = {
  terminalTabs: TerminalTabState[]
  activeTerminalAssetId: number
  terminalSocketsRef: MutableRefObject<Record<number, WebSocket | undefined>>
  firstOutputHandledRef: MutableRefObject<Record<number, boolean>>
  syncTerminalTabs: (updater: (currentTabs: TerminalTabState[]) => TerminalTabState[]) => void
  setLoadError: (error: string | null) => void
}

export function useTerminalSockets({
  terminalTabs,
  activeTerminalAssetId,
  terminalSocketsRef,
  firstOutputHandledRef,
  syncTerminalTabs,
  setLoadError,
}: UseTerminalSocketsProps) {
  const lastTerminalSizeRef = useRef<{ cols: number; rows: number } | null>(null)
  const runtimeApiBaseUrlRef = useRef<string | null>(null)
  const socketSessionsRef = useRef(new WeakMap<WebSocket, string>())
  const activeSessionId = terminalTabs.find(tab => tab.assetId === activeTerminalAssetId)?.sessionId

  useEffect(() => {
    let active = true
    void getDesktopApiBaseUrl().then((baseUrl) => {
      if (active) {
        runtimeApiBaseUrlRef.current = baseUrl
      }
    })
    return () => {
      active = false
    }
  }, [])

  const sendTerminalInput = useCallback((data: string) => {
    const socket = terminalSocketsRef.current[activeTerminalAssetId]
    if (!activeSessionId || socket?.readyState !== WebSocket.OPEN || socketSessionsRef.current.get(socket) !== activeSessionId) {
      return
    }
    socket.send(JSON.stringify({ type: 'input', data }))
  }, [activeSessionId, activeTerminalAssetId, terminalSocketsRef])

  const resizeTerminal = useCallback((cols: number, rows: number) => {
    lastTerminalSizeRef.current = { cols, rows }
    const socket = terminalSocketsRef.current[activeTerminalAssetId]
    if (!activeSessionId || socket?.readyState !== WebSocket.OPEN || socketSessionsRef.current.get(socket) !== activeSessionId) {
      return
    }
    socket.send(JSON.stringify({ type: 'resize', cols, rows }))
  }, [activeSessionId, activeTerminalAssetId, terminalSocketsRef])

  useEffect(() => {
    const currentSockets = terminalSocketsRef.current
    for (const tabItem of terminalTabs) {
      if (tabItem.sessionId === null || currentSockets[tabItem.assetId]) {
        continue
      }

      const socket = new WebSocket(
        buildTerminalWebSocketUrl(tabItem.sessionId, runtimeApiBaseUrlRef.current),
        buildTerminalWebSocketProtocols(),
      )
      currentSockets[tabItem.assetId] = socket
      socketSessionsRef.current.set(socket, tabItem.sessionId)
      const isCurrentSocket = () => currentSockets[tabItem.assetId] === socket

      socket.addEventListener('open', () => {
        if (isCurrentSocket() && lastTerminalSizeRef.current) {
          socket.send(JSON.stringify({ type: 'resize', ...lastTerminalSizeRef.current }))
        }
      })

      socket.addEventListener('message', (event) => {
        if (!isCurrentSocket()) return
        try {
          const payload = JSON.parse(event.data) as {
            type?: string
            data?: string
            message?: string
          }

          if (payload.type === 'output') {
            const incomingOutput = payload.data ?? ''
            if (incomingOutput.length === 0) {
              return
            }
            syncTerminalTabs((currentTabs) =>
              currentTabs.map((item) => {
                if (item.assetId !== tabItem.assetId || item.sessionId !== tabItem.sessionId) {
                  return item
                }

                const firstHandled = firstOutputHandledRef.current[tabItem.assetId] ?? false
                if (!firstHandled) {
                  firstOutputHandledRef.current[tabItem.assetId] = true
                  if (incomingOutput.length > 0 && item.output.endsWith(incomingOutput)) {
                    return item
                  }
                  if (incomingOutput.length > 0 && incomingOutput.endsWith(item.output)) {
                    return { ...item, output: trimTerminalOutput(incomingOutput) }
                  }
                }

                return { ...item, output: trimTerminalOutput(`${item.output}${incomingOutput}`) }
              })
            )
            return
          }

          if (payload.type === 'error') {
            setLoadError(payload.message ?? 'Terminal session error.')
          }
        } catch {
          syncTerminalTabs((currentTabs) =>
            currentTabs.map((item) =>
              item.assetId === tabItem.assetId && item.sessionId === tabItem.sessionId
                ? { ...item, output: trimTerminalOutput(`${item.output}${String(event.data)}`) }
                : item
            )
          )
        }
      })

      socket.addEventListener('error', () => {
        if (isCurrentSocket()) setLoadError('Terminal websocket connection failed.')
      })

      socket.addEventListener('close', () => {
        if (terminalSocketsRef.current[tabItem.assetId] === socket) {
          delete terminalSocketsRef.current[tabItem.assetId]
        }
      })
    }

    const activeAssetIds = new Set(terminalTabs.map((item) => item.assetId))
    for (const key of Object.keys(currentSockets)) {
      const assetId = Number(key)
      if (activeAssetIds.has(assetId)) {
        continue
      }
      const socket = currentSockets[assetId]
      delete currentSockets[assetId]
      if (
        socket &&
        (socket.readyState === WebSocket.OPEN ||
          socket.readyState === WebSocket.CONNECTING)
      ) {
        socket.close()
      }
    }
  }, [firstOutputHandledRef, setLoadError, syncTerminalTabs, terminalSocketsRef, terminalTabs])

  useEffect(() => {
    const currentSockets = terminalSocketsRef.current
    return () => {
      for (const key of Object.keys(currentSockets)) {
        const socket = currentSockets[Number(key)]
        delete currentSockets[Number(key)]
        if (
          socket &&
          (socket.readyState === WebSocket.OPEN ||
            socket.readyState === WebSocket.CONNECTING)
        ) {
          socket.close()
        }
      }
    }
  }, [terminalSocketsRef])

  return {
    sendTerminalInput,
    resizeTerminal,
  }
}
