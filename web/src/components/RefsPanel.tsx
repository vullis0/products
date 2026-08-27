import { useEffect, useRef, useState } from 'react'
import { api, type Citation } from '../lib/api'

// 对比文献右侧面板：把原先比对页里「📚 展开 N 篇文献」的悬浮抽屉搬进统一右侧栏。
// 只读浏览——列出检索精选的 ≤8 篇在先专利，点开逐篇抓全文并按撞车片段高亮。
// 反捏造：全文来自真实抓取，撞车高亮只来自比对阶段真实产出的 patent_quote。

interface AlignedPair { patent_quote: string }
interface Comparison { citation_id: string; aligned_pairs: AlignedPair[]; risk_level?: string }

const PALETTE = ['#fca5a5', '#fdba74', '#fcd34d', '#86efac', '#93c5fd', '#c4b5fd', '#f0abfc', '#a5f3fc']

function highlight(text: string, quotes: string[]): string {
  let html = text.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]!))
  const sorted = [...quotes].filter(q => q && q.trim().length > 3).sort((a, b) => b.length - a.length)
  sorted.forEach((q, i) => {
    const esc = q.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]!))
    const pat = esc.replace(/\s+/g, '\\s+').replace(/[.*+?^${}()|[\]\\]/g, m => m === '\\s+' ? m : '\\' + m)
    try {
      const re = new RegExp(pat.replace(/\\s\+/g, '\\s+'), 'g')
      const color = PALETTE[i % PALETTE.length]
      html = html.replace(re, m => `<mark class="hl" style="background:${color}">${m}</mark>`)
    } catch { /* skip */ }
  })
  return html
}

export function RefsPanel({ projectId, citations, version, locate, refreshNonce }: {
  projectId: string; citations: Citation[]; version?: string | number
  locate?: { cid?: string; quote: string; nonce: number } | null   // 从比对页跳来：打开该篇并定位片段
  refreshNonce?: number   // 每次刷新自增：数据有更新就重拉
}) {
  const [comparisons, setComparisons] = useState<Record<string, Comparison>>({})
  const [docs, setDocs] = useState<Record<string, { text: string; loading: boolean }>>({})
  const [openDoc, setOpenDoc] = useState<string>('')
  const alive = useRef(true)
  useEffect(() => () => { alive.current = false }, [])

  // 只展示检索精选的 8 篇（rank<900）；无 rank 信息退回前 8。
  const picked = citations.filter(c => ((c as any).rank ?? 0) < 900)
  const patents = (picked.length ? picked : citations).slice(0, 8)

  useEffect(() => {
    api.getStage(projectId, 'comparison').then(s => {
      const map: Record<string, Comparison> = {}
      ;(s.payload.comparisons || []).forEach((c: Comparison) => { map[c.citation_id] = c })
      if (alive.current) setComparisons(map)
    }).catch(() => {})
  }, [projectId, version, citations.length, refreshNonce])

  async function ensureDoc(cid: string) {
    if (docs[cid]) return
    setDocs(m => ({ ...m, [cid]: { text: '', loading: true } }))
    try {
      const d = await api.getFulltext(projectId, cid)
      if (alive.current) setDocs(m => ({ ...m, [cid]: { text: d.fulltext || '（未获取到全文）', loading: false } }))
    } catch (e: any) {
      if (alive.current) setDocs(m => ({ ...m, [cid]: { text: '全文获取失败：' + e.message, loading: false } }))
    }
  }
  async function loadDoc(cid: string) {
    if (openDoc === cid) { setOpenDoc(''); return }
    setOpenDoc(cid); await ensureDoc(cid)
  }
  // 比对页点在先片段跳来 → 打开该篇、抓全文后滚到匹配 <mark> 并闪烁
  useEffect(() => {
    if (!locate?.quote) return
    const cid = locate.cid
    if (cid) { setOpenDoc(cid); ensureDoc(cid) }
    const nq = locate.quote.replace(/\s+/g, '').slice(0, 16)
    const t = setTimeout(() => {
      const root = document.querySelector('.refs-panel')
      if (!root) return
      const marks = Array.from(root.querySelectorAll('mark')) as HTMLElement[]
      const tgt = marks.find(m => nq.length > 0 && (m.textContent || '').replace(/\s+/g, '').includes(nq))
      if (tgt) { tgt.scrollIntoView({ block: 'center', behavior: 'smooth' }); tgt.classList.add('flash'); setTimeout(() => tgt.classList.remove('flash'), 1500) }
      else {
        const head = cid ? document.getElementById('refdoc-' + cid) : null
        if (head) head.scrollIntoView({ block: 'start', behavior: 'smooth' })
      }
    }, 500)   // 给全文抓取留时间
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locate?.nonce])

  if (patents.length === 0) {
    return <div className="panel-pad"><p className="muted" style={{ fontSize: 13 }}>检索完成后，这里列出精选的在先专利全文（可逐篇展开、按撞车片段高亮）。</p></div>
  }

  const comparedCount = patents.filter(p => comparisons[p.id]).length

  return (
    <div className="refs-panel">
      <div className="refs-summary muted">
        共 <b>{patents.length}</b> 篇精选在先专利{comparedCount > 0 ? ` · 已对比 ${comparedCount}` : '（尚未比对）'}
      </div>
      <div className="refs-cards">
        {patents.map(p => {
          const c = comparisons[p.id]
          const doc = docs[p.id]
          const isOpen = openDoc === p.id
          const n = c?.aligned_pairs.length
          return (
            <div key={p.id} id={'refdoc-' + p.id} className={`refs-card ${isOpen ? 'open' : ''}`}>
              <button className="refs-card-head" onClick={() => loadDoc(p.id)}>
                <div className="rc-top">
                  <span className="rc-pub">{p.publication_number || '（无号）'}</span>
                  <span className={`rc-hit ${c ? (n ? 'has' : 'none') : 'pend'}`}>{c ? (n ? `${n} 撞车` : '无撞车') : '未对比'}</span>
                </div>
                <div className="rc-ttl">{p.title || '（无标题）'}</div>
                <span className="rc-caret">{isOpen ? '收起 ▾' : '展开全文 ▸'}</span>
              </button>
              {isOpen && (
                <div className="doc-full">
                  {doc?.loading ? '正在抓取全文…'
                    : <div dangerouslySetInnerHTML={{ __html: highlight(doc?.text || '', (c?.aligned_pairs || []).map(x => x.patent_quote)) }} />}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
