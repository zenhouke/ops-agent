import { useEffect, useMemo, useRef, useState } from 'react'
import type { Asset } from '../../types/ops'

type AssetScopeSelectorProps = {
  assets: Asset[]
  selectedAssetIds: number[]
  disabled?: boolean
  saving?: boolean
  onChange: (nextAssetIds: number[]) => Promise<void> | void
}

export function AssetScopeSelector({
  assets,
  selectedAssetIds,
  disabled = false,
  saving = false,
  onChange,
}: AssetScopeSelectorProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const rootRef = useRef<HTMLDivElement | null>(null)

  const selectedSet = useMemo(() => new Set(selectedAssetIds), [selectedAssetIds])
  const selectedAssets = useMemo(
    () => assets.filter((asset) => selectedSet.has(asset.id)),
    [assets, selectedSet],
  )
  const filteredAssets = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return assets
    return assets.filter((asset) =>
      asset.name.toLowerCase().includes(keyword)
      || (asset.host || '').toLowerCase().includes(keyword)
      || asset.assetType.toLowerCase().includes(keyword),
    )
  }, [assets, query])

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    window.addEventListener('pointerdown', handlePointerDown)
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('pointerdown', handlePointerDown)
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  const fullTooltip = disabled
    ? '运行中不可修改资产范围'
    : selectedAssets.length === 0
      ? '添加任务资产（可选 0 台、1 台或多台）'
      : `已选 ${selectedAssets.length} 台：${selectedAssets.map((item) => item.name).join('、')}`

  const toggleAsset = (assetId: number) => {
    if (disabled || saving) return
    const nextIds = selectedSet.has(assetId)
      ? selectedAssetIds.filter((id) => id !== assetId)
      : [...selectedAssetIds, assetId]
    void onChange(nextIds)
  }

  const clearSelection = () => {
    if (disabled || saving || selectedAssetIds.length === 0) return
    void onChange([])
  }

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label="选择任务资产"
        disabled={disabled}
        title={fullTooltip}
        onClick={() => setOpen((current) => !current)}
        className={`inline-flex h-8 w-8 items-center justify-center rounded-full transition-colors ${
          disabled
            ? 'cursor-not-allowed text-ops-muted/35'
            : open
              ? 'bg-ops-text/12 text-ops-text'
              : 'text-ops-muted/85 hover:bg-ops-text/10 hover:text-ops-text'
        }`}
      >
        <svg viewBox="0 0 24 24" className="h-[18px] w-[18px]" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 5v14M5 12h14" />
        </svg>
      </button>

      {open && !disabled ? (
        <div
          className="absolute bottom-[calc(100%+0.55rem)] left-0 z-50 w-[min(360px,calc(100vw-2rem))] overflow-hidden rounded-2xl border border-ops-border/60 bg-ops-panel/95 p-2 shadow-[0_18px_55px_rgba(0,0,0,0.28)] backdrop-blur-xl dark:border-ops-border/45 dark:bg-ops-deep/95"
          role="dialog"
          aria-label="选择任务资产"
        >
          <div className="flex items-center justify-between gap-2 border-b border-ops-border/35 px-2 pb-1.5">
            <div>
              <div className="text-[13px] font-semibold text-ops-text">选择任务资产</div>
              <div className="text-[13px] text-ops-muted/80">
                可选 0 台、1 台或多台；选定后严格拒绝其他资产
              </div>
            </div>
            {selectedAssetIds.length > 0 ? (
              <button
                type="button"
                disabled={saving}
                onClick={clearSelection}
                className="shrink-0 rounded-md border border-ops-border/40 px-2 py-0.5 text-[13px] font-medium text-ops-muted transition hover:border-ops-text/30 hover:text-ops-text disabled:opacity-50"
              >
                清空
              </button>
            ) : null}
          </div>

          <div className="mt-1.5 px-1">
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索资产名称、IP 或类型…"
              className="w-full rounded-lg border border-ops-border/45 bg-ops-bg/80 px-2.5 py-1.5 text-[12px] text-ops-text outline-none placeholder:text-ops-muted/55 focus:border-ops-cyan/55"
            />
          </div>

          <div className="mt-1.5 max-h-[240px] space-y-1 overflow-y-auto px-1 scrollbar-thin" role="listbox" aria-multiselectable="true">
            {filteredAssets.length === 0 ? (
              <div className="px-2 py-4 text-center text-[12px] text-ops-muted/75">没有匹配的资产</div>
            ) : (
              filteredAssets.map((asset) => {
                const checked = selectedSet.has(asset.id)
                return (
                  <label
                    key={asset.id}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-[12px] transition ${
                      checked
                        ? 'border-ops-cyan/45 bg-ops-cyan/[0.08] text-ops-text'
                        : 'border-transparent bg-ops-bg/40 text-ops-text/85 hover:border-ops-border/40 hover:bg-ops-bg/75'
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={saving}
                        onChange={() => toggleAsset(asset.id)}
                        className="h-3.5 w-3.5 shrink-0 accent-ops-cyan"
                      />
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-ops-text">{asset.name}</span>
                        <span className="block truncate font-mono text-[13px] text-ops-muted/75">
                          {asset.host || '本地'} · {asset.assetType}
                        </span>
                      </span>
                    </span>
                  </label>
                )
              })
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
