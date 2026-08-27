import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type StageName, type Citation, type Annotation, type Question } from '../lib/api'
import { stageSpec, type FieldSpec } from '../lib/stages'
import { Icon } from './Icon'
import { RichField } from './RichField'
import { DocumentView } from './DocumentView'
import { FinalDraftView, type FinalDraftUpdate } from './FinalDraftView'
import { FinalCompliancePanel } from './FinalCompliancePanel'
import { Comparison } from '../pages/Comparison'
import { SearchPanel, SearchSourceBar } from './SearchPanel'
import { useToast } from './Toast'
import { useConfirm } from './Confirm'
import type {
  FinalComplianceIssue,
  FinalComplianceReport,
  FinalPatentDraftPayload,
} from '../lib/finalCompliance'
import { formalExportState } from '../lib/finalCompliance'
import {
  balanceCitationRows,
  citationReasonLabel,
  partitionCitations,
  planCitationMove,
  removeActionForCitation,
} from '../lib/citationSelection'

type View = 'form' | 'doc'

interface MutableBusyRef {
  current: boolean
}

export interface SerialTaskQueue {
  enqueue<T>(task: () => Promise<T> | T): Promise<T>
  whenIdle(): Promise<void>
}

export function createSerialTaskQueue(): SerialTaskQueue {
  let tail: Promise<void> = Promise.resolve()

  return {
    enqueue<T>(task: () => Promise<T> | T): Promise<T> {
      const result = tail.then(task)
      tail = result.then(() => undefined, () => undefined)
      return result
    },
    whenIdle(): Promise<void> {
      return tail
    },
  }
}

interface ProjectFinalWriteEntry {
  queue: SerialTaskQueue
  refs: number
  lastSave: Promise<void>
  lastSaveError: unknown | null
  cleanupVersion: number
  acknowledgedPayload: unknown | null
  acknowledgedVersion: number
  pendingPayload: unknown | null
  pendingVersion: number
  activeSaveCount: number
  evictable: boolean
  lastTouched: number
}

const projectFinalWriteRegistry = new Map<string, ProjectFinalWriteEntry>()
const MAX_IDLE_FINAL_WRITE_ENTRIES = 32

function evictIdleProjectQueues() {
  const idleEntries = [...projectFinalWriteRegistry.entries()]
    .filter(([, entry]) => entry.refs === 0 && entry.evictable && entry.pendingPayload === null)
    .sort((left, right) => left[1].lastTouched - right[1].lastTouched)
  const excess = projectFinalWriteRegistry.size - MAX_IDLE_FINAL_WRITE_ENTRIES
  if (excess <= 0) return
  idleEntries.slice(0, excess).forEach(([projectId]) => projectFinalWriteRegistry.delete(projectId))
}

function projectFinalWriteEntry(projectId: string): ProjectFinalWriteEntry {
  let entry = projectFinalWriteRegistry.get(projectId)
  if (!entry) {
    entry = {
      queue: createSerialTaskQueue(),
      refs: 0,
      lastSave: Promise.resolve(),
      lastSaveError: null,
      cleanupVersion: 0,
      acknowledgedPayload: null,
      acknowledgedVersion: 0,
      pendingPayload: null,
      pendingVersion: 0,
      activeSaveCount: 0,
      evictable: false,
      lastTouched: Date.now(),
    }
    projectFinalWriteRegistry.set(projectId, entry)
  }
  entry.lastTouched = Date.now()
  return entry
}

function scheduleProjectQueueCleanup(projectId: string, entry: ProjectFinalWriteEntry) {
  const version = ++entry.cleanupVersion
  entry.evictable = false
  queueMicrotask(() => {
    void entry.queue.whenIdle().then(() => {
      if (
        entry.refs === 0
        && entry.cleanupVersion === version
        && projectFinalWriteRegistry.get(projectId) === entry
      ) {
        entry.evictable = true
        entry.lastTouched = Date.now()
        evictIdleProjectQueues()
      }
    })
  })
}

export function getProjectFinalWriteQueue(projectId: string): SerialTaskQueue {
  const entry = projectFinalWriteEntry(projectId)
  if (entry.refs === 0) scheduleProjectQueueCleanup(projectId, entry)
  return entry.queue
}

function retainProjectFinalWriteQueue(projectId: string): () => void {
  const entry = projectFinalWriteEntry(projectId)
  entry.refs += 1
  entry.cleanupVersion += 1
  entry.evictable = false
  let released = false
  return () => {
    if (released) return
    released = true
    entry.refs = Math.max(0, entry.refs - 1)
    if (entry.refs === 0) scheduleProjectQueueCleanup(projectId, entry)
  }
}

function acknowledgeProjectFinalPayload<T>(entry: ProjectFinalWriteEntry, payload: T) {
  entry.acknowledgedPayload = payload
  entry.acknowledgedVersion += 1
  entry.lastTouched = Date.now()
}

export interface AcknowledgedFinalPayload<T> {
  payload: T
  version: number
}

export interface PendingFinalPayload<T> {
  payload: T
  version: number
}

export function getProjectFinalAcknowledgedPayload<T>(projectId: string): AcknowledgedFinalPayload<T> | null {
  const entry = projectFinalWriteRegistry.get(projectId)
  if (!entry || entry.acknowledgedPayload === null) return null
  entry.lastTouched = Date.now()
  return { payload: entry.acknowledgedPayload as T, version: entry.acknowledgedVersion }
}

export function getProjectFinalPendingPayload<T>(projectId: string): PendingFinalPayload<T> | null {
  const entry = projectFinalWriteRegistry.get(projectId)
  if (!entry || entry.pendingPayload === null) return null
  entry.lastTouched = Date.now()
  return { payload: entry.pendingPayload as T, version: entry.pendingVersion }
}

export function enqueueProjectFinalPayloadSave<T>(
  projectId: string,
  payload: T,
  savePayload: (payload: T) => Promise<void>,
): Promise<number> {
  const entry = projectFinalWriteEntry(projectId)
  entry.evictable = false
  entry.activeSaveCount += 1
  const save = entry.queue.enqueue(async () => {
    try {
      await savePayload(payload)
      acknowledgeProjectFinalPayload(entry, payload)
      entry.pendingPayload = null
      entry.lastSaveError = null
      return entry.acknowledgedVersion
    } catch (error) {
      entry.pendingPayload = payload
      entry.pendingVersion += 1
      entry.lastSaveError = error
      throw error
    } finally {
      entry.activeSaveCount = Math.max(0, entry.activeSaveCount - 1)
    }
  })
  entry.lastSave = save.then(() => undefined, () => undefined)
  void save.catch(() => undefined)
  if (entry.refs === 0) scheduleProjectQueueCleanup(projectId, entry)
  return save
}

export function enqueueProjectFinalMutation<T>(
  projectId: string,
  task: () => Promise<T> | T,
): Promise<T> {
  const entry = projectFinalWriteEntry(projectId)
  entry.evictable = false
  const mutation = entry.queue.enqueue(task)
  void mutation.catch(() => undefined)
  if (entry.refs === 0) scheduleProjectQueueCleanup(projectId, entry)
  return mutation
}

export function isProjectFinalReadCurrent<T>(
  projectId: string,
  payload: T,
  acknowledgedVersion: number,
  hasLocalPending: boolean,
): boolean {
  const entry = projectFinalWriteRegistry.get(projectId)
  return Boolean(
    entry
    && !hasLocalPending
    && entry.pendingPayload === null
    && entry.activeSaveCount === 0
    && entry.acknowledgedVersion === acknowledgedVersion
    && entry.acknowledgedPayload === payload,
  )
}

export async function waitForProjectFinalSaves(projectId: string): Promise<void> {
  const entry = projectFinalWriteEntry(projectId)
  await entry.lastSave
  await entry.queue.whenIdle()
  if (entry.lastSaveError !== null || entry.pendingPayload !== null) {
    throw entry.lastSaveError ?? new Error('终稿存在未保存修改')
  }
}

export interface PendingSaveController<T> {
  mark(payload: T): void
  take(): T | null
  restore(payload: T): void
  hasPending(): boolean
}

export function createPendingSaveController<T>(): PendingSaveController<T> {
  let pending = false
  let payload: T
  return {
    mark(next: T) {
      payload = next
      pending = true
    },
    take() {
      if (!pending) return null
      pending = false
      return payload
    },
    restore(failedPayload: T) {
      if (pending) return
      payload = failedPayload
      pending = true
    },
    hasPending() {
      return pending
    },
  }
}

export async function requirePendingFinalSaveFlushed<T>(
  pending: PendingSaveController<T>,
  savePayload: (payload: T) => Promise<void>,
  waitForWrites: () => Promise<void>,
): Promise<boolean> {
  const pendingPayload = pending.take()
  try {
    if (pendingPayload !== null) await savePayload(pendingPayload)
    await waitForWrites()
    return true
  } catch {
    if (pendingPayload !== null) pending.restore(pendingPayload)
    return false
  }
}

export type RequiredFinalActionResult<T> =
  | { executed: false }
  | { executed: true; value: T }

export async function runAfterRequiredFinalSave<T>(
  requireFlushed: () => Promise<boolean>,
  action: () => Promise<T> | T,
): Promise<RequiredFinalActionResult<T>> {
  if (!await requireFlushed()) return { executed: false }
  return { executed: true, value: await action() }
}

export type ReplacingFinalMutationAttempt<T> =
  | { status: 'blocked' }
  | { status: 'replaced'; value: T }
  | { status: 'ambiguous'; error: unknown }

export async function runReplacingFinalMutationAttempt<T>(
  requireFlushed: () => Promise<boolean>,
  mutate: () => Promise<T>,
): Promise<ReplacingFinalMutationAttempt<T>> {
  if (!await requireFlushed()) return { status: 'blocked' }
  try {
    return { status: 'replaced', value: await mutate() }
  } catch (error) {
    return { status: 'ambiguous', error }
  }
}

export interface FinalHydrationResult<T> {
  payload: T
  source: 'remote' | 'fallback' | 'pending'
}

export async function hydrateAfterWrites<T>(
  queue: SerialTaskQueue,
  fetchStage: () => Promise<T>,
  fallback: () => T | null,
  pending: () => T | null = () => null,
): Promise<FinalHydrationResult<T>> {
  return queue.enqueue(async () => {
    const unsavedPayload = pending()
    if (unsavedPayload !== null) return { payload: unsavedPayload, source: 'pending' }
    try {
      return { payload: await fetchStage(), source: 'remote' }
    } catch (error) {
      const safePayload = fallback()
      if (safePayload !== null) return { payload: safePayload, source: 'fallback' }
      throw error
    }
  })
}

export type FinalHydrationAttempt<T> =
  | { status: 'ready'; value: T; controlsDisabled: false; retryAvailable: false }
  | { status: 'error'; error: unknown; controlsDisabled: true; retryAvailable: true }

export async function runFinalHydrationAttempt<T>(
  flushWrites: () => Promise<boolean>,
  hydrate: () => Promise<T>,
): Promise<FinalHydrationAttempt<T>> {
  try {
    if (!await flushWrites()) throw new Error('终稿自动保存失败，请重试同步')
    return {
      status: 'ready',
      value: await hydrate(),
      controlsDisabled: false,
      retryAvailable: false,
    }
  } catch (error) {
    return { status: 'error', error, controlsDisabled: true, retryAvailable: true }
  }
}

export interface LatestOnlyRunner {
  run<T>(request: () => Promise<T>, apply: (value: T) => void): Promise<{ value: T; applied: boolean }>
  invalidate(): void
}

export function createLatestOnlyRunner(): LatestOnlyRunner {
  let requestToken = 0
  let active = true
  return {
    async run<T>(request: () => Promise<T>, apply: (value: T) => void) {
      const token = ++requestToken
      const value = await request()
      const applied = active && token === requestToken
      if (applied) apply(value)
      return { value, applied }
    },
    invalidate() {
      active = false
      requestToken += 1
    },
  }
}

export function resolveFinalFiguresAfterRefresh<T>(
  current: T[],
  outcome: { ok: true; figures: T[] } | { ok: false },
): T[] {
  return outcome.ok ? outcome.figures : current
}

export async function runFinalPrimaryActionSequence(
  queue: SerialTaskQueue,
  requireFlushed: () => Promise<boolean>,
  action: () => void | Promise<void>,
  synchronize: () => Promise<void>,
): Promise<boolean> {
  const result = await runAfterRequiredFinalSave(
    requireFlushed,
    () => queue.enqueue(() => Promise.resolve(action())),
  )
  if (!result.executed) return false
  await synchronize()
  return true
}

export function tryAcquireBusy(ref: MutableBusyRef): boolean {
  if (ref.current) return false
  ref.current = true
  return true
}

export function releaseBusy(ref: MutableBusyRef): void {
  ref.current = false
}

export function resolveFormalExportUrl(report: FinalComplianceReport | null, exportUrl: string): string | null {
  return formalExportState(report).blocked ? null : exportUrl
}

// The three-column stage editor (left: AI questions · center: document +
// inline refine · right: annotations + citations), extracted so it can be
// hosted inside a full-screen overlay from the chat shell. Self-manages busy
// and auto-save. `primaryAction` renders a prominent button in the head
// (e.g. "提交交底书 · 开始检索" / "对比完成 · 生成终稿").

// 右栏快速定位：在右栏滚动容器(.side)内滚到目标面板，并扣掉 sticky 定位条高度，避免被挡。
function railJump(id: string) {
  const el = document.getElementById(id)
  if (!el) return
  const box = el.closest('.side') as HTMLElement | null
  if (!box) { el.scrollIntoView({ behavior: 'smooth', block: 'start' }); return }
  const bar = box.querySelector('.rail-jump') as HTMLElement | null
  const offset = (bar?.offsetHeight || 0) + 8
  const top = box.scrollTop + (el.getBoundingClientRect().top - box.getBoundingClientRect().top) - offset
  box.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
}

export function StageEditor({
  projectId, stage, stageData, citations, reload, primaryAction, onLocate, refreshNonce,
}: {
  projectId: string
  stage: StageName
  stageData: any
  citations: Citation[]
  reload: () => Promise<void> | void
  primaryAction?: { label: string; onClick: () => void | Promise<void>; disabled?: boolean }
  onLocate?: (t: { scope: 'draft' | 'patent'; cid?: string; quote: string }) => void
  refreshNonce?: number   // 每次刷新自增，作数据面板重拉依赖
}) {
  const spec = stageSpec(stage)
  const [view, setView] = useState<View>('doc')
  // 自评/批注「定位」目标（滚动高亮）
  const [locate, setLocate] = useState<{ field: string; quote: string; nonce: number } | null>(null)
  // search-source selection lives here so it can render as a top bar (above the columns)
  const [searchProvider, setSearchProvider] = useState<'cnipa' | 'anysearch'>('anysearch')
  const [searchCnOnly, setSearchCnOnly] = useState(true)
  const [busy, setBusy] = useState(false)
  const [payload, setPayload] = useState<any>(stageData.payload)
  const [hydrating, setHydrating] = useState(stage === 'final_draft')
  const [hydrationBlocked, setHydrationBlocked] = useState(false)
  const [hydrationRetryNonce, setHydrationRetryNonce] = useState(0)
  const [hydrationError, setHydrationError] = useState<string | null>(null)
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved'>('idle')
  const [annos, setAnnos] = useState<Annotation[]>([])
  const [pendingAnno, setPendingAnno] = useState<{ field: string; quote: string } | null>(null)
  const [pendingRefine, setPendingRefine] = useState<{ field: string; listIndex?: number; label: string } | null>(null)
  const [questions, setQuestions] = useState<Question[]>([])
  const [finalReport, setFinalReport] = useState<FinalComplianceReport | null>(null)
  const [finalFigures, setFinalFigures] = useState<{ index: number; name: string; url: string; editable?: boolean }[]>([])
  const [locateFinalIssue, setLocateFinalIssue] = useState<FinalComplianceIssue | null>(null)
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pendingFinalSave = useRef<PendingSaveController<any>>(createPendingSaveController())
  const complianceReads = useRef<LatestOnlyRunner>(createLatestOnlyRunner())
  const figureReads = useRef<LatestOnlyRunner>(createLatestOnlyRunner())
  const latestPayload = useRef<any>(stageData.payload)
  const hydratedFinalInput = useRef<{ projectId: string; stageData: any } | null>(null)
  const hydratingRef = useRef(stage === 'final_draft')
  const hydrationBlockedRef = useRef(false)
  const hydrationRetryRequested = useRef(false)
  const authoritativeHydrationRequired = useRef(false)
  const finalDraftCommitter = useRef<() => Promise<boolean>>(async () => true)
  const busyRef = useRef(false)
  const mounted = useRef(false)
  const editorContext = useRef(`${projectId}:${stage}`)
  const autoRan = useRef(false)
  const toast = useToast()
  const finalInputChanged = hydratedFinalInput.current?.projectId !== projectId
    || hydratedFinalInput.current?.stageData !== stageData
  const finalHydrationPending = stage === 'final_draft'
    && (hydrating || (!hydrationBlocked && finalInputChanged))

  editorContext.current = `${projectId}:${stage}`
  hydratingRef.current = finalHydrationPending
  hydrationBlockedRef.current = hydrationBlocked

  const registerFinalDraftCommitter = useCallback((committer: (() => Promise<boolean>) | null) => {
    finalDraftCommitter.current = committer ?? (async () => true)
  }, [])

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    if (stage === 'final_draft') return
    latestPayload.current = stageData.payload
    setPayload(stageData.payload)
    setSaveState('idle')
    setHydrating(false)
    setHydrationBlocked(false)
    hydrationBlockedRef.current = false
    hydrationRetryRequested.current = false
    authoritativeHydrationRequired.current = false
    setHydrationError(null)
    hydratedFinalInput.current = null
  }, [stage, stageData])
  useEffect(() => {
    if (stage !== 'final_draft') return
    pendingFinalSave.current = createPendingSaveController()
    const releaseQueue = retainProjectFinalWriteQueue(projectId)
    return () => {
      clearScheduledSave()
      const pending = pendingFinalSave.current.take()
      if (pending !== null) {
        const save = enqueueProjectFinalPayloadSave(projectId, pending, async payload => {
          await api.saveStage(projectId, 'final_draft', payload)
        })
        void save.catch(() => undefined)
      }
      releaseQueue()
    }
    // clearScheduledSave only touches the debounce timer owned by this editor instance.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, stage])
  useEffect(() => {
    api.listAnnotations(projectId, stage).then(d => setAnnos(d.annotations)).catch(() => {})
    // 澄清问题改为「按需」：只回填已存在的，不再自动生成（产品定位：上传即完整交底书）。
    api.listQuestions(projectId, stage).then(d => setQuestions(d.questions)).catch(() => {})
  }, [projectId, stage, stageData])

  useEffect(() => {
    if (stage !== 'final_draft') {
      complianceReads.current.invalidate()
      figureReads.current.invalidate()
      setHydrating(false)
      setHydrationBlocked(false)
      hydrationBlockedRef.current = false
      hydrationRetryRequested.current = false
      authoritativeHydrationRequired.current = false
      setHydrationError(null)
      setFinalReport(null)
      setFinalFigures([])
      setLocateFinalIssue(null)
      return
    }
    let cancelled = false
    const complianceRunner = createLatestOnlyRunner()
    const figureRunner = createLatestOnlyRunner()
    complianceReads.current = complianceRunner
    figureReads.current = figureRunner
    hydratingRef.current = true
    hydrationBlockedRef.current = false
    setHydrating(true)
    setHydrationBlocked(false)
    setHydrationError(null)
    setFinalReport(null)
    setFinalFigures([])
    ;(async () => {
      const retrySharedWrites = hydrationRetryRequested.current
      hydrationRetryRequested.current = false
      const requireAuthoritativePayload = authoritativeHydrationRequired.current
      const entry = projectFinalWriteEntry(projectId)
      const attempt = await runFinalHydrationAttempt(
        () => requireFinalSaveFlushed(retrySharedWrites),
        () => hydrateAfterWrites(
          entry.queue,
          async () => (await api.getStage(projectId, 'final_draft')).payload as FinalPatentDraftPayload,
          () => requireAuthoritativePayload
            ? null
            : getProjectFinalAcknowledgedPayload<FinalPatentDraftPayload>(projectId)?.payload ?? null,
          () => requireAuthoritativePayload
            ? null
            : getProjectFinalPendingPayload<FinalPatentDraftPayload>(projectId)?.payload ?? null,
        ),
      )
      if (cancelled) return
      if (attempt.status === 'error') {
        const detail = attempt.error instanceof Error ? attempt.error.message : '请重试'
        hydratingRef.current = false
        hydrationBlockedRef.current = true
        setHydrating(false)
        setHydrationBlocked(true)
        setHydrationError(`终稿同步失败：${detail}`)
        toast(`终稿同步失败：${detail}`)
        return
      }
      const hydrated = attempt.value
      if (hydrated.source === 'remote') acknowledgeProjectFinalPayload(entry, hydrated.payload)
      latestPayload.current = hydrated.payload
      if (hydrated.source === 'pending') {
        pendingFinalSave.current.mark(hydrated.payload)
        setHydrationError('已恢复上次未保存修改，下一操作将先重试保存')
      } else setHydrationError(null)
      hydratedFinalInput.current = { projectId, stageData }
      setPayload(hydrated.payload)
      setSaveState('idle')
      hydratingRef.current = false
      hydrationBlockedRef.current = false
      authoritativeHydrationRequired.current = false
      setHydrating(false)
      setHydrationBlocked(false)
      await Promise.all([
        refreshFinalCompliance(true, complianceRunner),
        refreshFinalFigures(true, figureRunner),
      ])
    })()
    return () => {
      cancelled = true
      complianceRunner.invalidate()
      figureRunner.invalidate()
    }
    // toast is provided by context and is intentionally not a reload dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, stage, stageData, hydrationRetryNonce])

  // Open = auto-produce a first draft（不再自动追加澄清问题）。仅在 not_started 时生成 v1 草稿。
  useEffect(() => {
    if (autoRan.current) return
    if (finalHydrationPending || hydrationBlocked) return
    if (stage === 'final_draft' && pendingFinalSave.current.hasPending()) return
    if (stageData.status === 'not_started' && ['intake', 'disclosure', 'final_draft'].includes(stage)) {
      autoRan.current = true
      ;(async () => {
        if (!beginRemoteWork()) return
        try {
          let result: { payload: any }
          if (stage === 'final_draft') {
            const queued = await enqueueReplacingFinalMutation(() => api.runStage(projectId, stage))
            if (queued.status === 'blocked') return
            if (queued.status === 'ambiguous') {
              markReplacingMutationAmbiguous(queued.error)
              return
            }
            result = queued.value
          } else result = await api.runStage(projectId, stage)
          if (stage === 'final_draft') replaceFinalPayload(result.payload)
          await reload()
          if (stage === 'final_draft') {
            await refreshFinalFigures()
            await refreshFinalCompliance()
          }
        }
        catch {
          // A response was received before post-processing; never overwrite it with an older local snapshot.
        } finally { endRemoteWork() }
      })()
    }
  }, [stage, stageData.status, finalHydrationPending, hydrationBlocked])

  function scheduleSave(next: any) {
    latestPayload.current = next
    setSaveState('saving')
    clearScheduledSave()
    if (stage === 'final_draft') {
      pendingFinalSave.current.mark(next)
      saveTimer.current = setTimeout(() => {
        saveTimer.current = null
        const pending = pendingFinalSave.current.take()
        if (pending === null) return
        void enqueueFinalSave(pending).catch((error: any) => {
          pendingFinalSave.current.restore(pending)
          if (mounted.current && editorContext.current === `${projectId}:${stage}`) {
            setSaveState('idle')
            blockFinalSynchronization(`终稿自动保存失败：${error.message || '请重试'}`)
            toast(`自动保存失败：${error.message}`)
          }
        })
      }, 800)
      return
    }
    saveTimer.current = setTimeout(async () => {
      saveTimer.current = null
      try {
        await api.saveStage(projectId, stage, next)
        setSaveState('saved')
      }
      catch { setSaveState('idle') }
    }, 800)
  }

  function clearScheduledSave() {
    if (saveTimer.current === null) return
    clearTimeout(saveTimer.current)
    saveTimer.current = null
  }

  function beginRemoteWork(): boolean {
    if (stage === 'final_draft' && (hydratingRef.current || hydrationBlockedRef.current)) return false
    if (stage === 'final_draft' && !tryAcquireBusy(busyRef)) return false
    setBusy(true)
    return true
  }

  function endRemoteWork() {
    if (stage === 'final_draft') releaseBusy(busyRef)
    setBusy(false)
  }

  function blockFinalSynchronization(message: string, requireAuthoritativePayload = false) {
    hydratingRef.current = false
    hydrationBlockedRef.current = true
    if (requireAuthoritativePayload) authoritativeHydrationRequired.current = true
    setHydrating(false)
    setHydrationBlocked(true)
    setHydrationError(message)
  }

  function markReplacingMutationAmbiguous(error: unknown) {
    const detail = error instanceof Error ? error.message : '请重试'
    blockFinalSynchronization(`远程操作结果待同步：${detail}`, true)
    toast(`远程操作可能已生效，请重试同步：${detail}`)
  }

  function replaceFinalPayload(next: any) {
    acknowledgeProjectFinalPayload(projectFinalWriteEntry(projectId), next)
    latestPayload.current = next
    pendingFinalSave.current.take()
    setPayload(next)
    setSaveState('saved')
  }

  function enqueueFinalSave(next: any): Promise<number> {
    const context = `${projectId}:${stage}`
    const complianceRunner = complianceReads.current
    const save = enqueueProjectFinalPayloadSave(projectId, next, async payload => {
      await api.saveStage(projectId, 'final_draft', payload)
    })
    void save.then(version => {
      const current = isProjectFinalReadCurrent(
        projectId,
        next,
        version,
        pendingFinalSave.current.hasPending(),
      )
      if (mounted.current && editorContext.current === context && latestPayload.current === next && current && saveTimer.current === null) {
        setSaveState('saved')
        setHydrationError(null)
      }
      if (!hydratingRef.current && current) return refreshFinalCompliance(true, complianceRunner)
      return null
    }).catch(() => undefined)
    return save
  }

  async function requireFinalSaveFlushed(retrySharedPending = false): Promise<boolean> {
    if (stage !== 'final_draft') return true
    if (!await finalDraftCommitter.current()) {
      toast('当前编辑保存失败，请修正后重试')
      return false
    }
    if (retrySharedPending && !pendingFinalSave.current.hasPending()) {
      const sharedPending = getProjectFinalPendingPayload<any>(projectId)
      if (sharedPending) pendingFinalSave.current.mark(sharedPending.payload)
    }
    clearScheduledSave()
    let failure: unknown
    const flushed = await requirePendingFinalSaveFlushed(
      pendingFinalSave.current,
      async pending => {
        try { await enqueueFinalSave(pending) }
        catch (error) { failure = error; throw error }
      },
      async () => {
        try {
          await waitForProjectFinalSaves(projectId)
        } catch (error) {
          failure = error
          throw error
        }
      },
    )
    if (!flushed) {
      if (mounted.current && editorContext.current === `${projectId}:${stage}`) {
        setSaveState('idle')
        const message = failure instanceof Error ? failure.message : '请重试'
        toast(`自动保存失败：${message}`)
      }
    }
    return flushed
  }

  async function enqueueReplacingFinalMutation<T>(task: () => Promise<T>): Promise<ReplacingFinalMutationAttempt<T>> {
    return runReplacingFinalMutationAttempt(
      requireFinalSaveFlushed,
      () => enqueueProjectFinalMutation(projectId, task),
    )
  }

  async function enqueueAfterFinalSave<T>(task: () => Promise<T>): Promise<RequiredFinalActionResult<T>> {
    return runAfterRequiredFinalSave(
      requireFinalSaveFlushed,
      () => enqueueProjectFinalMutation(projectId, task),
    )
  }

  async function refreshFinalCompliance(showError = true, runner = complianceReads.current) {
    if (stage !== 'final_draft' || hydratingRef.current) return null
    const acknowledged = getProjectFinalAcknowledgedPayload<any>(projectId)
    if (!acknowledged || !isProjectFinalReadCurrent(
      projectId,
      acknowledged.payload,
      acknowledged.version,
      pendingFinalSave.current.hasPending(),
    )) return null
    const result = await runner.run(
      async () => {
        try {
          return { ok: true as const, report: await api.finalCompliance(projectId) }
        } catch (error) {
          return { ok: false as const, error }
        }
      },
      outcome => {
        if (!isProjectFinalReadCurrent(
          projectId,
          acknowledged.payload,
          acknowledged.version,
          pendingFinalSave.current.hasPending(),
        )) return
        if (outcome.ok) setFinalReport(outcome.report)
        else {
          setFinalReport(null)
          if (showError) toast(`合规检查失败：${(outcome.error as Error).message}`)
        }
      },
    )
    const stillCurrent = isProjectFinalReadCurrent(
      projectId,
      acknowledged.payload,
      acknowledged.version,
      pendingFinalSave.current.hasPending(),
    )
    return stillCurrent && result.value.ok ? result.value.report : null
  }

  async function refreshFinalFigures(showError = true, runner = figureReads.current) {
    if (stage !== 'final_draft' || hydratingRef.current) return []
    const acknowledged = getProjectFinalAcknowledgedPayload<any>(projectId)
    if (!acknowledged || !isProjectFinalReadCurrent(
      projectId,
      acknowledged.payload,
      acknowledged.version,
      pendingFinalSave.current.hasPending(),
    )) return []
    const result = await runner.run(
      async () => {
        try {
          return { ok: true as const, figures: (await api.listFigures(projectId)).figures }
        } catch (error) {
          return { ok: false as const, error }
        }
      },
      outcome => {
        if (!isProjectFinalReadCurrent(
          projectId,
          acknowledged.payload,
          acknowledged.version,
          pendingFinalSave.current.hasPending(),
        )) return
        setFinalFigures(current => resolveFinalFiguresAfterRefresh(current, outcome))
        if (!outcome.ok && showError) toast(`附图加载失败：${(outcome.error as Error).message}`)
      },
    )
    const stillCurrent = isProjectFinalReadCurrent(
      projectId,
      acknowledged.payload,
      acknowledged.version,
      pendingFinalSave.current.hasPending(),
    )
    return stillCurrent && result.value.ok ? result.value.figures : []
  }

  async function acceptFinalReport(report: FinalComplianceReport) {
    await complianceReads.current.run(() => Promise.resolve(report), setFinalReport)
  }
  const setField = (k: string, v: any) => {
    const next = { ...payload, [k]: v }
    setPayload(next); scheduleSave(next)
  }

  async function run() {
    if (!beginRemoteWork()) return
    if (stage !== 'final_draft') clearScheduledSave()
    toast('生成中…（真实调用模型）')
    try {
      let result: { payload: any }
      if (stage === 'final_draft') {
        const queued = await enqueueReplacingFinalMutation(() => api.runStage(projectId, stage))
        if (queued.status === 'blocked') return
        if (queued.status === 'ambiguous') {
          markReplacingMutationAmbiguous(queued.error)
          return
        }
        result = queued.value
      } else result = await api.runStage(projectId, stage)
      if (stage === 'final_draft') replaceFinalPayload(result.payload)
      await reload()
      if (stage === 'final_draft') await refreshFinalCompliance()
      toast('已生成')
    }
    catch (e: any) {
      toast('失败：' + e.message)
    } finally { endRemoteWork() }
  }
  function refineField(field: string, listIndex?: number) {
    const label = field === 'claims'
      ? `权利要求 #${(listIndex ?? 0) + 1}`
      : (spec.fields.find(x => x.key === field)?.label || field)
    setPendingRefine({ field, listIndex, label })
  }
  async function doRefine(instruction: string) {
    if (!pendingRefine || !instruction.trim()) return
    if (!beginRemoteWork()) return
    const { field, listIndex } = pendingRefine
    setPendingRefine(null); if (stage !== 'final_draft') clearScheduledSave(); toast('AI 局部改写中…')
    try {
      const fp = listIndex != null && field === 'claims' ? 'claims.text' : field
      let result: { payload: any }
      if (stage === 'final_draft') {
        const queued = await enqueueReplacingFinalMutation(
          () => api.refine(projectId, stage, fp, instruction.trim(), listIndex),
        )
        if (queued.status === 'blocked') return
        if (queued.status === 'ambiguous') {
          markReplacingMutationAmbiguous(queued.error)
          return
        }
        result = queued.value
      } else result = await api.refine(projectId, stage, fp, instruction.trim(), listIndex)
      if (stage === 'final_draft') replaceFinalPayload(result.payload)
      await reload()
      if (stage === 'final_draft') await refreshFinalCompliance()
      toast('已改写')
    } catch (e: any) {
      toast('失败：' + e.message)
    } finally { endRemoteWork() }
  }
  async function addAnno(field: string, quote: string) {
    setPendingAnno({ field, quote })
    toast('已选中，在右栏「我的批注」里写意见')
  }
  async function savePendingAnno(note: string) {
    if (!pendingAnno) return
    if (!note.trim()) { setPendingAnno(null); return }
    await api.addAnnotation(projectId, stage, pendingAnno.field, pendingAnno.quote, note.trim())
    const d = await api.listAnnotations(projectId, stage); setAnnos(d.annotations)
    setPendingAnno(null); toast('已加入批注（审完一起提交）')
  }
  async function submitAnnos() {
    if (!beginRemoteWork()) return
    if (stage !== 'final_draft') clearScheduledSave()
    toast('提交批注，AI 据此二次调整…')
    try {
      let result: { payload: any }
      if (stage === 'final_draft') {
        const queued = await enqueueReplacingFinalMutation(() => api.submitAnnotations(projectId, stage))
        if (queued.status === 'blocked') return
        if (queued.status === 'ambiguous') {
          markReplacingMutationAmbiguous(queued.error)
          return
        }
        result = queued.value
      } else result = await api.submitAnnotations(projectId, stage)
      if (stage === 'final_draft') replaceFinalPayload(result.payload)
      await reload()
      if (stage === 'final_draft') await refreshFinalCompliance()
      toast('已按批注调整')
    }
    catch (e: any) {
      toast(e.message)
    } finally { endRemoteWork() }
  }
  async function generateFigures() {
    if (!beginRemoteWork()) return
    toast('生成附图中…')
    try {
      let d: Awaited<ReturnType<typeof api.generateFigures>>
      if (stage === 'final_draft') {
        const queued = await enqueueAfterFinalSave(() => api.generateFigures(projectId))
        if (!queued.executed) return
        d = queued.value
      } else d = await api.generateFigures(projectId)
      if (stage === 'final_draft') setFinalFigures(d.figures)
      toast(`已生成 ${d.figures.length} 张附图`)
      await reload()
      if (stage === 'final_draft') {
        await refreshFinalFigures()
        await refreshFinalCompliance()
      }
    } catch (e: any) { toast('生成失败：' + e.message) }
    finally { endRemoteWork() }
  }
  async function genQuestions() {
    setBusy(true); toast('让 AI 找出还需澄清的地方…')
    try { const d = await api.generateQuestions(projectId, stage); setQuestions(q => [...q, ...d.questions]); toast(`AI 提了 ${d.questions.length} 个问题`) }
    catch (e: any) { toast(e.message) } finally { setBusy(false) }
  }
  async function answer(q: Question, ans: string, dismissed: boolean) {
    await api.answerQuestion(projectId, q.id, ans, dismissed)
    const d = await api.listQuestions(projectId, stage); setQuestions(d.questions)
  }

  async function reviewFinalCompliance() {
    if (!beginRemoteWork()) return
    try {
      const queued = await enqueueAfterFinalSave(() => api.reviewFinalCompliance(projectId))
      if (!queued.executed) return
      const result = queued.value
      await acceptFinalReport(result.report)
      toast('人工复核已完成')
    } catch (error: any) {
      toast(`复核失败：${error.message}`)
    } finally {
      endRemoteWork()
    }
  }

  async function repairFinalCompliance() {
    if (!beginRemoteWork()) return
    try {
      const queued = await enqueueReplacingFinalMutation(() => api.repairFinalCompliance(projectId))
      if (queued.status === 'blocked') return
      if (queued.status === 'ambiguous') {
        markReplacingMutationAmbiguous(queued.error)
        return
      }
      const result = queued.value
      replaceFinalPayload(result.payload)
      await acceptFinalReport(result.report)
      await reload()
      toast('已自动修复终稿合规问题')
    } catch (error: any) {
      toast(`自动修复失败：${error.message}`)
    } finally {
      endRemoteWork()
    }
  }

  async function waiveFinalIssue(issue: FinalComplianceIssue, reason: string) {
    if (!beginRemoteWork()) return
    try {
      const queued = await enqueueAfterFinalSave(
        () => api.waiveFinalIssue(projectId, issue.issue_key, true, reason),
      )
      if (!queued.executed) return
      const report = queued.value
      await acceptFinalReport(report)
      toast('已记录人工确认')
    } catch (error: any) {
      toast(`人工确认失败：${error.message}`)
      throw error
    } finally {
      endRemoteWork()
    }
  }

  async function changeAbstractFigure(index: number | null) {
    if (!beginRemoteWork()) return
    setSaveState('saving')
    try {
      const queued = await runAfterRequiredFinalSave(requireFinalSaveFlushed, async () => {
        const current = latestPayload.current as FinalPatentDraftPayload
        const result = await enqueueProjectFinalMutation(
          projectId,
          () => api.setAbstractFigure(projectId, index),
        )
        return { current, result }
      })
      if (!queued.executed) return
      const { current, result } = queued.value
      replaceFinalPayload({ ...current, abstract_figure_index: result.abstract_figure_index })
      await acceptFinalReport(result.report)
      toast(index == null ? '已取消摘要附图' : `已选择图${index}作为摘要附图`)
    } catch (error: any) {
      setSaveState('idle')
      toast(`摘要附图设置失败：${error.message}`)
    } finally {
      endRemoteWork()
    }
  }

  async function exportFormalDraft() {
    if (!beginRemoteWork()) return
    try {
      await runAfterRequiredFinalSave(requireFinalSaveFlushed, async () => {
        const report = await refreshFinalCompliance()
        const state = formalExportState(report)
        const exportUrl = resolveFormalExportUrl(report, api.exportFinalUrl(projectId, 'all'))
        if (!exportUrl) {
          toast(state.message || '正在检查')
          return
        }
        window.location.href = exportUrl
      })
    } catch (error: any) {
      toast(`导出前保存失败：${error.message}`)
    } finally {
      endRemoteWork()
    }
  }

  async function handleFinalPrimaryAction() {
    if (!primaryAction || !beginRemoteWork()) return
    try {
      await runFinalPrimaryActionSequence(
        getProjectFinalWriteQueue(projectId),
        requireFinalSaveFlushed,
        () => Promise.resolve(primaryAction.onClick()),
        async () => {
          await reload()
          await Promise.all([refreshFinalCompliance(), refreshFinalFigures()])
        },
      )
    } catch (error: any) {
      toast(`操作失败：${error.message}`)
    } finally {
      endRemoteWork()
    }
  }

  function retryFinalHydration() {
    if (stage !== 'final_draft' || busy || hydrating) return
    hydrationRetryRequested.current = true
    hydrationBlockedRef.current = false
    setHydrationBlocked(false)
    setHydrationError(null)
    setHydrationRetryNonce(current => current + 1)
  }

  const openAnnos = annos.filter(a => a.status === 'open')
  const openQuestions = questions.filter(q => !q.answer && !q.dismissed)
  const finalInteractionBusy = busy || finalHydrationPending || hydrationBlocked

  return (
    <div
      className="stage-editor"
      data-final-hydrating={stage === 'final_draft' ? finalHydrationPending : undefined}
      data-final-hydration-error={stage === 'final_draft' ? hydrationBlocked : undefined}
    >
      <div className={`head ${stage === 'search' || stage === 'comparison' ? 'bare' : ''} ${stage === 'final_draft' ? 'final-stage-head' : ''}`}>
        <div className="spacer" />
        <span className="save-hint">
          {hydrationError
            ? hydrationError
            : finalHydrationPending
              ? '正在同步终稿…'
              : saveState === 'saving'
                ? '保存中…'
                : saveState === 'saved' ? '✓ 已自动保存' : ''}
        </span>
        {stage === 'final_draft' && hydrationBlocked && (
          <button
            type="button"
            className="sm ghost final-hydration-retry"
            onClick={retryFinalHydration}
            disabled={busy || hydrating}
          >
            重试同步
          </button>
        )}
        {stage !== 'comparison' && <>
          {openAnnos.length > 0 &&
            <button className="sm" onClick={submitAnnos} disabled={finalInteractionBusy}>提交 {openAnnos.length} 条批注给 AI</button>}
          {stage === 'final_draft' && (
            <>
              <button className="primary-btn final-stage-action" onClick={exportFormalDraft} disabled={finalInteractionBusy}
                title="一键下载权利要求书、说明书、说明书摘要及全部附图">
                <Icon name="doc" /> 一键导出
              </button>
              <button className="gen-btn final-stage-action" onClick={run} disabled={finalInteractionBusy} title="据交底书/检索/对比/新颖点重新生成终稿">
                {busy ? '生成中…' : <><Icon name="sparkles" /> 重新生成终稿</>}
              </button>
            </>
          )}
          {stage !== 'search' && stage !== 'final_draft' && (
            <div className="view-toggle">
              <button className={view === 'doc' ? 'on' : ''} onClick={() => setView('doc')}>文档编辑</button>
              <button className={view === 'form' ? 'on' : ''} onClick={() => setView('form')}>表单</button>
            </div>
          )}
          {stage !== 'final_draft' && stage !== 'disclosure' && stage !== 'search' && (
            <button className="gen-btn" onClick={run} disabled={busy}>
              {busy ? '生成中…' : stageData.status === 'not_started' ? <><Icon name="sparkles" /> 生成</> : <><Icon name="sparkles" /> 重新生成</>}
            </button>
          )}
        </>}
        {primaryAction && (
          <button
            className="primary-btn"
            onClick={stage === 'final_draft' ? handleFinalPrimaryAction : primaryAction.onClick}
            disabled={finalInteractionBusy || (stage === 'final_draft' && busyRef.current) || primaryAction.disabled}
          >
            {primaryAction.label} →
          </button>
        )}
      </div>

      {stage === 'comparison' ? (
        <Comparison projectId={projectId} citations={citations} reload={reload} onLocate={onLocate} refreshNonce={refreshNonce} />
      ) : (
      <div className={`content ${stage === 'search' ? 'search-1col' : stage === 'final_draft' ? 'final-1col' : 'two'}`}>
        <div className="main-col">
          {pendingRefine && (
            <RefineBox
              key={pendingRefine.field + (pendingRefine.listIndex ?? '')}
              label={pendingRefine.label} busy={finalInteractionBusy}
              onSubmit={doRefine} onCancel={() => setPendingRefine(null)}
            />
          )}
          {stage === 'search' ? (
            <SearchStage projectId={projectId} payload={payload} citations={citations} reload={reload}
              provider={searchProvider} cnOnly={searchCnOnly}
              onProvider={setSearchProvider} onCnOnly={setSearchCnOnly} />
          ) : stage === 'final_draft' ? (
            <>
              <FinalCompliancePanel
                report={finalReport}
                busy={finalInteractionBusy}
                onLocate={issue => setLocateFinalIssue({ ...issue })}
                onRepair={repairFinalCompliance}
                onReview={reviewFinalCompliance}
                onWaive={waiveFinalIssue}
              />
              <FinalDraftView
                projectId={projectId}
                payload={payload as FinalPatentDraftPayload}
                report={finalReport}
                locateIssue={locateFinalIssue}
                figures={finalFigures}
                busy={finalInteractionBusy}
                onChange={(update: FinalDraftUpdate) => {
                  if (hydratingRef.current || hydrationBlockedRef.current) return
                  const current = latestPayload.current as FinalPatentDraftPayload
                  const next = typeof update === 'function' ? update(current) : update
                  setPayload(next)
                  scheduleSave(next)
                }}
                onGenerateFigures={generateFigures}
                onAbstractFigureChange={changeAbstractFigure}
                onRegisterCommitter={registerFinalDraftCommitter}
              />
            </>
          ) : view === 'doc' ? (
            <DocumentView
              title={(spec.fields.find(f => f.key.includes('title'))?.key) || 'title'}
              fields={spec.fields}
              payload={payload}
              citations={citations}
              setField={setField}
              onRefineField={refineField}
              onAnnotate={addAnno}
              locate={locate}
            />
          ) : (
            <FieldsEditor
              spec={spec.fields} payload={payload} view={view}
              setField={setField} onRefine={refineField} onAnnotate={addAnno}
            />
          )}
          {/* search stage: the curated ≤8 comparison set sits at the BOTTOM,
              as small cards (4 per row), full-width under the results. */}
          {stage === 'search' && (
            <div className="search-citations">
              <CitationsPanel projectId={projectId} citations={citations} reload={reload} grid />
            </div>
          )}
        </div>

        {/* 右栏工具（按页组装）— search 和 final_draft 页无右栏 */}
        {stage !== 'search' && stage !== 'final_draft' && (
        <aside className="side">
          <div className="rail-jump">
            <button className="rj-btn" onClick={() => railJump('rail-anno')}><Icon name="pen" /> 批注</button>
            <button className="rj-btn" onClick={() => railJump('rail-q')}>❓ 澄清</button>
          </div>
          <div id="rail-anno">
            <AnnotationsPanel annos={openAnnos} pending={pendingAnno}
              onSavePending={savePendingAnno} onCancelPending={() => setPendingAnno(null)}
              onLocate={(field, quote) => { if (field) { setView('doc'); setLocate({ field, quote, nonce: Date.now() }) } }}
              onDelete={async (id) => {
              await api.deleteAnnotation(projectId, id)
              const d = await api.listAnnotations(projectId, stage); setAnnos(d.annotations)
            }} onSubmit={submitAnnos} busy={busy} />
          </div>
          {/* 澄清提问：按需工具（默认不生成，点按钮才让 AI 挑毛病） */}
          <div id="rail-q"><QuestionsPanel questions={openQuestions} onAnswer={answer} onGenerate={genQuestions} busy={busy} /></div>
        </aside>
        )}
      </div>
      )}
    </div>
  )
}

function FieldsEditor({ spec, payload, view, setField, onRefine, onAnnotate }: {
  spec: FieldSpec[]; payload: any; view: View
  setField: (k: string, v: any) => void
  onRefine: (f: string) => void
  onAnnotate: (f: string, q: string) => void
}) {
  return (
    <div>
      {spec.map(f => {
        const v = payload[f.key]
        return (
          <div className="field" key={f.key}>
            <label>{f.label}</label>
            {f.type === 'list' ? (
              <ListEditor value={v || []} onChange={val => setField(f.key, val)}
                          onRefine={() => onRefine(f.key)} />
            ) : view === 'doc' && (f.type === 'longtext') ? (
              <RichField value={v || ''} onChange={val => setField(f.key, val)}
                         onAnnotate={q => onAnnotate(f.key, q)} />
            ) : f.type === 'text' ? (
              <input value={v || ''} onChange={e => setField(f.key, e.target.value)} />
            ) : (
              <textarea value={v || ''} onChange={e => setField(f.key, e.target.value)} />
            )}
            {f.type !== 'list' && (
              <div className="actions">
                <button className="tiny ghost" onClick={() => onRefine(f.key)}>AI 局部改写</button>
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

function ListEditor({ value, onChange, onRefine }: {
  value: string[]; onChange: (v: string[]) => void; onRefine: () => void
}) {
  return (
    <div>
      {value.map((item, i) => (
        <div className="listitem" key={i}>
          <span className="idx">{i + 1}</span>
          <textarea value={item} style={{ minHeight: 44 }}
            onChange={e => { const n = [...value]; n[i] = e.target.value; onChange(n) }} />
          <button className="tiny danger" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <div className="actions row">
        <button className="tiny ghost" onClick={() => onChange([...value, ''])}>+ 添加一项</button>
        <button className="tiny ghost" onClick={onRefine}>AI 局部改写</button>
      </div>
    </div>
  )
}

function SearchStage({ projectId, payload, citations, reload, provider, cnOnly, onProvider, onCnOnly }: any) {
  const [terms, setTerms] = useState<string[]>(payload.query_terms || [])
  const [genning, setGenning] = useState(false)
  const autoRan = useRef(false)
  const toast = useToast()
  useEffect(() => { setTerms(payload.query_terms || []) }, [payload])

  async function genTerms(silent = false, keep: string[] = []) {
    setGenning(true)
    try { const d = await api.generateTerms(projectId, keep); setTerms(d.query_terms); if (!silent) toast('已生成检索词（保留你已加的词）') }
    catch (e: any) { if (!silent) toast(e.message) } finally { setGenning(false) }
  }
  // 进检索页若还没有检索词 → 自动生成一次（分类导向：读交底书+分类，关键词兜底）
  useEffect(() => {
    if (autoRan.current) return
    autoRan.current = true
    if ((payload.query_terms || []).length === 0) genTerms(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return (
    <div>
      <SearchSourceBar provider={provider} cnOnly={cnOnly} onProvider={onProvider} onCnOnly={onCnOnly}>
        <button className="ssb-gen" onClick={() => genTerms(false, terms)} disabled={genning}
          title="据交底书 + 技术分类生成，合并保留你已加的词">{genning ? '生成中…' : <><Icon name="sparkles" /> 生成检索词</>}</button>
      </SearchSourceBar>
      <SearchPanel pid={projectId} terms={terms} provider={provider} cnOnly={cnOnly}
        onTermsChange={async t => { setTerms(t); await api.saveStage(projectId, 'search', { ...payload, query_terms: t }) }}
        onDone={reload} />
    </div>
  )
}

function CitationsPanel({ projectId, citations, reload, acceptedOnly, grid }: any) {
  const [pub, setPub] = useState(''); const [title, setTitle] = useState(''); const [url, setUrl] = useState('')
  const [acceptedIds, setAcceptedIds] = useState<Set<string> | null>(null)
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [rankedIds, setRankedIds] = useState<Set<string>>(new Set())
  const [showAdd, setShowAdd] = useState(false)
  const [curating, setCurating] = useState(false)
  const [citationBusy, setCitationBusy] = useState(false)
  const citationBusyRef = useRef(false)
  const toast = useToast()
  async function runCitationMutation<T>(task: () => Promise<T>): Promise<T | undefined> {
    if (citationBusyRef.current) return undefined
    citationBusyRef.current = true
    setCitationBusy(true)
    try {
      return await task()
    } finally {
      citationBusyRef.current = false
      setCitationBusy(false)
    }
  }
  function applyRanking(ranked: any[] = []) {
    const m: Record<string, string> = {}
    ranked.forEach((r: any) => { if (r.citation_id) m[r.citation_id] = r.reason || '' })
    setReasons(m)
    setRankedIds(new Set(ranked.map((r: any) => r.citation_id).filter(Boolean)))
  }
  // final-draft view: only keep the patents the reviewer accepted (真实撞车)
  // in the comparison stage; drop rejected/undecided ones.
  useEffect(() => {
    if (!acceptedOnly) { setAcceptedIds(null); return }
    api.getStage(projectId, 'comparison').then(s => {
      const ids = new Set<string>(
        (s.payload.comparisons || [])
          .filter((c: any) => c.decision === 'accepted')
          .map((c: any) => c.citation_id)
      )
      setAcceptedIds(ids)
    }).catch(() => setAcceptedIds(new Set()))
  }, [projectId, acceptedOnly, citations.length])
  // search view: load AI relevance reasons (from the 智能筛选 curation) to show on cards
  useEffect(() => {
    if (!grid) return
    api.getStage(projectId, 'search').then(s => {
      applyRanking(s.payload.ranked || [])
    }).catch(() => {})
  }, [projectId, grid, citations.length])
  async function add() {
    if (!pub && !title) { toast('至少填公开号或标题'); return }
    await runCitationMutation(async () => {
      await api.addCitation(projectId, { publication_number: pub, title, url })
      setPub(''); setTitle(''); setUrl(''); setShowAdd(false); await reload(); toast('已添加对比专利')
    })
  }
  async function curate() {
    await runCitationMutation(async () => {
      setCurating(true); toast('AI 正在按相关性筛选最优 8 篇…')
      try {
        const d = await api.curateSearch(projectId)
        await reload()
        applyRanking(d.ranked || [])
        toast(`已筛出最相关 ${d.citations?.length ?? 0} 篇`)
      } catch (e: any) { toast('筛选失败：' + e.message) } finally { setCurating(false) }
    })
  }
  const shown: Citation[] = acceptedOnly
    ? (acceptedIds ? citations.filter((c: Citation) => acceptedIds.has(c.id)) : [])
    : citations

  // ---- grid (search stage): small cards, 4 per row ----
  if (grid) {
    // 精选 = curated top set (rank < 900, capped at 8, matches what 对比 runs on);
    // 备用 = the rest, kept as backup (rank >= 900 set by auto-curate).
    const { picked, backup } = partitionCitations(shown)
    async function moveCitation(citationId: string, move: 'promote' | 'demote') {
      const updates = planCitationMove(shown, citationId, move)
      if (!updates.length) return false
      const moved = await runCitationMutation(async () => {
        try {
          await api.updateCitationRanks(projectId, updates)
          await reload()
          return true
        } catch (error) {
          await reload().catch(() => {})
          throw error
        }
      })
      return moved === true
    }
    const renderCard = (c: Citation, i: number, backupCard = false) => {
      const reasonLabel = citationReasonLabel(c.id, reasons, rankedIds, backupCard)
      return (
      <div key={c.id} id={`cite-${c.id}`} className={`cite-cell ${c.added_by === 'manual' ? 'manual' : ''} ${backupCard ? 'backup' : ''}`}>
        <button
          className="cite-x"
          disabled={citationBusy}
          title={backupCard ? '永久移除文献' : '移回备用文献'}
          onClick={async () => {
            try {
              if (removeActionForCitation(backupCard) === 'delete') {
                await runCitationMutation(async () => {
                  await api.deleteCitation(projectId, c.id)
                  await reload()
                  toast('已移除文献')
                })
              } else {
                if (await moveCitation(c.id, 'demote')) toast('已移回备用文献')
              }
            } catch (e: any) {
              toast('操作失败：' + e.message)
            }
          }}
        >×</button>
        {backupCard && (
          <button
            className="cite-promote"
            disabled={citationBusy}
            title="提升到精选对比文献"
            onClick={async () => {
              try {
                const replacing = picked.length >= 8
                if (await moveCitation(c.id, 'promote')) {
                  toast(replacing ? '已提升到精选，原末位文献已移回备用' : '已提升到精选')
                }
              } catch (e: any) {
                toast('提升失败：' + e.message)
              }
            }}
          >
            ↑
          </button>
        )}
        <div className="cc-pub">{backupCard ? '' : `${i + 1}. `}{c.publication_number || '（无公开号）'}</div>
        <div className="cc-title" title={c.title}>{c.title || '（无标题）'}</div>
        {reasonLabel && (
          <div className={`cc-reason ${reasons[c.id] ? '' : 'selection-label'}`} title={reasonLabel}>
            <Icon name={reasons[c.id] ? 'target' : 'star'} size={12} /> {reasonLabel}
          </div>
        )}
        <div className="cc-meta">
          {c.added_by === 'manual' ? '人工' : (c.source === 'anysearch' ? 'AnySearch' : c.source === 'cnipa' ? 'CNIPA' : c.source)}
          {c.url && <> · <a href={c.url} target="_blank">原文↗</a></>}
        </div>
      </div>
      )
    }
    return (
      <div className="panel">
        <div className="cite-grid-head">
          <h3 style={{ margin: 0 }}>精选对比文献{picked.length ? ` · ${picked.length} 篇` : ''}</h3>
          <div className="spacer" />
          <button className="curate-btn" onClick={curate} disabled={citationBusy || curating || shown.length === 0}>
            {curating ? '筛选中…' : <><Icon name="sparkles" /> 重新智能筛选</>}
          </button>
          <button className="tiny ghost" disabled={citationBusy} onClick={() => setShowAdd(v => !v)}>+ 手动补充</button>
        </div>
        <p className="muted" style={{ fontSize: 11, marginTop: -4 }}>检索后已自动按相关性筛选；对比分析只跑这批精选。</p>
        {shown.length === 0 && <p className="muted" style={{ fontSize: 12 }}>暂无。上方检索或手动补充。</p>}
        {showAdd && (
          <div className="cite-add row" style={{ margin: '8px 0' }}>
            <input placeholder="公开号 CN…" value={pub} onChange={e => setPub(e.target.value)} />
            <input placeholder="标题" value={title} onChange={e => setTitle(e.target.value)} />
            <button className="tiny" disabled={citationBusy} onClick={add}>添加</button>
          </div>
        )}
        <div className="cite-grid-rows">
          {balanceCitationRows(picked).map((row: Citation[], rowIndex: number) => (
            <div
              className="cite-grid-row"
              key={row.map(c => c.id).join(':') || rowIndex}
            >
              {row.map(c => renderCard(c, picked.indexOf(c)))}
            </div>
          ))}
        </div>
        {backup.length > 0 && (
          <details className="cite-backup">
            <summary>备用文献 · {backup.length} 篇（未入选，可参考或手动提为精选）</summary>
            <div className="cite-grid">
              {backup.map((c: Citation, i: number) => renderCard(c, i, true))}
            </div>
          </details>
        )}
      </div>
    )
  }

  return (
    <div className="panel">
      <h3>{acceptedOnly ? '已采纳的撞车文献' : '对比文献（可溯源）'}</h3>
      {acceptedOnly && (
        <p className="muted" style={{ fontSize: 11, marginTop: -4 }}>
          仅列出对比分析中「采纳（撞车确认）」的专利；终稿只会引用这些。增删请回到「对比分析」。
        </p>
      )}
      {shown.length === 0 && <p className="muted" style={{ fontSize: 12 }}>
        {acceptedOnly ? '还没有采纳任何撞车文献——回到「对比分析」逐篇采纳/否决。' : '暂无。检索或手动补充。'}
      </p>}
      {shown.map((c: Citation) => (
        <div key={c.id} id={`cite-${c.id}`} className={`cite ${c.added_by === 'manual' ? 'manual' : ''}`}>
          <div className="pub">
            {c.publication_number || '（无公开号）'}
            {c.added_by === 'manual' && ' · 人工'}
            {c.source && c.added_by !== 'manual' && (
              <span className="muted" style={{ fontSize: 11, marginLeft: 6 }}>
                {c.source === 'anysearch' ? 'AnySearch' : c.source === 'cnipa' ? 'CNIPA' : c.source}
              </span>
            )}
          </div>
          <div className="t">{c.title}</div>
          <div className="m">
            {c.url && <a href={c.url} target="_blank">原文 ↗</a>}
            {c.snapshot_path && ' · 有快照'}
            {c.retrieved_at && ' · ' + c.retrieved_at.slice(0, 10)}
          </div>
          {!acceptedOnly && (
            <button className="cite-remove" onClick={async () => { await api.deleteCitation(projectId, c.id); await reload() }}>移除</button>
          )}
        </div>
      ))}
      {!acceptedOnly && (
        <div style={{ marginTop: 10, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <input placeholder="公开号 CN…" value={pub} onChange={e => setPub(e.target.value)} style={{ marginBottom: 6 }} />
          <input placeholder="标题" value={title} onChange={e => setTitle(e.target.value)} style={{ marginBottom: 6 }} />
          <input placeholder="原文 URL" value={url} onChange={e => setUrl(e.target.value)} style={{ marginBottom: 6 }} />
          <button className="tiny" onClick={add}>+ 手动补充对比专利</button>
        </div>
      )}
    </div>
  )
}

function QuestionsPanel({ questions, onAnswer, onGenerate, busy }: {
  questions: Question[]; onAnswer: (q: Question, a: string, d: boolean) => void
  onGenerate: () => void; busy: boolean
}) {
  return (
    <div className="panel">
      <h3>AI 的澄清问题</h3>
      <button className="ask-ai" onClick={onGenerate} disabled={busy}>
        <Icon name="sparkles" /> 让 AI 看看还缺什么
      </button>
      {questions.length === 0 && <p className="muted" style={{ fontSize: 12 }}>让 AI 针对本阶段提问，回答后可提高准确度。</p>}
      {questions.map(q => <QItem key={q.id} q={q} onAnswer={onAnswer} />)}
    </div>
  )
}
function QItem({ q, onAnswer }: { q: Question; onAnswer: (q: Question, a: string, d: boolean) => void }) {
  const [ans, setAns] = useState('')
  return (
    <div className="q-item">
      <div className="qt">{q.question}</div>
      <textarea value={ans} onChange={e => setAns(e.target.value)} placeholder="回答（可留空忽略）" style={{ minHeight: 40 }} />
      <div className="actions row">
        <button className="tiny" onClick={() => onAnswer(q, ans, false)} disabled={!ans.trim()}>回答</button>
        <button className="tiny ghost" onClick={() => onAnswer(q, '', true)}>忽略</button>
      </div>
    </div>
  )
}

function RefineBox({ label, busy, onSubmit, onCancel }: {
  label: string; busy: boolean; onSubmit: (ins: string) => void; onCancel: () => void
}) {
  const [ins, setIns] = useState('')
  return (
    <div className="refine-box">
      <div className="rb-head">AI 局部改写：<b>{label}</b></div>
      <textarea autoFocus value={ins} onChange={e => setIns(e.target.value)}
        placeholder="用一句话说明要怎么改，例如：把这段讲得更详细，并补充参数取值示例"
        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) onSubmit(ins) }}
        style={{ minHeight: 56 }} />
      <div className="actions row">
        <button className="tiny" disabled={!ins.trim() || busy} onClick={() => onSubmit(ins)}>提交改写</button>
        <button className="tiny ghost" onClick={onCancel}>取消</button>
        <span className="muted" style={{ fontSize: 11 }}>⌘/Ctrl+Enter 提交</span>
      </div>
    </div>
  )
}

function AnnotationsPanel({ annos, pending, onSavePending, onCancelPending, onLocate, onDelete, onSubmit, busy }: {
  annos: Annotation[]
  pending: { field: string; quote: string } | null
  onSavePending: (note: string) => void
  onCancelPending: () => void
  onLocate: (field: string, quote: string) => void
  onDelete: (id: string) => void; onSubmit: () => void; busy: boolean
}) {
  const [note, setNote] = useState('')
  useEffect(() => { setNote('') }, [pending])
  return (
    <div className="panel">
      <h3>我的批注</h3>
      {pending && (
        <div className="anno-editor">
          <div className="q">“{pending.quote}”</div>
          <textarea autoFocus value={note} onChange={e => setNote(e.target.value)}
            placeholder="写下你对这段的批注意见…"
            onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) onSavePending(note) }}
            style={{ minHeight: 60 }} />
          <div className="actions row">
            <button className="tiny" onClick={() => onSavePending(note)} disabled={!note.trim()}>保存批注</button>
            <button className="tiny ghost" onClick={onCancelPending}>取消</button>
          </div>
        </div>
      )}
      {!pending && annos.length === 0 && <p className="muted" style={{ fontSize: 12 }}>在「文档编辑」视图里选中一句话，即可在此直接写批注。审完一起提交给 AI。</p>}
      {annos.map(a => {
        const imported = a.note.startsWith('【上传批注')
        return (
        <div className={`anno ${imported ? 'anno-imported' : ''}`} key={a.id}>
          {imported && <span className="anno-src"><Icon name="paperclip" size={12} /> 来自上传</span>}
          {a.quote && <div className="q">“{a.quote}”</div>}
          <div className="note">{a.note}</div>
          <div className="row" style={{ gap: 6 }}>
            {a.field && a.quote && <button className="tiny ghost" onClick={() => onLocate(a.field, a.quote)}>定位 →</button>}
            <button className="tiny danger" onClick={() => onDelete(a.id)}>删除</button>
          </div>
        </div>
        )
      })}
      {annos.length > 0 && <button className="sm" style={{ marginTop: 8 }} onClick={onSubmit} disabled={busy}>提交 {annos.length} 条给 AI 调整</button>}
    </div>
  )
}
