import type { Citation, CitationRankUpdate } from './api'

export type CitationMove = 'promote' | 'demote'
export type CitationRemoveAction = 'delete' | 'demote'

export function partitionCitations(citations: Citation[], limit = 8) {
  const ordered = citations
    .map((citation, index) => ({ citation, index }))
    .sort((a, b) => ((a.citation.rank ?? 0) - (b.citation.rank ?? 0)) || (a.index - b.index))
    .map(x => x.citation)
  const picked = ordered.filter(c => (c.rank ?? 0) < 900).slice(0, limit)
  const pickedIds = new Set(picked.map(c => c.id))

  return {
    picked,
    backup: ordered.filter(c => !pickedIds.has(c.id)),
  }
}

export function planCitationMove(
  citations: Citation[],
  targetId: string,
  move: CitationMove,
): CitationRankUpdate[] {
  const { picked, backup } = partitionCitations(citations)
  const target = citations.find(c => c.id === targetId)
  if (!target) return []

  let nextPicked = picked.filter(c => c.id !== targetId)
  let nextBackup = backup.filter(c => c.id !== targetId)

  if (move === 'promote') {
    if (!backup.some(c => c.id === targetId)) return []
    if (nextPicked.length >= 8) {
      const displaced = nextPicked.pop()
      if (displaced) nextBackup = [displaced, ...nextBackup]
    }
    nextPicked = [...nextPicked, target]
  } else {
    if (!picked.some(c => c.id === targetId)) return []
    nextBackup = [target, ...nextBackup]
  }

  return [
    ...nextPicked.map((c, rank) => ({ id: c.id, rank, expected_rank: c.rank })),
    ...nextBackup.map((c, index) => ({
      id: c.id,
      rank: 900 + index,
      expected_rank: c.rank,
    })),
  ]
}

export function removeActionForCitation(isBackup: boolean): CitationRemoveAction {
  return isBackup ? 'delete' : 'demote'
}

export function citationReasonLabel(
  citationId: string,
  reasons: Record<string, string>,
  rankedIds: Set<string>,
  isBackup: boolean,
): string {
  if (isBackup) return reasons[citationId] || ''
  return reasons[citationId] || (rankedIds.has(citationId) ? '智能筛选入选' : '人工选入精选')
}

export function balanceCitationRows<T>(items: T[]): T[][] {
  const rowSize = 4
  const rows: T[][] = []
  for (let start = 0; start < items.length; start += rowSize) {
    rows.push(items.slice(start, start + rowSize))
  }
  return rows
}
