// 比对界面长任务（优化措辞/单篇对比/一键比对）的进行中状态存储。
// 脱离 React 组件生命周期存活——Comparison 组件切页会卸载重建（Chat.tsx 里 key={view}），
// 本地 useState 会丢；这里按 projectId 键存模块级状态，组件挂载时读回、恢复按钮态/进度。
// 完成通知走注册进来的 notify 回调（由常驻的 Chat 提供），切页也能收到。

export interface BatchState { on: boolean; done: number; total: number }
export interface TaskState {
  finalizing: boolean          // 完成比对→优化交底书措辞
  comparing: boolean           // 单篇/自动对比"抓全文中…"
  batch: BatchState            // 一键比对全部进度
}

type NoteKind = 'info' | 'success' | 'warn' | 'error'
type NotifyFn = (body: string, opts?: { title?: string; kind?: NoteKind }) => void

const EMPTY: TaskState = { finalizing: false, comparing: false, batch: { on: false, done: 0, total: 0 } }

const store = new Map<string, TaskState>()
const subs = new Map<string, Set<(s: TaskState) => void>>()
let notifyFn: NotifyFn | null = null   // 由 Chat 注册的常驻通知发射器

export function getTaskState(pid: string): TaskState {
  return store.get(pid) || EMPTY
}

export function setTaskState(pid: string, patch: Partial<TaskState>): void {
  const cur = store.get(pid) || EMPTY
  const next: TaskState = { ...cur, ...patch }
  store.set(pid, next)
  const set = subs.get(pid)
  if (set) for (const cb of set) { try { cb(next) } catch { /* ignore */ } }
}

export function subscribe(pid: string, cb: (s: TaskState) => void): () => void {
  let set = subs.get(pid)
  if (!set) { set = new Set(); subs.set(pid, set) }
  set.add(cb)
  return () => { set!.delete(cb); if (!set!.size) subs.delete(pid) }
}

// Chat（常驻）注册通知发射器；任务完成时由 taskbus 直接发通知，不依赖已卸载的 Comparison。
export function registerNotifier(fn: NotifyFn | null): void { notifyFn = fn }
export function taskNotify(body: string, opts?: { title?: string; kind?: NoteKind }): void {
  if (notifyFn) notifyFn(body, opts)
}
