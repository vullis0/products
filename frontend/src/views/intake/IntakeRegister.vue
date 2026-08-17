<script setup>
import { ref, computed, nextTick, watch, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createCase, intakeOcr, intakeClassify, proposeIntakeStructure, workdayDue } from '../../api/index.js'
import { useAuthStore } from '../../stores/auth.js'

const auth = useAuthStore()
// 收件建件权限网关（G0d）：收件工作台功能级需『办理』才可归档建件；查看-only 只读。
const canIntake = computed(() => auth.can('intake', '办理'))

// 申请明细拆分（§18.2）：details=[{text,keywords[]}]；>1 条即落复合件。识别后可人工纠偏。
// 交互对齐 taishun-xxgk / 办理页 CompositeWorkbench：书签导航 + 一次只显示当前一条诉求（信息不爆炸）。
const details = ref([])
const curDetail = ref(0)             // 当前进入视野的诉求索引
const isComposite = computed(() => details.value.filter(d => (d.text || '').trim()).length > 1)
// 诉求中文序号（支持 1-99，超 20 也用中文：二十一/二十八…，不退化为“诉求21”阿拉伯数字）
function cnNum(n) {
  const d = '零一二三四五六七八九'
  if (n <= 10) return n === 10 ? '十' : d[n]
  if (n < 20) return '十' + d[n - 10]
  const t = Math.floor(n / 10), o = n % 10
  return d[t] + '十' + (o ? d[o] : '')
}
function segLabel(n) { return '诉求' + (n >= 1 && n <= 99 ? cnNum(n) : n) }

function setDetails(items, fallbackContent) {
  const arr = (items || []).filter(it => (it && it.text || '').trim())
  details.value = arr.length
    ? arr.map(it => ({
      text: it.text,
      text_resolved: it.text_resolved || it.text,
      keywords: [...(it.keywords || [])],
      context_refs: [...new Set((it.context_refs || []).filter(Boolean))],
    }))
    : [{ text: (fallbackContent || '').trim(), text_resolved: (fallbackContent || '').trim(), keywords: [], context_refs: [] }]
  curDetail.value = 0
}
function addDetail() { details.value.push({ text: '', text_resolved: '', keywords: [], context_refs: [] }); curDetail.value = details.value.length - 1; ocrDirty.value = true }
function removeDetail(i) {
  details.value.splice(i, 1)
  if (!details.value.length) addDetail()
  if (curDetail.value >= details.value.length) curDetail.value = details.value.length - 1
  ocrDirty.value = true
}
function addKw(d, ev) {
  const v = (ev.target.value || '').trim()
  if (v && !d.keywords.includes(v)) d.keywords.push(v)
  ev.target.value = ''
  ocrDirty.value = true
}
function removeKw(d, k) { d.keywords = d.keywords.filter(x => x !== k); ocrDirty.value = true }
function editDetailText(detail) { detail.text_resolved = detail.text; ocrDirty.value = true }

// ── 诉求书签栏溢出自适应（对齐 CompositeWorkbench）：不换行，超出横向滚动 + 前后翻页箭头 ──
const detailTabsEl = ref(null)
const showDetailArrows = ref(false)
function updateDetailArrows() {
  const el = detailTabsEl.value
  showDetailArrows.value = !!el && el.scrollWidth > el.clientWidth + 2
}
function detailScrollIntoView() {
  const el = detailTabsEl.value
  if (!el) return
  const active = el.querySelector('.detail-chip.active')
  if (active) active.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' })
}
function detailPage(delta) {
  const n = details.value.length
  curDetail.value = Math.max(0, Math.min(n - 1, curDetail.value + delta))
}
watch(curDetail, () => nextTick(detailScrollIntoView))
watch(() => details.value.length, () => nextTick(updateDetailArrows))
onMounted(() => { nextTick(updateDetailArrows); window.addEventListener('resize', updateDetailArrows) })
onUnmounted(() => {
  window.removeEventListener('resize', updateDetailArrows)
  if (pickedURL.value) URL.revokeObjectURL(pickedURL.value)
})

/* ─── Step (0-based for el-steps) ──────────────────────────────────── */
const activeStep = ref(0)
// 0 = 上传原件  1 = 识别核对  2 = AI 判类  3 = 归入经办池

/* ─── Upload ────────────────────────────────────────────────────────── */
const fileInputRef = ref(null)
const pickedFile   = ref(null)
const pickedURL    = ref(null)
const pickedIsImg  = ref(false)
const wordPreviewHtml = ref('')
const pickedExt = computed(() => {
  const name = pickedFile.value?.name || ''
  const index = name.lastIndexOf('.')
  return index >= 0 ? name.slice(index).toLowerCase() : ''
})
const pickedIsPdf = computed(() => pickedExt.value === '.pdf')
const pickedIsWord = computed(() => ['.doc', '.docx'].includes(pickedExt.value))
const scanning     = ref(false)

/* ─── OCR ───────────────────────────────────────────────────────────── */
const ocrVisible       = ref(false)
const ocrLoading       = ref(false)
const ocrDone          = ref(false)
const ocrFailed        = ref(false)   // OCR 失败/暂不可用（展示重试入口，且不显示“已识别”）
const manualMode       = ref(false)   // OCR 或结构模型失败后明确进入空白人工录入
const ocrDirty         = ref(false)   // 用户是否已修改识别字段/明细
const ocrFields        = ref([])
const ocrStatusText    = ref('')
const corrections      = ref([])      // 本县地名确定性纠错（后端 placecorrect 返回）
const origRef          = ref('')      // 上传原件引用（intake_ocr 返回，建件时回传关联案件）
const ocrLayout        = ref(null)    // 页码、行框和全局字符位置，供结构提议保留原文定位
const applicationDraft = ref(null)   // 识别后的唯一业务草稿：字段、申请事项、结构与核对状态
const structureProposal = ref(null)  // 一次结构化调用返回的父子项与检索意图
const structureRunId   = ref('')
const structureStatus  = ref('')
const structureLoading = ref(false)
const lastStructureInput = ref(null) // 上次申请事项识别实际使用的全部字段快照

/* ─── Keywords ──────────────────────────────────────────────────────── */
const keywordsLoading = ref(false)
const keywords        = ref([])
const kwAddInput      = ref('')

/* ─── Human verification gate ───────────────────────────────────────── */
const ocrConfirmed = ref(false)
let ocrGeneration = 0

/* ─── 办理时限：收件时间/截止时间联动（选收件→截止自动=+20工作日，剔周末+节假日）──── */
const recvDate = ref('')   // 收件时间由登记员填写，不根据登记时刻预填
const dueDate  = ref('')   // 截止时间（自动按20工作日算；可提前，不得晚于法定上限）
const dueLimit = ref('')   // 法定截止上限日期（YYYY-MM-DD），限制截止不得晚于此
let dueRequestGeneration = 0
// 选定收件时间 → 调后端工作日历算法定截止（单一数据源，前端不重复维护节假日表）
watch(recvDate, async (v) => {
  const generation = ++dueRequestGeneration
  const day = (v || '').slice(0, 10)
  dueLimit.value = ''
  dueDate.value = ''
  if (!day) return
  try {
    const r = await workdayDue(day)
    if (generation !== dueRequestGeneration) return
    dueLimit.value = r.due
    dueDate.value = r.due + ' 23:59:59'   // 法定截止日 24:00 前
    if (r.covered === false) ElMessage.warning(`${day.slice(0, 4)} 年法定节假日表未维护，截止仅按周末剔除，请补充节假日数据`)
  } catch {
    if (generation === dueRequestGeneration) {
      dueLimit.value = ''
      dueDate.value = ''
    }
  }
})
// 截止时间选择器：禁选晚于法定上限的日期（允许提前答复，不得延后）
function dueDisabledDate(d) {
  if (!dueLimit.value) return false
  const pick = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  return pick > dueLimit.value
}

/* ─── AI Classification ─────────────────────────────────────────────── */
const classifyLoading = ref(false)
const classifyDone    = ref(false)
const classResult     = ref(null)
const barProgress     = ref([])   // animated widths (%) for probability bars
const lastClassifyInput = ref(null) // 上次 AI 请求实际使用的字段快照
const classifyUpdatedAt = ref('')
let classifyGeneration = 0

/* ─── AI 参考判类 ────────────────────────────────────────────────────── */
const aiVerdict           = ref('')   // AI 建议类型，归池时作为经办人复判起点携带

/* ─── Submission ────────────────────────────────────────────────────── */
const successVisible = ref(false)
const submitting     = ref(false)
const createdId      = ref('')

/* ─── Computed ──────────────────────────────────────────────────────── */
const currentClassifyInput = computed(() => ({
  content: fieldVal('申请内容'),
  purpose: fieldVal('用途描述'),
  applicant: fieldVal('申请人'),
}))
const currentStructureInput = computed(() => currentFieldValues())
const structureStale = computed(() => (
  !!applicationDraft.value
  && !!lastStructureInput.value
  && JSON.stringify(currentStructureInput.value) !== JSON.stringify(lastStructureInput.value)
))
const classifyStale = computed(() => (
  classifyDone.value
  && classResult.value
  && lastClassifyInput.value
  && JSON.stringify(currentClassifyInput.value) !== JSON.stringify(lastClassifyInput.value)
))
const analysisStale = computed(() => structureStale.value || classifyStale.value)
const hasCurrentClassification = computed(() => (
  classifyDone.value && classResult.value && !classifyStale.value
))
const canRunClassify = computed(() => (
  ocrDone.value
  && !classifyLoading.value
  && !structureLoading.value
  && !!currentClassifyInput.value.content
  && (!classifyDone.value || analysisStale.value)
))
const classifyActionText = computed(() => {
  if (analysisStale.value) return '重新 AI 识别'
  if (!classifyDone.value) return 'AI 参考判类'
  return 'AI 判断已是最新'
})

function resetClassification() {
  classifyGeneration += 1
  classifyLoading.value = false
  classifyDone.value = false
  classResult.value = null
  barProgress.value = []
  lastClassifyInput.value = null
  classifyUpdatedAt.value = ''
  aiVerdict.value = ''
}

function onOcrFieldInput(field) {
  field.edited = true
  ocrDirty.value = true
  ocrConfirmed.value = false
}

/* ─── Upload handlers ───────────────────────────────────────────────── */
function openFileDialog() {
  fileInputRef.value?.click()
}

function onFileInputChange(e) {
  const file = e.target.files?.[0]
  if (file) handleFile(file)
}

function onDrop(e) {
  const file = e.dataTransfer?.files?.[0]
  if (file) handleFile(file)
}

function handleFile(file) {
  if (pickedURL.value) URL.revokeObjectURL(pickedURL.value)
  origRef.value      = ''
  ocrLayout.value    = null
  applicationDraft.value = null
  structureProposal.value = null
  structureRunId.value = ''
  structureStatus.value = ''
  structureLoading.value = false
  lastStructureInput.value = null
  ocrFields.value    = []
  details.value      = []
  keywords.value     = []
  pickedFile.value  = file
  pickedURL.value   = URL.createObjectURL(file)
  pickedIsImg.value = file.type.startsWith('image/')
  wordPreviewHtml.value = ''
  startRecognize()
}

function repick() {
  ocrGeneration += 1
  if (pickedURL.value) URL.revokeObjectURL(pickedURL.value)
  pickedFile.value   = null
  pickedURL.value    = null
  pickedIsImg.value  = false
  wordPreviewHtml.value = ''
  origRef.value      = ''
  scanning.value     = false
  ocrVisible.value   = false
  ocrLoading.value   = false
  ocrDone.value      = false
  ocrFailed.value    = false
  manualMode.value   = false
  ocrFields.value    = []
  ocrStatusText.value = ''
  applicationDraft.value = null
  corrections.value  = []
  keywordsLoading.value = false
  keywords.value     = []
  kwAddInput.value   = ''
  ocrConfirmed.value = false
  resetClassification()
  successVisible.value = false
  createdId.value    = ''
  activeStep.value   = 0
  if (fileInputRef.value) fileInputRef.value.value = ''
}

function openOriginal() {
  if (pickedURL.value) window.open(pickedURL.value, '_blank', 'noopener,noreferrer')
}

/* ─── OCR（真实后端接口）────────────────────────────────────────────── */
// 后端 fields（snake→中文标签）映射表。右侧表单只展示 AI/结构化结果；
// 本地 OCR regex 候选不再作为表单底稿，避免表格串行 OCR 时把相邻栏位错填进业务字段。
const OCR_FIELD_MAP = [
  { k: '申请人类型', key: 'applicant_type', type: 'input'    },
  { k: '申请人',     key: 'applicant',      type: 'input'    },
  { k: '工作单位',   key: 'work_unit',      type: 'input'    },
  { k: '证件类型',   key: 'id_type',        type: 'input'    },
  { k: '证件号码',   key: 'idcard',         type: 'input'    },
  { k: '联系电话',   key: 'phone',          type: 'input'    },
  { k: '电子邮箱',   key: 'email',          type: 'input'    },
  { k: '邮政编码',   key: 'postcode',       type: 'input'    },
  { k: '通信地址',   key: 'address',        type: 'input'    },
  { k: '申请内容',   key: 'content',        type: 'textarea' },
  { k: '用途描述',   key: 'purpose',        type: 'textarea' },
  { k: '获取方式',   key: 'get_way',        type: 'input'    },
  { k: '答复方式',   key: 'reply_way',      type: 'input'    },
  { k: '申请日期',   key: 'apply_date',     type: 'input'    },
]

// 可信度必须由后端证据判断；“非空”本身不代表识别可信。
function buildOcrRows(fields = {}, fieldStatus = {}) {
  return OCR_FIELD_MAP.map(m => {
    const v = (fields[m.key] || '').trim()
    return {
      k: m.k,
      v,
      conf: v && fieldStatus[m.key] === 'reliable' ? 'ok' : 'warn',
      type: m.type,
    }
  })
}

// OCR 引擎未就绪 / 调用失败 → 降级为空白可编辑字段，全部标疑，流程不中断
function degradeToManual() {
  ElMessage.warning('OCR 暂不可用，请人工录入')
  origRef.value        = ''
  ocrLayout.value     = null
  applicationDraft.value = null
  structureProposal.value = null
  structureRunId.value = ''
  structureStatus.value = ''
  structureLoading.value = false
  ocrFields.value     = buildOcrRows({})   // 5 项全空 → 全 warn
  details.value       = [{ text: '', text_resolved: '', keywords: [] }]
  curDetail.value     = 0
  ocrStatusText.value = 'OCR 暂不可用 · 请逐项人工录入'
  ocrFailed.value     = true                // 失败态：展示重试入口，且不显示“已识别”
  manualMode.value    = true
}

// 结构化请求异常只切换为人工录入，不使用本地规则伪造模型结果。
function showAiExtractionFailure(res) {
  ElMessage.error('AI 识别失败，请稍后重试')
  structureStatus.value = 'EXTRACT_ERROR'
  if (!ocrFields.value.length) ocrFields.value = buildOcrRows({})
  if (!details.value.length) setDetails([], '')
  if (!keywords.value.length && Array.isArray(res?.keywords)) {
    keywords.value = res.keywords
  }
  ocrStatusText.value = 'OCR 完成 · AI 识别失败'
  ocrFailed.value     = false
  manualMode.value    = true
}

async function startRecognize() {
  const generation = ++ocrGeneration
  resetClassification()
  // 新文件从空引用开始；只有当前 generation 的成功响应可以绑定原件。
  origRef.value        = ''
  activeStep.value    = 1
  ocrVisible.value    = true
  ocrLoading.value    = true
  ocrDone.value       = false
  ocrConfirmed.value  = false
  ocrStatusText.value = '识别中，请稍等…'
  scanning.value      = true
  corrections.value   = []
  ocrFailed.value     = false
  manualMode.value    = false
  ocrDirty.value      = false

  try {
    const res = await intakeOcr(pickedFile.value)
    if (generation !== ocrGeneration) return
    // available=false 表示后端 OCR 引擎未就绪 → 降级人工录入
    if (!res || res.available === false) {
      degradeToManual()
    } else {
      ocrLayout.value = res.ocr_layout || null
      corrections.value = Array.isArray(res.corrections) ? res.corrections : []
      origRef.value = res.orig_ref || ''
      wordPreviewHtml.value = res.preview?.format === 'html' ? (res.preview.html || '') : ''
      // 唯一一次结构化调用同时生成表单字段、事项、案件上下文和检索标签。
      const structured = await completeStructure(res, generation)
      if (generation !== ocrGeneration) return
      if (!structured) showAiExtractionFailure(res)
    }
  } catch (e) {
    if (generation !== ocrGeneration) return
    degradeToManual()
  } finally {
    if (generation !== ocrGeneration) return
    scanning.value   = false
    ocrLoading.value = false
    ocrDone.value    = true
  }
}

function draftItems(draft) {
  return (draft?.request_items || []).map(item => ({
    text: item.raw_quote || '',
    text_resolved: item.normalized_request || item.raw_quote || '',
    keywords: [...new Set((item.search_tags || []).filter(Boolean))].slice(0, 8),
    context_refs: [...new Set((item.context_refs || []).filter(Boolean))],
  }))
}

function applyApplicationDraft(result) {
  const draft = result?.draft
  if (!draft?.fields) return false
  applicationDraft.value = draft
  structureProposal.value = draft.request_structure || result.structure || null
  structureRunId.value = result.run_id || ''
  structureStatus.value = result.status || ''
  const fields = {}
  const fieldStatus = {}
  for (const [name, field] of Object.entries(draft.fields)) {
    fields[name] = typeof field?.value === 'string' ? field.value : ''
    fieldStatus[name] = field?.status || 'missing'
  }
  ocrFields.value = buildOcrRows(fields, fieldStatus)
  lastStructureInput.value = currentFieldValues()
  applyClassification(draft.classification)
  const items = draftItems(draft)
  keywords.value = [...new Set(items.flatMap(item => item.keywords))]
  setDetails(items, fields.content)
  const warnCnt = ocrFields.value.filter(field => field.conf === 'warn').length
  ocrStatusText.value = warnCnt
    ? `识别完成 · ${warnCnt} 项存疑，请核对`
    : '识别完成'
  manualMode.value = draft.review?.status !== 'READY' || warnCnt > 0
  return true
}

async function completeStructure(res, generation) {
  if (!res?.text) return false
  structureLoading.value = true
  try {
    const result = await proposeIntakeStructure({
      ocr_text: res.text,
      ocr_layout: res.ocr_layout || {},
      orig_ref: res.orig_ref || '',
    })
    if (generation !== ocrGeneration) return false
    if (result?.status !== 'VALID') {
      structureStatus.value = result?.status || 'MODEL_ERROR'
      return false
    }
    const applied = applyApplicationDraft(result)
    if (!applied) structureStatus.value = result?.status || 'MODEL_ERROR'
    return applied
  } catch {
    if (generation === ocrGeneration) structureStatus.value = 'MODEL_ERROR'
    return false
  } finally {
    if (generation === ocrGeneration) structureLoading.value = false
  }
}

function currentFieldValues() {
  return Object.fromEntries(OCR_FIELD_MAP.map(({ k, key }) => [key, fieldVal(k)]))
}

async function rerunRecognition() {
  if (!ocrDone.value || structureLoading.value || classifyLoading.value) return
  const fields = currentFieldValues()
  if (!fields.content) {
    ElMessage.warning('申请内容为空，无法进行 AI 识别')
    return
  }
  const generation = ocrGeneration
  const inputSnapshot = JSON.stringify(fields)
  structureLoading.value = true
  try {
    const result = await proposeIntakeStructure({
      ocr_text: ocrLayout.value?.text || fields.content,
      ocr_layout: ocrLayout.value || {},
      orig_ref: origRef.value,
      fields,
      rebuild_from_fields: true,
    })
    if (generation !== ocrGeneration) return
    if (inputSnapshot !== JSON.stringify(currentFieldValues())) {
      ElMessage.warning('识别期间内容再次发生修改，本次结果未覆盖当前输入')
      return
    }
    if (result?.status !== 'VALID' || !applyApplicationDraft(result)) {
      throw new Error('模型未返回有效的申请事项结构')
    }
    ocrDirty.value = false
  } catch (e) {
    if (generation === ocrGeneration) ElMessage.error('AI 重新识别失败：' + e.message)
  } finally {
    if (generation === ocrGeneration) structureLoading.value = false
  }
}

function runAiAction() {
  return analysisStale.value ? rerunRecognition() : runClassify()
}

/* ─── Keyword management ────────────────────────────────────────────── */
function removeKeyword(i) {
  keywords.value.splice(i, 1)
}

function addKeyword() {
  const v = kwAddInput.value.trim()
  if (v && !keywords.value.includes(v)) keywords.value.push(v)
  kwAddInput.value = ''
}

/* ─── AI classification（真实后端 LLM 判类，替代 mock）──────────────── */
// 从核对表按标签取值，喂给后端判类
function fieldVal(label) {
  const row = ocrFields.value.find(f => f.k === label)
  return row ? (row.v || '').trim() : ''
}

async function runClassify() {
  if (!ocrDone.value || classifyLoading.value) return
  const input = { ...currentClassifyInput.value }
  if (!input.content) {
    ElMessage.warning('申请内容为空，无法进行 AI 判断')
    return
  }
  const generation = ++classifyGeneration
  classifyLoading.value = true
  if (!classResult.value) barProgress.value = [0, 0, 0]

  try {
    const res = await intakeClassify(input)
    if (generation !== classifyGeneration) return
    applyClassification(res, generation)
  } catch (e) {
    if (generation !== classifyGeneration) return
    ElMessage.error('AI 判类失败：' + e.message)
  } finally {
    if (generation === classifyGeneration) classifyLoading.value = false
  }
}

function applyClassification(result, generation = classifyGeneration) {
  if (!result?.topLabel || !Array.isArray(result?.items)) return false
  classResult.value = result
  aiVerdict.value = result.topLabel
  lastClassifyInput.value = { ...currentClassifyInput.value }
  const now = new Date()
  classifyUpdatedAt.value = [now.getHours(), now.getMinutes(), now.getSeconds()]
    .map(value => String(value).padStart(2, '0'))
    .join(':')
  classifyDone.value = true
  nextTick(() => {
    setTimeout(() => {
      if (generation !== classifyGeneration) return
      barProgress.value = result.items.map(item => item.prob)
    }, 60)
  })
  return true
}


/* ─── Submit to pool ────────────────────────────────────────────────── */
// 从已核对的 OCR 字段取值（label → value）
function ocrVal(label) {
  return (ocrFields.value.find(f => f.k === label)?.v || '').trim()
}

function structureForSubmit(detailItems) {
  if (!structureProposal.value) return null
  const structure = JSON.parse(JSON.stringify(structureProposal.value))
  const proposed = (structure.groups || []).flatMap((group) => group.items || [])
  if (proposed.length !== detailItems.length) return null
  proposed.forEach((item, index) => {
    const edited = detailItems[index]
    item.raw_quote = edited.text
    item.normalized_request = edited.text_resolved || edited.text
    item.search_intent = item.search_intent || {}
    for (const field of ['exact_phrases', 'document_numbers', 'document_names', 'subjects', 'agencies', 'locations', 'time_ranges']) {
      item.search_intent[field] = []
    }
    item.search_intent.exact_phrases = edited.keywords
    item.search_intent.query_variants = [...new Set([item.normalized_request, item.raw_quote].filter(Boolean))]
    item.context_refs = [...new Set((edited.context_refs || []).filter(Boolean))]
    if (!item.requested_object && edited.keywords.length) item.requested_object = edited.keywords[0]
  })
  return structure
}

async function intakeSubmit() {
  if (submitting.value) return
  const applicant = ocrVal('申请人')
  const content   = ocrVal('申请内容')
  if (!applicant || !content) {
    ElMessage.error('申请人与申请内容不能为空，请核对识别结果')
    return
  }
  if (!recvDate.value || !dueDate.value) {
    ElMessage.error('收件时间与截止时间为必填，请选择')
    return
  }
  if (dueDate.value < recvDate.value) {
    ElMessage.error('截止时间不能早于收件时间')
    return
  }
  if (analysisStale.value) {
    try {
      await ElMessageBox.confirm(
        '用于 AI 识别的表单内容已发生修改，当前申请事项、检索标签或分类结果可能与最新内容不一致。建议返回并重新识别；如已人工核对，也可继续归入经办池。',
        'AI 识别结果未更新',
        {
          type: 'warning',
          confirmButtonText: '仍然归入经办池',
          cancelButtonText: '返回重新识别',
          closeOnClickModal: false,
        },
      )
    } catch {
      return
    }
  }
  // 受理业务类型来自统一识别结果或登记员主动重判；没有有效结果时留空，
  // 由后端明确标记为待人工判定，不在建件阶段追加模型或规则判类。
  const bizType = hasCurrentClassification.value ? (aiVerdict.value || '') : ''
  const bizConf = hasCurrentClassification.value ? (classResult.value?.confidence || 0) : 0
  // 入参对齐后端 CreateCaseIn（server/main.py）；除渠道外全部取自图片抽取值
  // 申请明细（§18.2）：以人工纠偏后的明细卡片为准；>1 条后端落复合件，单条走单件
  const detailItems = details.value
    .map(d => ({
      text: (d.text || d.text_resolved || '').trim(),
      text_resolved: (d.text_resolved || d.text || '').trim(),
      keywords: (d.keywords || []).filter(Boolean),
      context_refs: [...new Set((d.context_refs || []).filter(Boolean))],
    }))
    .filter(d => d.text || d.text_resolved)
  // 件级关键词以「诉求关键词并集」为源（已去掉整体关键词提取，诉求关键词为唯一权威来源）
  const caseKeywords = [...new Set(detailItems.flatMap(d => d.keywords))]
  const finalStructure = structureForSubmit(detailItems)
  const payload = {
    applicant,
    content,
    applicant_type: ocrVal('申请人类型') || '个人',
    work_unit:  ocrVal('工作单位'),
    id_type:    ocrVal('证件类型'),
    idcard:     ocrVal('证件号码'),
    phone:      ocrVal('联系电话'),
    email:      ocrVal('电子邮箱'),
    postcode:   ocrVal('邮政编码'),
    address:    ocrVal('通信地址'),
    purpose:    ocrVal('用途描述'),
    application_statement: applicationDraft.value?.reply_narrative?.application_statement ?? content,
    supplemental_purpose: applicationDraft.value?.reply_narrative?.supplemental_purpose ?? ocrVal('用途描述'),
    get_way:    ocrVal('获取方式') || '电子数据',
    reply_way:  ocrVal('答复方式') || '电子邮件',
    apply_date: ocrVal('申请日期'),
    recv_date:  recvDate.value,
    due_date:   dueDate.value,
    orig_file:  origRef.value,
    channel: '网上申请',
    keywords: caseKeywords,
    biz_type: bizType,
    biz_type_confidence: bizConf,   // 后端据把握度定「待人工判定」，不再前端恒定
    items: detailItems,
    case_context: applicationDraft.value?.case_context || {},
    structure: finalStructure || undefined,
    structure_run_id: structureRunId.value,
  }
  submitting.value = true
  try {
    const res = await createCase(payload)
    createdId.value     = res?.id || ''
    activeStep.value    = 3   // 越过最后一步（3 步 0-2），让「归入经办池」落到完成(success)态
    successVisible.value = true
    ElMessage.success(res?.id ? `已归档，办件编号 ${res.id}` : '已归入经办公开件池')
  } catch (e) {
    ElMessage.error('归档失败：' + e.message)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">

    <!-- ── Step bar ── -->
    <el-steps :active="activeStep" finish-status="success" class="intake-steps">
      <el-step title="上传原件" />
      <el-step title="识别核对" />
      <el-step title="归入经办池" />
    </el-steps>

    <!-- ── Success result ── -->
    <el-result
      v-if="successVisible"
      icon="success"
      title="已归入经办公开件池"
      :sub-title="createdId
        ? `办件编号 ${createdId} · AI 判类：依申请公开件（96%）· 人工核对已确认 · 等待经办人员认领办理`
        : 'AI 判类：依申请公开件（96%）· 人工核对已确认 · 等待经办人员认领办理'"
      class="intake-result"
    >
      <template #extra>
        <el-button type="primary" @click="repick">继续收件</el-button>
        <el-button @click="repick">返回</el-button>
      </template>
    </el-result>

    <!-- ── Main two-column grid ── -->
    <div v-else class="intake-grid">

      <!-- ───────────────── Left column: upload / preview ───────────── -->
      <div class="intake-col-left">

        <!-- Upload zone (before file selection) -->
        <div
          v-if="!pickedFile"
          class="upload-zone"
          role="button"
          tabindex="0"
          @click="openFileDialog"
          @keydown.enter="openFileDialog"
          @dragover.prevent
          @drop.prevent="onDrop"
        >
          <input
            ref="fileInputRef"
            type="file"
            accept="image/*,.pdf,.doc,.docx,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            style="display: none"
            @change="onFileInputChange"
          />
          <el-icon class="upload-icon" :size="48" color="var(--primary)">
            <UploadFilled />
          </el-icon>
          <div class="upload-ph">点击选择 / 拍照上传申请件</div>
          <div class="upload-sub">支持 JPG · PNG · PDF · DOC · DOCX，最大 20 MB</div>
        </div>

        <!-- File preview card (after selection) -->
        <div v-else class="file-card">
          <!-- Original preview with scan animation -->
          <div class="file-thumb" :class="{ scanning, 'file-thumb--document': pickedIsPdf || pickedIsWord }">
            <template v-if="pickedIsImg">
              <el-image
                :src="pickedURL"
                :preview-src-list="[pickedURL]"
                :initial-index="0"
                fit="contain"
                hide-on-click-modal
                preview-teleported
                class="thumb-img"
                alt="原件预览"
              />
              <div class="thumb-hint">
                <el-icon :size="13"><ZoomIn /></el-icon>
                <span>点击查看大图</span>
              </div>
            </template>
            <iframe
              v-else-if="pickedIsPdf"
              :src="pickedURL"
              class="document-preview-frame"
              title="PDF 原件预览"
            ></iframe>
            <iframe
              v-else-if="pickedIsWord && wordPreviewHtml"
              :srcdoc="wordPreviewHtml"
              sandbox=""
              class="document-preview-frame"
              title="Word 原件预览"
            ></iframe>
            <div v-else-if="pickedIsWord" class="document-preview-loading">
              <el-icon v-if="ocrLoading" class="is-loading" :size="28" color="var(--primary)"><Loading /></el-icon>
              <el-icon v-else :size="38" color="var(--primary)"><Document /></el-icon>
              <span>{{ ocrLoading ? '正在生成 Word 预览…' : 'Word 原件暂时无法预览' }}</span>
            </div>
            <div v-else class="pdf-icon">
              <el-icon :size="42" color="var(--primary)"><Document /></el-icon>
              <span>暂不支持预览</span>
            </div>
          </div>
          <!-- Meta row -->
          <div class="file-meta">
            <div class="file-name" :title="pickedFile.name">{{ pickedFile.name }}</div>
            <div class="file-info">
              <span class="file-size">{{ (pickedFile.size / 1024).toFixed(0) }} KB</span>
              <el-tag v-if="ocrDone && manualMode && !ocrFailed" type="warning" size="small" effect="plain">待人工核对</el-tag>
              <el-tag v-else-if="ocrDone && !ocrFailed" type="success" size="small" effect="plain">已识别</el-tag>
              <el-tag v-else-if="ocrFailed" type="warning" size="small" effect="plain">识别失败</el-tag>
            </div>
          </div>
          <div class="file-actions">
            <el-button v-if="pickedIsPdf" size="small" @click="openOriginal">
              <el-icon><FullScreen /></el-icon>打开原件
            </el-button>
            <el-button size="small" @click="repick">重新选择</el-button>
          </div>
        </div>
      </div>

      <!-- ───────────────── Right column: OCR + classify ────────────── -->
      <div class="intake-col-right">

        <!-- Placeholder before upload -->
        <div v-if="!ocrVisible" class="ocr-placeholder">
          <el-icon :size="52" color="var(--text-3)"><Aim /></el-icon>
          <div class="ocr-placeholder-text">上传申请表原件</div>
        </div>

        <!-- OCR section (after upload) -->
        <div v-else class="ocr-section">

          <!-- Section header -->
          <div class="ocr-head">
            <span class="ocr-head-title">拍照识别与人工核对</span>
            <div class="ocr-head-right">
              <el-button
                v-if="(ocrFailed || manualMode) && !ocrLoading"
                type="primary"
                size="small"
                @click="startRecognize"
              ><el-icon><Refresh /></el-icon> 重试识别</el-button>
              <span
                v-if="!ocrLoading"
                class="ocr-head-status"
                :class="{ 'status-warn': ocrStatusText.includes('存疑') || ocrStatusText.includes('需核对') || ocrStatusText.includes('暂不可用') || ocrStatusText.includes('未完成') }"
              >{{ ocrStatusText }}</span>
            </div>
          </div>

          <!-- Scanning/loading state -->
          <div v-if="ocrLoading" class="ocr-loading">
            <el-icon class="is-loading" :size="20" color="var(--primary)"><Loading /></el-icon>
            <span>{{ structureLoading ? '正在理解申请内容…' : 'OCR 识别中，请稍等…' }}</span>
          </div>

          <!-- OCR result (after recognition) -->
          <template v-else-if="ocrDone">

            <!-- Editable field rows -->
            <div class="ocr-rows">
              <div
                v-for="(field, idx) in ocrFields"
                :key="idx"
                class="ocr-row"
                :class="{ 'ocr-row--warn': field.conf === 'warn' }"
              >
                <div class="ocr-row-label">{{ field.k }}</div>
                <div class="ocr-row-input">
                  <el-input
                    v-if="field.type === 'input'"
                    v-model="field.v"
                    size="small"
                    :status="field.conf === 'warn' ? 'warning' : ''"
                    @input="onOcrFieldInput(field)"
                  />
                  <el-input
                    v-else
                    v-model="field.v"
                    type="textarea"
                    :rows="3"
                    size="small"
                    :status="field.conf === 'warn' ? 'warning' : ''"
                    @input="onOcrFieldInput(field)"
                  />
                </div>
                <div class="ocr-row-conf">
                  <el-tag
                    v-if="field.edited"
                    type="warning"
                    size="small"
                    effect="plain"
                  >人工已修改</el-tag>
                  <el-tag
                    v-else-if="field.conf === 'ok'"
                    type="success"
                    size="small"
                    effect="plain"
                  >识别可信</el-tag>
                  <el-tag
                    v-else
                    type="warning"
                    size="small"
                    effect="plain"
                  >存疑请核对</el-tag>
                </div>
              </div>
            </div>

            <!-- 申请明细拆分（§18.2）：多诉求自动拆成多明细卡片，人工可纠偏；>1 条归档为复合件 -->
            <div class="detail-section">
              <div class="detail-head">
                <span class="detail-title">申请明细拆分</span>
                <el-tag :type="isComposite ? 'warning' : 'info'" size="small" effect="plain" round>
                  {{ isComposite ? `复合件 · ${details.filter(d => (d.text || '').trim()).length} 项` : '单一诉求' }}
                </el-tag>
                <el-tag v-if="structureLoading" type="info" size="small" effect="plain">结构化中</el-tag>
                <el-tag v-else-if="['VALID', 'REPAIRED'].includes(structureStatus)" type="success" size="small" effect="plain">结构已生成</el-tag>
              </div>
              <!-- 书签导航：一次只显示当前一条诉求；不换行，超出横向滚动 + 前后翻页箭头（对齐 CompositeWorkbench） -->
              <div class="detail-rail">
                <button v-if="showDetailArrows" class="detail-arrow" @click="detailPage(-1)" title="向前">‹</button>
                <div class="detail-tabs" ref="detailTabsEl">
                  <button
                    v-for="(d, i) in details" :key="i"
                    class="detail-chip" :class="{ active: i === curDetail, filled: (d.text || '').trim() }"
                    @click="curDetail = i"
                  >{{ segLabel(i + 1) }}</button>
                  <button class="detail-chip detail-chip-add" @click="addDetail">＋</button>
                </div>
                <button v-if="showDetailArrows" class="detail-arrow" @click="detailPage(1)" title="向后">›</button>
              </div>
              <div v-if="details[curDetail]" class="detail-card">
                <div class="dc-h">
                  <span class="dc-no">{{ segLabel(curDetail + 1) }}</span>
                  <el-button v-if="details.length > 1" link type="danger" size="small" @click="removeDetail(curDetail)">删除本段</el-button>
                </div>
                <el-input v-model="details[curDetail].text" type="textarea" :rows="3" size="small" placeholder="该条申请事项原文" @input="editDetailText(details[curDetail])" />
                <div class="dc-kw">
                  <el-tag v-for="k in details[curDetail].keywords" :key="k" closable size="small" class="dc-kw-chip" @close="removeKw(details[curDetail], k)">{{ k }}</el-tag>
                  <input class="dc-kw-add" placeholder="+ 检索标签，回车添加" @keydown.enter.prevent="addKw(details[curDetail], $event)" />
                </div>
              </div>
            </div>

            <!-- 办理时限：收件时间 / 截止时间人工录入（必填，精确到时分秒，不预填、引导点选） -->
            <div class="intake-dates">
              <div class="idate-item">
                <label class="idate-label">收件时间<span class="req">*</span></label>
                <el-date-picker
                  v-model="recvDate" type="datetime" value-format="YYYY-MM-DD HH:mm:ss"
                  placeholder="点击选择收件时间" size="default" style="width: 220px"
                />
              </div>
              <div class="idate-item">
                <label class="idate-label">截止时间<span class="req">*</span></label>
                <el-date-picker
                  v-model="dueDate" type="datetime" value-format="YYYY-MM-DD HH:mm:ss"
                  :disabled-date="dueDisabledDate"
                  placeholder="选择收件时间后自动计算" size="default" style="width: 220px"
                />
                <el-tooltip
                  v-if="dueLimit"
                  placement="top"
                  :content="`法定截止 ${dueLimit}（自收件起 20 个工作日，剔周末/节假日；可提前，不得延后）`"
                >
                  <el-icon class="idate-hint"><QuestionFilled /></el-icon>
                </el-tooltip>
              </div>
            </div>

            <!-- 核对 gate：登记员只对「收件完整、录入准确」负责；类型定性交经办人复判 -->
            <div class="ocr-gate">
              <el-checkbox v-model="ocrConfirmed" class="gate-checkbox">
                我已核对，收件信息完整、录入准确
              </el-checkbox>
              <div v-if="canIntake" class="gate-actions">
                <el-button
                  type="primary" class="gate-primary" :loading="submitting"
                  :disabled="!ocrConfirmed || structureLoading" @click="intakeSubmit"
                >
                  <el-icon><FolderChecked /></el-icon>
                  收件完整，归入经办池
                </el-button>
                <el-button
                  :loading="classifyLoading"
                  :disabled="!canRunClassify"
                  @click="runAiAction"
                >
                  <el-icon><MagicStick /></el-icon>
                  {{ classifyActionText }}
                </el-button>
              </div>
              <div v-else class="intake-readonly">只读权限，不可归档建件</div>
            </div>

            <div v-if="analysisStale" class="classify-stale" role="status">
              <el-icon><WarningFilled /></el-icon>
              <span>表单内容已修改，当前 AI 识别结果可能已失效。</span>
              <el-button link type="primary" :loading="structureLoading || classifyLoading" @click="rerunRecognition">
                重新 AI 识别
              </el-button>
            </div>

            <!-- Classify loading -->
            <div v-if="classifyLoading" class="classify-loading">
              <el-icon class="is-loading" :size="18" color="var(--primary)"><Loading /></el-icon>
              <span>泰小助正在判类…</span>
            </div>

            <!-- AI 参考判类（仅参考，不作登记员定性；最终类型由经办人复判） -->
            <div
              v-if="classifyDone && classResult"
              class="classify-box"
              :class="{ 'is-stale': classifyStale, 'is-refreshing': classifyLoading }"
            >
              <div class="classify-header">
                <span class="classify-verdict-label">AI 建议</span>
                <el-tag type="info" effect="plain">{{ classResult.topLabel }}</el-tag>
                <el-tag v-if="classResult.nature" type="info" effect="plain" class="classify-nature-tag">
                  业务领域 · {{ classResult.nature }}
                </el-tag>
                <el-tag v-if="classifyStale" type="warning" effect="plain">结果已过期</el-tag>
                <span class="classify-confidence">把握度 <strong>{{ classResult.confidence }}%</strong></span>
              </div>

              <div class="classify-basis" :class="{ stale: classifyStale }">
                {{ classifyStale ? '基于修改前内容' : '基于当前核对内容' }} · {{ classifyUpdatedAt }} 更新
              </div>

              <div class="classify-result-body">
                <!-- Probability bars -->
                <div class="classify-bars">
                  <div v-for="(item, i) in classResult.items" :key="item.label" class="classify-row">
                    <span class="classify-label">{{ item.label }}</span>
                    <div class="cbar"><div class="cbar-inner" :style="{ width: (barProgress[i] ?? 0) + '%' }"></div></div>
                    <span class="classify-prob" :class="{ 'prob-primary': item.prob > 50 }">{{ item.prob }}%</span>
                  </div>
                </div>

                <!-- Judge rationale -->
                <div class="classify-reason">
                  <div class="classify-reason-label">判定依据</div>
                  <div class="classify-reason-text">{{ classResult.reason }}</div>
                </div>
              </div>
            </div>

          </template>
        </div>
      </div>
    </div>

  </div>
</template>

<style scoped>
/* ── Page ─────────────────────────────────────────────────────────── */
.page { animation: fade .3s; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: none; }
}
.page-head       { margin-bottom: var(--sp-lg); }
.page-title      { font-size: 20px; font-weight: 600; margin-bottom: var(--sp-xs); }
.page-sub        { color: var(--text-2); font-size: 13px; }

/* ── Step bar ─────────────────────────────────────────────────────── */
.intake-steps    { margin-bottom: var(--sp-lg); }

/* ── Success result card ──────────────────────────────────────────── */
.intake-result {
  background: var(--surface);
  border-radius: var(--r-lg);
  box-shadow: var(--shadow);
  padding: var(--sp-xl);
}

/* ── Two-column grid ──────────────────────────────────────────────── */
.intake-grid {
  display: grid;
  grid-template-columns: minmax(280px, 360px) 1fr;
  gap: var(--sp-lg);
  align-items: start;
}
/* 关键：grid 子项默认 min-width:auto(按内容撑开)，会让书签行把右栏顶宽、撑破页面。
   置 min-width:0 让右栏可收缩，书签行的 overflow-x 才真正内部滚动、页面不变形。 */
.intake-col-left,
.intake-col-right { min-width: 0; }
@media (max-width: 1080px) {
  .intake-grid { grid-template-columns: 1fr; }
}

/* ── Upload zone ──────────────────────────────────────────────────── */
.upload-zone {
  border: 1.5px dashed #C3D0E8;
  border-radius: var(--r-md);
  background: #F7F9FE;
  padding: var(--sp-xl) var(--sp-md);
  text-align: center;
  cursor: pointer;
  transition: border-color .2s, background .2s;
  margin-bottom: var(--sp-md);
  outline: none;
}
.upload-zone:hover,
.upload-zone:focus {
  border-color: var(--primary);
  background: #EEF3FF;
}
.upload-icon    { margin: 0 auto var(--sp-sm); }
.upload-ph      { font-size: 14px; font-weight: 500; color: var(--text); margin-bottom: 6px; }
.upload-sub     { font-size: 12px; color: var(--text-3); }

/* ── File preview card ────────────────────────────────────────────── */
.file-card {
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  background: var(--surface);
  padding: var(--sp-md);
  margin-bottom: var(--sp-md);
}
.file-thumb {
  border-radius: var(--r-base);
  overflow: hidden;
  background: #F7F9FE;
  min-height: 140px;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  margin-bottom: var(--sp-sm);
}
.file-thumb--document {
  align-items: stretch;
  height: min(62vh, 640px);
  min-height: 420px;
  border: 1px solid #D8DEE8;
  background: #EEF1F5;
}
.document-preview-frame {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: #fff;
}
.document-preview-loading {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--text-2);
  font-size: 13px;
}
.file-thumb img {
  width: 100%;
  max-height: 260px;
  object-fit: contain;
  display: block;
}
/* el-image 容器铺满，内部图缩放光标；点击弹出全屏预览 */
.thumb-img {
  width: 100%;
  display: block;
  cursor: zoom-in;
}
/* hover 底部提示条（深蓝灰半透明，符合政务克制、不跳色）；不拦截点击 */
.thumb-hint {
  position: absolute;
  left: 0; right: 0; bottom: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 5px 0;
  font-size: 12px;
  color: #fff;
  background: rgba(30, 45, 75, .55);
  opacity: 0;
  transition: opacity .2s;
  pointer-events: none;
  z-index: 2;
}
.file-thumb:hover .thumb-hint { opacity: 1; }
.pdf-icon {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  color: var(--text-2);
  font-size: 13px;
}

/* Scan animation via ::after pseudo-element */
.file-thumb.scanning::after {
  content: '';
  position: absolute;
  left: 0; right: 0; top: 0;
  height: 3px;
  background: linear-gradient(90deg, transparent, var(--primary), transparent);
  box-shadow: 0 0 12px 3px rgba(44, 99, 255, .4);
  animation: scanLine 1.6s ease-in-out forwards;
}
@keyframes scanLine {
  0%   { top: 0;    opacity: 1; }
  100% { top: 100%; opacity: 0; }
}

.file-meta { margin-bottom: 4px; }
.file-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
  margin-bottom: 4px;
}
.file-info   { display: flex; align-items: center; gap: var(--sp-sm); }
.file-size   { font-size: 12px; color: var(--text-3); }
.file-actions { display: flex; flex-wrap: wrap; gap: var(--sp-xs); margin-top: var(--sp-sm); }

@media (max-width: 640px) {
  .file-thumb--document { height: 520px; min-height: 360px; }
}

/* ── Tips card ────────────────────────────────────────────────────── */
.tips-card { border: 1px solid var(--border); border-radius: var(--r-lg); }
:deep(.tips-card .el-card__body) { padding: var(--sp-md); }
.tips-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  margin-bottom: var(--sp-sm);
}
.tips-list {
  list-style: none;
  padding: 0;
}
.tips-list li {
  font-size: 12.5px;
  color: var(--text-2);
  padding: 3px 0 3px 16px;
  position: relative;
  line-height: 1.6;
}
.tips-list li::before {
  content: '·';
  position: absolute;
  left: 4px;
  color: var(--primary);
  font-weight: 700;
}

/* ── OCR placeholder ──────────────────────────────────────────────── */
.ocr-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 240px;
  gap: var(--sp-md);
  border: 1px dashed var(--border);
  border-radius: var(--r-lg);
  background: var(--surface);
}
.ocr-placeholder-text { font-size: 13px; color: var(--text-3); }

/* ── OCR section ──────────────────────────────────────────────────── */
.ocr-section {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  padding: var(--sp-lg);
  box-shadow: var(--shadow);
}
.ocr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sp-md);
}
.ocr-head-title  { font-size: 15px; font-weight: 600; color: var(--text); }
.ocr-head-right  { display: flex; align-items: center; gap: var(--sp-sm); }
.ocr-head-status { font-size: 12px; color: var(--text-3); }
.ocr-head-status.status-warn { color: #8A6100; font-weight: 500; }
.ocr-text-hint   { font-size: 12.5px; color: var(--text-2); line-height: 1.6; margin-bottom: var(--sp-sm); }

.ocr-loading {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: var(--sp-md) 0;
  color: var(--text-2);
  font-size: 13px;
}

/* ── OCR field rows ───────────────────────────────────────────────── */
.ocr-rows { margin-bottom: var(--sp-md); }

/* 本县区划纠错提示：政务克制配色，无跳色（守 UI 铁律） */
.ocr-correct {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px;
  margin-bottom: var(--sp-md); padding: 8px 12px;
  background: #F4F7FE; border: 1px solid #D8E0F5; border-radius: var(--r-base);
  font-size: 12.5px; color: var(--text-2);
}
.ocr-correct .el-icon { color: var(--primary); }
.ocr-correct-item { color: var(--text-3); }
.ocr-correct-item b { color: var(--primary); font-weight: 600; }
.ocr-correct-item em { font-style: normal; color: var(--text-3); }

.ocr-row {
  display: grid;
  grid-template-columns: 76px 1fr 88px;
  gap: 8px var(--sp-md);
  align-items: start;
  padding: 10px 0;
  border-bottom: 1px dashed var(--border);
}
.ocr-row:last-child { border-bottom: none; }

.ocr-row-label {
  font-size: 13px;
  color: var(--text-2);
  padding-top: 6px;
  white-space: nowrap;
}
.ocr-row--warn .ocr-row-label { color: #8A6100; }
.ocr-row-input  { min-width: 0; }
.ocr-row-conf   { padding-top: 4px; text-align: right; }

/* ── Keywords ─────────────────────────────────────────────────────── */
.kw-section {
  margin-top: var(--sp-md);
  padding-top: var(--sp-md);
  border-top: 1px dashed var(--border);
  margin-bottom: var(--sp-md);
}
.detail-section { margin-top: var(--sp-md); padding-top: var(--sp-md); border-top: 1px dashed var(--border); min-width: 0; }
.detail-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.detail-title { font-size: 13px; font-weight: 600; color: var(--text); }
/* 书签导航栏（诉求序号 chip，一次一条，对齐 CompositeWorkbench 的 cw2-tabs 政务克制配色） */
/* 诉求书签栏：不换行，超出横向滚动 + 前后翻页箭头（对齐 CompositeWorkbench 的 cw2-rail） */
.detail-rail { display: flex; align-items: center; gap: 6px; margin-bottom: 10px; min-width: 0; }
.detail-tabs { display: flex; flex-wrap: nowrap; gap: 6px; overflow-x: auto; flex: 0 1 auto; min-width: 0; max-width: 100%; scrollbar-width: none; scroll-behavior: smooth; }
.detail-tabs::-webkit-scrollbar { display: none; }
.detail-arrow { flex: none; width: 26px; height: 28px; border: 1px solid var(--border); background: #F4F7FC; border-radius: var(--r-base); color: var(--text-2); cursor: pointer; font-size: 16px; line-height: 1; display: flex; align-items: center; justify-content: center; transition: .15s; }
.detail-arrow:hover { border-color: var(--primary); color: var(--primary); }
.detail-chip {
  flex: none; white-space: nowrap;
  font-size: 12.5px; padding: 4px 12px; border-radius: var(--r-base); cursor: pointer;
  border: 1px solid var(--border); background: #F4F7FC; color: var(--text-2);
  transition: .15s; line-height: 1.4;
}
.detail-chip:hover { border-color: var(--primary); color: var(--primary); }
.detail-chip.active { background: var(--primary); border-color: var(--primary); color: #fff; font-weight: 600; }
.detail-chip.filled:not(.active) { color: #2E7D32; border-color: #BFE0C4; }
.detail-chip-add { color: var(--text-3); font-weight: 600; }
.detail-card { border: 1px solid var(--border); border-radius: var(--r-base); padding: 12px; background: var(--bg, #F7F9FE); }
.dc-h { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.dc-no { font-size: 12.5px; font-weight: 600; color: var(--primary); }
.dc-kw { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; align-items: center; }
.dc-kw-chip { }
.dc-kw-add { border: 1px dashed var(--border); border-radius: var(--r-base); font-size: 12px; padding: 2px 8px; width: 128px; outline: none; background: transparent; color: var(--text); }
.kw-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  margin-bottom: var(--sp-sm);
}
.kw-title    { font-size: 13px; font-weight: 600; color: var(--text); }
.kw-loading  { font-size: 13px; color: var(--text-3); }
.kw-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.kw-chip { cursor: default; }
.kw-add-input { width: 140px !important; }

/* ── Verification gate ────────────────────────────────────────────── */
/* 办理时限：收件/截止时间选择器（必填） */
.intake-dates {
  display: flex; flex-wrap: wrap; gap: 20px;
  padding: var(--sp-md); margin-bottom: var(--sp-md);
  background: #F7F9FE; border: 1px solid var(--border); border-radius: var(--r-md);
}
.idate-item { display: flex; align-items: center; gap: 8px; }
.idate-label { font-size: 13px; color: var(--text-2); white-space: nowrap; }
.idate-label .req { color: var(--danger, #C45656); margin-left: 2px; }
.idate-hint { color: var(--text-3); cursor: help; font-size: 15px; margin-left: 2px; }

.ocr-gate {
  background: #FBF3E4;
  border: 1px solid #F0E1C4;
  border-radius: var(--r-md);
  padding: var(--sp-md);
  margin-bottom: var(--sp-md);
}
.gate-checkbox { align-items: flex-start; line-height: 1.6; }
:deep(.gate-checkbox .el-checkbox__label) {
  white-space: normal;
  line-height: 1.6;
  font-size: 13px;
}
.gate-hint {
  font-size: 12px;
  color: #8A6100;
  margin-top: var(--sp-sm);
  line-height: 1.6;
}

/* ── Classify loading ─────────────────────────────────────────────── */
.classify-loading {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: var(--sp-md) 0;
  font-size: 13px;
  color: var(--text-2);
}

.classify-stale {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-height: 40px;
  margin-bottom: var(--sp-md);
  padding: 8px 12px;
  color: #7A5600;
  background: #FFF8E8;
  border: 1px solid #E8D39D;
  border-radius: var(--r-base);
  font-size: 13px;
}
.classify-stale .el-button { margin-left: auto; flex: none; }

/* ── Classification result box ────────────────────────────────────── */
.classify-box {
  background: #F4F7FE;
  border: 1px solid #C9D8FF;
  border-radius: var(--r-md);
  padding: var(--sp-md);
}
.classify-box.is-stale {
  background: #FFFBF2;
  border-color: #E8D39D;
}
.classify-box.is-stale .classify-result-body { opacity: .58; }
.classify-result-body { transition: opacity .2s; }
.classify-header {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex-wrap: wrap;
  margin-bottom: var(--sp-md);
}
.classify-verdict-label { font-size: 13px; font-weight: 600; color: var(--text); }
.classify-confidence {
  margin-left: auto;
  font-size: 13px;
  color: var(--text-2);
}
.classify-basis {
  margin: calc(var(--sp-sm) * -1) 0 var(--sp-md);
  color: var(--text-3);
  font-size: 12px;
}
.classify-basis.stale { color: #8A6100; }

.classify-bars  { margin-bottom: var(--sp-md); }
.classify-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  margin: 7px 0;
}
.classify-label  { min-width: 110px; color: var(--text); flex-shrink: 0; }
.cbar {
  flex: 1;
  height: 6px;
  background: #E5E9F0;
  border-radius: var(--r-round);
  overflow: hidden;
}
.cbar-inner {
  height: 100%;
  background: var(--primary);
  border-radius: var(--r-round);
  width: 0;
  transition: width .8s ease;
}
.classify-prob {
  min-width: 36px;
  text-align: right;
  font-weight: 600;
  color: var(--text-3);
  font-size: 13px;
}
.classify-prob.prob-primary { color: var(--primary); }

.classify-reason {
  padding: var(--sp-sm) 0;
  border-top: 1px solid var(--border);
  margin-bottom: var(--sp-md);
}
/* 业务领域标签：判定结果同行的精简领域词（分流参考，不含法律定性） */
.classify-nature-tag {
  margin-left: 8px;
}
.classify-reason-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 4px;
}
.classify-reason-text {
  font-size: 13px;
  color: var(--text);
  line-height: 1.7;
}
.classify-actions {
  display: flex;
  gap: var(--sp-sm);
  flex-wrap: wrap;
}

/* ── Manual dialog ────────────────────────────────────────────────── */
.manual-dialog-body { padding: var(--sp-xs) 0; }
.manual-hint {
  font-size: 13px;
  color: var(--text-2);
  line-height: 1.6;
  margin-bottom: var(--sp-md);
}
.manual-radio-group {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.unsure-radio { align-items: flex-start; }
.unsure-tip { color: var(--text-3); font-size: 12px; margin-left: 2px; }

/* 经验不足·待复判 提示条 */
.pending-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: var(--sp-sm) 0 var(--sp-xs);
  padding: 8px 12px;
  background: #fdf6ec;
  border: 1px solid #f5dab1;
  border-radius: var(--r-md);
  color: #b06d0f;
  font-size: 12.5px;
  line-height: 1.5;
}
.pending-note .el-icon { color: var(--warning); flex-shrink: 0; }

@media (max-width: 640px) {
  .classify-stale { align-items: flex-start; flex-wrap: wrap; }
  .classify-stale .el-button { margin-left: 24px; }
  .classify-label { min-width: 88px; }
}
</style>
