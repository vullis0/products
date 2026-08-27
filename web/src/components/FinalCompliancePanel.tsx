import { useState } from 'react'
import type { FinalComplianceIssue, FinalComplianceReport } from '../lib/finalCompliance'
import { groupComplianceIssues } from '../lib/finalCompliance'
import { Icon } from './Icon'

interface Props {
  report: FinalComplianceReport | null
  busy: boolean
  onLocate: (issue: FinalComplianceIssue) => void
  onRepair: () => Promise<void>
  onReview: () => Promise<void>
  onWaive: (issue: FinalComplianceIssue, reason: string) => Promise<void>
}

interface DetailsProps {
  report: FinalComplianceReport
  busy: boolean
  onLocate: (issue: FinalComplianceIssue) => void
  onWaive: (issue: FinalComplianceIssue, reason: string) => Promise<void>
}

const GROUP_META = {
  must_fix: { label: '必改', icon: 'x-circle' as const },
  suggestion: { label: '建议', icon: 'sparkles' as const },
  confirmation: { label: '待确认', icon: 'warn' as const },
}

export function isValidWaiverReason(reason: string): boolean {
  return reason.trim().length > 0
}

export async function settleWaiverSubmission(
  onWaive: (issue: FinalComplianceIssue, reason: string) => Promise<void>,
  issue: FinalComplianceIssue,
  reason: string,
): Promise<boolean> {
  try {
    await onWaive(issue, reason)
    return true
  } catch {
    return false
  }
}

export function FinalWaiverReasonEditor({
  issue,
  reason,
  busy,
  onReasonChange,
  onConfirm,
  onCancel,
}: {
  issue: FinalComplianceIssue
  reason: string
  busy: boolean
  onReasonChange: (reason: string) => void
  onConfirm: (reason: string) => Promise<boolean>
  onCancel: () => void
}) {
  return (
    <div className="final-compliance-waiver">
      <input
        value={reason}
        aria-label="人工确认理由"
        onChange={event => onReasonChange(event.target.value)}
        placeholder="填写人工确认理由"
        disabled={busy}
        autoFocus
      />
      <button
        type="button"
        className="final-compliance-action"
        onClick={async () => {
          const trimmedReason = reason.trim()
          if (!isValidWaiverReason(trimmedReason)) return
          await onConfirm(trimmedReason)
        }}
        disabled={busy || !isValidWaiverReason(reason)}
        title={`确认${issue.message}不适用`}
      >
        <Icon name="check-circle" /> 确认
      </button>
      <button
        type="button"
        className="final-compliance-action ghost"
        onClick={onCancel}
        disabled={busy}
        title="取消人工确认"
      >
        <Icon name="x-circle" /> 取消
      </button>
    </div>
  )
}

export function FinalComplianceDetails({ report, busy, onLocate, onWaive }: DetailsProps) {
  const groups = groupComplianceIssues(report)
  const waived = report.issues.filter(issue => issue.waived)
  const [waivingKey, setWaivingKey] = useState<string | null>(null)
  const [reasons, setReasons] = useState<Record<string, string>>({})

  return (
    <div className="final-compliance-details">
      {(Object.keys(GROUP_META) as Array<keyof typeof GROUP_META>).map(severity => {
        const issues = groups[severity]
        if (issues.length === 0) return null
        const meta = GROUP_META[severity]
        return (
          <section className={`final-compliance-group is-${severity}`} key={severity}>
            <h3><Icon name={meta.icon} /> {meta.label} · {issues.length}</h3>
            <div className="final-compliance-issues">
              {issues.map(issue => {
                const reason = reasons[issue.issue_key] ?? ''
                const isWaiving = waivingKey === issue.issue_key
                return (
                  <article className="final-compliance-issue" key={issue.issue_key}>
                    <div className="final-compliance-issue-copy">
                      <div className="final-compliance-source">{issue.source}</div>
                      <div className="final-compliance-message">{issue.message}</div>
                      {issue.fix_hint && <div className="final-compliance-hint">建议处理：{issue.fix_hint}</div>}
                    </div>
                    <div className="final-compliance-issue-actions">
                      <button
                        type="button"
                        className="final-compliance-action"
                        onClick={() => onLocate(issue)}
                        disabled={busy}
                        title="定位到终稿字段"
                      >
                        <Icon name="target" /> 定位
                      </button>
                      {issue.can_waive && !isWaiving && (
                        <button
                          type="button"
                          className="final-compliance-action ghost"
                          onClick={() => setWaivingKey(issue.issue_key)}
                          disabled={busy}
                          title="填写不适用理由"
                        >
                          <Icon name="check-circle" /> 不适用
                        </button>
                      )}
                    </div>
                    {issue.can_waive && isWaiving && (
                      <FinalWaiverReasonEditor
                        issue={issue}
                        reason={reason}
                        busy={busy}
                        onReasonChange={nextReason => setReasons(current => ({
                            ...current,
                            [issue.issue_key]: nextReason,
                          }))}
                        onConfirm={async trimmedReason => {
                            if (await settleWaiverSubmission(onWaive, issue, trimmedReason)) {
                              setWaivingKey(null)
                              return true
                            }
                            return false
                          }}
                        onCancel={() => setWaivingKey(null)}
                      />
                    )}
                  </article>
                )
              })}
            </div>
          </section>
        )
      })}

      {waived.length > 0 && (
        <details className="final-compliance-waived">
          <summary>已人工确认 {waived.length} 项</summary>
          {waived.map(issue => (
            <button
              type="button"
              key={issue.issue_key}
              onClick={() => onLocate(issue)}
              disabled={busy}
              title="定位已人工确认的问题"
            >
              <Icon name="target" /> {issue.message}
            </button>
          ))}
        </details>
      )}
    </div>
  )
}

export function FinalCompliancePanel({
  report,
  busy,
  onLocate,
  onRepair,
  onReview,
  onWaive,
}: Props) {
  const [expanded, setExpanded] = useState(false)
  const groups = report ? groupComplianceIssues(report) : null
  const counts = {
    must_fix: groups?.must_fix.length ?? 0,
    suggestion: groups?.suggestion.length ?? 0,
    confirmation: groups?.confirmation.length ?? 0,
  }

  return (
    <section className="final-compliance-panel" aria-label="终稿合规检查">
      <div className="final-compliance-head">
        <div className="final-compliance-title">
          <Icon name="clipboard" />
          <span>终稿合规</span>
          {!report && <span className="final-compliance-status">正在检查</span>}
        </div>
        <div className="final-compliance-counts">
          {(Object.keys(GROUP_META) as Array<keyof typeof GROUP_META>).map(severity => (
            <span className={`final-compliance-count is-${severity}`} key={severity}>
              {GROUP_META[severity].label}<b>{counts[severity]}</b>
            </span>
          ))}
        </div>
        <button
          type="button"
          className="final-compliance-toggle"
          onClick={() => setExpanded(current => !current)}
          disabled={busy}
          title={expanded ? '收起检查结果' : '展开检查结果'}
          aria-expanded={expanded}
        >
          <Icon name={expanded ? 'x-circle' : 'target'} />
          {expanded ? '收起检查结果' : '展开检查结果'}
        </button>
      </div>

      {expanded && (
        <div className="final-compliance-expanded">
          <div className="final-compliance-toolbar">
            <button type="button" onClick={onReview} disabled={busy} title="重新运行语义源码核验">
              <Icon name="target" /> 人工复核
            </button>
            <button type="button" onClick={onRepair} disabled={busy || !report} title="自动修复可处理的合规问题">
              <Icon name="sparkles" /> 自动修复
            </button>
          </div>
          {report ? (
            <FinalComplianceDetails report={report} busy={busy} onLocate={onLocate} onWaive={onWaive} />
          ) : (
            <div className="final-compliance-empty">合规报告加载失败或仍在检查，请点击“人工复核”重试。</div>
          )}
        </div>
      )}
    </section>
  )
}
