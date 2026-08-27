import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { useToast } from './Toast'
import { Icon } from './Icon'

// 分数按「占该项满分的比例」分档配色（真实反馈：不都染成好看的颜色）。
function seBand(ratio: number): string {
  return ratio >= 0.9 ? 'se-good' : ratio >= 0.75 ? 'se-ok' : ratio >= 0.6 ? 'se-warn' : 'se-bad'
}
// 只打分不改稿；闸门为 advisory（据 overall 给建议，人可越过）。按需触发，避免每次都烧一次 flash。
function patGate(overall: number): { cls: string; text: string } {
  if (overall >= 80) return { cls: 'pat-good', text: '可专利性较充分 · 可进入检索' }
  if (overall >= 60) return { cls: 'pat-ok', text: '基本可进入检索 · 建议先补强扣分项' }
  return { cls: 'pat-bad', text: '建议先补强后再进入检索' }
}

// 交底书【可专利性预评估】面板：对交底书按 新颖性/创造性/实用性/公开充分性/保护主题清晰 五维打分
// （合计 100，未检索前的初判，只打分不改稿）。挂在交底书预览（DocPreview）里，按需触发。
export function PatentabilityPanel({ projectId, version, onStrengthen }: { projectId: string; version: string; onStrengthen?: () => void }) {
  const [ev, setEv] = useState<import('../lib/api').SelfEval | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [dimOpen, setDimOpen] = useState<Set<string>>(new Set())
  const toast = useToast()
  useEffect(() => {
    let alive = true
    api.getSelfEval(projectId, 'disclosure').then(d => { if (alive) setEv(d.eval) }).catch(() => {})
    return () => { alive = false }
  }, [projectId, version])
  async function run() {
    setBusy(true)
    try { setEv((await api.selfEval(projectId, 'disclosure')).eval); setOpen(true) }
    catch (e: any) { toast('评估失败：' + e.message) }
    finally { setBusy(false) }
  }
  const gate = ev ? patGate(ev.overall) : null
  return (
    <div className="panel selfeval-panel">
      <div className="row se-toprow" style={{ marginBottom: ev && open ? 8 : 0 }}>
        <button className="se-toggle" onClick={() => setOpen(o => !o)} title={open ? '收起' : '展开明细'}>
          <span className="se-caret">{open ? '▾' : '▸'}</span>
          <b style={{ fontSize: 13 }}><Icon name="stethoscope" /> 可专利性</b>
          {ev && <span className={`se-badge ${seBand(ev.overall / 100)}`}>{ev.overall}/100</span>}
          {busy && <span className="muted" style={{ fontSize: 12 }}>评估中…</span>}
        </button>
        <div className="spacer" />
        {ev && onStrengthen && (
          <button className="tiny" onClick={onStrengthen} title="agent 读自评扣分项 + 交底书 ［待填写］，逐一向你追问缺失细节并融入对应字段"><Icon name="wrench" /> 据自评补强</button>
        )}
        <button className="tiny ghost" onClick={run} disabled={busy}>{busy ? '…' : ev ? '重新评估' : <><Icon name="stethoscope" /> 评估可专利性</>}</button>
      </div>
      {ev && gate && <div className={`pat-band ${gate.cls}`}>{gate.text}</div>}
      {open && !ev && !busy && (
        <p className="muted" style={{ fontSize: 12, margin: '6px 0 0' }}>
          交底书可专利性预评估：按 新颖性/创造性/实用性/公开充分性/保护主题清晰 五维打分（合计 100，
          未检索前的初判，不改稿）。点「评估可专利性」运行。
        </p>
      )}
      {open && ev && (
        <div className="selfeval">
          <div className="se-head"><span className="muted">{ev.verdict}</span></div>
          <div className="se-dims">
            {ev.dimensions.map((d, i) => {
              const dOpen = dimOpen.has(d.dimension)
              const deducted = d.score < d.max
              return (
                <div key={i} className={`se-dim ${dOpen ? 'open' : ''} ${deducted ? 'deducted' : ''}`}>
                  <button className="se-dim-head" onClick={() =>
                    setDimOpen(s => { const n = new Set(s); n.has(d.dimension) ? n.delete(d.dimension) : n.add(d.dimension); return n })}>
                    <span className={`se-score ${seBand(d.max ? d.score / d.max : 0)}`}>{d.score}/{d.max || '—'}</span>
                    <b>{d.dimension}</b>
                    <span className="spacer" />
                    <span className="se-caret">{dOpen ? '▾' : '▸'}</span>
                  </button>
                  {dOpen && (
                    <div className="se-dim-body">
                      <div className="muted" style={{ fontSize: 12.5 }}>{d.note}</div>
                      {d.fixes?.length > 0 && <ul className="se-fixes">{d.fixes.map((f, j) => <li key={j}>{f}</li>)}</ul>}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
