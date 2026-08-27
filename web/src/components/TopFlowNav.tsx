import { useRef, useState, useEffect } from 'react'
import { createPortal } from 'react-dom'
import type { StageName } from '../lib/api'
import { Icon } from './Icon'

// 顶部横向流程导航条（极简版）：
// 主流程：💬 对话 / ⚡ 一键生成 / 1.检索 → 2.比对 → 3.交底书
// 辅助面板（历史/资料库/对比文献/新颖点）收进「⋯ 更多」下拉，不常驻。
// 统一交互：单击切换，无单击/双击消歧延迟。
export type WsView = 'agent' | 'upload' | 'search' | 'comparison' | 'final' | 'history' | 'library' | 'oneclick' | 'doc'
export type PanelKind = 'doc' | 'history' | 'library' | 'refs' | 'novelty'
export const MORE_PANEL_KINDS: PanelKind[] = ['history', 'library', 'refs', 'novelty']

export interface FlowNode {
  view: WsView
  stage: StageName
  label: string
  icon: React.ReactNode
}

const PANEL_LABEL: Record<PanelKind, React.ReactNode> = {
  doc: <><Icon name="doc" /> 交底书预览</>,
  history: <><Icon name="history" /> 历史版本</>,
  library: <><Icon name="paperclip" /> 资料库</>,
  refs: <><Icon name="books" /> 对比文献</>,
  novelty: <><Icon name="target" /> 新颖点</>,
}

export function TopFlowNav({ nodes, view, statusOf, reachable, onGo, onOneClick, onAgent, panel, panelExpanded, onPanel, lockedPanels, onDoc, docActive, docDone, panelBusy, rightSlot, onMobileMenu, mobileMenuOpen = false }: {
  nodes: FlowNode[]
  view: WsView
  statusOf: (s: StageName) => string       // 'not_started' | 'ready_for_review' | 'approved' | ...
  reachable: (i: number) => boolean         // 该节点是否可点（前序已完成）
  onGo: (v: WsView) => void
  onOneClick?: () => void                    // ⚡ 一键生成（放在流程条最左）
  onAgent?: () => void                       // 💬 对话（主 Agent 入口，最左）
  panel?: PanelKind | null                   // 当前打开的侧面板
  panelExpanded?: boolean                    // 该面板是否已展开为主区
  onPanel?: (kind: PanelKind, expand: boolean) => void
  lockedPanels?: Partial<Record<PanelKind, string>>   // 锁定的面板 → 提示文案（灰掉不可点）
  onDoc?: () => void                         // 📄 交底书 单击：作主视图
  docActive?: boolean                        // 交底书是否正作主视图
  docDone?: boolean                          // 交底书是否已有内容
  panelBusy?: Partial<Record<PanelKind, boolean>>      // 正在生成中的面板（显示 spinner）
  rightSlot?: any                            // 顶栏最右插槽（如通知铃铛）
  onMobileMenu?: () => void                 // 手机端项目抽屉入口
  mobileMenuOpen?: boolean                  // 项目抽屉是否打开
}) {
  const [moreOpen, setMoreOpen] = useState(false)
  const [menuPos, setMenuPos] = useState<{ top: number; right: number } | null>(null)
  const moreRef = useRef<HTMLDivElement | null>(null)
  // 打开菜单：记录按钮位置（fixed 定位用，避免被 topflow 的 overflow 裁剪）
  function openMenu() {
    setMoreOpen(prev => {
      if (prev) return false
      const btn = moreRef.current?.querySelector('.tf-more') as HTMLElement | null
      if (btn) {
        const r = btn.getBoundingClientRect()
        setMenuPos({ top: r.bottom + 6, right: window.innerWidth - r.right })
      }
      return true
    })
  }
  // 点击外部关闭下拉
  useEffect(() => {
    if (!moreOpen) return
    function onDocClick(e: MouseEvent) {
      // fixed 定位的菜单渲染在 document.body 下，不在 moreRef 容器里，
      // 所以用 closest('.tf-more-menu') 判断是否点在菜单/按钮内部
      const t = e.target as Element
      if (moreRef.current && !moreRef.current.contains(t) && !t.closest('.tf-more-menu')) {
        setMoreOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [moreOpen])
  // 窗口尺寸变化时关闭（菜单 fixed 定位跟随视口，滚动时位置仍正确，无需关闭）
  useEffect(() => {
    if (!moreOpen) return
    function onResize() { setMoreOpen(false) }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [moreOpen])

  const sideKinds = MORE_PANEL_KINDS
    .filter(k => !lockedPanels?.[k])   // 锁定的直接在菜单里禁用，但仍显示（让用户知道存在）
  const lockedKinds = MORE_PANEL_KINDS
    .filter(k => lockedPanels?.[k])
  const anyBusy = Object.values(panelBusy || {}).some(Boolean)

  return (
    <div className="topflow">
      {onMobileMenu && (
        <button
          className="tf-mobile-menu"
          aria-label={mobileMenuOpen ? '关闭项目导航' : '打开项目导航'}
          aria-controls="workspace-project-drawer"
          aria-expanded={mobileMenuOpen}
          onClick={onMobileMenu}
        >
          <Icon name="menu" />
        </button>
      )}
      {onAgent && (
        <button className={`tf-agent ${view === 'agent' ? 'active' : ''}`} title="与代理师 AI 多轮对话：逐步补信息、直接改交底书" onClick={onAgent}><Icon name="chat" /> 对话</button>
      )}
      <div className="topflow-track">
        {nodes.map((n, i) => {
          const st = statusOf(n.stage)
          const done = st !== 'not_started'
          const active = view === n.view
          const ok = reachable(i)
          const cls = active ? 'active' : done ? 'done' : ok ? 'ready' : 'locked'
          return (
            <div className="tf-seg" key={n.view}>
              <button className={`tf-node ${cls}`} disabled={!ok && !active}
                title={ok ? n.label : '完成前一步后解锁'} onClick={() => ok && onGo(n.view)}>
                <span className="tf-ic">{done && !active ? '✓' : n.icon}</span>
                <span className="tf-label">{i + 1}. {n.label}</span>
              </button>
              {(i < nodes.length - 1 || onDoc) && <span className={`tf-edge ${done ? 'flow' : ''}`}><span /></span>}
            </div>
          )
        })}
        {onDoc && (
          <div className="tf-seg">
            <button className={`tf-node ${docActive ? 'active' : docDone ? 'done' : 'ready'}`}
              title="查看 / 编辑交底书"
              onClick={onDoc}>
              <span className="tf-ic">{docDone && !docActive ? '✓' : <Icon name="doc" />}</span>
              <span className="tf-label">{nodes.length + 1}. 交底书</span>
            </button>
          </div>
        )}
      </div>
      {onPanel && (
        <div className="topflow-more" ref={moreRef}>
          <button className={`tf-more ${moreOpen ? 'active' : ''} ${anyBusy ? 'busy' : ''}`} onClick={openMenu}
            title={anyBusy ? '新颖点生成中…' : '辅助面板：历史版本 / 资料库 / 对比文献 / 新颖点'}>
            {anyBusy && <span className="tf-spinner">⟳</span>} ⋯ 更多 <span className={`tf-more-caret ${moreOpen ? 'open' : ''}`}>▾</span>
          </button>
        </div>
      )}
      {rightSlot}
      {/* 下拉菜单：Portal 渲染到 body，脱离 topflow 的 overflow 裁剪 */}
      {moreOpen && menuPos && createPortal(
        <div className="tf-more-menu" style={{ position: 'fixed', top: menuPos.top, right: menuPos.right }}>
          {sideKinds.map(k => (
            <button key={k} className={`tf-more-item ${panel === k ? 'active' : ''}`}
              onClick={() => { onPanel?.(k, false); setMoreOpen(false) }}>
              {PANEL_LABEL[k]}
              {panelBusy?.[k] && <span className="tf-spinner" title="生成中…">⟳</span>}
            </button>
          ))}
          {lockedKinds.map(k => (
            <button key={k} className="tf-more-item locked" disabled title={lockedPanels?.[k]}>
              {PANEL_LABEL[k]}
            </button>
          ))}
        </div>,
        document.body
      )}
    </div>
  )
}
