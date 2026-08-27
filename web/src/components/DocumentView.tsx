import { useState, useRef, useEffect } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import { Icon } from './Icon'
import type { FieldSpec } from '../lib/stages'
import { api, type Citation } from '../lib/api'

// Continuous "document" rendering of a stage's structured fields. Same single
// source of truth as the form view — sections just flow as one paper. Each
// section supports select-to-annotate, click-to-edit, and per-section AI
// refine. For final_draft, [[cite:id]] markers render as clickable chips that
// jump to the citation in the side panel. LaTeX in $...$ / $$...$$ renders via
// KaTeX.

function mathNode(tex: string, display: boolean, key: number) {
  try {
    const html = katex.renderToString(tex, { throwOnError: false, displayMode: display })
    return <span key={key} className={display ? 'kx-block' : ''} dangerouslySetInnerHTML={{ __html: html }} />
  } catch {
    return <span key={key}>{display ? `$$${tex}$$` : `$${tex}$`}</span>
  }
}

// 就地填空：读模式下点击 ［待填写：…］ 直接就地填，写回字段（防抖自动保存），
// 填好后标记变成 ［已填：值］ 渲染为【蓝色】、空的是【琥珀色】、引用存疑 ［待核对：…］ 为只读警示。
type FillCtx = { onFill: (occIdx: number, newRaw: string) => void; n: { i: number } }
const FILL_RE = /［(?:待填写|已填|待核对)：[^］]*］/g

// 替换字段全文里第 idx 个填空/待核对标记（按出现顺序）
function replaceNthFill(value: string, idx: number, newRaw: string): string {
  const RE = /［(?:待填写|已填|待核对)：[^］]*］/g
  let c = 0, m: RegExpExecArray | null
  while ((m = RE.exec(value)) !== null) {
    if (c === idx) return value.slice(0, m.index) + newRaw + value.slice(m.index + m[0].length)
    c++
  }
  return value
}

function FillBlank({ raw, occIdx, fill }: { raw: string; occIdx: number; fill: FillCtx }) {
  const kind = raw.startsWith('［已填：') ? 'done' : raw.startsWith('［待核对：') ? 'warn' : 'todo'
  const inner = raw.slice(raw.indexOf('：') + 1, -1)
  const [editing, setEditing] = useState(false)
  const [val, setVal] = useState('')
  if (kind === 'warn') {   // 引用存疑：只读警示，不就地填
    return <mark className="fill-warn" title="引用来源存疑，请人工核对">{raw}</mark>
  }
  function commit() {
    const v = val.trim()
    setEditing(false)
    const newRaw = v ? `［已填：${v}］` : (kind === 'done' ? '［待填写：待补充］' : raw)
    if (newRaw !== raw) fill.onFill(occIdx, newRaw)
  }
  if (editing) {
    return (
      <input className="fill-input" autoFocus value={val}
        placeholder={kind === 'todo' ? inner : ''}
        onChange={e => setVal(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); commit() } else if (e.key === 'Escape') setEditing(false) }}
        onBlur={commit} />
    )
  }
  return (
    <mark className={kind === 'done' ? 'fill-done' : 'fill-todo'}
      title={kind === 'done' ? '已填写，点击可修改' : `待填写：${inner} —— 点击就地填写`}
      onClick={() => { setVal(kind === 'done' ? inner : ''); setEditing(true) }}>
      {kind === 'done' ? inner : `［待填写：${inner}］`}
    </mark>
  )
}

// split a plain-text run, wrapping self-eval「定位高亮」matches and 就地填空标记。
function hlSpans(str: string, hl: string | undefined, kref: { k: number }, fill?: FillCtx): any[] {
  const out: any[] = []
  let last = 0
  let m: RegExpExecArray | null
  FILL_RE.lastIndex = 0
  while ((m = FILL_RE.exec(str)) !== null) {
    if (m.index > last) out.push(...hlPlain(str.slice(last, m.index), hl, kref))
    const raw = m[0]
    if (fill) {
      out.push(<FillBlank key={kref.k++} raw={raw} occIdx={fill.n.i++} fill={fill} />)
    } else {   // 无就地填上下文（如比对视图）：静态高亮
      const cls = raw.startsWith('［已填：') ? 'fill-done' : raw.startsWith('［待核对：') ? 'fill-warn' : 'fill-todo'
      const shown = raw.startsWith('［已填：') ? raw.slice(raw.indexOf('：') + 1, -1) : raw
      out.push(<mark key={kref.k++} className={cls}>{shown}</mark>)
    }
    last = m.index + raw.length
  }
  if (last < str.length) out.push(...hlPlain(str.slice(last), hl, kref))
  return out
}
function hlPlain(str: string, hl: string | undefined, kref: { k: number }): any[] {
  if (!hl || hl.length < 2 || !str.includes(hl)) return [<span key={kref.k++}>{str}</span>]
  const out: any[] = []
  let idx = 0
  for (;;) {
    const p = str.indexOf(hl, idx)
    if (p < 0) { if (idx < str.length) out.push(<span key={kref.k++}>{str.slice(idx)}</span>); break }
    if (p > idx) out.push(<span key={kref.k++}>{str.slice(idx, p)}</span>)
    out.push(<mark key={kref.k++} className="se-hl">{hl}</mark>)
    idx = p + hl.length
  }
  return out
}

function renderWithCites(
  text: string,
  citeMap: Record<string, Citation>,
  onJump: (id: string) => void,
  highlight?: string,
  fill?: FillCtx
) {
  const nodes: any[] = []
  const kref = { k: 0 }
  let last = 0
  let m: RegExpExecArray | null
  // one pass: block math | inline math | [[cite:id]]
  const RE = /(\$\$[\s\S]+?\$\$)|(\$[^$\n]+?\$)|\[\[cite:([A-Za-z0-9_-]+)\]\]/g
  while ((m = RE.exec(text)) !== null) {
    if (m.index > last) nodes.push(...hlSpans(text.slice(last, m.index), highlight, kref, fill))
    if (m[1]) nodes.push(mathNode(m[1].slice(2, -2), true, kref.k++))
    else if (m[2]) nodes.push(mathNode(m[2].slice(1, -1), false, kref.k++))
    else {
      const id = m[3]; const c = citeMap[id]
      nodes.push(<a key={kref.k++} className="cite-chip" onClick={() => onJump(id)}>{c?.publication_number || c?.title?.slice(0, 12) || id}</a>)
    }
    last = m.index + m[0].length
  }
  if (last < text.length) nodes.push(...hlSpans(text.slice(last), highlight, kref, fill))
  return nodes
}

// Block-level render: pull markdown pipe-tables out (data sections present
// comparative/parametric data as tables — the only "图表" CNIPA allows inline in
// the 说明书 text) and render them as <table>; everything else flows through
// renderWithCites (inline math + [[cite:id]]).
function isTableSep(line: string): boolean {
  return line.includes('-') && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(line)
}
function splitRow(line: string): string[] {
  let s = line.trim()
  if (s.startsWith('|')) s = s.slice(1)
  if (s.endsWith('|')) s = s.slice(0, -1)
  return s.split('|').map(c => c.trim())
}
function renderBody(
  text: string, citeMap: Record<string, Citation>, onJump: (id: string) => void, highlight?: string, fill?: FillCtx
) {
  const lines = (text || '').split('\n')
  const out: any[] = []
  let i = 0, k = 0
  let buf: string[] = []
  const flush = () => {
    if (buf.some(l => l.trim())) out.push(<div key={`p${k++}`}>{renderWithCites(buf.join('\n'), citeMap, onJump, highlight, fill)}</div>)
    buf = []
  }
  while (i < lines.length) {
    if (lines[i].includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      flush()
      const header = splitRow(lines[i]); i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(splitRow(lines[i])); i++ }
      const ncol = Math.max(header.length, ...rows.map(r => r.length))
      out.push(
        <table key={`tb${k++}`} className="doc-table">
          <thead><tr>{Array.from({ length: ncol }).map((_, j) =>
            <th key={j}>{renderWithCites(header[j] || '', citeMap, onJump, highlight, fill)}</th>)}</tr></thead>
          <tbody>{rows.map((r, ri) =>
            <tr key={ri}>{Array.from({ length: ncol }).map((_, ci) =>
              <td key={ci}>{renderWithCites(r[ci] || '', citeMap, onJump, highlight, fill)}</td>)}</tr>)}</tbody>
        </table>
      )
    } else { buf.push(lines[i]); i++ }
  }
  flush()
  return out
}

function Section({
  field, value, citeMap, onChange, onRefine, onAnnotate, onJump, highlight
}: {
  field: FieldSpec
  value: any
  citeMap: Record<string, Citation>
  onChange: (v: any) => void
  onRefine: () => void
  onAnnotate: (quote: string) => void
  onJump: (id: string) => void
  highlight?: string
}) {
  const [editing, setEditing] = useState(false)
  const isList = field.type === 'list'
  const isClaims = field.type === 'claims'

  function annotateSelection() {
    const sel = window.getSelection()
    const t = sel?.toString().trim()
    if (t) onAnnotate(t)
  }

  return (
    <section id={'sec-' + field.key}>
      <h3>
        {field.label}
        <span className="sec-tools">
          <button className="doc-icon-btn" title={editing ? '完成编辑' : '编辑'} onClick={() => setEditing(e => !e)}>
            {editing ? '✓' : <Icon name="edit" />}
          </button>
          <button className="doc-icon-btn" title="AI 改写本节" onClick={onRefine}><Icon name="sparkles" /></button>
        </span>
      </h3>

      {isClaims ? (
        editing ? (
          <div>
            {(value || []).map((claim: any, i: number) => (
              <div className="listitem claim-item" key={i}>
                <span className="idx">{claim.number || i + 1}</span>
                <div className="claim-meta">
                  <label>
                    <input type="checkbox" checked={claim.is_independent || false}
                      onChange={e => { const n = [...value]; n[i] = {...claim, is_independent: e.target.checked}; onChange(n) }} />
                    独立权利要求
                  </label>
                </div>
                <textarea value={claim.text || ''} style={{ minHeight: 60 }}
                  onChange={e => { const n = [...value]; n[i] = {...claim, text: e.target.value}; onChange(n) }} />
                <button className="tiny danger" onClick={() => onChange(value.filter((_: any, j: number) => j !== i))}>×</button>
              </div>
            ))}
            <button className="tiny ghost" onClick={() => onChange([...(value || []), {number: (value||[]).length+1, text: '', is_independent: false}])}>+ 添加权利要求</button>
          </div>
        ) : (
          <ol className="claims-list" onMouseUp={annotateSelection}>
            {(value || []).map((claim: any, i: number) => {
              const tag = claim.is_independent ? '（独立权利要求）' : ''
              return (
                <li key={i} className={claim.is_independent ? 'independent' : 'dependent'}>
                  <span className="claim-tag">{tag}</span>
                  {renderWithCites(claim.text || '', citeMap, onJump, highlight,
                    { onFill: (idx, raw) => {
                        const n = [...value];
                        n[i] = {...claim, text: replaceNthFill(String(claim.text || ''), idx, raw)};
                        onChange(n)
                      }, n: { i: 0 } })}
                </li>
              )
            })}
          </ol>
        )
      ) : isList ? (
        editing ? (
          <div>
            {(value || []).map((item: string, i: number) => (
              <div className="listitem" key={i}>
                <span className="idx">{i + 1}</span>
                <textarea value={item} style={{ minHeight: 40 }}
                  onChange={e => { const n = [...value]; n[i] = e.target.value; onChange(n) }} />
                <button className="tiny danger" onClick={() => onChange(value.filter((_: any, j: number) => j !== i))}>×</button>
              </div>
            ))}
            <button className="tiny ghost" onClick={() => onChange([...(value || []), ''])}>+ 添加一项</button>
          </div>
        ) : (
          <ul onMouseUp={annotateSelection}>
            {(value || []).map((item: string, i: number) =>
              <li key={i}>{renderWithCites(item || '', citeMap, onJump, highlight,
                { onFill: (idx, raw) => { const n = [...value]; n[i] = replaceNthFill(String(item || ''), idx, raw); onChange(n) }, n: { i: 0 } })}</li>)}
          </ul>
        )
      ) : editing ? (
        <div
          className="sec-body"
          contentEditable
          suppressContentEditableWarning
          onInput={e => onChange((e.target as HTMLElement).innerText)}
          ref={el => { if (el && el.innerText !== (value || '')) el.innerText = value || '' }}
        />
      ) : (
        <div className="sec-body" onMouseUp={annotateSelection}>
          {renderBody(value || '（空）', citeMap, onJump, highlight,
            { onFill: (idx, raw) => onChange(replaceNthFill(String(value || ''), idx, raw)), n: { i: 0 } })}
        </div>
      )}
    </section>
  )
}

export function DocumentView({
  title, fields, payload, citations, setField, onRefineField, onAnnotate, locate
}: {
  title: string
  fields: FieldSpec[]
  payload: any
  citations: Citation[]
  setField: (k: string, v: any) => void
  onRefineField: (field: string) => void
  onAnnotate: (field: string, quote: string) => void
  locate?: { field: string; quote: string; nonce: number } | null
}) {
  void citations   // 交底书文档视图不渲染在先专利 cite-chip（那是终稿的事）；保留入参以兼容调用方

  function jumpToCite(id: string) {
    const el = document.getElementById('cite-' + id)
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.add('flash')
      setTimeout(() => el.classList.remove('flash'), 1300)
    }
  }

  // 批注「定位」：滚到目标 section 里被逐字高亮的原文片段并闪烁（与终稿一致）。
  useEffect(() => {
    if (!locate) return
    const t = setTimeout(() => {
      const sec = document.getElementById('sec-' + locate.field)
      if (!sec) return
      const mark = sec.querySelector('mark.se-hl') as HTMLElement | null
      ;(mark || sec).scrollIntoView({ behavior: 'smooth', block: 'center' })
      sec.classList.add('flash'); setTimeout(() => sec.classList.remove('flash'), 1400)
    }, 80)
    return () => clearTimeout(t)
  }, [locate?.nonce])
  const hlFor = (key: string) => (locate && locate.field === key ? locate.quote : undefined)

  return (
    <div className="paper">
      <div className="doc-title">{payload[title] || '（未命名）'}</div>
      {fields.filter(f => f.key !== title).map(f => (
        <Section
          key={f.key}
          field={f}
          value={payload[f.key]}
          citeMap={{}}
          onChange={v => setField(f.key, v)}
          onRefine={() => onRefineField(f.key)}
          onAnnotate={q => onAnnotate(f.key, q)}
          onJump={jumpToCite}
          highlight={hlFor(f.key)}
        />
      ))}
    </div>
  )
}

