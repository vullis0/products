import { useEffect, useRef, useState, lazy, Suspense } from 'react'
import { api, type StageName, type ProjectSummary, type Citation, type Attachment, type Revision } from '../lib/api'
import { TopFlowNav, type WsView, type FlowNode, type PanelKind } from '../components/TopFlowNav'
import { AgentChat } from '../components/AgentChat'
import { isCommittedSearchEvent } from '../lib/workflowCompletion'
import { DocPreview } from '../components/DocPreview'
import { Icon } from '../components/Icon'
import { RefsPanel } from '../components/RefsPanel'
import { NoveltyPanel } from '../components/NoveltyPanel'
// StageEditor pulls in the comparison view + KaTeX — lazy-load to keep the shell small.
const StageEditor = lazy(() => import('../components/StageEditor').then(m => ({ default: m.StageEditor })))
import { useToast } from '../components/Toast'
import { NotifyCenter, useNotify } from '../components/Notify'
import { registerNotifier } from '../lib/taskbus'
import { useConfirm } from '../components/Confirm'

// Demo2 链路：对话（交底书在此撰写/预览）→ 检索 → 比对（含新颖点）。产物=正式交底书；4 册专利终稿已下线。
// 「上传交底书」不再作为流程节点：交底书统一由对话 + 交底书预览面板管理。
const NAV: FlowNode[] = [
  { view: 'doc', stage: 'disclosure', label: '交底书', icon: <Icon name="doc" /> },
  { view: 'search', stage: 'search', label: '检索', icon: <Icon name="search" /> },
  { view: 'comparison', stage: 'comparison', label: '比对', icon: <Icon name="scale" /> },
  { view: 'final', stage: 'final_draft', label: '终稿', icon: <Icon name="books" /> },
]
const VIEW_STAGE: Record<string, StageName> = {
  upload: 'disclosure', search: 'search', comparison: 'comparison', final: 'final_draft',
}
function normalizeView(v?: string): WsView | null {
  if (!v) return null
  if (v === 'intake' || v === 'disclosure' || v === 'upload') return 'upload'
  if (v === 'search') return 'search'
  if (v === 'comparison') return 'comparison'
  if (v === 'final' || v === 'final_draft') return 'final'
  if (v === 'agent' || v === 'chat') return 'agent'
  return null   // history/library 现为侧面板，不再是主视图
}

type SearchState = { running: boolean; steps: string[]; total: number | null }

// 交底书版本号：比对完成前 = V0.x（每次迭代小数递增）；完成比对后 = V1、V2…（整数递增，无上限）。
// 迭代次数取 disclosure 修订快照数；比对完成时间为界，之后的修订记为 V1 起。
function computeDocVersion(revs: Revision[], comparisonDone: boolean, comparisonAt: string): string {
  const disc = revs.filter(r => r.stage === 'disclosure').sort((a, b) => (a.created_at || '').localeCompare(b.created_at || ''))
  if (!comparisonDone) return `V0.${disc.length + 1}`
  const post = comparisonAt ? disc.filter(r => (r.created_at || '') > comparisonAt).length : disc.length
  return `V${post + 1}`
}

// 后端时间戳是 UTC（带 +00:00）；按浏览器本地时区格式化为 YYYY-MM-DD HH:mm:ss。
function fmtLocal(iso: string): string {
  if (!iso) return ''
  const s = /([+-]\d{2}:?\d{2}|Z)$/.test(iso) ? iso : iso + 'Z'
  const d = new Date(s)
  if (isNaN(d.getTime())) return iso.slice(0, 19).replace('T', ' ')
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

export const FINAL_HISTORY_STEPS: { name: StageName; label: string }[] = [
  { name: 'final_draft', label: '专利终稿' },
]

/** The workflow CTA is only needed to submit the disclosure into search.
 * The final-draft toolbar owns export and regeneration actions directly. */
export function primaryActionLabelFor(stage: StageName): string | null {
  return stage === 'disclosure' ? '提交交底书 · 开始检索' : null
}

export function isFlowNodeReachable(
  index: number,
  stages: Record<string, { status?: string } | undefined>,
  citationCount: number,
): boolean {
  const stageDone = (stage: string) => (stages[stage]?.status || 'not_started') !== 'not_started'
  if (index === 0) return true
  // Existing projects created through the Agent may have search data while
  // the disclosure status is stale; that data is enough to safely revisit search.
  if (index === 1) return stageDone('disclosure') || stageDone('search') || citationCount > 0
  if (index === 2) return stageDone('search') && citationCount > 0
  if (index === 3) return stageDone('comparison')
  return false
}

export function Chat({ projectId, initialOpen, onNavigate }: {
  projectId: string
  initialOpen?: string
  onNavigate: (pid: string | null, open?: string) => void
}) {
  const [proj, setProj] = useState<any>(null)
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [view, setView] = useState<WsView>(() => normalizeView(initialOpen) || 'agent')
  const [panel, setPanel] = useState<PanelKind | null>(null)     // 侧面板：交底书预览/历史/资料库
  const [panelExpanded, setPanelExpanded] = useState(false)      // 该面板是否展开为左侧主区
  const [docRefresh, setDocRefresh] = useState(0)                // agent 改动交底书后自增，触发预览刷新
  const [revs, setRevs] = useState<Revision[]>([])               // 修订快照（算交底书版本号）
  const [docLocate, setDocLocate] = useState<{ field?: string; quote: string; nonce: number } | null>(null)
  const [refLocate, setRefLocate] = useState<{ cid?: string; quote: string; nonce: number } | null>(null)
  const [sprintNonce, setSprintNonce] = useState(0)   // ⚡一键生成：进对话页并触发 agent 自动冲刺
  const [navOpen, setNavOpen] = useState(true)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [theme, toggleTheme] = useTheme()
  const online = useHealth()
  const [search, setSearch] = useState<SearchState | null>(null)
  const [menuFor, setMenuFor] = useState<string | null>(null)
  const [menuPos, setMenuPos] = useState<{ x: number; y: number }>({ x: 0, y: 0 })
  const [renaming, setRenaming] = useState<string | null>(null)
  const [renameVal, setRenameVal] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [atts, setAtts] = useState<Attachment[]>([])
  const [uploading, setUploading] = useState(false)
  const [editAtt, setEditAtt] = useState<{ id: string; filename: string; text: string } | null>(null)
  const [noveltyBusy, setNoveltyBusy] = useState(false)   // 新颖点正在生成（显示 spinner）
  const [refreshNonce, setRefreshNonce] = useState(0)     // 刷新信号：每次 reload 成功自增，传数据面板作重拉依赖
  const [agentBusy, setAgentBusy] = useState(false)       // agent 正在跑长任务（检索/比对/新颖点）——据此轮询数据面板
  const strengthenRef = useRef<(() => void) | null>(null) // 🔧 据自评补强：AgentChat 注册回调，按钮直接调用
  const [editSaving, setEditSaving] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const toast = useToast()
  const { notify } = useNotify()
  const confirm = useConfirm()
  // 把常驻的通知发射器注册给 taskbus——比对页长任务（切页卸载后）完成时也能发右上角通知。
  useEffect(() => { registerNotifier(notify); return () => registerNotifier(null) }, [notify])
  const [busy, setBusy] = useState(false)
  const curPidRef = useRef(projectId)
  curPidRef.current = projectId
  const alive = (pid: string) => curPidRef.current === pid
  const seededPid = useRef<string | undefined>(undefined)

  async function reload() {
    const pid = projectId
    const p = await api.getProject(pid)
    if (curPidRef.current === pid) { setProj(p); setRefreshNonce(n => n + 1) }
  }
  async function loadProjects() {
    const d = await api.listProjects()
    setProjects([...d.projects].sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || '')))
  }
  useEffect(() => { reload().catch(e => toast(e.message)) }, [projectId])
  useEffect(() => { loadProjects().catch(() => {}) }, [projectId])
  useEffect(() => { setMobileNavOpen(false) }, [projectId])
  useEffect(() => {
    if (!mobileNavOpen) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileNavOpen(false)
    }
    const onResize = () => {
      if (window.innerWidth > 768) setMobileNavOpen(false)
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', onResize)
    return () => {
      document.body.style.overflow = previous
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onResize)
    }
  }, [mobileNavOpen])
  // Agent 跑长任务（检索/逐篇比对/新颖点）期间轮询：比对是单个阻塞工具调用、中途无 SSE，
  // 但后端逐篇增量落库——每 ~1.8s reload 一次，让比对结果一篇篇实时长出来，不必等整轮结束或手动刷新。
  useEffect(() => {
    if (!agentBusy) return
    const id = setInterval(() => { reload().catch(() => {}) }, 1800)
    return () => clearInterval(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentBusy])
  useEffect(() => {
    api.listAttachments(projectId)
      .then(d => { if (curPidRef.current === projectId) setAtts(d.attachments) })
      .catch(() => {})
    setSearch(null)
    setBusy(false)
  }, [projectId])
  // 修订快照（用于交底书版本号）：随项目更新时间刷新
  useEffect(() => {
    api.listRevisions(projectId)
      .then(d => { if (curPidRef.current === projectId) setRevs(d.revisions || []) })
      .catch(() => {})
  }, [projectId, proj?.project?.updated_at, docRefresh])

  // 默认落地：优先【比对 > 检索】（主区展开、优先级高于交底书）；早期（仅交底书/空）回到对话。
  function defaultLanding(p: any): WsView {
    const st = (s: StageName) => p.stages?.[s]?.status || 'not_started'
    if (st('comparison') !== 'not_started') return 'comparison'
    if (st('search') !== 'not_started') return 'search'
    return 'agent'   // 早期（仅交底书 / 空项目）默认对话
  }
  useEffect(() => {
    if (!proj) return
    const pid = proj.project.id
    if (seededPid.current === pid) return
    const first = seededPid.current === undefined
    seededPid.current = pid
    // 有显式 initialOpen（首个工程）优先；否则落到最远的工作步骤（比对/检索优先，早期回对话）
    const io = first ? normalizeView(initialOpen) : null
    setView(io || defaultLanding(proj))
  }, [proj])

  // ---- project (会话) management ----
  // 新建 = 建一个空项目并进入「对话」页（Demo2 入口：直接和 AI 聊，材料可在对话框里 + 上传）
  async function newProject() {
    setMobileNavOpen(false)
    try {
      const d = await api.createProject({ project_name: '新项目', idea: '', context: '' })
      onNavigate(d.project_id, 'agent')
    } catch (e: any) { toast('新建失败：' + e.message) }
  }
  async function doRename(pid: string) {
    const name = renameVal.trim()
    setRenaming(null)
    if (!name) return
    try { await api.renameProject(pid, name); await loadProjects(); if (pid === projectId) await reload() }
    catch (e: any) { toast(e.message) }
  }
  async function doArchive(pid: string, archived: boolean) {
    setMenuFor(null)
    try { await api.archiveProject(pid, archived); await loadProjects() } catch (e: any) { toast(e.message) }
  }
  async function doDelete(pid: string, name: string) {
    setMenuFor(null)
    if (!(await confirm({ title: '删除项目', message: `删除项目「${name}」？此操作不可撤销，将一并删除其所有阶段与对比文献。`, confirmText: '删除', danger: true }))) return
    try {
      await api.deleteProject(pid); toast('已删除')
      if (pid === projectId) {
        const idx = projects.findIndex(p => p.id === pid)
        const next = projects[idx + 1] || projects[idx - 1]
        onNavigate(next ? next.id : null)
      } else await loadProjects()
    } catch (e: any) { toast(e.message) }
  }

  if (!proj) return <div className="landing"><p className="muted">加载中…</p></div>
  const stages = proj.stages as Record<string, any>
  const citations = (proj.citations as Citation[]) || []
  const status = (s: StageName) => stages[s]?.status || 'not_started'
  const done = (s: StageName) => status(s) !== 'not_started'
  const docVersion = computeDocVersion(revs, done('comparison'), stages['comparison']?.updated_at || '')
  // 节点可达：交底书是起点；检索已有交底书或检索结果即可回看；比对需检索且有文献；终稿需比对。
  const reachable = (i: number) => isFlowNodeReachable(i, stages, citations.length)
  function go(v: WsView) {
    setMobileNavOpen(false)
    setView(v)
    // 切到检索/比对等主视图时，收拢展开的面板（如交底书），别挡住工作区
    if (panelExpanded) { setPanel(null); setPanelExpanded(false) }
  }
  // ⚡一键生成 = 切到对话页 + 让 agent 自动冲刺（检索→对比→新颖点→完善交底书）。旧 FlowCinema 已下线。
  function oneClickSprint() { setView('agent'); setSprintNonce(n => n + 1) }
  // 侧面板统一交互：单击(expand=false)开右栏（与当前视图同框）、再单击同一个则关；双击(expand=true)展开为左主区。
  function onPanel(kind: PanelKind, expand: boolean) {
    if (expand) { setPanel(kind); setPanelExpanded(true); return }
    if (panel === kind && !panelExpanded) { setPanel(null) }
    else { setPanel(kind); setPanelExpanded(false) }
  }
  // 比对页点 md 表格片段 → 打开右侧栏对应面板（我方→交底书预览；在先→对比文献）并定位到原文
  function onLocate(t: { scope: 'draft' | 'patent'; cid?: string; quote: string }) {
    if (t.scope === 'draft') { setPanel('doc'); setPanelExpanded(false); setDocLocate({ quote: t.quote, nonce: Date.now() }) }
    else { setPanel('refs'); setPanelExpanded(false); setRefLocate({ cid: t.cid, quote: t.quote, nonce: Date.now() }) }
  }

  // 提交交底书 → 自动检索；只有最终结果完成持久化后才打开检索页。
  async function submitAndSearch() {
    if (busy) return
    const pid = projectId
    setBusy(true)
    try {
      let terms: string[] = []
      try { terms = (await api.submitDisclosure(pid)).query_terms }
      catch (e: any) { if (alive(pid)) toast(e.message); return }
      if (!alive(pid)) return
      if (!terms.length) { toast('检索词没自动生成，请在「检索」里手动填一下。'); await reload(); return }
      const completed = await runAutoSearch(pid, terms)
      if (!alive(pid)) return
      if (!completed) {
        toast('检索未完成，请查看错误后重试。')
        return
      }
      toast('检索完成 ✓')
      setView('search')
    } finally { if (alive(pid)) setBusy(false) }
  }
  async function runAutoSearch(pid: string, terms: string[]): Promise<boolean> {
    if (alive(pid)) setSearch({ running: true, steps: [`用检索词：${terms.join('、')}`], total: null })
    let committed = false
    try {
      const res = await fetch(api.searchStreamUrl(pid, terms, 'anysearch', true, true))
      if (!res.ok) throw new Error(`检索服务返回 ${res.status}`)
      if (!res.body) throw new Error('无响应流')
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = ''
      for (;;) {
        const { done: d, value } = await reader.read(); if (d) break
        buf += dec.decode(value, { stream: true })
        const parts = buf.split('\n\n'); buf = parts.pop() || ''
        for (const part of parts) {
          const line = part.replace(/^data: /, '').trim(); if (!line) continue
          const ev = JSON.parse(line)
          if (!alive(pid)) continue
          if (ev.step === 'term') setSearch(s => s && ({ ...s, steps: [...s.steps, `检索「${ev.term}」→ ${ev.hits} 条`] }))
          else if (ev.step === 'curate') setSearch(s => s && ({ ...s, steps: [...s.steps, ev.detail || '智能筛选最相关 8 篇…'] }))
          else if (ev.step === 'done') setSearch(s => s && ({ ...s, total: ev.total_hits }))
          else if (isCommittedSearchEvent(ev)) {
            committed = true
            setSearch(s => s && ({ ...s, running: false, total: ev.citations?.length ?? s.total }))
          }
          else if (ev.step === 'error') setSearch(s => s && ({ ...s, running: false, steps: [...s.steps, '检索不可用：' + ev.detail] }))
        }
      }
    } catch (e: any) {
      if (alive(pid)) setSearch(s => s && ({ ...s, running: false, steps: [...s.steps, '检索失败：' + e.message] }))
    }
    await reload()
    return committed
  }
  const primaryFor = (s: StageName) => {
    const label = primaryActionLabelFor(s)
    return label ? { label, onClick: submitAndSearch } : undefined
  }

  // upload materials into THIS project's knowledge base
  async function onPickFiles(files: FileList | null) {
    if (!files || !files.length) return
    const pid = projectId
    setUploading(true)
    const names: string[] = []
    try {
      for (const f of Array.from(files)) {
        try {
          const r = await api.uploadAttachment(pid, f)
          names.push(r.attachment.filename)
          if (alive(pid)) setAtts(a => [...a, r.attachment])
        } catch (e: any) { if (alive(pid)) toast(`「${f.name}」上传失败：${e.message}`) }
      }
    } finally {
      if (fileRef.current) fileRef.current.value = ''
      setUploading(false)
    }
    if (names.length) toast(`已把${names.map(n => `《${n}》`).join('、')}加入资料库，之后的生成都会参考它。`)
  }
  async function removeAttachment(aid: string) {
    const pid = projectId
    try { await api.deleteAttachment(pid, aid); if (alive(pid)) setAtts(a => a.filter(x => x.id !== aid)) }
    catch (e: any) { toast(e.message) }
  }
  async function openAttachment(aid: string, filename: string) {
    const pid = projectId
    try {
      const d = await api.getAttachment(pid, aid)
      if (alive(pid)) setEditAtt({ id: aid, filename, text: d.attachment.text || '' })
    } catch (e: any) { toast(e.message) }
  }
  async function saveAttachment() {
    if (!editAtt) return
    const pid = projectId
    setEditSaving(true)
    try {
      const d = await api.updateAttachment(pid, editAtt.id, editAtt.text)
      if (alive(pid)) { setAtts(a => a.map(x => x.id === editAtt.id ? d.attachment : x)); setEditAtt(null); toast('已保存，资料库已更新') }
    } catch (e: any) { toast(e.message) }
    finally { setEditSaving(false) }
  }

  const stageForView = VIEW_STAGE[view]

  return (
    <div className={`ws-app ${navOpen ? '' : 'nav-collapsed'} ${mobileNavOpen ? 'mobile-nav-open' : ''}`}>
      {/* 最左：项目列表（会话）+ 一键跑通 */}
      <aside id="workspace-project-drawer" className="chat-nav" aria-label="项目导航">
        <div className="nav-top">
          <button className="icon-btn desktop-nav-toggle" title={navOpen ? '收起' : '展开'} onClick={() => setNavOpen(v => !v)}><Icon name="menu" /></button>
          {(navOpen || mobileNavOpen) && <span className="nav-title">专利撰写</span>}
          <div className="spacer" />
          {(navOpen || mobileNavOpen) && (
            <button className="icon-btn" title={theme === 'dark' ? '切到亮色' : '切到暗色'} onClick={toggleTheme}>
              <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
            </button>
          )}
          <button className="icon-btn mobile-nav-close" aria-label="关闭项目导航" onClick={() => setMobileNavOpen(false)}>✕</button>
        </div>
        {(navOpen || mobileNavOpen) && (
          <>
            <button className="nav-new" onClick={newProject}>＋ 新建项目</button>
            <div className="nav-list">
              {projects.filter(p => !p.archived).map(p => (
                <NavItem key={p.id} p={p} active={p.id === projectId}
                  menuOpen={menuFor === p.id} menuPos={menuPos}
                  onMenu={(e: any) => { const r = e.currentTarget.getBoundingClientRect(); setMenuPos({ x: r.right, y: r.bottom }); setMenuFor(m => m === p.id ? null : p.id) }}
                  renaming={renaming === p.id} renameVal={renameVal} setRenameVal={setRenameVal}
                  onOpen={() => { setMobileNavOpen(false); if (p.id !== projectId) onNavigate(p.id) }}
                  onStartRename={() => { setRenaming(p.id); setRenameVal(p.name); setMenuFor(null) }}
                  onRename={() => doRename(p.id)}
                  onArchive={() => doArchive(p.id, true)}
                  onDelete={() => doDelete(p.id, p.name)} />
              ))}
            </div>
            {projects.some(p => p.archived) && (
              <div className="nav-archived">
                <button className="nav-arch-toggle" onClick={() => setShowArchived(v => !v)}>
                  {showArchived ? '▾' : '▸'} 已归档（{projects.filter(p => p.archived).length}）
                </button>
                {showArchived && projects.filter(p => p.archived).map(p => (
                  <NavItem key={p.id} p={p} active={p.id === projectId} archived
                    menuOpen={menuFor === p.id} menuPos={menuPos}
                    onMenu={(e: any) => { const r = e.currentTarget.getBoundingClientRect(); setMenuPos({ x: r.right, y: r.bottom }); setMenuFor(m => m === p.id ? null : p.id) }}
                    renaming={renaming === p.id} renameVal={renameVal} setRenameVal={setRenameVal}
                    onOpen={() => { setMobileNavOpen(false); if (p.id !== projectId) onNavigate(p.id) }}
                    onStartRename={() => { setRenaming(p.id); setRenameVal(p.name); setMenuFor(null) }}
                    onRename={() => doRename(p.id)}
                    onArchive={() => doArchive(p.id, false)}
                    onDelete={() => doDelete(p.id, p.name)} />
                ))}
              </div>
            )}
          </>
        )}
        {!navOpen && !mobileNavOpen && (
          <div className="nav-rail">
            <button className="icon-btn rail-new" title="新建项目" onClick={newProject}>＋</button>
            <div className="spacer" />
            <div className="rail-status" title={online === true ? '服务在线' : online === false ? '服务离线 / 重连中' : '检测中…'}>
              <span className={`status-dot ${online === true ? 'on' : online === false ? 'off' : 'wait'}`} />
            </div>
            <button className="icon-btn theme-mini" title={theme === 'dark' ? '切到亮色' : '切到暗色'} onClick={toggleTheme}>
              <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
            </button>
          </div>
        )}
      </aside>
      {mobileNavOpen && <button className="mobile-nav-backdrop" aria-label="关闭项目导航" onClick={() => setMobileNavOpen(false)} />}

      {/* 主区：顶部横向流程导航 + 页面内容 */}
      <main className="ws-main">
        <TopFlowNav nodes={NAV} view={view} statusOf={status} reachable={reachable} onGo={go} onOneClick={oneClickSprint} onAgent={() => go('agent')}
          onMobileMenu={() => setMobileNavOpen(v => !v)} mobileMenuOpen={mobileNavOpen}
          panel={panel} panelExpanded={panelExpanded} onPanel={onPanel}
          lockedPanels={{
            ...(citations.length ? {} : { refs: '检索完成后解锁' }),
            ...(done('comparison') ? {} : { novelty: '完成比对后解锁' }),
          }}
          panelBusy={{ novelty: noveltyBusy }}
          rightSlot={<NotifyCenter />} />
        {(() => {
          // 交底书作主视图时，对话自动在右栏同框（无需手动开关）
          const docSplitView = view === 'doc' && !panel
          const agentVisible = view === 'agent' || view === 'oneclick' || docSplitView
          // 对话常驻挂载：agent-host 固定在 ws-body 直接子级（跨 panel/视图分支位置稳定，React 不重建，
          // 保住对话上下文与在跑的 sprint 进度）。交底书视图时移到右栏与交底书同框（.in-docside）。
          const agentHost = (
            <div key="agent-host" className={`ws-agent-host ${agentVisible ? '' : 'hidden'} ${docSplitView ? 'in-docside' : ''}`}>
              <AgentChat projectId={projectId} reload={reload} onDocChanged={() => setDocRefresh(n => n + 1)} sprintNonce={sprintNonce}
                visible={agentVisible}
                canSprint={done('disclosure') && citations.length === 0}
                onBusyChange={setAgentBusy}
                onStageView={go}
                onStrengthenReady={fn => { strengthenRef.current = fn }} />
            </div>
          )
          const mainNode = (
            <>
              {view === 'doc' && (
                <div className="ws-docmain with-chat">
                  <DocPreview projectId={projectId} version={`${proj.project.updated_at || ''}:${docRefresh}`} expanded reload={reload}
                    versionLabel={docVersion} locate={docLocate} onStrengthen={() => strengthenRef.current?.()} />
                </div>
              )}
              {view === 'upload' && status('disclosure') === 'not_started' && (
                <div className="ws-page">
                  <UploadDisclosure projectId={projectId} mode="full" onDone={reload} />
                </div>
              )}
              {((view === 'upload' && status('disclosure') !== 'not_started') || view === 'search' || view === 'comparison' || view === 'final') && (
                <Suspense fallback={<div className="landing"><p className="muted">加载编辑器…</p></div>}>
                  {view === 'upload' && (
                    <div className="reupload-bar">
                      <div className="spacer" />
                      <UploadDisclosure projectId={projectId} mode="compact" onDone={reload} />
                    </div>
                  )}
                  {view === 'search' && search && (
                    <div className="fc-search ws-search-strip">
                      {search.steps.map((s, j) => <div key={j} className="step-pill">{s}</div>)}
                      {search.running && <div className="step-pill running">检索中…</div>}
                      {search.total != null && <div className="fc-hit">✅ 已检索到 {citations.length} 篇最相关在先专利</div>}
                    </div>
                  )}
                  <StageEditor
                    key={view}
                    projectId={projectId}
                    stage={stageForView}
                    stageData={stages[stageForView]}
                    citations={citations}
                    reload={reload}
                    refreshNonce={refreshNonce}
                    primaryAction={primaryFor(stageForView)}
                    onLocate={onLocate}
                  />
                </Suspense>
              )}
            </>
          )
          const PANEL_TITLE: Record<PanelKind, React.ReactNode> = {
            doc: <><Icon name="doc" /> 交底书预览</>,
            history: <><Icon name="history" /> 历史版本</>,
            library: <><Icon name="paperclip" /> 资料库</>,
            refs: <><Icon name="books" /> 对比文献</>,
            novelty: <><Icon name="target" /> 新颖点</>,
          }
          const panelBody = panel === 'doc' ? (
            <DocPreview projectId={projectId} version={`${proj.project.updated_at || ''}:${docRefresh}`} expanded={panelExpanded} reload={reload}
              versionLabel={docVersion} locate={docLocate} onStrengthen={() => strengthenRef.current?.()} />
          ) : panel === 'history' ? (
            <div className="panel-pad"><VersionHistoryBody projectId={projectId} version={proj.project.updated_at || ''} reload={reload} /></div>
          ) : panel === 'refs' ? (
            <div className="panel-pad"><RefsPanel projectId={projectId} citations={citations} version={proj.project.updated_at || ''} locate={refLocate} refreshNonce={refreshNonce} /></div>
          ) : panel === 'novelty' ? (
            <div className="panel-pad"><NoveltyPanel projectId={projectId} version={proj.project.updated_at || ''} ready={done('comparison')} citations={citations} onBusyChange={setNoveltyBusy} refreshNonce={refreshNonce} /></div>
          ) : panel === 'library' ? (
            <LibraryPage atts={atts} uploading={uploading} fileRef={fileRef}
              onPick={onPickFiles} onRemove={removeAttachment} onOpen={openAttachment}
              editAtt={editAtt} setEditAtt={setEditAtt} editSaving={editSaving} onSave={saveAttachment} />
          ) : null
          const panelNode = panel && (
            <section className="ws-panel">
              <div className="ws-panel-bar">
                <b>{PANEL_TITLE[panel]}</b>
                <span className="spacer" />
                <button className="tiny ghost panel-expand-toggle" title={panelExpanded ? '收进右侧栏' : '展开为主区'}
                  onClick={() => setPanelExpanded(e => !e)}>{panelExpanded ? '⇥ 收起' : '⤢ 展开'}</button>
                <button className="tiny ghost" title="关闭" onClick={() => setPanel(null)}>✕</button>
              </div>
              <div className="ws-panel-content">{panelBody}</div>
            </section>
          )
          // agent-host 始终是 ws-body 直接子级（位置稳定，React 不重建对话组件）。
          // 无 panel：agent-host + mainNode 平铺；有 panel：agent-host 在左、panel 在右。
          return (
            <div className={`ws-body ${panel ? (panelExpanded ? 'has-panel expanded' : 'has-panel') : ''} ${view === 'comparison' && panel && panelExpanded ? 'cmp-5050' : ''} ${docSplitView ? 'doc-split' : ''}`}>
              {agentHost}
              {panel && panelExpanded ? (
                <>{panelNode}<div className="ws-view-side">{mainNode}</div></>
              ) : panel ? (
                <><div className="ws-view-main">{mainNode}</div>{panelNode}</>
              ) : mainNode}
            </div>
          )
        })()}
      </main>
    </div>
  )
}

// 上传交底书（页内直传）：full=大拖拽区（空项目）；compact=一个「换一份」小按钮。
// 解析上传的 PDF/DOCX/MD 文件后，同页展示为可在线编辑的交底书。
function UploadDisclosure({ projectId, mode, onDone }: {
  projectId: string; mode: 'full' | 'compact'; onDone: () => void | Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const ref = useRef<HTMLInputElement>(null)
  const alive = useRef(true)
  useEffect(() => () => { alive.current = false }, [])
  const toast = useToast()
  async function pick(files: FileList | null) {
    const f = files?.[0]; if (!f) return
    if (!/\.(pdf|docx|md|markdown|txt)$/i.test(f.name)) { toast('支持 PDF / DOCX / MD / TXT'); return }
    setBusy(true)
    // 后台上传：即使中途切走（组件卸载），fetch 仍会在后端写库；切回即可读到结果。
    try { await api.ingestFile(projectId, f); toast('已解析，可在线编辑 ✓'); await onDone() }
    catch (e: any) { toast('解析失败：' + e.message) }
    finally { if (alive.current) setBusy(false); if (ref.current) ref.current.value = '' }
  }
  const input = <input ref={ref} type="file" hidden accept=".pdf,.docx,.md,.markdown,.txt" onChange={e => pick(e.target.files)} />
  if (mode === 'compact') {
    return <>{input}<button className="sm ghost" disabled={busy} onClick={() => ref.current?.click()}>{busy ? '解析中…' : '↻ 重新上传'}</button></>
  }
  return (
    <div className="upload-drop" onClick={() => !busy && ref.current?.click()}
      onDragOver={e => e.preventDefault()}
      onDrop={e => { e.preventDefault(); if (!busy) pick(e.dataTransfer.files) }}>
      {input}
      <div className="ud-ic"><Icon name="doc" size={32} /></div>
      <div className="ud-title">{busy ? '正在解析…' : '上传交底书'}</div>
      <div className="ud-sub">点击或拖拽 PDF / DOCX / MD 文件到此，解析后直接在线编辑。</div>
    </div>
  )
}

function LibraryPage({ atts, uploading, fileRef, onPick, onRemove, onOpen, editAtt, setEditAtt, editSaving, onSave }: {
  atts: Attachment[]; uploading: boolean; fileRef: React.RefObject<HTMLInputElement>
  onPick: (f: FileList | null) => void; onRemove: (id: string) => void; onOpen: (id: string, fn: string) => void
  editAtt: { id: string; filename: string; text: string } | null
  setEditAtt: (v: any) => void; editSaving: boolean; onSave: () => void
}) {
  if (editAtt) {
    return (
      <div className="att-editor">
        <div className="ws-page-head"><Icon name="paperclip" /> {editAtt.filename}</div>
        <textarea className="att-editor-ta" value={editAtt.text}
          onChange={e => setEditAtt((a: any) => a && ({ ...a, text: e.target.value }))} />
        <div className="att-editor-bar">
          <span className="muted">{editAtt.text.length} 字</span>
          <div className="spacer" />
          <button className="sm ghost" onClick={() => setEditAtt(null)} disabled={editSaving}>取消</button>
          <button className="sm primary" onClick={onSave} disabled={editSaving}>{editSaving ? '保存中…' : '保存'}</button>
        </div>
      </div>
    )
  }
  return (
    <div className="lib-page">
      <input ref={fileRef} type="file" hidden multiple accept=".pdf,.docx,.md,.markdown,.txt,.xlsx"
        onChange={e => onPick(e.target.files)} />
      <div className="upload-drop compact" onClick={() => !uploading && fileRef.current?.click()}
        onDragOver={e => e.preventDefault()}
        onDrop={e => { e.preventDefault(); if (!uploading) onPick(e.dataTransfer.files) }}>
        <div className="ud-ic"><Icon name="paperclip" size={32} /></div>
        <div className="ud-title">{uploading ? '正在上传…' : '上传资料'}</div>
        <div className="ud-sub">点击或拖拽 PDF / DOCX / MD / Excel 到此，加入知识库供检索 / 比对 / 出稿参考。</div>
      </div>
      {atts.length === 0
        ? <div className="art-empty" style={{ marginTop: 12 }}>还没有资料。上传的 PDF/DOCX/MD/Excel 会在这里，点开可在线编辑。</div>
        : <div className="lib-grid">
            {atts.map(a => (
              <div key={a.id} className="art-card lib-card">
                <button className="lib-open" onClick={() => onOpen(a.id, a.filename)}>
                  <span className="af-ic"><Icon name="paperclip" size={18} /></span>
                  <span className="af-body"><b>{a.filename}</b><span className="af-sub">{a.char_count} 字 · 编辑 →</span></span>
                </button>
                <button className="att-x" title="移除" onClick={() => onRemove(a.id)}>✕</button>
              </div>
            ))}
          </div>}
    </div>
  )
}

function NavItem({ p, active, archived, menuOpen, menuPos, onMenu, renaming, renameVal, setRenameVal,
  onOpen, onStartRename, onRename, onArchive, onDelete }: {
  p: ProjectSummary; active: boolean; archived?: boolean
  menuOpen: boolean; menuPos: { x: number; y: number }; onMenu: (e: any) => void
  renaming: boolean; renameVal: string; setRenameVal: (v: string) => void
  onOpen: () => void; onStartRename: () => void; onRename: () => void
  onArchive: () => void; onDelete: () => void
}) {
  if (renaming) {
    return (
      <div className="nav-item renaming">
        <input autoFocus value={renameVal} onChange={e => setRenameVal(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') onRename(); if (e.key === 'Escape') onRename() }}
          onBlur={onRename} />
      </div>
    )
  }
  const openUp = menuPos.y > window.innerHeight - 180
  const menuStyle: React.CSSProperties = {
    position: 'fixed', left: Math.max(8, menuPos.x - 150),
    ...(openUp ? { bottom: window.innerHeight - menuPos.y + 20 } : { top: menuPos.y + 4 }),
  }
  return (
    <div className={`nav-item ${active ? 'active' : ''}`}>
      <div className="nav-hit" onClick={onOpen}>
        <span className="nm">{p.name}</span>
        <span className="dt">{(p.updated_at || '').slice(0, 10)}</span>
      </div>
      <button className="nav-more" onClick={onMenu} title="更多">⋯</button>
      {menuOpen && (
        <div className="nav-menu" style={menuStyle} onMouseLeave={(e: any) => onMenu(e)}>
          <button onClick={onStartRename}>重命名</button>
          <button onClick={onArchive}>{archived ? '取消归档' : '归档'}</button>
          <button className="danger-item" onClick={onDelete}>删除</button>
        </div>
      )}
    </div>
  )
}

// 版本历史（页面）：只展示当前流程的专利终稿，当前版本标⭐，更早版给回退按钮。
function VersionHistoryBody({ projectId, version, reload }: {
  projectId: string; version: string; reload: () => void | Promise<void>
}) {
  const [revs, setRevs] = useState<Revision[]>([])
  const [openId, setOpenId] = useState<string | null>(null)
  const [preview, setPreview] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState('')
  const [loading, setLoading] = useState(true)
  const toast = useToast()
  const confirm = useConfirm()
  useEffect(() => {
    let alive = true
    setLoading(true)
    api.listRevisions(projectId)
      .then(d => { if (alive) setRevs((d.revisions || []).filter(r => r.has_snapshot)) })
      .catch(() => {})
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [projectId, version])
  async function toggle(rid: string) {
    if (openId === rid) { setOpenId(null); return }
    setOpenId(rid)
    if (!preview[rid]) {
      try { const d = await api.getRevision(projectId, rid); setPreview(p => ({ ...p, [rid]: d.preview || '（无预览）' })) }
      catch { setPreview(p => ({ ...p, [rid]: '（预览获取失败）' })) }
    }
  }
  async function restore(rid: string) {
    if (!(await confirm({ title: '回退版本', message: '回退到这个版本？当前内容会被这个历史版本覆盖（此次回退也会存为新版本，可再回退）。', confirmText: '回退' }))) return
    setBusy(rid)
    try { await api.restoreRevision(projectId, rid); await reload(); toast('已回退到该版本 ✓'); setOpenId(null) }
    catch (e: any) { toast('回退失败：' + e.message) }
    finally { setBusy('') }
  }
  if (loading) return <p className="muted" style={{ padding: 16 }}>加载版本历史…</p>
  return (
    <div className="verwin">
      {FINAL_HISTORY_STEPS.map(f => {
        const vs = revs.filter(r => r.stage === f.name)
        return (
          <div key={f.name} className="verwin-step">
            <div className="verwin-steptitle">
              <span><Icon name="books" /> {f.label}</span>
              <span className="muted"> · {vs.length ? `${vs.length} 个版本` : '尚无产出'}</span>
            </div>
            {vs.length === 0 && <div className="ver-none">没有更早版本</div>}
            {vs.map((v, i) => (
              <div key={v.id} className={`ver-item ${openId === v.id ? 'open' : ''}`}>
                <button className="ver-row" onClick={() => toggle(v.id)}>
                  <span className="ver-ic">{i === 0 ? <Icon name="star" size={14} /> : <Icon name="history" size={14} />}</span>
                  <span className="ver-body">
                    <b>{fmtLocal(v.created_at)}{i === 0 ? ' · 当前版本' : ''}</b>
                    <span className="ver-sub">{v.summary || v.kind}</span>
                  </span>
                  <span className="ver-caret">{openId === v.id ? '▾' : '▸'}</span>
                </button>
                {openId === v.id && (
                  <div className="ver-detail">
                    <pre className="ver-preview">{preview[v.id] ?? '加载中…'}</pre>
                    {i === 0
                      ? <span className="muted" style={{ fontSize: 12 }}>这是当前版本。</span>
                      : <button className="sm" disabled={busy === v.id} onClick={() => restore(v.id)}>
                          {busy === v.id ? '回退中…' : '↩ 回退到此版本'}
                        </button>}
                  </div>
                )}
              </div>
            ))}
            {vs.length === 1 && <div className="ver-none">没有更早版本</div>}
          </div>
        )
      })}
    </div>
  )
}

function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState<string>(() => document.documentElement.dataset.theme || 'light')
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { localStorage.setItem('theme', theme) } catch {}
  }, [theme])
  return [theme, () => setTheme(t => (t === 'dark' ? 'light' : 'dark'))]
}

// 服务状态灯：轮询 /api/health，在线绿 / 离线红 / 检测中黄。
function useHealth(): boolean | null {
  const [ok, setOk] = useState<boolean | null>(null)
  useEffect(() => {
    let alive = true
    const ping = () => api.health().then(() => alive && setOk(true)).catch(() => alive && setOk(false))
    ping()
    const t = setInterval(ping, 20000)
    return () => { alive = false; clearInterval(t) }
  }, [])
  return ok
}
