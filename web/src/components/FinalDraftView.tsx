import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import type {
  FinalComplianceIssue,
  FinalComplianceReport,
  FinalPatentClaim,
  FinalPatentDraftPayload,
} from '../lib/finalCompliance'
import { FlowchartEditor } from './FlowchartEditor'
import { Icon } from './Icon'

type TabType = 'spec' | 'claims' | 'abstract' | 'figures'
type DraftListField = 'beneficial_effects' | 'figure_descriptions'

export interface FinalFigure {
  index: number
  name: string
  url: string
  editable?: boolean
}

interface FinalDraftViewProps {
  projectId: string
  payload: FinalPatentDraftPayload
  report: FinalComplianceReport | null
  locateIssue: FinalComplianceIssue | null
  figures: FinalFigure[]
  busy: boolean
  onChange: (update: FinalDraftUpdate) => Promise<void> | void
  onGenerateFigures: () => Promise<void> | void
  onAbstractFigureChange: (index: number | null) => Promise<void> | void
  onRegisterCommitter?: (committer: (() => Promise<boolean>) | null) => void
}

type RegisterDirtyEditor = (key: string, commit: () => Promise<void> | void) => () => void
export type FinalDraftUpdate = FinalPatentDraftPayload
  | ((current: FinalPatentDraftPayload) => FinalPatentDraftPayload)

const CITE_MARKER = /\[\[cite:[A-Za-z0-9_-]+\]\]/g

export interface DirtyEditorRegistry {
  register(key: string, commit: () => Promise<void> | void): () => void
  flush(): Promise<boolean>
  hasDirty(): boolean
}

export function createDirtyEditorRegistry(): DirtyEditorRegistry {
  const commits = new Map<string, () => Promise<void> | void>()
  return {
    register(key, commit) {
      commits.set(key, commit)
      return () => {
        if (commits.get(key) === commit) commits.delete(key)
      }
    },
    async flush() {
      for (const [key, commit] of [...commits]) {
        try {
          await commit()
          if (commits.get(key) === commit) commits.delete(key)
        } catch {
          return false
        }
      }
      return true
    },
    hasDirty() {
      return commits.size > 0
    },
  }
}

export function finalFieldTab(field: string): TabType {
  if (field === 'claims' || field === 'claim_number' || field.startsWith('claims.')) return 'claims'
  if (field === 'abstract_figure_index') return 'figures'
  if (field === 'abstract_text') return 'abstract'
  if (
    field === 'references' || field.startsWith('references.')
    || field === 'avoidance_notes' || field.startsWith('avoidance_notes.')
    || field === 'glossary' || field.startsWith('glossary.')
  ) return 'spec'
  return 'spec'
}

function versionedFigureUrl(url: string, version: number): string {
  return `${url}${url.includes('?') ? '&' : '?'}v=${version}`
}

export function resolveDialogTabTarget(
  focusableCount: number,
  activeIndex: number,
  shiftKey: boolean,
): number | null {
  if (focusableCount <= 0) return null
  if (activeIndex < 0) return shiftKey ? focusableCount - 1 : 0
  if (shiftKey && activeIndex === 0) return focusableCount - 1
  if (!shiftKey && activeIndex === focusableCount - 1) return 0
  return null
}

function FigureLightbox({
  figure,
  version,
  returnFocus,
  onEdit,
  onClose,
}: {
  figure: FinalFigure
  version: number
  returnFocus: HTMLElement | null
  onEdit?: () => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    closeRef.current?.focus()
    return () => returnFocus?.focus()
  }, [returnFocus])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key !== 'Tab') return
      const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) ?? [])
      const activeIndex = focusable.indexOf(document.activeElement as HTMLElement)
      const targetIndex = resolveDialogTabTarget(focusable.length, activeIndex, event.shiftKey)
      if (targetIndex === null) return
      event.preventDefault()
      focusable[targetIndex]?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fig-lightbox" role="dialog" aria-modal="true" aria-label={`图${figure.index}放大预览`} onClick={onClose}>
      <div ref={dialogRef} className="fig-lightbox-inner" onClick={event => event.stopPropagation()}>
        <button ref={closeRef} type="button" className="fig-lightbox-close" onClick={onClose} aria-label="关闭附图预览" title="关闭（Esc）">×</button>
        <img src={versionedFigureUrl(figure.url, version)} alt={`图${figure.index}：${figure.name}`} />
        <div className="fig-lightbox-cap">
          <span>图{figure.index} · {figure.name}</span>
          {onEdit && (
            <button type="button" onClick={onEdit} title="编辑这张说明书附图">
              <Icon name="edit" /> 编辑附图
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function FigureEditorDialog({
  projectId,
  figure,
  version,
  returnFocus,
  onSaved,
  onClose,
}: {
  projectId: string
  figure: FinalFigure
  version: number
  returnFocus: HTMLElement | null
  onSaved: () => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    closeRef.current?.focus()
    return () => returnFocus?.focus()
  }, [returnFocus])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key !== 'Tab') return
      const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) ?? [])
      const activeIndex = focusable.indexOf(document.activeElement as HTMLElement)
      const targetIndex = resolveDialogTabTarget(focusable.length, activeIndex, event.shiftKey)
      if (targetIndex === null) return
      event.preventDefault()
      focusable[targetIndex]?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fig-editor-dialog" role="dialog" aria-modal="true" aria-label={`编辑图${figure.index}`} onClick={onClose}>
      <div ref={dialogRef} className="fig-editor-sheet" onClick={event => event.stopPropagation()}>
        <header className="fig-editor-head">
          <div>
            <strong>编辑说明书附图</strong>
            <span>图{figure.index} · 完整文字与连线会同步保存到导出文件</span>
          </div>
          <button ref={closeRef} type="button" onClick={onClose} aria-label="关闭附图编辑器" title="关闭（Esc）">
            <Icon name="x-circle" />
          </button>
        </header>
        <div className="fig-editor-body">
          <FlowchartEditor projectId={projectId} expanded reload={onSaved} version={version} />
        </div>
      </div>
    </div>
  )
}

export function FinalFiguresView({
  projectId,
  figures,
  abstractFigureIndex,
  busy,
  onGenerate,
  onAbstractFigureChange,
}: {
  projectId: string
  figures: FinalFigure[]
  abstractFigureIndex: number | null
  busy: boolean
  onGenerate: () => Promise<void> | void
  onAbstractFigureChange: (index: number | null) => Promise<void> | void
}) {
  const [zoom, setZoom] = useState<number | null>(null)
  const [editing, setEditing] = useState<number | null>(null)
  const [version, setVersion] = useState(0)
  const [selectionBusy, setSelectionBusy] = useState(false)
  const zoomReturnFocus = useRef<HTMLButtonElement | null>(null)
  const editReturnFocus = useRef<HTMLElement | null>(null)
  const zoomedFigure = figures.find(figure => figure.index === zoom)
  const editedFigure = figures.find(figure => figure.index === editing && figure.editable)

  async function generate() {
    await onGenerate()
    setVersion(current => current + 1)
  }

  return (
    <section className="final-figures" aria-labelledby="final-figures-title">
      <div className="final-figures-head">
        <div>
          <h2 id="final-figures-title">说明书附图</h2>
          <span>{figures.length > 0 ? `共 ${figures.length} 张` : '尚未生成'}</span>
        </div>
        <button type="button" disabled={busy} onClick={() => { void generate() }}>
          <Icon name="flowchart" /> {figures.length > 0 ? '重新生成' : '生成附图'}
        </button>
      </div>

      {figures.length === 0 ? (
        <div className="final-figures-empty">
          <Icon name="flowchart" size={24} />
          <strong>暂无说明书附图</strong>
          <span>生成后可在这里查看全部附图并选择摘要附图。</span>
        </div>
      ) : (
        <>
          <div className="final-figures-grid">
            {figures.map(figure => (
              <figure key={figure.index} className="final-figure-item">
                <button
                  type="button"
                  className="final-figure-preview"
                  onClick={event => {
                    zoomReturnFocus.current = event.currentTarget
                    setZoom(figure.index)
                  }}
                  aria-label={`放大预览图${figure.index}`}
                >
                  <img src={versionedFigureUrl(figure.url, version)} alt={`图${figure.index}：${figure.name}`} />
                </button>
                <figcaption>
                  <span><strong>图{figure.index}</strong><span title={figure.name}>{figure.name}</span></span>
                  <span className="final-figure-actions">
                    {figure.index === abstractFigureIndex && <em>摘要附图</em>}
                    {figure.editable && (
                      <button
                        type="button"
                        onClick={event => {
                          editReturnFocus.current = event.currentTarget
                          setEditing(figure.index)
                        }}
                        title={`编辑图${figure.index}`}
                      >
                        <Icon name="edit" /> 编辑附图
                      </button>
                    )}
                  </span>
                </figcaption>
              </figure>
            ))}
          </div>

          <section className="final-figure-abstract" data-final-field="abstract_figure_index">
            <div>
              <label htmlFor="final-abstract-figure-select">设置摘要附图</label>
              <span>从现有说明书附图中指定一张用于摘要。</span>
            </div>
            <select
              id="final-abstract-figure-select"
              aria-label="设置摘要附图"
              value={abstractFigureIndex ?? ''}
              disabled={busy || selectionBusy}
              onChange={async event => {
                const index = event.target.value === '' ? null : Number(event.target.value)
                setSelectionBusy(true)
                try { await onAbstractFigureChange(index) } finally { setSelectionBusy(false) }
              }}
            >
              <option value="">无摘要附图</option>
              {figures.map(figure => <option key={figure.index} value={figure.index}>图{figure.index} · {figure.name}</option>)}
            </select>
          </section>
        </>
      )}

      {zoomedFigure && (
        <FigureLightbox
          figure={zoomedFigure}
          version={version}
          returnFocus={zoomReturnFocus.current}
          onEdit={zoomedFigure.editable ? () => {
            editReturnFocus.current = zoomReturnFocus.current
            setZoom(null)
            setEditing(zoomedFigure.index)
          } : undefined}
          onClose={() => setZoom(null)}
        />
      )}
      {editedFigure && (
        <FigureEditorDialog
          projectId={projectId}
          figure={editedFigure}
          version={version}
          returnFocus={editReturnFocus.current}
          onSaved={() => setVersion(current => current + 1)}
          onClose={() => setEditing(null)}
        />
      )}
    </section>
  )
}

function normalizedFinalField(field: string): string {
  if (field === 'claim_number' || field.startsWith('claims.')) return 'claims'
  if (field.startsWith('references.')) return 'references'
  if (field.startsWith('avoidance_notes.')) return 'avoidance_notes'
  if (field.startsWith('glossary.')) return 'glossary'
  return field
}

function escapeAttributeValue(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
}

export function finalIssueSelector(issue: FinalComplianceIssue): string {
  const field = escapeAttributeValue(normalizedFinalField(issue.field))
  let selector = `[data-final-field="${field}"]`
  if (issue.list_index != null) selector += `[data-final-list-index="${issue.list_index}"]`
  if (issue.claim_number != null) selector += `[data-final-claim-number="${issue.claim_number}"]`
  return selector
}

export function updateFinalDraftField<K extends keyof FinalPatentDraftPayload>(
  payload: FinalPatentDraftPayload,
  field: K,
  value: FinalPatentDraftPayload[K],
): FinalPatentDraftPayload {
  return { ...payload, [field]: value }
}

export function updateFinalDraftListItem(
  payload: FinalPatentDraftPayload,
  field: DraftListField,
  index: number,
  value: string,
): FinalPatentDraftPayload {
  const nextList = payload[field].map((item, itemIndex) => itemIndex === index ? value : item)
  return updateFinalDraftField(payload, field, nextList)
}

export function updateFinalClaim(
  payload: FinalPatentDraftPayload,
  index: number,
  patch: Partial<FinalPatentClaim>,
): FinalPatentDraftPayload {
  const claims = payload.claims.map((claim, claimIndex) => (
    claimIndex === index ? { ...claim, ...patch } : claim
  ))
  return updateFinalDraftField(payload, 'claims', claims)
}

function cleanFinalText(text: string): string {
  let value = text.replace(CITE_MARKER, '')
  value = value.replace(
    /(?<![A-Za-z0-9])(?:CN|US|EP|WO|JP|KR|DE|GB|FR|RU|IN)\s*\d{3,14}[A-Z](?:\d+)?(?![A-Za-z0-9])/gi,
    '',
  )
  value = value.replace(/(?:现有技术|已知方案|已知文献)\s*如\s*所述/g, '现有技术中')
  value = value.replace(/如\s*所述/g, '据现有技术')
  value = value.replace(/(以及|及|和|或)\s*[、,，；;]/g, '$1')
  value = value.replace(/\s+([，。！？；：、])/g, '$1')
  value = value.replace(/([，。！？；：、])\s*(?=[，。！？；：、])/g, '$1')
  return value
}

export type FilingPreviewBlock =
  | { kind: 'paragraph'; number: string; text: string }
  | { kind: 'formula'; formula: string; equationNumber: string }

export type FilingSpecificationSections = Record<
  'technical_field' | 'background_art' | 'invention_content' | 'beneficial_effects' | 'figure_descriptions' | 'embodiments',
  FilingPreviewBlock[]
>

function stripFilingParagraphNumber(text: string): string {
  return text.replace(/^\s*(?:(?:\[\s*\d{4}\s*\]|［\s*\d{4}\s*］)\s*)+/, '').trim()
}

function collapseFilingSoftBreaks(text: string): string {
  return text.replace(/[ \t]*\n[ \t]*/g, '').trim()
}

function sourceFilingBlocks(text: string): string[] {
  return cleanFinalText(text || '')
    .replace(/\r\n?/g, '\n')
    .split(/\n[ \t]*\n+/)
    .map(block => block.trim())
    .filter(Boolean)
}

const STRONG_FILING_START = /(?<=[。！？])(?=(?:为(?:解决|实现|达到|克服)|本发明(?:还|进一步|同时|另一方面|又)|进一步地|更进一步地|优选地|较佳地|具体地|作为(?:一种|优选|进一步|对上述|本发明)|现有技术|然而|但是|因此|鉴于此|实施例\s*\d*|在本实施例中|步骤\s*S?\d+\s*[、，,:：]|S\d+\s*[、，,:：]|[\u3400-\u9fffA-Za-z0-9]{1,24}(?:模块|单元|组件|机构)\s*[，,]))/gu
const FILING_POINT_AFTER_DELIMITER = /(?<=[：；;])(?=(?:步骤\s*S?\d+\s*[、，,:：]|S\d+\s*[、，,:：]|[（(]\s*\d+\s*[）)]|[\u3400-\u9fffA-Za-z0-9]{1,24}(?:模块|单元|组件|机构)\s*[，,]))/gu

function splitFilingProseParagraphs(text: string): string[] {
  const value = collapseFilingSoftBreaks(text)
  if (!value) return []
  const marked = value
    .replace(STRONG_FILING_START, '\n\n')
    .replace(FILING_POINT_AFTER_DELIMITER, '\n\n')
  return marked.split(/\n\s*\n/).map(part => part.trim()).filter(Boolean)
}

function isStrictPlainFormula(value: string): boolean {
  const text = value.trim()
  if (!text || text.length > 256 || /\n/.test(text) || /[.,;:。，；：！？]$/.test(text)) return false
  if (/[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff]/u.test(text)) return false
  return /^[A-Za-z0-9\u0370-\u03ff\u1d00-\u1d7f\s=<>≤≥≠≈±×÷∑∫√+*/^_\\().,{}\[\]|-]+$/u.test(text)
    && /[=<>≤≥≠≈]/u.test(text)
    && /[A-Za-z0-9\u0370-\u03ff]/u.test(text)
}

function parseNumberedFormula(value: string): { formula: string; equationNumber: string } | null {
  const tagged = value.trim().match(/^\$\$([\s\S]*?)\\tag\s*\{\s*(\d+)\s*\}\s*\$\$$/)
  if (tagged) return { formula: tagged[1].trim(), equationNumber: tagged[2] }
  const numbered = value.trim().match(/^([\s\S]+?)\s*[（(]\s*(\d+)\s*[）)]$/)
  if (!numbered) return null
  let formula = numbered[1].trim()
  if (formula.startsWith('$$') && formula.endsWith('$$')) formula = formula.slice(2, -2).trim()
  else if (!isStrictPlainFormula(formula)) return null
  return { formula, equationNumber: numbered[2] }
}

function appendFilingText(
  target: FilingPreviewBlock[],
  text: string,
  nextNumber: () => string,
) {
  const blocks = sourceFilingBlocks(text)
  for (let index = 0; index < blocks.length; index += 1) {
    const numberedFormula = parseNumberedFormula(blocks[index])
    if (numberedFormula) {
      target.push({ kind: 'formula', ...numberedFormula })
      continue
    }
    const displayFormula = blocks[index].match(/^\$\$([\s\S]*?)\$\$$/)
    const followingNumber = blocks[index + 1]?.match(/^[（(]\s*(\d+)\s*[）)]$/)
    if (displayFormula && followingNumber) {
      target.push({ kind: 'formula', formula: displayFormula[1].trim(), equationNumber: followingNumber[1] })
      index += 1
      continue
    }
    const body = stripFilingParagraphNumber(blocks[index])
    for (const paragraph of splitFilingProseParagraphs(body)) {
      target.push({ kind: 'paragraph', number: nextNumber(), text: paragraph })
    }
  }
}

export function buildFilingSpecificationSections(
  payload: FinalPatentDraftPayload,
  includeFigureDescriptions: boolean,
): FilingSpecificationSections {
  let paragraphNumber = 0
  const nextNumber = () => `[${String(++paragraphNumber).padStart(4, '0')}]`
  const sections: FilingSpecificationSections = {
    technical_field: [],
    background_art: [],
    invention_content: [],
    beneficial_effects: [],
    figure_descriptions: [],
    embodiments: [],
  }
  appendFilingText(sections.technical_field, payload.technical_field, nextNumber)
  appendFilingText(sections.background_art, payload.background_art, nextNumber)
  appendFilingText(sections.invention_content, payload.invention_content, nextNumber)

  const effects = payload.beneficial_effects
    .map(item => collapseFilingSoftBreaks(stripFilingParagraphNumber(cleanFinalText(item))).replace(/[。；;\s]+$/, ''))
    .filter(Boolean)
  if (effects.length) {
    sections.beneficial_effects.push({
      kind: 'paragraph',
      number: nextNumber(),
      text: '与现有技术相比，本发明具有以下有益效果：',
    })
    effects.forEach((effect, index) => {
      sections.beneficial_effects.push({
        kind: 'paragraph',
        number: nextNumber(),
        text: `（${index + 1}）${effect}。`,
      })
    })
  }

  if (includeFigureDescriptions) {
    const descriptions = payload.figure_descriptions
      .map(item => collapseFilingSoftBreaks(stripFilingParagraphNumber(cleanFinalText(item))).replace(/[。；;\s]+$/, ''))
      .filter(Boolean)
    descriptions.forEach((description, index) => {
      sections.figure_descriptions.push({
        kind: 'paragraph',
        number: nextNumber(),
        text: description + (index === descriptions.length - 1 ? '。' : '；'),
      })
    })
  }
  appendFilingText(sections.embodiments, payload.embodiments, nextNumber)
  return sections
}

export function splitFilingClaimParagraphs(text: string): string[] {
  const output: string[] = []
  for (const sourceLine of cleanFinalText(text || '').split(/[\r\n]+/)) {
    let line = sourceLine.trim()
    if (!line) continue
    const lead = line.match(/(?:包括|包含)(?:以下)?[：:]/)
    if (lead?.index !== undefined) {
      const end = lead.index + lead[0].length
      if (end < line.length) {
        output.push(line.slice(0, end).trim())
        line = line.slice(end).trim()
      }
    }
    output.push(...line.split(/(?<=[；;])\s*/).map(item => item.trim()).filter(Boolean))
  }
  return output
}

function renderFinalText(text: string): JSX.Element[] {
  const cleaned = cleanFinalText(text)
  const parts: JSX.Element[] = []
  let lastIndex = 0
  let key = 0
  type Segment = { start: number; end: number; type: 'latex' | 'todo' | 'warn'; content: string; display?: boolean }
  const segments: Segment[] = []

  let match: RegExpExecArray | null
  const blockRegex = /\$\$(.*?)\$\$/gs
  while ((match = blockRegex.exec(cleaned)) !== null) {
    segments.push({ start: match.index, end: match.index + match[0].length, type: 'latex', content: match[1], display: true })
  }
  const inlineRegex = /\$([^$\n]+?)\$/g
  while ((match = inlineRegex.exec(cleaned)) !== null) {
    if (!segments.some(segment => match!.index >= segment.start && match!.index < segment.end)) {
      segments.push({ start: match.index, end: match.index + match[0].length, type: 'latex', content: match[1] })
    }
  }
  for (const [regex, type] of [
    [/［待填写：[^］]*］/g, 'todo'],
    [/［待核对：[^］]*］/g, 'warn'],
  ] as const) {
    while ((match = regex.exec(cleaned)) !== null) {
      if (!segments.some(segment => match!.index >= segment.start && match!.index < segment.end)) {
        segments.push({ start: match.index, end: match.index + match[0].length, type, content: match[0] })
      }
    }
  }
  segments.sort((left, right) => left.start - right.start)

  for (const segment of segments) {
    if (lastIndex < segment.start) parts.push(<span key={key++}>{cleaned.slice(lastIndex, segment.start)}</span>)
    if (segment.type === 'latex') {
      const html = katex.renderToString(segment.content, { throwOnError: false, displayMode: segment.display })
      parts.push(<span key={key++} className={segment.display ? 'kx-block' : ''} dangerouslySetInnerHTML={{ __html: html }} />)
    } else {
      parts.push(
        <mark
          key={key++}
          className={segment.type === 'todo' ? 'fill-todo' : 'fill-warn'}
          title={segment.type === 'todo' ? '需要补充的内容' : '需要人工核对的内容'}
        >
          {segment.content}
        </mark>,
      )
    }
    lastIndex = segment.end
  }
  if (lastIndex < cleaned.length) parts.push(<span key={key++}>{cleaned.slice(lastIndex)}</span>)
  return parts.length ? parts : [<span key={0}>{cleaned}</span>]
}

function FilingPreview({ blocks, fallback }: { blocks: FilingPreviewBlock[]; fallback?: string }) {
  if (!blocks.length) {
    return <div className="final-field-value is-empty">{renderFinalText(fallback || '（未填写）')}</div>
  }
  return (
    <div className="filing-preview">
      {blocks.map((block, index) => block.kind === 'paragraph' ? (
        <p className="filing-paragraph" key={`${block.number}-${index}`}>
          <span className="filing-paragraph-number">{block.number}</span>
          <span className="filing-paragraph-copy">{renderFinalText(block.text)}</span>
        </p>
      ) : (
        <div className="filing-formula" key={`formula-${block.equationNumber}-${index}`}>
          {renderFinalText(`$$${block.formula}\\tag{${block.equationNumber}}$$`)}
        </div>
      ))}
    </div>
  )
}

function EditableField({
  field,
  label,
  value,
  multiline = true,
  displayBlocks,
  onSave,
  registerDirty,
}: {
  field: keyof FinalPatentDraftPayload
  label: string
  value: string
  multiline?: boolean
  displayBlocks?: FilingPreviewBlock[]
  onSave: (value: string) => Promise<void> | void
  registerDirty: RegisterDirtyEditor
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(value)

  const commitDraft = useCallback(async () => {
    await onSave(draft)
    setEditing(false)
  }, [draft, onSave])

  useEffect(() => {
    setDraft(value)
    setEditing(false)
  }, [value])

  useEffect(() => {
    if (!editing || draft === value) return
    return registerDirty(String(field), commitDraft)
  }, [commitDraft, draft, editing, field, registerDirty, value])

  return (
    <section className={`final-field final-field-${field}`} data-final-field={field}>
      <div className="final-field-head">
        <h2>{label}</h2>
        {!editing && (
          <button type="button" onClick={() => setEditing(true)} title={`编辑${label}`}>
            <Icon name="edit" /> 编辑
          </button>
        )}
      </div>
      {editing ? (
        <div className="final-field-editor">
          {multiline ? (
            <textarea value={draft} onChange={event => setDraft(event.target.value)} autoFocus />
          ) : (
            <input value={draft} onChange={event => setDraft(event.target.value)} autoFocus />
          )}
          <div className="final-field-actions">
            <button
              type="button"
              onClick={() => { void commitDraft().catch(() => undefined) }}
              title={`保存${label}`}
            >
              <Icon name="check-circle" /> 保存
            </button>
            <button type="button" className="ghost" onClick={() => { setDraft(value); setEditing(false) }} title="取消编辑">
              <Icon name="x-circle" /> 取消
            </button>
          </div>
        </div>
      ) : (
        displayBlocks
          ? <FilingPreview blocks={displayBlocks} fallback={value ? undefined : '（未填写）'} />
          : <div className={`final-field-value ${value ? '' : 'is-empty'}`}>{renderFinalText(value || '（未填写）')}</div>
      )}
    </section>
  )
}

function EditableList({
  field,
  label,
  values,
  headingLevel = 2,
  displayBlocks,
  onChange,
  registerDirty,
}: {
  field: DraftListField
  label: string
  values: string[]
  headingLevel?: 2 | 3
  displayBlocks?: FilingPreviewBlock[]
  onChange: (values: string[]) => Promise<void> | void
  registerDirty: RegisterDirtyEditor
}) {
  const [editingIndex, setEditingIndex] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [adding, setAdding] = useState(false)
  const Heading = headingLevel === 3 ? 'h3' : 'h2'
  const commitDraft = useCallback(async () => {
    if (editingIndex !== null) {
      await onChange(values.map((item, itemIndex) => itemIndex === editingIndex ? draft : item))
      setEditingIndex(null)
      return
    }
    if (adding) {
      if (!draft.trim()) throw new Error('新增内容不能为空')
      await onChange([...values, draft])
      setAdding(false)
      setDraft('')
    }
  }, [adding, draft, editingIndex, onChange, values])

  useEffect(() => {
    setEditingIndex(null)
    setAdding(false)
    setDraft('')
  }, [values])

  useEffect(() => {
    const original = editingIndex === null ? null : values[editingIndex]
    const dirty = (editingIndex !== null && draft !== original) || (adding && draft.length > 0)
    if (!dirty) return
    return registerDirty(`${field}:${editingIndex ?? 'new'}`, commitDraft)
  }, [adding, commitDraft, draft, editingIndex, field, registerDirty, values])

  return (
    <section className={`final-field final-field-list final-field-${field}`} data-final-field={field}>
      <div className="final-field-head">
        <Heading>{label}</Heading>
        <button type="button" onClick={() => { setDraft(''); setAdding(true); setEditingIndex(null) }} title={`新增${label}`}>
          <Icon name="edit" /> 新增
        </button>
      </div>
      {editingIndex === null && displayBlocks ? (
        <div className="final-list-formal-preview">
          <FilingPreview blocks={displayBlocks} />
          <div className="final-list-formal-actions">
            {values.map((value, index) => (
              <span key={`${index}-${value.slice(0, 16)}`} data-final-field={field} data-final-list-index={index}>
                <button type="button" onClick={() => { setDraft(value); setEditingIndex(index); setAdding(false) }} title={`编辑${label}第${index + 1}项`}>
                  <Icon name="edit" /> 编辑第{index + 1}项
                </button>
                <button type="button" className="ghost" onClick={() => onChange(values.filter((_, itemIndex) => itemIndex !== index))} title={`删除${label}第${index + 1}项`}>
                  <Icon name="x-circle" /> 删除
                </button>
              </span>
            ))}
          </div>
        </div>
      ) : <ol className="final-field-list-items">
        {values.map((value, index) => (
          <li key={`${index}-${value.slice(0, 16)}`} data-final-field={field} data-final-index={index} data-final-list-index={index}>
            {editingIndex === index ? (
              <div className="final-field-editor">
                <textarea value={draft} onChange={event => setDraft(event.target.value)} autoFocus />
                <div className="final-field-actions">
                  <button type="button" onClick={() => { void commitDraft().catch(() => undefined) }} title={`保存${label}第${index + 1}项`}>
                    <Icon name="check-circle" /> 保存
                  </button>
                  <button type="button" className="ghost" onClick={() => setEditingIndex(null)} title="取消编辑">
                    <Icon name="x-circle" /> 取消
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div className="final-list-copy"><span className="final-list-index">{index + 1}.</span><span>{renderFinalText(value)}</span></div>
                <div className="final-list-actions">
                  <button type="button" onClick={() => { setDraft(value); setEditingIndex(index); setAdding(false) }} title={`编辑${label}第${index + 1}项`}>
                    <Icon name="edit" /> 编辑
                  </button>
                  <button type="button" className="ghost" onClick={() => onChange(values.filter((_, itemIndex) => itemIndex !== index))} title={`删除${label}第${index + 1}项`}>
                    <Icon name="x-circle" /> 删除
                  </button>
                </div>
              </>
            )}
          </li>
        ))}
      </ol>}
      {adding && (
        <div className="final-field-editor final-list-add">
          <textarea value={draft} onChange={event => setDraft(event.target.value)} autoFocus placeholder={`填写${label}`} />
          <div className="final-field-actions">
            <button type="button" disabled={!draft.trim()} onClick={() => { void commitDraft().catch(() => undefined) }} title={`保存新增${label}`}>
              <Icon name="check-circle" /> 保存
            </button>
            <button type="button" className="ghost" onClick={() => setAdding(false)} title="取消新增">
              <Icon name="x-circle" /> 取消
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

function ClaimsEditor({ payload, onChange, registerDirty }: {
  payload: FinalPatentDraftPayload
  onChange: (update: FinalDraftUpdate) => Promise<void> | void
  registerDirty: RegisterDirtyEditor
}) {
  const [editingIndex, setEditingIndex] = useState<number | null>(null)
  const [draft, setDraft] = useState<FinalPatentClaim>({ number: 1, text: '', is_independent: false })
  const [adding, setAdding] = useState(false)

  const commitDraft = useCallback(async () => {
    if (!draft.text.trim()) throw new Error('权利要求内容不能为空')
    if (editingIndex !== null) {
      await onChange(current => updateFinalClaim(current, editingIndex, draft))
      setEditingIndex(null)
      return
    }
    if (adding) {
      await onChange(current => updateFinalDraftField(current, 'claims', [...current.claims, draft]))
      setAdding(false)
    }
  }, [adding, draft, editingIndex, onChange, payload])

  useEffect(() => {
    setEditingIndex(null)
    setAdding(false)
  }, [payload])

  useEffect(() => {
    const original = editingIndex === null ? null : payload.claims[editingIndex]
    const dirty = editingIndex !== null
      ? Boolean(original && (
        original.number !== draft.number
        || original.text !== draft.text
        || original.is_independent !== draft.is_independent
      ))
      : adding && Boolean(draft.text || draft.is_independent)
    if (!dirty) return
    return registerDirty(`claims:${editingIndex ?? 'new'}`, commitDraft)
  }, [adding, commitDraft, draft, editingIndex, payload.claims, registerDirty])

  function claimEditor(saveLabel: string) {
    return (
      <div className="final-claim-editor">
        <div className="final-claim-meta">
          <label>
            权项号
            <input
              type="number"
              min={1}
              value={draft.number}
              onChange={event => setDraft(current => ({ ...current, number: Number(event.target.value) || 1 }))}
            />
          </label>
          <label className="final-claim-check">
            <input
              type="checkbox"
              checked={draft.is_independent}
              onChange={event => setDraft(current => ({ ...current, is_independent: event.target.checked }))}
            />
            独立权利要求
          </label>
        </div>
        <textarea value={draft.text} onChange={event => setDraft(current => ({ ...current, text: event.target.value }))} autoFocus />
        <div className="final-field-actions">
          <button type="button" onClick={() => { void commitDraft().catch(() => undefined) }} disabled={!draft.text.trim()} title={saveLabel}>
            <Icon name="check-circle" /> 保存
          </button>
          <button type="button" className="ghost" onClick={() => { setEditingIndex(null); setAdding(false) }} title="取消编辑">
            <Icon name="x-circle" /> 取消
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="final-claims" data-final-field="claims">
      <div className="final-claims-head">
        <div>
          <h2>权利要求书</h2>
          <span>{payload.claims.length} 条</span>
        </div>
        <button type="button" onClick={() => {
          const nextNumber = Math.max(0, ...payload.claims.map(claim => claim.number)) + 1
          setDraft({ number: nextNumber, text: '', is_independent: payload.claims.length === 0 })
          setEditingIndex(null)
          setAdding(true)
        }} title="新增权利要求">
          <Icon name="edit" /> 新增权项
        </button>
      </div>
      <ol className="final-claim-list">
        {payload.claims.map((claim, index) => (
          <li
            key={`${claim.number}-${index}`}
            data-final-field="claims"
            data-final-index={index}
            data-final-list-index={index}
            data-claim-number={claim.number}
            data-final-claim-number={claim.number}
          >
            {editingIndex === index ? claimEditor(`保存权利要求${claim.number}`) : (
              <>
                <div className="filing-claim">
                  <span className="filing-claim-number">{claim.number}.</span>
                  <div className="filing-claim-copy">
                    {splitFilingClaimParagraphs(claim.text).map((paragraph, paragraphIndex) => (
                      <p key={`${paragraphIndex}-${paragraph.slice(0, 12)}`}>{renderFinalText(paragraph)}</p>
                    ))}
                  </div>
                </div>
                <div className="final-list-actions">
                  <button type="button" onClick={() => { setDraft({ ...claim }); setEditingIndex(index); setAdding(false) }} title={`编辑权利要求${claim.number}`}>
                    <Icon name="edit" /> 编辑
                  </button>
                  <button type="button" className="ghost" onClick={() => onChange(current => updateFinalDraftField(current, 'claims', current.claims.filter((_, claimIndex) => claimIndex !== index)))} title={`删除权利要求${claim.number}`}>
                    <Icon name="x-circle" /> 删除
                  </button>
                </div>
              </>
            )}
          </li>
        ))}
      </ol>
      {adding && (
        <div className="final-claim-add" data-final-field="claims">
          {claimEditor('保存新增权利要求')}
        </div>
      )}
    </div>
  )
}

function FinalReviewInfo({
  payload,
  report,
  open,
  busy,
  onOpenChange,
}: {
  payload: FinalPatentDraftPayload
  report: FinalComplianceReport | null
  open: boolean
  busy: boolean
  onOpenChange: (open: boolean) => void
}) {
  const hasReviewInfo = payload.references.length > 0 || payload.avoidance_notes.length > 0 || Boolean(report?.glossary.length)
  if (!hasReviewInfo) return null

  return (
    <details
      className="final-review-info"
      open={open}
      aria-disabled={busy}
      data-final-field="references"
      onClick={event => { if (busy) event.preventDefault() }}
      onToggle={event => {
        if (busy) {
          event.currentTarget.open = open
          return
        }
        onOpenChange(event.currentTarget.open)
      }}
    >
      <summary><Icon name="clipboard" /> 审阅信息</summary>
      <div className="final-review-grid">
        {payload.references.length > 0 && (
          <section data-final-field="references">
            <h3>依据来源</h3>
            <ul>{payload.references.map((reference, index) => (
              <li key={`${index}-${reference}`} data-final-field="references" data-final-list-index={index}>{reference}</li>
            ))}</ul>
          </section>
        )}
        {payload.avoidance_notes.length > 0 && (
          <section data-final-field="avoidance_notes">
            <h3>规避说明</h3>
            <ul>{payload.avoidance_notes.map((note, index) => (
              <li key={`${index}-${note}`} data-final-field="avoidance_notes" data-final-list-index={index}>{note}</li>
            ))}</ul>
          </section>
        )}
        {report && report.glossary.length > 0 && (
          <section data-final-field="glossary">
            <h3>术语表</h3>
            <dl>
              {report.glossary.map((entry, index) => (
                <div key={`${index}-${entry.canonical}`} data-final-field="glossary" data-final-list-index={index}>
                  <dt>{entry.canonical}</dt>
                  <dd>避免：{entry.avoid.join('、') || '无'} · 来源：{entry.source}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
      </div>
    </details>
  )
}

export function FinalDraftView({
  projectId,
  payload,
  report,
  locateIssue,
  figures,
  busy,
  onChange,
  onGenerateFigures,
  onAbstractFigureChange,
  onRegisterCommitter,
}: FinalDraftViewProps) {
  const [activeTab, setActiveTab] = useState<TabType>('spec')
  const [reviewOpen, setReviewOpen] = useState(() => Boolean(
    locateIssue && ['references', 'avoidance_notes', 'glossary'].includes(normalizedFinalField(locateIssue.field)),
  ))
  const dirtyEditors = useRef<DirtyEditorRegistry>(createDirtyEditorRegistry())
  const registerDirty = useCallback<RegisterDirtyEditor>(
    (key, commit) => dirtyEditors.current.register(key, commit),
    [],
  )
  const flushDirty = useCallback(() => dirtyEditors.current.flush(), [])
  const changeTab = useCallback(async (nextTab: TabType): Promise<boolean> => {
    if (nextTab === activeTab) return true
    if (!await flushDirty()) return false
    setActiveTab(nextTab)
    return true
  }, [activeTab, flushDirty])
  const charCount = useMemo(() => {
    if (activeTab === 'claims') return `${payload.claims.length} 条`
    if (activeTab === 'abstract') return `${cleanFinalText(payload.abstract_text).length} 字`
    if (activeTab === 'figures') return `${figures.length} 张`
    return `${[
      payload.title,
      payload.technical_field,
      payload.background_art,
      payload.invention_content,
      ...payload.beneficial_effects,
      ...payload.figure_descriptions,
      payload.embodiments,
    ].join('').replace(CITE_MARKER, '').length} 字`
  }, [activeTab, figures.length, payload])
  const filingSections = useMemo(
    () => buildFilingSpecificationSections(payload, figures.length > 0),
    [figures.length, payload],
  )

  useEffect(() => {
    onRegisterCommitter?.(flushDirty)
    return () => onRegisterCommitter?.(null)
  }, [flushDirty, onRegisterCommitter])

  useEffect(() => {
    if (!locateIssue) return
    let frame: number | null = null
    let cancelled = false
    ;(async () => {
      if (!await changeTab(finalFieldTab(locateIssue.field)) || cancelled) return
      if (['references', 'avoidance_notes', 'glossary'].includes(normalizedFinalField(locateIssue.field))) {
        setReviewOpen(true)
      }
      if (typeof window === 'undefined' || typeof document === 'undefined') return
      frame = window.requestAnimationFrame(() => {
        const exact = document.querySelector<HTMLElement>(finalIssueSelector(locateIssue))
        const fallback = document.querySelector<HTMLElement>(
          `[data-final-field="${escapeAttributeValue(normalizedFinalField(locateIssue.field))}"]`,
        )
        const target = exact ?? fallback
        if (!target) return
        target.scrollIntoView({ behavior: 'smooth', block: 'center' })
        target.classList.remove('is-final-located')
        void target.offsetWidth
        target.classList.add('is-final-located')
        const focusTarget = target.matches('button,input,textarea,select')
          ? target
          : target.querySelector<HTMLElement>('button,input,textarea,select')
        focusTarget?.focus({ preventScroll: true })
        window.setTimeout(() => target.classList.remove('is-final-located'), 1600)
      })
    })()
    return () => {
      cancelled = true
      if (frame !== null) window.cancelAnimationFrame(frame)
    }
  }, [changeTab, locateIssue])

  return (
    <div className="final-draft-tabs">
      <div className="tabs-head">
        <div className="final-tab-list" role="tablist" aria-label="终稿文书">
          <button type="button" role="tab" disabled={busy} aria-selected={activeTab === 'spec'} className={activeTab === 'spec' ? 'tab active' : 'tab'} onClick={() => { void changeTab('spec') }}>说明书</button>
          <button type="button" role="tab" disabled={busy} aria-selected={activeTab === 'claims'} className={activeTab === 'claims' ? 'tab active' : 'tab'} onClick={() => { void changeTab('claims') }}>权利要求书</button>
          <button type="button" role="tab" disabled={busy} aria-selected={activeTab === 'abstract'} className={activeTab === 'abstract' ? 'tab active' : 'tab'} onClick={() => { void changeTab('abstract') }}>说明书摘要</button>
          <button type="button" role="tab" disabled={busy} aria-selected={activeTab === 'figures'} className={activeTab === 'figures' ? 'tab active' : 'tab'} onClick={() => { void changeTab('figures') }}>说明书附图</button>
        </div>
        <span className="char-count">{charCount}</span>
      </div>

      <fieldset className="final-draft-fields" disabled={busy}>
      <div className="tabs-body">
        {activeTab === 'spec' && (
          <div className="final-specification">
            <EditableField registerDirty={registerDirty} field="title" label="发明名称" value={payload.title} multiline={false} onSave={value => onChange(current => updateFinalDraftField(current, 'title', value))} />
            <EditableField registerDirty={registerDirty} field="technical_field" label="技术领域" value={payload.technical_field} displayBlocks={filingSections.technical_field} onSave={value => onChange(current => updateFinalDraftField(current, 'technical_field', value))} />
            <EditableField registerDirty={registerDirty} field="background_art" label="背景技术" value={payload.background_art} displayBlocks={filingSections.background_art} onSave={value => onChange(current => updateFinalDraftField(current, 'background_art', value))} />
            <section className="final-invention-section">
              <EditableField registerDirty={registerDirty} field="invention_content" label="发明内容" value={payload.invention_content} displayBlocks={filingSections.invention_content} onSave={value => onChange(current => updateFinalDraftField(current, 'invention_content', value))} />
              <EditableList registerDirty={registerDirty} field="beneficial_effects" label="有益效果" headingLevel={3} values={payload.beneficial_effects} displayBlocks={filingSections.beneficial_effects} onChange={values => onChange(current => updateFinalDraftField(current, 'beneficial_effects', values))} />
            </section>
            {payload.figure_descriptions.length > 0 ? (
              <EditableList registerDirty={registerDirty} field="figure_descriptions" label="附图说明" values={payload.figure_descriptions} displayBlocks={filingSections.figure_descriptions} onChange={values => onChange(current => updateFinalDraftField(current, 'figure_descriptions', values))} />
            ) : (
              <div className="final-empty-list-action" data-final-field="figure_descriptions">
                <button type="button" onClick={() => onChange(current => updateFinalDraftField(current, 'figure_descriptions', ['']))} title="新增附图说明">
                  <Icon name="edit" /> 新增附图说明
                </button>
              </div>
            )}
            <EditableField registerDirty={registerDirty} field="embodiments" label="具体实施方式" value={payload.embodiments} displayBlocks={filingSections.embodiments} onSave={value => onChange(current => updateFinalDraftField(current, 'embodiments', value))} />
          </div>
        )}

        {activeTab === 'claims' && <ClaimsEditor payload={payload} onChange={onChange} registerDirty={registerDirty} />}

        {activeTab === 'abstract' && (
          <div className="final-abstract">
            <EditableField registerDirty={registerDirty} field="abstract_text" label="说明书摘要" value={payload.abstract_text} onSave={value => onChange(current => updateFinalDraftField(current, 'abstract_text', value))} />
          </div>
        )}

        {activeTab === 'figures' && (
          <FinalFiguresView
            projectId={projectId}
            figures={figures}
            abstractFigureIndex={payload.abstract_figure_index ?? null}
            busy={busy}
            onGenerate={onGenerateFigures}
            onAbstractFigureChange={onAbstractFigureChange}
          />
        )}

        <FinalReviewInfo payload={payload} report={report} open={reviewOpen} busy={busy} onOpenChange={setReviewOpen} />
      </div>
      </fieldset>
    </div>
  )
}
