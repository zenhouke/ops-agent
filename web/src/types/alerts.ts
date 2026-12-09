export type AlertSeverity = 'info' | 'warning' | 'critical'
export type AlertStatus = 'unread' | 'resolved' | 'ignored'

export type Alert = {
  id: number
  jobId: number | null
  assetId: number
  runtimeId: string | null
  conversationId: string | null
  severity: AlertSeverity
  title: string
  message: string
  status: AlertStatus
  isRead: boolean
  createdAt: string
  updatedAt: string
}

export type ScheduledJob = {
  instanceId: number | null
  organization: string | null
  id: number
  name: string
  assetId: number
  prompt: string
  intervalSeconds: number
  enabled: boolean
  lastRunAt: string | null
  runStatus: string
  runtimeId: string | null
  conversationId: string | null
  operationId: string | null
  lastFinishedAt: string | null
  lastError: string
  createdAt: string
  updatedAt: string
}
