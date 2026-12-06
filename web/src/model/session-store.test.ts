import { describe, expect, it } from 'vitest'
import { SessionStore } from './session-store'

describe('SessionStore pending queue', () => {
  it('clears pending messages when the connection closes', () => {
    const store = new SessionStore()
    store.apply({
      seq: 1,
      type: 'session/queue_state',
      payload: {
        id: 'steer-1',
        delivery: 'steer',
        status: 'queued',
        text: 'change',
      },
    })

    expect(store.getSnapshot().pendingUserMessages).toHaveLength(1)

    store.setConnection('closed')

    expect(store.getSnapshot().pendingUserMessages).toEqual([])
  })
})
