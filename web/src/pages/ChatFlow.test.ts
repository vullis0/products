import { describe, expect, it } from 'vitest'
import { isFlowNodeReachable } from './Chat'

describe('workflow navigation reachability', () => {
  it('allows returning to search when search data exists even if disclosure status is stale', () => {
    expect(isFlowNodeReachable(1, {
      disclosure: { status: 'not_started' },
      search: { status: 'ready_for_review' },
    }, 8)).toBe(true)
  })
})
