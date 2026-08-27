import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import type {
  ComplianceSeverity,
  FinalComplianceGlossaryEntry,
  FinalComplianceIssue,
  FinalComplianceReport,
  FinalPatentClaim,
  FinalPatentDraftPayload,
} from './finalCompliance'
import { formalExportState, groupComplianceIssues } from './finalCompliance'

type IsAny<T> = 0 extends (1 & T) ? true : false
type Assert<T extends true> = T
type RepairResponse = Awaited<ReturnType<typeof api.repairFinalCompliance>>
type RepairPayloadIsTyped = Assert<IsAny<RepairResponse['payload']> extends false ? true : false>
type RepairPayloadMatchesDraft = Assert<
  [RepairResponse['payload'], FinalPatentDraftPayload] extends
    [FinalPatentDraftPayload, RepairResponse['payload']] ? true : false
>

const glossaryEntryRejectsUnknownFields: FinalComplianceGlossaryEntry = {
  canonical: '规范术语',
  avoid: ['非规范术语'],
  source: '交底书',
  // @ts-expect-error glossary entries use a closed contract
  soure: 'typo must not be accepted',
}

void (null as unknown as RepairPayloadIsTyped)
void (null as unknown as RepairPayloadMatchesDraft)
void glossaryEntryRejectsUnknownFields

function makeIssue(
  severity: ComplianceSeverity,
  waived: boolean,
  overrides: Partial<FinalComplianceIssue> = {},
): FinalComplianceIssue {
  return {
    issue_key: `${severity}-${waived}`,
    code: 'TEST_CODE',
    severity,
    source: 'test',
    field: 'description',
    list_index: null,
    claim_number: null,
    message: `${severity} message`,
    fix_hint: 'Fix it',
    can_waive: true,
    waived,
    waiver_reason: waived ? 'Accepted for test' : '',
    ...overrides,
  }
}

function makeReport(issues: FinalComplianceIssue[]): FinalComplianceReport {
  return {
    profile_version: 'test-v1',
    draft_hash: 'draft-hash',
    generated_at: '2026-08-25T00:00:00Z',
    issues,
    glossary: [],
    blocking_count: issues.filter(issue => issue.severity === 'must_fix' && !issue.waived).length,
    suggestion_count: issues.filter(issue => issue.severity === 'suggestion' && !issue.waived).length,
    confirmation_count: issues.filter(issue => issue.severity === 'confirmation' && !issue.waived).length,
  }
}

describe('final compliance helpers', () => {
  it('groups active issues and ignores waived blockers', () => {
    const report = makeReport([
      makeIssue('must_fix', false, { issue_key: 'active-blocker' }),
      makeIssue('must_fix', true, { issue_key: 'waived-blocker' }),
      makeIssue('confirmation', false),
    ])

    expect(groupComplianceIssues(report).must_fix.map(issue => issue.issue_key)).toEqual(['active-blocker'])
    expect(formalExportState(report).blocked).toBe(true)
  })

  it('allows export when only suggestions and confirmations remain', () => {
    const report = makeReport([
      makeIssue('suggestion', false),
      makeIssue('confirmation', false),
    ])

    expect(formalExportState(report)).toEqual({ blocked: false, message: '' })
  })

  it('blocks export while the report is being checked', () => {
    expect(formalExportState(null)).toEqual({ blocked: true, message: '正在检查' })
  })

  it('uses the first active must-fix issue as the blocked message', () => {
    const report = makeReport([
      makeIssue('must_fix', true, { message: 'waived blocker' }),
      makeIssue('must_fix', false, { message: 'first active blocker' }),
      makeIssue('must_fix', false, { message: 'second active blocker' }),
    ])

    expect(formalExportState(report)).toEqual({ blocked: true, message: 'first active blocker' })
  })

  it('preserves backend order within each active severity group', () => {
    const report = makeReport([
      makeIssue('suggestion', false, { issue_key: 'suggestion-1' }),
      makeIssue('must_fix', false, { issue_key: 'must-fix-1' }),
      makeIssue('confirmation', false, { issue_key: 'confirmation-1' }),
      makeIssue('must_fix', false, { issue_key: 'must-fix-2' }),
      makeIssue('suggestion', false, { issue_key: 'suggestion-2' }),
      makeIssue('confirmation', false, { issue_key: 'confirmation-2' }),
    ])

    const groups = groupComplianceIssues(report)

    expect(groups.must_fix.map(issue => issue.issue_key)).toEqual(['must-fix-1', 'must-fix-2'])
    expect(groups.suggestion.map(issue => issue.issue_key)).toEqual(['suggestion-1', 'suggestion-2'])
    expect(groups.confirmation.map(issue => issue.issue_key)).toEqual(['confirmation-1', 'confirmation-2'])
  })

  it('omits waived suggestions and confirmations from active groups', () => {
    const report = makeReport([
      makeIssue('suggestion', true),
      makeIssue('confirmation', true),
    ])

    expect(groupComplianceIssues(report)).toEqual({
      must_fix: [],
      suggestion: [],
      confirmation: [],
    })
  })

  it('does not modify the report or its issues', () => {
    const report = makeReport([
      makeIssue('suggestion', false, { issue_key: 'suggestion-1' }),
      makeIssue('must_fix', false, { issue_key: 'must-fix-1' }),
    ])
    const before = structuredClone(report)
    report.issues.forEach(Object.freeze)
    Object.freeze(report.issues)
    Object.freeze(report)

    groupComplianceIssues(report)
    formalExportState(report)

    expect(report).toEqual(before)
  })
})

const claim: FinalPatentClaim = {
  number: 1,
  text: '一种测试方法。',
  is_independent: true,
}

const draftPayload: FinalPatentDraftPayload = {
  title: '测试方法',
  technical_field: '本发明涉及测试技术领域。',
  background_art: '背景技术。',
  invention_content: '发明内容。',
  beneficial_effects: ['提高测试稳定性。'],
  figure_descriptions: ['图1为流程图。'],
  embodiments: '具体实施方式。',
  claims: [claim],
  abstract_text: '摘要。',
  references: ['citation-1'],
  avoidance_notes: ['避免扩大范围。'],
  abstract_figure_index: 1,
}

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    statusText: 'OK',
    headers: new Headers({ 'Content-Type': 'application/json' }),
    json: async () => body,
  } as Response
}

describe('final compliance API contract', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('document', { baseURI: 'http://localhost/p/patent/' })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('builds the dedicated abstract-figure export URL', () => {
    expect(api.exportFinalUrl('project-1', 'abstract_figure')).toBe(
      'http://localhost/p/patent/api/projects/project-1/export/final?doc=abstract_figure',
    )
  })

  it('gets the direct compliance report', async () => {
    const report = makeReport([])
    fetchMock.mockResolvedValue(jsonResponse(report))

    await expect(api.finalCompliance('project-1')).resolves.toEqual(report)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost/p/patent/api/projects/project-1/final-compliance',
      expect.any(Object),
    )
    expect(fetchMock.mock.calls[0][1]?.method).toBeUndefined()
  })

  it('posts a review and parses its report wrapper', async () => {
    const response = { report: makeReport([]) }
    fetchMock.mockResolvedValue(jsonResponse(response))

    await expect(api.reviewFinalCompliance('project-1')).resolves.toEqual(response)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost/p/patent/api/projects/project-1/final-compliance/review',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('posts a repair and parses its typed payload and report wrapper', async () => {
    const response = { payload: draftPayload, report: makeReport([]) }
    fetchMock.mockResolvedValue(jsonResponse(response))

    await expect(api.repairFinalCompliance('project-1')).resolves.toEqual(response)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost/p/patent/api/projects/project-1/final-compliance/repair',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('encodes an issue key and posts the waiver body', async () => {
    const report = makeReport([])
    fetchMock.mockResolvedValue(jsonResponse(report))

    await expect(api.waiveFinalIssue('project-1', 'claim/1 key', true, '不适用')).resolves.toEqual(report)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost/p/patent/api/projects/project-1/final-compliance/issues/claim%2F1%20key/waive',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ waived: true, reason: '不适用' }),
      }),
    )
  })

  it('puts the nullable abstract figure index and parses the report wrapper', async () => {
    const response = { abstract_figure_index: null, report: makeReport([]) }
    fetchMock.mockResolvedValue(jsonResponse(response))

    await expect(api.setAbstractFigure('project-1', null)).resolves.toEqual(response)

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost/p/patent/api/projects/project-1/abstract-figure',
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({ figure_index: null }),
      }),
    )
  })
})
