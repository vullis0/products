export type ComplianceSeverity = 'must_fix' | 'suggestion' | 'confirmation'

export interface FinalComplianceIssue {
  issue_key: string
  code: string
  severity: ComplianceSeverity
  source: string
  field: string
  list_index: number | null
  claim_number: number | null
  message: string
  fix_hint: string
  can_waive: boolean
  waived: boolean
  waiver_reason: string
}

export interface FinalComplianceGlossaryEntry {
  canonical: string
  avoid: string[]
  source: string
}

export interface FinalPatentClaim {
  number: number
  text: string
  is_independent: boolean
}

export interface FinalPatentDraftPayload {
  title: string
  technical_field: string
  background_art: string
  invention_content: string
  beneficial_effects: string[]
  figure_descriptions: string[]
  embodiments: string
  claims: FinalPatentClaim[]
  abstract_text: string
  references: string[]
  avoidance_notes: string[]
  abstract_figure_index?: number | null
}

export interface FinalComplianceReport {
  profile_version: string
  draft_hash: string
  generated_at: string
  issues: FinalComplianceIssue[]
  glossary: FinalComplianceGlossaryEntry[]
  blocking_count: number
  suggestion_count: number
  confirmation_count: number
}

export interface GroupedComplianceIssues {
  must_fix: FinalComplianceIssue[]
  suggestion: FinalComplianceIssue[]
  confirmation: FinalComplianceIssue[]
}

export function groupComplianceIssues(report: FinalComplianceReport): GroupedComplianceIssues {
  const groups: GroupedComplianceIssues = {
    must_fix: [],
    suggestion: [],
    confirmation: [],
  }

  for (const issue of report.issues) {
    if (!issue.waived) groups[issue.severity].push(issue)
  }

  return groups
}

export function formalExportState(
  report: FinalComplianceReport | null,
): { blocked: boolean; message: string } {
  if (report === null) return { blocked: true, message: '正在检查' }

  const blocker = report.issues.find(issue => issue.severity === 'must_fix' && !issue.waived)
  return blocker
    ? { blocked: true, message: blocker.message }
    : { blocked: false, message: '' }
}
