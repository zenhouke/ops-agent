import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  createModelConfig,
  deleteModelConfig,
  discoverModelConfigModels,
  getModelConfigs,
  setDefaultModelConfig,
  updateModelConfig,
  testModelConfig,
} from '../../api'
import type { ModelConfig } from '../../types/ops'
import { modelProviderPresets } from '../../types/modelProviderPresets'
import type { ModelForm, SettingsDialogProps } from './settingsTypes'
import { useAppearance } from '../../hooks/useAppearance'

const defaultPreset = modelProviderPresets[0]
const emptyModelForm: ModelForm = {
  name: 'API 服务',
  provider: defaultPreset.provider,
  baseUrl: defaultPreset.baseUrl,
  apiKey: '',
  modelName: defaultPreset.modelName,
  isDefault: true,
  timeoutSeconds: '180',
  temperature: '0.2',
  maxTokens: '4096',
  description: '',
  providerOptions: {},
}

function modelToForm(config: ModelConfig): ModelForm {
  return {
    name: config.name,
    provider: config.provider,
    baseUrl: config.baseUrl,
    apiKey: '',
    modelName: config.modelName,
    isDefault: config.isDefault,
    timeoutSeconds: String(config.timeoutSeconds),
    temperature: String(config.temperature),
    maxTokens: String(config.maxTokens),
    description: config.description,
    providerOptions: {},
  }
}

type ModelSettingsOptions = Pick<
  SettingsDialogProps,
  'onModelOptionsChange' | 'onSelectedModelChange'
>

export function useModelSettings({
  onModelOptionsChange,
  onSelectedModelChange,
}: ModelSettingsOptions) {
  const { t } = useAppearance()
  const connectionVersion = useRef(0)
  const connectionPending = useRef(false)
  const [modelConfigs, setModelConfigs] = useState<ModelConfig[]>([])
  const [modelForm, setModelForm] = useState<ModelForm>(emptyModelForm)
  const [showModelForm, setShowModelForm] = useState(false)
  const [editingModel, setEditingModel] = useState<ModelConfig | null>(null)
  const [deletingModel, setDeletingModel] = useState<ModelConfig | null>(null)
  const [testResult, setTestResult] = useState<string | null>(null)
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([])
  const [discoveringModels, setDiscoveringModels] = useState(false)
  const [discoveryMessage, setDiscoveryMessage] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => () => { connectionVersion.current++ }, [])

  const changeForm = (form: ModelForm) => {
    connectionVersion.current++
    setTestResult(null)
    setModelForm(form)
  }

  const loadModels = useCallback(async () => {
    try {
      const models = await getModelConfigs()
      setModelConfigs(models)
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : 'Failed to load models')
    }
  }, [])

  useEffect(() => {
    void loadModels()
  }, [loadModels])

  const runSaving = async (action: () => Promise<void>, fallback: string) => {
    setSaving(true)
    setError(null)
    try {
      await action()
    } catch (operationError) {
      setError(operationError instanceof Error ? operationError.message : fallback)
    } finally {
      setSaving(false)
    }
  }

  const resetForm = () => {
    connectionVersion.current++
    setError(null)
    setEditingModel(null)
    setShowModelForm(false)
    setTestResult(null)
    setDiscoveredModels([])
    setDiscoveryMessage(null)
    setModelForm(emptyModelForm)
  }

  const startCreate = () => {
    resetForm()
    setDeletingModel(null)
    setModelForm({ ...emptyModelForm, baseUrl: modelConfigs[0]?.baseUrl || emptyModelForm.baseUrl })
    setShowModelForm(true)
  }

  const startEdit = (config: ModelConfig) => {
    connectionVersion.current++
    setError(null)
    setEditingModel(config)
    setDeletingModel(null)
    setTestResult(null)
    setDiscoveredModels(config.modelName ? [config.modelName] : [])
    setDiscoveryMessage(null)
    setModelForm(modelToForm(config))
    setShowModelForm(true)
  }

  const handleProviderChange = (provider: string) => {
    connectionVersion.current++
    const preset = modelProviderPresets.find((item) => item.provider === provider)
    setDiscoveredModels([])
    setDiscoveryMessage(null)
    setTestResult(null)
    setModelForm((current) => ({
      ...current,
      provider,
      baseUrl: preset?.baseUrl || current.baseUrl,
      modelName: '',
    }))
  }

  const updateConnectionField = (
    updates: Partial<Pick<ModelForm, 'baseUrl' | 'apiKey'>>,
  ) => {
    connectionVersion.current++
    setDiscoveredModels([])
    setDiscoveryMessage(null)
    setTestResult(null)
    setModelForm((current) => ({ ...current, ...updates }))
  }

  const payload = () => {
    const timeout = Number(modelForm.timeoutSeconds)
    const temperature = Number(modelForm.temperature)
    const maxTokens = Number(modelForm.maxTokens)
    if (!modelForm.timeoutSeconds.trim() || !Number.isInteger(timeout) || timeout <= 0
      || !modelForm.temperature.trim() || !Number.isFinite(temperature) || temperature < 0 || temperature > 1
      || !modelForm.maxTokens.trim() || !Number.isInteger(maxTokens) || maxTokens <= 0) {
      throw new Error(t('settings.invalidModelParameters'))
    }
    return {
      name: modelForm.name.trim() || 'API 服务',
      provider: modelForm.provider,
      baseUrl: modelForm.baseUrl.trim(),
      apiKey: modelForm.apiKey.trim() || undefined,
      modelName: modelForm.modelName.trim(),
      isDefault: modelForm.isDefault,
      timeoutSeconds: timeout,
      temperature,
      maxTokens,
      description: modelForm.description.trim(),
    }
  }

  const discover = async () => {
    if (connectionPending.current) return
    connectionPending.current = true
    const version = connectionVersion.current
    setDiscoveringModels(true)
    setDiscoveryMessage(null)
    setTestResult(null)
    setError(null)
    try {
      const result = await discoverModelConfigModels({
        configId: editingModel?.id,
        provider: modelForm.provider,
        baseUrl: modelForm.baseUrl.trim(),
        apiKey: modelForm.apiKey.trim(),
        timeoutSeconds: Number(modelForm.timeoutSeconds),
        providerOptions: modelForm.providerOptions,
      })
      if (version !== connectionVersion.current) return
      setDiscoveredModels(result.models)
      setModelForm((current) => ({
        ...current,
        modelName: result.models.includes(current.modelName)
          ? current.modelName
          : result.models[0] ?? current.modelName,
      }))
      setDiscoveryMessage(
        result.models.length > 0
          ? t('settings.modelsDiscovered', { count: String(result.models.length) })
          : t('settings.modelsEmpty'),
      )
    } catch (discoverError) {
      if (version !== connectionVersion.current) return
      setDiscoveredModels([])
      setError(discoverError instanceof Error ? discoverError.message : 'Model discovery failed')
    } finally {
      connectionPending.current = false
      setDiscoveringModels(false)
    }
  }

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (connectionPending.current) return
    await runSaving(async () => {
      const saved = editingModel
        ? await updateModelConfig(editingModel.id, payload())
        : await createModelConfig(payload())
      const next = editingModel
        ? modelConfigs.map((config) => config.id === saved.id
          ? saved
          : { ...config, isDefault: saved.isDefault ? false : config.isDefault })
        : [saved, ...modelConfigs.map((config) => ({
          ...config,
          isDefault: saved.isDefault ? false : config.isDefault,
        }))]
      setModelConfigs(next)
      onModelOptionsChange([])
      if (saved.isDefault) {
        onSelectedModelChange(saved.modelName)
        window.dispatchEvent(new Event('ops-agent:model-service-changed'))
      }
      resetForm()
    }, 'Failed to save model')
  }

  const setDefault = async (config: ModelConfig) => {
    await runSaving(async () => {
      const selected = await setDefaultModelConfig(config.id)
      const next = modelConfigs.map((item) => ({ ...item, isDefault: item.id === selected.id }))
      setModelConfigs(next)
      onModelOptionsChange([])
      onSelectedModelChange(selected.modelName)
      window.dispatchEvent(new Event('ops-agent:model-service-changed'))
    }, 'Failed to set default model')
  }

  const confirmDelete = async () => {
    if (!deletingModel || deletingModel.isDefault) return
    await runSaving(async () => {
      await deleteModelConfig(deletingModel.id)
      const next = modelConfigs.filter((config) => config.id !== deletingModel.id)
      setModelConfigs(next)
      onModelOptionsChange([])
      setDeletingModel(null)
    }, 'Failed to delete model')
  }

  const test = async () => {
    if (connectionPending.current) return
    if (!modelForm.modelName.trim()) {
      setError(t('settings.modelRequiredForTest'))
      return
    }
    connectionPending.current = true
    const version = connectionVersion.current
    setTestResult(null)
    setSaving(true)
    setError(null)
    try {
      const result = await testModelConfig({
        ...payload(),
        configId: editingModel?.id,
      })
      if (version !== connectionVersion.current) return
      if (result.success) setTestResult(t('settings.modelTestSucceeded'))
      else setError(t('settings.modelTestFailed'))
    } catch (failure) {
      if (version === connectionVersion.current) {
        setError(failure instanceof Error ? failure.message : t('settings.modelTestFailed'))
      }
    } finally {
      connectionPending.current = false
      setSaving(false)
    }
  }

  return {
    modelConfigs,
    modelForm,
    setModelForm: changeForm,
    showModelForm,
    editingModel,
    deletingModel,
    setDeletingModel,
    testResult,
    discoveredModels,
    discoveringModels,
    discoveryMessage,
    saving,
    error,
    loadModels,
    startCreate,
    startEdit,
    resetForm,
    handleProviderChange,
    updateConnectionField,
    discover,
    save,
    setDefault,
    confirmDelete,
    test,
  }
}
