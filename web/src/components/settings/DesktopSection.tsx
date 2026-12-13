import { useEffect, useState } from 'react'
import { desktopCommand, isDesktop } from '../../desktop'
import { useAppearance } from '../../hooks/useAppearance'
import en from '../../i18n/locales/desktop.en.json'
import zh from '../../i18n/locales/desktop.zh.json'

export function DesktopSection() {
  const { language } = useAppearance()
  const text = language === 'zh-CN' ? zh : en
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [update, setUpdate] = useState<{ available: boolean; version?: string } | null>(null)
  const [progress, setProgress] = useState(0)
  const [diagnostics, setDiagnostics] = useState<unknown>(null)
  useEffect(() => {
    if (!isDesktop()) return
    let active = true
    let stop: (() => void) | undefined
    void import('@tauri-apps/api/event')
      .then(async ({ listen }) => {
        const unlisten = await listen<{ downloaded: number; total?: number }>(
          'desktop-update-progress',
          (event) => {
            if (active && event.payload.total)
              setProgress(Math.min(100, Math.round((event.payload.downloaded / event.payload.total) * 100)))
          },
        )
        if (active) stop = unlisten
        else unlisten()
      })
      .catch(() => {
        if (active) setMessage(text.eventError)
      })
    return () => {
      active = false
      stop?.()
    }
  }, [text.eventError])
  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setMessage('')
    try {
      await action()
    } catch (error) {
      setMessage(String(error))
    } finally {
      setBusy(false)
    }
  }
  if (!isDesktop()) return null
  return (
    <section className="space-y-3 border-t border-ops-border/30 pt-4" aria-label={text.title}>
      <h4 className="font-semibold">{text.title}</h4>
      <div className="flex flex-wrap gap-2">
        <button className="button" disabled={busy} onClick={() => void run(async () => {
          setDiagnostics(await desktopCommand('desktop_diagnostics'))
        })}>{text.view}</button>
        <button
          className="button"
          disabled={busy}
          onClick={() => {
            if (window.confirm(text.restartConfirm))
              void run(async () => {
                await desktopCommand('restart_backend')
                window.location.reload()
              })
          }}
        >
          {text.retry}
        </button>
        <button
          className="button"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const data = await desktopCommand('desktop_diagnostics')
              const url = URL.createObjectURL(
                new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
              )
              const link = document.createElement('a')
              link.href = url
              link.download = 'ops-agent-diagnostics.json'
              link.click()
              setTimeout(() => URL.revokeObjectURL(url), 1000)
            })
          }
        >
          {text.export}
        </button>
        <button
          className="button"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setUpdate(null)
              const result = await desktopCommand<{ available: boolean; version?: string }>('check_update')
              setUpdate(result)
              setMessage(result.available ? text.available : text.latest)
            })
          }
        >
          {text.check}
        </button>
        {update?.available ? (
          <button
            className="button button-primary"
            disabled={busy}
            onClick={() => {
              if (window.confirm(text.confirm))
                void run(async () => {
                  setProgress(0)
                  try {
                    await desktopCommand('install_update')
                  } finally {
                    setUpdate(null)
                    setProgress(0)
                  }
                })
            }}
          >
            {text.install} {update.version}
          </button>
        ) : null}
      </div>
      {busy ? (
        <p role="status">
          {text.working} {progress ? `${progress}%` : ''}
        </p>
      ) : null}
      {message ? (
        <p role="status" className="break-words text-ops-muted">
          {message}
        </p>
      ) : null}
      {diagnostics ? <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all text-xs text-ops-muted">{JSON.stringify(diagnostics, null, 2)}</pre> : null}
    </section>
  )
}
