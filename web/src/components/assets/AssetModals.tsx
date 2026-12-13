import { HostKeyConfirmDialog } from '../terminal/HostKeyConfirmDialog'
import { useHostKeyConfirmation } from '../../hooks/console/useHostKeyConfirmation'
import { type FormEvent, forwardRef, useEffect, useImperativeHandle, useState } from 'react'
import { getSerialPorts, testAssetConnection, type AssetPayload, type SerialPort } from '../../api'
import type { Asset, AssetGroup, SSHKey } from '../../types/ops'
import { useAppearance } from '../../hooks/useAppearance'

type ActiveModal = 'add-asset' | 'edit-asset' | 'delete-asset' | null

type ConnectionMode = 'ssh' | 'serial'
type AssetKind = 'linux' | 'network' | 'cisco' | 'huawei' | 'juniper' | 'h3c' | 'serial'

type AddAssetForm = {
  mode: ConnectionMode
  assetKind: AssetKind
  name: string
  host: string
  port: string
  username: string
  authType: string
  credentialSecret: string
  sshKeyId: string
  proxyAssetId: string
  proxyType: 'inherit' | 'none' | 'http_connect' | 'socks5'
  proxyHost: string
  proxyPort: string
  proxyUsername: string
  proxyPassword: string
  serialPort: string
  baudRate: string
  dataBits: string
  parity: string
  stopBits: string
  groupId: string
}

const emptyAddAssetForm: AddAssetForm = {
  mode: 'ssh',
  assetKind: 'linux',
  name: '',
  host: '',
  port: '22',
  username: '',
  authType: 'password',
  credentialSecret: '',
  sshKeyId: '',
  proxyAssetId: '',
  proxyType: 'inherit', proxyHost: '', proxyPort: '', proxyUsername: '', proxyPassword: '',
  serialPort: '',
  baudRate: '9600',
  dataBits: '8',
  parity: 'none',
  stopBits: '1',
  groupId: '',
}

function supportsSshProxyTarget(assetKind: AssetKind): boolean {
  return ['linux', 'network', 'cisco', 'huawei', 'juniper', 'h3c'].includes(assetKind)
}

function isProxyCandidate(asset: Asset, targetAssetId: number | null): boolean {
  return asset.id !== targetAssetId && asset.proxyAssetId === null && asset.assetType === 'linux'
}

function buildConnectionTags(form: AddAssetForm): string[] {
  if (form.mode === 'serial') {
    return [
      'connection:serial',
      `data-bits:${form.dataBits}`,
      `parity:${form.parity}`,
      `stop-bits:${form.stopBits}`,
    ]
  }

  return ['connection:ssh']
}

function buildAssetPayload(form: AddAssetForm, targetAsset: Asset | null): AssetPayload {
  if (form.mode === 'serial') {
    return {
      name: form.name,
      asset_type: 'serial',
      group_id: form.groupId ? Number(form.groupId) : null,
      host: form.serialPort.trim(),
      port: Number(form.baudRate),
      username: '',
      auth_type: '',
      proxy_asset_id: null,
      tags: buildConnectionTags(form),
      vendor: targetAsset?.vendor || '',
      description: targetAsset?.description || '',
    }
  }

  const networkKinds: AssetKind[] = ['network', 'cisco', 'huawei', 'juniper', 'h3c']
  return {
    name: form.name,
    asset_type: form.assetKind,
    group_id: form.groupId ? Number(form.groupId) : null,
    host: form.host.trim(),
    port: Number(form.port),
    username: form.username.trim(),
    auth_type: form.authType,
    ssh_key_id: ['key', 'password_and_key'].includes(form.authType) ? (form.sshKeyId ? Number(form.sshKeyId) : null) : null,
    proxy_asset_id: supportsSshProxyTarget(form.assetKind) && form.proxyAssetId ? Number(form.proxyAssetId) : null,
    proxy_type: form.proxyType,
    proxy_host: form.proxyHost.trim(), proxy_port: form.proxyPort ? Number(form.proxyPort) : 0,
    proxy_username: form.proxyUsername.trim(), proxy_password: form.proxyPassword.trim() || undefined,
    credential_secret: form.credentialSecret.trim() || undefined,
    tags: buildConnectionTags(form),
    vendor: targetAsset?.vendor || (networkKinds.includes(form.assetKind) ? form.assetKind : ''),
    description: targetAsset?.description || '',
  }
}

export interface AssetModalsRef {
  openAddModal: () => void
  openEditModal: (asset: Asset) => void
  openDeleteModal: (asset: Asset) => void
}

interface AssetModalsProps {
  assets: Asset[]
  groups: AssetGroup[]
  sshKeys: SSHKey[]
  onAddAsset: (payload: any) => Promise<void>
  onUpdateAsset: (id: number, payload: any) => Promise<void>
  onDeleteAsset: (id: number) => Promise<void>
}

type AssetFormModalProps = {
  mode: 'add-asset' | 'edit-asset'
  form: AddAssetForm
  assets: Asset[]
  targetAsset: Asset | null
  groups: AssetGroup[]
  sshKeys: SSHKey[]
  serialPorts: SerialPort[]
  error: string | null
  connectionTestResult: string | null
  testingConnection: boolean
  onChange: (field: keyof AddAssetForm, value: string) => void
  onClose: () => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onTestConnection: () => void
}

type DeleteAssetModalProps = {
  asset: Asset
  error: string | null
  onClose: () => void
  onDelete: () => Promise<void>
}

function AssetFormModal({ mode, form, assets, targetAsset, groups, sshKeys, serialPorts, error, connectionTestResult, testingConnection, onChange, onClose, onSubmit, onTestConnection }: AssetFormModalProps) {
  const { t } = useAppearance()
  const isUsedAsProxy = targetAsset ? assets.some((a) => a.proxyAssetId === targetAsset.id) : false
  const proxyCandidates = assets.filter((asset) => isProxyCandidate(asset, targetAsset?.id ?? null))
  const proxySelectorDisabled = !supportsSshProxyTarget(form.assetKind) || isUsedAsProxy
  const hasAdvancedNetwork = Boolean(form.proxyAssetId) || (form.proxyType !== 'inherit' && form.proxyType !== 'none')

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ops-bg/65 p-4 backdrop-blur-md animate-in fade-in duration-200" role="presentation">
      <form className="flex max-h-[90vh] w-[560px] max-w-full flex-col gap-3.5 overflow-y-auto rounded-xl border border-ops-border/45 bg-ops-panel/95 p-5 shadow-2xl backdrop-blur-xl animate-in zoom-in-95 duration-200" role="dialog" aria-modal="true" aria-labelledby="add-asset-title" onSubmit={onSubmit}>
        <div className="flex items-center justify-between border-b border-ops-border/25 pb-2.5">
          <h3 id="add-asset-title" className="text-[15px] font-semibold text-ops-text">
            {mode === 'edit-asset' ? t('assets.updateInfrastructure') : t('assets.newInfrastructure')}
          </h3>
          <button type="button" onClick={onClose} aria-label={t('common.cancel')} className="rounded-md p-1 text-ops-muted transition-colors hover:bg-ops-deep/60 hover:text-ops-text">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
          </button>
        </div>
        <div className="grid grid-cols-2 gap-x-3 gap-y-2.5">
          <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
            {t('assets.connectionMode')}
            <select className="field-control" value={form.mode} onChange={(event) => onChange('mode', event.target.value as ConnectionMode)}>
              <option value="ssh">{t('assets.sshProtocol')}</option>
              <option value="serial">{t('assets.serialConnection')}</option>
            </select>
          </label>
          {form.mode === 'ssh' ? (
            <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
              {t('assets.environment')}
              <select className="field-control" value={form.assetKind} onChange={(event) => onChange('assetKind', event.target.value as AssetKind)}>
                <option value="linux">{t('assets.linuxServer')}</option>
                <option value="cisco">Cisco IOS</option>
                <option value="huawei">Huawei VRP</option>
                <option value="juniper">Juniper JunOS</option>
                <option value="h3c">H3C Comware</option>
                <option value="network">{t('assets.genericNetwork')}</option>
              </select>
            </label>
          ) : (
            <div className="hidden sm:block" />
          )}
          <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
            {t('assets.displayName')}
            <input className="field-control" value={form.name} onChange={(event) => onChange('name', event.target.value)} placeholder={form.mode === 'serial' ? 'serial-dev-01' : 'prod-server-01'} required />
          </label>
          <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
            {t('assets.resourceGroup')}
            <select className="field-control" value={form.groupId} onChange={(event) => onChange('groupId', event.target.value)}>
              <option value="">{t('settings.defaultGroup')}</option>
              {groups.map((group) => (
                <option key={group.id} value={group.id}>{group.name}</option>
              ))}
            </select>
          </label>
          {form.mode === 'ssh' ? (
            <>
              <div className="col-span-2 grid grid-cols-3 gap-3">
                <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted">
                  {t('assets.endpointHost')}
                  <input className="field-control font-mono" value={form.host} onChange={(event) => onChange('host', event.target.value)} placeholder="10.0.0.1" required />
                </label>
                <label className="col-span-1 flex flex-col gap-1 text-[12px] font-medium text-ops-muted">
                  {t('assets.port')}
                  <input className="field-control font-mono" type="number" min="1" max="65535" value={form.port} onChange={(event) => onChange('port', event.target.value)} placeholder="22" required />
                </label>
              </div>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.systemUser')}
                <input className="field-control font-mono" value={form.username} onChange={(event) => onChange('username', event.target.value)} placeholder="root" required />
              </label>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.authStrategy')}
                <select className="field-control" value={form.authType} onChange={(event) => onChange('authType', event.target.value)}>
                  <option value="password">{t('assets.password')}</option>
                  <option value="key">{t('assets.sshKeypair')}</option>
                  <option value="password_and_key">{t('assets.twoFactor')}</option>
                </select>
              </label>
              {['key', 'password_and_key'].includes(form.authType) ? (
                <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                  {t('assets.selectSshKey')}
                  <select className="field-control" value={form.sshKeyId} onChange={(event) => onChange('sshKeyId', event.target.value)} required>
                    <option value="">{t('assets.selectIdentity')}</option>
                    {sshKeys.map((sshKey) => (
                      <option key={sshKey.id} value={sshKey.id}>{sshKey.name}</option>
                    ))}
                  </select>
                </label>
              ) : null}
              <label className={`flex flex-col gap-1 text-[12px] font-medium text-ops-muted ${['key', 'password_and_key'].includes(form.authType) ? 'col-span-2 sm:col-span-1' : 'col-span-2'}`}>
                {t('assets.credentialPassphrase')}
                <input className="field-control font-mono" type="password" value={form.credentialSecret} onChange={(event) => onChange('credentialSecret', event.target.value)} placeholder="••••••••••••" required={mode !== 'edit-asset'} />
              </label>
              <details open={hasAdvancedNetwork} className="col-span-2 rounded-lg border border-ops-border/30 bg-ops-deep/40 px-3 py-2">
                <summary className="cursor-pointer select-none text-[12px] font-medium text-ops-muted hover:text-ops-text">
                  高级网络选项（跳板机 / TCP 代理）
                </summary>
                <div className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-2.5">
                  <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                    SSH 跳板机
                    <select className="field-control" value={form.proxyAssetId} onChange={(event) => onChange('proxyAssetId', event.target.value)} disabled={proxySelectorDisabled}>
                      <option value="">直连</option>
                      {proxyCandidates.map((asset) => (
                        <option key={asset.id} value={asset.id}>{asset.name}</option>
                      ))}
                    </select>
                    {proxySelectorDisabled ? (
                      <span className="text-[13px] font-normal text-ops-muted/75">
                        {isUsedAsProxy
                          ? '该资产已被其他资产用作跳板机，不能再配置跳板机。'
                          : '当前设备类型暂不支持配置 SSH 跳板机。'}
                      </span>
                    ) : null}
                  </label>
                  <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                    TCP 代理
                    <select className="field-control" value={form.proxyType} onChange={(event) => onChange('proxyType', event.target.value as AddAssetForm['proxyType'])}>
                      <option value="inherit">继承资产分组</option>
                      <option value="none">直连</option>
                      <option value="http_connect">HTTP CONNECT</option>
                      <option value="socks5">SOCKS5</option>
                    </select>
                  </label>
                  {form.proxyType === 'http_connect' || form.proxyType === 'socks5' ? (
                    <>
                      <input className="field-control font-mono" placeholder="代理主机" value={form.proxyHost} onChange={(event) => onChange('proxyHost', event.target.value)} required />
                      <input className="field-control font-mono" type="number" min="1" max="65535" placeholder="代理端口" value={form.proxyPort} onChange={(event) => onChange('proxyPort', event.target.value)} required />
                      <input className="field-control font-mono" placeholder="代理用户名（可选）" value={form.proxyUsername} onChange={(event) => onChange('proxyUsername', event.target.value)} />
                      <input className="field-control font-mono" type="password" placeholder="代理密码（可选）" value={form.proxyPassword} onChange={(event) => onChange('proxyPassword', event.target.value)} />
                    </>
                  ) : null}
                </div>
              </details>
            </>
          ) : null}
          {form.mode === 'serial' ? (
            <>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.serialPort')}
                <input className="field-control" list="serial-ports-list" value={form.serialPort} onChange={(event) => onChange('serialPort', event.target.value)} placeholder="COM3 / /dev/ttyUSB0" required />
                <datalist id="serial-ports-list">
                  {serialPorts.map((port) => (
                    <option key={port.device} value={port.device}>
                      {port.description && port.description !== 'n/a' ? `${port.device} (${port.description})` : port.device}
                    </option>
                  ))}
                </datalist>
              </label>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.baudRate')}
                <input className="field-control" type="number" value={form.baudRate} onChange={(event) => onChange('baudRate', event.target.value)} placeholder="9600" required />
              </label>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.dataBits')}
                <select className="field-control" value={form.dataBits} onChange={(event) => onChange('dataBits', event.target.value)}>
                  <option value="5">5</option>
                  <option value="6">6</option>
                  <option value="7">7</option>
                  <option value="8">8</option>
                </select>
              </label>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.parity')}
                <select className="field-control" value={form.parity} onChange={(event) => onChange('parity', event.target.value)}>
                  <option value="none">{t('assets.parityNone')}</option>
                  <option value="odd">{t('assets.parityOdd')}</option>
                  <option value="even">{t('assets.parityEven')}</option>
                </select>
              </label>
              <label className="col-span-2 flex flex-col gap-1 text-[12px] font-medium text-ops-muted sm:col-span-1">
                {t('assets.stopBits')}
                <select className="field-control" value={form.stopBits} onChange={(event) => onChange('stopBits', event.target.value)}>
                  <option value="1">1</option>
                  <option value="1.5">1.5</option>
                  <option value="2">2</option>
                </select>
              </label>
            </>
          ) : null}
        </div>
        {error ? <div className="settings-error rounded-lg border border-ops-danger/20 bg-ops-danger/10 px-3 py-2 text-center">{error}</div> : null}
        {connectionTestResult ? <div className="rounded-lg border border-ops-border/25 bg-ops-deep/40 px-3 py-2 text-center text-[12px] text-ops-muted">{connectionTestResult}</div> : null}
        <div className="flex items-center justify-end gap-2.5 border-t border-ops-border/25 pt-3">
          <button type="button" className="button mr-auto" disabled={testingConnection} onClick={onTestConnection}>{testingConnection ? t('assets.testingConnection') : t('assets.testConnection')}</button>
          <button type="button" className="button px-5" onClick={onClose}>{t('common.cancel')}</button>
          <button type="submit" className="button button-primary px-6 shadow-glow">{t('assets.authorizeAndSave')}</button>
        </div>
      </form>
    </div>
  )
}

function DeleteAssetModal({ asset, error, onClose, onDelete }: DeleteAssetModalProps) {
  const { t } = useAppearance()

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ops-bg/65 p-4 backdrop-blur-md animate-in fade-in duration-200" role="presentation">
      <div className="flex w-[420px] max-w-full flex-col gap-4 rounded-xl border border-ops-border/45 bg-ops-panel/95 p-5 shadow-2xl backdrop-blur-xl animate-in zoom-in-95 duration-200" role="dialog" aria-modal="true">
        <div className="flex items-center gap-3 text-ops-danger">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-ops-danger/10">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" /><line x1="12" y1="9" x2="12" y2="13" /><line x1="12" y1="17" x2="12.01" y2="17" /></svg>
          </div>
          <h3 className="text-[15px] font-semibold">{t('assets.confirmDeletion')}</h3>
        </div>
        <p className="text-[13px] leading-relaxed text-ops-text/85">
          {t('assets.confirmDeleteAsset', { name: asset.name })}
        </p>
        <div className="flex items-center justify-end gap-2.5 pt-1">
          <button type="button" className="button px-5" onClick={onClose}>{t('common.cancel')}</button>
          <button type="button" className="button button-danger px-6" onClick={() => void onDelete()}>
            {t('assets.decommission')}
          </button>
        </div>
        {error ? <p className="settings-error mt-1">{error}</p> : null}
      </div>
    </div>
  )
}

export const AssetModals = forwardRef<AssetModalsRef, AssetModalsProps>(
  ({ assets, groups, sshKeys, onAddAsset, onUpdateAsset, onDeleteAsset }, ref) => {
    const { hostKeyChallenge, answerHostKey, withHostKeyConfirmation } = useHostKeyConfirmation()
    const [activeModal, setActiveModal] = useState<ActiveModal>(null)
    const [targetAsset, setTargetAsset] = useState<Asset | null>(null)
    const [addAssetForm, setAddAssetForm] = useState<AddAssetForm>(emptyAddAssetForm)
    const [addAssetError, setAddAssetError] = useState<string | null>(null)
    const [connectionTestResult, setConnectionTestResult] = useState<string | null>(null)
    const [testingConnection, setTestingConnection] = useState(false)
    const [systemSerialPorts, setSystemSerialPorts] = useState<SerialPort[]>([])

    useEffect(() => {
      if ((activeModal !== 'add-asset' && activeModal !== 'edit-asset') || addAssetForm.mode !== 'serial') {
        return
      }

      const controller = new AbortController()
      getSerialPorts(controller.signal)
        .then(setSystemSerialPorts)
        .catch((error) => {
          if (error instanceof DOMException && error.name === 'AbortError') {
            return
          }
          console.error('Failed to fetch serial ports:', error)
        })

      return () => controller.abort()
    }, [activeModal, addAssetForm.mode])

    const updateAddAssetForm = (field: keyof AddAssetForm, value: string) => {
      setConnectionTestResult(null)
      setAddAssetForm((currentForm) => {
        const nextForm = { ...currentForm, [field]: value }
        if (field === 'mode' && value !== 'ssh') {
          nextForm.proxyAssetId = ''
        }
        if (field === 'assetKind' && !supportsSshProxyTarget(value as AssetKind)) {
          nextForm.proxyAssetId = ''
        }
        return nextForm
      })
    }

    const closeModal = () => {
      setAddAssetForm(emptyAddAssetForm)
      setAddAssetError(null)
      setConnectionTestResult(null)
      setTargetAsset(null)
      setActiveModal(null)
    }

    const openAddModal = () => {
      setActiveModal('add-asset')
    }

    const openEditModal = (asset: Asset) => {
      if (asset.assetType === 'local_terminal' || asset.authType === 'jumpserver') {
        return
      }
      setTargetAsset(asset)
      const mode: ConnectionMode = asset.assetType === 'serial' ? 'serial' : 'ssh'
      const assetKind: AssetKind = ['linux', 'network', 'cisco', 'huawei', 'juniper', 'h3c'].includes(asset.assetType)
        ? (asset.assetType as AssetKind)
        : 'linux'
      const supportsProxy = supportsSshProxyTarget(assetKind)
      const tagValue = (prefix: string, fallback: string) => asset.tags.find((tag) => tag.startsWith(`${prefix}:`))?.split(':')[1] ?? fallback

      setAddAssetForm({
        mode,
        assetKind: mode === 'serial' ? 'serial' : assetKind,
        name: asset.name,
        host: asset.host,
        port: String(asset.port),
        username: asset.username,
        authType: asset.authType || 'password',
        credentialSecret: '',
        sshKeyId: asset.sshKeyId ? String(asset.sshKeyId) : '',
        proxyAssetId: supportsProxy && asset.proxyAssetId ? String(asset.proxyAssetId) : '',
        proxyType: asset.proxyType || 'inherit', proxyHost: asset.proxyHost || '', proxyPort: asset.proxyPort ? String(asset.proxyPort) : '', proxyUsername: asset.proxyUsername || '', proxyPassword: '',
        serialPort: mode === 'serial' ? asset.host : '',
        baudRate: mode === 'serial' ? String(asset.port) : '9600',
        dataBits: tagValue('data-bits', '8'),
        parity: tagValue('parity', 'none'),
        stopBits: tagValue('stop-bits', '1'),
        groupId: asset.groupId ? String(asset.groupId) : '',
      })
      setActiveModal('edit-asset')
    }

    const openDeleteModal = (asset: Asset) => {
      if (asset.authType === 'jumpserver') {
        return
      }
      setTargetAsset(asset)
      setActiveModal('delete-asset')
    }

    useImperativeHandle(ref, () => ({
      openAddModal,
      openEditModal,
      openDeleteModal,
    }))

    const handleAssetSubmit = async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault()
      setAddAssetError(null)
      try {
        const payload = buildAssetPayload(addAssetForm, targetAsset)

        if (activeModal === 'edit-asset' && targetAsset) {
          await onUpdateAsset(targetAsset.id, payload)
        } else {
          await onAddAsset(payload)
        }
        closeModal()
      } catch (error) {
        setAddAssetError(error instanceof Error ? error.message : 'Failed to save infrastructure')
      }
    }

    const handleConnectionTest = async () => {
      setAddAssetError(null)
      setConnectionTestResult(null)
      setTestingConnection(true)
      try {
        const payload = buildAssetPayload(addAssetForm, targetAsset)
        const assetId = targetAsset?.id ?? null
        const result = await withHostKeyConfirmation(assetId, () => testAssetConnection(payload, assetId))
        const details = [result.detected_device_type, result.prompt].filter(Boolean).join(' · ')
        setConnectionTestResult(`${result.success ? '✓' : '✕'} ${result.message}${details ? ` (${details})` : ''}`)
      } catch (error) {
        setConnectionTestResult(`✕ ${error instanceof Error ? error.message : 'Connection test failed'}`)
      } finally {
        setTestingConnection(false)
      }
    }

    const handleAssetDelete = async () => {
      if (!targetAsset) {
        return
      }
      setAddAssetError(null)
      try {
        await onDeleteAsset(targetAsset.id)
        closeModal()
      } catch (error) {
        setAddAssetError(error instanceof Error ? error.message : 'Deletion Failed')
      }
    }

    return (
      <>
        {hostKeyChallenge ? <HostKeyConfirmDialog key={hostKeyChallenge.token} challenge={hostKeyChallenge} onAnswer={answerHostKey} /> : null}
        {(activeModal === 'add-asset' || activeModal === 'edit-asset') ? (
          <AssetFormModal
            mode={activeModal}
            form={addAssetForm}
            assets={assets}
            targetAsset={targetAsset}
            groups={groups}
            sshKeys={sshKeys}
            serialPorts={systemSerialPorts}
            error={addAssetError}
            connectionTestResult={connectionTestResult}
            testingConnection={testingConnection}
            onChange={updateAddAssetForm}
            onClose={closeModal}
            onSubmit={handleAssetSubmit}
            onTestConnection={() => void handleConnectionTest()}
          />
        ) : null}

        {activeModal === 'delete-asset' && targetAsset ? (
          <DeleteAssetModal
            asset={targetAsset}
            error={addAssetError}
            onClose={closeModal}
            onDelete={handleAssetDelete}
          />
        ) : null}
      </>
    )
  }
)

AssetModals.displayName = 'AssetModals'
