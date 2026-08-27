// API client — all requests RELATIVE (no leading slash) so they work both at
// localhost and under the asteam preview subpath /p/<project>/<port>/.

import type { FinalComplianceReport, FinalPatentDraftPayload } from './finalCompliance'

export type StageName =
  | 'intake' | 'disclosure' | 'search' | 'comparison' | 'final_draft'

export interface ProjectSummary {
  id: string; name: string; created_at: string; updated_at: string; archived?: boolean
}
export interface Attachment {
  id: string; filename: string; char_count: number; created_at: string
}
export interface Revision {
  id: string; stage: string; kind: string; instruction: string; summary: string; created_at: string; has_snapshot?: boolean
}
export interface NoveltyPoint {
  feature: string; citation_id: string; why_novel: string; why_nonobvious: string; maps_to_claim: string
}
export interface EvalDimension { dimension: string; score: number; max: number; note: string; quote: string; fixes: string[] }
export interface SelfEval { stage: string; dimensions: EvalDimension[]; overall: number; verdict: string }
// Agent 对话
export interface AgentPending { question: string; options: string[]; allow_custom: boolean }
export interface AgentStep { reasoning: string; tools: { name: string; result: string }[] }
export interface AgentEntry { role: 'user' | 'assistant'; text: string; steps?: AgentStep[]; pending?: AgentPending | null }
export interface AgentTurn { reply: string; steps: AgentStep[]; pending: AgentPending | null; disclosure_changed: boolean }
export interface StageView {
  status: string; updated_at: string; last_edited_by: string; payload: any
}
export interface Citation {
  id: string; publication_number: string; title: string; url: string
  pdf_url?: string
  snapshot_path: string; retrieved_at: string; abstract: string
  source?: string
  added_by: string; rank: number; decision: string
}
export interface CitationRankUpdate {
  id: string; rank: number; expected_rank: number
}
export interface Annotation {
  id: string; stage: string; field: string; quote: string; note: string; status: string
}
export interface Question {
  id: string; stage: string; question: string; answer: string; dismissed: boolean
}

function rel(path: string): string {
  return new URL(path.replace(/^\//, ''), document.baseURI).toString()
}

async function req<T = any>(path: string, opt?: RequestInit): Promise<T> {
  const r = await fetch(rel(path), {
    ...opt,
    headers: opt?.body ? { 'Content-Type': 'application/json', ...(opt?.headers || {}) } : opt?.headers
  })
  if (!r.ok) {
    let detail = r.statusText
    try { detail = (await r.json()).detail || detail } catch {}
    throw new Error(detail)
  }
  // Guard: a slow/interrupted request can be answered by a gateway/SPA with
  // HTML (index.html) even on 200 — parsing that as JSON yields the cryptic
  // "Unexpected token '<'". Detect it and surface a clean, retryable error.
  const ct = r.headers.get('content-type') || ''
  if (!ct.includes('application/json')) {
    throw new Error('服务暂时不可用（可能超时或正在重启），请稍后重试')
  }
  return r.json()
}

// Retry wrapper for flaky/slow calls (e.g. full-text fetch that may briefly
// hit a gateway timeout). Retries once after a short delay.
async function reqRetry<T = any>(path: string, tries = 2, delayMs = 1500): Promise<T> {
  let last: any
  for (let i = 0; i < tries; i++) {
    try { return await req<T>(path) }
    catch (e) { last = e; if (i < tries - 1) await new Promise(r => setTimeout(r, delayMs)) }
  }
  throw last
}

export const api = {
  health: () => req('/api/health'),

  listProjects: () => req<{ projects: ProjectSummary[] }>('/api/projects'),
  createProject: (input: any) =>
    req<{ project_id: string; name: string }>('/api/projects', {
      method: 'POST', body: JSON.stringify({ input })
    }),
  // 把交底书直传到【已存在的项目】并归一（上传交底书页内直传，不回首页）
  ingestFile: async (pid: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const r = await fetch(rel(`/api/projects/${pid}/ingest-file`), { method: 'POST', body: fd })
    if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d } catch {} ; throw new Error(d) }
    return r.json() as Promise<{ project_id: string; name: string; ready: boolean; questions: string[] }>
  },
  getProject: (pid: string) =>
    req<{ project: any; stages: Record<string, StageView>; citations: Citation[] }>(
      `/api/projects/${pid}`
    ),

  getStage: (pid: string, stage: StageName) =>
    req<StageView & { stage: string }>(`/api/projects/${pid}/stages/${stage}`),
  saveStage: (pid: string, stage: StageName, payload: any) =>
    req(`/api/projects/${pid}/stages/${stage}`, {
      method: 'PUT', body: JSON.stringify(payload)
    }),
  runStage: (pid: string, stage: StageName) =>
    req<{ payload: any }>(`/api/projects/${pid}/stages/${stage}/run`, { method: 'POST' }),
  refine: (pid: string, stage: StageName, field_path: string, instruction: string, list_index?: number) =>
    req<{ payload: any }>(`/api/projects/${pid}/stages/${stage}/refine`, {
      method: 'POST', body: JSON.stringify({ field_path, instruction, list_index })
    }),

  // annotations
  listAnnotations: (pid: string, stage: StageName) =>
    req<{ annotations: Annotation[] }>(`/api/projects/${pid}/stages/${stage}/annotations`),
  addAnnotation: (pid: string, stage: StageName, field: string, quote: string, note: string) =>
    req<{ ok: boolean; annotation: Annotation }>(`/api/projects/${pid}/stages/${stage}/annotations`, {
      method: 'POST', body: JSON.stringify({ field, quote, note })
    }),
  updateAnnotation: (pid: string, annId: string, note: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/annotations/${annId}`, {
      method: 'PUT', body: JSON.stringify({ note })
    }),
  deleteAnnotation: (pid: string, annId: string) =>
    req(`/api/projects/${pid}/annotations/${annId}`, { method: 'DELETE' }),
  submitAnnotations: (pid: string, stage: StageName) =>
    req<{ payload: any }>(`/api/projects/${pid}/stages/${stage}/annotations/submit`, { method: 'POST' }),

  // clarifying questions
  listQuestions: (pid: string, stage: StageName) =>
    req<{ questions: Question[] }>(`/api/projects/${pid}/stages/${stage}/questions`),
  generateQuestions: (pid: string, stage: StageName) =>
    req<{ questions: Question[] }>(`/api/projects/${pid}/stages/${stage}/questions/generate`, { method: 'POST' }),
  answerQuestion: (pid: string, qId: string, answer: string, dismissed: boolean) =>
    req(`/api/projects/${pid}/questions/${qId}/answer`, {
      method: 'POST', body: JSON.stringify({ answer, dismissed })
    }),

  // citations
  generateTerms: (pid: string, keep?: string[]) =>
    req<{ query_terms: string[] }>(`/api/projects/${pid}/search/terms/generate`,
      { method: 'POST', body: JSON.stringify({ keep: keep || [] }) }),
  curateSearch: (pid: string) =>
    req<{ ok: boolean; ranked: { citation_id: string; score: number; reason: string }[]; citations: Citation[] }>(
      `/api/projects/${pid}/search/curate`, { method: 'POST' }),
  submitDisclosure: (pid: string) =>
    req<{ ok: boolean; query_terms: string[] }>(`/api/projects/${pid}/disclosure/submit`, { method: 'POST' }),
  normalizeWording: (pid: string) =>
    req<{ ok: boolean; changed_fields: string[]; diffs?: { field: string; index: number | null; before: string; after: string }[]; summary: string }>(
      `/api/projects/${pid}/disclosure/normalize-wording`, { method: 'POST' }),
  optimizePrompt: (pid: string, text: string) =>
    req<{ ok: boolean; optimized: string }>(
      `/api/projects/${pid}/optimize-prompt`, { method: 'POST', body: JSON.stringify({ text }) }),
  getFlowchart: (pid: string) =>
    req<{ source: string; edited: boolean; stale: boolean; cnipa_init: any; templates: { td: string; lr: string }; render_available: boolean }>(
      `/api/projects/${pid}/flowchart`),
  saveFlowchart: (pid: string, source: string) =>
    req<{ ok: boolean; rendered: boolean; figures: { index: number; name: string; url: string; editable?: boolean }[] }>(
      `/api/projects/${pid}/flowchart`, { method: 'POST', body: JSON.stringify({ source }) }),
  syncFlowchart: (pid: string, mode: 'regenerate' | 'keep') =>
    req<{ ok: boolean; source: string; edited: boolean; stale: boolean }>(
      `/api/projects/${pid}/flowchart/sync`, { method: 'POST', body: JSON.stringify({ mode }) }),
  qaArchive: (pid: string) =>
    req<{ placeholders: { field: string; label: string; need: string }[]; qa: { question: string; answer: string }[]; markdown: string }>(
      `/api/projects/${pid}/qa-archive`),
  suspectValues: (pid: string) =>
    req<{ suspects: { field: string; label: string; index: number | null; value: string; context: string }[]; n: number }>(
      `/api/projects/${pid}/disclosure/suspect-values`),
  deleteProject: (pid: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}`, { method: 'DELETE' }),
  archiveProject: (pid: string, archived: boolean) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/archive`, { method: 'POST', body: JSON.stringify({ archived }) }),
  renameProject: (pid: string, name: string) =>
    req<{ ok: boolean; name: string }>(`/api/projects/${pid}/rename`, { method: 'POST', body: JSON.stringify({ name }) }),
  listRevisions: (pid: string) =>
    req<{ revisions: Revision[] }>(`/api/projects/${pid}/revisions`),
  getRevision: (pid: string, rid: string) =>
    req<{ id: string; stage: string; kind: string; summary: string; created_at: string; has_snapshot: boolean; preview: string }>(
      `/api/projects/${pid}/revisions/${rid}`),
  restoreRevision: (pid: string, rid: string) =>
    req<{ ok: boolean; stage: string }>(`/api/projects/${pid}/revisions/${rid}/restore`, { method: 'POST' }),
  positionNovelty: (pid: string) =>
    req<{ ok: boolean; novelty_points: NoveltyPoint[]; novelty_summary: string }>(
      `/api/projects/${pid}/novelty`, { method: 'POST' }),
  selfEval: (pid: string, stage: StageName) =>
    req<{ ok: boolean; eval: SelfEval }>(`/api/projects/${pid}/self-eval/${stage}`, { method: 'POST' }),
  getSelfEval: (pid: string, stage: StageName) =>
    req<{ eval: SelfEval | null }>(`/api/projects/${pid}/self-eval/${stage}`),
  // ---- Agent 对话编排 ----
  agentTranscript: (pid: string) =>
    req<{ transcript: AgentEntry[] }>(`/api/projects/${pid}/agent`),
  // 流式对话：每个子轮完成即回调事件（start / turn{reasoning,tools} / done{result} / error）
  agentChatStream: async (pid: string, message: string, mode: 'auto' | 'manual',
    onEvent: (ev: any) => void, signal?: AbortSignal) => {
    const r = await fetch(rel(`/api/projects/${pid}/agent/chat/stream`),
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message, mode }), signal })
    if (!r.ok || !r.body) { let d = r.statusText; try { d = (await r.json()).detail || d } catch {}; throw new Error(d) }
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += dec.decode(value, { stream: true })
      const parts = buf.split('\n\n'); buf = parts.pop() || ''
      for (const p of parts) {
        const line = p.replace(/^data: /, '').trim()
        if (line) onEvent(JSON.parse(line))
      }
    }
  },
  agentReset: (pid: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/agent`, { method: 'DELETE' }),
  setCategory: (pid: string, category: string) =>
    req<{ ok: boolean; category: string }>(`/api/projects/${pid}/category`, { method: 'POST', body: JSON.stringify({ category }) }),
  agentUpload: async (pid: string, file: File, mode: 'auto' | 'manual', signal?: AbortSignal) => {
    const fd = new FormData(); fd.append('file', file); fd.append('mode', mode)
    const r = await fetch(rel(`/api/projects/${pid}/agent/upload`), { method: 'POST', body: fd, signal })
    if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d } catch {} ; throw new Error(d) }
    return r.json() as Promise<AgentTurn>
  },
  listAttachments: (pid: string) =>
    req<{ attachments: Attachment[] }>(`/api/projects/${pid}/attachments`),
  uploadAttachment: async (pid: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const r = await fetch(rel(`/api/projects/${pid}/attachments`), { method: 'POST', body: fd })
    if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d } catch {} ; throw new Error(d) }
    return r.json() as Promise<{ ok: boolean; attachment: Attachment }>
  },
  deleteAttachment: (pid: string, aid: string) =>
    req<{ ok: boolean }>(`/api/projects/${pid}/attachments/${aid}`, { method: 'DELETE' }),
  getAttachment: (pid: string, aid: string) =>
    req<{ attachment: Attachment & { text: string; mime: string } }>(`/api/projects/${pid}/attachments/${aid}`),
  updateAttachment: (pid: string, aid: string, text: string) =>
    req<{ ok: boolean; attachment: Attachment }>(`/api/projects/${pid}/attachments/${aid}`,
      { method: 'PUT', body: JSON.stringify({ text }) }),
  listFigures: (pid: string) =>
    req<{ figures: { index: number; name: string; url: string; editable?: boolean }[] }>(`/api/projects/${pid}/figures`),
  generateFigures: (pid: string) =>
    req<{ ok: boolean; figures: { index: number; name: string; url: string; editable?: boolean }[] }>(
      `/api/projects/${pid}/figures/generate`, { method: 'POST' }),
  figureUrl: (pid: string, n: number) => rel(`/api/projects/${pid}/figures/${n}`),
  // 终稿正式申请文件：all→3/5册zip；其余五种doc值→对应单册docx
  exportFinalUrl: (pid: string, doc: 'all' | 'claims' | 'spec' | 'abstract' | 'abstract_figure' | 'figures' = 'all') =>
    rel(`/api/projects/${pid}/export/final?doc=${doc}`),
  finalDocuments: (pid: string) =>
    req<{ claims_md: string; spec_md: string; abstract_md: string; figures: { index: number; name: string; url: string; editable?: boolean }[] }>(
      `/api/projects/${pid}/documents`),
  previewFinal: (pid: string) =>
    req<{ markdown: string }>(`/api/projects/${pid}/preview/final`),
  finalCompliance: (pid: string) =>
    req<FinalComplianceReport>(`/api/projects/${pid}/final-compliance`),
  reviewFinalCompliance: (pid: string) =>
    req<{ report: FinalComplianceReport }>(`/api/projects/${pid}/final-compliance/review`, { method: 'POST' }),
  repairFinalCompliance: (pid: string) =>
    req<{ payload: FinalPatentDraftPayload; report: FinalComplianceReport }>(`/api/projects/${pid}/final-compliance/repair`, { method: 'POST' }),
  waiveFinalIssue: (pid: string, issueKey: string, waived: boolean, reason: string) =>
    req<FinalComplianceReport>(`/api/projects/${pid}/final-compliance/issues/${encodeURIComponent(issueKey)}/waive`, {
      method: 'POST', body: JSON.stringify({ waived, reason }),
    }),
  setAbstractFigure: (pid: string, figureIndex: number | null) =>
    req<{ abstract_figure_index: number | null; report: FinalComplianceReport }>(`/api/projects/${pid}/abstract-figure`, {
      method: 'PUT', body: JSON.stringify({ figure_index: figureIndex }),
    }),
  addCitation: (pid: string, c: Partial<Citation>) =>
    req<{ citation: Citation }>(`/api/projects/${pid}/citations`, {
      method: 'POST', body: JSON.stringify(c)
    }),
  updateCitation: (pid: string, cid: string, updates: Partial<Citation>) =>
    req<{ citation: Citation }>(`/api/projects/${pid}/citations/${cid}`, {
      method: 'PATCH', body: JSON.stringify(updates)
    }),
  updateCitationRanks: (pid: string, updates: CitationRankUpdate[]) =>
    req<{ ok: boolean; citations: Citation[] }>(`/api/projects/${pid}/citation-ranks`, {
      method: 'PUT', body: JSON.stringify({ updates })
    }),
  deleteCitation: (pid: string, cid: string) =>
    req(`/api/projects/${pid}/citations/${cid}`, { method: 'DELETE' }),

  // 交底书导出 docx（按模版排版 + 嵌流程图）
  exportDisclosureUrl: (pid: string) => rel(`/api/projects/${pid}/export/disclosure`),

  // side-by-side comparison
  comparePair: (pid: string, cid: string, source: string = 'anysearch') =>
    req<{ comparison: any }>(`/api/projects/${pid}/comparison/pair/${cid}?source=${source}`, { method: 'POST' }),
  getFulltext: (pid: string, cid: string, source: string = 'anysearch') =>
    reqRetry<{ fulltext: string; source?: string; source_used?: string; pdf_url?: string }>(`/api/projects/${pid}/comparison/fulltext/${cid}?source=${source}`),
  setComparisonDecision: (pid: string, cid: string, decision: string, acceptedPairs?: number[]) =>
    req(`/api/projects/${pid}/comparison/${cid}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, accepted_pairs: acceptedPairs ?? null }),
    }),
  finalizeComparison: (pid: string) =>
    req<{ ok: boolean; reply: string; disclosure_changed: boolean; final_draft_generated?: boolean }>(`/api/projects/${pid}/comparison/finalize`, { method: 'POST' }),

  // SSE search — returns an EventSource-like reader via fetch stream
  searchStreamUrl: (pid: string, terms: string[], provider: string = 'cnipa', cnOnly: boolean = false, auto: boolean = false) =>
    rel(`/api/projects/${pid}/search/stream?terms=${encodeURIComponent(terms.join(','))}&provider=${provider}&cn_only=${cnOnly}&auto=${auto}`)
}
