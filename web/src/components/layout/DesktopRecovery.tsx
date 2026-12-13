import { useEffect, useState } from 'react'
import { isDesktop } from '../../desktop'
import { useAppearance } from '../../hooks/useAppearance'
import { DesktopSection } from '../settings/DesktopSection'
import en from '../../i18n/locales/desktop.en.json'
import zh from '../../i18n/locales/desktop.zh.json'

export function DesktopRecovery() {
  const { language } = useAppearance()
  const text = language === 'zh-CN' ? zh : en
  const [changed, setChanged] = useState(false)
  useEffect(() => {
    if (!isDesktop()) return
    let active = true
    let stop: (() => void) | undefined
    void import('@tauri-apps/api/event')
      .then(async ({ listen }) => {
        const unlisten = await listen('desktop-backend-changed', () => {
          if (active) setChanged(true)
        })
        if (active) stop = unlisten
        else unlisten()
      })
      .catch(() => {
        if (active) setChanged(true)
      })
    return () => {
      active = false
      stop?.()
    }
  }, [])
  if (!changed) return null
  return (
    <aside role="alert" className="border-b border-ops-border bg-ops-panel p-3 text-xs">
      <p>{text.recovered}</p>
      <DesktopSection />
    </aside>
  )
}
