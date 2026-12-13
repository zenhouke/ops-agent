import { useAppearance } from '../../hooks/useAppearance'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { useSkillPackages } from '../../hooks/useSkillPackages'
import type { BackgroundRunStatus } from '../../hooks/console/agentRunSupport'
import type { Asset, ConversationContextStatus } from '../../types/ops'
import { AssetScopeSelector } from './AssetScopeSelector'
import { ModelSelector } from './ModelSelector'

type PromptInputProps = {
  prompt: string
  models: string[]
  selectedModel: string
  assets: Asset[]
  selectedAssetIds: number[]
  assetScopeSaving?: boolean
  onChangeSelectedAssetIds: (assetIds: number[]) => Promise<void> | void
  contextStatus: ConversationContextStatus | null
  blockedRun: { message: string; actionLabel: string } | null
  onViewBlockedRun?: () => void
  onPromptChange: (prompt: string) => void
  onModelChange: (model: string) => void
  onRun: (prompt: string, selectedSkillName?: string | null, mode?: 'standard' | 'incident') => Promise<void>
  runStatus: BackgroundRunStatus | null
  isRunning: boolean
  onCancel: () => Promise<void>
}

function contextStatusColor(status: ConversationContextStatus | null) {
  if (!status) return 'rgba(148,163,184,0.65)'
  if (status.contextStatus === 'critical') return '#ef4444'
  if (status.contextStatus === 'warning') return '#f59e0b'
  return 'rgba(226,232,240,0.85)'
}

function contextPercent(status: ConversationContextStatus | null) {
  return Math.max(0, Math.min(100, status?.contextPercent ?? 0))
}

function contextLabel(status: ConversationContextStatus | null) {
  return status ? `${contextPercent(status)}%` : '--%'
}

function contextUsageTitle(status: ConversationContextStatus | null) {
  if (!status?.tokenUsage) return `上下文窗口 ${contextLabel(status)}`
  const usage = status.tokenUsage
  if (usage.measurement === 'unavailable') {
    return `上下文窗口 ${contextLabel(status)}；当前模型没有返回可核验的 token 用量`
  }
  const request = status.contextMeasurement === 'reported'
    ? `最近一次调用输入 ${status.requestInputTokens} tokens（含缓存读取 ${status.cacheReadTokens ?? 0}、写入 ${status.cacheWriteTokens ?? 0}）；`
    : '历史上下文估算，尚无本次调用的实际用量；'
  return `${request}上下文窗口 ${contextLabel(status)}；本会话真实累计 ${usage.totalTokens} tokens（input ${usage.inputTokens}，output ${usage.outputTokens}，cache read ${usage.cacheReadInputTokens}，cache write ${usage.cacheCreationInputTokens}）`
}

function getSlashSuggestionQuery(prompt: string) {
  const match = prompt.match(/^\s*\/([^\s]*)$/)
  return match ? match[1] : null
}

function parseLeadingSkillCommand(prompt: string, validSkillNames: Set<string>) {
  const trimmedPrompt = prompt.trimStart()
  const match = trimmedPrompt.match(/^\/([^\s/]+)(?=\s|$)/)

  if (!match) {
    return { prompt, selectedSkillName: null as string | null }
  }

  const selectedSkillName = match[1]
  if (!validSkillNames.has(selectedSkillName)) {
    return { prompt, selectedSkillName: null as string | null }
  }

  return {
    prompt: trimmedPrompt.slice(match[0].length).trimStart(),
    selectedSkillName,
  }
}

function activePromptCopy(status: BackgroundRunStatus | null) {
  if (status === 'needs_input') {
    return { placeholder: '回复 Agent 的问题…', sendLabel: '回复 Agent', sendTitle: '回复后 Agent 将继续当前任务' }
  }
  if (status === 'needs_approval') {
    return { placeholder: '补充审批说明；批准或拒绝仍需在审批卡操作…', sendLabel: '补充说明', sendTitle: '只补充说明，不会批准或执行命令' }
  }
  if (status === 'disconnected') {
    return { placeholder: '连接已中断；可向后台任务补充指令…', sendLabel: '补充指令', sendTitle: '发送到仍在后台运行的 Agent' }
  }
  return { placeholder: '补充条件或纠正 Agent 当前方向…', sendLabel: '补充指令', sendTitle: '发送到当前 Agent 运行' }
}

export function PromptInput({
  prompt,
  models,
  selectedModel,
  assets,
  selectedAssetIds,
  assetScopeSaving = false,
  onChangeSelectedAssetIds,
  contextStatus,
  blockedRun,
  onViewBlockedRun,
  onPromptChange,
  onModelChange,
  onRun,
  runStatus,
  isRunning,
  onCancel,
}: PromptInputProps) {
  const { t } = useAppearance()
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const { skillPackages, loading: skillsLoading, loadSkillPackages } = useSkillPackages()
  const runningCopy = activePromptCopy(runStatus)

  const selectedAssets = useMemo(() => {
    const idSet = new Set(selectedAssetIds)
    return assets.filter((asset) => idSet.has(asset.id))
  }, [assets, selectedAssetIds])

  const slashSuggestionQuery = useMemo(() => getSlashSuggestionQuery(prompt), [prompt])
  const shouldShowSlashSuggestions = slashSuggestionQuery !== null

  useEffect(() => {
    if (!shouldShowSlashSuggestions) {
      return
    }
    void loadSkillPackages()
  }, [loadSkillPackages, shouldShowSlashSuggestions])

  const filteredSkillPackages = useMemo(() => {
    if (slashSuggestionQuery === null) {
      return []
    }
    const query = slashSuggestionQuery.toLowerCase()
    return (skillPackages ?? []).filter((skill) => skill.name.toLowerCase().startsWith(query))
  }, [skillPackages, slashSuggestionQuery])

  const selectSkillSuggestion = useCallback((skillName: string) => {
    onPromptChange(`/${skillName} `)
    requestAnimationFrame(() => {
      const textarea = textareaRef.current
      if (!textarea) return
      textarea.focus()
      const cursor = textarea.value.length
      textarea.setSelectionRange(cursor, cursor)
    })
  }, [onPromptChange])

  const submitPrompt = async () => {
    const currentPrompt = prompt
    if (!currentPrompt.trim() || blockedRun) {
      return
    }

    let nextPrompt = currentPrompt
    let selectedSkillName: string | null = null

    if (/^\s*\//.test(currentPrompt)) {
      const validSkills = await loadSkillPackages()
      const parsedPrompt = parseLeadingSkillCommand(
        currentPrompt,
        new Set(validSkills.map((skill) => skill.name)),
      )
      nextPrompt = parsedPrompt.prompt
      selectedSkillName = parsedPrompt.selectedSkillName
    }

    onPromptChange('')

    try {
      await onRun(nextPrompt, selectedSkillName, 'standard')
    } catch {
      onPromptChange(currentPrompt)
    }
  }

  const removeSelectedAsset = (assetId: number) => {
    if (isRunning || assetScopeSaving) return
    void onChangeSelectedAssetIds(selectedAssetIds.filter((id) => id !== assetId))
  }

  const canSend = Boolean(prompt.trim()) && !blockedRun
  const pct = contextPercent(contextStatus)
  const radius = 8
  const circumference = 2 * Math.PI * radius
  const dashOffset = circumference * (1 - pct / 100)

  return (
    <div className="relative mx-auto mb-3 mt-1 w-[calc(100%-2.5rem)] max-w-[920px] shrink-0 rounded-[22px] border border-ops-border/45 bg-ops-panel/90 shadow-[0_12px_36px_rgb(var(--ops-bg)/0.34)] transition-all duration-200 focus-within:border-ops-text/30">
      <div className="relative overflow-visible rounded-[21px]">
        <label className="sr-only" htmlFor="prompt-input">
          {t('assistant.commandInput')}
        </label>

        {selectedAssets.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5 px-4 pt-3">
            {selectedAssets.map((asset) => (
              <span
                key={asset.id}
                className="inline-flex max-w-[220px] items-center gap-1.5 rounded-full border border-ops-border/45 bg-ops-deep/75 px-2.5 py-1 text-[12px] font-medium text-ops-text/90"
                title={`${asset.name} (${asset.host || '本地'})`}
              >
                <svg viewBox="0 0 24 24" className="h-3.5 w-3.5 shrink-0 text-ops-muted" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <rect x="2" y="4" width="20" height="6" rx="1.5" />
                  <rect x="2" y="14" width="20" height="6" rx="1.5" />
                  <path d="M6 7h.01M6 17h.01" />
                </svg>
                <span className="truncate">{asset.name}</span>
                {!isRunning ? (
                  <button
                    type="button"
                    disabled={assetScopeSaving}
                    onClick={() => removeSelectedAsset(asset.id)}
                    aria-label={`移除资产 ${asset.name}`}
                    className="ml-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-ops-muted/80 transition hover:bg-ops-text/15 hover:text-ops-text disabled:opacity-40"
                  >
                    <svg viewBox="0 0 24 24" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M18 6 6 18M6 6l12 12" />
                    </svg>
                  </button>
                ) : null}
              </span>
            ))}
          </div>
        ) : null}

        <textarea
          id="prompt-input"
          ref={textareaRef}
          rows={2}
          className="min-h-[60px] w-full resize-none bg-transparent px-4 pb-2 pt-3 text-[14px] font-normal leading-relaxed text-ops-text caret-ops-text outline-none placeholder:text-ops-muted/45 scrollbar-thin"
          value={prompt}
          onChange={(event) => onPromptChange(event.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void submitPrompt()
            }
          }}
          placeholder={isRunning ? runningCopy.placeholder : selectedAssetIds.length > 0 ? t('assistant.promptPlaceholder') : '直接描述问题；点击左下角 + 可指定目标资产…'}
        />

        {blockedRun ? (
          <div className="relative flex items-center gap-2 border-t border-ops-warning/15 bg-ops-warning/8 px-4 py-2 text-[12px] font-medium text-ops-warning">
            <span className="min-w-0 flex-1 truncate">{blockedRun.message}</span>
            {onViewBlockedRun ? (
              <button
                type="button"
                className="shrink-0 rounded-lg border border-ops-warning/30 px-2.5 py-1 text-[13px] font-semibold transition hover:bg-ops-warning/10 active:scale-95"
                onClick={onViewBlockedRun}
              >
                {blockedRun.actionLabel}
              </button>
            ) : null}
          </div>
        ) : null}

        <div className="relative z-20 flex items-center justify-between gap-2 px-3 pb-2.5 pt-1">
          <div className="flex items-center gap-1">
            <AssetScopeSelector
              assets={assets}
              selectedAssetIds={selectedAssetIds}
              disabled={isRunning}
              saving={assetScopeSaving}
              onChange={onChangeSelectedAssetIds}
            />
            {assetScopeSaving ? (
              <span className="text-[13px] text-ops-muted/75">更新资产中…</span>
            ) : null}
          </div>

          <div className="flex items-center gap-2">
            <ModelSelector models={models} selectedModel={selectedModel} onModelChange={onModelChange} />

            <span
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ops-muted/75 transition hover:bg-ops-text/8"
              title={contextUsageTitle(contextStatus)}
              aria-label={contextUsageTitle(contextStatus)}
            >
              <svg viewBox="0 0 22 22" className="h-[19px] w-[19px] -rotate-90" aria-hidden="true">
                <circle
                  cx="11"
                  cy="11"
                  r={radius}
                  fill="none"
                  stroke="currentColor"
                  strokeOpacity="0.22"
                  strokeWidth="2.2"
                />
                <circle
                  cx="11"
                  cy="11"
                  r={radius}
                  fill="none"
                  stroke={contextStatusColor(contextStatus)}
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeDasharray={circumference}
                  strokeDashoffset={dashOffset}
                />
              </svg>
            </span>

            {isRunning && !canSend ? (
              <button
                type="button"
                onClick={() => void onCancel()}
                aria-label="停止当前 Agent 运行"
                title="停止当前 Agent 运行"
                className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-ops-text text-ops-bg transition hover:bg-ops-text/85 active:scale-95"
              >
                <svg aria-hidden="true" viewBox="0 0 24 24" className="h-3.5 w-3.5 fill-current">
                  <rect x="6" y="6" width="12" height="12" rx="2" />
                </svg>
              </button>
            ) : (
              <>
                {isRunning ? (
                  <button
                    type="button"
                    onClick={() => void onCancel()}
                    aria-label="停止当前 Agent 运行"
                    title="停止当前 Agent 运行"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-ops-danger/35 bg-ops-danger/10 text-ops-danger transition hover:bg-ops-danger/20 active:scale-95"
                  >
                    <svg aria-hidden="true" viewBox="0 0 24 24" className="h-3 w-3 fill-current">
                      <rect x="6" y="6" width="12" height="12" rx="2" />
                    </svg>
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => void submitPrompt()}
                  disabled={!canSend}
                  aria-label={isRunning ? runningCopy.sendLabel : t('assistant.runMission')}
                  title={isRunning ? runningCopy.sendTitle : '发送'}
                  className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition-all duration-150 active:scale-95 ${
                    canSend
                      ? 'bg-ops-text text-ops-bg hover:bg-ops-text/85'
                      : 'cursor-not-allowed bg-ops-text/15 text-ops-muted/45'
                  }`}
                >
                  <svg aria-hidden="true" viewBox="0 0 24 24" className="h-[18px] w-[18px] fill-none stroke-current" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 19V5" />
                    <path d="m6 11 6-6 6 6" />
                  </svg>
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {shouldShowSlashSuggestions ? (
        <div
          className="absolute bottom-[calc(100%+0.45rem)] left-3 right-14 z-50 overflow-hidden rounded-xl border border-ops-border/45 bg-ops-deep/95 shadow-[0_18px_60px_rgba(0,0,0,0.45)] backdrop-blur-xl"
          role="listbox"
          aria-label={t('assistant.availableSkills')}
        >
          <div className="border-b border-ops-border/20 px-3.5 py-1.5 text-[13px] font-semibold tracking-wide text-ops-muted/75">
            {t('assistant.slashSkills')}
          </div>
          <div className="max-h-[420px] overflow-y-auto py-1">
            {skillsLoading ? (
              <div className="px-3.5 py-2.5 text-[12px] text-ops-muted/75">{t('assistant.loadingSkills')}</div>
            ) : filteredSkillPackages.length > 0 ? (
              filteredSkillPackages.map((skill) => (
                <button
                  key={skill.path}
                  type="button"
                  className="flex min-h-[42px] w-full flex-col items-start gap-0.5 px-3.5 py-2 text-left transition-colors hover:bg-ops-cyan/10 focus:bg-ops-cyan/10 focus:outline-none"
                  onMouseDown={(event) => {
                    event.preventDefault()
                  }}
                  onClick={() => selectSkillSuggestion(skill.name)}
                  role="option"
                  aria-label={`/${skill.name}`}
                >
                  <span className="font-mono text-[13px] text-ops-cyan">/{skill.name}</span>
                  <span className="line-clamp-1 text-[13px] leading-4 text-ops-muted/80">{skill.description || t('settings.noDescription')}</span>
                </button>
              ))
            ) : (
              <div className="px-3.5 py-2.5 text-[12px] text-ops-muted/75">{t('assistant.noMatchingSkills')}</div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
