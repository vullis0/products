import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Icon, type IconName } from './Icon'

// macOS 风格系统通知：右上角滑入卡片 + 顶栏铃铛通知中心（历史收纳）。
// 取代原底部居中小条。对外保持 useToast()（收 string）兼容——84 处旧调用零改动，
// 按文案关键词自动分流 kind；新代码用 useNotify() 传结构化参数。

export type NoteKind = 'info' | 'success' | 'warn' | 'error'
export interface NoteOpts { title?: string; kind?: NoteKind; duration?: number }
export interface Note { id: number; title?: string; body: string; kind: NoteKind; ts: number; read: boolean }

// 兼容层：把裸字符串按关键词判 kind（失败/错误→error，✓/完成/已…→success，其余 info）
function inferKind(msg: string): NoteKind {
  if (/失败|错误|error|出错|无法|不能|请先|至少/i.test(msg)) return 'error'
  if (/✓|完成|已[^？?]|成功|生成|收敛/.test(msg)) return 'success'
  return 'info'
}

interface NotifyApi {
  notify: (body: string, opts?: NoteOpts) => number
  dismiss: (id: number) => void          // 从右上角卡片移除（仍留历史）
  remove: (id: number) => void           // 从历史彻底删
  markAllRead: () => void
  clearAll: () => void
  notes: Note[]                           // 全部历史（倒序由消费方处理）
  live: number[]                          // 当前在右上角显示的卡片 id
}

const NotifyCtx = createContext<NotifyApi | null>(null)
export const useNotify = (): NotifyApi => {
  const ctx = useContext(NotifyCtx)
  if (!ctx) throw new Error('useNotify must be used within NotifyProvider')
  return ctx
}

// —— 兼容旧 API：useToast() 返回 (msg:string)=>void ——
export const ToastCtx = createContext<(m: string) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

const MAX_LIVE = 4                         // 右上角同时最多显示卡片数
const AUTO_MS = 4200                       // success/info 自动消失时长

let _seq = 1

export function NotifyProvider({ children }: { children: any }) {
  const [notes, setNotes] = useState<Note[]>([])
  const [live, setLive] = useState<number[]>([])
  const timers = useRef<Map<number, ReturnType<typeof setTimeout>>>(new Map())

  const dismiss = useCallback((id: number) => {
    setLive(l => l.filter(x => x !== id))
    const t = timers.current.get(id)
    if (t) { clearTimeout(t); timers.current.delete(id) }
  }, [])

  const notify = useCallback((body: string, opts?: NoteOpts) => {
    const id = _seq++
    const kind = opts?.kind || inferKind(body)
    const note: Note = { id, title: opts?.title, body, kind, ts: Date.now(), read: false }
    setNotes(ns => [...ns, note])
    setLive(l => {
      const next = [...l, id]
      // 超出上限：最老的卡片挤出屏幕（仍在历史里）
      return next.length > MAX_LIVE ? next.slice(next.length - MAX_LIVE) : next
    })
    // success/info 自动消失；error/warn 常驻等手动关（更显眼）
    if (kind === 'success' || kind === 'info') {
      const dur = opts?.duration ?? AUTO_MS
      const t = setTimeout(() => dismiss(id), dur)
      timers.current.set(id, t)
    }
    return id
  }, [dismiss])

  // 兼容旧 toast(string)
  const toastCompat = useCallback((m: string) => { notify(m) }, [notify])

  const remove = useCallback((id: number) => {
    setNotes(ns => ns.filter(n => n.id !== id)); dismiss(id)
  }, [dismiss])
  const markAllRead = useCallback(() => setNotes(ns => ns.map(n => ({ ...n, read: true }))), [])
  const clearAll = useCallback(() => { setNotes([]); setLive([]) }, [])

  useEffect(() => () => { timers.current.forEach(t => clearTimeout(t)); timers.current.clear() }, [])

  const api = useMemo<NotifyApi>(() => ({
    notify, dismiss, remove, markAllRead, clearAll, notes, live,
  }), [notify, dismiss, remove, markAllRead, clearAll, notes, live])

  const liveNotes = live.map(id => notes.find(n => n.id === id)).filter(Boolean) as Note[]

  return (
    <NotifyCtx.Provider value={api}>
      <ToastCtx.Provider value={toastCompat}>
        {children}
        <NotifyLayer notes={liveNotes} onClose={dismiss} onPause={() => {}} />
      </ToastCtx.Provider>
    </NotifyCtx.Provider>
  )
}

const KIND_ICON: Record<NoteKind, IconName> = {
  info: 'info', success: 'check-circle', warn: 'warn', error: 'x-circle',
}

// 右上角滑入卡片层（最新在上、堆叠）
function NotifyLayer({ notes, onClose }: { notes: Note[]; onClose: (id: number) => void; onPause: () => void }) {
  if (!notes.length) return null
  return (
    <div className="ntf-layer">
      {[...notes].reverse().map(n => (
        <div key={n.id} className={`ntf-card ntf-${n.kind}`} role="status">
          <span className="ntf-ic"><Icon name={KIND_ICON[n.kind]} size={14} /></span>
          <div className="ntf-content">
            {n.title && <div className="ntf-title">{n.title}</div>}
            <div className="ntf-body">{n.body}</div>
          </div>
          <button className="ntf-x" onClick={() => onClose(n.id)} title="关闭">✕</button>
        </div>
      ))}
    </div>
  )
}

// 相对时间：刚刚 / N分钟前 / N小时前 / HH:MM
export function relTime(ts: number, now: number): string {
  const s = Math.max(0, Math.floor((now - ts) / 1000))
  if (s < 30) return '刚刚'
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
  const d = new Date(ts)
  return `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
}

// 顶栏铃铛 + 历史下拉（通知中心）。挂在始终可见的顶栏——AgentChat 在非对话视图 hidden，铃铛不能挂它里面。
// 下拉面板 Portal 到 body + fixed 定位，脱离 .topflow 的 overflow 裁切与层叠上下文（否则会被裁掉/盖住）。
export function NotifyCenter() {
  const { notes, markAllRead, clearAll, remove } = useNotify()
  const [open, setOpen] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const unread = notes.filter(n => !n.read).length

  // 打开时每 30s 刷新相对时间；点外部（铃铛+面板都不含）关闭；窗口滚动/缩放时跟随重定位
  useEffect(() => {
    if (!open) return
    const t = setInterval(() => setNow(Date.now()), 30000)
    const onDoc = (e: MouseEvent) => {
      const tgt = e.target as any
      if (ref.current?.contains(tgt) || panelRef.current?.contains(tgt)) return
      setOpen(false)
    }
    const reposition = () => {
      const btn = ref.current?.querySelector('.ntf-bell') as HTMLElement | null
      if (btn) { const r = btn.getBoundingClientRect(); setPos({ top: r.bottom + 8, right: window.innerWidth - r.right }) }
    }
    document.addEventListener('mousedown', onDoc)
    window.addEventListener('resize', reposition)
    window.addEventListener('scroll', reposition, true)
    return () => {
      clearInterval(t); document.removeEventListener('mousedown', onDoc)
      window.removeEventListener('resize', reposition); window.removeEventListener('scroll', reposition, true)
    }
  }, [open])

  function toggle() {
    const willOpen = !open
    if (willOpen) {
      const btn = ref.current?.querySelector('.ntf-bell') as HTMLElement | null
      if (btn) { const r = btn.getBoundingClientRect(); setPos({ top: r.bottom + 8, right: window.innerWidth - r.right }) }
      setNow(Date.now()); if (unread) markAllRead()
    }
    setOpen(willOpen)
  }

  return (
    <div className="ntf-center" ref={ref}>
      <button className={`ntf-bell ${open ? 'on' : ''}`} onClick={toggle} title="通知中心">
        <Icon name="bell" />{unread > 0 && <span className="ntf-dot">{unread > 99 ? '99+' : unread}</span>}
      </button>
      {open && pos && createPortal(
        <div className="ntf-panel" ref={panelRef} style={{ position: 'fixed', top: pos.top, right: pos.right }}>
          <div className="ntf-panel-head">
            <b>通知</b>
            <span className="spacer" />
            {notes.length > 0 && <button className="tiny ghost" onClick={clearAll}>清空</button>}
          </div>
          {notes.length === 0 ? (
            <div className="ntf-empty">暂无通知</div>
          ) : (
            <ul className="ntf-hist">
              {[...notes].reverse().map(n => (
                <li key={n.id} className={`ntf-hist-item ntf-${n.kind}`}>
                  <span className="ntf-ic"><Icon name={KIND_ICON[n.kind]} size={14} /></span>
                  <div className="ntf-content">
                    {n.title && <div className="ntf-title">{n.title}</div>}
                    <div className="ntf-body">{n.body}</div>
                    <div className="ntf-time">{relTime(n.ts, now)}</div>
                  </div>
                  <button className="ntf-x" onClick={() => remove(n.id)} title="删除">✕</button>
                </li>
              ))}
            </ul>
          )}
        </div>,
        document.body
      )}
    </div>
  )
}
