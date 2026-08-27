import { useEffect, useRef, useState } from 'react'
import { api, type Annotation } from '../lib/api'
import { useToast } from './Toast'
import { Icon } from './Icon'
import { PatentabilityPanel } from './PatentabilityPanel'

// 交底书字段 → 中文标签（与 AgentChat 一致）
const DISC_LABELS: [string, string][] = [
  ['title', '发明名称'], ['technical_field', '技术领域'], ['background_overview', '背景技术'],
  ['closest_prior_art', '最接近现有技术'], ['background_problems', '要解决的技术问题'],
  ['core_innovation_points', '核心创新点'], ['method_flow', '方法流程'], ['system_design', '系统方案'],
  ['beneficial_effects', '有益效果'], ['implementation_details', '具体实施方式'], ['experiment_plan', '实验方案'],
]
const LIST_KEYS = new Set(['core_innovation_points', 'method_flow', 'beneficial_effects'])

function escHtml(s: string): string {
  return (s || '').replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' } as any)[c])
}
// 圈码数字 ①..⑳，超出退回 [n]
function circled(n: number): string { return n >= 1 && n <= 20 ? String.fromCharCode(0x2460 + n - 1) : `[${n}]` }
// 脚注式批注：被批注的原文片段仅加浅下划线 + 尾随小角标数字（如 ①），不再整段高亮。
// 角标可点（跳到批注条）；数字与下方批注条一一对应。fieldAnnos 需已带 _num。
// 同时高亮所有「［待填写：…］」占位符（黄底 + 独立 CSS class），
// 以及【疑似无来源数值】（橙红虚线底，hover 提示确认或留空）。
function highlightAnnos(text: string, fieldAnnos: Array<Annotation & { _num?: number }>, suspectVals?: string[]): string {
  let html = escHtml(text)
  // 先高亮待填写占位符（全局替换）
  html = html.replace(/［待填写：[^］]+］/g, m => `<mark class="placeholder-hl">${m}</mark>`)
  // 疑似无来源数值高亮（橙红虚线）——按值长度降序，避免短值先匹配吃掉长值的一部分
  for (const val of (suspectVals || []).filter(Boolean).sort((a, b) => b.length - a.length)) {
    const q = escHtml(val).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s*')
    try {
      const re = new RegExp(q, 'g')
      // 不重复染已在 mark 里的（简单跳过已含 <mark 的片段：用占位保护，最后不还原也无碍）
      html = html.replace(re, m => `<mark class="suspect-hl" title="⚠ 未见用户来源，请确认来源或改为 ［待填写：…］">${m}</mark>`)
    } catch { /* skip bad pattern */ }
  }
  // 再处理批注下划线
  const list = fieldAnnos.filter(a => a.quote && a.quote.trim().length > 1).sort((a, b) => b.quote.length - a.quote.length)
  for (const a of list) {
    const q = escHtml(a.quote).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+')
    try {
      const re = new RegExp(q, 'g')
      const sup = `<sup class="anno-ref" data-aid="${a.id}" title="${escHtml(a.note).replace(/"/g, '&quot;')}">${circled(a._num || 0)}</sup>`
      html = html.replace(re, m => `<span class="anno-qspan" data-aid="${a.id}">${m}</span>${sup}`)
    } catch { /* skip bad pattern */ }
  }
  return html
}

// 交底书面板。
//  - 窄栏（单击开）：只读预览，随对话更新。
//  - 展开（双击开）：两种模式——
//      · ✎ 编辑：各栏可直接打字（含空栏，不想上传/对话的用户可从零手写），防抖自动保存；
//      · ✍ 批注：只读，选中正文文字即可加批注（复用 disclosure 批注系统，可「按批注调整」）。
export function DocPreview({ projectId, version, expanded, reload, versionLabel, locate, onStrengthen }: {
  projectId: string; version?: string | number; expanded?: boolean; reload?: () => void
  versionLabel?: string                                    // 交底书版本标识（V0.x / V1+）
  locate?: { field?: string; quote: string; nonce: number } | null   // 从比对页跳来的定位请求
  onStrengthen?: () => void                                // 🔧 据自评补强按钮回调
}) {
  const [disc, setDisc] = useState<any>(null)
  const [annos, setAnnos] = useState<Annotation[]>([])
  const [mode, setMode] = useState<'read' | 'edit'>('read')
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [pending, setPending] = useState<{ field: string; quote: string } | null>(null)
  const [note, setNote] = useState('')
  const [editId, setEditId] = useState<string | null>(null)
  const [editNote, setEditNote] = useState('')
  const [qa, setQa] = useState<{ placeholders: any[]; qa: any[]; markdown: string } | null>(null)
  const [qaOpen, setQaOpen] = useState(false)
  const [diff, setDiff] = useState<{ changed_fields: string[]; diffs: { field: string; index: number | null; before: string; after: string }[]; summary: string } | null>(null)
  type Suspect = { field: string; label: string; index: number | null; value: string; context: string }
  const [suspects, setSuspects] = useState<Suspect[]>([])   // 疑似无来源数值（只提示、不自动改）
  const [suspectOpen, setSuspectOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const toast = useToast()
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const dirty = useRef(false)

  useEffect(() => {
    // 编辑未落盘时不要被外部刷新覆盖，避免打字被 agent/版本刷新清掉
    api.getStage(projectId, 'disclosure').then(s => { if (!dirty.current) setDisc(s.payload) }).catch(() => setDisc(null))
  }, [projectId, version])
  // 疑似无来源数值扫描（只读、随版本刷新；编辑态不拉，避免打字中途高亮抖动）
  useEffect(() => {
    if (!expanded || mode === 'edit') return
    api.suspectValues(projectId).then(d => setSuspects(d.suspects || [])).catch(() => setSuspects([]))
  }, [projectId, expanded, mode, version])
  useEffect(() => {
    if (!expanded) return
    api.listAnnotations(projectId, 'disclosure').then(d => setAnnos(d.annotations)).catch(() => {})
  }, [projectId, expanded, version])

  const hasDoc = disc && DISC_LABELS.some(([k]) => { const v = disc[k]; return Array.isArray(v) ? v.length : (v || '').trim() })
  const annoFor = (k: string) => annos.filter(a => a.field === k)
  function toggle(k: string) { setCollapsed(s => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n }) }

  // ---- 实时编辑：本地即时更新 + 防抖保存整份 disclosure ----
  function scheduleSave(next: any) {
    setDisc(next); dirty.current = true; setSaving(true)
    if (saveTimer.current) clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(async () => {
      try {
        await api.saveStage(projectId, 'disclosure', next);
        dirty.current = false;
        reload?.()
        // 保存成功后刷新疑似无来源数值高光
        if (mode !== 'edit') {
          api.suspectValues(projectId).then(d => setSuspects(d.suspects || [])).catch(() => {})
        }
      }
      catch (e: any) { toast('保存失败：' + e.message) }
      finally { setSaving(false) }
    }, 700)
  }
  const setScalar = (k: string, val: string) => scheduleSave({ ...disc, [k]: val })
  const setItem = (k: string, i: number, val: string) => { const a = [...(disc[k] || [])]; a[i] = val; scheduleSave({ ...disc, [k]: a }) }
  const addItem = (k: string) => scheduleSave({ ...disc, [k]: [...(disc[k] || []), ''] })
  const delItem = (k: string, i: number) => { const a = [...(disc[k] || [])]; a.splice(i, 1); scheduleSave({ ...disc, [k]: a }) }

  function onSelect(field: string) {
    if (!expanded || mode !== 'read') return
    const q = (window.getSelection?.()?.toString() || '').trim()
    if (q.length >= 2) { setPending({ field, quote: q }); setNote('') }
  }
  // 点击角标/下划线原文 → 跳到对应批注条并闪烁
  function onContentClick(e: any) {
    const m = (e.target as HTMLElement).closest('.anno-ref, .anno-qspan') as HTMLElement | null
    if (!m) return
    const el = document.getElementById('anno-' + m.getAttribute('data-aid'))
    if (el) { el.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1200) }
  }
  // 点批注条上的数字 → 反向跳到正文里的角标并闪烁
  function jumpToRef(aid: string) {
    const el = document.querySelector(`.anno-qspan[data-aid="${aid}"]`) as HTMLElement | null
    if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1400) }
  }
  // 比对页点 md 表格片段跳来 → 切只读、在正文里找到该片段所在段落滚动 + 闪烁（去空白宽松匹配）
  useEffect(() => {
    if (!locate?.quote) return
    setMode('read')
    const nq = locate.quote.replace(/\s+/g, '').slice(0, 18)
    const t = setTimeout(() => {
      const blocks = Array.from(document.querySelectorAll('.docprev-body .adoc-content')) as HTMLElement[]
      const tgt = blocks.find(b => nq.length > 0 && (b.textContent || '').replace(/\s+/g, '').includes(nq))
      if (tgt) { tgt.scrollIntoView({ block: 'center', behavior: 'smooth' }); tgt.classList.add('flash'); setTimeout(() => tgt.classList.remove('flash'), 1500) }
    }, 160)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locate?.nonce])
  async function refreshAnnos() {
    try { const d = await api.listAnnotations(projectId, 'disclosure'); setAnnos(d.annotations) } catch {}
  }
  // 批注撤销栈：存"逆操作"，撤销即回退上一步（新增→删、删→重加、编辑→还原）
  const undoStack = useRef<Array<() => Promise<void>>>([])
  const [canUndo, setCanUndo] = useState(false)
  function pushUndo(fn: () => Promise<void>) {
    undoStack.current.push(fn); if (undoStack.current.length > 50) undoStack.current.shift(); setCanUndo(true)
  }
  async function undoAnno() {
    const fn = undoStack.current.pop(); setCanUndo(undoStack.current.length > 0)
    if (!fn) return
    setBusy(true)
    try { await fn(); await refreshAnnos(); toast('已撤销') } catch (e: any) { toast('撤销失败：' + e.message) } finally { setBusy(false) }
  }

  async function saveAnno() {
    if (!pending || !note.trim()) return
    setBusy(true)
    try {
      const r: any = await api.addAnnotation(projectId, 'disclosure', pending.field, pending.quote, note.trim())
      const newId = r?.annotation?.id
      if (newId) pushUndo(async () => { await api.deleteAnnotation(projectId, newId) })
      await refreshAnnos()
      setPending(null); setNote('')
    } catch (e: any) { toast('加批注失败：' + e.message) } finally { setBusy(false) }
  }
  async function submit() {
    setBusy(true)
    try {
      await api.submitAnnotations(projectId, 'disclosure'); toast('已按批注调整交底书'); reload?.()
      undoStack.current = []; setCanUndo(false)
      await refreshAnnos()
    } catch (e: any) { toast('调整失败：' + e.message) } finally { setBusy(false) }
  }
  async function del(a: Annotation) {
    setBusy(true)
    try {
      await api.deleteAnnotation(projectId, a.id)
      pushUndo(async () => { await api.addAnnotation(projectId, 'disclosure', a.field, a.quote, a.note) })
      await refreshAnnos()
    } catch (e: any) { toast('删除失败：' + e.message) } finally { setBusy(false) }
  }
  async function saveEdit(a: Annotation) {
    const nv = editNote.trim()
    if (!nv || nv === a.note) { setEditId(null); return }
    setBusy(true)
    try {
      const old = a.note
      await api.updateAnnotation(projectId, a.id, nv)
      pushUndo(async () => { await api.updateAnnotation(projectId, a.id, old) })
      setEditId(null); await refreshAnnos()
    } catch (e: any) { toast('保存失败：' + e.message) } finally { setBusy(false) }
  }
  async function normalize() {
    setBusy(true)
    try {
      const r = await api.normalizeWording(projectId)
      toast(r.summary || '已规范化用词')
      // 立即拉最新 disclosure 替换本地 disc，确保正文立刻看到改动（不依赖 version 链）
      const s = await api.getStage(projectId, 'disclosure')
      dirty.current = false; setDisc(s.payload); reload?.()
      // 有逐处差异就弹 Diff 视图，让用户清楚改了什么
      if (r.diffs && r.diffs.length) { setDiff({ changed_fields: r.changed_fields, diffs: r.diffs, summary: r.summary }) }
      else setDiff(null)
    }
    catch (e: any) { toast('规范化失败：' + e.message) } finally { setBusy(false) }
  }
  async function openQa() {
    if (qaOpen) { setQaOpen(false); return }
    setQaOpen(true)
    try { setQa(await api.qaArchive(projectId)) } catch (e: any) { toast('待办加载失败：' + e.message) }
  }
  async function copyQa() {
    const md = qa?.markdown || ''
    try {
      const bridge = (window as any).asteam
      if (typeof bridge?.rpc === 'function') await bridge.rpc('clipboard.write', { text: md })
      else if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(md)
      else { const ta = document.createElement('textarea'); ta.value = md; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove() }
      toast('待办/问答 Markdown 已复制')
    } catch { toast('复制失败，请手动选择') }
  }

  const editing = expanded && mode === 'edit'

  return (
    <div className={`docprev ${expanded ? 'expanded' : ''}`}>
      {expanded && (
        <div className="docprev-head">
          <div className="docprev-mode">
            <button className={mode === 'read' ? 'on' : ''} onClick={() => setMode('read')} title="阅读：划选正文文字即可加批注">阅读</button>
            <button className={mode === 'edit' ? 'on' : ''} onClick={() => setMode('edit')} title="编辑：直接改文档，自动保存">编辑</button>
          </div>
          {saving && <span className="docprev-saving">保存中…</span>}
          <span className="spacer" />
          {mode === 'read' && (
            <button className="tiny ghost" disabled={busy || !canUndo} onClick={undoAnno} title="撤销上一步批注操作">↶ 撤销</button>
          )}
          <button className={`tiny ghost ${qaOpen ? 'on' : ''}`} onClick={openQa} title="待填写留白 + 澄清问答，可复制成 Markdown 存档">❓ 待办</button>
          <button className="tiny" disabled={busy} title="统一术语、去口语夸张词、规范体例（只改措辞、事实不动、可回退）"
            onClick={normalize}><Icon name="pen" /> 用词规范</button>
          <a href={api.exportDisclosureUrl(projectId)} target="_blank" rel="noreferrer" className="head-export">
            <button className="tiny" title="导出技术交底书 docx（按模版排版：楷体/行距1.5/六章骨架，含流程图）"><Icon name="download" /> 导出 docx</button>
          </a>
          {mode === 'read' && annos.length > 0 && (
            <button className="tiny primary" disabled={busy} onClick={submit}>按批注调整（{annos.length}）</button>
          )}
        </div>
      )}

      <div className="docprev-body">
        {versionLabel && !qaOpen && (
          <div className="doc-ver-bar"><span className="doc-ver" title="比对完成前为 V0.x；完成比对后每次迭代 V1、V2…">{versionLabel}</span></div>
        )}
        {expanded && !qaOpen && mode === 'read' && (
          <PatentabilityPanel projectId={projectId} version={String(version ?? '')} onStrengthen={onStrengthen} />
        )}
        {expanded && !qaOpen && mode === 'read' && suspects.length > 0 && (
          <div className="suspect-bar">
            <button className="suspect-head" onClick={() => setSuspectOpen(o => !o)}>
              <span className="suspect-dot" />
              <b><Icon name="warn" size={14} /> {suspects.length} 处数值未见来源</b>
              <span className="muted" style={{ fontSize: 12 }}>正文中橙红虚线标出，请确认来源或改为 ［待填写：…］</span>
              <span className="spacer" />
              <span className="se-caret">{suspectOpen ? '▾' : '▸'}</span>
            </button>
            {suspectOpen && (
              <ul className="suspect-list">
                {suspects.map((s, i) => (
                  <li key={i}>
                    <span className="suspect-val">{s.value}</span>
                    <span className="suspect-fld">{s.label}</span>
                    {s.context && <span className="suspect-ctx">{s.context}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {qaOpen ? (
          <div className="qa-view">
            <div className="qa-bar">
              <b>待办 / 澄清问答</b>
              <span className="spacer" />
              <button className="tiny primary" disabled={!qa?.markdown} onClick={copyQa}><Icon name="clipboard" /> 复制 Markdown</button>
              <button className="tiny ghost" onClick={() => setQaOpen(false)}>关闭</button>
            </div>
            {!qa ? <p className="muted" style={{ fontSize: 13 }}>加载中…</p> : (
              <>
                <h4 className="qa-h">待填写留白（需补充）</h4>
                {qa.placeholders.length === 0 ? <p className="muted" style={{ fontSize: 12 }}>无留白 ✓</p> : (
                  <table className="qa-table"><tbody>
                    {qa.placeholders.map((p, i) => <tr key={i}><td className="qa-k">{p.label}</td><td>{p.need || '（见原文）'}</td></tr>)}
                  </tbody></table>
                )}
                <h4 className="qa-h">澄清问答记录</h4>
                {qa.qa.length === 0 ? <p className="muted" style={{ fontSize: 12 }}>暂无问答</p> : (
                  <table className="qa-table"><tbody>
                    {qa.qa.map((x, i) => <tr key={i}><td className="qa-k">{x.question}</td><td>{x.answer || '（未答）'}</td></tr>)}
                  </tbody></table>
                )}
              </>
            )}
          </div>
        ) : editing && disc ? (
          // ---- 编辑模式：所有栏目（含空栏）可直接输入 ----
          DISC_LABELS.map(([k, label]) => (
            <div className="adoc-sec sec-open editing" key={k}>
              <h4>{label}{annoFor(k).length > 0 && <span className="anno-badge">批注 {annoFor(k).length}</span>}</h4>
              {LIST_KEYS.has(k) ? (
                <div className="doc-list">
                  {((disc[k] as string[]) || []).map((x, j) => (
                    <div className="doc-list-item" key={j}>
                      <span className="doc-li-idx">{j + 1}</span>
                      <textarea className="doc-ta" rows={1} value={x}
                        placeholder="逐条填写…" onChange={e => setItem(k, j, e.target.value)} />
                      <button className="tiny ghost" title="删除该项" onClick={() => delItem(k, j)}>×</button>
                    </div>
                  ))}
                  <button className="tiny ghost doc-add" onClick={() => addItem(k)}>＋ 添加一项</button>
                </div>
              ) : (
                <textarea className="doc-ta" rows={1} value={disc[k] || ''}
                  placeholder={`填写${label}…`} onChange={e => setScalar(k, e.target.value)} />
              )}
            </div>
          ))
        ) : !hasDoc ? (
          <p className="muted" style={{ fontSize: 13 }}>
            还没有交底书内容。可切到 <b>编辑</b> 直接手写，或让 AI 帮你从描述/材料整理。
          </p>
        ) : (
          // ---- 只读 / 批注模式 ----
          DISC_LABELS.map(([k, label]) => {
            const v = disc[k]
            const has = Array.isArray(v) ? v.length : (v || '').trim()
            if (!has) return null
            const isOpen = !expanded || !collapsed.has(k)
            const as = annoFor(k)
            const asNum = as.map((a, i) => ({ ...a, _num: i + 1 }))   // 脚注编号（与批注条对应）
            return (
              <div className={`adoc-sec ${isOpen ? 'sec-open' : ''}`} key={k}>
                <h4 onDoubleClick={() => expanded && toggle(k)} title={expanded ? '双击展开/收起' : ''}>
                  {expanded && <span className="sec-caret">{isOpen ? '▾' : '▸'}</span>}
                  {label}
                  {as.length > 0 && <span className="anno-badge">批注 {as.length}</span>}
                </h4>
                {isOpen && (
                  <div className="adoc-content" onMouseUp={() => onSelect(k)} onClick={onContentClick}>
                    {Array.isArray(v)
                      ? <ul>{v.map((x: string, j: number) => <li key={j} dangerouslySetInnerHTML={{ __html: highlightAnnos(String(x), asNum, suspects.filter(s => s.field === k && s.index === j).map(s => s.value)) }} />)}</ul>
                      : <p dangerouslySetInnerHTML={{ __html: highlightAnnos(String(v), asNum, suspects.filter(s => s.field === k).map(s => s.value)) }} />}
                  </div>
                )}
                {isOpen && as.length > 0 && (
                  <div className="adoc-annos">
                    {as.map((a, i) => (
                      <div className="adoc-anno" id={'anno-' + a.id} key={a.id}>
                        <span className="anno-num" title={a.quote ? `原文：${a.quote}` : '（对本栏的批注）'}
                          onClick={() => jumpToRef(a.id)}>{circled(i + 1)}</span>
                        {editId === a.id ? (
                          <span className="anno-edit">
                            <input autoFocus value={editNote} disabled={busy}
                              onChange={e => setEditNote(e.target.value)}
                              onKeyDown={e => { if (e.key === 'Enter') saveEdit(a); if (e.key === 'Escape') setEditId(null) }} />
                            <button className="tiny primary" disabled={busy || !editNote.trim()} onClick={() => saveEdit(a)}>存</button>
                            <button className="tiny ghost" disabled={busy} onClick={() => setEditId(null)}>取消</button>
                          </span>
                        ) : (
                          <span className="n" title="点击编辑" onClick={() => { setEditId(a.id); setEditNote(a.note) }}>{a.note}</span>
                        )}
                        {editId !== a.id && <button className="tiny ghost" title="删除批注" onClick={() => del(a)}>×</button>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )
          })
        )}
      </div>

      {pending && (
        <div className="anno-compose">
          <div className="q">{pending.quote ? `“${pending.quote}”` : '（对本栏的批注）'}</div>
          <div className="anno-compose-row">
            <input autoFocus value={note} placeholder="写批注：要怎么改 / 补什么…" disabled={busy}
              onChange={e => setNote(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') saveAnno() }} />
            <button className="tiny primary" disabled={busy || !note.trim()} onClick={saveAnno}>加批注</button>
            <button className="tiny ghost" disabled={busy} onClick={() => setPending(null)}>取消</button>
          </div>
        </div>
      )}

      {/* 用词规范 Diff：展示每个改动字段的「改前 → 改后」，改动段高亮 */}
      {diff && (
        <div className="wdiff-mask" onClick={() => setDiff(null)}>
          <div className="wdiff" onClick={e => e.stopPropagation()}>
            <div className="wdiff-head">
              <b><Icon name="pen" /> 用词规范改动见下</b>
              <span className="spacer" />
              <button className="tiny ghost" onClick={() => setDiff(null)}>关闭</button>
            </div>
            <p className="muted" style={{ fontSize: 12, margin: '2px 0 10px' }}>
              {diff.summary}。仅措辞/体例调整，技术事实未动；可回退。
              <span style={{ color: 'var(--ink-mut)' }}>　红=删　绿=加</span>
            </p>
            {diff.diffs.map((d, i) => (
              <div className="wdiff-block" key={i}>
                <div className="wdiff-fld">
                  {DISC_LABELS.find(([k]) => k === d.field)?.[1] || d.field}
                  {d.index != null && <span className="wdiff-idx">第 {d.index + 1} 项</span>}
                </div>
                <div className="wdiff-row" dangerouslySetInnerHTML={{ __html: diffHtml(d.before, d.after) }} />
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
// 字符级差异高亮：字粒度 LCS（最长公共子序列）把改动拆成 共同/删(红)/加(绿) 交错段，
// 语序调换/整句改写也只标真正变化的字词，不再整段红绿。超长串退回前后缀朴素法防卡顿。
function diffHtml(fromText: string, toText: string): string {
  const esc = (s: string) => (s || '').replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' } as any)[c])
  const a = fromText || '', b = toText || ''
  if (a === b) return esc(a)
  // 超长串（DP O(n·m) 会卡）退回朴素前后缀比对
  if (a.length * b.length > 250000) return naiveDiff(a, b, esc)
  // LCS DP 表
  const n = a.length, m = b.length
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
  // 回溯出 token 序列（相邻同类合并）
  type Op = { t: 'eq' | 'del' | 'ins'; s: string }
  const ops: Op[] = []
  const push = (t: Op['t'], ch: string) => {
    const last = ops[ops.length - 1]
    if (last && last.t === t) last.s += ch
    else ops.push({ t, s: ch })
  }
  let i = 0, j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) { push('eq', a[i]); i++; j++ }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { push('del', a[i]); i++ }
    else { push('ins', b[j]); j++ }
  }
  while (i < n) { push('del', a[i]); i++ }
  while (j < m) { push('ins', b[j]); j++ }
  return ops.map(o =>
    o.t === 'eq' ? esc(o.s)
      : o.t === 'del' ? `<del class="wdiff-del">${esc(o.s)}</del>`
        : `<ins class="wdiff-ins">${esc(o.s)}</ins>`
  ).join('')
}
// 朴素前后缀比对（仅超长串兜底）：公共前缀/后缀保留，中间整段标红删/绿加。
function naiveDiff(a: string, b: string, esc: (s: string) => string): string {
  let i = 0
  const la = a.length, lb = b.length
  while (i < la && i < lb && a[i] === b[i]) i++
  let j = 0
  while (j < la - i && j < lb - i && a[la - 1 - j] === b[lb - 1 - j]) j++
  const midA = a.slice(i, la - j), midB = b.slice(i, lb - j)
  return esc(a.slice(0, i)) + `<del class="wdiff-del">${esc(midA)}</del>` + `<ins class="wdiff-ins">${esc(midB)}</ins>` + esc(a.slice(la - j))
}
