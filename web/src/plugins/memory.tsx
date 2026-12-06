import { useSyncExternalStore, useState, type FormEvent } from 'react'
import type { Plugin } from '@deepseek-ai/cordis'
import type { ConnectionApi } from './connection'
import {
  CAPABILITY_MEMORY_MANAGE,
  type MemoryFactDetail,
  type MemoryFactWire,
  type MemorySearchPayload,
  type MemoryStatePayload,
} from '../protocol/frames'
import type { RootProps } from '../render/types'
import {
  ArchiveIcon,
  CheckIcon,
  MemoryIcon,
  PlusIcon,
  SearchIcon,
  SlidersIcon,
  RestoreIcon,
} from '../icons'

interface MemoryStoreState {
  open: boolean
  data: MemoryStatePayload | null
  detail: MemoryFactDetail | null
  search: MemorySearchPayload | null
  error: string | null
  pending: boolean
  creating: boolean
}

interface MemoryApi {
  subscribe(listener: () => void): () => void
  getState(): MemoryStoreState
  open(): void
  close(): void
  reload(): void
  search(query: string, scope: string, type: string): void
  read(name: string): void
  create(fields: CreateFields): void
  archive(name: string): void
  restore(name: string): void
  resolveConflict(fields: {
    id: string
    resolution: string
    supersede?: string
    by?: string
    dismiss?: boolean
  }): void
  retryRebuilds(derivedNoteId?: string): void
  verify(name: string): void
  setPriority(name: string, priority: 'normal' | 'pinned' | 'user_explicit'): void
  setCreating(creating: boolean): void
}

interface CreateFields {
  name: string
  title: string
  description: string
  body: string
  type: MemoryFactWire['type']
  scope: MemoryFactWire['scope']
  activation: MemoryFactWire['activation']
  subjectKey: string
  volatility: '' | 'evergreen' | 'stable' | 'volatile'
  expiresAt: string
  keywords: string
  evidence: string
  importance: number
  confidence: string
  priority: 'normal' | 'pinned' | 'user_explicit'
}

const EMPTY: MemoryStoreState = {
  open: false,
  data: null,
  detail: null,
  search: null,
  error: null,
  pending: false,
  creating: false,
}

function createMemory(connection: ConnectionApi): MemoryApi {
  let state = EMPTY
  const listeners = new Set<() => void>()

  const set = (patch: Partial<MemoryStoreState>) => {
    state = { ...state, ...patch }
    for (const listener of [...listeners]) listener()
  }

  connection.onFrame(frame => {
    if (frame.type === 'memory/state') {
      const data = frame.payload as MemoryStatePayload
      const freshDetail = state.detail
        ? data.facts.find(fact => fact.id === state.detail?.id)
        : undefined
      const detail = state.detail && freshDetail
        ? { ...state.detail, ...freshDetail }
        : null
      set({ data, detail, error: null, pending: false })
    } else if (frame.type === 'memory/search') {
      set({
        search: frame.payload as MemorySearchPayload,
        error: null,
        pending: false,
      })
    } else if (frame.type === 'memory/fact') {
      set({
        detail: frame.payload as MemoryFactDetail,
        error: null,
        pending: false,
      })
    } else if (frame.type === 'memory/created') {
      set({ creating: false, error: null, pending: false })
    } else if (frame.type === 'memory/archived') {
      const archived = frame.payload as { id?: string; name?: string }
      const archivedId = archived.id || archived.name
      set({
        data: state.data && archivedId
          ? {
              ...state.data,
              facts: state.data.facts.filter(fact => fact.id !== archivedId),
            }
          : state.data,
        search: state.search && archivedId
          ? {
              ...state.search,
              hits: state.search.hits.filter(hit => hit.id !== archivedId),
            }
          : state.search,
        detail: null,
        error: null,
        pending: false,
      })
    } else if (
      frame.type === 'memory/restored' ||
      frame.type === 'memory/conflict-resolved' ||
      frame.type === 'memory/rebuild-retry' ||
      frame.type === 'memory/verified' ||
      frame.type === 'memory/priority'
    ) {
      set({ error: null, pending: false })
    } else if (frame.type === 'memory/error') {
      set({
        error: (frame.payload as { message: string }).message,
        pending: false,
      })
    }
  })

  return {
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    getState: () => state,
    open() {
      set({ open: true, error: null })
      connection.send({ type: 'memory/list' })
    },
    close() {
      set({ open: false })
    },
    reload() {
      set({ pending: true, error: null, search: null })
      connection.send({ type: 'memory/list' })
    },
    search(query, scope, type) {
      const text = query.trim()
      if (!text) {
        set({ search: null, pending: false })
        return
      }
      set({ pending: true, error: null })
      connection.send({
        type: 'memory/search',
        query: text,
        scope: scope === 'global' || scope === 'project' ? scope : undefined,
        memoryType:
          type === 'user' ||
          type === 'feedback' ||
          type === 'project' ||
          type === 'reference' ||
          type === 'constraint'
            ? type
            : undefined,
      })
    },
    read(name) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/read', name })
    },
    create(fields) {
      set({ pending: true, error: null })
      connection.send({
        type: 'memory/create',
        name: fields.name.trim(),
        title: fields.title.trim() || undefined,
        description: fields.description.trim(),
        body: fields.body,
        memoryType: fields.type,
        scope: fields.scope,
        activation: fields.activation,
        subjectKey: fields.subjectKey.trim() || undefined,
        volatility: fields.volatility || undefined,
        expiresAt: fields.expiresAt.trim() || undefined,
        keywords: fields.keywords
          .split(',')
          .map(item => item.trim())
          .filter(Boolean),
        evidence: fields.evidence
          .split(',')
          .map(item => item.trim())
          .filter(Boolean),
        importance: fields.importance,
        confidence: Number(fields.confidence),
        priority: fields.priority,
      })
    },
    archive(name) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/archive', name })
    },
    restore(name) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/restore', name })
    },
    resolveConflict(fields) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/conflict-resolve', ...fields })
    },
    retryRebuilds(derivedNoteId) {
      set({ pending: true, error: null })
      connection.send({
        type: 'memory/rebuild-retry',
        derivedNoteId,
      })
    },
    verify(name) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/verify', name })
    },
    setPriority(name, priority) {
      set({ pending: true, error: null })
      connection.send({ type: 'memory/priority', name, priority })
    },
    setCreating(creating) {
      set({ creating, error: null })
    },
  }
}

function MemoryToggle({ memory, state }: { memory: MemoryApi; state: RootProps['state'] }) {
  const local = useSyncExternalStore(memory.subscribe, memory.getState)
  if (!state.capabilities.includes(CAPABILITY_MEMORY_MANAGE)) return null

  return (
    <button
      type="button"
      className={`sidebar-toggle${local.open ? ' sidebar-toggle-active' : ''}`}
      title="持久记忆"
      onClick={local.open ? memory.close : memory.open}
    >
      <MemoryIcon />
    </button>
  )
}

function freshnessClass(freshness: MemoryFactWire['freshness']): string {
  return `memory-freshness memory-freshness-${freshness}`
}

function FactRow({
  fact,
  active,
  memory,
}: {
  fact: MemoryFactWire
  active: boolean
  memory: MemoryApi
}) {
  return (
    <button
      type="button"
      className={`memory-row${active ? ' memory-row-active' : ''}`}
      title={fact.description}
      onClick={() => memory.read(fact.id)}
    >
      <span className="memory-row-icon">
        <MemoryIcon />
      </span>
      <span className="memory-row-main">
        <span className="memory-row-title">{fact.title}</span>
        <span className="memory-row-description">{fact.description}</span>
        <span className="memory-row-meta">
          <span>{fact.type}</span>
          <span>{fact.scope}</span>
          <span className={freshnessClass(fact.freshness)}>{fact.freshness}</span>
          {fact.activation === 'pinned' && <span>pinned</span>}
          {fact.priorityHint && <span>{fact.priorityHint}</span>}
          <span>conf {fact.confidence.toFixed(2)}</span>
          <span>r{fact.revision}</span>
        </span>
      </span>
    </button>
  )
}

function FactDetail({ detail, memory }: { detail: MemoryFactDetail; memory: MemoryApi }) {
  return (
    <section className="memory-detail">
      <div className="memory-detail-head">
        <div>
          <h3>{detail.title}</h3>
          <code>{detail.name}</code>
        </div>
        <span className={freshnessClass(detail.freshness)}>{detail.freshness}</span>
      </div>
      <p className="memory-description">{detail.description}</p>
      <div className="memory-badges">
        <span>{detail.type}</span>
        <span>{detail.bucket}</span>
        <span>{detail.scope}</span>
        <span>{detail.activation}</span>
        <span>r{detail.revision}</span>
        <span>importance {detail.importance}</span>
        <span>confidence {detail.confidence.toFixed(2)}</span>
      </div>
      {detail.subjectKey && (
        <div className="memory-subject">
          <span>subject</span>
          <code>{detail.subjectKey}</code>
        </div>
      )}
      {detail.keywords.length > 0 && (
        <div className="memory-keywords">
          {detail.keywords.map(keyword => (
            <span key={keyword}>{keyword}</span>
          ))}
        </div>
      )}
      {detail.evidence.length > 0 && (
        <div className="memory-evidence">
          <span>Evidence</span>
          {detail.evidence.map(reference => (
            <code key={reference}>{reference}</code>
          ))}
        </div>
      )}
      {detail.sources && detail.sources.length > 0 && (
        <div className="memory-evidence">
          <span>Sources</span>
          {detail.sources.map(source => (
            <code key={`${source.kind}:${source.locator}`}>
              {source.kind}:{source.locator} · {source.status}
              {source.checkedAt ? ` · ${source.checkedAt}` : ''}
            </code>
          ))}
        </div>
      )}
      <pre className="memory-body">{detail.body}</pre>
      <div className="memory-detail-actions">
        {detail.freshness === 'archived' ? (
          <button
            type="button"
            title="恢复这条记忆"
            onClick={() => memory.restore(detail.id)}
          >
            <RestoreIcon />
            恢复
          </button>
        ) : (
          <>
            <label className="memory-priority-select" title="Bootstrap priority">
              <SlidersIcon />
              <select
                value={detail.priorityHint ?? 'normal'}
                onChange={event =>
                  memory.setPriority(
                    detail.id,
                    event.target.value as
                      | 'normal'
                      | 'pinned'
                      | 'user_explicit',
                  )
                }
              >
                <option value="normal">normal</option>
                <option value="pinned">pinned</option>
                <option value="user_explicit">user_explicit</option>
              </select>
            </label>
            <button
              type="button"
              title="确认这条记忆仍然有效"
              onClick={() => memory.verify(detail.id)}
            >
              <CheckIcon />
              验证
            </button>
            <button
              type="button"
              className="danger"
              title="归档这条记忆"
              onClick={() => memory.archive(detail.id)}
            >
              <ArchiveIcon />
              归档
            </button>
          </>
        )}
      </div>
    </section>
  )
}

function CreateMemoryForm({ memory, pending }: { memory: MemoryApi; pending: boolean }) {
  const [fields, setFields] = useState<CreateFields>({
    name: '',
    title: '',
    description: '',
    body: '',
    type: 'project',
    scope: 'project',
    activation: 'relevant',
    subjectKey: '',
    volatility: '',
    expiresAt: '',
    keywords: '',
    evidence: '',
    importance: 2,
    confidence: '0.7',
    priority: 'normal',
  })

  const patch = (value: Partial<CreateFields>) =>
    setFields(current => ({ ...current, ...value }))

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!fields.name.trim() || !fields.description.trim() || !fields.body.trim()) return
    memory.create(fields)
  }

  return (
    <form className="memory-create" onSubmit={submit}>
      <div className="memory-form-grid">
        <label>
          <span>名称</span>
          <input
            value={fields.name}
            placeholder="package-manager"
            onChange={event => patch({ name: event.target.value })}
          />
        </label>
        <label>
          <span>标题</span>
          <input
            value={fields.title}
            placeholder="Package manager"
            onChange={event => patch({ title: event.target.value })}
          />
        </label>
        <label>
          <span>类型</span>
          <select
            value={fields.type}
            onChange={event =>
              patch({ type: event.target.value as CreateFields['type'] })
            }
          >
            <option value="project">project</option>
            <option value="user">user</option>
            <option value="feedback">feedback</option>
            <option value="reference">reference</option>
            <option value="constraint">constraint</option>
          </select>
        </label>
        <label>
          <span>范围</span>
          <select
            value={fields.scope}
            onChange={event =>
              patch({ scope: event.target.value as CreateFields['scope'] })
            }
          >
            <option value="project">project</option>
            <option value="global">global</option>
          </select>
        </label>
        <label>
          <span>加载</span>
          <select
            value={fields.activation}
            onChange={event =>
              patch({
                activation: event.target.value as CreateFields['activation'],
              })
            }
          >
            <option value="relevant">relevant</option>
            <option value="pinned">pinned</option>
          </select>
        </label>
        <label>
          <span>Bootstrap 优先级</span>
          <select
            value={fields.priority}
            onChange={event =>
              patch({
                priority: event.target.value as CreateFields['priority'],
              })
            }
          >
            <option value="normal">normal</option>
            <option value="pinned">pinned</option>
            <option value="user_explicit">user_explicit</option>
          </select>
        </label>
        <label>
          <span>重要度</span>
          <select
            value={fields.importance}
            onChange={event => patch({ importance: Number(event.target.value) })}
          >
            <option value={1}>1</option>
            <option value={2}>2</option>
            <option value={3}>3</option>
          </select>
        </label>
        <label>
          <span>置信度</span>
          <input
            inputMode="decimal"
            value={fields.confidence}
            placeholder="0.7"
            onChange={event => patch({ confidence: event.target.value })}
          />
        </label>
      </div>
      <label className="memory-form-wide">
        <span>一句话摘要</span>
        <input
          value={fields.description}
          placeholder="This repository uses pnpm."
          onChange={event => patch({ description: event.target.value })}
        />
      </label>
      <label className="memory-form-wide">
        <span>正文</span>
        <textarea
          value={fields.body}
          placeholder="Run `pnpm install` and `pnpm test`."
          onChange={event => patch({ body: event.target.value })}
        />
      </label>
      <div className="memory-form-grid">
        <label>
          <span>Subject key</span>
          <input
            value={fields.subjectKey}
            placeholder="project.package_manager"
            onChange={event => patch({ subjectKey: event.target.value })}
          />
        </label>
        <label>
          <span>关键词</span>
          <input
            value={fields.keywords}
            placeholder="pnpm, install"
            onChange={event => patch({ keywords: event.target.value })}
          />
        </label>
        <label>
          <span>稳定性</span>
          <select
            value={fields.volatility}
            onChange={event =>
              patch({
                volatility: event.target.value as CreateFields['volatility'],
              })
            }
          >
            <option value="">默认</option>
            <option value="evergreen">evergreen</option>
            <option value="stable">stable</option>
            <option value="volatile">volatile</option>
          </select>
        </label>
        <label>
          <span>过期时间</span>
          <input
            value={fields.expiresAt}
            placeholder="2026-12-31"
            onChange={event => patch({ expiresAt: event.target.value })}
          />
        </label>
      </div>
      <label className="memory-form-wide">
        <span>证据引用</span>
        <input
          value={fields.evidence}
          placeholder="session:abc123, file:AGENTS.md, test:pnpm test"
          onChange={event => patch({ evidence: event.target.value })}
        />
      </label>
      <div className="memory-create-actions">
        <button type="button" onClick={() => memory.setCreating(false)}>
          取消
        </button>
        <button
          type="submit"
          className="primary"
          disabled={
            pending ||
            !fields.name.trim() ||
            !fields.description.trim() ||
            !fields.body.trim()
          }
        >
          {pending ? '等待审批…' : '创建'}
        </button>
      </div>
    </form>
  )
}

function DreamingStatus({
  status,
}: {
  status: NonNullable<MemoryStatePayload['dreaming']>
}) {
  if (!status.enabled) return null
  const counts = status.counts ?? {}
  const pending = (counts.pending ?? 0) + (counts.repair ?? 0)
  const running = (counts.running ?? 0) > 0 || status.busy
  const failed = counts.failed ?? 0
  const error = status.lastError || status.error || ''
  const success = status.lastSuccessAt
    ? new Date(status.lastSuccessAt * 1000).toLocaleString()
    : ''
  return (
    <div className="memory-dreaming">
      <span className={running ? 'memory-dreaming-dot active' : 'memory-dreaming-dot'} />
      <strong>Dreaming</strong>
      <span>{running ? '整理中' : pending > 0 ? `待处理 ${pending}` : '空闲'}</span>
      {failed > 0 && <span className="memory-dreaming-failed">失败 {failed}</span>}
      {status.provider && status.model && (
        <code>{status.provider}/{status.model}</code>
      )}
      <span>{status.semanticEnabled ? 'semantic' : 'lex+graph'}</span>
      {success && <span>上次成功 {success}</span>}
      {error && (
        <span className="memory-dreaming-error" title={error}>
          {error}
        </span>
      )}
    </div>
  )
}

function MaintenanceStatus({
  status,
  memory,
}: {
  status: NonNullable<MemoryStatePayload['maintenance']>
  memory: MemoryApi
}) {
  if (!status.enabled) return null
  const last = status.lastCheck ?? {}
  const staleNotes = last.staleNotes?.length ?? 0
  const pendingDerivations = last.pendingDerivations ?? 0
  const pendingRebuilds = last.pendingRebuilds ?? 0
  const failedRebuilds = last.failedRebuilds ?? 0
  const rebuilds = last.rebuilds ?? []
  const errorSources = last.errorSources ?? 0
  const error = status.lastError || last.error || ''
  return (
    <div className="memory-dreaming">
      <span className={status.busy ? 'memory-dreaming-dot active' : 'memory-dreaming-dot'} />
      <strong>维护</strong>
      <span>{status.busy ? '检查中' : '空闲'}</span>
      {staleNotes > 0 && (
        <span className="memory-dreaming-failed">过期 {staleNotes}</span>
      )}
      {pendingDerivations > 0 && (
        <span className="memory-dreaming-failed">
          待重建 {pendingDerivations}
        </span>
      )}
      {pendingRebuilds > 0 && (
        <span className="memory-dreaming-failed">
          重建队列 {pendingRebuilds}
        </span>
      )}
      {failedRebuilds > 0 && (
        <>
          <span className="memory-dreaming-failed">
            重建失败 {failedRebuilds}
          </span>
          <button
            type="button"
            onClick={() => memory.retryRebuilds()}
          >
            重试
          </button>
        </>
      )}
      {errorSources > 0 && (
        <span className="memory-dreaming-failed">
          检查错误 {errorSources}
        </span>
      )}
      {error && (
        <span className="memory-dreaming-error" title={error}>
          {error}
        </span>
      )}
      {rebuilds.length > 0 && (
        <div className="memory-rebuild-list">
          {rebuilds.map(rebuild => (
            <div className="memory-rebuild-row" key={rebuild.derivedNoteId}>
              <code>{rebuild.derivedNoteId}</code>
              <span>{rebuild.status} · {rebuild.attempts} 次</span>
              <span title={rebuild.lastError || rebuild.reason}>
                {rebuild.lastError || rebuild.reason}
              </span>
              {rebuild.status === 'failed' && (
                <button
                  type="button"
                  onClick={() => memory.retryRebuilds(rebuild.derivedNoteId)}
                >
                  重试
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function ConflictList({
  conflicts,
  memory,
}: {
  conflicts: NonNullable<MemoryStatePayload['conflicts']>
  memory: MemoryApi
}) {
  if (conflicts.length === 0) return null
  return (
    <div className="memory-conflicts">
      {conflicts.map(conflict => (
        <div className="memory-conflict" key={conflict.id}>
          <div className="memory-conflict-head">
            <strong>冲突</strong>
            {(conflict.details.notes ?? []).map(note => (
              <code key={note.note_id}>
                {note.note_id} r{note.revision}
                {note.evidence?.length
                  ? ` · evidence ${note.evidence.length}`
                  : ''}
              </code>
            ))}
            {(conflict.details.notes ?? []).length === 0 &&
              conflict.noteIds.map(noteId => (
                <code key={noteId}>{noteId}</code>
              ))}
          </div>
          <div>{conflict.reason}</div>
          {conflict.history && conflict.history.length > 0 && (
            <div className="memory-conflict-history">
              {conflict.history.slice(-3).map(event => (
                <code key={`${event.status}:${event.createdAt}`}>
                  {event.status} · {event.actor}
                  {event.resolution ? ` · ${event.resolution}` : ''}
                </code>
              ))}
            </div>
          )}
          <div className="memory-conflict-actions">
            <button
              type="button"
              onClick={() =>
                memory.resolveConflict({
                  id: conflict.id,
                  resolution: '保留双方，等待后续处理',
                })
              }
            >
              保留双方
            </button>
            {conflict.noteIds.length === 2 && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    memory.resolveConflict({
                      id: conflict.id,
                      resolution: `保留 ${conflict.noteIds[0]}`,
                      supersede: conflict.noteIds[1],
                      by: conflict.noteIds[0],
                    })
                  }
                >
                  保留 {conflict.noteIds[0]}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    memory.resolveConflict({
                      id: conflict.id,
                      resolution: `保留 ${conflict.noteIds[1]}`,
                      supersede: conflict.noteIds[0],
                      by: conflict.noteIds[1],
                    })
                  }
                >
                  保留 {conflict.noteIds[1]}
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() =>
                memory.resolveConflict({
                  id: conflict.id,
                  resolution: '用户忽略冲突',
                  dismiss: true,
                })
              }
            >
              忽略
            </button>
          </div>
        </div>
      ))}
    </div>
  )
}

function MemoryPanel({ memory, state }: { memory: MemoryApi; state: RootProps['state'] }) {
  const local = useSyncExternalStore(memory.subscribe, memory.getState)
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState('')
  const [type, setType] = useState('')
  const [showArchived, setShowArchived] = useState(false)

  if (!local.open || !state.capabilities.includes(CAPABILITY_MEMORY_MANAGE)) return null

  const facts = local.search
    ? local.search.hits
    : (
        showArchived
          ? local.data?.archivedFacts ?? []
          : local.data?.facts ?? []
      ).filter(
        fact =>
          (!scope || fact.scope === scope) &&
          (!type || fact.type === type),
      )

  return (
    <div className="dialog-backdrop" onClick={memory.close}>
      <div className="memory" onClick={event => event.stopPropagation()}>
        <div className="dialog-head">
          <MemoryIcon />
          <span>持久记忆</span>
          <span className="sidebar-spacer" />
          <button
            type="button"
            className="memory-add"
            title="新建记忆"
            onClick={() => memory.setCreating(!local.creating)}
          >
            <PlusIcon />
          </button>
          <button type="button" className="sidebar-toggle" title="关闭" onClick={memory.close}>
            ×
          </button>
        </div>

        {local.error && <div className="memory-error">{local.error}</div>}

        {local.creating ? (
          <CreateMemoryForm memory={memory} pending={local.pending} />
        ) : (
          <>
            <div className="memory-toolbar">
              <form
                className="memory-search"
                onSubmit={event => {
                  event.preventDefault()
                  memory.search(query, scope, type)
                }}
              >
                <SearchIcon />
                <input
                  value={query}
                  placeholder="搜索记忆"
                  onChange={event => setQuery(event.target.value)}
                />
              </form>
              <select value={scope} onChange={event => setScope(event.target.value)}>
                <option value="">全部范围</option>
                <option value="project">project</option>
                <option value="global">global</option>
              </select>
              <select value={type} onChange={event => setType(event.target.value)}>
                <option value="">全部类型</option>
                <option value="user">user</option>
                <option value="feedback">feedback</option>
                <option value="project">project</option>
                <option value="reference">reference</option>
                <option value="constraint">constraint</option>
              </select>
              <button type="button" onClick={memory.reload}>
                刷新
              </button>
              <button
                type="button"
                className={showArchived ? 'active' : ''}
                onClick={() => {
                  setShowArchived(value => !value)
                  memory.reload()
                }}
              >
                {showArchived ? '活动记忆' : '已归档'}
              </button>
            </div>

            {local.data?.dreaming && (
              <DreamingStatus status={local.data.dreaming} />
            )}
            {local.data?.maintenance && (
              <MaintenanceStatus
                status={local.data.maintenance}
                memory={memory}
              />
            )}
            {local.data?.conflicts && (
              <ConflictList
                conflicts={local.data.conflicts}
                memory={memory}
              />
            )}
            {local.data?.warnings.map(warning => (
              <div className="memory-warning" key={warning}>
                {warning}
              </div>
            ))}
            {local.data?.quality?.map(issue => (
              <div
                className={issue.blocking ? 'memory-error' : 'memory-warning'}
                key={`${issue.left}:${issue.right}:${issue.kind}`}
              >
                {issue.message}
              </div>
            ))}

            <div className="memory-content">
              <div className="memory-list">
                {facts.map(fact => (
                  <FactRow
                    key={fact.id}
                    fact={fact}
                    active={local.detail?.id === fact.id}
                    memory={memory}
                  />
                ))}
                {facts.length === 0 && (
                  <div className="explorer-empty">
                    {local.search ? '没有匹配的记忆' : '还没有保存记忆'}
                  </div>
                )}
              </div>
              <div className="memory-detail-wrap">
                {local.detail ? (
                  <FactDetail detail={local.detail} memory={memory} />
                ) : (
                  <div className="memory-detail-empty">
                    <MemoryIcon />
                    <span>选择一条记忆查看正文</span>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

export const memoryPlugin: Plugin = {
  name: 'memory',
  inject: ['connection', 'slots'],
  apply(ctx) {
    const memory = createMemory(ctx.connection)

    ctx.effect(() =>
      ctx.slots.inject('shell.head-actions', () =>
        ctx.slots.register('shell.head-actions', {
          id: 'memory-toggle',
          component: (props: RootProps) => (
            <MemoryToggle memory={memory} state={props.state} />
          ),
        }),
      ),
    )
    ctx.effect(() =>
      ctx.slots.inject('app.overlay', () =>
        ctx.slots.register('app.overlay', {
          id: 'memory-panel',
          component: (props: RootProps) => (
            <MemoryPanel memory={memory} state={props.state} />
          ),
        }),
      ),
    )
  },
}
