import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import * as FinalCompliancePanelModule from './FinalCompliancePanel'
import * as StageEditorModule from './StageEditor'
import type {
  ComplianceSeverity,
  FinalComplianceIssue,
  FinalComplianceReport,
  FinalPatentDraftPayload,
} from '../lib/finalCompliance'
import {
  FinalComplianceDetails,
  FinalCompliancePanel,
  isValidWaiverReason,
  settleWaiverSubmission,
} from './FinalCompliancePanel'
import {
  FinalDraftView,
  buildFilingSpecificationSections,
  createDirtyEditorRegistry,
  finalFieldTab,
  finalIssueSelector,
  splitFilingClaimParagraphs,
  updateFinalClaim,
  updateFinalDraftField,
  updateFinalDraftListItem,
} from './FinalDraftView'
import {
  StageEditor,
  createLatestOnlyRunner,
  createPendingSaveController,
  createSerialTaskQueue,
  enqueueProjectFinalMutation,
  enqueueProjectFinalPayloadSave,
  getProjectFinalAcknowledgedPayload,
  getProjectFinalPendingPayload,
  getProjectFinalWriteQueue,
  hydrateAfterWrites,
  isProjectFinalReadCurrent,
  releaseBusy,
  requirePendingFinalSaveFlushed,
  resolveFinalFiguresAfterRefresh,
  resolveFormalExportUrl,
  runFinalHydrationAttempt,
  runAfterRequiredFinalSave,
  runFinalPrimaryActionSequence,
  tryAcquireBusy,
  waitForProjectFinalSaves,
} from './StageEditor'
import { primaryActionLabelFor } from '../pages/Chat'

function makeIssue(
  severity: ComplianceSeverity,
  overrides: Partial<FinalComplianceIssue> = {},
): FinalComplianceIssue {
  return {
    issue_key: `${severity}-${overrides.field ?? 'title'}`,
    code: 'TEST_RULE',
    severity,
    source: '《专利审查指南》测试规则',
    field: 'title',
    list_index: null,
    claim_number: null,
    message: `${severity} 问题消息`,
    fix_hint: '按规则调整该字段',
    can_waive: true,
    waived: false,
    waiver_reason: '',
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
    blocking_count: 99,
    suggestion_count: 99,
    confirmation_count: 99,
  }
}

function makePayload(): FinalPatentDraftPayload {
  return {
    title: '原始名称',
    technical_field: '原始技术领域',
    background_art: '原始背景技术',
    invention_content: '原始发明内容',
    beneficial_effects: ['效果一', '效果二'],
    figure_descriptions: ['图1为流程图。'],
    embodiments: '原始具体实施方式',
    claims: [{ number: 7, text: '原始权项', is_independent: false }],
    abstract_text: '原始摘要',
    references: ['交底书第3页', '检索报告第2项'],
    avoidance_notes: ['避免绝对化表述'],
    abstract_figure_index: null,
  }
}

const noopAsync = vi.fn(async () => {})

describe('FinalCompliancePanel', () => {
  it('renders active counts while excluding waived issues and stays collapsed initially', () => {
    const report = makeReport([
      makeIssue('must_fix'),
      makeIssue('suggestion'),
      makeIssue('confirmation'),
      makeIssue('must_fix', { issue_key: 'waived', waived: true, waiver_reason: '已确认' }),
    ])

    const html = renderToStaticMarkup(
      <FinalCompliancePanel
        report={report}
        busy={false}
        onLocate={() => {}}
        onRepair={noopAsync}
        onReview={noopAsync}
        onWaive={noopAsync}
      />,
    )

    expect(html).toContain('必改')
    expect(html).toContain('建议')
    expect(html).toContain('待确认')
    expect(html).toMatch(/必改[\s\S]*?>1</)
    expect(html).toMatch(/建议[\s\S]*?>1</)
    expect(html).toMatch(/待确认[\s\S]*?>1</)
    expect(html).not.toContain('must_fix 问题消息')
    expect(html).toContain('展开检查结果')
  })

  it('renders grouped issue details, source, hints, waiver eligibility and busy controls', () => {
    const report = makeReport([
      makeIssue('must_fix', { can_waive: false, message: '必须修复的标题问题' }),
      makeIssue('suggestion', { message: '建议优化的摘要问题', field: 'abstract_text' }),
      makeIssue('confirmation', { message: '需要确认的权项问题', field: 'claims' }),
      makeIssue('suggestion', { issue_key: 'waived', waived: true, waiver_reason: '场景不适用', message: '已豁免问题' }),
    ])

    const html = renderToStaticMarkup(
      <FinalComplianceDetails
        report={report}
        busy
        onLocate={() => {}}
        onWaive={noopAsync}
      />,
    )

    expect(html).toContain('必须修复的标题问题')
    expect(html).toContain('建议优化的摘要问题')
    expect(html).toContain('需要确认的权项问题')
    expect(html).toContain('《专利审查指南》测试规则')
    expect(html).toContain('按规则调整该字段')
    expect(html).toContain('定位')
    expect(html).toContain('不适用')
    expect(html.match(/不适用<\/button>/g)).toHaveLength(2)
    expect(html).toContain('已人工确认 1 项')
    const buttons = html.match(/<button[^>]*>/g) ?? []
    expect(buttons.length).toBeGreaterThan(0)
    expect(buttons.every(button => button.includes('disabled=""'))).toBe(true)
  })

  it('disables the collapsed panel control while a final mutation is busy', () => {
    const html = renderToStaticMarkup(
      <FinalCompliancePanel
        report={makeReport([])}
        busy
        onLocate={() => {}}
        onRepair={noopAsync}
        onReview={noopAsync}
        onWaive={noopAsync}
      />,
    )

    expect(html).toMatch(/<button[^>]*final-compliance-toggle[^>]*disabled=""/)
  })

  it('accepts only non-empty waiver reasons', () => {
    expect(isValidWaiverReason('')).toBe(false)
    expect(isValidWaiverReason('   \n')).toBe(false)
    expect(isValidWaiverReason('本实施例不适用该规则')).toBe(true)
  })

  it('settles a rejected waiver submission so the editor can retain its form state', async () => {
    const issue = makeIssue('confirmation')
    const rejectedWaiver = vi.fn(async () => { throw new Error('waive failed') })

    await expect(settleWaiverSubmission(rejectedWaiver, issue, '保留的理由')).resolves.toBe(false)
    expect(rejectedWaiver).toHaveBeenCalledWith(issue, '保留的理由')
  })

  it('gives the waiver reason input an accessible name', () => {
    const WaiverReasonEditor = (
      FinalCompliancePanelModule as typeof FinalCompliancePanelModule & {
        FinalWaiverReasonEditor?: (props: Record<string, unknown>) => JSX.Element
      }
    ).FinalWaiverReasonEditor

    expect(WaiverReasonEditor).toBeTypeOf('function')
    if (!WaiverReasonEditor) return
    const html = renderToStaticMarkup(<WaiverReasonEditor
      issue={makeIssue('confirmation')}
      reason=""
      busy={false}
      onReasonChange={() => {}}
      onConfirm={async () => true}
      onCancel={() => {}}
    />)

    expect(html).toMatch(/<input[^>]*aria-label="人工确认理由"/)
  })
})

describe('final draft structured helpers', () => {
  it.each([
    ['title', 'spec'],
    ['technical_field', 'spec'],
    ['background_art', 'spec'],
    ['invention_content', 'spec'],
    ['beneficial_effects', 'spec'],
    ['figure_descriptions', 'spec'],
    ['embodiments', 'spec'],
    ['claims', 'claims'],
    ['claim_number', 'claims'],
    ['abstract_text', 'abstract'],
    ['abstract_figure_index', 'figures'],
    ['references', 'spec'],
    ['avoidance_notes', 'spec'],
    ['glossary', 'spec'],
  ] as const)('maps %s issues to the %s tab', (field, tab) => {
    expect(finalFieldTab(field)).toBe(tab)
  })

  it('updates only the requested scalar field and never writes the whole specification into embodiments', () => {
    const payload = makePayload()
    const next = updateFinalDraftField(payload, 'technical_field', '更新后的技术领域')

    expect(next).toEqual({ ...payload, technical_field: '更新后的技术领域' })
    expect(next.embodiments).toBe('原始具体实施方式')
    expect(payload.technical_field).toBe('原始技术领域')
  })

  it('updates claim text without discarding its structured number and independence flag', () => {
    const payload = makePayload()
    const next = updateFinalClaim(payload, 0, { text: '更新后的权项文本' })

    expect(next.claims[0]).toEqual({ number: 7, text: '更新后的权项文本', is_independent: false })
    expect(payload.claims[0].text).toBe('原始权项')
  })

  it('updates a beneficial effect without mutating the original payload or list', () => {
    const payload = makePayload()
    const originalList = payload.beneficial_effects
    const next = updateFinalDraftListItem(payload, 'beneficial_effects', 1, '更新后的效果二')

    expect(next.beneficial_effects).toEqual(['效果一', '更新后的效果二'])
    expect(next.beneficial_effects).not.toBe(originalList)
    expect(payload.beneficial_effects).toEqual(['效果一', '效果二'])
  })

  it('builds the filing preview with continuous paragraph numbers and collapses soft line breaks', () => {
    const payload = {
      ...makePayload(),
      technical_field: '第一段发生了\n模型软换行。\n\n[0042] 第二段。',
    }

    const sections = buildFilingSpecificationSections(payload, true)
    const blocks = Object.values(sections).flat()
    const paragraphs = blocks.filter(block => block.kind === 'paragraph')

    expect(paragraphs.map(block => block.number)).toEqual([
      '[0001]', '[0002]', '[0003]', '[0004]', '[0005]', '[0006]', '[0007]', '[0008]', '[0009]',
    ])
    expect(paragraphs[0].text).toBe('第一段发生了模型软换行。')
    expect(paragraphs.every(block => !block.text.includes('\n'))).toBe(true)
    expect(paragraphs[4].text).toBe('与现有技术相比，本发明具有以下有益效果：')
    expect(paragraphs[5].text).toBe('（1）效果一。')
    expect(paragraphs[6].text).toBe('（2）效果二。')
  })

  it('splits monolithic invention points into independently numbered filing paragraphs', () => {
    const payload = {
      ...makePayload(),
      technical_field: '',
      background_art: '',
      invention_content: [
        '本发明要解决的技术问题是提高检测稳定性。',
        '为解决上述技术问题，本发明提供一种检测方法，包括以下步骤：',
        '步骤S1、采集振动信号；步骤S2、采集电流信号；步骤S3、融合两类信号。',
        '进一步地，对融合结果执行阈值判断。',
      ].join(''),
      beneficial_effects: [],
      figure_descriptions: [],
      embodiments: '',
    }

    const paragraphs = buildFilingSpecificationSections(payload, false).invention_content
      .filter(block => block.kind === 'paragraph')

    expect(paragraphs.map(block => block.text)).toEqual([
      '本发明要解决的技术问题是提高检测稳定性。',
      '为解决上述技术问题，本发明提供一种检测方法，包括以下步骤：',
      '步骤S1、采集振动信号；',
      '步骤S2、采集电流信号；',
      '步骤S3、融合两类信号。',
      '进一步地，对融合结果执行阈值判断。',
    ])
  })

  it('splits sentence-delimited technical points but keeps one long point intact', () => {
    const longSinglePoint = `步骤S1、${'采集并校验振动信号。'.repeat(40)}`
    const payload = {
      ...makePayload(),
      technical_field: '',
      background_art: '',
      invention_content: '步骤S1、采集振动信号。步骤S2、分析振动信号。处理模块，用于输出检测结果。',
      beneficial_effects: [],
      figure_descriptions: [],
      embodiments: longSinglePoint,
    }

    const sections = buildFilingSpecificationSections(payload, false)
    expect(sections.invention_content.map(block => block.kind === 'paragraph' ? block.text : '')).toEqual([
      '步骤S1、采集振动信号。',
      '步骤S2、分析振动信号。',
      '处理模块，用于输出检测结果。',
    ])
    expect(sections.embodiments).toHaveLength(1)
    expect(sections.embodiments[0]).toMatchObject({ kind: 'paragraph', text: longSinglePoint })
  })

  it('removes publication numbers from the formal web preview too', () => {
    const payload = {
      ...makePayload(),
      technical_field: '',
      background_art: '已知方案 CN109883702B 以及[[cite:c1]]存在不足。',
      invention_content: '',
      beneficial_effects: [],
      figure_descriptions: [],
      embodiments: '',
    }

    const paragraphs = buildFilingSpecificationSections(payload, false).background_art
      .filter(block => block.kind === 'paragraph')
    expect(paragraphs).toHaveLength(1)
    expect(paragraphs[0].text).not.toMatch(/CN\d{6,12}[A-Z](?:\d+)?/i)
    expect(paragraphs[0].text).not.toContain('[[cite:')
  })

  it('keeps citation removal grammatical in common background phrasing', () => {
    const payload = {
      ...makePayload(),
      technical_field: '',
      background_art: '现有技术如[[cite:c1]]所述存在不足。',
      invention_content: '',
      beneficial_effects: [],
      figure_descriptions: [],
      embodiments: '',
    }

    const paragraphs = buildFilingSpecificationSections(payload, false).background_art
      .filter(block => block.kind === 'paragraph')
    expect(paragraphs[0].text).toBe('现有技术中存在不足。')
  })

  it('lays out each claim as one numbered legal sentence with indented feature paragraphs', () => {
    expect(splitFilingClaimParagraphs('一种装置，包括：模块A；\n模块B；模块C。')).toEqual([
      '一种装置，包括：',
      '模块A；',
      '模块B；',
      '模块C。',
    ])
  })

  it('builds exact field, list and claim selectors from compliance locations', () => {
    expect(finalIssueSelector(makeIssue('suggestion', { field: 'title' })))
      .toBe('[data-final-field="title"]')
    expect(finalIssueSelector(makeIssue('suggestion', { field: 'beneficial_effects', list_index: 1 })))
      .toBe('[data-final-field="beneficial_effects"][data-final-list-index="1"]')
    expect(finalIssueSelector(makeIssue('must_fix', { field: 'claim_number', claim_number: 7 })))
      .toBe('[data-final-field="claims"][data-final-claim-number="7"]')
  })

  it('opens review information for a references issue and emits exact review location metadata', () => {
    const payload = makePayload()
    const report = makeReport([])
    report.glossary = [{ canonical: '规范术语', avoid: ['旧术语'], source: '交底书' }]
    const issue = makeIssue('confirmation', { field: 'references', list_index: 1 })

    const html = renderToStaticMarkup(
      <FinalDraftView
        projectId="p1"
        payload={payload}
        report={report}
        locateIssue={issue}
        figures={[]}
        busy={false}
        onChange={() => {}}
        onGenerateFigures={() => {}}
        onAbstractFigureChange={() => {}}
      />,
    )

    expect(html).toMatch(/<details[^>]*final-review-info[^>]*open=""[^>]*data-final-field="references"/)
    expect(html).toContain('data-final-field="references" data-final-list-index="0"')
    expect(html).toContain('data-final-field="references" data-final-list-index="1"')
    expect(html).toContain('data-final-field="avoidance_notes" data-final-list-index="0"')
    expect(html).toContain('data-final-field="glossary" data-final-list-index="0"')
  })

  it('disables the structured final draft fieldset while a mutation is busy', () => {
    const html = renderToStaticMarkup(
      <FinalDraftView
        projectId="p1"
        payload={makePayload()}
        report={makeReport([])}
        locateIssue={null}
        figures={[]}
        busy
        onChange={() => {}}
        onGenerateFigures={() => {}}
        onAbstractFigureChange={() => {}}
      />,
    )

    expect(html).toMatch(/<fieldset[^>]*final-draft-fields[^>]*disabled=""/)
    expect(html).toMatch(/<details[^>]*final-review-info[^>]*aria-disabled="true"/)
  })
})

describe('final draft dirty editor protocol', () => {
  it('commits an unsaved field before switching tabs', async () => {
    const registry = createDirtyEditorRegistry()
    let payload = makePayload()
    let activeTab = 'spec'
    const draftTitle = '尚未点击保存的新名称'
    registry.register('title', async () => {
      payload = updateFinalDraftField(payload, 'title', draftTitle)
    })

    if (await registry.flush()) activeTab = 'claims'

    expect(activeTab).toBe('claims')
    expect(payload.title).toBe(draftTitle)
    expect(registry.hasDirty()).toBe(false)
  })

  it('commits and saves an unsaved field before repair runs', async () => {
    const registry = createDirtyEditorRegistry()
    const pending = createPendingSaveController<FinalPatentDraftPayload>()
    let payload = makePayload()
    const events: string[] = []
    registry.register('title', async () => {
      events.push('commit dirty')
      payload = updateFinalDraftField(payload, 'title', '待修复前先保存')
      pending.mark(payload)
    })
    const requireReady = async () => {
      if (!await registry.flush()) return false
      return requirePendingFinalSaveFlushed(
        pending,
        async () => { events.push('PUT draft') },
        async () => {},
      )
    }

    await runAfterRequiredFinalSave(requireReady, async () => { events.push('repair') })

    expect(events).toEqual(['commit dirty', 'PUT draft', 'repair'])
    expect(payload.title).toBe('待修复前先保存')
  })

  it('blocks mutation after a failed dirty save and retries the retained draft', async () => {
    const registry = createDirtyEditorRegistry()
    const pending = createPendingSaveController<FinalPatentDraftPayload>()
    let payload = makePayload()
    let saveAttempts = 0
    const mutation = vi.fn(async () => {})
    registry.register('title', async () => {
      payload = updateFinalDraftField(payload, 'title', '失败后仍保留的草稿')
      pending.mark(payload)
    })
    const requireReady = async () => {
      if (!await registry.flush()) return false
      return requirePendingFinalSaveFlushed(
        pending,
        async () => {
          saveAttempts += 1
          if (saveAttempts === 1) throw new Error('PUT failed')
        },
        async () => {},
      )
    }

    await expect(runAfterRequiredFinalSave(requireReady, mutation)).resolves.toEqual({ executed: false })
    expect(mutation).not.toHaveBeenCalled()
    expect(payload.title).toBe('失败后仍保留的草稿')
    expect(pending.hasPending()).toBe(true)

    await expect(runAfterRequiredFinalSave(requireReady, mutation)).resolves.toEqual({ executed: true, value: undefined })
    expect(mutation).toHaveBeenCalledTimes(1)
  })
})

describe('final draft write serialization', () => {
  it('runs an already-started save before a queued remote mutation', async () => {
    let releaseSave!: () => void
    const saveGate = new Promise<void>(resolve => { releaseSave = resolve })
    const events: string[] = []
    const queue = createSerialTaskQueue()

    const save = queue.enqueue(async () => {
      events.push('save:start')
      await saveGate
      events.push('save:end')
    })
    await Promise.resolve()
    const mutation = queue.enqueue(async () => { events.push('mutation') })
    await Promise.resolve()

    expect(events).toEqual(['save:start'])
    releaseSave()
    await Promise.all([save, mutation])
    expect(events).toEqual(['save:start', 'save:end', 'mutation'])
  })

  it('continues the queue after a failed task', async () => {
    const queue = createSerialTaskQueue()
    const events: string[] = []

    const failed = queue.enqueue(async () => {
      events.push('failed')
      throw new Error('save failed')
    })
    const recovered = queue.enqueue(async () => {
      events.push('recovered')
      return 42
    })

    await expect(failed).rejects.toThrow('save failed')
    await expect(recovered).resolves.toBe(42)
    await expect(queue.whenIdle()).resolves.toBeUndefined()
    expect(events).toEqual(['failed', 'recovered'])
  })

  it('acquires busy synchronously and rejects same-tick re-entry until release', () => {
    const busyRef = { current: false }

    expect(tryAcquireBusy(busyRef)).toBe(true)
    expect(tryAcquireBusy(busyRef)).toBe(false)
    releaseBusy(busyRef)
    expect(tryAcquireBusy(busyRef)).toBe(true)
  })

  it('flushes the latest pending edit before a replacing mutation', async () => {
    const pending = createPendingSaveController<string>()
    const queue = createSerialTaskQueue()
    const events: string[] = []
    pending.mark('first edit')
    pending.mark('latest edit')

    const latest = pending.take()
    if (latest !== null) {
      await queue.enqueue(async () => { events.push(`save:${latest}`) })
    }
    await queue.enqueue(async () => { events.push('repair') })

    expect(events).toEqual(['save:latest edit', 'repair'])
    expect(pending.take()).toBeNull()
  })

  it.each(['repair', 'abstract selection'])('aborts %s after a failed save and retries the retained payload first', async () => {
    const pending = createPendingSaveController<string>()
    pending.mark('latest edit')
    let rejectFirstSave!: (error: Error) => void
    let saveAttempts = 0
    const persisted: string[] = []
    const mutation = vi.fn(async () => 'mutated')
    const requireSave = () => requirePendingFinalSaveFlushed(
      pending,
      async payload => {
        saveAttempts += 1
        if (saveAttempts === 1) {
          await new Promise<void>((_resolve, reject) => { rejectFirstSave = reject })
          return
        }
        persisted.push(payload)
      },
      async () => {},
    )

    const first = runAfterRequiredFinalSave(requireSave, mutation)
    await Promise.resolve()
    expect(mutation).not.toHaveBeenCalled()
    rejectFirstSave(new Error('save failed'))
    await expect(first).resolves.toEqual({ executed: false })
    expect(pending.hasPending()).toBe(true)
    expect(mutation).not.toHaveBeenCalled()

    await expect(runAfterRequiredFinalSave(requireSave, mutation)).resolves.toEqual({
      executed: true,
      value: 'mutated',
    })
    expect(persisted).toEqual(['latest edit'])
    expect(mutation).toHaveBeenCalledTimes(1)
    expect(pending.hasPending()).toBe(false)
  })

  it('blocks an action when an already-started shared autosave fails, then retries that payload first', async () => {
    const projectKey = `shared-save-gate-${Date.now()}`
    const payload = { ...makePayload(), title: '必须保留的本地稿' }
    const pending = createPendingSaveController<FinalPatentDraftPayload>()
    const action = vi.fn(async () => 'repaired')
    let rejectSave!: (error: Error) => void
    const firstSave = enqueueProjectFinalPayloadSave(
      projectKey,
      payload,
      async () => { await new Promise<void>((_resolve, reject) => { rejectSave = reject }) },
    )
    const observedSaveFailure = expect(firstSave).rejects.toThrow('PUT failed')
    const requireReady = () => requirePendingFinalSaveFlushed(
      pending,
      async retryPayload => {
        await enqueueProjectFinalPayloadSave(projectKey, retryPayload, async () => {})
      },
      () => waitForProjectFinalSaves(projectKey),
    )

    const blockedAction = runAfterRequiredFinalSave(requireReady, action)
    await Promise.resolve()
    rejectSave(new Error('PUT failed'))
    await observedSaveFailure

    await expect(blockedAction).resolves.toEqual({ executed: false })
    expect(action).not.toHaveBeenCalled()
    expect(getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)?.payload).toEqual(payload)

    pending.mark(getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)!.payload)
    await expect(runAfterRequiredFinalSave(requireReady, action)).resolves.toEqual({
      executed: true,
      value: 'repaired',
    })
    expect(action).toHaveBeenCalledTimes(1)
  })

  it('shares one queue across editor handles for the same project', async () => {
    const projectKey = `shared-${Date.now()}`
    const first = getProjectFinalWriteQueue(projectKey)
    const second = getProjectFinalWriteQueue(projectKey)
    let releaseFirst!: () => void
    const gate = new Promise<void>(resolve => { releaseFirst = resolve })
    const events: string[] = []

    const oldInstanceSave = first.enqueue(async () => {
      events.push('old:start')
      await gate
      events.push('old:end')
    })
    await Promise.resolve()
    const newInstanceMutation = second.enqueue(async () => { events.push('new:mutation') })
    await Promise.resolve()

    expect(first).toBe(second)
    expect(events).toEqual(['old:start'])
    releaseFirst()
    await Promise.all([oldInstanceSave, newInstanceMutation])
    expect(events).toEqual(['old:start', 'old:end', 'new:mutation'])
  })

  it('allows different projects to make progress independently', async () => {
    const suffix = Date.now()
    const blockedQueue = getProjectFinalWriteQueue(`blocked-${suffix}`)
    const freeQueue = getProjectFinalWriteQueue(`free-${suffix}`)
    let releaseBlocked!: () => void
    const gate = new Promise<void>(resolve => { releaseBlocked = resolve })
    const events: string[] = []

    const blocked = blockedQueue.enqueue(async () => { await gate; events.push('blocked') })
    const free = freeQueue.enqueue(async () => { events.push('free') })
    await free

    expect(events).toEqual(['free'])
    releaseBlocked()
    await blocked
  })

  it('runs the final primary action after pending writes and then synchronizes views', async () => {
    const queue = createSerialTaskQueue()
    const events: string[] = []
    let releasePrimary!: () => void
    let markPrimaryStarted!: () => void
    const primaryGate = new Promise<void>(resolve => { releasePrimary = resolve })
    const primaryStarted = new Promise<void>(resolve => { markPrimaryStarted = resolve })

    const sequence = runFinalPrimaryActionSequence(
      queue,
      async () => { events.push('flush'); return true },
      async () => {
        events.push('primary:start')
        markPrimaryStarted()
        await primaryGate
        events.push('primary:end')
      },
      async () => { events.push('reload'); events.push('refresh') },
    )

    await primaryStarted
    expect(events).toEqual(['flush', 'primary:start'])
    releasePrimary()
    await sequence
    expect(events).toEqual(['flush', 'primary:start', 'primary:end', 'reload', 'refresh'])
  })

  it('does not run the final primary action or synchronize when its required save fails', async () => {
    const queue = createSerialTaskQueue()
    const action = vi.fn(async () => {})
    const synchronize = vi.fn(async () => {})

    await expect(runFinalPrimaryActionSequence(
      queue,
      async () => false,
      action,
      synchronize,
    )).resolves.toBe(false)

    expect(action).not.toHaveBeenCalled()
    expect(synchronize).not.toHaveBeenCalled()
  })
})

describe('final draft remount hydration', () => {
  it('does not add a duplicate workflow primary action on the final draft stage', () => {
    expect(primaryActionLabelFor('disclosure')).toBe('提交交底书 · 开始检索')
    expect(primaryActionLabelFor('final_draft')).toBeNull()
    expect(primaryActionLabelFor('comparison')).toBeNull()
  })

  it('renders every terminal editing surface disabled before hydration completes', () => {
    const html = renderToStaticMarkup(
      <StageEditor
        projectId="hydrating-project"
        stage="final_draft"
        stageData={{ status: 'done', payload: makePayload() }}
        citations={[]}
        reload={async () => {}}
        primaryAction={{ label: '提交终稿', onClick: async () => {} }}
      />,
    )

    expect(html).toContain('data-final-hydrating="true"')
    expect(html).toMatch(/<fieldset[^>]*final-draft-fields[^>]*disabled=""/)
    expect(html.match(/<button[^>]*role="tab"[^>]*disabled=""/g)).toHaveLength(4)
    expect(html.match(/<button[^>]*final-stage-action[^>]*disabled=""/g)).toHaveLength(2)
    expect(html).toContain('一键导出')
    expect(html).not.toContain('导出三册申请文书')
    expect(html).not.toContain('undo-btn')
    expect(html).not.toContain('撤销上一步')
    expect(html).toMatch(/<button[^>]*primary-btn[^>]*disabled=""/)
    expect(html).toMatch(/<button[^>]*final-compliance-toggle[^>]*disabled=""/)
  })

  it('waits for the old instance save and bases the next edit on the hydrated payload', async () => {
    const projectKey = `hydrate-${Date.now()}`
    const parentSnapshot = makePayload()
    const oldInstancePayload = { ...parentSnapshot, title: '实例 A 已保存名称' }
    let serverPayload = parentSnapshot
    let releaseSave!: () => void
    const saveGate = new Promise<void>(resolve => { releaseSave = resolve })
    const fetchStage = vi.fn(async () => serverPayload)

    const oldSave = enqueueProjectFinalPayloadSave(projectKey, oldInstancePayload, async payload => {
      await saveGate
      serverPayload = payload
    })
    const hydration = hydrateAfterWrites(
      getProjectFinalWriteQueue(projectKey),
      fetchStage,
      () => getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
    )
    await Promise.resolve()

    expect(fetchStage).not.toHaveBeenCalled()
    releaseSave()
    await oldSave
    const hydrated = await hydration
    const next = updateFinalDraftField(hydrated.payload, 'technical_field', '实例 B 新增技术领域')

    expect(hydrated.source).toBe('remote')
    expect(next.title).toBe('实例 A 已保存名称')
    expect(next.technical_field).toBe('实例 B 新增技术领域')
    expect(parentSnapshot.title).toBe('原始名称')
  })

  it('uses only the acknowledged registry payload when the hydration API fails', async () => {
    const projectKey = `hydrate-fallback-${Date.now()}`
    const acknowledged = { ...makePayload(), title: '已确认稿 A' }
    await enqueueProjectFinalPayloadSave(projectKey, acknowledged, async () => {})

    const hydrated = await hydrateAfterWrites(
      getProjectFinalWriteQueue(projectKey),
      async () => { throw new Error('offline') },
      () => getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
    )

    expect(hydrated).toEqual({ payload: acknowledged, source: 'fallback' })
  })

  it('rejects hydration when the API fails without an acknowledged fallback', async () => {
    const projectKey = `hydrate-blocked-${Date.now()}`

    await expect(hydrateAfterWrites(
      getProjectFinalWriteQueue(projectKey),
      async () => { throw new Error('offline') },
      () => null,
    )).rejects.toThrow('offline')
  })

  it('retains a failed unmount save for the next instance to display and retry', async () => {
    const projectKey = `hydrate-failed-unmount-${Date.now()}`
    const parentSnapshot = makePayload()
    const failedEdit = { ...parentSnapshot, title: '卸载前未保存编辑 A' }
    const fetchStage = vi.fn(async () => parentSnapshot)
    let rejectUnmountSave!: (error: Error) => void

    const unmountSave = enqueueProjectFinalPayloadSave(
      projectKey,
      failedEdit,
      async () => { await new Promise<void>((_resolve, reject) => { rejectUnmountSave = reject }) },
    )
    const hydration = hydrateAfterWrites(
      getProjectFinalWriteQueue(projectKey),
      fetchStage,
      () => getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
      () => getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
    )
    await Promise.resolve()
    expect(fetchStage).not.toHaveBeenCalled()
    rejectUnmountSave(new Error('PUT failed'))
    await expect(unmountSave).rejects.toThrow('PUT failed')
    await expect(waitForProjectFinalSaves(projectKey)).rejects.toThrow('PUT failed')
    await expect(getProjectFinalWriteQueue(projectKey).whenIdle()).resolves.toBeUndefined()
    expect(getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)?.payload).toEqual(failedEdit)

    const recovered = await hydration
    expect(recovered).toEqual({ payload: failedEdit, source: 'pending' })
    expect(fetchStage).not.toHaveBeenCalled()

    const remountedPending = createPendingSaveController<FinalPatentDraftPayload>()
    remountedPending.mark(recovered.payload)
    const retried = await requirePendingFinalSaveFlushed(
      remountedPending,
      async payload => { await enqueueProjectFinalPayloadSave(projectKey, payload, async () => {}) },
      () => getProjectFinalWriteQueue(projectKey).whenIdle(),
    )

    expect(retried).toBe(true)
    expect(getProjectFinalPendingPayload(projectKey)).toBeNull()
    expect(getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)?.payload).toEqual(failedEdit)
  })
})

describe('final hydration retry state', () => {
  it('settles a first-load GET failure and restores controls after retry succeeds', async () => {
    let attempts = 0
    const hydrate = async () => {
      attempts += 1
      if (attempts === 1) throw new Error('GET failed')
      return makePayload()
    }

    const failed = await runFinalHydrationAttempt(async () => true, hydrate)
    expect(failed.status).toBe('error')
    expect(failed.controlsDisabled).toBe(true)
    expect(failed.retryAvailable).toBe(true)

    const recovered = await runFinalHydrationAttempt(async () => true, hydrate)
    expect(recovered.status).toBe('ready')
    expect(recovered.controlsDisabled).toBe(false)
    expect(recovered.retryAvailable).toBe(false)
    expect(attempts).toBe(2)
  })

  it('settles a flush failure and retries hydration successfully', async () => {
    let flushAttempts = 0
    const hydrate = vi.fn(async () => makePayload())
    const flush = async () => {
      flushAttempts += 1
      return flushAttempts > 1
    }

    const failed = await runFinalHydrationAttempt(flush, hydrate)
    expect(failed.status).toBe('error')
    expect(failed.retryAvailable).toBe(true)
    expect(hydrate).not.toHaveBeenCalled()

    const recovered = await runFinalHydrationAttempt(flush, hydrate)
    expect(recovered.status).toBe('ready')
    expect(recovered.controlsDisabled).toBe(false)
    expect(hydrate).toHaveBeenCalledTimes(1)
  })

  it('does not become ready after a shared in-flight autosave fails and recovers only after retry', async () => {
    const projectKey = `hydrate-shared-save-${Date.now()}`
    const payload = { ...makePayload(), title: '失败但必须保留的稿件' }
    const pending = createPendingSaveController<FinalPatentDraftPayload>()
    let serverPayload = makePayload()
    let rejectSave!: (error: Error) => void
    const firstSave = enqueueProjectFinalPayloadSave(
      projectKey,
      payload,
      async () => { await new Promise<void>((_resolve, reject) => { rejectSave = reject }) },
    )
    const observedSaveFailure = expect(firstSave).rejects.toThrow('PUT failed')
    const flush = () => requirePendingFinalSaveFlushed(
      pending,
      async retryPayload => {
        await enqueueProjectFinalPayloadSave(projectKey, retryPayload, async saved => { serverPayload = saved })
      },
      () => waitForProjectFinalSaves(projectKey),
    )
    const fetchStage = vi.fn(async () => serverPayload)
    const hydrate = () => hydrateAfterWrites(
      getProjectFinalWriteQueue(projectKey),
      fetchStage,
      () => getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
      () => getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)?.payload ?? null,
    )

    const blockedHydration = runFinalHydrationAttempt(flush, hydrate)
    await Promise.resolve()
    rejectSave(new Error('PUT failed'))
    await observedSaveFailure

    const blocked = await blockedHydration
    expect(blocked.status).toBe('error')
    expect(fetchStage).not.toHaveBeenCalled()

    pending.mark(getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectKey)!.payload)
    const recovered = await runFinalHydrationAttempt(flush, hydrate)
    expect(recovered.status).toBe('ready')
    if (recovered.status === 'ready') {
      expect(recovered.value).toEqual({ payload, source: 'remote' })
    }
    expect(fetchStage).toHaveBeenCalledTimes(1)
  })

  it('treats a replacing mutation response failure as ambiguous and adopts the authoritative GET without an old PUT', async () => {
    type AttemptModule = typeof StageEditorModule & {
      runReplacingFinalMutationAttempt?: <T>(
        requireFlushed: () => Promise<boolean>,
        mutate: () => Promise<T>,
      ) => Promise<
        | { status: 'blocked' }
        | { status: 'replaced'; value: T }
        | { status: 'ambiguous'; error: unknown }
      >
    }
    const runReplacingFinalMutationAttempt = (StageEditorModule as AttemptModule).runReplacingFinalMutationAttempt
    expect(runReplacingFinalMutationAttempt).toBeTypeOf('function')
    if (!runReplacingFinalMutationAttempt) return

    const oldPayload = makePayload()
    const authoritativePayload = { ...oldPayload, title: '服务端已提交的新稿' }
    let serverPayload = oldPayload
    const events: string[] = []
    const attempt = await runReplacingFinalMutationAttempt(
      async () => true,
      async () => {
        events.push('POST committed')
        serverPayload = authoritativePayload
        throw new Error('response timeout')
      },
    )

    expect(attempt.status).toBe('ambiguous')
    const synchronized = await runFinalHydrationAttempt(
      async () => true,
      () => hydrateAfterWrites(
        createSerialTaskQueue(),
        async () => {
          events.push('GET authoritative')
          return serverPayload
        },
        () => null,
      ),
    )
    expect(synchronized.status).toBe('ready')
    if (synchronized.status === 'ready') {
      expect(synchronized.value).toEqual({ payload: authoritativePayload, source: 'remote' })
    }
    expect(events).toEqual(['POST committed', 'GET authoritative'])
    expect(events).not.toContain('PUT old payload')
  })
})

describe('final project registry sequencing', () => {
  it('allows an abstract-style mutation to retry after its first failure without a new text edit', async () => {
    const projectKey = `mutation-retry-${Date.now()}`
    let attempts = 0
    const mutation = async () => {
      attempts += 1
      if (attempts === 1) throw new Error('mutation failed')
      return 'updated'
    }
    const runMutation = () => runAfterRequiredFinalSave(
      async () => { await waitForProjectFinalSaves(projectKey); return true },
      () => enqueueProjectFinalMutation(projectKey, mutation),
    )

    await expect(runMutation()).rejects.toThrow('mutation failed')
    await expect(getProjectFinalWriteQueue(projectKey).whenIdle()).resolves.toBeUndefined()
    await expect(runMutation()).resolves.toEqual({ executed: true, value: 'updated' })
    expect(attempts).toBe(2)
  })

  it('does not request a report for save A while pending B exists and rejects the old report after a newer edit', async () => {
    const projectKey = `report-order-${Date.now()}`
    const pending = createPendingSaveController<FinalPatentDraftPayload>()
    const payloadA = { ...makePayload(), title: 'A' }
    const payloadB = { ...payloadA, technical_field: 'B' }
    const payloadC = { ...payloadB, background_art: 'C' }
    const events: string[] = []
    const appliedReports: string[] = []
    let releaseA!: () => void
    const saveAGate = new Promise<void>(resolve => { releaseA = resolve })

    const saveA = enqueueProjectFinalPayloadSave(projectKey, payloadA, async () => {
      events.push('PUT A:start')
      await saveAGate
      events.push('PUT A:end')
    })
    pending.mark(payloadB)
    await Promise.resolve()
    expect(isProjectFinalReadCurrent(projectKey, payloadA, 0, pending.hasPending())).toBe(false)
    releaseA()
    await saveA

    const acknowledgedA = getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)!
    if (isProjectFinalReadCurrent(projectKey, acknowledgedA.payload, acknowledgedA.version, pending.hasPending())) {
      events.push('report A')
    }
    expect(events).toEqual(['PUT A:start', 'PUT A:end'])

    const next = pending.take()!
    const saveB = enqueueProjectFinalPayloadSave(projectKey, next, async () => {
      events.push('PUT B')
    })
    expect(isProjectFinalReadCurrent(projectKey, next, acknowledgedA.version, pending.hasPending())).toBe(false)
    await saveB
    const acknowledgedB = getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectKey)!
    if (isProjectFinalReadCurrent(projectKey, acknowledgedB.payload, acknowledgedB.version, pending.hasPending())) {
      events.push('report B')
    }

    expect(events).toEqual(['PUT A:start', 'PUT A:end', 'PUT B', 'report B'])

    pending.mark(payloadC)
    if (isProjectFinalReadCurrent(projectKey, acknowledgedB.payload, acknowledgedB.version, pending.hasPending())) {
      appliedReports.push('stale B report')
    }
    expect(appliedReports).toEqual([])
  })
})

describe('latest-only final reads', () => {
  it('does not apply an older request that resolves after a newer one', async () => {
    const runner = createLatestOnlyRunner()
    let resolveOld!: (value: string) => void
    let resolveNew!: (value: string) => void
    const oldRequest = new Promise<string>(resolve => { resolveOld = resolve })
    const newRequest = new Promise<string>(resolve => { resolveNew = resolve })
    const applied: string[] = []

    const oldRun = runner.run(() => oldRequest, value => { applied.push(value) })
    const newRun = runner.run(() => newRequest, value => { applied.push(value) })
    resolveNew('new')
    await newRun
    resolveOld('old')
    await oldRun

    expect(applied).toEqual(['new'])
  })

  it('does not apply a response after invalidation', async () => {
    const runner = createLatestOnlyRunner()
    let resolveRequest!: (value: string) => void
    const request = new Promise<string>(resolve => { resolveRequest = resolve })
    const applied: string[] = []

    const run = runner.run(() => request, value => { applied.push(value) })
    runner.invalidate()
    resolveRequest('late')
    await run

    expect(applied).toEqual([])
  })
})

describe('final figure refresh state', () => {
  const existing = [{ index: 1, name: 'existing.svg', url: '/figures/1' }]

  it('preserves the last visible figures when a refresh fails', () => {
    expect(resolveFinalFiguresAfterRefresh(existing, { ok: false })).toBe(existing)
  })

  it('replaces visible figures after a successful refresh', () => {
    const refreshed = [{ index: 2, name: 'refreshed.svg', url: '/figures/2' }]
    expect(resolveFinalFiguresAfterRefresh(existing, { ok: true, figures: refreshed })).toBe(refreshed)
  })
})

describe('formal export guard', () => {
  const exportUrl = '/api/projects/p1/export/final?doc=all'

  it('does not return a navigation target while compliance is unknown or blocked', () => {
    expect(resolveFormalExportUrl(null, exportUrl)).toBeNull()
    expect(resolveFormalExportUrl(makeReport([makeIssue('must_fix')]), exportUrl)).toBeNull()
  })

  it('returns the export URL when there are no active blockers', () => {
    const report = makeReport([makeIssue('suggestion'), makeIssue('must_fix', { waived: true })])

    expect(resolveFormalExportUrl(report, exportUrl)).toBe(exportUrl)
  })
})
