import { useEffect, useRef, useState } from 'react'
import { api, type AgentEntry, type AgentPending } from '../lib/api'
import { useToast } from './Toast'
import { useNotify } from './Notify'
import { Icon } from './Icon'
import { useConfirm } from './Confirm'
import { completedWorkflowView, isSuccessfulWorkflowTool } from '../lib/workflowCompletion'

// 交底书实时预览已抽到 DocPreview 组件、由 Chat 作为面板承载；此处只管对话。
const TOOL_LABEL: Record<string, React.ReactNode> = {
  refine_disclosure_field: <><Icon name="pen" /> 改写交底书</>,
  ask_user: <>❓ 提问</>,
}
const CATEGORIES = ['通用', '半导体·电路', '材料', '化学·医药', '机械·结构', '电子', '通信', '算法·技术', '生物', '能源', '其他']

// 极简 markdown 内联渲染（**粗体** + 换行），避免引重库
function mdInline(s: string): string {
  const esc = s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' } as any)[c])
  return esc.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n/g, '<br/>')
}

// 拆分思考：首句 = 进度note（常显醒目），其余 = 深度思考细节（折叠）。
// prompt 约束 agent 每轮 thinking 首句就是一句合规进度note；这里按句切开，
// 并跳过「用户问/用户要求…」这类回显句，取真正描述动作的那句作进度note。
function splitReasoning(reasoning: string): { note: string; detail: string } {
  const text = (reasoning || '').trim()
  if (!text) return { note: '', detail: '' }
  // 按句末标点/换行切成句子（保留原文用于 detail）
  const sentences: { s: string; end: number }[] = []
  const re = /[\s\S]*?([。！？.!?\n]|$)/g
  let mm: RegExpExecArray | null
  while ((mm = re.exec(text)) && mm[0]) {
    sentences.push({ s: mm[0].replace(/\n/g, ' ').trim(), end: re.lastIndex })
    if (re.lastIndex >= text.length) break
  }
  // 找第一句「非回显」的句子作进度note（跳过 用户问/用户要求/用户想… 这类）
  const isEcho = (s: string) => /^(用户(问|说|要求|想|再次|希望|提到)|这位用户|对方(问|说|要求))/.test(s)
  let idx = sentences.findIndex(x => x.s && !isEcho(x.s))
  if (idx < 0) idx = 0
  const note = (sentences[idx]?.s || text.slice(0, 60)).replace(/[。.]$/, '').trim()
  // detail = 除进度note句以外的全部（保留原始换行）
  const noteEnd = sentences[idx]?.end ?? 0
  const before = text.slice(0, sentences[idx] ? (noteEnd - sentences[idx].s.length) : 0).trim()
  const after = text.slice(noteEnd).trim()
  const detail = [before, after].filter(Boolean).join('\n').trim()
  return { note, detail }
}

// 单个思考步骤的渲染：进度note 常显（醒目一行）+ 深度思考细节可折叠。
function StepReasoning({ reasoning, stepKey, open, onToggle }: {
  reasoning: string; stepKey: string; open: boolean; onToggle: (k: string) => void
}) {
  const { note, detail } = splitReasoning(reasoning)
  if (!note) return null
  return (
    <div className="reason">
      <div className="progress-note">{note}</div>
      {detail && (
        <>
          <button className="reason-toggle" onClick={() => onToggle(stepKey)}><Icon name="brain" /> 深度思考 {open ? '▾' : '▸'}</button>
          {open && <div className="reason-body">{detail}</div>}
        </>
      )}
    </div>
  )
}

// 工具调用聚合：同名工具连续出现合并成一个 chip + 次数角标（如 ✍ 改写交底书 ×11），
// title 汇总各次 result，避免一排重复 chip 刷屏。
function aggregateTools(tools: { name: string; result: string }[]): { name: string; count: number; results: string[] }[] {
  const out: { name: string; count: number; results: string[] }[] = []
  for (const t of tools) {
    const last = out[out.length - 1]
    if (last && last.name === t.name) { last.count++; last.results.push(t.result) }
    else out.push({ name: t.name, count: 1, results: [t.result] })
  }
  return out
}

// 渲染一步里的工具 chip 行（聚合后）。
function ToolChips({ tools }: { tools: { name: string; result: string }[] }) {
  const acts = tools.filter(t => t.name !== 'get_disclosure')
  if (!acts.length) return null
  const groups = aggregateTools(acts)
  return (
    <>
      {groups.map((g, gi) => (
        <span className="tool-chip" key={gi}
          title={g.count > 1 ? `${g.count} 次：\n` + g.results.map((r, i) => `${i + 1}. ${r}`).join('\n') : g.results[0]}>
          {TOOL_LABEL[g.name] || g.name}{g.count > 1 && <span className="chip-count">×{g.count}</span>}
        </span>
      ))}
    </>
  )
}

export function AgentChat({ projectId, reload, onDocChanged, sprintNonce, onStageView, visible, canSprint, onBusyChange, onStrengthenReady }: { projectId: string; reload: () => void | Promise<void>; onDocChanged?: () => void; sprintNonce?: number; onStageView?: (v: 'search' | 'comparison') => void; visible?: boolean; canSprint?: boolean; onBusyChange?: (busy: boolean) => void; onStrengthenReady?: (fn: () => void) => void }) {
  const [entries, setEntries] = useState<AgentEntry[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [openReason, setOpenReason] = useState<Set<string>>(new Set())
  const [category, setCategory] = useState('通用')
  const [liveSteps, setLiveSteps] = useState<{ reasoning: string; tools: { name: string; result: string }[] }[]>([])
  const [elapsed, setElapsed] = useState(0)
  const elapsedTimer = useRef<ReturnType<typeof setInterval> | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const heroRef = useRef<HTMLTextAreaElement>(null)
  const barRef = useRef<HTMLTextAreaElement>(null)
  const toast = useToast()
  const { notify } = useNotify()
  const confirm = useConfirm()
  const refineNotifyRef = useRef<ReturnType<typeof setTimeout> | null>(null)  // refine 类通知节流

  // Agent 忙时通知父层：父层据此在长任务（检索/比对/新颖点）进行中轮询数据面板，
  // 让逐篇增量落库的比对结果实时长出来，而非等整个工具调用结束才刷新一次。
  useEffect(() => { onBusyChange?.(sending) }, [sending])

  useEffect(() => {
    api.agentTranscript(projectId).then(d => setEntries(d.transcript || [])).catch(() => {})
    api.getProject(projectId).then(d => setCategory(d.project?.input?.category || '通用')).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])
  function docChanged() { reload(); onDocChanged?.() }
  // 滚动到底：首次加载/切换回来时瞬时定位（不滑动）；对话进行中新增内容才平滑滚动。
  const didInitScroll = useRef(false)
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const behavior: ScrollBehavior = didInitScroll.current ? 'smooth' : 'auto'
    el.scrollTo({ top: el.scrollHeight, behavior })
    if (entries.length > 0) didInitScroll.current = true
  }, [entries.length, sending, liveSteps.length])
  // 从隐藏切回可见时（如从交底书/检索切回对话）：瞬时定位到底部，不滑动。
  useEffect(() => {
    if (!visible) return
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'auto' })
  }, [visible])
  // 输入框随内容自动长高（去掉手动拖拽下拉）：内容变化或清空后都重算高度，封顶后内部滚动。
  function fit(el: HTMLTextAreaElement | null, max: number, min = 0) {
    if (!el) return
    el.style.height = 'auto'
    el.style.height = Math.max(min, Math.min(el.scrollHeight, max)) + 'px'
  }
  useEffect(() => { fit(heroRef.current, 340); fit(barRef.current, 200) }, [input, entries.length])

  const abortRef = useRef<AbortController | null>(null)
  async function send(text: string, forceMode?: 'auto' | 'manual', retryCount = 0) {
    const t = (text || '').trim(); if (!t || sending) return
    const m = forceMode || 'auto'   // 默认 auto 连续推进（每阶段确认开关已取消）
    const isRetry = retryCount > 0
    if (!isRetry) { setInput('') }  // 首次发送才清空输入；retry 时保留，失败后用户可重发
    if (!isRetry) setEntries(e => [...e, { role: 'user', text: t }])
    setSending(true); setLiveSteps([]); setElapsed(0)
    const t0 = Date.now()
    if (elapsedTimer.current) clearInterval(elapsedTimer.current)
    elapsedTimer.current = setInterval(() => setElapsed(Math.floor((Date.now() - t0) / 1000)), 500)
    const ac = new AbortController(); abortRef.current = ac
    const collected: any[] = []          // 累积子轮，供最终提交 & onStageView 判断
    try {
      await api.agentChatStream(projectId, t, m, (ev: any) => {
        if (ev.step === 'turn') {
          const st = { reasoning: ev.reasoning || '', tools: ev.tools || [] }
          collected.push(st)
          setLiveSteps(s => [...s, st])   // 实时冒出这一子轮：思考 + 刚跑的工具
          // —— 系统通知：某工具刚跑完就发一张进展卡片 ——
          for (const tl of st.tools) {
            const res = String(tl.result || '')
            const succeeded = isSuccessfulWorkflowTool(tl)
            if (tl.name === 'run_search' && succeeded) {
              const m1 = res.match(/命中\s*(\d+)\s*篇/)
              notify(m1 ? `检索完成，命中 ${m1[1]} 篇在先专利` : '检索完成', { title: '检索', kind: 'success' })
            } else if (tl.name === 'run_comparison' && succeeded) {
              notify('逐篇撞车点比对完成', { title: '比对', kind: 'success' })
            } else if (tl.name === 'run_novelty' && succeeded) {
              const m2 = res.match(/(\d+)\s*(?:条|个)?\s*新颖点/)
              notify(m2 ? `新颖点已收敛（${m2[1]} 条）` : '新颖点已收敛', { title: '新颖点', kind: 'success' })
            } else if (tl.name === 'refine_disclosure_field' || tl.name === 'set_list_field') {
              // 交底书改写：500ms 窗口合并，防连续改写刷屏。
              // （不在此发"流程图已重生成"——前端此刻无法确认流程图真渲染成功，发了是臆测；
              //   流程图是否过时由 FlowchartEditor 的 stale 提示如实反映。）
              if (refineNotifyRef.current) clearTimeout(refineNotifyRef.current)
              refineNotifyRef.current = setTimeout(() => notify('交底书已更新', { title: '交底书', kind: 'success' }), 500)
            }
          }
        } else if (ev.step === 'done') {
          const r = ev.result || {}
          setEntries(e => [...e, { role: 'assistant', text: r.reply, steps: r.steps, pending: r.pending }])
          if (r.disclosure_changed) { docChanged() }
          if (r.pending?.question) {
            notify(r.pending.question, { title: '提问待回答', kind: 'info' })
          }
          const target = completedWorkflowView(r.steps || [])
          if (target) {
            void Promise.resolve(reload()).then(() => onStageView?.(target))
          }
        } else if (ev.step === 'error') {
          toast('对话失败：' + ev.detail)
          setEntries(e => [...e, { role: 'assistant', text: '（出错了：' + ev.detail + '）' }])
        }
      }, ac.signal)
    } catch (err: any) {
      if (err?.name === 'AbortError' || ac.signal.aborted) {
        // 暂停时：把实时思考链路归档到最后一条 entry，切换视图后仍可见
        setEntries(e => [...e, { role: 'assistant', text: '（已暂停）', steps: collected }])
      } else {
        // Network error + 完全没收到数据（collected 空）+ 还有 retry 次数 → 自动重试
        const isNetworkErr = err.message?.toLowerCase().includes('network') || err.message?.toLowerCase().includes('fetch')
        if (isNetworkErr && collected.length === 0 && retryCount < 2) {
          const delay = retryCount === 0 ? 1500 : 3000  // 第一次 1.5s，第二次 3s
          toast(`网络错误，${delay/1000} 秒后自动重试（${retryCount + 1}/2）`)
          await new Promise(r => setTimeout(r, delay))
          if (ac.signal.aborted) return  // 用户在等待期间 ESC 取消了
          setSending(false)              // 让 send 的 sending 门禁放行下一次递归调用
          return send(t, m, retryCount + 1)  // 递归重试（保留用户输入）
        }
        // 否则：失败，保留用户输入让用户手动重发
        toast('对话失败：' + err.message + '（可重新发送）')
        setEntries(e => [...e, { role: 'assistant', text: '（出错了：' + err.message + '）', steps: collected }])
        setInput(t)  // 把原消息放回输入框
      }
    } finally {
      setSending(false); abortRef.current = null; setLiveSteps([])
      if (elapsedTimer.current) { clearInterval(elapsedTimer.current); elapsedTimer.current = null }
    }
  }
  // ESC：中止在途的对话/思考，并把焦点交回输入框继续打字。
  function pause() {
    if (abortRef.current) { abortRef.current.abort(); abortRef.current = null }
    setSending(false)
    setTimeout(() => { (barRef.current || heroRef.current)?.focus() }, 0)
  }
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && abortRef.current) { e.preventDefault(); pause() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const SPRINT_MSG = '请从当前进度开始，自动完成后续流水线：检索 → 逐篇对比 → 收敛新颖点 → 用这些洞察优化交底书的技术措辞（最接近现有技术/技术问题/创新点/有益效果），形成一份专业的技术交底书。注意交底书是发明人视角的技术描述，不要把公开号、撞车表、"检索到N篇"这类检索报告用语写进正文。中途只在必须我拍板或信息不足时才停下问我。'
  function runSprint() {
    if (sending) return
    send(SPRINT_MSG, 'auto')
  }
  // ⚡一键生成：父层点击后 sprintNonce 自增 → 触发一次自动冲刺（跳过初始 0）
  const lastSprint = useRef(0)
  useEffect(() => {
    const n = sprintNonce || 0
    if (n > 0 && n !== lastSprint.current) { lastSprint.current = n; runSprint() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sprintNonce])
  // 🔧 据自评补强：读可专利性扣分项 + 交底书 ［待填写］ → 逐一 ask_user 追问缺失细节 → 融入 → 重评。
  const STRENGTHEN_MSG = '请据可专利性自评补强这份交底书：先用 get_patentability 看五维扣分项与每维的 fixes，再用 get_disclosure 找出正文里所有 ［待填写：…］；把它们收敛成【按对可专利性影响排序】的具体问题，用 ask_user【一次只问一个】向我追问缺失的具体细节（如磁体数量/极性布局/磁力范围、杯底元件材质与规格、温度阈值/PWM 参数、对比实验数据等）。我回答后就用 refine_disclosure_field（列表字段整表用 items）把答案融进对应字段；我确实答不上来的保留 ［待填写］ 占位、绝不编造。逐项补完后重新自评，让我看到分数因真实补强而变化。'
  function runStrengthen() {
    if (sending) return
    send(STRENGTHEN_MSG, 'manual')
  }
  // 注册补强回调给父组件（Chat.tsx），按钮点击时直接调用、避免 nonce 刷新丢失问题
  useEffect(() => {
    onStrengthenReady?.(runStrengthen)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sending])  // sending 变化时更新闭包，确保 runStrengthen 总能读到最新 sending 状态
  async function resetConv() {
    // 二次确认：清空不可逆（对话记录会删除），防误点
    if (!(await confirm({ title: '清空对话', message: '确定清空当前对话记录吗？此操作不可撤销。交底书内容不受影响。', confirmText: '清空', danger: true }))) return
    try { await api.agentReset(projectId) } catch {}
    setEntries([]); setOpenReason(new Set()); toast('对话已清空（交底书内容不受影响）')
  }
  function toggleReason(k: string) {
    setOpenReason(s => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n })
  }
  function changeCategory(c: string) {
    setCategory(c)
    api.setCategory(projectId, c).then(() => toast('分类已设为「' + c + '」')).catch(() => {})
  }
  async function pickMaterial(f: File | undefined) {
    if (!f || sending) return
    setEntries(e => [...e, { role: 'user', text: `📎 上传材料《${f.name}》` }])
    setSending(true)
    const ac = new AbortController(); abortRef.current = ac
    try {
      const r = await api.agentUpload(projectId, f, 'auto', ac.signal)
      setEntries(e => [...e, { role: 'assistant', text: r.reply, steps: r.steps, pending: r.pending }])
      if (r.disclosure_changed) { docChanged() }
    } catch (err: any) {
      if (err?.name === 'AbortError' || ac.signal.aborted) {
        setEntries(e => [...e, { role: 'assistant', text: '（已暂停）' }])
      } else {
        toast('材料处理失败：' + err.message)
        setEntries(e => [...e, { role: 'assistant', text: '（材料处理失败：' + err.message + '）' }])
      }
    } finally { setSending(false); abortRef.current = null; if (fileRef.current) fileRef.current.value = '' }
  }

  // 优化 prompt：点击即优化，完成后发通知反馈。用 execCommand 替换文本，使原生 Cmd+Z 可回退。
  const optRef = useRef(false)
  async function optimizeInput() {
    const t = (input || '').trim()
    if (!t || sending || optRef.current) return
    optRef.current = true
    let opt = ''
    let failed = false
    try { const r = await api.optimizePrompt(projectId, t); opt = (r.optimized || '').trim() }
    catch { opt = ''; failed = true } finally { optRef.current = false }
    if (!opt || opt === t) {
      notify(failed ? '优化失败，请稍后重试' : '需求已足够清晰，无需优化', { title: '优化', kind: failed ? 'error' : 'info' })
      return
    }
    const el = barRef.current || heroRef.current
    if (el) {
      el.focus(); el.select()
      const ok = document.execCommand && document.execCommand('insertText', false, opt)
      if (!ok) setInput(opt)   // 降级：无原生撤销
      fit(el, el === heroRef.current ? 340 : 200)
    } else setInput(opt)
    notify('需求已优化：更清晰、聚焦交底书（Cmd+Z 可撤销）', { title: '优化', kind: 'success' })
  }

  const last = entries[entries.length - 1]
  const lastPending = last?.role === 'assistant' ? last.pending : null

  return (
    <div className="agent-wrap">
      <input ref={fileRef} type="file" accept=".pdf,.docx,.md,.markdown,.txt,.xlsx" style={{ display: 'none' }}
        onChange={e => pickMaterial(e.target.files?.[0])} />
      <div className="agent-main">
        <div className="agent-head">
          <b className="agent-title"><Icon name="chat" /> 对话</b>
          <span className="spacer" />
          <select className="agent-cat" value={category} onChange={e => changeCategory(e.target.value)} title="技术分类：影响检索方向/对比维度/用词">
            {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
          </select>
          {entries.length > 0 && <button className="tiny ghost" onClick={resetConv}>清空</button>}
        </div>

        {entries.length === 0 ? (
          <div className="agent-empty">
            <div className="agent-empty-inner">
              <div className="agent-empty-title">描述你的发明，我来帮你做成一份合格的交底书</div>
              <div className="agent-empty-sub">技术问题 + 方案 + 创新点即可；缺什么我会一个一个问你。也可点 ＋ 上传一份材料（PDF/DOCX/MD/TXT），我读完帮你整理。</div>
              <div className="input-box hero">
                <textarea ref={heroRef} autoFocus value={input} onChange={e => setInput(e.target.value)}
                  placeholder="⌘↵ 发送"
                  onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(input) }} />
                <div className="input-tools">
                  <button className="tool-btn" disabled={sending} onClick={() => fileRef.current?.click()}
                    title="上传文件（PDF/DOCX/MD/TXT），我读完帮你整理"><Icon name="paperclip" /></button>
                  <button className="tool-btn opt" disabled={sending || !input.trim()} onClick={optimizeInput}
                    title="优化：清晰化·结构化·专业化你的需求（Cmd+Z 撤销）"><Icon name="sparkles" /></button>
                  <span className="spacer" />
                  <button className="tool-btn send" disabled={sending || !input.trim()} onClick={() => send(input)} title="开始（⌘↵）">➤</button>
                </div>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="agent-scroll" ref={scrollRef}>
              {entries.map((e, i) => e.role === 'user' ? (
                <div className="agent-msg user" key={i}><div className="bubble">{e.text}</div></div>
              ) : (
                <div className="agent-msg asst" key={i}>
                  {(e.steps || []).map((s, si) => {
                    const k = `${i}:${si}`
                    const acts = s.tools.filter(t => t.name !== 'get_disclosure')
                    if (!s.reasoning && acts.length === 0) return null
                    return (
                      <div className="asst-step" key={si}>
                        {s.reasoning && <StepReasoning reasoning={s.reasoning} stepKey={k} open={openReason.has(k)} onToggle={toggleReason} />}
                        <ToolChips tools={s.tools} />
                      </div>
                    )
                  })}
                  {e.text && <div className="bubble" dangerouslySetInnerHTML={{ __html: mdInline(e.text) }} />}
                  {e.pending && <PendingQ pending={e.pending} disabled={sending} onPick={send} />}
                </div>
              ))}
              {sending && (
                <div className="agent-msg asst">
                  {liveSteps.map((s, si) => {
                    const acts = s.tools.filter(t => t.name !== 'get_disclosure')
                    if (!s.reasoning && acts.length === 0) return null
                    const k = `live:${si}`
                    return (
                      <div className="asst-step" key={si}>
                        {s.reasoning && <StepReasoning reasoning={s.reasoning} stepKey={k} open={openReason.has(k)} onToggle={toggleReason} />}
                        <ToolChips tools={s.tools} />
                      </div>
                    )
                  })}
                  <button className="bubble thinking" onClick={pause} title="点击或按 ESC 暂停">
                    {liveSteps.length > 0 ? `思考中…已推进 ${liveSteps.length} 步 · ${elapsed}s` : `思考中… ${elapsed}s`}（点击暂停）
                  </button>
                </div>
              )}
            </div>

            {/* 交底书成熟、尚未检索时，递出一键冲刺快捷动作（替代原顶栏「⚡ 一键生成」入口） */}
            {canSprint && !sending && !lastPending && entries.length > 0 && (
              <button className="sprint-cta" onClick={runSprint} title="从当前进度自动跑完：检索 → 逐篇比对 → 收敛新颖点 → 用洞察优化交底书措辞">
                ▶ 交底书已齐备，接着自动跑完 检索 → 比对 → 新颖点
              </button>
            )}

            {/* 输入区常驻：即使 agent 在等提问回答（pending），也可直接输入新内容跳过提问，不锁对话 */}
            <div className="agent-input">
              <div className="input-box">
                <textarea ref={barRef} rows={1} value={input} onChange={e => setInput(e.target.value)}
                  placeholder="⌘↵ 发送"
                  onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(input) }} />
                <div className="input-tools">
                  <button className="tool-btn" disabled={sending} onClick={() => fileRef.current?.click()} title="上传文件"><Icon name="paperclip" /></button>
                  <button className="tool-btn opt" disabled={sending || !input.trim()} onClick={optimizeInput}
                    title="优化：清晰化·结构化·专业化你的需求（Cmd+Z 撤销）"><Icon name="sparkles" /></button>
                  <span className="spacer" />
                  <button className="tool-btn send" disabled={sending || !input.trim()} onClick={() => send(input)} title="发送（⌘↵）">➤</button>
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

// 自定义回答输入框：每个 pending 问题各自持有自己的草稿（keyed by 消息索引），
// 互不串扰——修掉原来共用一个全局 custom state、导致所有提问框显示同一段文本的问题。
function PendingQ({ pending, disabled, onPick }: {
  pending: AgentPending; disabled: boolean; onPick: (t: string) => void
}) {
  const [draft, setDraft] = useState('')
  const submit = () => { const t = draft.trim(); if (!t) return; setDraft(''); onPick(t) }
  return (
    <div className="pending-q">
      <div className="pq-question">{pending.question}</div>
      <div className="pq-opts">
        {pending.options.map((o, i) => <button key={i} className="pq-opt" disabled={disabled} onClick={() => onPick(o)}>{o}</button>)}
      </div>
      {pending.allow_custom && (
        <div className="pq-custom">
          <input value={draft} placeholder="或自己填…" disabled={disabled}
            onChange={e => setDraft(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') submit() }} />
          <button className="tiny" disabled={disabled || !draft.trim()} onClick={submit}>提交</button>
        </div>
      )}
    </div>
  )
}
