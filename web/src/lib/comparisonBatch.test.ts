import { describe, expect, it } from 'vitest'
import { selectComparisonBatch } from './comparisonBatch'

const patents = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]

describe('comparison batch selection', () => {
  it('processes only missing comparisons while a batch is incomplete', () => {
    expect(selectComparisonBatch(patents, { a: {} })).toEqual([
      { id: 'b' },
      { id: 'c' },
    ])
  })

  it('processes every patent when all comparisons already exist', () => {
    expect(selectComparisonBatch(patents, { a: {}, b: {}, c: {} })).toEqual(patents)
  })

  it('returns an empty batch when there are no selected patents', () => {
    expect(selectComparisonBatch([], {})).toEqual([])
  })
})
