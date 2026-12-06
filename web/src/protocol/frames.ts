/**
 * Web 前后端之间唯一的契约。
 *
 * 修改这里的任何字段都要同步改 `gradus/host/wire.py`。
 * `capabilities` 用来让前端在旧后端上降级，而不是靠版本号硬拒。
 */

export const PROTOCOL_VERSION = 2

/** 宿主能弹系统「选择文件夹」对话框时才出现在 `capabilities` 里。 */
export const CAPABILITY_PICK = 'workspace/pick'
export const CAPABILITY_MEMORY_MANAGE = 'memory/manage'
export const CAPABILITY_APPROVAL_MANAGE = 'approval/manage'
export const CAPABILITY_SESSION_STEER = 'session/steer'
export const CAPABILITY_SESSION_FOLLOW_UP = 'session/follow_up'

export interface Frame<T = unknown> {
  /** 单调递增，从 1 开始；快照固定为 0。 */
  seq: number
  type: string
  payload: T
}

export type ConnectionStatus = 'connecting' | 'open' | 'closed'

export type SessionStatus = 'idle' | 'running' | 'error'
export type ApprovalModeWire = 'read-only' | 'ask' | 'auto'
export type QueueDeliveryWire = 'steer' | 'follow_up'
export type QueueStateWire = 'queued' | 'consumed' | 'dropped' | 'rejected'

export interface QueueStatePayload {
  id: string
  delivery: QueueDeliveryWire
  status: QueueStateWire
  text?: string
  reason?: string
}

export interface ToolCallWire {
  id: string
  name: string
  args: unknown
}

export interface ToolResultWire {
  content: string
  isError: boolean
}

/** 历史消息里随助手消息一起恢复的工具卡片。 */
export interface ToolCardWire {
  id: string
  name: string
  args: unknown
  status: 'running' | 'done' | 'error' | 'cancelled'
  partial: string
  content?: string
  durationMs?: number
}

export interface UsageWire {
  inputTokens: number
  outputTokens: number
}

/** 会话累计用量（`usage/state` 帧），字段名与 `UsageWire` 一致。 */
export interface UsageTotalsWire {
  turns: number
  inputTokens: number
  outputTokens: number
  cacheReadTokens: number
  cacheWriteTokens: number
}

export interface MessageWire {
  id: string
  role: 'user' | 'assistant'
  text: string
  /** 仅 assistant 历史消息可能有：当时产生的工具调用卡片。 */
  tools?: ToolCardWire[]
}

export type StopReasonWire =
  | 'stop'
  | 'length'
  | 'tool_use'
  | 'deferred'
  | 'filtered'
  | 'error'
  | 'aborted'

/** `agent/event` 的 payload，与 `gradus/agent/types.py` 的 AgentEvent 一一对应。 */
export type WireEvent =
  | { type: 'agent/start' }
  | { type: 'turn/start'; turn: number }
  | { type: 'assistant/delta'; text: string }
  | { type: 'tool/start'; call: ToolCallWire }
  | { type: 'tool/update'; id: string; partial: string }
  | { type: 'tool/end'; id: string; result: ToolResultWire; durationMs?: number }
  | { type: 'turn/end'; usage: UsageWire }
  | { type: 'agent/done'; usage: UsageWire; turns: number; stopReason?: StopReasonWire }
  | {
      type: 'agent/error'
      kind: 'provider' | 'aborted' | 'max_turns' | 'config'
      message: string
    }

export interface SandboxInfo {
  backend: string
  warning: string | null
}

/**
 * 当前模型；`name` 是配置里给候选起的显示名。
 *
 * 能力与预算字段是可选的：宿主只在知道的时候才报（登记不了的端点没有上限，
 * 不是 0）。`windowLimit` / `outputLimit` 是模型能力，`contextWindow` /
 * `maxOutputTokens` 是我们实际按多大管、按多大发请求；`compactionThreshold` 与
 * `keepRecent` 由这两者推导。
 */
export interface ModelSummary {
  name: string
  provider: string
  model: string
  contextWindow?: number
  maxOutputTokens?: number
  windowLimit?: number
  outputLimit?: number
  keepPreset?: string
  compactionThreshold?: number
  keepRecent?: number
  budgetError?: string
}

export interface ModelInfo extends ModelSummary {
  id: string
}

export interface ModelStatePayload {
  activeId: string | null
  models: ModelInfo[]
  active: ModelSummary | null
}

/** 内置服务商快捷名，来自 `gradus/ai/services.py`。 */
export interface ServiceInfo {
  name: string
  provider: string
  baseUrl: string
}

/** 设置页里的一行候选；`hasKey` 只表示有没有独立 key，key 本身不下发。 */
export interface ProviderEntry {
  id: string
  name: string
  provider: string
  model: string
  baseUrl: string
  hasKey: boolean
  /** 只含**显式配置**的值；没配就是 undefined，输入框留空。 */
  contextWindow?: number
  maxOutputTokens?: number
  windowLimit?: number
  outputLimit?: number
  /** 推导后的实际口径（能力或默认值），只读展示。 */
  effectiveWindow?: number
  effectiveOutput?: number
}

export interface SettingsStatePayload {
  /** 候选表所在的配置文件绝对路径。 */
  path: string
  services: ServiceInfo[]
  models: ProviderEntry[]
  current: ModelSummary
  /** 当前的保留量预设名与全部可选预设；旧后端没有这两项。 */
  keepPreset?: string
  presets?: PresetInfo[]
}

/** 保留量预设：名字给配置，`label` / `detail` 给界面。 */
export interface PresetInfo {
  name: string
  label: string
  detail: string
}

/** 保存候选表时提交的一行；`service` 为空时用 `provider` + `base_url`。 */
export interface ModelDraft {
  name: string
  service?: string
  provider?: string
  base_url?: string
  model: string
  /** `null` / 省略表示沿用原文件里的 key。 */
  api_key?: string | null
  /** 预算口径；省略表示「不写进配置」，按模型能力或默认值走。 */
  context_window?: number
  max_output_tokens?: number
}

export interface Snapshot {
  protocolVersion: number
  capabilities: string[]
  messages: MessageWire[]
  status: SessionStatus
  tools: string[]
  sandbox: SandboxInfo
  /** 会话工作区绝对路径；旧后端没有这个字段。 */
  workspace?: string
  /** 当前模型；旧后端没有这个字段。 */
  model?: ModelSummary
  /** 最后一条助手消息的终止原因；旧后端没有这个字段。 */
  lastStopReason?: StopReasonWire | null
  /** Current tool approval mode; old backends omit it. */
  approvalMode?: ApprovalModeWire
}

export interface ConfirmRequest {
  id: string
  question: string
}

export interface SessionInfo {
  id: string
  title: string
  /** 文件最后写入时间，毫秒时间戳。 */
  updated: number
  workspace: string
}

export interface SessionListPayload {
  sessions: SessionInfo[]
  activeId: string | null
}

export interface FsEntry {
  name: string
  /** 相对工作区的 POSIX 路径。 */
  path: string
  dir: boolean
}

export interface FsFilePayload {
  path: string
  content: string
  binary: boolean
  truncated: boolean
}

export interface MemoryFactWire {
  id: string
  name: string
  title: string
  description: string
  type: 'user' | 'feedback' | 'project' | 'reference' | 'constraint'
  bucket: 'note' | 'representation' | 'inbox'
  scope: 'project' | 'global'
  activation: 'relevant' | 'pinned'
  priorityHint?: 'pinned' | 'user_explicit' | null
  subjectKey: string
  revision: number
  freshness: 'fresh' | 'current' | 'stale' | 'expired' | 'archived'
  importance: number
  confidence: number
  evidence: string[]
  keywords: string[]
  updatedAt: string
  sources?: MemorySourceWire[]
}

export interface MemorySourceWire {
  kind: 'file' | 'config' | 'command' | 'url' | 'evidence'
  locator: string
  fingerprint: string
  status: 'current' | 'stale' | 'missing' | 'unchecked' | 'error'
  checkedAt?: string | null
  intervalSeconds?: number
}

export interface MemoryStatePayload {
  enabled: boolean
  facts: MemoryFactWire[]
  archivedFacts?: MemoryFactWire[]
  quality?: MemoryQualityIssueWire[]
  warnings: string[]
  dreaming?: MemoryDreamingStatusWire
  maintenance?: MemoryMaintenanceStatusWire
  conflicts?: MemoryConflictWire[]
}

export interface MemoryConflictWire {
  id: string
  noteIds: string[]
  reason: string
  details: {
    source?: string
    notes?: Array<{
      note_id: string
      revision: number
      content_hash?: string
      state?: string
      evidence?: string[]
    }>
  }
  createdAt: string
  history?: Array<{
    status: 'open' | 'resolved' | 'dismissed'
    actor: string
    resolution: string
    createdAt: string
  }>
}

export interface MemoryDreamingStatusWire {
  enabled: boolean
  workerAlive?: boolean
  busy?: boolean
  references?: number
  provider?: string
  model?: string
  semanticEnabled?: boolean
  counts?: Record<string, number>
  error?: string
  lastError?: string
  lastSuccessAt?: number | null
  lastDrain?: Record<string, unknown>
  scopeKey?: string
}

export interface MemorySourceCheckWire {
  checked?: number
  skipped?: number
  staleSources?: number
  errorSources?: number
  staleNotes?: string[]
  pendingDerivations?: number
  pendingRebuilds?: number
  failedRebuilds?: number
  rebuilds?: Array<{
    derivedNoteId: string
    status: 'pending' | 'running' | 'failed' | 'completed'
    attempts: number
    reason: string
    lastError: string
  }>
  error?: string
}

export interface MemoryMaintenanceStatusWire {
  enabled: boolean
  workerAlive?: boolean
  busy?: boolean
  references?: number
  intervalSeconds?: number
  lastCheck?: MemorySourceCheckWire
  lastError?: string
}

export interface MemoryQualityIssueWire {
  kind: 'duplicate' | 'subject-conflict' | 'polarity-conflict'
  score: number
  left: string
  right: string
  message: string
  blocking: boolean
}

export interface MemoryFactDetail extends MemoryFactWire {
  body: string
  text: string
}

export interface MemorySearchHit extends MemoryFactWire {
  score: number
  snippet: string
}

export interface MemorySearchPayload {
  query: string
  text: string
  hits: MemorySearchHit[]
  omitted: number
  unreadable: string[]
}

/**
 * 工作区选择对话框：`path` 为空时 `dirs` 是可选起点（盘符 / 主目录）。
 * `workspace/pick`（原生对话框）的结果也以这个帧回来；取消时不发帧，
 * 不可用或失败则以 `workspace/error` 回来。
 */
export interface BrowsePayload {
  path: string
  parent: string | null
  dirs: FsEntry[]
}

export interface StatusPayload {
  status: SessionStatus
  error?: { kind: string; message: string }
}

export type ClientCommand =
  | { type: 'session/prompt'; text: string }
  | { type: 'session/steer'; text: string }
  | { type: 'session/follow_up'; text: string }
  | { type: 'session/cancel' }
  | { type: 'session/create'; workspace?: string }
  | { type: 'session/open'; id: string }
  | { type: 'session/rename'; id: string; title: string }
  | { type: 'session/delete'; id: string }
  | { type: 'model/select'; id: string }
  | { type: 'approval/mode'; mode: ApprovalModeWire }
  | { type: 'settings/get' }
  | { type: 'settings/save'; models: ModelDraft[] }
  | { type: 'settings/preset'; preset: string }
  | { type: 'memory/list' }
  | {
      type: 'memory/create'
      name: string
      title?: string
      description: string
      body: string
      memoryType: MemoryFactWire['type']
      scope: MemoryFactWire['scope']
      activation: MemoryFactWire['activation']
      subjectKey?: string
      volatility?: 'evergreen' | 'stable' | 'volatile'
      expiresAt?: string
      keywords?: string[]
      importance?: number
      confidence?: number
      evidence?: string[]
      priority?: 'normal' | 'pinned' | 'user_explicit'
    }
  | {
      type: 'memory/search'
      query: string
      scope?: 'project' | 'global'
      memoryType?: MemoryFactWire['type']
      limit?: number
    }
  | { type: 'memory/read'; name: string }
  | { type: 'memory/archive'; name: string }
  | { type: 'memory/restore'; name: string }
  | {
      type: 'memory/rebuild-retry'
      derivedNoteId?: string
    }
  | {
      type: 'memory/conflict-resolve'
      id: string
      resolution: string
      supersede?: string
      by?: string
      dismiss?: boolean
    }
  | { type: 'memory/verify'; name: string }
  | {
      type: 'memory/priority'
      name: string
      priority: 'normal' | 'pinned' | 'user_explicit'
    }
  | { type: 'interaction/answer'; id: string; ok: boolean }
  | { type: 'fs/list'; path: string }
  | { type: 'fs/read'; path: string }
  | { type: 'workspace/browse'; path: string }
  | { type: 'workspace/pick'; path: string }
