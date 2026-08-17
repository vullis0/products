<script setup>
// 单项、多项共用的逐项研判办理台。
// 办件级研判中：分段书签栏 → 当前诉求 → 独立研判进度；研判完成后才展示确认与证据工作台。
// 后端真做：逐条检索走 items/advise(G2)，改判走 items/verdict，确认走 items/confirm，合成走 composite/finalize，前置函走 items/pre-letter/*。
// 所有检索证据均展示；AI 候选结论不能隐藏与其冲突的事实。
// G0d 网关：canHandle=false(查看-only) → readonly，隐藏一切操作按钮。
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import { mergeItemResponseParagraphs } from '../utils/documentBody.js'
import { decorateDocumentPreviewLink, openDocumentPreviewLink } from '../utils/documentLinks.js'
import { humanizeDecisionText } from '../utils/decisionText.js'
import AssistLetterDialog from './AssistLetterDialog.vue'
import ThirdPartyLetterDialog from './ThirdPartyLetterDialog.vue'
import { setItemVerdict, applyItemAssistQuery, confirmItem, compositeFinalize, adviseItem, finishCase,
  createDocumentDraft, saveDocumentVersion, finalizeDocumentVersion,
  updateItemAssistTargets, transferCaseToExternalFeedback, preLetterReply, preLetterReopen,
  getItemPublicInformation, getItemPublicInformationSyncStatus,
  startItemPublicInformationSync, bindItemPublicInformation,
  getItemSharedMaterials, bindItemSharedMaterial,
  getItemSharedMaterialContent, getItemSharedMaterialFile, uploadItemSharedMaterial,
  getOrgs, getSharedMaterialProjects,
} from '../api/index.js'

const props = defineProps({
  caseData: { type: Object, required: true },
  manualReview: { type: Boolean, default: true },
  canHandle: { type: Boolean, default: true },   // 办件功能级『办理』；false=查看-only 只读（G0d 网关）
})
const emit = defineEmits(['reload'])
const router = useRouter()

// 分项本地副本（改判/采纳即时反映，确认落库）
const items = ref([])
const cur = ref(0)
const correcting = ref(false)
const busy = ref(false)
const advising = ref(false)          // 当前诉求逐条 AI 研判中
const adviseSummary = ref({})        // no -> {suggest,confidence,llm_live,doc}，实时研判摘要

// ── 收件后台先行检索：办理台打开即见结果/检索中，检索中则轮询自动刷新 ──
let pollTimer = null
let curCaseId = ''
function anySearching(list) {
  return (list || items.value).some((it) => it.retrieval_state === 'pending' || it.retrieval_state === 'searching')
}
function syncPolling(list) {
  if (anySearching(list)) {
    if (!pollTimer) pollTimer = setInterval(() => emit('reload'), 3500)
  } else if (pollTimer) {
    clearInterval(pollTimer); pollTimer = null
  }
}
onUnmounted(() => { if (pollTimer) { clearInterval(pollTimer); pollTimer = null } })

watch(() => props.caseData, (c) => {
  const sameCase = c?.id === curCaseId
  const catOpenByNo = sameCase
    ? new Map(items.value.map((it) => [it.no, { ...(it.catOpen || {}) }]))
    : new Map()
  const list = (c?.items || []).map((it) => ({
    ...it,
    catOpen: {
      ...(it.catOpen || {}),
      ...(catOpenByNo.get(it.no) || {}),
    },
  }))
  items.value = list
  // 仅换件时复位当前诉求/纠偏态；同件轮询刷新不跳回诉求一、不打断查看
  if (c?.id !== curCaseId) { cur.value = 0; correcting.value = false; curCaseId = c?.id }
  // 从后端落库的 AI 研判建议初始化摘要 → 打开即显示"AI研判"卡（无需再手点检索）
  const sum = {}
  for (const it of list) { if (it.advise_result) sum[it.no] = it.advise_result }
  adviseSummary.value = sum
  syncPolling(list)
}, { immediate: true })

const curItem = computed(() => items.value[cur.value] || {})
const doneCount = computed(() => items.value.filter((it) => it.confirmed).length)
const allDone = computed(() => items.value.length > 0 && items.value.every((it) => it.confirmed))
const versionedDocuments = computed(() => Number(props.caseData?.workflow_version || 1) >= 2)
const EXTERNAL_LETTER_TYPES = new Set(['thirdparty', 'assist'])
const externalFeedbackItems = computed(() => items.value.filter((it) => (
  EXTERNAL_LETTER_TYPES.has(it.pre_letter)
  && it.pre_letter_ok !== 0
  && !it.pre_letter_reply
)))
const requiresExternalFeedback = computed(() => externalFeedbackItems.value.length > 0)
const hasPendingAssistQuery = computed(() => (
  externalFeedbackItems.value.some((it) => it.pre_letter === 'assist')
))
const hasPendingThirdParty = computed(() => (
  externalFeedbackItems.value.some((it) => it.pre_letter === 'thirdparty')
))
const externalFeedbackConflict = computed(() => (
  hasPendingAssistQuery.value && hasPendingThirdParty.value
))
const transferableExternalFeedbackItems = computed(() => (
  allDone.value
    ? externalFeedbackItems.value
    : externalFeedbackItems.value.filter((it) => it.pre_letter === 'assist')
))
const canTransferExternalFeedback = computed(() => (
  !externalFeedbackConflict.value
  && transferableExternalFeedbackItems.value.some((it) => !it.pre_letter_sent)
))
const submitLabel = computed(() => (
  externalFeedbackConflict.value
    ? '请调整外部函件类型'
    : hasPendingAssistQuery.value
    ? (canTransferExternalFeedback.value ? '生成协助查询函并挂起' : '待外部反馈')
    : hasPendingThirdParty.value
    ? (canTransferExternalFeedback.value ? '编辑征求第三方意见函' : '待外部反馈')
    : '生成答复函'
))
const readonly = computed(() => !props.canHandle)
const caseAnalysisActive = computed(() => ['pending', 'running'].includes(props.caseData?.aiState || props.caseData?.ai_state))
const caseAnalysisProgress = computed(() => {
  const remote = props.caseData?.ai_progress || props.caseData?.aiProgress || {}
  const fallbackDone = items.value.filter((item) => item.retrieval_state === 'done').length
  const fallbackError = items.value.filter((item) => item.retrieval_state === 'error').length
  const total = Math.max(0, Number(remote.total ?? items.value.length) || 0)
  const done = Math.max(0, Number(remote.done ?? fallbackDone) || 0)
  const error = Math.max(0, Number(remote.error ?? fallbackError) || 0)
  const completed = Math.min(total, Math.max(0, Number(remote.completed ?? (done + error)) || 0))
  return {
    total,
    completed,
    percent: total > 0 ? Math.round(completed / total * 100) : 0,
  }
})
const currentAnalysisStatus = computed(() => {
  const state = curItem.value?.retrieval_state
  if (state === 'searching') {
    return { title: '正在研判当前诉求', detail: '正在跨数据源检索依据并生成研判建议', badge: '研判中', cls: 'running' }
  }
  if (state === 'done') {
    return { title: '当前诉求研判完成', detail: '全部诉求完成后将进入逐项确认', badge: '已完成', cls: 'done' }
  }
  if (state === 'error') {
    return { title: '当前诉求未完成', detail: '系统将继续处理其余诉求', badge: '未完成', cls: 'error' }
  }
  return {
    title: props.caseData?.aiState === 'pending' ? '等待开始研判' : '当前诉求等待研判',
    detail: props.caseData?.aiState === 'pending' ? '研判任务已进入后台队列' : '系统正在按顺序处理各项诉求',
    badge: '等待中',
    cls: 'pending',
  }
})
// ── 诉求中文序号书签（支持 1-99，超 20 仍用中文：二十一/二十八…）──
function cnNum(n) {
  const d = '零一二三四五六七八九'
  if (n <= 10) return n === 10 ? '十' : d[n]
  if (n < 20) return '十' + d[n - 10]
  const t = Math.floor(n / 10), o = n % 10
  return d[t] + '十' + (o ? d[o] : '')
}
function segLabel(n) { return '诉求' + (n >= 1 && n <= 99 ? cnNum(n) : n) }

// ── 答复类型 → 结论卡配色（green可以公开 / red不予公开 / gray无法提供 / orange部分公开）──
// 注意先判「非/无法/部分」再判「公开」——"非公开类答复函"含子串"公开类"，顺序错会误判为可以公开。
function itemTypeCls(it) {
  const t = it.type || ''
  if (t.includes('无法')) return 'gray'
  if (t.includes('非公开') || t.includes('不予')) return 'red'
  if (t.includes('部分')) return 'orange'
  if (t.includes('公开')) return 'green'
  return 'orange'
}
// ── 答复类型友好短名（与 xxgk itemTypeLabel 一致，克制不堆情形）──
function itemTypeLabel(it) {
  const t = it.type || ''
  if (t.includes('无法')) return '无法提供'
  if (t.includes('非公开') || t.includes('不予')) return '不予公开'
  if (t.includes('部分')) return '部分公开'
  if (t.includes('公开')) return '可以公开 · ' + (it.open_type || '已主动公开')
  return t || '待研判'
}
// 分段书签状态点：待外部反馈(紫) / 需出具前置函(黄!警示)
function railStatus(it) {
  if (it.pre_letter_sent && !it.pre_letter_reply) return { cls: 'd-susp', label: '待外部反馈' }
  if (it.pre_letter && (it.pre_letter_ok === undefined || it.pre_letter_ok === null) && !it.pre_letter_reply) {
    return { warn: true, label: '需出具' + ((PRE_META[it.pre_letter] && PRE_META[it.pre_letter].name) || '前置文书') }
  }
  return null
}

// ── 检索依据来源大类（政府网站与共享资料库固定展示，便于核对两类来源）──
const HIT_CATS = [
  { src: '公开网站库', name: '政府公开网站', cls: 'c-web' },
  { src: '资料共享库', name: '共享资料库', cls: 'c-share' },
  { src: '法律法规库', name: '适用条例', cls: 'c-law' },
]
function srcMeta(src) { return HIT_CATS.find((x) => x.src === src) || { name: src, cls: 'c-other' } }
function visibleHits(it) {
  const hits = it.hits || []
  const hasConditionPicker = hits.some((hit) => hit.template_selectable)
  if (!hasConditionPicker) return hits
  return hits.filter((hit) => hit.src !== '法律法规库' || hit.template_selectable)
}
// 适用条例条款性质总结（一眼看清条款针对对象）
function lawNature(title) {
  const t = String(title || '')
  if (/个人信息保护法/.test(t)) return '个人信息保护'
  if (/村民委员会组织法/.test(t)) return '基层自治·内部事务'
  if (/第十五条|第15条/.test(t)) return '个人隐私 / 第三方权益'
  if (/第十六条第一款/.test(t)) return '内部事务信息'
  if (/第十六条第二款/.test(t)) return '过程性信息'
  if (/第十六条|第16条/.test(t)) return '内部事务 / 过程性信息'
  if (/第三十二条|第32条/.test(t)) return '征求第三方意见'
  if (/第三十三条|第33条/.test(t)) return '延期答复 / 时限'
  if (/第三十六条第（一）项|第36条第（一）项/.test(t)) return '已主动公开·告知途径'
  if (/第三十六条第（二）项|第36条第（二）项/.test(t)) return '可以公开·向申请人提供'
  if (/第三十六条第（四）项|第36条第（四）项/.test(t)) return '无法提供·告知（不掌握/他机关）'
  if (/第三十六条|第36条/.test(t)) return '答复情形（一般公开）'
  if (/第三十七条|第37条/.test(t)) return '区分处理（部分公开）'
  if (/第三十八条|第38条/.test(t)) return '依申请提供方式'
  if (/第三十九条|第39条/.test(t)) return '非公开申请（信访投诉举报）'
  if (/第四十八条|第48条/.test(t)) return '救济告知（复议/诉讼）'
  if (/第二十条|第20条/.test(t)) return '主动公开范围'
  return '适用条例'
}
// 检索依据「性质」标签：条例=条款性质；政府公开=公告/通知；资料共享=文件；历史=同类答复
function hitNatureTag(cls, hh) {
  const t = String(hh.t || '')
  if (cls === 'c-law') return hh.template_condition_label || lawNature(t)
  if (cls === 'c-web') return /公告/.test(t) ? '公告' : (/通知/.test(t) ? '通知' : (/专栏|平台/.test(t) ? '公开专栏' : '政府公开'))
  if (cls === 'c-share') return /\.(pdf|docx?|xlsx?)$/i.test(t) ? '共享文件' : '共享资料'
  if (cls === 'c-his') return '同类答复'
  return ''
}
// 当前项证据分组。政府网站、共享资料库即使零命中也保留分组，法律只在有结果时展示。
const evidenceCats = computed(() => {
  const it = curItem.value
  const hits = visibleHits(it)
  const cats = HIT_CATS
    .map((cat) => ({ cat, list: hits.map((hh, hi) => ({ hh, hi })).filter((o) => o.hh.src === cat.src) }))
    .filter((g) => g.list.length || ['c-web', 'c-share'].includes(g.cat.cls))
  const other = hits.map((hh, hi) => ({ hh, hi })).filter((o) => !HIT_CATS.some((cat) => cat.src === o.hh.src))
  if (other.length) cats.push({ cat: { name: '其他依据', cls: 'c-other' }, list: other })
  return cats
})
const totalHits = computed(() => visibleHits(curItem.value).length)
const materialEvidenceHits = computed(() => visibleHits(curItem.value)
  .filter((hit) => ['公开网站库', '资料共享库'].includes(hit.src)).length)
function catOpen(cls) { return !!(curItem.value.catOpen && curItem.value.catOpen[cls]) }
function toggleCat(cls) {
  const it = curItem.value
  it.catOpen = it.catOpen || {}
  it.catOpen[cls] = !it.catOpen[cls]
}
function adoptedKey(hh) { return hh.src + '|' + hh.t }
function isAdopted(hh) { return (curItem.value.adopted || []).includes(adoptedKey(hh)) }
function materialCandidateCounts(it) {
  const hits = visibleHits(it)
  return {
    publicCount: hits.filter((hit) => hit.src === '公开网站库').length,
    sharedCount: hits.filter((hit) => hit.src === '资料共享库').length,
  }
}
function usableMaterialHits(it) {
  return visibleHits(it).filter((hit) =>
    ['公开网站库', '资料共享库'].includes(hit.src) && hit.ai_usable === true)
}
function defaultActiveDisclosureAdvice(it, advice) {
  const { publicCount, sharedCount } = materialCandidateCounts(it)
  return !it?.type
    && advice?.doc === '公开类答复函'
    && ['已主动公开', '予以公开'].includes(advice?.openType)
    && advice?.decisionStatus === 'needs_facts'
    && publicCount > 0
    && sharedCount === 0
    && usableMaterialHits(it).length === 0
}
function defaultActiveDisclosureSuggest(it) {
  const { publicCount } = materialCandidateCounts(it)
  return `政府公开网站命中 ${publicCount} 条候选，资料共享库命中 0 条。候选尚不能直接作为本事项的实质答复依据，仍需核对与申请事项的对应关系。根据当前来源分布，默认按“已主动公开”形成候选结论，请经办人核对公开栏目和具体链接后确认。`
}
function itemEffectiveVerdict(it = curItem.value) {
  const advice = adviseSummary.value[it?.no] || it?.advise_result || {}
  if (defaultActiveDisclosureAdvice(it, advice)) {
    return { type: '公开类答复函', openType: '已主动公开' }
  }
  return {
    type: it?.type || advice.doc || '',
    openType: it?.open_type || advice.openType || '',
  }
}
function requiredContentEvidenceSource(it = curItem.value) {
  const { type, openType } = itemEffectiveVerdict(it)
  if (type !== '公开类答复函') return ''
  if (openType === '予以公开') return '资料共享库'
  if (openType === '已主动公开') return '公开网站库'
  return ''
}
function missingRequiredContentEvidenceMessage(it = curItem.value) {
  const required = requiredContentEvidenceSource(it)
  if (!required) return ''
  const adopted = Array.isArray(it?.adopted) ? it.adopted : []
  if (adopted.some((key) => String(key || '').split('|', 1)[0] === required)) return ''
  return required === '资料共享库'
    ? '确认结论前，请至少采纳一条共享资料库信息；如当前候选均不符合，可点击「选择随函材料」补充依据'
    : '确认结论前，请至少采纳一条政府公开网站信息；如当前候选均不符合，可点击「检索公开信息」补充依据'
}
function evidenceRestrictionMessage(hh) {
  if (!hh || hh.template_selectable || hh.src === '法律法规库') return ''
  if (hh.retrieval_only) return '该材料是原始检索结果，仅供查看，不参与当前法律分流结论'
  const required = requiredContentEvidenceSource()
  if (!required || hh.src === required) return ''
  return required === '资料共享库'
    ? '予以公开只能采纳共享资料库'
    : '可以公开（已主动公开）只能采纳政府公开网站'
}
function canToggleAdopt(hh) {
  if (hh?.retrieval_only) return isAdopted(hh)
  return isAdopted(hh) || !evidenceRestrictionMessage(hh)
}
function isTemplateConditionSelected(hh) {
  if (!hh?.template_selectable) return false
  const item = curItem.value || {}
  const type = item.type || curAdvise.value?.doc || ''
  const code = item.qingxing_code || (type.includes('无法') ? 'WF1' : '')
  return code ? code === hh.template_condition_code : !!hh.template_required
}
function hitSelected(hh) { return isTemplateConditionSelected(hh) || isAdopted(hh) }
function hitTitle(hh) { return hh?.law_title || hh?.t || '' }
function hitActionLabel(hh) {
  if (hh?.template_selectable) {
    return isTemplateConditionSelected(hh) ? '✓ 已选择' : '选择此情形'
  }
  if (hh?.retrieval_only && !isAdopted(hh)) return '仅供参考'
  return isAdopted(hh) ? '✓ 已采纳' : '采纳依据'
}
function hitFromLabel(hit, fallback = '') {
  return hit?.from === '官方模板固定依据' ? '条例全文' : (hit?.from || fallback)
}

// 采纳/取消采纳某条依据（本地切换 + 落库；予以公开项同步附件清单）
async function toggleAdopt(hh) {
  if (readonly.value) return
  const it = curItem.value
  const restriction = evidenceRestrictionMessage(hh)
  if (restriction && !isAdopted(hh)) {
    ElMessage.warning(restriction)
    return
  }
  if (hh?.template_selectable) {
    if (isTemplateConditionSelected(hh)) return
    try {
      const saved = await setItemVerdict(props.caseData.id, it.no, {
        type: hh.template_doc_type || it.type || '',
        open_type: hh.template_open_type || '',
        qingxing_code: hh.template_condition_code,
        reason: hh.template_condition_name || '',
        law: '',
        adopted: it.adopted || [],
      })
      Object.assign(it, {
        type: saved.type,
        open_type: saved.open_type,
        qingxing_code: saved.qingxing_code,
        reason: saved.reason,
        law: saved.law,
        hits: saved.hits || it.hits,
        adopted: saved.adopted || [],
        attach: saved.attach || it.attach || [],
        advise_result: saved.advise || it.advise_result,
        pre_letter: saved.pre_letter ?? null,
        pre_letter_ok: saved.pre_letter_ok ?? null,
      })
      if (saved.advise) {
        adviseSummary.value = { ...adviseSummary.value, [it.no]: saved.advise }
      }
      ElMessage.success(`已选择“${hh.template_condition_label}”`)
    } catch (e) {
      ElMessage.error('情形选择失败：' + e.message)
    }
    return
  }
  const key = adoptedKey(hh)
  const ad = Array.isArray(it.adopted) ? [...it.adopted] : []
  const idx = ad.indexOf(key)
  if (idx >= 0) ad.splice(idx, 1); else ad.push(key)
  it.adopted = ad
  it.attach = ad.filter((k) => k.split('|')[0] === '资料共享库').map((k) => k.split('|')[1])
  try {
    const saved = await setItemVerdict(props.caseData.id, it.no, {
      type: it.type || '', open_type: it.open_type || '', qingxing_code: it.qingxing_code || '',
      reason: it.reason || '', law: it.law || '', adopted: ad,
    })
    it.hits = saved.hits || it.hits
    it.adopted = saved.adopted || ad
    it.attach = saved.attach || it.attach
    it.pre_letter = saved.pre_letter ?? null
  } catch (e) { ElMessage.error('采纳保存失败：' + e.message) }
}

// 检索依据详情弹窗
const detailVisible = ref(false)
const detailHit = ref(null)
const detailCatName = ref('')
const detailPreviewLoading = ref(false)
const detailPreview = ref({ format: '', html: '', text: '', fileUrl: '', fallback: false, error: '' })
let detailObjectUrl = ''
let detailPreviewRun = 0

function clearDetailPreview() {
  detailPreviewRun += 1
  if (detailObjectUrl) URL.revokeObjectURL(detailObjectUrl)
  detailObjectUrl = ''
  detailPreviewLoading.value = false
  detailPreview.value = { format: '', html: '', text: '', fileUrl: '', fallback: false, error: '' }
}

async function openHitDetail(hh) {
  clearDetailPreview()
  detailHit.value = hh
  detailCatName.value = srcMeta(hh.src).name
  detailVisible.value = true
  if (hh.src !== '资料共享库') return
  if (!hh.kb_id) {
    detailPreview.value.error = '该条历史检索结果未关联原文件'
    return
  }

  const run = detailPreviewRun
  detailPreviewLoading.value = true
  try {
    const res = await getItemSharedMaterialContent(
      props.caseData.id,
      curItem.value.no,
      hh.kb_id,
    )
    if (run !== detailPreviewRun) return
    const preview = {
      format: res?.format || 'text',
      html: res?.html || '',
      text: res?.text || '',
      fileUrl: '',
      fallback: !!res?.fallback,
      error: '',
    }
    if (['pdf', 'image'].includes(preview.format)) {
      const blob = await getItemSharedMaterialFile(
        props.caseData.id,
        curItem.value.no,
        hh.kb_id,
      )
      if (run !== detailPreviewRun) return
      detailObjectUrl = URL.createObjectURL(blob)
      preview.fileUrl = detailObjectUrl
    }
    detailPreview.value = preview
  } catch (e) {
    if (run === detailPreviewRun) detailPreview.value.error = e.message || '原文件加载失败'
  } finally {
    if (run === detailPreviewRun) detailPreviewLoading.value = false
  }
}
const detailNature = computed(() => {
  const hh = detailHit.value
  if (!hh) return ''
  return hitNatureTag(srcMeta(hh.src).cls, hh)
})
const isSharedDetail = computed(() => detailHit.value?.src === '资料共享库')

async function downloadDetailOriginal() {
  const hh = detailHit.value
  if (!hh?.kb_id) return
  try {
    const blob = await getItemSharedMaterialFile(
      props.caseData.id,
      curItem.value.no,
      hh.kb_id,
    )
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = hh.t || '共享资料'
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (e) {
    ElMessage.error('原文件下载失败：' + e.message)
  }
}

onUnmounted(clearDetailPreview)

// ── 单诉求 AI 研判：刷新 AI 建议和检索依据，不覆盖人工结论 ──
async function runItemAdvise() {
  const it = curItem.value
  if (!it || !it.no || advising.value) return
  const blocked = itemAdviseBlockReason.value
  if (blocked) {
    ElMessage.warning(blocked)
    return
  }
  const rerun = !!(curAdvise.value || (it.hits || []).length || (it.adopted || []).length)
  if (rerun) {
    try {
      await ElMessageBox.confirm(
        '将重新检索依据并更新研判说明。现有人工结论不会被覆盖，不再命中的采纳依据会被移除。',
        `重新研判第${it.no}项`,
        {
          type: 'warning',
          confirmButtonText: '重新研判',
          cancelButtonText: '取消',
        },
      )
    } catch {
      return
    }
  }
  advising.value = true
  it.retrieval_state = 'searching'
  try {
    const res = await adviseItem(props.caseData.id, it.no)
    const idx = items.value.findIndex((x) => x.no === it.no)
    if (idx >= 0) items.value[idx] = {
      ...items.value[idx], hits: res.hits || [], adopted: res.adopted || items.value[idx].adopted || [],
      pre_letter: res.pre_letter ?? items.value[idx].pre_letter,
      advise_result: res.advise || items.value[idx].advise_result,
      retrieval_state: 'done',
    }
    if (res.advise) adviseSummary.value = { ...adviseSummary.value, [it.no]: res.advise }
    ElMessage.success(`第${it.no}项研判完成`)
  } catch (e) {
    it.retrieval_state = 'error'
    ElMessage.error('AI 研判失败：' + (e.message || '请稍后重试'))
  } finally {
    advising.value = false
  }
}
const curAdvise = computed(() => adviseSummary.value[curItem.value?.no] || null)
const itemAdviseBlockReason = computed(() => {
  const it = curItem.value || {}
  if (it.confirmed) return '该诉求已复核，请先取消确认后再重新研判'
  if (props.caseData?.status === '已办结') return '当前办件状态不允许重新研判'
  if (caseAnalysisActive.value) return '该办件正在进行 AI 研判，请等待完成后再试'
  if (curRetrieving.value) return '该诉求正在进行 AI 研判'
  if (it.pre_letter_sent || it.pre_letter_reply) return '该诉求已进入外部反馈流程，不能重新研判'
  if (it.type === '协助查询函') return '请先将该诉求改判为其他类型再重新研判'
  return ''
})
const itemAdviseLabel = computed(() => (
  curAdvise.value || (curItem.value?.hits || []).length ? '重新研判' : 'AI 研判'
))
const canManageAttachments = computed(() => {
  const item = curItem.value || {}
  const advice = curAdvise.value || {}
  const type = item.type || advice.doc || ''
  const openType = item.open_type || advice.openType || ''
  return type === '部分公开答复函' || (type === '公开类答复函' && openType === '予以公开')
})
const canChoosePublicInformation = computed(() => (
  requiredContentEvidenceSource() !== '资料共享库'
))

const materialVisible = ref(false)
const materialTab = ref('library')
const materialLoading = ref(false)
const materialRows = ref([])
const materialKeyword = ref('')
const materialBindingId = ref(null)
const materialUploading = ref(false)
const materialFile = ref(null)
const materialName = ref('')
const materialDepartment = ref('')
const materialProjects = ref([])
const materialProjectId = ref('')
const materialTags = ref([])
const materialProjectOptions = computed(() => (
  materialProjects.value.filter(project => project.editable)
))

const publicInformationVisible = ref(false)
const publicInformationLoading = ref(false)
const publicInformationRows = ref([])
const publicInformationKeywords = ref([])
const publicInformationKeywordInput = ref('')
const publicInformationEditingKeyword = ref('')
const publicInformationEditingValue = ref('')
const publicInformationEditInput = ref(null)
const publicInformationBindingId = ref(null)
const publicInformationSyncStarting = ref(false)
const publicInformationSyncState = ref({ running: false, pending_count: 0, job: null })
const publicInformationPendingCount = computed(() => Number(publicInformationSyncState.value.pending_count || 0))
let publicInformationSyncTimer = null

function setPublicInformationEditInput(element) {
  publicInformationEditInput.value = element
}

function stopPublicInformationSyncPolling() {
  if (publicInformationSyncTimer) {
    clearInterval(publicInformationSyncTimer)
    publicInformationSyncTimer = null
  }
}

async function refreshPublicInformationSyncStatus({ silent = true } = {}) {
  if (!curItem.value?.no) return
  const previous = publicInformationSyncState.value
  try {
    const next = await getItemPublicInformationSyncStatus(props.caseData.id, curItem.value.no)
    publicInformationSyncState.value = next
    if (previous.running && !next.running) {
      if (next.job?.status === 'COMPLETED') {
        ElMessage.success(next.job.message || '公开信息同步完成')
        await loadPublicInformation()
      } else if (next.job?.status === 'ERROR') {
        ElMessage.error(next.job.error || next.job.message || '公开信息同步失败')
      }
    }
  } catch (e) {
    if (!silent) ElMessage.error('同步状态加载失败：' + e.message)
  }
}

function startPublicInformationSyncPolling() {
  stopPublicInformationSyncPolling()
  publicInformationSyncTimer = setInterval(
    () => refreshPublicInformationSyncStatus({ silent: true }),
    3000,
  )
}

async function syncPendingPublicInformation() {
  if (!curItem.value?.no || publicInformationSyncStarting.value || publicInformationSyncState.value.running) return
  publicInformationSyncStarting.value = true
  try {
    const result = await startItemPublicInformationSync(props.caseData.id, curItem.value.no)
    if (result.status === 'UP_TO_DATE') {
      publicInformationSyncState.value = { ...publicInformationSyncState.value, pending_count: 0 }
      return
    }
    ElMessage.success(`已开始同步 ${result.document_total || publicInformationPendingCount.value} 条公开信息`)
    await refreshPublicInformationSyncStatus({ silent: false })
  } catch (e) {
    ElMessage.error('公开信息同步启动失败：' + e.message)
    await refreshPublicInformationSyncStatus({ silent: true })
  } finally {
    publicInformationSyncStarting.value = false
  }
}

onUnmounted(stopPublicInformationSyncPolling)

function defaultPublicInformationKeywords() {
  const item = curItem.value || {}
  const keywords = Array.isArray(item.keywords)
    ? item.keywords.map((value) => String(value || '').trim()).filter(Boolean)
    : []
  if (keywords.length) return [...new Set(keywords)].slice(0, 8)
  const fallback = String(item.text_resolved || item.text || '').trim().slice(0, 120)
  return fallback ? [fallback] : []
}

function addPublicInformationKeyword() {
  const keyword = publicInformationKeywordInput.value.trim()
  if (!keyword) return
  if (!publicInformationKeywords.value.includes(keyword)) {
    if (publicInformationKeywords.value.length >= 8) {
      ElMessage.warning('最多添加 8 个检索标签')
      return
    }
    publicInformationKeywords.value.push(keyword)
    publicInformationRows.value = []
  }
  publicInformationKeywordInput.value = ''
}

function removePublicInformationKeyword(keyword) {
  publicInformationKeywords.value = publicInformationKeywords.value.filter((value) => value !== keyword)
  publicInformationRows.value = []
}

function startPublicInformationKeywordEdit(keyword, event) {
  if (event?.target?.closest('.el-tag__close')) return
  publicInformationEditingKeyword.value = keyword
  publicInformationEditingValue.value = keyword
  nextTick(() => {
    publicInformationEditInput.value?.focus()
    publicInformationEditInput.value?.select()
  })
}

function finishPublicInformationKeywordEdit({ cancel = false } = {}) {
  const original = publicInformationEditingKeyword.value
  if (!original) return
  const nextValue = publicInformationEditingValue.value.trim()
  publicInformationEditingKeyword.value = ''
  publicInformationEditingValue.value = ''
  if (cancel || !nextValue || nextValue === original) return
  if (publicInformationKeywords.value.some((value) => value !== original && value === nextValue)) {
    ElMessage.warning('检索标签不能重复')
    return
  }
  const index = publicInformationKeywords.value.indexOf(original)
  if (index < 0) return
  publicInformationKeywords.value.splice(index, 1, nextValue)
  publicInformationRows.value = []
}

async function loadPublicInformation() {
  addPublicInformationKeyword()
  const keywords = publicInformationKeywords.value
  if (!curItem.value?.no || !keywords.length) {
    publicInformationRows.value = []
    return
  }
  publicInformationLoading.value = true
  try {
    publicInformationRows.value = await getItemPublicInformation(
      props.caseData.id,
      curItem.value.no,
      keywords,
    )
  } catch (e) {
    ElMessage.error('政府公开信息检索失败：' + e.message)
  } finally {
    publicInformationLoading.value = false
  }
}

async function openPublicInformationPicker() {
  if (!canChoosePublicInformation.value) {
    ElMessage.warning('予以公开只能采纳共享资料库')
    return
  }
  publicInformationKeywords.value = defaultPublicInformationKeywords()
  publicInformationKeywordInput.value = ''
  publicInformationEditingKeyword.value = ''
  publicInformationEditingValue.value = ''
  publicInformationRows.value = []
  publicInformationVisible.value = true
  await Promise.all([
    loadPublicInformation(),
    refreshPublicInformationSyncStatus({ silent: true }),
  ])
  startPublicInformationSyncPolling()
}

function applyBoundPublicInformation(saved) {
  const item = curItem.value
  item.hits = saved.hits || item.hits || []
  item.adopted = saved.adopted || item.adopted || []
  item.attach = saved.attach || item.attach || []
  item.confirmed = false
  item.catOpen = { ...(item.catOpen || {}), 'c-web': true }
}

async function choosePublicInformation(row) {
  if (publicInformationBindingId.value != null || row.already_selected) return
  if (!canChoosePublicInformation.value) {
    ElMessage.warning('予以公开只能采纳共享资料库')
    return
  }
  publicInformationBindingId.value = row.id
  try {
    const saved = await bindItemPublicInformation(
      props.caseData.id,
      curItem.value.no,
      row.id,
      row.source_chunk_id,
    )
    applyBoundPublicInformation(saved)
    row.already_selected = true
    ElMessage.success(`已将《${saved.name}》加入当前诉求依据`)
  } catch (e) {
    ElMessage.error('公开信息加入失败：' + e.message)
  } finally {
    publicInformationBindingId.value = null
  }
}

function formatMaterialSize(value) {
  const bytes = Number(value || 0)
  if (!bytes) return '—'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

async function loadSharedMaterials() {
  if (!curItem.value?.no) return
  materialLoading.value = true
  try {
    materialRows.value = await getItemSharedMaterials(
      props.caseData.id,
      curItem.value.no,
      materialKeyword.value.trim(),
    )
  } catch (e) {
    ElMessage.error('共享资料加载失败：' + e.message)
  } finally {
    materialLoading.value = false
  }
}

async function loadMaterialProjects() {
  try {
    materialProjects.value = await getSharedMaterialProjects()
  } catch (e) {
    materialProjects.value = []
    ElMessage.error('资料项目加载失败：' + e.message)
  }
}

async function openMaterialPicker() {
  if (!canManageAttachments.value) {
    ElMessage.warning('可以公开（已主动公开）只能采纳政府公开网站')
    return
  }
  materialTab.value = 'library'
  materialKeyword.value = ''
  materialFile.value = null
  materialName.value = ''
  materialDepartment.value = props.caseData?.org_name || props.caseData?.org || ''
  materialProjectId.value = ''
  materialTags.value = []
  materialVisible.value = true
  await Promise.all([loadSharedMaterials(), loadMaterialProjects()])
}

function applyBoundMaterial(saved) {
  const item = curItem.value
  item.hits = saved.hits || item.hits || []
  item.adopted = saved.adopted || item.adopted || []
  item.attach = saved.attach || []
  item.confirmed = false
  item.catOpen = { ...(item.catOpen || {}), 'c-share': true }
}

async function chooseSharedMaterial(row) {
  if (materialBindingId.value != null || row.already_bound) return
  materialBindingId.value = row.id
  try {
    const saved = await bindItemSharedMaterial(props.caseData.id, curItem.value.no, row.id)
    applyBoundMaterial(saved)
    row.already_bound = true
    ElMessage.success(`已将《${saved.name}》绑定为本申请事项的随函材料`)
  } catch (e) {
    ElMessage.error('随函材料绑定失败：' + e.message)
  } finally {
    materialBindingId.value = null
  }
}

function handleMaterialFile(file) {
  materialFile.value = file.raw
  if (!materialName.value) materialName.value = file.name
}

function handleMaterialFileExceed() {
  ElMessage.warning('每次只能上传一个文件')
}

async function uploadAndBindMaterial() {
  if (!materialFile.value) {
    ElMessage.warning('请先选择文件')
    return
  }
  if (!materialName.value.trim()) {
    ElMessage.warning('请输入资料名称')
    return
  }
  materialUploading.value = true
  try {
    const saved = await uploadItemSharedMaterial(
      props.caseData.id,
      curItem.value.no,
      materialFile.value,
      materialName.value.trim(),
      materialDepartment.value.trim(),
      {
        projectId: materialProjectId.value === '' ? null : materialProjectId.value,
        tags: materialTags.value,
      },
    )
    applyBoundMaterial(saved)
    materialVisible.value = false
    ElMessage.success(
      saved.deduplicated
        ? `文件已存在，已复用共享资料《${saved.name}》（${saved.project_name ? `项目“${saved.project_name}”` : '未归项目'}）并绑定当前申请事项`
        : `《${saved.name}》已加入共享资料库并绑定当前申请事项`,
    )
  } catch (e) {
    ElMessage.error('随函材料上传失败：' + e.message)
  } finally {
    materialUploading.value = false
  }
}

watch(cur, () => {
  materialVisible.value = false
  publicInformationVisible.value = false
  stopPublicInformationSyncPolling()
})
watch(publicInformationVisible, (visible) => {
  if (!visible) stopPublicInformationSyncPolling()
})
const assistTargets = computed(() => {
  if (curAdvise.value?.assistApplied !== true) return []
  return (curAdvise.value?.assistAssessment?.target_agencies || []).slice(0, 5)
})
const assistTargetNames = computed(() => (
  assistTargets.value.map((target) => target.agency_name).filter(Boolean).join('、')
))

function copyTextWithSelection(text) {
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.left = '-9999px'
  document.body.appendChild(textarea)
  textarea.select()
  try {
    return document.execCommand('copy')
  } finally {
    textarea.remove()
  }
}

async function copyAssistTargetNames() {
  const text = assistTargetNames.value
  if (!text) return
  let copied = false
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      copied = true
    }
  } catch {
    copied = false
  }
  if (!copied) {
    try {
      copied = copyTextWithSelection(text)
    } catch {
      copied = false
    }
  }
  if (copied) {
    ElMessage.success('已复制协助单位，可直接粘贴到其他诉求')
  } else {
    ElMessage.error('复制失败，请手动选择单位名称')
  }
}

const assistDutyEvidence = computed(() => (
  assistTargets.value.flatMap((target) => target.duty_evidence || []).filter(Boolean)
))
const assistTargetVisible = ref(false)
const assistTargetLoading = ref(false)
const assistTargetSaving = ref(false)
const assistTargetOptions = ref([])
const assistTargetValues = ref([])
watch(cur, () => { assistTargetVisible.value = false })

function flattenOrganizations(nodes, parents = [], result = []) {
  for (const node of nodes || []) {
    const name = String(node?.name || '').trim()
    const path = name ? [...parents, name] : parents
    if (node?.id != null && name) {
      result.push({
        id: Number(node.id),
        name,
        type: String(node.type || '').trim(),
        path: path.join(' / '),
      })
    }
    flattenOrganizations(node?.children || [], path, result)
  }
  return result
}

function cleanAssistTargetName(value) {
  return String(value || '')
    .trim()
    .replace(/^[*"'“”‘’]+|[*"'“”‘’]+$/g, '')
    .trim()
}

function assistTargetNameKey(value) {
  return cleanAssistTargetName(value).replace(/\s+/g, '').toLocaleLowerCase()
}

function assistTargetValueName(value) {
  if (typeof value === 'number') {
    return assistTargetOptions.value.find((option) => option.id === value)?.name || ''
  }
  return cleanAssistTargetName(value)
}

function handleAssistTargetPaste(event) {
  const pasted = event?.clipboardData?.getData('text/plain') || ''
  const names = pasted
    .split(/[、,，;；\n\r\t]+/)
    .map(cleanAssistTargetName)
    .filter(Boolean)
  if (names.length < 2) return

  event.preventDefault()
  const optionByName = new Map(
    assistTargetOptions.value.map((option) => [assistTargetNameKey(option.name), option.id]),
  )
  const merged = []
  const seen = new Set()
  for (const value of [...assistTargetValues.value, ...names.map((name) => (
    optionByName.get(assistTargetNameKey(name)) ?? name
  ))]) {
    const name = assistTargetValueName(value)
    const key = assistTargetNameKey(name)
    if (!key || seen.has(key)) continue
    seen.add(key)
    merged.push(value)
  }
  if (merged.length > 5) {
    ElMessage.warning(`本次粘贴识别出 ${names.length} 个单位，合计超过 5 个，请分项调整`)
    return
  }
  assistTargetValues.value = merged
  ElMessage.success(`已识别并填充 ${names.length} 个协助单位`)
}

async function openAssistTargetEditor() {
  const it = curItem.value
  if (it.pre_letter !== 'assist' || it.pre_letter_sent || it.pre_letter_reply) return
  assistTargetOptions.value = []
  assistTargetValues.value = []
  assistTargetVisible.value = true
  assistTargetLoading.value = true
  try {
    const tree = await getOrgs()
    const currentOrgId = Number(props.caseData?.org_id)
    assistTargetOptions.value = flattenOrganizations(tree).filter(
      (option) => !Number.isFinite(currentOrgId) || option.id !== currentOrgId,
    )
    const optionByName = new Map(assistTargetOptions.value.map((option) => [option.name, option.id]))
    const optionIds = new Set(assistTargetOptions.value.map((option) => option.id))
    assistTargetValues.value = [...new Set(assistTargets.value.map((target) => {
      const targetId = target?.directory_org_id != null
        ? Number(target.directory_org_id)
        : optionByName.get(target?.agency_name)
      if (Number.isInteger(targetId) && optionIds.has(targetId)) return targetId
      const targetName = String(target?.agency_name || '').trim()
      return optionByName.get(targetName) ?? targetName
    }).filter((value) => Number.isInteger(value) || String(value || '').trim()))]
  } catch (e) {
    assistTargetVisible.value = false
    ElMessage.error('协助单位加载失败：' + e.message)
  } finally {
    assistTargetLoading.value = false
  }
}

async function saveAssistTargets() {
  const it = curItem.value
  if (!assistTargetValues.value.length) {
    ElMessage.warning('请至少选择一个协助单位')
    return
  }
  assistTargetSaving.value = true
  try {
    const saved = await updateItemAssistTargets(
      props.caseData.id,
      it.no,
      assistTargetValues.value,
    )
    it.advise_result = saved.advise
    it.confirmed = false
    adviseSummary.value = { ...adviseSummary.value, [it.no]: saved.advise }
    assistTargetVisible.value = false
    ElMessage.success(`协助单位已更新为：${assistTargetNames.value}`)
  } catch (e) {
    ElMessage.error('协助单位保存失败：' + e.message)
  } finally {
    assistTargetSaving.value = false
  }
}
const displayedAdviseSuggest = computed(() => {
  const advice = curAdvise.value
  if (!advice) return ''
  if (operatorOverrideText.value) return operatorOverrideText.value
  const text = defaultActiveDisclosureAdvice(curItem.value, advice)
    ? defaultActiveDisclosureSuggest(curItem.value)
    : (advice.suggest || '')
  return humanizeDecisionText(text, advice, curItem.value?.hits || [])
})

const operatorOverride = computed(() => {
  const advice = curAdvise.value || {}
  const saved = advice.operatorOverride || {}
  const hasSavedOverride = !!saved.fromDoc
  const fromDoc = hasSavedOverride ? saved.fromDoc : (advice.doc || '')
  const fromOpenType = hasSavedOverride ? (saved.fromOpenType || '') : (advice.openType || '')
  const toDoc = curItem.value?.type || saved.toDoc || ''
  const toOpenType = curItem.value?.type
    ? (curItem.value.open_type || '')
    : (saved.toOpenType || '')
  if (!fromDoc || !toDoc || (fromDoc === toDoc && fromOpenType === toOpenType)) return null
  return { fromDoc, fromOpenType, toDoc, toOpenType }
})
const operatorOverrideText = computed(() => {
  const change = operatorOverride.value
  if (!change) return ''
  const from = itemTypeLabel({ type: change.fromDoc, open_type: change.fromOpenType })
  const to = itemTypeLabel({ type: change.toDoc, open_type: change.toOpenType })
  return `研判结果已由「${from}」调整为「${to}」，后续处理以您确认的结果为准。`
})

// 顶部结论：人工定性优先；仅网站有候选而无可用材料时默认按已主动公开候选展示。
const effectiveVerdict = computed(() => {
  const it = curItem.value
  if (it.type) return { label: itemTypeLabel(it), cls: itemTypeCls(it), ai: false }
  const a = curAdvise.value
  if (a?.decisionStatus === 'error') {
    return { label: '研判失败', cls: 'red', ai: true }
  }
  if (defaultActiveDisclosureAdvice(it, a)) {
    const candidate = { type: '公开类答复函', open_type: '已主动公开' }
    return { label: itemTypeLabel(candidate), cls: itemTypeCls(candidate), ai: true }
  }
  if (a && a.doc) {
    const f = { type: a.doc, open_type: a.openType }
    return { label: itemTypeLabel(f), cls: itemTypeCls(f), ai: true }
  }
  return { label: '待研判', cls: 'orange', ai: false }
})
// 当前诉求后台先行检索状态：pending 排队 / searching 检索中 → 显示"检索中"而非空态
const curRetrieving = computed(() => ['pending', 'searching'].includes(curItem.value?.retrieval_state))
// 法条命中不能冒充材料证据；done 且公开网站/共享资料都为 0 时进入无材料状态。
const curSearchedEmpty = computed(() => curItem.value?.retrieval_state === 'done' && materialEvidenceHits.value === 0)
const curRetrieveError = computed(() => curItem.value?.retrieval_state === 'error')
// 诉求正文永远展示申请人原文。指代消解只在后台服务于检索。
const curDisplayText = computed(() => curItem.value?.text || '')

const SRC_STEPS = ['政府公开网站', '共享资料库', '法律法规库']
function analysisSourceState(index) {
  const state = curItem.value?.retrieval_state
  if (state === 'done') return 'done'
  if (state === 'error') return 'error'
  if (state !== 'searching') return 'pending'
  if (index < srcStep.value) return 'done'
  if (index === srcStep.value) return 'running'
  return 'pending'
}
function analysisSourceLabel(index) {
  const state = analysisSourceState(index)
  return {
    done: '已检索',
    running: '检索中',
    error: '未完成',
    pending: '待检索',
  }[state]
}
const srcStep = ref(0)
let srcTimer = null
watch(() => advising.value || curRetrieving.value, (active) => {
  if (active) {
    srcStep.value = 0
    if (!srcTimer) {
      srcTimer = setInterval(() => {
        srcStep.value = Math.min(srcStep.value + 1, SRC_STEPS.length - 1)
      }, 850)
    }
  } else if (srcTimer) {
    clearInterval(srcTimer)
    srcTimer = null
    srcStep.value = 0
  }
})
onUnmounted(() => { if (srcTimer) { clearInterval(srcTimer); srcTimer = null } })

// ── 纠偏：改判定性 ──
const TYPE_OPTS = [
  { v: '公开类答复函|已主动公开', t: '可以公开 · 已主动公开' },
  { v: '公开类答复函|予以公开', t: '可以公开 · 予以公开' },
  { v: '非公开类答复函|', t: '不予公开' },
  { v: '无法提供答复函|', t: '无法提供' },
  { v: '第三方征求意见|', t: '第三方征求意见' },
  { v: '协助查询函|', t: '协助查询函' },
]
function itemV(it) {
  const advice = adviseSummary.value[it?.no] || it?.advise_result || {}
  if (defaultActiveDisclosureAdvice(it, advice)) return '公开类答复函|已主动公开'
  const template = it.advise_result?.templateVerdict || {}
  return `${it.type || template.doc_type || ''}|${it.open_type || template.open_type || ''}`
}

const selVerdict = ref('')
const verdictResolving = ref(false)
watch(cur, () => { selVerdict.value = itemV(curItem.value); correcting.value = false })
watch(items, () => { if (!selVerdict.value) selVerdict.value = itemV(curItem.value) }, { deep: true })

async function applyVerdict() {
  const selected = TYPE_OPTS.find((option) => option.v === selVerdict.value)
  if (!selected || verdictResolving.value) {
    if (!selected) ElMessage.warning('请选择研判类型')
    return
  }
  const [type, open_type = ''] = selected.v.split('|')
  const it = curItem.value
  const verdictChanged = itemV(it) !== selected.v
  verdictResolving.value = true
  try {
    const saved = type === '协助查询函'
      ? await applyItemAssistQuery(props.caseData.id, it.no)
      : await setItemVerdict(props.caseData.id, it.no, {
          type, open_type, qingxing_code: '', reason: '', law: '',
          adopted: verdictChanged ? [] : (it.adopted || []),
        })
    Object.assign(it, {
      type: saved.type,
      open_type: saved.open_type,
      qingxing_code: saved.qingxing_code,
      reason: saved.reason,
      law: saved.law,
      hits: saved.hits || it.hits,
      adopted: saved.adopted || it.adopted,
      attach: saved.attach || it.attach || [],
      advise_result: saved.advise || it.advise_result,
      pre_letter: saved.pre_letter ?? null,
      pre_letter_ok: saved.pre_letter_ok ?? null,
      pre_letter_sent: saved.pre_letter_sent ?? it.pre_letter_sent,
      pre_letter_reply: saved.pre_letter_reply ?? it.pre_letter_reply,
      confirmed: saved.confirmed ?? it.confirmed,
    })
    if (saved.advise) {
      adviseSummary.value = { ...adviseSummary.value, [it.no]: saved.advise }
    }
    correcting.value = false
    if (type === '协助查询函') {
      const names = (saved.recommended_agencies || []).map((agency) => agency.agency_name).filter(Boolean)
      ElMessage.success(
        names.length
          ? `第${it.no}项已改判为协助查询函，推荐机构：${names.join('、')}`
          : `第${it.no}项已改判为协助查询函，协助机构待人工确认`,
      )
    } else if (type === '第三方征求意见') {
      ElMessage.success(`第${it.no}项已改判为第三方征求意见，整件复核后统一编辑函件`)
    } else {
      const pending = saved.condition_analysis?.decision_status === 'needs_facts'
      ElMessage.success(
        pending
          ? `第${it.no}项已更新为「${itemTypeLabel(it)}」候选，具体情形为「${saved.reason}」，关键事实待核实`
          : `第${it.no}项已改判为「${itemTypeLabel(it)}」，具体情形由 AI 判定为「${saved.reason}」`,
      )
    }
  } catch (e) { ElMessage.error('改判失败：' + e.message) }
  finally { verdictResolving.value = false }
}

function goto(i) { cur.value = i; correcting.value = false }

// ── 书签栏溢出自适应 ──
// 诉求多时只在书签区域内横向滚动，避免撑宽办理台和整个页面。
const tabsEl = ref(null)
const showArrows = ref(false)
const canScrollLeft = ref(false)
const canScrollRight = ref(false)
function updateTabScroll() {
  const el = tabsEl.value
  const overflow = !!el && el.scrollWidth > el.clientWidth + 2
  showArrows.value = overflow
  canScrollLeft.value = overflow && el.scrollLeft > 2
  canScrollRight.value = overflow && el.scrollLeft + el.clientWidth < el.scrollWidth - 2
}
function scrollTabs(direction) {
  const el = tabsEl.value
  if (!el) return
  el.scrollBy({ left: direction * Math.max(220, el.clientWidth * 0.72), behavior: 'smooth' })
}
function scrollActiveIntoView() {
  const el = tabsEl.value
  if (!el) return
  const active = el.querySelector('.cw2-chip.active')
  if (active) active.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' })
}
watch(cur, () => nextTick(() => { scrollActiveIntoView(); updateTabScroll() }))
watch(() => items.value.length, () => nextTick(updateTabScroll))
onMounted(() => { nextTick(updateTabScroll); window.addEventListener('resize', updateTabScroll) })
onUnmounted(() => window.removeEventListener('resize', updateTabScroll))

async function confirmCur() {
  const it = curItem.value
  if (busy.value) return
  const shouldDefaultActiveDisclosure = defaultActiveDisclosureAdvice(it, curAdvise.value)
  if (
    it.pre_letter === 'assist'
    && curAdvise.value?.assistApplied === true
    && !assistTargetNames.value
  ) {
    ElMessage.warning('请先选择协助查询单位')
    return
  }
  // 前置流程均由结论类型确定；逐项确认只确认研判结论，函件在整件底部统一生成。
  if (it.pre_letter && it.pre_letter_ok !== 0 && !it.pre_letter_reply) {
    if (it.pre_letter_sent) {
      ElMessage.warning('该项正在等待外部反馈，收到反馈后再重新确认结论')
      return
    }
    if (it.pre_letter_ok == null && it.pre_letter !== 'thirdparty') {
      ElMessage.warning('请先完成人工选择的前置流程信息')
      return
    }
  }
  if (!it.type && !curAdvise.value?.doc) {
    ElMessage.warning('请先完成研判或人工选择答复类型')
    return
  }
  const evidenceMessage = missingRequiredContentEvidenceMessage(it)
  if (evidenceMessage) {
    ElMessage.warning(evidenceMessage)
    return
  }
  busy.value = true
  try {
    if (!it.type) {
      // 页面顶显的 AI 候选尚未落入人工结论；确认前先持久化同一候选，避免空 type 被错误合成。
      const a = curAdvise.value
      const template = a.templateVerdict || {}
      const saved = await setItemVerdict(props.caseData.id, it.no, {
        type: shouldDefaultActiveDisclosure ? '公开类答复函' : a.doc,
        open_type: shouldDefaultActiveDisclosure ? '已主动公开' : (a.openType || ''),
        reason: it.reason || '',
        qingxing_code: shouldDefaultActiveDisclosure
          ? 'GK1'
          : a.doc?.includes('无法')
          ? 'WF1'
          : (template.code || (a.qingxingCodes || [])[0] || ''),
        law: template.law || it.law || '', adopted: it.adopted || [],
      })
      Object.assign(it, {
        type: saved.type,
        open_type: saved.open_type,
        qingxing_code: saved.qingxing_code,
        reason: saved.reason,
        law: saved.law,
        hits: saved.hits || it.hits,
        adopted: saved.adopted || it.adopted,
        pre_letter: saved.pre_letter ?? null,
        pre_letter_ok: saved.pre_letter_ok ?? null,
      })
    }
    await confirmItem(props.caseData.id, it.no, true)
    it.confirmed = true
    if (allDone.value) {
      if (requiresExternalFeedback.value) {
        ElMessage.success('全部诉求已确认，请将本件转待外部反馈')
      } else {
        ElMessage.success('全部诉求已确认，可以生成答复函')
      }
      return
    }
    ElMessage.success(`第${it.no}项已复核确认`)
    const nextIdx = items.value.findIndex((x) => !x.confirmed)
    if (nextIdx >= 0) cur.value = nextIdx
  } catch (e) { ElMessage.error('确认失败：' + e.message) }
  finally { busy.value = false }
}

async function unconfirmCur() {
  const it = curItem.value
  if (busy.value) return
  busy.value = true
  try {
    await confirmItem(props.caseData.id, it.no, false)
    it.confirmed = false
    finalizedDoc.value = emptyFinalizedDoc()
  } catch (e) { ElMessage.error('操作失败：' + e.message) }
  finally { busy.value = false }
}
function nextUnconfirmed() {
  const n = items.value.findIndex((x) => !x.confirmed)
  if (n >= 0) cur.value = n
}

// ============ 前置文书（征求第三方意见函 / 协助查询函）============
const PRE_META = {
  thirdparty: { name: '征求第三方意见函', law: '《政府信息公开条例》第三十二条', ai: '涉及第三方个人信息、商业秘密等，公开前须先征求第三方意见' },
  assist: { name: '协助查询函', law: '《政府信息公开条例》第三十六条', ai: '所涉信息可能由其他行政机关制作或保存，需发函协助查询' },
}
const REPLY_OPTS = {
  thirdparty: ['第三方同意公开', '第三方不同意公开', '第三方部分同意公开', '逾期未反馈（依法决定）'],
  assist: ['该机关保存·可公开', '该机关保存·不宜公开', '该机关不保存该信息', '逾期未反馈'],
}
const preMeta = computed(() => PRE_META[curItem.value?.pre_letter] || null)
// 前置函态：judge待判 / need需出未发 / sent待回执 / replied已登记 / none不涉及
const preState = computed(() => {
  const it = curItem.value
  if (!it || !it.pre_letter) return null
  if (it.pre_letter_reply) return 'replied'
  if (it.pre_letter_sent) return 'sent'
  if (it.pre_letter_ok === 1) return 'need'
  if (it.pre_letter_ok === 0) return 'none'
  return 'judge'
})
const hasPendingExternalReply = computed(() => {
  const it = curItem.value
  return EXTERNAL_LETTER_TYPES.has(it?.pre_letter)
    && !!it.pre_letter_sent
    && !it.pre_letter_reply
})
const showCurrentAssistDetails = computed(() => {
  const it = curItem.value
  return it?.pre_letter === 'assist' && (!it.type || it.type === '协助查询函')
})
const showHistoricalAssist = computed(() => {
  const it = curItem.value
  return it?.pre_letter === 'assist'
    && !!it.type
    && it.type !== '协助查询函'
    && !!(it.pre_letter_sent || it.pre_letter_reply)
})

async function transferToExternalFeedback() {
  if (
    busy.value
    || !canTransferExternalFeedback.value
    || externalFeedbackConflict.value
    || (!allDone.value && !hasPendingAssistQuery.value)
  ) return
  const missingTargets = transferableExternalFeedbackItems.value.filter((item) => (
    item.pre_letter === 'assist'
    && item.advise_result?.assistApplied === true
    && !(item.advise_result?.assistAssessment?.target_agencies || []).some(
      (target) => target?.agency_name,
    )
  ))
  if (missingTargets.length) {
    ElMessage.warning(`第${missingTargets.map((item) => item.no).join('、')}项尚未选择协助查询单位`)
    return
  }
  const pending = transferableExternalFeedbackItems.value.filter((it) => !it.pre_letter_sent)
  const itemText = pending.map((it) => `第${it.no}项《${PRE_META[it.pre_letter]?.name || '前置文书'}》`).join('、')
  const generatingAssist = pending.some((it) => it.pre_letter === 'assist')
  try {
    await ElMessageBox.confirm(
      generatingAssist
        ? `系统将按协助单位合并${itemText}，生成对应协助查询函并挂起本件。确认继续？`
        : `确认发出${itemText}，并将本件转入“待外部反馈”？`,
      generatingAssist ? '生成协助查询函' : '转待外部反馈',
      {
        type: 'warning',
        confirmButtonText: generatingAssist ? '生成并挂起' : '确认转办',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  busy.value = true
  try {
    const res = await transferCaseToExternalFeedback(props.caseData.id)
    const affected = new Set(res.item_nos || [])
    for (const item of items.value) {
      if (affected.has(item.no)) item.pre_letter_sent = 1
    }
    ElMessage.success(
      res.assist_letter_count
        ? `已生成或更新 ${res.assist_letter_count} 份协助查询函，本件已挂起，共 ${res.pending_count || affected.size} 项待回复`
        : `本件已转“待外部反馈”，共 ${res.pending_count || affected.size} 项待回复`,
    )
    emit('reload')
    if (res.assist_letter_count) {
      generatedAssistLetters.value = res.assist_letters || []
      assistLetterVisible.value = true
    } else {
      router.push({ path: '/list', query: { tab: res.next || 'suspend' } })
    }
  } catch (e) {
    ElMessage.error('转办失败：' + e.message)
  } finally {
    busy.value = false
  }
}

const assistLetterVisible = ref(false)
const generatedAssistLetters = ref([])
function handleAssistLettersSaved() {
  emit('reload')
}

const thirdPartyLetterVisible = ref(false)
const generatedThirdPartyLetter = ref(null)
function openThirdPartyLetterEditor() {
  if (!allDone.value || externalFeedbackConflict.value || !canTransferExternalFeedback.value) return
  generatedThirdPartyLetter.value = null
  thirdPartyLetterVisible.value = true
}
function handleThirdPartyLetterGenerated(result) {
  const affected = new Set(result.item_nos || [])
  for (const item of items.value) {
    if (affected.has(item.no)) item.pre_letter_sent = 1
  }
  generatedThirdPartyLetter.value = result.third_party_letter || null
  emit('reload')
}

// 登记外部回执
const replyVisible = ref(false)
const replyResult = ref('')
const replyDate = ref('')
const replyOpts = computed(() => REPLY_OPTS[curItem.value?.pre_letter] || [])
function openReply() {
  replyResult.value = replyOpts.value[0] || ''
  replyDate.value = ''
  replyVisible.value = true
}
async function submitReply() {
  const it = curItem.value
  if (busy.value) return
  busy.value = true
  try {
    await preLetterReply(props.caseData.id, it.no, { result: replyResult.value, date: replyDate.value })
    it.pre_letter_reply = { result: replyResult.value, date: replyDate.value, file: '' }
    it.confirmed = false
    replyVisible.value = false
    ElMessage.success('外部反馈已登记，请根据反馈重新确认该项结论')
    emit('reload')
  } catch (e) { ElMessage.error('登记失败：' + e.message) }
  finally { busy.value = false }
}
async function reopenReply() {
  const it = curItem.value
  try {
    await preLetterReopen(props.caseData.id, it.no)
    it.pre_letter_reply = null
    it.confirmed = false
    emit('reload')
  } catch (e) { ElMessage.error('操作失败：' + e.message) }
}

function emptyFinalizedDoc() {
  return {
    docType: '', openType: '', title: '', sub: '', no: '', body: '', risk: '',
    attach: [], adopted: [], orgName: '', issueDate: '', versionId: '', version: 0, kind: '',
    missingLinkItemNos: [],
  }
}
const docPreviewVisible = ref(false)
const finalizedDoc = ref(emptyFinalizedDoc())
const finishing = ref(false)
const documentSaving = ref(false)
const savedDocumentBody = ref('')
const savedDocumentNumber = ref('')
const docEditor = ref(null)
const documentNumberInput = ref(null)
const manualLinkValues = ref({})
const CW_CONFIRM = [
  '申请人与申请内容核对无误',
  '逐项处理结果与法定情形、依据准确',
  '可公开部分随附材料齐全',
  '救济告知内容核对无误',
]
const cwChecks = ref([])
const cwGate = computed(() => cwChecks.value.length === CW_CONFIRM.length)
const orgName = computed(() => props.caseData?.org_name || props.caseData?.org || '本机关')
function todayCN() {
  const date = new Date()
  return `${date.getFullYear()} 年 ${date.getMonth() + 1} 月 ${date.getDate()} 日`
}
const documentEditable = computed(() => (
  !readonly.value
  && props.caseData?.status !== '已办结'
  && finalizedDoc.value.kind !== 'FINAL'
))
const pendingManualLinkNos = computed(() => (
  (finalizedDoc.value.missingLinkItemNos || []).filter((no) =>
    finalizedDoc.value.body.includes(`data-missing-public-link="${no}"`),
  )
))
const documentPrimaryLabel = '确认答复并办结'

function captureDocumentEditorBody() {
  if (docEditor.value) finalizedDoc.value.body = docEditor.value.innerHTML
  return finalizedDoc.value.body
}
function lockInlineDocumentNumber() {
  const numberNode = docEditor.value?.querySelector('.letter-number')
  if (!numberNode) return
  numberNode.setAttribute('contenteditable', 'false')
  numberNode.setAttribute('title', '请在右侧答复文号输入框中编辑')
}
function syncDocumentEditorBody() {
  nextTick(() => {
    if (!docEditor.value) return
    docEditor.value.innerHTML = finalizedDoc.value.body
    lockInlineDocumentNumber()
  })
}
function handleDocumentEditorClick(event) {
  if (event.target.closest('.letter-number')) {
    event.preventDefault()
    documentNumberInput.value?.focus()
    return
  }
  openDocumentPreviewLink(event)
}
function restoreUnsavedDocumentEdits() {
  if (!documentEditable.value) return
  finalizedDoc.value.body = savedDocumentBody.value
  finalizedDoc.value.no = savedDocumentNumber.value
  syncDocumentEditorBody()
}
function onDocumentNumberInput(value) {
  captureDocumentEditorBody()
  const wrapper = document.createElement('div')
  wrapper.innerHTML = finalizedDoc.value.body
  let numberNode = wrapper.querySelector('.letter-number')
  const number = String(value || '').trim()
  if (number) {
    if (!numberNode) {
      numberNode = document.createElement('p')
      numberNode.className = 'letter-number'
      wrapper.prepend(numberNode)
    }
    numberNode.textContent = number
  } else if (numberNode) {
    numberNode.remove()
  }
  finalizedDoc.value.body = wrapper.innerHTML
  syncDocumentEditorBody()
}
function applyManualLink(no) {
  const value = String(manualLinkValues.value[no] || '').trim()
  let url
  try {
    url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol)) throw new Error('invalid protocol')
  } catch {
    ElMessage.warning('请输入完整的 http 或 https 链接')
    return
  }
  captureDocumentEditorBody()
  const wrapper = document.createElement('div')
  wrapper.innerHTML = finalizedDoc.value.body
  const marker = wrapper.querySelector(`[data-missing-public-link="${no}"]`)
  if (!marker) {
    ElMessage.info(`第${no}项链接已写入正文`)
    return
  }
  const anchor = document.createElement('a')
  anchor.href = url.href
  anchor.target = '_blank'
  anchor.rel = 'noopener noreferrer'
  anchor.title = '在新窗口打开'
  anchor.textContent = url.href
  marker.replaceWith(anchor)
  finalizedDoc.value.body = wrapper.innerHTML
  syncDocumentEditorBody()
}

watch(docPreviewVisible, (visible) => {
  if (visible) syncDocumentEditorBody()
})

async function saveDocumentEdit(showMessage = true) {
  if (!versionedDocuments.value || !documentEditable.value) return finalizedDoc.value
  captureDocumentEditorBody()
  if (
    finalizedDoc.value.body === savedDocumentBody.value
    && finalizedDoc.value.no === savedDocumentNumber.value
  ) {
    if (showMessage) ElMessage.info('文书正文未修改')
    return finalizedDoc.value
  }
  documentSaving.value = true
  try {
    const saved = await saveDocumentVersion(
      props.caseData.id,
      finalizedDoc.value.versionId,
      finalizedDoc.value.version,
      finalizedDoc.value.body,
      finalizedDoc.value.no,
    )
    finalizedDoc.value.versionId = saved.id
    finalizedDoc.value.version = Number(saved.version || 0)
    finalizedDoc.value.body = saved.body_html || saved.body || finalizedDoc.value.body
    finalizedDoc.value.no = saved.no ?? finalizedDoc.value.no
    finalizedDoc.value.risk = saved.risk || ''
    finalizedDoc.value.missingLinkItemNos = saved.missing_public_link_item_nos || []
    savedDocumentBody.value = finalizedDoc.value.body
    savedDocumentNumber.value = finalizedDoc.value.no
    syncDocumentEditorBody()
    emit('reload')
    if (showMessage) ElMessage.success(`草稿已保存为版本 ${saved.version}`)
    return finalizedDoc.value
  } finally {
    documentSaving.value = false
  }
}
async function saveDocumentDraft() {
  try {
    await saveDocumentEdit(true)
  } catch (e) {
    ElMessage.error('保存草稿失败：' + (e.message || '请重试'))
  }
}

async function runFinalize() {
  if (!allDone.value || busy.value) return
  busy.value = true
  try {
    const res = versionedDocuments.value
      ? await createDocumentDraft(props.caseData.id)
      : await compositeFinalize(props.caseData.id)
    finalizedDoc.value = {
        docType: res.doc_type || '部分公开答复函',
        openType: res.open_type || '逐项答复',
        title: res.title || '答复函',
        sub: res.sub || '',
        no: res.no || '',
        body: mergeItemResponseParagraphs(res.body),
        risk: res.risk || '',
        attach: res.attach || [],
        adopted: res.adopted || [],
        orgName: res.org_name || '',
        issueDate: res.issue_date || '',
        versionId: res.id || '',
        version: Number(res.version || 0),
        kind: res.kind || '',
        missingLinkItemNos: res.missing_public_link_item_nos || [],
    }
    savedDocumentBody.value = finalizedDoc.value.body
    savedDocumentNumber.value = finalizedDoc.value.no
    manualLinkValues.value = Object.fromEntries(
      finalizedDoc.value.missingLinkItemNos.map((no) => [no, '']),
    )
    cwChecks.value = []
    docPreviewVisible.value = true
    emit('reload')
  } catch (e) { ElMessage.error('提交失败：' + e.message) }
  finally { busy.value = false }
}

function finalize() {
  if (busy.value) return
  if (externalFeedbackConflict.value) {
    ElMessage.error('征求第三方意见函与协助查询函不能在同一办件中同时生成，请先调整研判结论')
    return
  }
  if (hasPendingAssistQuery.value) {
    transferToExternalFeedback()
    return
  }
  if (!allDone.value) return
  if (hasPendingThirdParty.value) {
    openThirdPartyLetterEditor()
    return
  }
  if (requiresExternalFeedback.value) {
    transferToExternalFeedback()
    return
  }
  if (finalizedDoc.value.body) {
    docPreviewVisible.value = true
    return
  }
  runFinalize()
}
async function confirmFinishComposite() {
  if (!cwGate.value || finishing.value) return
  finishing.value = true
  try {
    if (versionedDocuments.value) {
      await saveDocumentEdit(false)
      await finalizeDocumentVersion(
        props.caseData.id, finalizedDoc.value.versionId, finalizedDoc.value.version,
      )
    } else {
      captureDocumentEditorBody()
      await finishCase(props.caseData.id, {
        doc_type: finalizedDoc.value.docType || '部分公开答复函',
        open_type: finalizedDoc.value.openType || '逐项答复',
        body: finalizedDoc.value.body || '',
        attach: finalizedDoc.value.attach || [],
        adopted: finalizedDoc.value.adopted || [],
      })
    }
    ElMessage.success('已确认答复并办结归档')
    docPreviewVisible.value = false
    router.push('/list')
  } catch (e) {
    ElMessage.error('确认办结失败：' + (e.message || '请重试'))
  } finally {
    finishing.value = false
  }
}
</script>

<template>
  <div class="cw">
    <!-- 分段书签栏（诉求序号·✓·状态点） + 进度条 -->
    <div class="cw2-rail">
      <div class="cw2-tab-nav">
        <button
          v-if="showArrows"
          class="cw2-arrow"
          :disabled="!canScrollLeft"
          aria-label="向前滚动诉求"
          title="向前滚动"
          @click="scrollTabs(-1)"
        >
          <el-icon><ArrowLeft /></el-icon>
        </button>
        <div class="cw2-tabs" ref="tabsEl" @scroll.passive="updateTabScroll">
          <div class="cw2-tabs-track">
            <button
              v-for="(it, i) in items" :key="it.no"
              class="cw2-chip"
              :class="{
                active: i === cur,
                done: caseAnalysisActive ? it.retrieval_state === 'done' : it.confirmed,
              }"
              :title="it.text_resolved || it.text" @click="goto(i)"
            >
              <span v-if="caseAnalysisActive && it.retrieval_state === 'searching'" class="cw2-chip-run">
                <el-icon class="cw-spin"><Loading /></el-icon>
              </span>
              <span v-else-if="caseAnalysisActive && it.retrieval_state === 'error'" class="cw2-chip-error">!</span>
              <span v-else-if="caseAnalysisActive && it.retrieval_state === 'done'" class="cw2-chip-ok">✓</span>
              <span v-else-if="!caseAnalysisActive && it.confirmed" class="cw2-chip-ok">✓</span>
              {{ segLabel(i + 1) }}<span
                v-if="!caseAnalysisActive && railStatus(it)"
                :class="railStatus(it).warn ? 'cw-warn' : ['cw-dot', railStatus(it).cls]"
                :title="railStatus(it).label"
              >{{ railStatus(it).warn ? '!' : '' }}</span>
            </button>
          </div>
        </div>
        <button
          v-if="showArrows"
          class="cw2-arrow"
          :disabled="!canScrollRight"
          aria-label="向后滚动诉求"
          title="向后滚动"
          @click="scrollTabs(1)"
        >
          <el-icon><ArrowRight /></el-icon>
        </button>
      </div>
      <div class="cw2-prog">
        <div class="cw2-bar">
          <div
            class="cw2-bar-fill"
            :class="{ analyzing: caseAnalysisActive }"
            :style="{ width: (caseAnalysisActive ? caseAnalysisProgress.percent : Math.round(doneCount / items.length * 100)) + '%' }"
          ></div>
        </div>
        <template v-if="caseAnalysisActive">
          研判进度 <b>{{ caseAnalysisProgress.completed }}</b>/{{ caseAnalysisProgress.total }}
        </template>
        <template v-else>已复核 <b>{{ doneCount }}</b>/{{ items.length }}</template>
      </div>
    </div>

    <!-- 通栏当前诉求只展示申请人原文。 -->
    <div class="cw2-req">
      <span class="cw2-req-t">{{ curDisplayText }}</span>
      <span v-if="caseAnalysisActive" class="cw-tag-analyzing">
        <el-icon v-if="curItem.retrieval_state === 'searching'" class="cw-spin"><Loading /></el-icon>
        {{ currentAnalysisStatus.badge }}
      </span>
      <span v-else-if="curItem.confirmed" class="cw-tag-done">✓ 已复核</span>
      <span v-else class="cw-tag-todo">待复核</span>
    </div>

    <!-- 办件级研判期间不暴露待确认结论或证据操作。 -->
    <section v-if="caseAnalysisActive" class="cw-analysis-stage" aria-live="polite" aria-busy="true">
      <div class="cw-analysis-head">
        <span class="cw-analysis-icon"><el-icon class="cw-spin"><Loading /></el-icon></span>
        <div class="cw-analysis-copy">
          <strong>AI研判中</strong>
          <span>{{ currentAnalysisStatus.detail }}</span>
        </div>
        <span v-if="caseAnalysisProgress.total" class="cw-analysis-count">
          {{ caseAnalysisProgress.completed }} / {{ caseAnalysisProgress.total }} 项
        </span>
      </div>
      <el-progress
        class="cw-analysis-progress"
        :percentage="caseAnalysisProgress.percent"
        :show-text="false"
        :stroke-width="7"
      />
      <div class="cw-analysis-current">
        <div class="cw-analysis-current-head">
          <span>当前诉求</span>
          <strong>{{ currentAnalysisStatus.title }}</strong>
          <span class="cw-analysis-badge" :class="`is-${currentAnalysisStatus.cls}`">
            {{ currentAnalysisStatus.badge }}
          </span>
        </div>
        <div class="cw-analysis-sources">
          <div
            v-for="(source, index) in SRC_STEPS"
            :key="source"
            class="cw-analysis-source"
            :class="`is-${analysisSourceState(index)}`"
          >
            <span class="cw-analysis-source-icon">
              <span v-if="analysisSourceState(index) === 'done'">✓</span>
              <el-icon v-else-if="analysisSourceState(index) === 'running'" class="cw-spin"><Loading /></el-icon>
              <span v-else-if="analysisSourceState(index) === 'error'">!</span>
              <span v-else>·</span>
            </span>
            <span class="cw-analysis-source-name">{{ source }}</span>
            <span class="cw-analysis-source-state">{{ analysisSourceLabel(index) }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- 研判完成后展示：研判确认 | AI 检索依据 -->
    <div v-else class="cw-panel-flat">
      <div class="cw-two">
        <!-- 左栏：研判确认（彩色结论卡 + 内联纠偏 + 内联前置函） -->
        <section class="cw-col cw-col-verdict">
          <div class="cw-col-h">
            <span>研判确认</span>
            <el-tooltip
              :content="itemAdviseBlockReason"
              :disabled="!itemAdviseBlockReason"
              placement="top"
            >
              <span v-if="canHandle && !readonly">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="advising || curRetrieving"
                  :disabled="!!itemAdviseBlockReason"
                  @click="runItemAdvise"
                >
                  <el-icon><Refresh /></el-icon>{{ itemAdviseLabel }}
                </el-button>
              </span>
            </el-tooltip>
          </div>
          <div class="cw-verdict" :class="'cw-verdict-' + effectiveVerdict.cls">
            <div class="cw-verdict-line">
              <div class="cw-verdict-now">
                <span class="cw-verdict-dot"></span><b>{{ effectiveVerdict.label }}</b>
                <button v-if="manualReview && !readonly && !hasPendingExternalReply" class="cw-fix" @click="correcting = !correcting">
                  {{ correcting ? '收起修改' : '修改' }}
                </button>
                <span v-if="!readonly" class="cw-verdict-ops">
                  <el-button
                    v-if="!curItem.confirmed"
                    size="small"
                    type="primary"
                    :loading="busy"
                    @click="confirmCur"
                  >确认结论</el-button>
                  <template v-else>
                    <span class="cw-ops-done">✓ 已复核</span>
                    <el-button size="small" plain :loading="busy" @click="unconfirmCur">取消确认</el-button>
                  </template>
                </span>
              </div>
              <div v-if="showCurrentAssistDetails" class="cw-assist-target-row">
                <span class="cw-assist-target-label">协助单位</span>
                <strong :class="{ 'is-empty': !assistTargetNames }">
                  {{ assistTargetNames || '待选择' }}
                </strong>
                <span class="cw-assist-target-actions">
                  <el-button
                    v-if="assistTargetNames"
                    size="small"
                    type="primary"
                    link
                    @click="copyAssistTargetNames"
                  >
                    <el-icon><CopyDocument /></el-icon>复制
                  </el-button>
                  <el-button
                    v-if="!readonly && !curItem.pre_letter_sent && !curItem.pre_letter_reply"
                    size="small"
                    type="primary"
                    link
                    @click="openAssistTargetEditor"
                  >
                    <el-icon><EditPen /></el-icon>{{ assistTargetNames ? '修改' : '选择' }}
                  </el-button>
                </span>
              </div>
              <!-- 协助查询待发阶段由底部统一操作承接；发出后仍展示反馈状态。 -->
              <div
                v-if="preMeta && !showHistoricalAssist && ['replied', 'sent'].includes(preState)"
                class="cw-verdict-pre"
              >
                <span class="cw-pre-txt">
                  ⚑
                  <template v-if="preState === 'replied'">外部反馈已登记：{{ curItem.pre_letter_reply.result }}</template>
                  <template v-else>《{{ preMeta.name }}》已发出 · 待外部回复</template>
                </span>
                <span v-if="!readonly" class="cw-pre-act">
                  <template v-if="preState === 'replied'">
                    <button class="cw-pre-lk" @click="reopenReply">重新登记</button>
                  </template>
                  <template v-else>
                    <button class="cw-pre-lk pri" @click="openReply">上传反馈</button>
                  </template>
                </span>
              </div>
            </div>
            <!-- 纠偏改判面板 -->
            <div v-if="manualReview && !readonly && correcting" class="cw-fix-row">
              <span class="cw-fix-l">改判为</span>
              <el-select v-model="selVerdict" size="small" class="cw-sel">
                <el-option v-for="option in TYPE_OPTS" :key="option.v" :label="option.t" :value="option.v" />
              </el-select>
              <el-button size="small" type="primary" :loading="verdictResolving" @click="applyVerdict">应用</el-button>
            </div>
          </div>
          <div v-if="showHistoricalAssist" class="cw-assist-history">
            <div class="cw-assist-history-main">
              <span class="cw-assist-history-label">历史协查记录</span>
              <span class="cw-assist-history-status">
                <template v-if="preState === 'replied'">外部反馈已登记：{{ curItem.pre_letter_reply.result }}</template>
                <template v-else>《协助查询函》已发出 · 待外部回复</template>
              </span>
            </div>
            <div class="cw-assist-history-targets">
              <span>原协助单位</span>
              <strong>{{ assistTargetNames || '未记录' }}</strong>
              <el-button
                v-if="assistTargetNames"
                size="small"
                type="primary"
                link
                @click="copyAssistTargetNames"
              >
                <el-icon><CopyDocument /></el-icon>复制
              </el-button>
            </div>
            <div v-if="!readonly" class="cw-assist-history-actions">
              <button v-if="preState === 'replied'" class="cw-pre-lk" @click="reopenReply">重新登记</button>
              <button v-else class="cw-pre-lk pri" @click="openReply">上传反馈</button>
            </div>
          </div>
          <!-- AI 研判说明：顶部已顶显结论，此处只补命中依据说明(不重复结论标题) -->
          <div v-if="curAdvise" class="cw-advise">
            <div class="cw-adv-t">
              <el-icon>
                <EditPen v-if="operatorOverrideText" />
                <MagicStick v-else />
              </el-icon>
              {{ operatorOverrideText ? '调整说明' : '研判说明' }}
            </div>
            <div v-if="displayedAdviseSuggest" class="cw-adv-s" v-html="displayedAdviseSuggest"></div>
            <div v-if="assistDutyEvidence.length" class="cw-adv-evidence">
              <span>职责依据</span>{{ assistDutyEvidence.join('；') }}
            </div>
            <div v-if="curAdvise.conditionAnalysis?.supporting_facts?.length" class="cw-adv-evidence">
              <span>支持事实</span>{{ curAdvise.conditionAnalysis.supporting_facts.join('；') }}
            </div>
            <div v-if="curAdvise.conditionAnalysis?.missing_facts?.length" class="cw-adv-evidence pending">
              <span>缺失要件</span>{{ curAdvise.conditionAnalysis.missing_facts.join('；') }}
            </div>
          </div>
        </section>

        <!-- 右栏：AI 检索依据（按来源大类分组·可折叠·详情/采纳） -->
        <section class="cw-col cw-col-evi">
          <div class="cw-col-h">AI 检索依据</div>

          <div class="cr-hits cr-hits-col">
            <div class="cr-hits-h static">
              <span>泰小助 · 跨来源检索命中 <b>{{ totalHits }}</b> 条</span>
            </div>
            <div class="cr-hits-body">
              <div v-if="advising || curRetrieving" class="cw-hit-loading">
                <div class="cw-hl-head">
                  <el-icon class="cw-spin"><Loading /></el-icon>
                  <span>{{ advising ? '泰小助正在跨数据源实时检索该诉求依据…' : '泰小助正在后台跨数据源检索该诉求依据…' }}</span>
                </div>
                <div class="cw-hl-srcs">
                  <div
                    v-for="(source, index) in SRC_STEPS"
                    :key="source"
                    class="cw-hl-src"
                    :class="{ done: index < srcStep, cur: index === srcStep }"
                  >
                    <span class="cw-hl-ic">
                      <template v-if="index < srcStep">✓</template>
                      <el-icon v-else-if="index === srcStep" class="cw-spin"><Loading /></el-icon>
                      <template v-else>·</template>
                    </span>
                    <span class="cw-hl-nm">{{ source }}</span>
                    <span class="cw-hl-st">{{ index < srcStep ? '已检索' : (index === srcStep ? '检索中…' : '待检索') }}</span>
                  </div>
                </div>
              </div>
              <template v-else-if="totalHits">
                <div v-for="g in evidenceCats" :key="g.cat.cls" class="cr-cat">
                  <div class="cr-cat-h" :class="g.cat.cls" @click="toggleCat(g.cat.cls)">
                    <span class="cr-cat-dot"></span>{{ g.cat.name }}<span class="cr-cat-n">{{ g.list.length }}</span>
                    <span class="cr-cat-tools">
                      <el-button
                        v-if="g.cat.cls === 'c-web' && canHandle && canChoosePublicInformation"
                        size="small"
                        type="primary"
                        link
                        :disabled="readonly || caseAnalysisActive || curRetrieving"
                        @click.stop="openPublicInformationPicker"
                      >
                        <el-icon><Search /></el-icon>检索公开信息
                      </el-button>
                      <el-button
                        v-if="g.cat.cls === 'c-share' && canHandle && canManageAttachments"
                        size="small"
                        type="primary"
                        link
                        :disabled="readonly"
                        @click.stop="openMaterialPicker"
                      >
                        <el-icon><FolderOpened /></el-icon>选择随函材料
                      </el-button>
                      <span class="cr-cat-toggle">{{ catOpen(g.cat.cls) ? '收起 ▲' : '展开 ▼' }}</span>
                    </span>
                  </div>
                  <div v-show="catOpen(g.cat.cls)" class="cr-cat-body">
                    <div v-if="!g.list.length" class="cr-cat-empty">本次未命中</div>
                    <div
                      v-for="o in g.list" :key="o.hi"
                      class="cr-hit" :class="['cr-hit-' + g.cat.cls, { on: hitSelected(o.hh) }]"
                    >
                      <div class="cr-hit-top">
                        <div class="cr-hit-t">
                          {{ hitTitle(o.hh) }}
                          <span v-if="hitNatureTag(g.cat.cls, o.hh)" class="law-nature">
                            {{ hitNatureTag(g.cat.cls, o.hh) }}
                          </span>
                        </div>
                        <div v-if="o.hh.operator_selected" class="cr-hit-scores">
                          <span class="cr-manual">人工选择</span>
                        </div>
                      </div>
                      <div v-if="o.hh.ai_reason" class="cr-ai-reason">{{ o.hh.ai_reason }}</div>
                      <div class="cr-hit-f">
                        <span class="cr-hit-acts">
                          <el-button size="small" text class="cr-lk" @click="openHitDetail(o.hh)">详情</el-button>
                          <el-tooltip
                            :content="evidenceRestrictionMessage(o.hh)"
                            :disabled="!evidenceRestrictionMessage(o.hh)"
                            placement="top"
                          >
                            <span>
                              <el-button
                                size="small" :type="hitSelected(o.hh) ? 'primary' : 'default'" :plain="!hitSelected(o.hh)"
                                class="cr-hit-btn"
                                :disabled="readonly || isTemplateConditionSelected(o.hh) || !canToggleAdopt(o.hh)"
                                @click="toggleAdopt(o.hh)"
                              >{{ hitActionLabel(o.hh) }}</el-button>
                            </span>
                          </el-tooltip>
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              </template>
              <div v-else class="cr-hit-empty">
                <el-icon class="cr-empty-ic"><Search /></el-icon>
                <template v-if="curSearchedEmpty">
                  <div class="cr-empty-t">跨来源未找到可用材料</div>
                  <div class="cr-empty-d">政府公开网站和共享资料库均未命中可用于答复本事项的材料，当前研判结论按无法提供形成。</div>
                  <el-button v-if="canHandle && !readonly" size="small" type="primary" plain :loading="advising" :disabled="!!itemAdviseBlockReason" class="cr-empty-btn" @click="runItemAdvise">重新研判</el-button>
                </template>
                <template v-else-if="curRetrieveError && canHandle">
                  <div class="cr-empty-t">后台研判未完成</div>
                  <div class="cr-empty-d">该诉求后台研判中断。</div>
                  <el-button size="small" type="primary" plain :loading="advising" :disabled="!!itemAdviseBlockReason" class="cr-empty-btn" @click="runItemAdvise">重试研判</el-button>
                </template>
                <template v-else-if="canHandle">
                  <div class="cr-empty-t">尚未研判该诉求</div>
                  <el-button size="small" type="primary" plain :loading="advising" :disabled="!!itemAdviseBlockReason" class="cr-empty-btn" @click="runItemAdvise">开始 AI 研判</el-button>
                </template>
                <template v-else>
                  <div class="cr-empty-t">按预置研判给出定性建议</div>
                  <div class="cr-empty-d">该项定性：{{ itemTypeLabel(curItem) }}。经办人可核对法条来源后确认。</div>
                </template>
                <div v-if="canHandle && (canChoosePublicInformation || canManageAttachments)" class="cr-empty-actions">
                  <el-button
                    v-if="canChoosePublicInformation"
                    size="small"
                    :disabled="readonly || caseAnalysisActive || curRetrieving"
                    @click="openPublicInformationPicker"
                  >
                    <el-icon><Search /></el-icon>检索公开信息
                  </el-button>
                  <el-button
                    v-if="canManageAttachments"
                    size="small"
                    :disabled="readonly"
                    @click="openMaterialPicker"
                  >
                    <el-icon><FolderOpened /></el-icon>选择随函材料
                  </el-button>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- 底部操作区（单一按钮组·折叠逻辑，只读态隐藏） -->
      <div class="cw-actions cw-actions-end">
        <template v-if="readonly">
          <span class="cw-ro">只读：当前角色对办件工作台为「查看」权限，不可办理。</span>
        </template>
        <div v-else class="cw-act-r">
          <template v-if="hasPendingAssistQuery">
            <span class="cw-all-tip">本件含协助查询项</span>
            <el-button
              type="primary"
              :loading="busy"
              :disabled="!canTransferExternalFeedback"
              @click="finalize"
            >{{ submitLabel }}</el-button>
          </template>
          <template v-else-if="allDone">
            <span class="cw-all-tip">全部 {{ items.length }} 项已复核确认</span>
            <el-button
              type="primary"
              :loading="busy"
              :disabled="requiresExternalFeedback && !canTransferExternalFeedback"
              @click="finalize"
            >{{ submitLabel }}</el-button>
          </template>
          <template v-else-if="curItem.confirmed">
            <el-button type="primary" @click="nextUnconfirmed">下一未复核 →</el-button>
          </template>
          <span v-else class="cw-all-tip">请在研判结论右侧逐项确认</span>
        </div>
      </div>
    </div>

    <el-dialog
      v-model="publicInformationVisible"
      title="检索政府公开信息"
      width="min(880px, calc(100vw - 24px))"
      top="7vh"
      destroy-on-close
      :close-on-click-modal="false"
    >
      <div class="public-information-toolbar">
        <div class="public-information-search-group">
          <div class="public-information-query">
            <div class="public-information-tags">
              <span
                v-for="keyword in publicInformationKeywords"
                :key="keyword"
                class="public-information-tag-item"
                :class="{ editing: publicInformationEditingKeyword === keyword }"
              >
                <input
                  v-if="publicInformationEditingKeyword === keyword"
                  :ref="setPublicInformationEditInput"
                  v-model="publicInformationEditingValue"
                  class="public-information-tag-edit"
                  aria-label="修改检索标签"
                  @blur="finishPublicInformationKeywordEdit()"
                  @keydown.enter.prevent="finishPublicInformationKeywordEdit()"
                  @keydown.esc.prevent="finishPublicInformationKeywordEdit({ cancel: true })"
                />
                <el-tag
                  v-else
                  closable
                  disable-transitions
                  size="small"
                  effect="plain"
                  class="public-information-tag"
                  @click="startPublicInformationKeywordEdit(keyword, $event)"
                  @close="removePublicInformationKeyword(keyword)"
                >{{ keyword }}</el-tag>
              </span>
              <input
                v-model="publicInformationKeywordInput"
                class="public-information-tag-input"
                placeholder="+ 检索标签，回车添加"
                aria-label="添加检索标签"
                @keydown.enter.prevent="addPublicInformationKeyword"
              />
            </div>
          </div>
          <el-button
            type="primary"
            size="small"
            class="public-information-search-button"
            :loading="publicInformationLoading"
            @click="loadPublicInformation"
          >
            <el-icon><Search /></el-icon>搜索
          </el-button>
        </div>
        <div
          v-if="publicInformationPendingCount || publicInformationSyncState.running"
          class="public-information-sync-area"
        >
          <el-tooltip content="同步新发现的政府公开信息" placement="top" :show-after="500">
            <el-button
              plain
              size="small"
              class="public-information-sync-button"
              :loading="publicInformationSyncStarting || publicInformationSyncState.running"
              :disabled="publicInformationSyncStarting || publicInformationSyncState.running"
              @click="syncPendingPublicInformation"
            >
              <el-icon v-if="!publicInformationSyncState.running"><Refresh /></el-icon>
              {{ publicInformationSyncState.running
                ? '正在同步'
                : `同步 ${publicInformationPendingCount} 条` }}
            </el-button>
          </el-tooltip>
        </div>
      </div>
      <el-table
        :data="publicInformationRows"
        v-loading="publicInformationLoading"
        height="430"
        empty-text="未找到相关政府公开信息"
      >
        <el-table-column label="公开信息" min-width="410">
          <template #default="{ row }">
            <div class="public-information-title">
              <a
                v-if="row.url"
                :href="row.url"
                target="_blank"
                rel="noopener noreferrer"
                title="在新窗口打开原文"
              >
                <span>{{ row.title }}</span>
                <el-icon><TopRight /></el-icon>
              </a>
              <strong v-else>{{ row.title }}</strong>
            </div>
            <div class="public-information-excerpt">{{ row.excerpt || '无可展示摘要' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="source" label="发布机关" min-width="140" show-overflow-tooltip />
        <el-table-column prop="published_at" label="发布日期" width="112">
          <template #default="{ row }">{{ row.published_at || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="112" align="center" fixed="right">
          <template #default="{ row }">
            <el-button
              size="small"
              :type="row.already_selected ? 'success' : 'primary'"
              :plain="!row.already_selected"
              :disabled="row.already_selected"
              :loading="publicInformationBindingId === row.id"
              @click="choosePublicInformation(row)"
            >{{ row.already_selected ? '已加入' : '加入依据' }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="publicInformationVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="materialVisible"
      title="选择随函材料"
      width="min(960px, calc(100vw - 24px))"
      top="7vh"
      destroy-on-close
      :close-on-click-modal="false"
    >
      <el-tabs v-model="materialTab" class="material-tabs">
        <el-tab-pane label="从共享资料库选择" name="library">
          <div class="material-toolbar">
            <el-input
              v-model="materialKeyword"
              clearable
              placeholder="搜索资料名称、所属部门、项目或标签"
              @keyup.enter="loadSharedMaterials"
              @clear="loadSharedMaterials"
            >
              <template #append>
                <el-button :loading="materialLoading" @click="loadSharedMaterials">
                  <el-icon><Search /></el-icon>
                </el-button>
              </template>
            </el-input>
          </div>
          <el-table
            :data="materialRows"
            v-loading="materialLoading"
            height="360"
            empty-text="共享资料库中没有可用原文件"
          >
            <el-table-column prop="name" label="资料名称" min-width="210" show-overflow-tooltip />
            <el-table-column prop="project_name" label="所属项目" min-width="130" show-overflow-tooltip>
              <template #default="{ row }">{{ row.project_name || '未归项目' }}</template>
            </el-table-column>
            <el-table-column label="标签" min-width="150">
              <template #default="{ row }">
                <div v-if="row.tags?.length" class="material-tag-list">
                  <el-tag v-for="tag in row.tags.slice(0, 2)" :key="tag" size="small" effect="plain">{{ tag }}</el-tag>
                  <span v-if="row.tags.length > 2">+{{ row.tags.length - 2 }}</span>
                </div>
                <span v-else class="material-empty">—</span>
              </template>
            </el-table-column>
            <el-table-column prop="department" label="所属部门" min-width="130" show-overflow-tooltip />
            <el-table-column label="大小" width="82" align="right">
              <template #default="{ row }">{{ formatMaterialSize(row.file_size) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="104" align="center" fixed="right">
              <template #default="{ row }">
                <el-button
                  size="small"
                  :type="row.already_bound ? 'success' : 'primary'"
                  :plain="!row.already_bound"
                  :disabled="row.already_bound"
                  :loading="materialBindingId === row.id"
                  @click="chooseSharedMaterial(row)"
                >{{ row.already_bound ? '已绑定' : '选择' }}</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane label="上传新材料" name="upload">
          <div class="material-upload">
            <el-upload
              :limit="1"
              :auto-upload="false"
              :on-change="handleMaterialFile"
              :on-exceed="handleMaterialFileExceed"
              accept=".pdf,.xlsx,.xls,.doc,.docx,.txt,.md,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp"
              drag
            >
              <el-icon class="material-upload-icon"><UploadFilled /></el-icon>
              <div><em>选择文件</em></div>
              <template #tip>
                <div class="material-upload-tip">支持 PDF、Word、Excel、图片和文本文件，单文件不超过 50 MB</div>
              </template>
            </el-upload>
            <el-form label-width="86px" class="material-form">
              <el-form-item label="资料名称" required>
                <el-input v-model="materialName" maxlength="120" show-word-limit />
              </el-form-item>
              <el-form-item label="所属部门">
                <el-input v-model="materialDepartment" maxlength="80" />
              </el-form-item>
              <el-form-item label="所属项目">
                <el-select v-model="materialProjectId" style="width:100%">
                  <el-option label="未归项目" value="" />
                  <el-option
                    v-for="project in materialProjectOptions"
                    :key="project.id"
                    :label="project.name"
                    :value="project.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="资料标签">
                <el-select
                  v-model="materialTags"
                  multiple
                  filterable
                  allow-create
                  default-first-option
                  :multiple-limit="12"
                  placeholder="添加标签"
                  style="width:100%"
                />
              </el-form-item>
            </el-form>
          </div>
        </el-tab-pane>
      </el-tabs>
      <template #footer>
        <el-button @click="materialVisible = false">关闭</el-button>
        <el-button
          v-if="materialTab === 'upload'"
          type="primary"
          :loading="materialUploading"
          @click="uploadAndBindMaterial"
        >上传并绑定</el-button>
      </template>
    </el-dialog>

    <!-- 检索依据详情弹窗 -->
    <el-dialog
      v-model="detailVisible"
      :title="detailCatName + ' · 详情'"
      :width="isSharedDetail ? 'min(920px, 92vw)' : '560px'"
      destroy-on-close
      @closed="clearDetailPreview"
    >
      <template v-if="detailHit">
        <div class="hd-title">
          {{ hitTitle(detailHit) }}
          <span v-if="detailNature" class="law-nature">{{ detailNature }}</span>
        </div>
        <div class="hd-meta">来源：{{ hitFromLabel(detailHit, detailCatName) }}<template v-if="detailHit.rel"> · 相关度 {{ detailHit.rel }}%</template></div>
        <div class="hd-body">{{ detailHit.d || '（暂无更多明细）' }}</div>
        <a v-if="detailHit.url" class="hd-link" :href="detailHit.url" target="_blank" rel="noopener noreferrer">查看政府网原页 / 公开页 ↗</a>
        <section v-if="isSharedDetail" class="hd-original">
          <div class="hd-original-head">
            <span>原文件</span>
            <el-button
              v-if="detailHit.kb_id && !detailPreview.fallback"
              size="small"
              text
              type="primary"
              :disabled="detailPreviewLoading"
              @click="downloadDetailOriginal"
            >下载原件</el-button>
          </div>
          <div v-loading="detailPreviewLoading" class="hd-preview">
            <iframe
              v-if="detailPreview.format === 'pdf' && detailPreview.fileUrl"
              :src="detailPreview.fileUrl"
              class="hd-pdf"
              :title="detailHit.t + ' PDF 预览'"
            ></iframe>
            <img
              v-else-if="detailPreview.format === 'image' && detailPreview.fileUrl"
              :src="detailPreview.fileUrl"
              class="hd-image"
              :alt="detailHit.t"
            />
            <div v-else-if="detailPreview.format === 'html'" class="hd-doc" v-html="detailPreview.html"></div>
            <pre v-else-if="detailPreview.format === 'text' && detailPreview.text" class="hd-text">{{ detailPreview.text }}</pre>
            <el-empty
              v-else-if="detailPreview.error"
              :description="detailPreview.error"
              :image-size="48"
            />
            <el-empty
              v-else-if="!detailPreviewLoading && detailPreview.format === 'unsupported'"
              description="该格式暂不支持在线预览，请下载原件查看"
              :image-size="48"
            />
          </div>
          <div v-if="detailPreview.fallback" class="hd-fallback">原文件暂不可用，当前展示的是入库时提取的文本。</div>
        </section>
      </template>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button
          v-if="detailHit && !readonly && (!detailHit.retrieval_only || isAdopted(detailHit))" type="primary"
          @click="toggleAdopt(detailHit); detailVisible = false"
        >{{ detailHit && isAdopted(detailHit) ? '取消采纳' : '采纳依据' }}</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="assistTargetVisible"
      title="编辑协助查询单位"
      width="min(560px, calc(100vw - 24px))"
      destroy-on-close
      :close-on-click-modal="false"
    >
      <el-form label-position="top">
        <el-form-item label="协助单位" required>
          <div class="assist-target-editor-input" @paste.capture="handleAssistTargetPaste">
            <el-select
              v-model="assistTargetValues"
              multiple
              collapse-tags
              collapse-tags-tooltip
              :multiple-limit="5"
              filterable
              allow-create
              default-first-option
              :loading="assistTargetLoading"
              :disabled="assistTargetLoading"
              placeholder="检索或输入单位名称（最多 5 个）"
              class="assist-target-select"
            >
              <el-option
                v-for="option in assistTargetOptions"
                :key="option.id"
                :label="option.name"
                :value="option.id"
              >
                <span>{{ option.name }}</span>
                <span class="assist-target-option-meta">{{ option.type }}</span>
              </el-option>
            </el-select>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assistTargetVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="assistTargetSaving"
          :disabled="assistTargetLoading || !assistTargetValues.length"
          @click="saveAssistTargets"
        >保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="docPreviewVisible"
      :title="documentEditable ? '答复函编辑 · 核对提交' : '答复函预览 · 核对办结'"
      width="min(1040px, calc(100vw - 24px))"
      top="5vh"
      @closed="restoreUnsavedDocumentEdits"
    >
      <div class="doc-modal">
        <div class="dm-left">
          <div class="doc-paper">
            <div class="doc-title">{{ finalizedDoc.title || '答复函' }}</div>
            <div v-if="finalizedDoc.sub" class="doc-sub">{{ finalizedDoc.sub }}</div>
            <div
              ref="docEditor"
              class="doc-body"
              :class="{ 'is-editing': documentEditable }"
              :contenteditable="documentEditable"
              :spellcheck="false"
              @click="handleDocumentEditorClick"
              @pointerover="decorateDocumentPreviewLink"
              v-html="finalizedDoc.body"
            ></div>
          </div>
          <div v-if="finalizedDoc.attach.length" class="doc-annex">
            <div class="annex-title">随附材料（共 {{ finalizedDoc.attach.length }} 项）</div>
            <div v-for="(attachment, index) in finalizedDoc.attach" :key="attachment" class="annex-row">
              <el-icon><Paperclip /></el-icon>
              <span>附件{{ index + 1 }}. {{ attachment }}</span>
            </div>
          </div>
        </div>
        <div class="dm-right">
          <el-alert v-if="finalizedDoc.risk" type="warning" :closable="false" show-icon class="risk-bar">
            <template #title>{{ finalizedDoc.risk }}</template>
          </el-alert>
          <div v-if="documentEditable && pendingManualLinkNos.length" class="manual-link-card">
            <div class="manual-link-head">待补公开链接 <b>{{ pendingManualLinkNos.length }}</b> 项</div>
            <div v-for="no in pendingManualLinkNos" :key="no" class="manual-link-row">
              <span>第{{ no }}项</span>
              <el-input
                v-model="manualLinkValues[no]"
                size="small"
                placeholder="https://"
                @keyup.enter="applyManualLink(no)"
              />
              <el-button size="small" type="primary" plain title="写入答复函" @click="applyManualLink(no)">
                <el-icon><Link /></el-icon>
              </el-button>
            </div>
          </div>
          <div class="ki-card">
            <div class="ki-head">关键信息核对</div>
            <div class="ki-row"><span class="ki-k">申请人/单位</span><span class="ki-v">{{ caseData.applicant }}</span></div>
            <div class="ki-row"><span class="ki-k">收到日期</span><span class="ki-v">{{ caseData.recv_date || caseData.date || '—' }}</span></div>
            <div class="ki-row"><span class="ki-k">答复截止</span><span class="ki-v">{{ caseData.due_date || caseData.due || '—' }}</span></div>
            <div class="ki-row ki-row-input">
              <span class="ki-k">答复文号</span>
              <el-input
                v-if="documentEditable"
                ref="documentNumberInput"
                v-model="finalizedDoc.no"
                class="ki-number-input"
                maxlength="100"
                placeholder="请输入答复文号"
                @input="onDocumentNumberInput"
              />
              <span v-else class="ki-v">{{ finalizedDoc.no || '尚未绑定' }}</span>
            </div>
            <div class="ki-row"><span class="ki-k">答复机关</span><span class="ki-v">{{ finalizedDoc.orgName || orgName }}</span></div>
            <div class="ki-row"><span class="ki-k">成文日期</span><span class="ki-v">{{ finalizedDoc.issueDate || todayCN() }}</span></div>
            <div class="ki-row"><span class="ki-k">诉求项数</span><span class="ki-v">{{ items.length }} 项</span></div>
            <div class="ki-row"><span class="ki-k">随附材料</span><span class="ki-v">{{ finalizedDoc.attach.length }} 份</span></div>
          </div>
          <div class="doc-confirm">
            <div class="dc-h"><el-icon><Warning /></el-icon> 出函前确认</div>
            <el-checkbox-group v-model="cwChecks" class="dc-items">
              <el-checkbox v-for="(text, index) in CW_CONFIRM" :key="text" :value="index" class="dc-item">{{ text }}</el-checkbox>
            </el-checkbox-group>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="docPreviewVisible = false">{{ documentEditable ? '取消' : '关闭' }}</el-button>
        <el-button v-if="versionedDocuments && documentEditable" :loading="documentSaving" @click="saveDocumentDraft">保存草稿</el-button>
        <el-button type="primary" :loading="finishing" :disabled="!cwGate" @click="confirmFinishComposite">{{ documentPrimaryLabel }}</el-button>
      </template>
    </el-dialog>

    <!-- 生成后的协助查询函统一查看与修改 -->
    <AssistLetterDialog
      v-model="assistLetterVisible"
      :case-id="caseData.id"
      :can-edit="canHandle && !readonly"
      :initial-letters="generatedAssistLetters"
      @saved="handleAssistLettersSaved"
    />

    <ThirdPartyLetterDialog
      v-model="thirdPartyLetterVisible"
      :case-id="caseData.id"
      :can-edit="canHandle && !readonly"
      :draft-mode="!generatedThirdPartyLetter"
      :initial-letter="generatedThirdPartyLetter"
      @generated="handleThirdPartyLetterGenerated"
      @saved="emit('reload')"
    />

    <!-- 登记外部回执弹窗 -->
    <el-dialog v-model="replyVisible" title="登记外部反馈" width="520px">
      <div class="rr-tip">征求第三方意见、协助查询所需时间不计入答复期限（《条例》第三十三条第二款）。</div>
      <div class="rr-field">
        <label>回执结果</label>
        <el-select v-model="replyResult" style="width:100%">
          <el-option v-for="o in replyOpts" :key="o" :label="o" :value="o" />
        </el-select>
      </div>
      <div class="rr-field">
        <label>回执日期</label>
        <el-date-picker v-model="replyDate" type="date" value-format="YYYY-MM-DD" placeholder="选择回执日期" style="width:100%" />
      </div>
      <template #footer>
        <el-button @click="replyVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitReply">确认登记</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.cw { display: flex; flex-direction: column; }

/* ── 分段书签栏 + 进度条 ── */
.cw2-rail { display: flex; align-items: center; gap: 14px; min-width: 0; margin-bottom: 16px; }
.cw2-tab-nav { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1 1 0; }
.cw2-arrow { flex-shrink: 0; width: 30px; height: 30px; border: 1px solid var(--border); border-radius: 6px; background: #fff; color: var(--text-2); font-size: 15px; line-height: 1; cursor: pointer; display: flex; align-items: center; justify-content: center; transition: .15s; }
.cw2-arrow:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-light); }
.cw2-arrow:disabled { cursor: default; opacity: .38; border-color: var(--border); color: var(--text-3); background: #fff; }
.cw2-tabs { min-width: 0; flex: 1 1 auto; overflow-x: auto; overflow-y: hidden; padding-bottom: 4px; scroll-behavior: smooth; scrollbar-width: thin; scrollbar-color: #C5CEDD transparent; }
.cw2-tabs::-webkit-scrollbar { height: 5px; }
.cw2-tabs::-webkit-scrollbar-track { background: transparent; }
.cw2-tabs::-webkit-scrollbar-thumb { border-radius: 9999px; background: #C5CEDD; }
.cw2-tabs-track { display: inline-flex; min-width: max-content; overflow: hidden; border: 1px solid var(--border); border-radius: 8px; background: #F4F7FC; }
.cw2-chip { flex-shrink: 0; display: inline-flex; align-items: center; gap: 6px; padding: 9px 18px; border: none; border-right: 1px solid var(--border); border-radius: 0; background: transparent; font-size: 12.5px; color: var(--text-2); cursor: pointer; font-family: inherit; white-space: nowrap; transition: .15s; }
.cw2-chip:last-child { border-right: none; }
.cw2-chip:hover { background: #E9F0FB; color: var(--primary); }
.cw2-chip.active { background: var(--primary); border-color: var(--primary); color: #fff; font-weight: 600; }
.cw2-chip.done:not(.active) { color: #2E7D32; }
.cw2-chip-ok { color: #2E7D32; font-weight: 700; margin-right: 1px; }
.cw2-chip.active .cw2-chip-ok { color: #fff; }
.cw2-chip-run { display: inline-flex; align-items: center; color: var(--primary); font-size: 13px; }
.cw2-chip.active .cw2-chip-run { color: #fff; }
.cw2-chip-error { color: var(--danger); font-weight: 800; }
.cw2-chip.active .cw2-chip-error { color: #fff; }
.cw-dot { flex-shrink: 0; width: 7px; height: 7px; border-radius: 50%; margin-left: 1px; }
.cw-dot.d-susp { background: #5E35B1; }
.cw-warn { flex-shrink: 0; display: inline-flex; align-items: center; justify-content: center; color: var(--danger); font-size: 15px; font-weight: 800; line-height: 1; font-family: Arial, sans-serif; }
.cw2-chip.active .cw-warn { color: #fff; }
.cw2-prog { flex-shrink: 0; margin-left: auto; display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-2); white-space: nowrap; }
.cw2-bar { width: 88px; height: 6px; background: var(--border); border-radius: 9999px; overflow: hidden; }
.cw2-bar-fill { height: 100%; background: var(--success); border-radius: 9999px; transition: width .3s; }
.cw2-bar-fill.analyzing { background: var(--primary); }

/* ── 通栏当前诉求 ── */
.cw2-req { display: flex; align-items: center; gap: 12px; font-size: 15px; line-height: 1.6; color: var(--text); font-weight: 500; padding-bottom: 15px; margin-bottom: 20px; border-bottom: 1px solid var(--border); }
.cw2-req-t { flex: 1; min-width: 0; }
.cw-tag-done { font-size: 12px; color: #2E7D32; background: #EAF6EC; padding: 2px 10px; border-radius: 9999px; flex-shrink: 0; }
.cw-tag-todo { font-size: 12px; color: var(--text-3); background: var(--bg); padding: 2px 10px; border-radius: 9999px; flex-shrink: 0; }
.cw-tag-analyzing { display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0; padding: 2px 9px; border: 1px solid #C9D8F8; border-radius: 4px; background: #F3F6FD; color: var(--primary); font-size: 12px; }

/* ── 办件级 AI 研判状态 ── */
.cw-analysis-stage { min-height: 250px; padding: 26px 4px 10px; border-top: 1px solid #E9EDF3; border-bottom: 1px solid #E9EDF3; background: #FBFCFE; }
.cw-analysis-head { display: grid; grid-template-columns: 42px minmax(0, 1fr) auto; align-items: center; gap: 14px; max-width: 880px; margin: 0 auto; padding: 0 22px; }
.cw-analysis-icon { display: inline-flex; align-items: center; justify-content: center; width: 42px; height: 42px; border: 1px solid #C9D8F8; border-radius: 50%; background: #F1F5FD; color: var(--primary); font-size: 20px; }
.cw-analysis-copy { display: flex; flex-direction: column; min-width: 0; gap: 4px; }
.cw-analysis-copy strong { color: var(--text); font-size: 17px; line-height: 1.4; }
.cw-analysis-copy span { color: var(--text-2); font-size: 12.5px; line-height: 1.55; }
.cw-analysis-count { color: var(--text-2); font-size: 12.5px; white-space: nowrap; }
.cw-analysis-progress { max-width: 836px; margin: 18px auto 0; padding: 0 22px; }
.cw-analysis-current { max-width: 836px; margin: 22px auto 0; padding: 18px 22px 20px; border-top: 1px solid var(--border); }
.cw-analysis-current-head { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 12px; }
.cw-analysis-current-head > span:first-child { color: var(--text-3); font-size: 12px; }
.cw-analysis-current-head strong { color: var(--text); font-size: 14px; line-height: 1.5; }
.cw-analysis-badge { padding: 2px 8px; border: 1px solid var(--border); border-radius: 4px; color: var(--text-2); font-size: 11.5px; white-space: nowrap; }
.cw-analysis-badge.is-running { border-color: #C9D8F8; background: #F1F5FD; color: var(--primary); }
.cw-analysis-badge.is-done { border-color: #B9DCC0; background: #F3FAF4; color: #2E7D32; }
.cw-analysis-badge.is-error { border-color: #E7BBB8; background: #FDF4F3; color: var(--danger); }
.cw-analysis-sources { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 14px; }
.cw-analysis-source { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: 7px; min-height: 38px; padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; background: #fff; color: var(--text-3); }
.cw-analysis-source.is-running { border-color: #AFC4F2; background: #F2F6FF; color: var(--primary); }
.cw-analysis-source.is-done { border-color: #B9DCC0; background: #F3FAF4; color: #2E7D32; }
.cw-analysis-source.is-error { border-color: #E7BBB8; background: #FDF4F3; color: var(--danger); }
.cw-analysis-source-icon { display: inline-flex; align-items: center; justify-content: center; }
.cw-analysis-source-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12.5px; }
.cw-analysis-source-state { font-size: 11px; white-space: nowrap; }

/* ── 两栏工作台 ── */
.cw-panel-flat { padding: 0; }
.cw-two { display: grid; grid-template-columns: minmax(320px, 1fr) minmax(360px, 1.15fr); gap: 18px; align-items: start; }
@media (max-width: 960px) { .cw-two { grid-template-columns: 1fr; } }
.cw-col { min-width: 0; }
.cw-col-h { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 15.5px; font-weight: 700; color: var(--text); margin-bottom: 14px; padding: 0 0 9px 11px; position: relative; border-bottom: 1px solid var(--border); }
.cw-col-h::before { content: ''; position: absolute; left: 0; top: 1px; width: 4px; height: 16px; background: var(--primary); border-radius: 2px; }
.cw-col-evi .cw-col-h { color: var(--primary); }
.cw-evi-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }

/* ── 研判结论卡（彩色顶边） ── */
.cw-verdict { border: 1px solid var(--border); border-top: 4px solid var(--text-3); border-radius: var(--r-md); padding: 18px 22px; background: var(--surface); }
.cw-verdict-line { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
.cw-verdict-now { display: flex; align-items: center; flex-wrap: wrap; gap: 11px; width: 100%; min-width: 0; font-size: 23px; font-weight: 700; line-height: 1.2; }
.cw-verdict-dot { width: 12px; height: 12px; border-radius: 50%; flex-shrink: 0; }
.cw-verdict-green { border-top-color: var(--success); background: #F3FAF4; }
.cw-verdict-green .cw-verdict-dot { background: var(--success); }
.cw-verdict-green .cw-verdict-now { color: #1E6B25; }
.cw-verdict-red { border-top-color: var(--danger); background: #FDF4F3; }
.cw-verdict-red .cw-verdict-dot { background: var(--danger); }
.cw-verdict-red .cw-verdict-now { color: #B0201C; }
.cw-verdict-gray { border-top-color: #8A93A0; background: #F6F8FA; }
.cw-verdict-gray .cw-verdict-dot { background: #5B6673; }
.cw-verdict-gray .cw-verdict-now { color: #3B4655; }
.cw-verdict-orange { border-top-color: var(--warning); background: #FDF7EE; }
.cw-verdict-orange .cw-verdict-dot { background: var(--warning); }
.cw-verdict-orange .cw-verdict-now { color: #8A5A00; }
.cw-fix { margin-left: 10px; font-size: 12px; font-weight: 500; color: var(--text); background: #fff; border: 1px solid var(--primary); border-radius: 9999px; cursor: pointer; font-family: inherit; padding: 2px 11px; transition: .15s; }
.cw-fix:hover { background: var(--primary); color: #fff; }
.cw-verdict-ops { display: inline-flex; align-items: center; gap: 8px; margin-left: auto; }
.cw-ops-done { color: #2E7D32; font-size: 12px; font-weight: 600; white-space: nowrap; }
.cw-fix-row { display: flex; align-items: center; gap: 10px; margin-top: 14px; padding-top: 13px; border-top: 1px dashed rgba(0, 0, 0, .12); font-size: 13px; }
.cw-fix-l { color: var(--text-2); flex-shrink: 0; }
.cw-sel { min-width: 210px; }
.cw-assist-target-row { display: grid; grid-template-columns: 70px minmax(0, 1fr) auto; align-items: center; gap: 10px; width: 100%; padding-top: 12px; border-top: 1px dashed rgba(0, 0, 0, .1); color: var(--text-2); font-size: 12.5px; line-height: 1.5; }
.cw-assist-target-label { color: var(--text-3); }
.cw-assist-target-row strong { min-width: 0; color: var(--text); font-size: 13px; overflow-wrap: anywhere; }
.cw-assist-target-row strong.is-empty { color: var(--warning); font-weight: 600; }
.cw-assist-target-row .el-button { margin-left: 0; }
.cw-assist-target-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 10px; white-space: nowrap; }
.cw-assist-history { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 16px; margin-top: 12px; padding: 12px 14px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); background: #F7F9FC; color: var(--text-2); font-size: 12.5px; }
.cw-assist-history-main { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.cw-assist-history-label { flex-shrink: 0; color: var(--text); font-weight: 700; }
.cw-assist-history-status { min-width: 0; line-height: 1.5; overflow-wrap: anywhere; }
.cw-assist-history-targets { display: flex; grid-column: 1; align-items: center; gap: 10px; min-width: 0; }
.cw-assist-history-targets > span { flex-shrink: 0; color: var(--text-3); }
.cw-assist-history-targets strong { min-width: 0; color: var(--text); overflow-wrap: anywhere; }
.cw-assist-history-targets .el-button { flex-shrink: 0; margin-left: 0; }
.cw-assist-history-actions { display: flex; grid-column: 2; grid-row: 1 / span 2; align-items: center; }
.assist-target-select { width: 100%; }
.assist-target-editor-input { width: 100%; }
.assist-target-option-meta { float: right; margin-left: 16px; color: var(--text-3); font-size: 12px; }

/* 内联前置函提示 */
.cw-verdict-pre { display: flex; align-items: center; gap: 12px; width: 100%; justify-content: space-between; font-size: 12.5px; color: var(--text-2); margin-top: 10px; padding-top: 10px; border-top: 1px dashed rgba(0, 0, 0, .08); }
.cw-pre-txt { flex: 1; min-width: 0; line-height: 1.5; }
.cw-pre-act { display: flex; gap: 8px; flex-shrink: 0; }
.cw-pre-lk { font-size: 12px; padding: 3px 12px; border: 1px solid var(--border); border-radius: 9999px; background: #fff; color: var(--text-2); cursor: pointer; font-family: inherit; }
.cw-pre-lk:hover { border-color: var(--primary); color: var(--primary); }
.cw-pre-lk.pri { background: var(--primary); border-color: var(--primary); color: #fff; }

/* ── 右栏证据（分组·折叠·徽章） ── */
.cw-col-evi .cr-hits { border: 1px solid var(--border); border-radius: var(--r-md); overflow: hidden; }
.cr-hits-col .cr-hits-h.static { display: block; padding: 10px 12px; background: #F4F7FE; border-bottom: 1px solid #EEF1F5; font-size: 12.5px; color: var(--text-2); cursor: default; }
.cr-hits-col .cr-hits-h.static b { color: var(--primary-dark); }
.cr-hits-body { padding: 8px 10px; background: #FBFCFE; }
.cr-cat { margin-bottom: 14px; }
.cr-cat:last-child { margin-bottom: 0; }
.cr-cat-h { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; color: var(--text-2); margin-bottom: 2px; padding-bottom: 6px; border-bottom: 1px solid var(--border); cursor: pointer; transition: .15s; user-select: none; }
.cr-cat-h:hover { color: var(--primary); }
.cr-cat-tools { display: inline-flex; align-items: center; gap: 10px; margin-left: auto; }
.cr-cat-tools .el-button { padding: 1px 2px; font-weight: 500; }
.cr-cat-toggle { font-size: 11px; font-weight: 500; color: var(--text-3); }
.cr-cat-h:hover .cr-cat-toggle { color: var(--primary); }
.cr-cat-body { padding-top: 8px; }
.cr-cat-empty { padding: 8px 4px 10px; color: var(--text-3); font-size: 12px; }
.cr-cat-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); flex-shrink: 0; }
.cr-cat-h.c-web .cr-cat-dot { background: #2C63FF; }
.cr-cat-h.c-law .cr-cat-dot { background: #12224C; }
.cr-cat-h.c-share .cr-cat-dot { background: #2E7D32; }
.cr-cat-h.c-his .cr-cat-dot { background: #985E00; }
.cr-cat-h.c-other .cr-cat-dot { background: #8A93A0; }
.cr-cat-n { color: var(--text-3); font-weight: 500; font-size: 11px; margin-left: 2px; }
.cr-hit { padding: 10px 12px; border: 1px solid var(--border); border-left: 3px solid var(--text-3); border-radius: var(--r-base); margin-bottom: 8px; background: #fff; }
.cr-hit:last-child { margin-bottom: 0; }
.cr-hit-c-web { border-left-color: #2C63FF; }
.cr-hit-c-law { border-left-color: #12224C; }
.cr-hit-c-share { border-left-color: #2E7D32; }
.cr-hit-c-his { border-left-color: #985E00; }
.cr-hit-c-other { border-left-color: #8A93A0; }
.cr-hit.on { background: #F1FAF3; border-color: #B7E0C0; }
.cr-hit-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.cr-hit-t { font-size: 13px; color: var(--text); font-weight: 600; line-height: 1.4; }
.cr-hit-scores { display: flex; flex-shrink: 0; align-items: center; justify-content: flex-end; gap: 5px; flex-wrap: wrap; }
.cr-manual { flex-shrink: 0; padding: 1px 7px; border: 1px solid #B9DCC0; border-radius: 3px; background: #EAF6EC; color: #256B2D; font-size: 10.5px; font-weight: 600; line-height: 1.5; }
.cr-ai-reason { margin-top: 7px; color: var(--text-2); font-size: 11.5px; line-height: 1.55; }
.law-nature { display: inline-block; margin-left: 8px; font-size: 10.5px; font-weight: 500; color: #12224C; background: #E7ECF7; border: 1px solid #D3DBEC; padding: 0 7px; border-radius: 9999px; vertical-align: 1px; }
.cr-hit-f { display: flex; align-items: center; gap: 8px; margin-top: 9px; }
.cr-hit-acts { display: flex; align-items: center; gap: 6px; margin-left: auto; }
.cr-lk { padding: 2px 4px; }
.cr-hit-btn { padding: 2px 10px; }
.cr-hit-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; min-height: 200px; padding: 24px 20px; color: var(--text-3); background: #FAFBFD; border: 1px dashed var(--border); border-radius: var(--r-md); }
.cr-empty-ic { font-size: 30px; color: #C2CCDA; margin-bottom: 10px; }
.cr-empty-t { font-size: 13.5px; font-weight: 600; color: var(--text-2); margin-bottom: 6px; }
.cr-empty-d { font-size: 12px; line-height: 1.7; max-width: 320px; margin-bottom: 14px; }
.cr-empty-btn { align-self: center; }
.cr-empty-actions { display: flex; justify-content: center; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
.material-toolbar { margin-bottom: 12px; }
.public-information-toolbar { display: flex; align-items: flex-start; gap: 12px; margin-bottom: 12px; }
.public-information-search-group { display: flex; flex: 1 1 auto; align-items: flex-start; gap: 8px; min-width: 0; }
.public-information-query { display: flex; flex: 1 1 auto; min-width: 0; min-height: 34px; overflow: hidden; border: 1px solid var(--border); border-radius: var(--r-base); background: var(--surface); transition: border-color .15s ease; }
.public-information-query:focus-within { border-color: var(--primary); }
.public-information-tags { display: flex; flex: 1 1 auto; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; padding: 4px 8px; }
.public-information-tag-item { display: inline-flex; max-width: 100%; }
.public-information-tag-item.editing { flex: 1 1 180px; width: min(360px, 100%); min-width: 96px; max-width: 360px; }
.public-information-tag { cursor: text; }
.public-information-tag-edit { box-sizing: border-box; width: 100%; min-width: 0; height: 24px; padding: 0 7px; border: 1px solid var(--primary); border-radius: var(--r-base); outline: 0; background: var(--surface); color: var(--text); font: inherit; font-size: 12px; }
.public-information-tag-input { flex: 1 1 150px; min-width: 120px; height: 24px; padding: 0 2px; border: 0; outline: 0; background: transparent; color: var(--text); font: inherit; font-size: 12px; }
.public-information-tag-input::placeholder { color: var(--text-3); }
.public-information-search-button { flex: none; min-width: 72px; height: 32px; margin-left: 0; }
.public-information-sync-area { display: flex; align-items: center; align-self: flex-start; flex: none; min-height: 32px; padding-left: 12px; border-left: 1px solid var(--border); }
.public-information-sync-button { height: 32px; margin-left: 0; color: var(--text-2); }
.public-information-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.public-information-title a, .public-information-title strong { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.public-information-title strong { color: var(--text); }
.public-information-title a { display: inline-flex; align-items: center; gap: 4px; color: var(--primary); text-decoration: underline; text-decoration-color: #9BB8FF; text-underline-offset: 3px; }
.public-information-title a:hover { color: #1D4ED8; text-decoration-color: currentColor; }
.public-information-title a .el-icon { flex: none; font-size: 12px; }
.public-information-excerpt { display: -webkit-box; margin-top: 5px; overflow: hidden; color: var(--text-2); font-size: 11.5px; line-height: 1.55; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.material-upload { display: grid; grid-template-columns: minmax(260px, .9fr) minmax(280px, 1.1fr); gap: 20px; align-items: start; padding: 8px 2px 4px; }
.material-upload :deep(.el-upload), .material-upload :deep(.el-upload-dragger) { width: 100%; }
.material-upload-icon { margin-bottom: 8px; color: var(--primary); font-size: 30px; }
.material-upload-tip { color: var(--text-3); font-size: 11.5px; line-height: 1.6; }
.material-form { padding-top: 4px; }
.material-tag-list { display: flex; align-items: center; gap: 4px; min-width: 0; overflow: hidden; color: var(--text-3); font-size: 11px; }
.material-tag-list .el-tag { max-width: 72px; overflow: hidden; text-overflow: ellipsis; }
.material-empty { color: var(--text-3); }
.cw-hit-loading { display: flex; flex-direction: column; gap: 10px; font-size: 12.5px; color: var(--primary); padding: 10px 2px; }
.cw-hl-head { display: flex; align-items: center; gap: 8px; }
.cw-hl-srcs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; width: 100%; }
.cw-hl-src { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: 6px; min-height: 34px; padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: #fff; color: var(--text-3); }
.cw-hl-src.cur { border-color: #AFC4F2; background: #F2F6FF; color: var(--primary); }
.cw-hl-src.done { border-color: #B9DCC0; background: #F3FAF4; color: #2E7D32; }
.cw-hl-ic { display: inline-flex; align-items: center; justify-content: center; }
.cw-hl-nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cw-hl-st { font-size: 11px; white-space: nowrap; }
.cw-spin { animation: cw-rot 1s linear infinite; }
@keyframes cw-rot { to { transform: rotate(360deg); } }

/* 实时研判摘要 */
.cw-advise { margin-top: 12px; padding: 10px 12px; background: #EEF4FF; border-radius: var(--r-base); }
.cw-adv-t { font-size: 12.5px; font-weight: 600; color: var(--text); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.cw-adv-conf { color: var(--primary); font-weight: 500; }
.cw-adv-s { font-size: 12px; color: var(--text-2); line-height: 1.6; margin-top: 5px; }
.cw-adv-evidence { margin-top: 5px; font-size: 12px; color: var(--text-2); line-height: 1.6; }
.cw-adv-evidence span { margin-right: 8px; color: #17683A; font-weight: 600; }
.cw-adv-evidence.pending span { color: #9A5A00; }

/* ── 底部操作区 ── */
.cw-actions { display: flex; align-items: center; margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--border); }
.cw-actions-end { justify-content: flex-end; }
.cw-act-r { display: flex; align-items: center; gap: 8px; }
.cw-all-tip { color: var(--text-3); font-size: 12.5px; }
.cw-ro { color: var(--text-3); font-size: 13px; margin-right: auto; }

/* 定稿预览 */
.doc-modal { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 18px; height: 70vh; }
.dm-left, .dm-right { min-width: 0; min-height: 0; overflow-y: auto; }
.dm-left { padding-right: 16px; border-right: 1px solid var(--border); }
.doc-paper { min-height: 480px; padding: 30px 34px; border: 1px solid var(--border); border-radius: 6px; background: #fff; color: #1F2733; font-family: "SimSun", "宋体", serif; }
.doc-title { text-align: center; color: #111; font-family: "SimHei", "黑体", sans-serif; font-size: 20px; font-weight: 700; }
.doc-sub { margin-top: 4px; text-align: center; color: var(--text-2); font-size: 13px; }
.doc-body { margin-top: 24px; white-space: pre-wrap; font-size: 14px; line-height: 2; }
.doc-body.is-editing { min-height: 360px; margin: 20px -12px -12px; padding: 12px; border: 1px solid #B9C8DE; border-radius: 6px; background: #FCFDFE; outline: none; }
.doc-body.is-editing:focus { border-color: var(--primary); box-shadow: 0 0 0 2px rgba(47, 107, 255, .12); }
.doc-body :deep(.letter-number) { margin: -12px 0 20px; text-align: right; color: var(--text); font-size: 14px; }
.doc-body :deep(.letter-recipient) { margin: 0 0 8px; text-indent: 0; }
.doc-body :deep(.letter-intro),
.doc-body :deep(.letter-item-heading),
.doc-body :deep(.letter-paragraph),
.doc-body :deep(.letter-remedy) { margin: 0; text-indent: 2em; }
.doc-body :deep(.letter-signature) { margin-top: 26px; text-align: right; line-height: 1.9; }
.doc-body :deep(.letter-contact) { margin-top: 22px; text-indent: 2em; }
.doc-body :deep(.missing-public-link) { padding: 2px 5px; border: 1px dashed #C58A18; border-radius: 3px; background: #FFF6DD; color: #8A6100; font-family: var(--font-sans); }
.doc-body :deep(a[href]) { color: #1D5FD1; cursor: pointer; overflow-wrap: anywhere; text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 3px; }
.doc-body :deep(a[href]::after) { content: "↗"; display: inline-block; margin-left: 4px; color: #5E7496; font-family: var(--font-sans); font-size: .76em; text-decoration: none; }
.doc-body :deep(a[href]:hover), .doc-body :deep(a[href]:focus-visible) { color: #174BA4; background: #EEF4FF; outline: none; }
.doc-body :deep(a[href]:hover::after), .doc-body :deep(a[href]:focus-visible::after) { color: #174BA4; }
.doc-paper .hl, .doc-paper :deep(.hl) { background: #FBF3E4; padding: 0 3px; }
.manual-link-card { margin-bottom: 12px; padding: 12px; border: 1px solid #E1B95C; border-radius: 6px; background: #FFF9EA; }
.manual-link-head { margin-bottom: 10px; color: #76520C; font-size: 13px; }
.manual-link-row { display: grid; grid-template-columns: 42px minmax(0, 1fr) 32px; gap: 6px; align-items: center; margin-top: 8px; font-size: 12px; color: var(--text-2); }
.manual-link-row .el-button { width: 32px; padding: 0; }
.doc-annex { margin-top: 12px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 6px; background: #F7F9FE; }
.annex-title { margin-bottom: 6px; color: var(--text-2); font-size: 12.5px; }
.annex-row { display: flex; align-items: center; gap: 7px; padding: 5px 0; font-size: 12.5px; }
.annex-row .el-icon { color: var(--primary); }
.risk-bar { margin-bottom: 12px; }
.ki-card { overflow: hidden; border: 1px solid var(--border); border-radius: 6px; }
.ki-head { padding: 9px 12px; border-bottom: 1px solid var(--border); background: #F4F7FE; color: #12224C; font-size: 13px; font-weight: 600; }
.ki-row { display: flex; gap: 8px; padding: 8px 12px; border-bottom: 1px solid #F0F3F8; font-size: 12px; }
.ki-row:last-child { border-bottom: none; }
.ki-k { width: 72px; flex-shrink: 0; color: var(--text-2); }
.ki-v { min-width: 0; flex: 1; word-break: break-word; }
.ki-row-input { align-items: center; }
.ki-number-input { min-width: 0; flex: 1; }
.doc-confirm { margin-top: 12px; padding: 10px 12px; border: 1px dashed #E0C88A; border-radius: 6px; background: #FDF7EA; }
.dc-h { display: flex; align-items: center; gap: 6px; margin-bottom: 9px; color: #8A6100; font-size: 12.5px; font-weight: 600; }
.dc-items { display: flex; flex-direction: column; gap: 9px; }
.dc-item { height: auto; white-space: normal; }
.dc-item :deep(.el-checkbox__label) { white-space: normal; line-height: 1.5; }

@media (max-width: 760px) {
  .cw2-rail { align-items: stretch; flex-direction: column; gap: 8px; }
  .cw2-tab-nav { width: 100%; }
  .cw2-prog { width: 100%; margin-left: 0; justify-content: flex-end; }
  .cw2-req { align-items: flex-start; flex-wrap: wrap; }
  .cw2-req-t { flex-basis: 100%; }
  .cw-analysis-stage { min-height: 220px; padding-top: 20px; }
  .cw-analysis-head { grid-template-columns: 38px minmax(0, 1fr); padding: 0 10px; }
  .cw-analysis-icon { width: 38px; height: 38px; }
  .cw-analysis-count { grid-column: 2; }
  .cw-analysis-progress { padding: 0 10px; }
  .cw-analysis-current { padding: 16px 10px 18px; }
  .cw-analysis-current-head { grid-template-columns: 1fr auto; }
  .cw-analysis-current-head > span:first-child { grid-column: 1 / -1; }
  .cw-analysis-sources { grid-template-columns: 1fr; }
  .cw-verdict { padding: 16px; }
  .cw-verdict-now { align-items: flex-start; font-size: 18px; }
  .cw-verdict-ops { width: 100%; margin-left: 0; }
  .cw-fix { margin-left: 0; }
  .cw-fix-row { align-items: stretch; flex-wrap: wrap; }
  .cw-sel { flex: 1 1 210px; min-width: 0; }
  .cw-assist-target-row { grid-template-columns: 70px minmax(0, 1fr); align-items: start; }
  .cw-assist-target-actions { grid-column: 2; justify-self: start; flex-wrap: wrap; }
  .cw-assist-history { grid-template-columns: 1fr; }
  .cw-assist-history-main, .cw-assist-history-targets { align-items: flex-start; flex-wrap: wrap; }
  .cw-assist-history-actions { grid-column: 1; grid-row: auto; }
  .cw-verdict-pre { align-items: flex-start; flex-direction: column; }
  .cw-pre-act { flex-wrap: wrap; }
  .cr-hit-f { align-items: flex-start; flex-direction: column; }
  .cr-hit-acts { width: 100%; margin-left: 0; flex-wrap: wrap; }
  .cw-evi-actions { width: 100%; justify-content: flex-start; }
  .public-information-toolbar { flex-direction: column; gap: 10px; }
  .public-information-search-group, .public-information-query { width: 100%; }
  .public-information-sync-area { align-self: stretch; justify-content: flex-end; padding-top: 10px; padding-left: 0; border-top: 1px solid var(--border); border-left: 0; }
  .public-information-sync-button { height: 32px; }
  .material-upload { grid-template-columns: 1fr; }
  .cw-actions-end, .cw-act-r { align-items: stretch; flex-direction: column; width: 100%; }
  .cw-act-r .el-button { margin-left: 0; }
  .cw-hl-srcs { grid-template-columns: 1fr; }
  .doc-modal { display: block; max-height: 72vh; overflow-y: auto; }
  .dm-left, .dm-right { overflow: visible; }
  .dm-left { padding-right: 0; border-right: none; }
  .dm-right { margin-top: 18px; }
  .doc-paper { min-height: 0; padding: 22px 18px; }
}

/* 检索依据详情弹窗 */
.hd-title { font-size: 15px; font-weight: 600; color: var(--text); line-height: 1.5; }
.hd-meta { font-size: 12px; color: var(--text-3); margin: 8px 0 12px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }
.hd-body { font-size: 13.5px; color: var(--text); line-height: 1.9; white-space: pre-wrap; }
.hd-link { display: inline-block; margin-top: 14px; font-size: 12.5px; color: var(--primary); text-decoration: none; }
.hd-link:hover { text-decoration: underline; }
.hd-original { margin-top: 18px; border-top: 1px solid var(--border); }
.hd-original-head { display: flex; align-items: center; justify-content: space-between; min-height: 42px; color: var(--text); font-size: 13px; font-weight: 600; }
.hd-preview { min-height: 180px; max-height: 58vh; overflow: auto; border: 1px solid var(--border); background: #F7F9FC; }
.hd-pdf { display: block; width: 100%; height: 58vh; border: 0; background: #fff; }
.hd-image { display: block; max-width: 100%; height: auto; margin: 0 auto; }
.hd-doc { min-height: 180px; padding: 22px 28px; background: #fff; color: var(--text); font-size: 14px; line-height: 1.8; }
.hd-doc :deep(img) { max-width: 100%; height: auto; }
.hd-doc :deep(table) { width: 100%; border-collapse: collapse; }
.hd-doc :deep(td), .hd-doc :deep(th) { padding: 6px 8px; border: 1px solid var(--border); }
.hd-text { min-height: 180px; margin: 0; padding: 18px 20px; background: #fff; color: var(--text); white-space: pre-wrap; word-break: break-word; font-family: inherit; line-height: 1.75; }
.hd-fallback { margin-top: 7px; color: var(--text-3); font-size: 12px; }

/* 前置函纸样 */
.pl-paper { border: 1px solid #D8DEE8; border-radius: 4px; padding: 26px 30px; background: #FCFBF6; font-family: "SimSun", "宋体", serif; color: #1F2733; }
.pl-title { text-align: center; font-family: "SimHei", "黑体", sans-serif; font-size: 18px; font-weight: 700; line-height: 1.5; margin-bottom: 14px; }
.pl-no { text-align: center; font-size: 13px; color: #555; margin-bottom: 18px; }
.pl-body { font-size: 14px; line-height: 2; }
.pl-sign { text-align: right; font-size: 14px; margin-top: 22px; }

/* 登记回执 */
.rr-tip { font-size: 12px; color: var(--text-3); background: var(--bg); padding: 8px 10px; border-radius: var(--r-base); margin-bottom: 14px; line-height: 1.6; }
.rr-field { margin-bottom: 14px; }
.rr-field label { display: block; font-size: 13px; color: var(--text-2); margin-bottom: 6px; }
</style>
