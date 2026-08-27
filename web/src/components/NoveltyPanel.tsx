import { useEffect, useRef, useState } from 'react'
import { api, type Citation } from '../lib/api'
import { useToast } from './Toast'
import { Icon } from './Icon'

// 把 [[cite:id]] 溯源标记展开成人类可读的公开号（据当前项目对比文献），可溯源。
function makeExpander(citations: Citation[]) {
  const map = new Map(citations.map(c => [c.id, c.publication_number || c.title || c.id]))
  return (text: string) => (text || '').replace(/\[\[cite:([A-Za-z0-9_-]+)\]\]/g, (_m, id) => map.get(id) || id)
}

// 新颖点定位右侧面板：从比对页顶栏的弹层抽出来，做成统一右侧栏面板。
// 相对真实对比文献收敛出锚定的区别特征（撰写独权的依据）。比对完成后自动收敛，也可手动重跑。
export function NoveltyPanel({ projectId, version, ready, citations = [], onBusyChange, refreshNonce }: {
  projectId: string; version?: string | number; ready?: boolean; citations?: Citation[]
  onBusyChange?: (busy: boolean) => void
  refreshNonce?: number   // 每次刷新自增：数据有更新就重拉
}) {
  const [pts, setPts] = useState<import('../lib/api').NoveltyPoint[] | null>(null)
  const [summary, setSummary] = useState('')
  const [busy, setBusy] = useState(false)
  const autoRan = useRef(false)
  const alive = useRef(true)
  useEffect(() => () => { alive.current = false }, [])
  const toast = useToast()

  async function run(silent = false) {
    setBusy(true); onBusyChange?.(true)
    try {
      const d = await api.positionNovelty(projectId)
      if (!alive.current) return
      setPts(d.novelty_points); setSummary(d.novelty_summary)
      if (!silent) toast(`已收敛 ${d.novelty_points.length} 条新颖点`)
    } catch (e: any) { if (!silent) toast('新颖点定位失败：' + e.message) }
    finally { if (alive.current) { setBusy(false); onBusyChange?.(false) } }
  }
  useEffect(() => {
    let ok = true
    api.getStage(projectId, 'comparison').then(s => {
      if (!ok) return
      const p: any = s.payload || {}
      if ((p.novelty_points || []).length || p.novelty_summary) {
        setPts(p.novelty_points || []); setSummary(p.novelty_summary || '')
      } else if (ready && !autoRan.current) {
        autoRan.current = true; run(true)
      }
    }).catch(() => {})
    return () => { ok = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, version, ready, refreshNonce])

  const ex = makeExpander(citations)
  const citeLabel = (id: string) => { const c = citations.find(x => x.id === id); return c ? (c.publication_number || c.title || id) : id }

  return (
    <div className="novelty-view">
      <div className="np-head">
        <b><Icon name="target" /> 新颖点定位</b>
        <div className="spacer" />
        <button className="tiny ghost" onClick={() => run()} disabled={busy} title="相对真实对比文献重新收敛">↻ 重新定位</button>
      </div>
      <p className="muted" style={{ fontSize: 12, margin: '2px 0 8px' }}>撰写独权的依据；相对真实对比文献锚定。</p>
      {busy && !pts && <p className="muted" style={{ fontSize: 12 }}>正在收敛新颖点…</p>}
      {summary && <div className="np-summary">{ex(summary)}</div>}
      {pts ? (pts.length === 0
        ? <p className="muted" style={{ fontSize: 12 }}>未能从当前比对中收敛出锚定的新颖点——先完成逐篇比对，或点「↻ 重新定位」。</p>
        : <ol className="np-list">{pts.map((p, i) => (
            <li key={i}>
              <div className="np-feature">{ex(p.feature)}{p.citation_id && <span className="np-cite"> · 相对 {citeLabel(p.citation_id)}</span>}</div>
              {p.why_nonobvious && <div className="np-arg">创造性：{ex(p.why_nonobvious)}</div>}
              {p.maps_to_claim && <div className="np-claim">→ {ex(p.maps_to_claim)}</div>}
            </li>
          ))}</ol>)
        : (!busy && <p className="muted" style={{ fontSize: 12 }}>完成比对后自动收敛，也可点「↻ 重新定位」。</p>)}
    </div>
  )
}
