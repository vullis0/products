import { describe, expect, it } from 'vitest'
import { FINAL_HISTORY_STEPS } from '../pages/Chat'
import { MORE_PANEL_KINDS } from './TopFlowNav'

describe('final workflow auxiliary navigation', () => {
  it('shows only final-draft versions in history', () => {
    expect(FINAL_HISTORY_STEPS.map(step => step.name)).toEqual(['final_draft'])
    expect(FINAL_HISTORY_STEPS.map(step => step.label)).toEqual(['专利终稿'])
  })

  it('does not expose the relocated flowchart panel in More', () => {
    expect(MORE_PANEL_KINDS).toEqual(['history', 'library', 'refs', 'novelty'])
  })
})
