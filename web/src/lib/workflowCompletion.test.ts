import { describe, expect, it } from 'vitest'
import { completedWorkflowView, isCommittedSearchEvent } from './workflowCompletion'

describe('workflow completion gates', () => {
  it('does not treat the provider-level done event as a committed search', () => {
    expect(isCommittedSearchEvent({ step: 'done', total_hits: 9 })).toBe(false)
  })

  it('treats only the final persisted result event as a committed search', () => {
    expect(isCommittedSearchEvent({ step: 'result', citations: [{ id: 'a' }] })).toBe(true)
  })

  it('does not navigate for failed search or incomplete comparison tools', () => {
    expect(completedWorkflowView([
      { tools: [{ name: 'run_search', result: '[检索失败] upstream timeout' }] },
      { tools: [{ name: 'run_comparison', result: JSON.stringify({ complete: false }) }] },
    ])).toBeNull()
  })

  it('opens search only after the successful search result exists', () => {
    expect(completedWorkflowView([
      { tools: [{ name: 'run_search', result: '检索完成：本次命中 9 篇，当前对比集 8 篇。' }] },
    ])).toBe('search')
  })

  it('prefers a fully completed comparison over an earlier search', () => {
    expect(completedWorkflowView([
      { tools: [{ name: 'run_search', result: '检索完成：本次命中 9 篇，当前对比集 8 篇。' }] },
      { tools: [{ name: 'run_comparison', result: JSON.stringify({ complete: true, expected_patents: 8, completed_patents: 8 }) }] },
    ])).toBe('comparison')
  })
})
