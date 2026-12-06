import { describe, expect, it } from 'vitest'
import type { Frame } from '../protocol/frames'
import { applyEvent, reduce } from './reduce'
import { initialState } from './state'

const frame = (type: string, payload: unknown): Frame => ({ seq: 1, type, payload })

describe('usage/state', () => {
  it('folds session totals into state', () => {
    const frame = {
      seq: 3,
      type: 'usage/state',
      payload: {
        turns: 3,
        inputTokens: 14146,
        outputTokens: 142,
        cacheReadTokens: 8192,
        cacheWriteTokens: 0,
      },
    }

    const next = reduce(initialState(), frame)

    expect(next.usage).toEqual(frame.payload)
  })
})

describe('reduce', () => {
  it('快照替换整份状态', () => {
    const state = reduce(
      initialState(),
      frame('session/snapshot', {
        protocolVersion: 2,
        capabilities: [],
        messages: [{ id: 'm1', role: 'user', text: 'hi' }],
        status: 'idle',
        tools: ['bash'],
        sandbox: { backend: 'restricted', warning: 'network NOT isolated' },
      }),
    )
    expect(state.connection).toBe('open')
    expect(state.messages).toHaveLength(1)
    expect(state.sandbox.backend).toBe('restricted')
  })

  it('快照保留历史消息里的工具卡片', () => {
    const state = reduce(
      initialState(),
      frame('session/snapshot', {
        protocolVersion: 2,
        capabilities: [],
        messages: [
          {
            id: 'm1',
            role: 'assistant',
            text: '',
            tools: [
              {
                id: 'call-1',
                name: 'read_file',
                args: { path: 'README.md' },
                status: 'done',
                partial: '',
                content: 'NON_MEMORY_WORKSPACE_OK',
              },
            ],
          },
        ],
        status: 'idle',
        tools: ['read_file'],
        sandbox: { backend: 'restricted', warning: null },
      }),
    )

    expect(state.messages[0].tools?.[0]).toEqual({
      id: 'call-1',
      name: 'read_file',
      args: { path: 'README.md' },
      status: 'done',
      partial: '',
      content: 'NON_MEMORY_WORKSPACE_OK',
    })
  })

  it('快照和批准状态帧同步审批模式', () => {
    let state = reduce(
      initialState(),
      frame('session/snapshot', {
        protocolVersion: 2,
        capabilities: ['approval/manage'],
        messages: [],
        status: 'idle',
        tools: [],
        sandbox: { backend: 'restricted', warning: null },
        approvalMode: 'read-only',
      }),
    )
    expect(state.approvalMode).toBe('read-only')

    state = reduce(state, frame('approval/state', { mode: 'auto' }))
    expect(state.approvalMode).toBe('auto')
  })

  it('并行批次的工具更新按 id 归属，不落到最后一张卡片', () => {
    let state = applyEvent(initialState(), { type: 'agent/start' })
    state = applyEvent(state, { type: 'turn/start', turn: 0 })
    state = applyEvent(state, {
      type: 'tool/start',
      call: { id: 'a', name: 'bash', args: {} },
    })
    state = applyEvent(state, {
      type: 'tool/start',
      call: { id: 'b', name: 'bash', args: {} },
    })
    state = applyEvent(state, { type: 'tool/update', id: 'a', partial: 'x' })
    state = applyEvent(state, { type: 'tool/update', id: 'b', partial: 'y' })

    const [a, b] = state.turns[0].tools
    expect(a.partial).toBe('x')
    expect(b.partial).toBe('y')
  })

  it('同一输入重复应用得到相同结果', () => {
    const events = [
      frame('agent/event', { type: 'agent/start' }),
      frame('agent/event', { type: 'turn/start', turn: 0 }),
      frame('agent/event', { type: 'assistant/delta', text: 'hello' }),
      frame('agent/event', {
        type: 'agent/done',
        usage: { inputTokens: 1, outputTokens: 2 },
        turns: 1,
        stopReason: 'stop',
      }),
    ]
    const once = events.reduce(reduce, initialState())
    const twice = events.reduce(reduce, initialState())
    expect(once).toEqual(twice)
  })

  it('session/message 按 id 去重', () => {
    const message = { id: 'u1', role: 'user' as const, text: 'hi' }
    let state = reduce(initialState(), frame('session/message', message))
    state = reduce(state, frame('session/message', message))
    expect(state.messages).toHaveLength(1)
  })

  it('无关帧保持同一个引用', () => {
    const state = initialState()
    expect(reduce(state, frame('unknown/type', {}))).toBe(state)
  })

  it('中止回到就绪，未完成的工具标为已取消', () => {
    let state = applyEvent(initialState(), { type: 'agent/start' })
    state = applyEvent(state, { type: 'turn/start', turn: 0 })
    state = applyEvent(state, {
      type: 'tool/start',
      call: { id: 'a', name: 'bash', args: {} },
    })
    state = applyEvent(state, { type: 'agent/error', kind: 'aborted', message: 'cancelled' })

    expect(state.status).toBe('idle')
    expect(state.error).toBeNull()
    expect(state.turns[0].tools[0].status).toBe('cancelled')
  })

  it('保留截断的终止原因，供界面显示未完成状态', () => {
    let state = applyEvent(initialState(), { type: 'agent/start' })
    state = applyEvent(state, {
      type: 'agent/done',
      usage: { inputTokens: 10, outputTokens: 8192 },
      turns: 1,
      stopReason: 'length',
    })

    expect(state.status).toBe('idle')
    expect(state.lastStopReason).toBe('length')
  })

  it('新消息到达前，上一轮助手文本先并入历史', () => {
    let state = applyEvent(initialState(), { type: 'agent/start' })
    state = applyEvent(state, { type: 'turn/start', turn: 0 })
    state = applyEvent(state, { type: 'assistant/delta', text: '第一轮' })
    state = reduce(state, frame('session/message', { id: 'u1', role: 'user', text: '第二个问题' }))

    expect(state.messages.map(message => message.text)).toEqual(['第一轮', '第二个问题'])
    expect(state.turns).toHaveLength(0)
  })

  it('新消息到达前，工具卡片也并入历史', () => {
    let state = applyEvent(initialState(), { type: 'agent/start' })
    state = applyEvent(state, { type: 'turn/start', turn: 0 })
    state = applyEvent(state, {
      type: 'tool/start',
      call: { id: 'call-1', name: 'read_file', args: { path: 'README.md' } },
    })
    state = applyEvent(state, {
      type: 'tool/end',
      id: 'call-1',
      result: { content: 'NON_MEMORY_WORKSPACE_OK', isError: false },
    })
    state = reduce(state, frame('session/message', { id: 'u1', role: 'user', text: 'next' }))

    expect(state.messages[0]).toMatchObject({
      role: 'assistant',
      tools: [
        {
          id: 'call-1',
          name: 'read_file',
          status: 'done',
          content: 'NON_MEMORY_WORKSPACE_OK',
        },
      ],
    })
    expect(state.turns).toHaveLength(0)
  })

  it('一轮结束后清掉残留审批', () => {
    let state = reduce(initialState(), frame('interaction/confirm', { id: 'c1', question: 'ok?' }))
    expect(state.pendingConfirm).not.toBeNull()

    state = reduce(state, frame('session/status', { status: 'idle' }))
    expect(state.pendingConfirm).toBeNull()
  })

  it('queued pending 消息按 id 幂等更新', () => {
    const payload = {
      id: 'steer-1',
      delivery: 'steer',
      status: 'queued',
      text: '不要修改测试',
    }

    let state = reduce(initialState(), frame('session/queue_state', payload))
    state = reduce(state, frame('session/queue_state', payload))

    expect(state.pendingUserMessages).toEqual([payload])
    expect(state.messages).toHaveLength(0)
  })

  it('consumed 帧移除 pending，正式消息由 session/message 落历史', () => {
    let state = reduce(
      initialState(),
      frame('session/queue_state', {
        id: 'follow-1',
        delivery: 'follow_up',
        status: 'queued',
        text: '完成后补测试',
      }),
    )
    state = reduce(
      state,
      frame('session/queue_state', {
        id: 'follow-1',
        delivery: 'follow_up',
        status: 'consumed',
        text: '完成后补测试',
      }),
    )
    expect(state.pendingUserMessages).toEqual([])
    expect(state.messages).toHaveLength(0)

    state = reduce(
      state,
      frame('session/message', {
        id: 'follow-1',
        role: 'user',
        text: '完成后补测试',
      }),
    )
    expect(state.messages.at(-1)).toMatchObject({
      id: 'follow-1',
      role: 'user',
      text: '完成后补测试',
    })
  })

  it('dropped 和 rejected 不进入正式历史', () => {
    let state = reduce(
      initialState(),
      frame('session/queue_state', {
        id: 'steer-1',
        delivery: 'steer',
        status: 'queued',
        text: '修正',
      }),
    )
    state = reduce(
      state,
      frame('session/queue_state', {
        id: 'steer-1',
        delivery: 'steer',
        status: 'dropped',
        text: '修正',
        reason: 'run_finished',
      }),
    )

    expect(state.pendingUserMessages).toEqual([])
    expect(state.messages).toHaveLength(0)
    expect(state.queueNotice).toMatchObject({
      status: 'dropped',
      reason: 'run_finished',
    })

    state = reduce(
      state,
      frame('session/queue_state', {
        id: 'reject-1',
        delivery: 'follow_up',
        status: 'rejected',
        reason: 'not_running',
      }),
    )
    expect(state.pendingUserMessages).toEqual([])
    expect(state.queueNotice).toMatchObject({
      status: 'rejected',
      reason: 'not_running',
    })
  })

  it('snapshot 和 idle 状态清空 pending queue', () => {
    let state = reduce(
      initialState(),
      frame('session/queue_state', {
        id: 'steer-1',
        delivery: 'steer',
        status: 'queued',
        text: '修正',
      }),
    )
    state = reduce(state, frame('session/status', { status: 'idle' }))
    expect(state.pendingUserMessages).toEqual([])

    state = reduce(
      state,
      frame('session/queue_state', {
        id: 'steer-2',
        delivery: 'steer',
        status: 'queued',
        text: '再次修正',
      }),
    )
    state = reduce(
      state,
      frame('session/snapshot', {
        protocolVersion: 2,
        capabilities: ['session/steer'],
        messages: [],
        status: 'idle',
        tools: [],
        sandbox: { backend: 'restricted', warning: null },
      }),
    )
    expect(state.pendingUserMessages).toEqual([])
  })
})
