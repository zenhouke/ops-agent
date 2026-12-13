type TauriCoreModule = {
  invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown>
}

type DesktopBackendConfig = {
  baseUrl: string
  accessToken: string
}

let backendConfig: DesktopBackendConfig | null = null
export const isDesktop = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window

export async function desktopCommand<T>(command: string): Promise<T> {
  const core = (await import('@tauri-apps/api/core')) as TauriCoreModule
  return (await core.invoke(command)) as T
}

export function getDesktopApiAccessToken(): string {
  return backendConfig?.accessToken ?? ''
}

export async function getDesktopApiBaseUrl(): Promise<string | null> {
  const isTauri = isDesktop()
  if (!isTauri) {
    return null
  }
  try {
    if (backendConfig) {
      return backendConfig.baseUrl
    }
    const tauriCore = (await import('@tauri-apps/api/core')) as TauriCoreModule
    const value = await tauriCore.invoke('backend_config')
    if (!value || typeof value !== 'object') {
      throw new Error('The desktop backend returned an invalid connection configuration.')
    }
    const candidate = value as Partial<DesktopBackendConfig>
    if (typeof candidate.baseUrl !== 'string' || typeof candidate.accessToken !== 'string') {
      throw new Error('The desktop backend returned an invalid connection configuration.')
    }
    backendConfig = { baseUrl: candidate.baseUrl, accessToken: candidate.accessToken }
    return backendConfig.baseUrl
  } catch (error) {
    if (error instanceof Error) throw error
    const failure = new Error(typeof error === 'string' ? error : 'The desktop backend is unavailable.')
    Object.defineProperty(failure, 'cause', { value: error })
    throw failure
  }
}
