import { useEffect, useRef, useState } from 'react'
import { api, type Citation } from '../lib/api'
import { useToast } from '../components/Toast'
import { Icon } from '../components/Icon'
import { getTaskState, setTaskState, subscribe, taskNotify } from '../lib/taskbus'
import { selectComparisonBatch } from '../lib/comparisonBatch'

// 简化版对比：默认直接展示【撞车点】——把 ≤8 篇的 aligned_pairs 聚合成一个列表，
// 按优先级（风险→相似度）排序、点击展开看逐字对照 + 采纳/否决。右侧两个按钮按需
// 展开【当前交底书】/【8 篇文献全文】。降低学习成本；反捏造：撞车点只来自真实全文。
const esc = (s: string): string => (s || '').replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]!))
// 撞车点逐字对齐高亮：用 LCS 找共同片段，再过滤单字符、空白和标点噪声。
// 只标出长度至少为 2 的连续字母数字子段，避免「用、过、数」等零散单字误导。
function* lcsRuns(a: string, b: string): Generator<[u: number, v: number, u2: number, v2: number]> {
  const la = a.length, lb = b.length
  const dp: Int32Array[] = new Array(la + 1)
  for (let i = 0; i <= la; i++) { dp[i] = new Int32Array(lb + 1) }
  for (let i = la - 1; i >= 0; i--) {
    for (let j = lb - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  let i = 0, j = 0
  while (i < la && j < lb) {
    if (a[i] === b[j]) {
      const ri = i, rj = j
      while (i < la && j < lb && a[i] === b[j]) { i++; j++ }
      yield [ri, rj, i, j]
    } else if (dp[i + 1][j] >= dp[i][j + 1]) i++
    else j++
  }
}

const isInformativeChar = (char: string): boolean => /[\p{L}\p{N}]/u.test(char)

function markInformativeRuns(mask: boolean[], text: string, start: number, end: number) {
  let cursor = start
  while (cursor < end) {
    while (cursor < end && !isInformativeChar(text[cursor])) cursor++
    const segmentStart = cursor
    while (cursor < end && isInformativeChar(text[cursor])) cursor++
    if (cursor - segmentStart < 2) continue
    for (let index = segmentStart; index < cursor; index++) mask[index] = true
  }
}

export function overlapHtml(a: string, b: string): { a: string; b: string } {
  const markA = new Array(a.length).fill(false)
  const markB = new Array(b.length).fill(false)
  for (const [ui, vi, u2, v2] of lcsRuns(a, b)) {
    markInformativeRuns(markA, a, ui, u2)
    markInformativeRuns(markB, b, vi, v2)
  }
  const segA: string[] = [], segB: string[] = []
  let p = 0; while (p < a.length) { let q = p; const on = markA[p]; while (q < a.length && markA[q] === on) q++; segA.push(`<span class="${on ? 'ovl' : ''}">${esc(a.slice(p, q))}</span>`); p = q }
  p = 0; while (p < b.length) { let q = p; const on = markB[p]; while (q < b.length && markB[q] === on) q++; segB.push(`<span class="${on ? 'ovl' : ''}">${esc(b.slice(p, q))}</span>`); p = q }
  return { a: segA.join(''), b: segB.join('') }
}

interface AlignedPair {
  dimension: string; draft_quote: string; patent_quote: string
  similarity: string; note: string; accepted?: boolean
}
interface Comparison {
  citation_id: string; aligned_pairs: AlignedPair[]
  overlap_points: string[]; differentiators: string[]
  collision_terms: string[]; avoidance_guidance: string[]
  dynamic_dimensions?: string[]
  risk_level: string; decision: string
}

// 优先级排序：风险高→低，再相似度高→低（兼容中英文枚举值）
function riskRank(r: string) { return ({ high: 0, 高: 0, medium: 1, med: 1, 中: 1, low: 2, 低: 2 } as any)[r] ?? 1 }
function simRank(s: string) { return ({ high: 0, 高: 0, strong: 0, medium: 1, med: 1, 中: 1, low: 2, 低: 2, weak: 2 } as any)[s] ?? 1 }

export function Comparison({ projectId, citations, reload, onLocate, refreshNonce }: {
  projectId: string; citations: Citation[]; reload: () => void
  onLocate?: (t: { scope: 'draft' | 'patent'; cid?: string; quote: string }) => void
  refreshNonce?: number   // 每次刷新自增：数据有更新就重拉，避免 citations.length 不变时不刷新
}) {
  const [comparisons, setComparisons] = useState<Record<string, Comparison>>({})
  // 长任务进行中状态改由 taskbus 存（脱离本组件生命周期）——切页卸载重建后能读回、恢复按钮态/进度。
  const [comparing, setComparing] = useState(() => getTaskState(projectId).comparing)
  const [batch, setBatch] = useState<{ on: boolean; done: number; total: number }>(() => getTaskState(projectId).batch)
  const [expandedCid, setExpandedCid] = useState<Set<string>>(new Set())   // 展开明细表的专利
  const [finalizing, setFinalizing] = useState(() => getTaskState(projectId).finalizing)   // 完成比对→更新交底书
  const mounted = useRef(true)          // 卸载守卫：卸载后不调本地 setState（防警告），但 taskbus 照常落地
  const autoRan = useRef(false)
  const [stageLoaded, setStageLoaded] = useState(false)
  const hist = useRef<{ cid: string; prev: Comparison | null }[]>([])
  const persistChain = useRef<Promise<any>>(Promise.resolve())
  const toast = useToast()

  // 挂载：订阅 taskbus，把跨组件存活的进行中状态同步进本地（切页回来即读回真实态）。
  useEffect(() => {
    mounted.current = true
    const s0 = getTaskState(projectId)
    setComparing(s0.comparing); setBatch(s0.batch); setFinalizing(s0.finalizing)
    const off = subscribe(projectId, s => {
      if (!mounted.current) return
      setComparing(s.comparing); setBatch(s.batch); setFinalizing(s.finalizing)
    })
    return () => { mounted.current = false; off() }
  }, [projectId])

  // 只对【检索精选的 8 篇】（rank<900）比对与展示；备用/其余隐藏。无 rank 信息则退回前 8。
  const picked = citations.filter(c => ((c as any).rank ?? 0) < 900)
  const patents = (picked.length ? picked : citations).slice(0, 8)

  useEffect(() => {
    api.getStage(projectId, 'comparison').then(s => {
      const map: Record<string, Comparison> = {}
      ;(s.payload.comparisons || []).forEach((c: Comparison) => { map[c.citation_id] = c })
      setComparisons(map)
    }).catch(() => {}).finally(() => setStageLoaded(true))
  }, [projectId, citations.length, refreshNonce])

  // 进入即自动一键比对（尚无任何结果时）。若 taskbus 里已有在跑的批量/单篇任务（切页回来），不重复触发。
  useEffect(() => {
    if (!stageLoaded || autoRan.current || patents.length === 0) return
    const st = getTaskState(projectId)
    if (st.batch.on || st.comparing) { autoRan.current = true; return }
    const anyCompared = patents.some(p => comparisons[p.id])
    autoRan.current = true
    if (!anyCompared) runCompareAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stageLoaded, patents.length])

  async function runCompare(cid: string) {
    setTaskState(projectId, { comparing: true })
    if (mounted.current) { setComparing(true); toast('抓全文 + AI 逐处对比中…') }
    try {
      const d = await api.comparePair(projectId, cid)
      if (mounted.current) setComparisons(m => ({ ...m, [cid]: d.comparison }))
      taskNotify(`单篇对比完成，找到 ${d.comparison.aligned_pairs.length} 处相似`, { title: '比对', kind: 'success' })
      reload()
    } catch (e: any) { taskNotify('对比失败：' + e.message, { title: '比对', kind: 'error' }) }
    finally { setTaskState(projectId, { comparing: false }); if (mounted.current) setComparing(false) }
  }
  async function runCompareAll() {
    const todo = selectComparisonBatch(patents, comparisons)
    if (!todo.length) { toast('暂无可比对文献'); return }
    setTaskState(projectId, { batch: { on: true, done: 0, total: todo.length } })
    if (mounted.current) setBatch({ on: true, done: 0, total: todo.length })
    const CONC = 8
    const queue = [...todo]; let done = 0; const total = todo.length
    const worker = async () => {
      for (;;) {
        const p = queue.shift(); if (!p) return
        try { const d = await api.comparePair(projectId, p.id); if (mounted.current) setComparisons(m => ({ ...m, [p.id]: d.comparison })) }
        catch { /* 单篇失败不中断整批 */ }
        done += 1
        setTaskState(projectId, { batch: { on: true, done, total } })
        if (mounted.current) setBatch(b => ({ ...b, done }))
      }
    }
    await Promise.all(Array.from({ length: Math.min(CONC, queue.length) }, worker))
    setTaskState(projectId, { batch: { on: false, done: 0, total: 0 } })
    if (mounted.current) setBatch({ on: false, done: 0, total: 0 })
    taskNotify('一键比对完成', { title: '比对', kind: 'success' }); reload()
  }

  async function finalizeComparison() {
    if (acceptedTotal === 0) { toast('请先采纳至少一个撞车点'); return }
    setTaskState(projectId, { finalizing: true })
    if (mounted.current) setFinalizing(true)
    try {
      const r = await api.finalizeComparison(projectId)
      const msg = r.final_draft_generated
        ? '✓ 交底书已优化\n✓ 专利终稿已生成'
        : (r.disclosure_changed ? '✓ 已按比对洞察优化交底书措辞' : '交底书措辞无需调整')
      taskNotify(msg, { title: '完成比对', kind: 'success' })
      reload()
    } catch (e: any) { taskNotify('完成比对失败：' + e.message, { title: '比对', kind: 'error' }) }
    finally { setTaskState(projectId, { finalizing: false }); if (mounted.current) setFinalizing(false) }
  }

  // ---- persist accept/reject（保护范围/引用依据），串行化避免乱序 ----
  async function persist(cid: string, comp: Comparison) {
    const acc = comp.aligned_pairs.map((p, i) => (p.accepted ? i : -1)).filter(i => i >= 0)
    persistChain.current = persistChain.current.catch(() => {})
      .then(() => api.setComparisonDecision(projectId, cid, comp.decision, acc))
    try { await persistChain.current; reload() } catch (e: any) { toast('保存失败：' + e.message) }
  }
  function snapshot(cid: string) {
    hist.current.push({ cid, prev: comparisons[cid] ? JSON.parse(JSON.stringify(comparisons[cid])) : null })
    if (hist.current.length > 50) hist.current.shift()
  }
  async function undo() {
    const s = hist.current.pop(); if (!s) return
    const prev = s.prev
    setComparisons(m => { const n = { ...m }; if (prev) n[s.cid] = prev; else delete n[s.cid]; return n })
    if (prev) await persist(s.cid, prev)
    else { try { await api.setComparisonDecision(projectId, s.cid, 'pending', []); reload() } catch {} }
    toast('已撤销上一步')
  }
  function togglePair(cid: string, idx: number) {
    const cur = comparisons[cid]; if (!cur) return
    snapshot(cid)
    const next: Comparison = { ...cur, aligned_pairs: cur.aligned_pairs.map((p, j) => j === idx ? { ...p, accepted: !p.accepted } : p) }
    next.decision = next.aligned_pairs.some(p => p.accepted) ? 'accepted' : 'pending'
    setComparisons(m => ({ ...m, [cid]: next }))
    persist(cid, next)
  }
  // 采纳简化：整篇一键采纳/取消（少点很多次），复用同一持久化 + 撤销栈
  function acceptAllForPatent(cid: string, val: boolean) {
    const cur = comparisons[cid]; if (!cur || !cur.aligned_pairs.length) return
    snapshot(cid)
    const next: Comparison = { ...cur, aligned_pairs: cur.aligned_pairs.map(p => ({ ...p, accepted: val })), decision: val ? 'accepted' : 'pending' }
    setComparisons(m => ({ ...m, [cid]: next }))
    persist(cid, next)
  }
  function acceptAllGlobal() {
    patents.forEach(p => { if (comparisons[p.id]?.aligned_pairs.length) acceptAllForPatent(p.id, true) })
    toast('已采纳全部撞车点')
  }
  // ⌘Z / Ctrl+Z 撤销
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || (e.key !== 'z' && e.key !== 'Z')) return
      const t = e.target as HTMLElement
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      if (!hist.current.length) return
      e.preventDefault(); undo()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function toggleCid(cid: string) {
    setExpandedCid(s => { const n = new Set(s); n.has(cid) ? n.delete(cid) : n.add(cid); return n })
  }
  // 点片段 → 路由到右侧栏功能区（我方→交底书预览面板；在先→对比文献面板）并定位高亮。
  function viewSource(scope: 'draft' | 'patent', quote: string, cid?: string) {
    if (!quote) return
    if (onLocate) onLocate({ scope, cid, quote })
    else toast('请在右上角打开对应面板查看')
  }

  // ---- Markdown 导出 ----
  function mdEsc(s: string) { return (s || '').replace(/\|/g, '\\|').replace(/\s*\n+\s*/g, ' ').trim() }
  function tableMd(p: Citation, c: Comparison) {
    const pub = p.publication_number || '（无号）'
    const head = `| 对比维度 | 我方交底书 | 在先专利 ${pub} | 相似度 | 采纳 |\n|---|---|---|---|---|`
    const rows = c.aligned_pairs.map(x =>
      `| ${mdEsc(x.dimension) || '相似'} | ${mdEsc(x.draft_quote)} | ${mdEsc(x.patent_quote)} | ${mdEsc(x.similarity)} | ${x.accepted ? '✓' : ''} |`)
    const title = `### ${pub}${p.title ? ' ' + p.title : ''}（风险：${c.risk_level || '—'}）`
    return c.aligned_pairs.length ? `${title}\n\n${head}\n${rows.join('\n')}` : `${title}\n\n_未发现可定位的实质相同片段。_`
  }
  async function doCopy(text: string, label: string) {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
      else {
        const ta = document.createElement('textarea'); ta.value = text
        document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove()
      }
      toast(label + '已复制到剪贴板')
    } catch { toast('复制失败，请手动选择') }
  }
  function copyAll() {
    const parts = patents.filter(p => comparisons[p.id]).map(p => tableMd(p, comparisons[p.id]))
    if (!parts.length) { toast('还没有可导出的对比结果'); return }
    doCopy('# 在先专利对比表\n\n' + parts.join('\n\n'), '全部对比表 ')
  }

  const comparedCount = patents.filter(p => comparisons[p.id]).length
  const totalPairs = patents.reduce((n, p) => n + (comparisons[p.id]?.aligned_pairs.length || 0), 0)
  const acceptedTotal = patents.reduce((n, p) => n + (comparisons[p.id]?.aligned_pairs.filter(x => x.accepted).length || 0), 0)
  // 汇总表排序：已对比优先 → 风险高→低 → 撞车多→少
  const sortedPatents = [...patents].sort((a, b) => {
    const ca = comparisons[a.id], cb = comparisons[b.id]
    const ra = ca ? riskRank(ca.risk_level) : 9, rb = cb ? riskRank(cb.risk_level) : 9
    return ra - rb || ((cb?.aligned_pairs.length || 0) - (ca?.aligned_pairs.length || 0))
  })
  // 抽屉高亮用的 quote 集合
  const trunc = (s: string, n = 46) => (s ? (s.length > n ? s.slice(0, n) + '…' : s) : '（未给出）')

  return (
    <div className="cmp">
      <div className="cmp-top">
        <button className="bigcompare" onClick={runCompareAll} disabled={batch.on || comparing || patents.length === 0}>
          {batch.on
            ? <><Icon name="bolt" /> 一键比对中… {batch.done}/{batch.total}</>
            : <><Icon name="bolt" /> {comparedCount === patents.length && patents.length > 0 ? '重新比对全部' : '一键比对全部'}</>}
        </button>
        <button className="bigcompare" onClick={acceptAllGlobal} disabled={totalPairs === 0}
          title="一键把所有撞车点采纳进引用池（可逐条/逐篇再调整）">✓ 采纳全部撞车点</button>
        <button className="bigcompare" onClick={finalizeComparison} disabled={finalizing || acceptedTotal === 0}
          title="完成比对并生成终稿：1) 优化交底书措辞（用比对洞察锐化技术问题/创新点/有益效果）2) 自动生成专利申请终稿（权利要求书+说明书+摘要）">
          {finalizing ? '生成终稿中…' : <><Icon name="target" /> 完成比对 → 生成终稿</>}
        </button>
        <div className="spacer" />
        <button className="sm ghost" onClick={copyAll} disabled={comparedCount === 0} title="把全部对比表复制成 Markdown（可粘贴进报告）"><Icon name="clipboard" /> 复制全部对比表</button>
      </div>

      {patents.length === 0 && <p className="muted">先在「检索」步骤检索/添加对比专利（≤8 篇）。</p>}

      <div className="cmp-main">
        <div className="cmp-list">
          <div className="cmp-summary">
            {comparedCount < patents.length
              ? <span className="muted">已对比 {comparedCount}/{patents.length} 篇…</span>
              : <span><b>{comparedCount}</b> 篇 · <b>{totalPairs}</b> 处撞车点{acceptedTotal > 0 ? ` · 已采纳 ${acceptedTotal}` : ''}</span>}
          </div>

          {/* 汇总表：一行一篇 */}
          <table className="cmp-table summary">
            <thead>
              <tr><th>公开号</th><th>标题</th><th>风险</th><th>撞车点</th><th>维度数</th><th>采纳</th><th></th></tr>
            </thead>
            <tbody>
              {sortedPatents.map(p => {
                const c = comparisons[p.id]
                const open = expandedCid.has(p.id)
                const pub = p.publication_number || '（无号）'
                const nAcc = c?.aligned_pairs.filter(x => x.accepted).length || 0
                const pairsIdx = c ? c.aligned_pairs.map((pair, idx) => ({ pair, idx }))
                  .sort((a, b) => simRank(a.pair.similarity) - simRank(b.pair.similarity)) : []
                return [
                  <tr key={p.id} className={`sum-row ${open ? 'open' : ''}`} onClick={() => c && toggleCid(p.id)}>
                    <td className="mono" data-label="公开号">{pub}</td>
                    <td className="sum-ttl" data-label="标题" title={p.title}>{p.title || '—'}</td>
                    <td data-label="风险">{c ? <span className={`col-risk r-${riskRank(c.risk_level)}`}>{c.risk_level || '—'}</span> : <span className="muted">对比中…</span>}</td>
                    <td data-label="撞车点">{c ? (c.aligned_pairs.length || <span className="muted">未发现</span>) : '—'}</td>
                    <td className="sum-dimn" data-label="维度数">{c ? (c.dynamic_dimensions?.length || 0) : '—'}</td>
                    <td data-label="采纳" onClick={e => e.stopPropagation()}>
                      {c && c.aligned_pairs.length
                        ? <button className={`sm ${nAcc === c.aligned_pairs.length ? '' : 'primary'}`}
                            title={nAcc === c.aligned_pairs.length ? '取消采纳本篇' : '一键采纳本篇全部撞车点'}
                            onClick={() => acceptAllForPatent(p.id, nAcc < c.aligned_pairs.length)}>
                            {nAcc === c.aligned_pairs.length ? `✓ 全部（${nAcc}）` : nAcc > 0 ? `采纳 ${nAcc}/${c.aligned_pairs.length}` : '采纳本篇'}
                          </button>
                        : (c ? '—' : '')}
                    </td>
                    <td className="sum-caret" aria-label={open ? '收起明细' : '展开明细'}>{c ? (open ? '▾' : '▸') : ''}</td>
                  </tr>,
                  open && c && (
                    <tr key={p.id + '-d'} className="detail-row">
                      <td colSpan={7}>
                        {c.aligned_pairs.length === 0 ? (
                          <p className="muted" style={{ fontSize: 13, margin: '4px 2px' }}>
                            未发现可定位的实质相同片段（撞车点只来自真实全文）。
                            {(c.dynamic_dimensions?.length || 0) > 0 && ` 已按 ${c.dynamic_dimensions!.join(' / ')} 维度考察。`}
                          </p>
                        ) : (
                          <>
                            <div className="detail-bar">
                              <span className="muted" style={{ fontSize: 12 }}>逐维度对照 · 点片段看原文</span>
                              <span className="spacer" />
                              {(() => { const allAcc = c.aligned_pairs.every(x => x.accepted); return (
                                <button className={`tiny ${allAcc ? 'ghost' : 'primary'}`} onClick={() => acceptAllForPatent(p.id, !allAcc)}
                                  title={allAcc ? '取消采纳本篇' : '一键采纳本篇全部'}>
                                  {allAcc ? '取消全采纳' : `✓ 全采纳（${c.aligned_pairs.length}）`}
                                </button>
                              ) })()}
                              <button className="tiny ghost md-copy" onClick={() => doCopy(tableMd(p, c), '对比表 ')}><Icon name="clipboard" /> 复制为 Markdown 表</button>
                            </div>
                            <table className="cmp-table detail">
                              <thead>
                                <tr><th>维度</th><th>我方交底书</th><th>在先专利 {pub}</th><th>相似度</th><th>操作</th></tr>
                              </thead>
                              <tbody>
                                {pairsIdx.map(({ pair, idx }) => {
                                  const { a: da, b: pb } = overlapHtml(pair.draft_quote || '', pair.patent_quote || '')
                                  return (
                                  <tr key={idx} className={pair.accepted ? 'accepted' : ''}>
                                    <td className="dim-cell" data-label="维度">
                                      <div className="dim-content">{pair.dimension || '相似'}{pair.note && <div className="dim-note">{pair.note}</div>}</div>
                                    </td>
                                    <td className="src-cell" data-label="我方交底书" title={pair.draft_quote} onClick={() => viewSource('draft', pair.draft_quote)}>
                                      <span className="src-content" dangerouslySetInnerHTML={{ __html: da }} />
                                    </td>
                                    <td className="src-cell" data-label={`在先专利 ${pub}`} title={pair.patent_quote} onClick={() => viewSource('patent', pair.patent_quote, p.id)}>
                                      <span className="src-content" dangerouslySetInnerHTML={{ __html: pb }} />
                                    </td>
                                    <td data-label="相似度"><span className={`col-sim s-${simRank(pair.similarity)}`}>{pair.similarity || '—'}</span></td>
                                    <td data-label="操作">
                                      <button className={`sm ${pair.accepted ? '' : 'primary'}`} onClick={() => togglePair(p.id, idx)}>
                                        {pair.accepted ? '取消' : '✓ 采纳'}
                                      </button>
                                    </td>
                                  </tr>
                                  )
                                })}
                              </tbody>
                            </table>
                            {(c.overlap_points?.length || c.differentiators?.length || c.collision_terms?.length || c.avoidance_guidance?.length) ? (
                              <details className="cmp-extra">
                                <summary>重合点 / 差异 / 撞车术语 / 规避建议</summary>
                                {c.collision_terms?.length > 0 && <div className="ex-line"><b>撞车术语：</b>{c.collision_terms.join('、')}</div>}
                                {c.overlap_points?.length > 0 && <div className="ex-line"><b>重合点：</b>{c.overlap_points.join('；')}</div>}
                                {c.differentiators?.length > 0 && <div className="ex-line"><b>我方差异：</b>{c.differentiators.join('；')}</div>}
                                {c.avoidance_guidance?.length > 0 && <div className="ex-line"><b>规避建议：</b>{c.avoidance_guidance.join('；')}</div>}
                              </details>
                            ) : null}
                          </>
                        )}
                      </td>
                    </tr>
                  ),
                ]
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
