import { describe, expect, it } from 'vitest'
import type { Citation } from './api'
import {
  balanceCitationRows,
  citationReasonLabel,
  partitionCitations,
  planCitationMove,
  removeActionForCitation,
} from './citationSelection'

const citation = (id: string, rank: number): Citation => ({
  id,
  publication_number: id,
  title: id,
  url: '',
  pdf_url: '',
  snapshot_path: '',
  retrieved_at: '',
  abstract: '',
  source: 'anysearch',
  added_by: 'search',
  rank,
  decision: 'undecided',
})

describe('citation selection', () => {
  it('promotes a backup into the next selected position', () => {
    const items = [citation('a', 0), citation('b', 1), citation('c', 900)]

    const updates = planCitationMove(items, 'c', 'promote')

    expect(updates.find(x => x.id === 'c')).toEqual({
      id: 'c',
      rank: 2,
      expected_rank: 900,
    })
  })

  it('replaces the last selected citation when eight are already selected', () => {
    const items = [
      ...Array.from({ length: 8 }, (_, i) => citation(`p${i}`, i)),
      citation('backup', 900),
    ]

    const updates = planCitationMove(items, 'backup', 'promote')

    expect(updates.find(x => x.id === 'backup')?.rank).toBe(7)
    expect(updates.find(x => x.id === 'p7')?.rank).toBe(900)
  })

  it('demotes a selected citation instead of deleting it', () => {
    const items = [citation('a', 0), citation('b', 1), citation('c', 900)]

    const updates = planCitationMove(items, 'a', 'demote')

    expect(updates.find(x => x.id === 'a')?.rank).toBe(900)
    expect(updates.find(x => x.id === 'b')?.rank).toBe(0)
  })

  it('uses delete only for backup-card removal', () => {
    expect(removeActionForCitation(false)).toBe('demote')
    expect(removeActionForCitation(true)).toBe('delete')
  })

  it('shows an honest fallback label for a manually promoted citation', () => {
    expect(citationReasonLabel('manual', {}, new Set(), false)).toBe('人工选入精选')
    expect(citationReasonLabel('ai', {}, new Set(['ai']), false)).toBe('智能筛选入选')
    expect(citationReasonLabel('backup', {}, new Set(), true)).toBe('')
  })

  it('keeps an AI reason visible after a selected citation moves to backup', () => {
    expect(citationReasonLabel('ai', { ai: '原筛选理由' }, new Set(['ai']), true)).toBe('原筛选理由')
  })

  it.each([
    [5, [4, 1]],
    [6, [4, 2]],
    [7, [4, 3]],
    [8, [4, 4]],
  ])('balances %i selected cards as %j', (count, expected) => {
    const rows = balanceCitationRows(Array.from({ length: count }, (_, i) => i))

    expect(rows.map(row => row.length)).toEqual(expected)
  })

  it('keeps only the first eight low-rank citations selected', () => {
    const items = Array.from({ length: 9 }, (_, i) => citation(`p${i}`, i))

    const { picked, backup } = partitionCitations(items)

    expect(picked).toHaveLength(8)
    expect(backup.map(x => x.id)).toEqual(['p8'])
  })
})
