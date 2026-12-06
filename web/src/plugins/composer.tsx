import { useEffect, useRef, useState } from 'react'
import type { Plugin } from '@deepseek-ai/cordis'
import {
  CAPABILITY_APPROVAL_MANAGE,
  CAPABILITY_SESSION_FOLLOW_UP,
  CAPABILITY_SESSION_STEER,
  type ApprovalModeWire,
  type ModelInfo,
} from '../protocol/frames'
import type { RootProps } from '../render/types'
import {
  CheckIcon,
  ChevronIcon,
  FileIcon,
  PencilIcon,
  SendIcon,
  StopIcon,
} from '../icons'

const MAX_HEIGHT = 200

const APPROVAL_OPTIONS: readonly {
  id: ApprovalModeWire
  label: string
  description: string
  Icon: typeof FileIcon
}[] = [
  {
    id: 'read-only',
    label: '只读',
    description: '只允许读取与检索；写操作和命令直接拒绝',
    Icon: FileIcon,
  },
  {
    id: 'ask',
    label: '每次确认',
    description: '写操作和命令逐次请求批准',
    Icon: PencilIcon,
  },
  {
    id: 'auto',
    label: '自动批准',
    description: '自动放行原本需要确认的操作；危险边界仍然拒绝',
    Icon: CheckIcon,
  },
]

function ApprovalSelect({
  mode,
  disabled,
  onSelect,
}: {
  mode: ApprovalModeWire
  disabled: boolean
  onSelect(mode: ApprovalModeWire): void
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const current = APPROVAL_OPTIONS.find(option => option.id === mode) ?? APPROVAL_OPTIONS[1]
  const CurrentIcon = current.Icon

  useEffect(() => {
    if (!open) return
    const close = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [open])

  return (
    <div className="model-select approval-select" ref={root}>
      <button
        type="button"
        className={`model-trigger${open ? ' model-trigger-open' : ''}`}
        title={disabled ? '生成中不能切换审批模式' : current.description}
        aria-label={`访问模式，当前：${current.label}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen(value => !value)}
      >
        <CurrentIcon className="model-kind-icon" />
        <span className="model-name">{current.label}</span>
        <ChevronIcon className="model-chevron" />
      </button>

      {open && (
        <div className="model-menu approval-menu" role="listbox">
          {APPROVAL_OPTIONS.map(option => {
            const Icon = option.Icon
            const active = option.id === mode
            return (
              <button
                key={option.id}
                type="button"
                role="option"
                aria-selected={active}
                className={`model-option${active ? ' model-option-active' : ''}`}
                onClick={() => {
                  setOpen(false)
                  if (!active) onSelect(option.id)
                }}
              >
                <Icon className="model-option-kind" />
                <span className="model-option-main">
                  <span className="model-option-name">{option.label}</span>
                  <span className="model-option-sub">{option.description}</span>
                </span>
                {active && <CheckIcon className="model-check" />}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

/** 模型选择器：贴在输入框左下的触发器 + 向上展开的列表。 */
function ModelSelect({
  models,
  activeId,
  label,
  disabled,
  onSelect,
}: {
  models: ModelInfo[]
  activeId: string | null
  label: string
  disabled: boolean
  onSelect(id: string): void
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const [primary, ...providerParts] = label.split(' · ')
  const provider = providerParts.join(' · ')

  useEffect(() => {
    if (!open) return
    const close = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [open])

  return (
    <div className="model-select" ref={root}>
      <button
        type="button"
        className={`model-trigger${open ? ' model-trigger-open' : ''}`}
        title={disabled ? '生成中不能切换模型' : '切换模型'}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen(value => !value)}
      >
        <span className="model-name" title={label}>
          <span className="model-primary">{primary}</span>
          {provider && <span className="model-provider"> · {provider}</span>}
        </span>
        <ChevronIcon className="model-chevron" />
      </button>

      {open && (
        <div className="model-menu" role="listbox">
          {models.map(model => {
            const active = model.id === activeId
            return (
              <button
                key={model.id}
                type="button"
                role="option"
                aria-selected={active}
                className={`model-option${active ? ' model-option-active' : ''}`}
                onClick={() => {
                  setOpen(false)
                  if (!active) onSelect(model.id)
                }}
              >
                <span className="model-option-main">
                  <span className="model-option-name">{model.name}</span>
                  <span className="model-option-sub">
                    {model.provider} · {model.model}
                  </span>
                </span>
                {active && <CheckIcon className="model-check" />}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

function ComposerBlock({ state, actions }: RootProps) {
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const running = state.status === 'running'
  const offline = state.connection !== 'open'
  const canSteer = state.capabilities.includes(CAPABILITY_SESSION_STEER)
  const canFollowUp = state.capabilities.includes(CAPABILITY_SESSION_FOLLOW_UP)
  const canQueue = running && (canSteer || canFollowUp)

  const resize = () => {
    const element = input.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, MAX_HEIGHT)}px`
  }

  const submit = () => {
    const value = text.trim()
    if (!value || offline) return
    if (running) {
      if (!canSteer) return
      actions.steer(value)
    } else {
      actions.prompt(value)
    }
    setText('')
    requestAnimationFrame(() => {
      resize()
      input.current?.focus()
    })
  }

  const submitFollowUp = () => {
    const value = text.trim()
    if (!value || offline || !running || !canFollowUp) return
    actions.followUp(value)
    setText('')
    requestAnimationFrame(() => {
      resize()
      input.current?.focus()
    })
  }

  return (
    <form
      className="composer"
      onSubmit={event => {
        event.preventDefault()
        submit()
      }}
    >
      <textarea
        ref={input}
        value={text}
        rows={1}
        placeholder={
          offline
            ? '连接中…'
            : running
              ? canQueue
                ? '运行中：Enter 立即修正，Ctrl/⌘+Enter 完成后执行'
                : '当前后端不支持运行中消息'
              : '给 Gradus 发送消息…'
        }
        onChange={event => {
          setText(event.target.value)
          resize()
        }}
        onKeyDown={event => {
          if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
          event.preventDefault()
          if (running && (event.ctrlKey || event.metaKey)) {
            submitFollowUp()
          } else {
            submit()
          }
        }}
      />

      <div className="composer-bar">
        <div className="composer-meta">
          {state.capabilities.includes(CAPABILITY_APPROVAL_MANAGE) && (
            <ApprovalSelect
              mode={state.approvalMode}
              disabled={running || offline}
              onSelect={actions.setApprovalMode}
            />
          )}
          <ModelSelect
            models={state.models}
            activeId={state.activeModelId}
            label={state.model?.name ?? '模型'}
            disabled={running || state.models.length === 0}
            onSelect={actions.selectModel}
          />
          <span className="composer-hint">
            {running && canQueue
              ? 'Enter 立即修正 · Ctrl/⌘+Enter 完成后执行'
              : 'Enter 发送 · Shift+Enter 换行'}
          </span>
        </div>
        <div className="composer-actions">
          {running && canFollowUp && (
            <button
              type="button"
              className="composer-secondary"
              title="当前任务完成后执行"
              onClick={submitFollowUp}
              disabled={offline || text.trim() === ''}
            >
              完成后执行
            </button>
          )}
          {running && canSteer && (
            <button
              type="submit"
              className="round round-primary"
              title="立即修正当前任务"
              disabled={offline || text.trim() === ''}
            >
              <SendIcon />
            </button>
          )}
          {running ? (
            <button type="button" className="round" title="停止" onClick={actions.cancel}>
              <StopIcon />
            </button>
          ) : (
            <button
              type="submit"
              className="round round-primary"
              title="发送"
              disabled={offline || text.trim() === ''}
            >
              <SendIcon />
            </button>
          )}
        </div>
      </div>
      {state.pendingUserMessages.length > 0 && (
        <div className="pending-messages" aria-live="polite">
          {state.pendingUserMessages.map(item => (
            <div className="pending-message" key={item.id}>
              <span className="pending-message-label">
                {item.delivery === 'steer' ? '待处理 · 立即修正' : '待处理 · 完成后执行'}
              </span>
              <span className="pending-message-text">{item.text}</span>
            </div>
          ))}
        </div>
      )}
      {state.queueNotice && (
        <div className="queue-notice" role="status">
          {state.queueNotice.status === 'dropped' ? '未执行' : '未排队'}
          ：{state.queueNotice.text || state.queueNotice.reason || '消息未送达'}
        </div>
      )}
    </form>
  )
}

export const composerPlugin: Plugin = {
  name: 'composer',
  inject: ['slots'],
  apply(ctx) {
    ctx.effect(() =>
      ctx.slots.inject('shell.blocks', () =>
        ctx.slots.register('shell.blocks', {
          id: 'composer',
          order: 30,
          component: ComposerBlock,
        }),
      ),
    )
  },
}
