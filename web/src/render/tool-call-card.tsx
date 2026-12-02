import { useState, type ReactNode } from 'react'
import type { ToolCard } from '../model/state'
import { ChevronIcon, toolIcon } from '../icons'

interface ToolPresentation {
  label: string
  variant: 'read' | 'write' | 'shell' | 'search' | 'memory' | 'other'
  summary: string
}

function presentation(card: ToolCard): ToolPresentation {
  const name = card.name.toLowerCase()
  const args =
    card.args && typeof card.args === 'object'
      ? (card.args as Record<string, unknown>)
      : {}
  const value = (...keys: string[]): string => {
    for (const key of keys) {
      const item = args[key]
      if (typeof item === 'string' && item) return item
    }
    return ''
  }

  if (name === 'read_file') {
    return { label: '读取文件', variant: 'read', summary: value('path') }
  }
  if (name === 'write_file') {
    return { label: '写入文件', variant: 'write', summary: value('path') }
  }
  if (name === 'edit') {
    return { label: '编辑文件', variant: 'write', summary: value('path') }
  }
  if (name === 'apply_patch') {
    return { label: '应用补丁', variant: 'write', summary: value('patch') }
  }
  if (name === 'delete_file') {
    return { label: '删除文件', variant: 'write', summary: value('path') }
  }
  if (name === 'bash' || name === 'powershell') {
    return { label: '执行命令', variant: 'shell', summary: value('command') }
  }
  if (name === 'grep') {
    return { label: '搜索代码', variant: 'search', summary: value('pattern', 'query') }
  }
  if (name === 'glob') {
    return { label: '匹配文件', variant: 'search', summary: value('pattern') }
  }
  if (name === 'memory') {
    return {
      label: '记忆检索',
      variant: 'memory',
      summary: value('query', 'note_id', 'operation'),
    }
  }
  if (name === 'git_diff') {
    return { label: '查看变更', variant: 'read', summary: value('mode') }
  }

  let fallback = ''
  const record =
    card.args && typeof card.args === 'object'
      ? (card.args as Record<string, unknown>)
      : {}
  for (const key of ['command', 'path', 'file_path', 'pattern', 'query']) {
    const item = record[key]
    if (typeof item === 'string' && item) {
      fallback = item
      break
    }
  }
  return { label: card.name, variant: 'other', summary: fallback }
}

interface Props {
  card: ToolCard
  /** 默认输出；插件可以传更贴合工具的内容。 */
  children?: ReactNode
}

/** 工具调用卡片：标题行 + 可折叠输出。运行中默认展开，完成后默认收起。 */
export function ToolCallCard({ card, children }: Props) {
  const [open, setOpen] = useState(card.status !== 'done')
  const Icon = toolIcon(card.name)
  const detail = presentation(card)
  const statusLabel =
    card.status === 'running'
      ? '运行中'
      : card.status === 'error'
        ? '失败'
        : card.status === 'cancelled'
          ? '已取消'
          : null

  return (
    <div
      className={`tool-card tool-status-${card.status} tool-variant-${detail.variant}`}
      data-tool={card.name}
      data-status={card.status}
    >
      <button
        type="button"
        className="tool-head"
        aria-expanded={open}
        onClick={() => setOpen(value => !value)}
      >
        <span className="tool-icon">
          <Icon />
        </span>
        <span className="tool-action">{detail.label}</span>
        {detail.summary && (
          <span className="tool-summary" title={detail.summary}>
            {detail.summary}
          </span>
        )}
        <span className="tool-name">{card.name}</span>
        <span className="tool-spacer" />
        {statusLabel && (
          <span className={`tool-badge tool-badge-${card.status}`}>
            {statusLabel}
          </span>
        )}
        {card.durationMs !== undefined && <span className="tool-time">{card.durationMs}ms</span>}
        <ChevronIcon className={`tool-chevron${open ? ' tool-chevron-open' : ''}`} />
      </button>

      {open && (
        <div className="tool-body">
          {children ?? (
            <pre className="tool-output">
              {card.content ?? card.partial ?? '…'}
            </pre>
          )}
        </div>
      )}
    </div>
  )
}
