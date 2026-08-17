// 统一 API 层 —— 泰顺依申请公开辅助办理系统
// asteam 约束：baseURL 必须相对（禁止 /api 绝对开头、禁止写死 host:port）。
// 产品经反代托管在 /p/<project>/<port>/ 子路径下，绝对路径会 404。
// 因此所有请求都走相对路径 `api/xxx`，由浏览器按当前文档 URL 解析。
const BASE = 'api'

// 登录 token（会话）：存 localStorage，请求自动带 Authorization 头（同源 Cookie 也会带）。
const TOKEN_KEY = 'ts_token'
export const getToken = () => localStorage.getItem(TOKEN_KEY) || ''
export const setToken = (t) => { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY) }

async function request(path, { method = 'GET', body, timeout = 30000, retries = 0 } = {}) {
  const opts = { method, headers: {} }
  const tok = getToken()
  if (tok) opts.headers['Authorization'] = `Bearer ${tok}`
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let lastErr
  for (let attempt = 0; attempt <= retries; attempt++) {
    // 每次尝试独立超时：避免长请求经反代隧道抖动时一直挂着
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), timeout)
    try {
      const res = await fetch(`${BASE}/${path}`, { ...opts, signal: ctrl.signal })
      clearTimeout(timer)
      // 后端重启/未就绪：反代（Caddy）此时会回静态首页(HTML)或 502/503/504。
      // 统一识别为「服务重启中」，给友好提示而非「Unexpected token '<'」解析错。
      const ctype = res.headers.get('content-type') || ''
      const restarting = [502, 503, 504].includes(res.status) ||
                         (res.ok && ctype.includes('text/html'))
      if (restarting) {
        lastErr = new Error('服务重启中，请稍候刷新重试')
        if (attempt < retries) continue
        throw lastErr
      }
      if (!res.ok) {
        let detail = ''
        try {
          const j = await res.json()
          detail = j.detail || j.message || ''
        } catch { /* ignore parse error */ }
        // 5xx/网络类可重试；4xx（如 404 件不存在）直接抛，不重试
        if (res.status >= 500 && attempt < retries) { lastErr = new Error(detail || `服务繁忙（${res.status}）`); continue }
        throw new Error(detail || `请求失败（${res.status}）`)
      }
      const text = await res.text()
      if (!text) return null
      try {
        return JSON.parse(text)
      } catch {
        // 拿到非 JSON（多为反代回的 HTML 首页）→ 后端未就绪，作「服务重启中」处理
        lastErr = new Error('服务重启中，请稍候刷新重试')
        if (attempt < retries) continue
        throw lastErr
      }
    } catch (e) {
      clearTimeout(timer)
      lastErr = e.name === 'AbortError' ? new Error('响应超时，请重试') : e
      if (attempt < retries) continue   // 超时/网络中断 → 自动重试一次
      throw lastErr
    }
  }
  throw lastErr
}

// ---------------- 字段映射 ----------------
// 后端办件为 snake_case，前端模板沿用 demo 的 camelCase 字段名。
// 这里做一次归一，模板层无需改动字段引用。
export function normalizeCase(c) {
  if (!c) return c
  return {
    ...c,
    type: c.applicant_type,
    replyWay: c.reply_way,
    getWay: c.get_way,
    date: c.recv_date,
    due: c.due_date,
    dueLeft: c.due_left == null ? null : Number(c.due_left), // 列表接口按当天实时计算；已办结为 null
    openType: c.open_type || '',
    aiState: c.ai_state || (c.ai_done ? 'done' : null),
    aiDone: !!c.ai_done,
    aiError: c.ai_error || '',
    aiRunNo: Number(c.ai_run_no || 0),
    aiStartedAt: c.ai_started_at || '',
    aiFinishedAt: c.ai_finished_at || '',
    // 后端持久化的 AI 研判结论（供刷新后直接复看，不必重跑）
    adviseResult: c.advise_result || null,
    // 后端 phone 已脱敏；详情页明文位复用同一值
    phoneFull: c.phone,
    // 受理业务类型 + 未准确判定标记（AI研判、登记员经验不足时置真）
    bizType: c.biz_type || '',
    bizTypePending: !!c.biz_type_pending,
    // 事项数量语义与逐项办理模式分开：单项也可 itemized=true。
    composite: !!c.composite,
    itemized: !!c.itemized,
    route: c.route || '受理',
    divertReason: c.divert_reason || '',
    creator: c.creator || '',
    intakeTime: c.recv_date || c.created_at || '',
    // 受理机构名（后端 join orgs 数据驱动，前端科室列直接用，不再前端写死映射）
    orgName: c.org_name || '',
    items: c.items || [],
    assistLetters: c.assist_letters || [],
    assistLetterCount: Number(c.assist_letter_count || (c.assist_letters || []).length || 0),
    thirdPartyLetter: c.third_party_letter || null,
    hasThirdPartyLetter: !!c.has_third_party_letter,
    hasResponseDocument: !!c.has_response_document,
    responseDocument: c.response_document || null,
  }
}

// ---------------- 办件列表 / 详情 ----------------
// 列表检索：tab + 可选 kw(申请主体/电话/内容)/category(业务类型)，过滤由后端在机构数据范围之上叠加
export async function getCases(tab = 'todo', { kw = '', category = '' } = {}) {
  const qs = new URLSearchParams({ tab })
  if (kw) qs.set('kw', kw)
  if (category) qs.set('category', category)
  const rows = await request(`cases?${qs.toString()}`)
  return rows.map(normalizeCase)
}

export function getCaseCounts({ kw = '', category = '' } = {}) {
  const qs = new URLSearchParams()
  if (kw) qs.set('kw', kw)
  if (category) qs.set('category', category)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request(`cases/counts${suffix}`)
}

export async function getCase(id) {
  return normalizeCase(await request(`cases/${encodeURIComponent(id)}`))
}

async function downloadBlob(path, filename) {
  const tok = getToken()
  const res = await fetch(`${BASE}/${path}`, {
    headers: tok ? { Authorization: `Bearer ${tok}` } : {},
  })
  if (!res.ok) {
    let detail = ''
    try {
      const data = await res.json()
      detail = data.detail || data.message || ''
    } catch { /* ignore parse error */ }
    throw new Error(detail || `下载失败（${res.status}）`)
  }
  const url = URL.createObjectURL(await res.blob())
  const link = document.createElement('a')
  link.href = url
  const disposition = res.headers.get('content-disposition') || ''
  const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  let responseFilename = ''
  if (encodedName) {
    try { responseFilename = decodeURIComponent(encodedName) } catch { /* use fallback */ }
  }
  link.download = responseFilename || filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}

export const downloadDocument = (id) =>
  downloadBlob(`cases/${encodeURIComponent(id)}/document/download`, '答复函.docx')
export const downloadPackage = (id) =>
  downloadBlob(`cases/${encodeURIComponent(id)}/package/download`, '办结材料.zip')
export const downloadAttachment = (id, attachmentNumber, filename) =>
  downloadBlob(
    `cases/${encodeURIComponent(id)}/attachments/${attachmentNumber}/download`,
    filename,
  )
export const getResponseDocument = (id) =>
  request(`cases/${encodeURIComponent(id)}/response-document`)
export const saveResponseDocumentDraft = (id, payload) =>
  request(`cases/${encodeURIComponent(id)}/response-document/draft`, { method: 'POST', body: payload })

export const getCaseStructure = (id) =>
  request(`cases/${encodeURIComponent(id)}/structure`)
export const saveCaseStructure = (id, payload) =>
  request(`cases/${encodeURIComponent(id)}/structure`, { method: 'PUT', body: payload })
export const confirmCaseStructure = (id) =>
  request(`cases/${encodeURIComponent(id)}/structure/confirm`, { method: 'POST', body: {} })
export const saveItemSearchQuery = (caseId, itemId, payload) =>
  request(`cases/${encodeURIComponent(caseId)}/items/${encodeURIComponent(itemId)}/search-query`, { method: 'PUT', body: payload })
export const runItemSearch = (caseId, itemId, version) =>
  request(`cases/${encodeURIComponent(caseId)}/items/${encodeURIComponent(itemId)}/search`, { method: 'POST', body: { version } })
export const getItemSearchRuns = (caseId, itemId) =>
  request(`cases/${encodeURIComponent(caseId)}/items/${encodeURIComponent(itemId)}/search-runs`)
export const adoptItemEvidence = (caseId, itemId, evidenceId, version) =>
  request(`cases/${encodeURIComponent(caseId)}/items/${encodeURIComponent(itemId)}/evidence/${encodeURIComponent(evidenceId)}/adopt`, { method: 'POST', body: { version } })
export const removeItemEvidence = (caseId, itemId, evidenceId, version) =>
  request(`cases/${encodeURIComponent(caseId)}/items/${encodeURIComponent(itemId)}/evidence/${encodeURIComponent(evidenceId)}/adopt?version=${encodeURIComponent(version)}`, { method: 'DELETE' })

// 工作日历：按收件日算法定截止日（收件次日起 N 工作日，剔周末+法定节假日）→ { recv, due, workdays, covered }
export const workdayDue = (recv, workdays = 20) =>
  request(`workday/due?recv=${encodeURIComponent(recv)}&workdays=${workdays}`)

// 办件级 AI 研判：只负责启动后台任务并快速返回，状态和结果通过办件详情轮询。
export const startCaseAnalysis = (id) =>
  request(`cases/${encodeURIComponent(id)}/analysis`, { method: 'POST', body: {} })

// 文书生成：返回 { title, sub?, no, risk, attach, body, qingxing? }
// qingxing：不予公开/部分公开时传情形 code 列表，后端据此渲染规范措辞+法条
export const generateDoc = ({ case_id, doc_type, open_type = '', attach = [], qingxing = [], adopted = [] }) =>
  request('documents/generate', { method: 'POST', body: { case_id, doc_type, open_type, attach, qingxing, adopted } })

// 确认办结
export const finishCase = (id, payload) =>
  request(`cases/${encodeURIComponent(id)}/finish`, { method: 'POST', body: payload })

// 过程性文书留痕（不办结）
export const interimDoc = (id, payload) =>
  request(`cases/${encodeURIComponent(id)}/interim-doc`, { method: 'POST', body: payload })

// ---------------- 复合件逐项研判（一件多项）----------------
// 单诉求 AI 重新研判：刷新该诉求的 AI 建议和证据，不覆盖人工结论。
// 返回 { ok, no, hits, adopted, advise:{doc,openType,qingxing,suggest,confidence,llm_live} }
// 单次研判走外部模型，放宽超时到 90s 并自动重试 1 次。
export const adviseItem = (id, no) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/advise`, { method: 'POST', body: {}, timeout: 90000, retries: 1 })
// “修改”选择协助查询函时应用预计算职责归属；旧件无预计算结果时后端现场补算
export const applyItemAssistQuery = (id, no) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/assist-query`, { method: 'POST', body: {}, timeout: 90000 })
// 分项改判定性（纠偏，仅存结论）
export const setItemVerdict = (id, no, payload) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/verdict`, { method: 'POST', body: payload })
// 经办人可按标题、文号或正文关键词检索政府公开信息，并手动加入当前诉求依据。
export const getItemPublicInformation = (id, no, keywords = []) => {
  const values = Array.isArray(keywords) ? keywords : [keywords]
  const params = new URLSearchParams()
  values.map((value) => String(value || '').trim()).filter(Boolean)
    .forEach((value) => params.append('tag', value))
  const queryString = params.toString()
  const query = queryString ? `?${queryString}` : ''
  return request(`cases/${encodeURIComponent(id)}/items/${no}/public-information${query}`)
}
export const getItemPublicInformationSyncStatus = (id, no) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/public-information/sync-status`)
export const startItemPublicInformationSync = (id, no) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/public-information/sync`, {
    method: 'POST', body: {},
  })
export const bindItemPublicInformation = (id, no, kbId, sourceChunkId = null) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/public-information/${encodeURIComponent(kbId)}`, {
    method: 'POST', body: { source_chunk_id: sourceChunkId },
  })
// 经办人可从完整共享资料库选择真实随函材料，不受当前 AI 检索命中范围限制。
export const getItemSharedMaterials = (id, no, kw = '') => {
  const query = kw ? `?kw=${encodeURIComponent(kw)}` : ''
  return request(`cases/${encodeURIComponent(id)}/items/${no}/shared-materials${query}`)
}
export const bindItemSharedMaterial = (id, no, kbId) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/shared-materials/${encodeURIComponent(kbId)}`, {
    method: 'POST', body: {},
  })
export const getItemSharedMaterialContent = (id, no, kbId) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/shared-materials/${encodeURIComponent(kbId)}/content`)
export async function getItemSharedMaterialFile(id, no, kbId) {
  const headers = {}
  const tok = getToken()
  if (tok) headers.Authorization = `Bearer ${tok}`
  const res = await fetch(
    `${BASE}/cases/${encodeURIComponent(id)}/items/${no}/shared-materials/${encodeURIComponent(kbId)}/file`,
    { headers },
  )
  if (!res.ok) {
    let detail = ''
    try { detail = (await res.json()).detail || '' } catch { /* ignore */ }
    throw new Error(detail || `文件读取失败（${res.status}）`)
  }
  return res.blob()
}
export async function uploadItemSharedMaterial(
  id,
  no,
  file,
  name = '',
  department = '',
  { projectId = null, tags = [] } = {},
) {
  const form = new FormData()
  form.append('file', file)
  const query = new URLSearchParams()
  if (name) query.set('name', name)
  if (department) query.set('department', department)
  if (projectId != null && projectId !== '') query.set('project_id', String(projectId))
  query.set('tags', JSON.stringify(tags || []))
  const headers = {}
  const tok = getToken()
  if (tok) headers.Authorization = `Bearer ${tok}`
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const res = await fetch(
    `${BASE}/cases/${encodeURIComponent(id)}/items/${no}/shared-materials/upload${suffix}`,
    { method: 'POST', headers, body: form },
  )
  if (!res.ok) {
    let detail = ''
    try { detail = (await res.json()).detail || '' } catch { /* ignore */ }
    throw new Error(detail || `上传失败（${res.status}）`)
  }
  return res.json()
}
// 分项复核确认 / 取消确认（操作人后端按会话上下文决定）
export const confirmItem = (id, no, confirmed = true) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/confirm`, { method: 'POST', body: { confirmed } })
// 全部分项确认后合成答复函并进入文书编辑。
export const compositeFinalize = (id) =>
  request(`cases/${encodeURIComponent(id)}/composite/finalize`, { method: 'POST', body: {} })

// v2 版本化答复文书：服务端重读已确认分项生成草稿，客户端只传版本号做并发校验。
export const createDocumentDraft = (id) =>
  request(`cases/${encodeURIComponent(id)}/documents/draft`, { method: 'POST', body: {} })
export const saveDocumentVersion = (id, versionId, version, bodyHtml, documentNumber) =>
  request(`cases/${encodeURIComponent(id)}/documents/${encodeURIComponent(versionId)}`, {
    method: 'PUT', body: { version, body_html: bodyHtml, document_number: documentNumber },
  })
export const finalizeDocumentVersion = (id, versionId, version) =>
  request(`cases/${encodeURIComponent(id)}/documents/${encodeURIComponent(versionId)}/finalize`, {
    method: 'POST', body: { version },
  })

// 分流件人工复核：kind=supplement|reject，action=pass(转办理)|confirm(出文书)
export const divertReview = (id, kind, action) =>
  request(`cases/${encodeURIComponent(id)}/divert-review`, { method: 'POST', body: { kind, action } })

// ---------------- 复合件分项前置文书（征求第三方意见函 / 协助查询函）----------------
export const updateItemAssistTargets = (id, no, targetValues) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/assist-targets`, {
    method: 'PUT',
    body: {
      targets: targetValues.map((value) => (
        typeof value === 'number'
          ? { organization_id: value }
          : { agency_name: String(value || '').trim() }
      )),
    },
  })
export const transferCaseToExternalFeedback = (id, payload = {}) =>
  request(`cases/${encodeURIComponent(id)}/external-feedback`, { method: 'POST', body: payload })
export const getCaseAssistLetters = (id) =>
  request(`cases/${encodeURIComponent(id)}/assist-letters`)
export const downloadCaseAssistLetter = (id, documentId) =>
  downloadBlob(
    `cases/${encodeURIComponent(id)}/assist-letters/${encodeURIComponent(documentId)}/download`,
    '协助查询函.docx',
  )
export const downloadAllCaseAssistLetters = (id) =>
  downloadBlob(`cases/${encodeURIComponent(id)}/assist-letters/download-all`, '协助查询函.zip')
export const downloadAllCaseExternalLetters = (id) =>
  downloadBlob(
    `cases/${encodeURIComponent(id)}/external-letters/download-all`,
    `全部函件-${id}.zip`,
  )
export const updateCaseAssistLetter = (id, documentId, payload) =>
  request(`cases/${encodeURIComponent(id)}/assist-letters/${encodeURIComponent(documentId)}`, {
    method: 'PUT', body: payload,
  })
export const getCaseThirdPartyLetterDraft = (id) =>
  request(`cases/${encodeURIComponent(id)}/third-party-letter/draft`)
export const getCaseThirdPartyLetter = (id) =>
  request(`cases/${encodeURIComponent(id)}/third-party-letter`)
export const updateCaseThirdPartyLetter = (id, documentId, payload) =>
  request(`cases/${encodeURIComponent(id)}/third-party-letter/${encodeURIComponent(documentId)}`, {
    method: 'PUT', body: payload,
  })
export const downloadCaseThirdPartyLetter = (id, documentId) =>
  downloadBlob(
    `cases/${encodeURIComponent(id)}/third-party-letter/${encodeURIComponent(documentId)}/download`,
    '征求第三方意见函.docx',
  )
export const preLetterReply = (id, no, payload) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/pre-letter/reply`, { method: 'POST', body: payload })
export const preLetterReopen = (id, no) =>
  request(`cases/${encodeURIComponent(id)}/items/${no}/pre-letter/reopen`, { method: 'POST', body: {} })

// 新建办件（智能收件归档）
export const createCase = (payload) => request('cases', { method: 'POST', body: payload })

// 拉取该件用户上传的申请原件预览为 blob URL；图片/PDF 返回原件，Word 返回受限 HTML。
// 请求带鉴权头，避免 <img>/<iframe> 无法附带 localStorage token；无原件时回退电子重构版。
export async function caseOriginalUrl(caseId) {
  const tok = getToken()
  const headers = tok ? { Authorization: `Bearer ${tok}` } : {}
  const res = await fetch(`${BASE}/cases/${encodeURIComponent(caseId)}/original?preview=1`, { headers })
  if (!res.ok) return ''
  const blob = await res.blob()
  return { url: URL.createObjectURL(blob), type: blob.type || '' }
}

// ---------------- 账号 ----------------
export const getUsers = () => request('users')
export const toggleUser = (username) =>
  request(`users/${encodeURIComponent(username)}/toggle`, { method: 'POST', body: {} })
// 新建账号（真实落库 + 生成密码，password 留空则用配置默认密码），返回 { ok, username }
export const createUser = (payload) => request('users', { method: 'POST', body: payload })
// 编辑账号：改 name/org/role/phone/title（username 主键不可改）
export const updateUser = (username, payload) =>
  request(`users/${encodeURIComponent(username)}`, { method: 'PUT', body: payload })
// 删除账号（后端防呆：不能删自己/最后一个启用系统管理员）
export const deleteUser = (username) =>
  request(`users/${encodeURIComponent(username)}`, { method: 'DELETE' })
// 重置密码：password 留空则回配置默认密码，非空则用自定义
export const resetUserPwd = (username, password = '') =>
  request(`users/${encodeURIComponent(username)}/reset-pwd`, { method: 'POST', body: { password } })

// ---------------- 风险预警 ----------------
export const getRisks = () => request('risks')

// ---------------- 知识库 ----------------
export const getHistoricalCases = (keyword = '') => {
  const query = keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''
  return request(`historical-cases${query}`)
}
export const createHistoricalCase = () => request('historical-cases', { method: 'POST', body: {} })
export const getHistoricalCase = (id) => request(`historical-cases/${encodeURIComponent(id)}`)
export const updateHistoricalCase = (id, payload) =>
  request(`historical-cases/${encodeURIComponent(id)}`, { method: 'PUT', body: payload })
export const deleteHistoricalCase = (id) =>
  request(`historical-cases/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const deleteHistoricalDocument = (caseId, documentId) =>
  request(`historical-cases/${encodeURIComponent(caseId)}/documents/${encodeURIComponent(documentId)}`, { method: 'DELETE' })
export const createHistoricalApplicationForm = (caseId, payload) =>
  request(`historical-cases/${encodeURIComponent(caseId)}/application-form`, { method: 'POST', body: payload })
export const recognizeHistoricalCase = (id) =>
  request(`historical-cases/${encodeURIComponent(id)}/recognize`, { method: 'POST', body: {}, timeout: 120000 })
export const archiveHistoricalCase = (id) =>
  request(`historical-cases/${encodeURIComponent(id)}/archive`, { method: 'POST', body: {} })
export const downloadHistoricalCase = (id, filename = '完整历史件.zip') =>
  downloadBlob(`historical-cases/${encodeURIComponent(id)}/download`, filename)

export async function uploadHistoricalDocument(caseId, role, file) {
  const form = new FormData()
  form.append('file', file)
  const headers = {}
  const tok = getToken()
  if (tok) headers.Authorization = `Bearer ${tok}`
  const response = await fetch(
    `${BASE}/historical-cases/${encodeURIComponent(caseId)}/documents?role=${encodeURIComponent(role)}`,
    { method: 'POST', headers, body: form },
  )
  if (!response.ok) {
    let detail = ''
    try { detail = (await response.json()).detail || '' } catch { /* ignore */ }
    throw new Error(detail || `上传失败（${response.status}）`)
  }
  return response.json()
}

export const getHistoricalDocumentContent = (caseId, documentId) =>
  request(`historical-cases/${encodeURIComponent(caseId)}/documents/${encodeURIComponent(documentId)}/content`)

export async function getHistoricalDocumentFile(caseId, documentId) {
  const tok = getToken()
  const response = await fetch(
    `${BASE}/historical-cases/${encodeURIComponent(caseId)}/documents/${encodeURIComponent(documentId)}/file`,
    { headers: tok ? { Authorization: `Bearer ${tok}` } : {} },
  )
  if (!response.ok) throw new Error(`文件读取失败（${response.status}）`)
  return response.blob()
}

export const getKb = (kind = '') => request(kind ? `kb?kind=${encodeURIComponent(kind)}` : 'kb')
export const getSharedMaterialProjects = () => request('kb/share-projects')
export const createSharedMaterialProject = (name) =>
  request('kb/share-projects', { method: 'POST', body: { name } })
export const updateSharedMaterialProject = (id, name) =>
  request(`kb/share-projects/${encodeURIComponent(id)}`, { method: 'PUT', body: { name } })
export const deleteSharedMaterialProject = (id) =>
  request(`kb/share-projects/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const updateSharedMaterial = (id, payload) =>
  request(`kb/${encodeURIComponent(id)}`, { method: 'PATCH', body: payload })

// 删除一条知识库条目（连带清理切片+向量，后端真实落库）。返回 { ok, removed_chunks }。
export const deleteKb = (id) => request(`kb/${encodeURIComponent(id)}`, { method: 'DELETE' })

// 获取某条目全文（后端按 seq 拼接其切片）。返回 { id, name, content, chunks }。
export const getKbContent = (id) => request(`kb/${encodeURIComponent(id)}/content`)

export async function getKbFile(id) {
  const headers = {}
  const tok = getToken()
  if (tok) headers.Authorization = `Bearer ${tok}`
  const res = await fetch(`${BASE}/kb/${encodeURIComponent(id)}/file`, { headers })
  if (!res.ok) {
    let detail = ''
    try { detail = (await res.json()).detail || '' } catch { /* ignore */ }
    throw new Error(detail || `文件读取失败（${res.status}）`)
  }
  return res.blob()
}

// 公开信息源与增量同步。启动接口快速返回，页面通过状态接口轮询后台任务。
export const getPublicInfoSources = () => request('public-info/sources')
export const createPublicInfoSource = (payload) =>
  request('public-info/sources', { method: 'POST', body: payload })
export const updatePublicInfoSource = (id, payload) =>
  request(`public-info/sources/${encodeURIComponent(id)}`, { method: 'PUT', body: payload })
export const deletePublicInfoSource = (id) =>
  request(`public-info/sources/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const getPublicInfoSyncStatus = () => request('public-info/sync-status')
export const startPublicInfoProbe = () =>
  request('public-info/probe', { method: 'POST', body: {} })
export const startPublicInfoSync = () =>
  request('public-info/sync', { method: 'POST', body: {} })

// 文档上传入库（multipart）——走原生 fetch + FormData，baseURL 仍相对。
// 后端 kind 为 UploadFile 之外的普通参数，FastAPI 解析为查询参数，故拼在 query。
// 成功返回 { ok, filename, kind, category, chunks, vectors, text_len, kb_id }。
export async function uploadKb(
  file,
  kind = 'share',
  name = '',
  department = '',
  { projectId = null, tags = [] } = {},
) {
  const form = new FormData()
  form.append('file', file)
  const q = new URLSearchParams({ kind })
  if (name) q.set('name', name)
  if (department) q.set('department', department)
  if (projectId != null && projectId !== '') q.set('project_id', String(projectId))
  if (kind === 'share') q.set('tags', JSON.stringify(tags || []))
  const headers = {}
  const tok = getToken()
  if (tok) headers.Authorization = `Bearer ${tok}`
  const res = await fetch(`${BASE}/kb/upload?${q.toString()}`, {
    method: 'POST',
    headers,
    body: form,
  })
  if (!res.ok) {
    let detail = ''
    try {
      const j = await res.json()
      detail = j.detail || j.message || ''
    } catch {
      /* ignore parse error */
    }
    throw new Error(detail || `上传失败（${res.status}）`)
  }
  const text = await res.text()
  return text ? JSON.parse(text) : null
}

// 选中法规文件后，从其正文内容识别法规正式名称（不入库），返回 { ok, name }。
export async function probeKbName(file) {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${BASE}/kb/probe-name`, { method: 'POST', body: form })
  if (!res.ok) {
    let detail = ''
    try {
      const j = await res.json()
      detail = j.detail || j.message || ''
    } catch {
      /* ignore parse error */
    }
    throw new Error(detail || `识别失败（${res.status}）`)
  }
  return res.json()
}

// ---------------- 收件 OCR ----------------
// 上传申请表照片/扫描件 → 只做真实 OCR，业务字段由后续单次 AI 请求提取。
// available=false 表示 OCR 引擎未就绪，前端应降级为人工录入。
export async function intakeOcr(file) {
  const form = new FormData()
  form.append('file', file)
  // 此请求只跑本地 OCR；45s 超时，失败后进入人工录入。
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), 45000)
  let res
  try {
    res = await fetch(`${BASE}/intake/ocr`, { method: 'POST', body: form, signal: ctrl.signal })
  } catch (e) {
    clearTimeout(timer)
    throw new Error(e.name === 'AbortError' ? '识别超时，请重试或人工录入' : e.message)
  }
  clearTimeout(timer)
  if (!res.ok) {
    let detail = ''
    try {
      const j = await res.json()
      detail = j.detail || j.message || ''
    } catch {
      /* ignore parse error */
    }
    throw new Error(detail || `识别失败（${res.status}）`)
  }
  const text = await res.text()
  return text ? JSON.parse(text) : null
}

export const proposeIntakeStructure = (payload) =>
  // 服务端单次模型预算为 180s；额外 5s 留给传输和确定性校验。
  request('intake/structure/propose', { method: 'POST', body: payload, timeout: 185000 })

// 收件受理判类：真实 LLM 三分类。返回 { topLabel, confidence, items:[{label,prob}], reason, method }。
export const intakeClassify = (payload) =>
  request('intake/classify', { method: 'POST', body: payload, timeout: 40000, retries: 1 })

// ---------------- Copilot 泰小助 ----------------
// 返回 { reply, live, cites:[{law, article}] }。当前前端暂无对话页承载。
export const copilotChat = (message) =>
  request('copilot/chat', { method: 'POST', body: { message } })

// ---------------- 登录鉴权 ----------------
// 登录：返回 { token, user }。成功后前端存 token。
export const login = (username, password) =>
  request('auth/login', { method: 'POST', body: { username, password } })
export const logout = () => request('auth/logout', { method: 'POST', body: {} })
export const getMe = () => request('auth/me')          // { user } 或 { user:null }
// 个人信息（本人自助，不需系统管理权限）
export const getProfile = () => request('auth/profile')                 // 本人资料 { username,name,org,role,phone,title }
export const updateProfile = (payload) => request('auth/profile', { method: 'PUT', body: payload })   // 改本人电话
export const changePassword = (old_password, new_password) =>          // 本人自助改密（须验当前密码）
  request('auth/change-password', { method: 'POST', body: { old_password, new_password } })
export const getOrgs = () => request('orgs')           // 组织架构树（账号归属下拉）
export const getOrgDirectory = () => request('org-directory')  // 机构名录（名称/职责/电话/地址）
export const updateOrgName = (id, name) =>
  request(`org-directory/${id}/name`, { method: 'PUT', body: { name } })
export const updateOrgDocumentProfile = (id, payload) =>
  request(`org-directory/${id}/document-profile`, { method: 'PUT', body: payload })
// 手动同步机构名录（爬取政府门户，较慢）→ { ok, count, written }
export const syncOrgDirectory = () =>
  request('org-directory/sync', { method: 'POST', body: {}, timeout: 120000 })
export const getOrgSyncStatus = () => request('org-directory/sync-status')

// ---------------- 系统管理：研判确认 / 模型 / 角色 / 风险规则 / 文号 ----------------
// 研判确认配置（settings 开关）
export const getSettings = () => request('settings')
export const saveSettings = (payload) => request('settings', { method: 'POST', body: payload })

// 模型管理
export const getModels = () => request('models')
export const createModel = (payload) => request('models', { method: 'POST', body: payload })
export const updateModel = (id, payload) => request(`models/${id}`, { method: 'PUT', body: payload })
export const enableModel = (id) => request(`models/${id}/enable`, { method: 'POST', body: {} })
// 真实探测内网接口连通性（后端 3s 超时）→ { ok, latency_ms, msg }
export const testModel = (id) => request(`models/${id}/test`, { method: 'POST', body: {}, timeout: 8000 })

// 角色权限
export const getRoles = () => request('roles')
export const createRole = (payload) => request('roles', { method: 'POST', body: payload })
export const updateRole = (id, payload) => request(`roles/${id}`, { method: 'PUT', body: payload })
export const deleteRole = (id) => request(`roles/${id}`, { method: 'DELETE' })

// 风险规则配置
export const getRiskRules = () => request('risk-rules')
export const createRiskRule = (payload) => request('risk-rules', { method: 'POST', body: payload })
export const updateRiskRule = (id, payload) => request(`risk-rules/${id}`, { method: 'PUT', body: payload })
export const toggleRiskRule = (id) => request(`risk-rules/${id}/toggle`, { method: 'POST', body: {} })

// 文号管理
export const getWenhao = (q = '') => request(q ? `wenhao?q=${encodeURIComponent(q)}` : 'wenhao')
export const createWenhao = (payload) => request('wenhao', { method: 'POST', body: payload })
export const updateWenhao = (id, payload) => request(`wenhao/${id}`, { method: 'PUT', body: payload })
export const deleteWenhao = (id) => request(`wenhao/${id}`, { method: 'DELETE' })
