import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { useToast } from './Toast'
import { Icon } from './Icon'

// 复用仓库自带的 mermaid.min.js（后端 /api/mermaid.js 提供），只加载一次，做客户端实时预览。
let mermaidPromise: Promise<any> | null = null
function loadMermaid(): Promise<any> {
  const w = window as any
  if (w.mermaid) return Promise.resolve(w.mermaid)
  if (mermaidPromise) return mermaidPromise
  mermaidPromise = new Promise((resolve, reject) => {
    const s = document.createElement('script')
    s.src = new URL('api/mermaid.js', document.baseURI).toString()
    s.onload = () => resolve((window as any).mermaid)
    s.onerror = () => reject(new Error('mermaid 加载失败'))
    document.head.appendChild(s)
  })
  return mermaidPromise
}

export function FlowchartEditor({ projectId, expanded, reload, version }: {
  projectId: string; expanded?: boolean; reload?: () => void; version?: string | number
}) {
  const [source, setSource] = useState('')
  const [tpl, setTpl] = useState<{ td: string; lr: string }>({ td: '', lr: '' })
  const [renderAvail, setRenderAvail] = useState(true)
  const [stale, setStale] = useState(false)   // 已手改 + 交底书 method_flow 又变了
  const [saving, setSaving] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const previewRef = useRef<HTMLDivElement>(null)
  const initRef = useRef<any>(null)
  const seq = useRef(0)
  const toast = useToast()

  function load() {
    api.getFlowchart(projectId).then(d => {
      setSource(d.source || ''); setTpl(d.templates); setRenderAvail(d.render_available)
      setStale(!!d.stale); initRef.current = d.cnipa_init
    }).catch(() => {})
  }
  // 进面板即取（未手改则后端已随 method_flow 跟随好）；交底书更新(version)时重取，感知过时
  useEffect(load, [projectId, version])

  async function regen() {
    setBusy(true)
    try {
      const d = await api.syncFlowchart(projectId, 'regenerate')
      setSource(d.source); setStale(false); toast('已按最新方法流程重新生成说明书附图'); reload?.()
    } catch (e: any) { toast('重生成失败：' + e.message) } finally { setBusy(false) }
  }
  async function keepMine() {
    setBusy(true)
    try { await api.syncFlowchart(projectId, 'keep'); setStale(false); toast('已保留手绘流程图') }
    catch (e: any) { toast('操作失败：' + e.message) } finally { setBusy(false) }
  }
  // 切换横/竖方向：只改首行的方向声明（TD/TB ↔ LR），保留全部节点与连线，绝不套模版丢内容。
  // 仅当 source 为空时才退回对应方向的空模版。
  function setDirection(dir: 'TD' | 'LR') {
    const src = source.trim()
    if (!src) { setSource(dir === 'TD' ? tpl.td : tpl.lr); return }
    // 匹配首个图声明行：flowchart/graph + 方向（TD/TB/BT/LR/RL）
    const re = /^(\s*(?:%%\{[^}]*\}%%\s*)?(?:flowchart|graph)\s+)(TD|TB|BT|LR|RL)\b/im
    if (re.test(src)) {
      setSource(src.replace(re, (_m, head) => head + dir))
    } else {
      // 没有可识别的方向声明 → 在最前面补一行，保留原内容
      setSource(`flowchart ${dir}\n${src}`)
    }
  }

  // 客户端实时预览（防抖）
  useEffect(() => {
    let alive = true
    const t = setTimeout(async () => {
      const src = source.trim()
      if (!src) { if (previewRef.current) previewRef.current.innerHTML = ''; setErr(''); return }
      try {
        const mermaid = await loadMermaid()
        if (!alive) return
        mermaid.initialize({ startOnLoad: false, securityLevel: 'loose', ...(initRef.current || {}) })
        const out = await mermaid.render('mmd-prev-' + (++seq.current), src)
        const svg = typeof out === 'string' ? out : out.svg
        if (alive && previewRef.current) { previewRef.current.innerHTML = svg; setErr('') }
      } catch (e: any) {
        if (alive) setErr(String(e?.message || e).replace(/\s+/g, ' ').slice(0, 180))
      }
    }, 350)
    return () => { alive = false; clearTimeout(t) }
  }, [source])

  async function save() {
    setSaving(true)
    try {
      const r = await api.saveFlowchart(projectId, source)
      toast(r.rendered ? '已保存并更新说明书附图' : '已保存源码（官方渲染不可用：缺 Chromium）')
      reload?.()
    } catch (e: any) { toast('保存失败：' + e.message) } finally { setSaving(false) }
  }

  return (
    <div className={`flowedit ${expanded ? 'expanded' : 'preview-only'}`}>
      {stale && (
        <div className="flowedit-stale">
          <span><Icon name="warn" size={14} /> 方法流程已更新，当前说明书附图可能过时。</span>
          <span className="spacer" />
          <button className="tiny primary" disabled={busy} onClick={regen}>按新流程重生成</button>
          <button className="tiny ghost" disabled={busy} onClick={keepMine}>保持手绘</button>
        </div>
      )}
      {expanded ? (
        // 展开：完整编辑器（源码 + 实时预览）
        <>
          <div className="flowedit-bar">
            <button className="tiny ghost" onClick={() => setDirection('TD')} title="改为竖版（上下布局），保留现有节点与连线">↧ 竖版</button>
            <button className="tiny ghost" onClick={() => setDirection('LR')} title="改为横版（左右布局），保留现有节点与连线">↦ 横版</button>
            <span className="spacer" />
            <button className="tiny primary" disabled={saving || !source.trim()} onClick={save}>保存说明书附图</button>
          </div>
          <div className="flowedit-body">
            <textarea className="flowedit-src" value={source} onChange={e => setSource(e.target.value)}
              spellCheck={false}
              placeholder={'编辑 mermaid 流程图源码，例如：\nflowchart TD\n  A[开始] --> B[判断]\n  B -->|是| C[步骤一]\n  B -->|否| D[结束]'} />
            <div className="flowedit-preview">
              {err && <div className="flowedit-err">语法待修正：{err}</div>}
              <div ref={previewRef} className="flowedit-svg" />
              {!renderAvail && <div className="flowedit-warn">注：本机无 Chromium，「保存为附图」只存源码不渲染官方图（预览仍可用）。</div>}
            </div>
          </div>
        </>
      ) : (
        // 右侧窄栏：只看图，不开放编辑（双击展开才编辑）
        <div className="flowedit-viewonly">
          {err ? <div className="flowedit-err">语法待修正：{err}</div>
               : <div ref={previewRef} className="flowedit-svg" />}
          <div className="flowedit-hint muted">双击「🎨 流程图」标签展开可编辑</div>
        </div>
      )}
    </div>
  )
}
