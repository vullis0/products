<script setup>
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { TYPE_OPTS } from '../../mock/cases.js'
import { getCase, startCaseAnalysis, generateDoc, finishCase, interimDoc, getSettings, saveResponseDocumentDraft, downloadDocument, downloadPackage, downloadAttachment } from '../../api/index.js'
import CompositeWorkbench from '../../components/CompositeWorkbench.vue'
import ApplicantOriginal from '../../components/ApplicantOriginal.vue'
import ScrollableTextPreview from '../../components/ScrollableTextPreview.vue'
import AssistLetterDialog from '../../components/AssistLetterDialog.vue'
import ThirdPartyLetterDialog from '../../components/ThirdPartyLetterDialog.vue'
import ResponseDocumentDialog from '../../components/ResponseDocumentDialog.vue'
import { useAuthStore } from '../../stores/auth.js'
import { decorateDocumentPreviewLink, openDocumentPreviewLink } from '../../utils/documentLinks.js'
import { humanizeDecisionText } from '../../utils/decisionText.js'
import { confirmReplyDownload } from '../../utils/replyDownload.js'

const auth = useAuthStore()
// 办理权限网关（G0d）：办件列表功能级需『办理』才显示认领/生成/办结等写操作；
// 查看-only 角色（如综合岗对办件=查看）只读，与后端 require_perm('list','办理') 同口径。
const canHandle = computed(() => auth.can('list', '办理'))

const route = useRoute()
const router = useRouter()

// 当前办件 + 研判结论（详情页只需当前件，故用单个 resultRef，不再按 id 缓存）
const cur = ref(null)
const detailLoading = ref(false)
const resultRef = ref(null)
const detailAiSteps = ref([])
const detailAiRunning = ref(false)
const detailAiShow = ref(false)
const adopted = ref([])
const defaultAdoptedSynced = ref(false)
const latestId = ref('')   // 竞态守卫：切件后丢弃旧响应
const viewer = ref(null)   // 查看申请原件弹窗 ref
const assistLetterVisible = ref(false)
const thirdPartyLetterVisible = ref(false)
const responseDocumentVisible = ref(false)

const curResult = computed(() => resultRef.value)
const curDone = computed(() => cur.value && cur.value.status === '已办结')
const canEditAssistLetters = computed(() => (
  auth.can('list.todo', '办理') || auth.can('list.suspend', '办理')
))
const assistLetterTargets = computed(() => (
  (cur.value?.assistLetters || [])
    .map((letter) => letter.target_name)
    .filter(Boolean)
    .join('、')
))
const analysisActive = computed(() => ['pending', 'running'].includes(cur.value?.aiState))
const analysisProgress = computed(() => {
  const remote = cur.value?.ai_progress || cur.value?.aiProgress || {}
  const rows = Array.isArray(cur.value?.items) ? cur.value.items : []
  const fallbackDone = rows.filter((item) => item.retrieval_state === 'done').length
  const fallbackError = rows.filter((item) => item.retrieval_state === 'error').length
  const total = Number(remote.total ?? rows.length ?? 0)
  const done = Number(remote.done ?? fallbackDone)
  const error = Number(remote.error ?? fallbackError)
  const completed = Math.min(total, Number(remote.completed ?? (done + error)))
  return {
    total,
    done,
    error,
    completed,
    percent: total > 0 ? Math.round(completed / total * 100) : 0,
  }
})
const analysisStatus = computed(() => {
  const state = cur.value?.aiState || (cur.value?.aiDone ? 'done' : '')
  const progress = analysisProgress.value
  const progressText = progress.total ? `已完成 ${progress.completed}/${progress.total} 项` : ''
  return {
    pending: { text: '待执行', type: 'info', detail: [progressText, '已进入后台队列，系统将自动开始研判'].filter(Boolean).join('；') },
    running: { text: 'AI研判中', type: 'warning', detail: [progressText, '正在逐项检索依据并生成研判建议'].filter(Boolean).join('；') },
    done: { text: '研判完成', type: 'success', detail: [progress.total ? `已完成 ${progress.done}/${progress.total} 项` : '', '本次研判结果已保存，可按需要重新研判'].filter(Boolean).join('；') },
    error: { text: '研判失败', type: 'danger', detail: cur.value?.aiError || '本次研判未完成，请重新发起' },
  }[state] || { text: '未研判', type: 'info', detail: '收件后系统会自动开始 AI 研判' }
})
const analysisActionText = computed(() => {
  if (analysisActive.value) return 'AI研判中'
  return cur.value?.aiDone || ['done', 'error'].includes(cur.value?.aiState) ? '重新研判' : '开始AI研判'
})

// 按路由 :id 独立取数（替代原列表抽屉的 openCase）
async function load(id, { silent = false } = {}) {
  latestId.value = id
  if (!silent) {
    detailLoading.value = true
    adopted.value = []
    detailAiSteps.value = []
    detailAiRunning.value = false
    detailAiShow.value = false
    resultRef.value = null
    defaultAdoptedSynced.value = false
    cur.value = null
  }
  try {
    const full = await getCase(id)
    if (latestId.value !== id) return          // 已切走，丢弃旧响应
    cur.value = full
    // 后端持久化的研判结论直接复用 → 从列表「答复建议」跳入可直接展示结果面板
    resultRef.value = full.adviseResult || null
    syncTemplateAdopted(resultRef.value)
    detailAiRunning.value = ['pending', 'running'].includes(full.aiState)
    if (detailAiRunning.value) detailAiSteps.value = [...AI_STEPS]
    detailAiShow.value = full.aiState === 'done' && full.status !== '已办结' && !!resultRef.value
  } catch (e) {
    if (!silent) {
      ElMessage.error('加载办件详情失败：' + e.message)
      router.replace('/list')
    }
  } finally {
    if (!silent && latestId.value === id) detailLoading.value = false
  }
}
function refreshCurrent() {
  if (cur.value?.id) return load(cur.value.id, { silent: true })
}
onMounted(() => load(route.params.id))
watch(() => route.params.id, (id) => { if (id) load(id) })

// 人工研判确认开关
const manualReview = ref(true)
async function loadReviewFlag() {
  try {
    const s = await getSettings()
    manualReview.value = !!s.manual_review
  } catch { /* 读不到按默认处理，不阻断办理 */ }
}
onMounted(loadReviewFlag)

function goBack() { router.push('/list') }

// ============ 办件级 AI 研判（后台任务 + 状态轮询） ============
const AI_STEPS = [
  '核对申请明细与检索标签',
  '检索公开网站库与资料共享库',
  '匹配法律法规并生成逐项建议',
]
async function runDetailAI() {
  if (!cur.value || analysisActive.value) return
  const previousState = cur.value.aiState
  detailAiRunning.value = true
  detailAiShow.value = false
  detailAiSteps.value = [...AI_STEPS]
  const target = cur.value.id
  cur.value.aiState = 'pending'
  cur.value.aiDone = false
  try {
    const started = await startCaseAnalysis(target)
    if (latestId.value !== target) return
    cur.value.aiRunNo = started.run_no || cur.value.aiRunNo
    ElMessage.success('AI 研判已启动，可继续处理其他内容')
  } catch (e) {
    if (cur.value?.id === target) cur.value.aiState = previousState
    ElMessage.error('启动 AI 研判失败：' + e.message)
    detailAiRunning.value = false
    refreshCurrent()
    return
  }
}

let analysisPoll = null
function syncAnalysisPoll() {
  if (analysisActive.value && !analysisPoll) {
    analysisPoll = setInterval(refreshCurrent, 3000)
  } else if (!analysisActive.value && analysisPoll) {
    clearInterval(analysisPoll)
    analysisPoll = null
  }
}
watch(() => [cur.value?.id, cur.value?.aiState], syncAnalysisPoll)
onUnmounted(() => { if (analysisPoll) clearInterval(analysisPoll) })

function resultHit(src, idx) {
  const group = (curResult.value?.groups || []).find((item) => item.src === src)
  return group?.items?.[idx] || null
}
function hitFromLabel(hit) {
  return hit?.from === '官方模板固定依据' ? '条例全文' : (hit?.from || '')
}
function syncTemplateAdopted(result) {
  if (!result || defaultAdoptedSynced.value) return
  const required = new Set(result.defaultAdopted || [])
  for (const group of result.groups || []) {
    for (const [idx, item] of (group.items || []).entries()) {
      if (item.template_required || required.has(`${group.src}|${item.t}`)) {
        const key = `${group.src}|${idx}`
        if (!adopted.value.includes(key)) adopted.value.push(key)
      }
    }
  }
  defaultAdoptedSynced.value = true
}
function toggleAdopt(src, idx) {
  const key = src + '|' + idx
  const i = adopted.value.indexOf(key)
  if (i >= 0) adopted.value.splice(i, 1)
  else adopted.value.push(key)
}
function isAdopted(src, idx) {
  return adopted.value.includes(src + '|' + idx)
}
// 把勾选的采纳项(src|idx)还原成实际依据 [{src,title,url}]，传给文书生成/办结落库
function collectAdopted() {
  const R = curResult.value
  if (!R || !R.groups) return []
  const out = []
  for (const key of adopted.value) {
    const sep = key.lastIndexOf('|')
    const src = key.slice(0, sep)
    const idx = Number(key.slice(sep + 1))
    const g = R.groups.find((x) => x.src === src)
    const it = g && g.items[idx]
    if (it) out.push({ src, title: it.t, url: it.url || '', kb_id: it.kb_id || null })
  }
  return out
}

// ============ 答复建议弹窗 ============
const adviceVisible = ref(false)
const adviceLoading = ref(false)
const selectedType = ref('')

async function showAdvice() {
  if (!cur.value) return
  const cached = resultRef.value
  if (cached) {
    adviceVisible.value = true
    adviceLoading.value = false
    selectedType.value = cached.doc + '|' + (cached.openType || '')
    return
  }
  if (analysisActive.value) {
    ElMessage.info('AI 研判正在进行中，完成后即可生成文书')
    return
  }
  await runDetailAI()
}

const adviceMeta = computed(() => {
  const R = resultRef.value
  if (!R) return null
  const groups = Array.isArray(R.groups) ? R.groups : []
  const top = Math.max(0, ...groups.flatMap((g) => (g.items || []).map((i) => i.rel)))
  let conf = top >= 90 ? '高' : top >= 80 ? '中' : '低'
  let m
  if (R.doc === '公开类答复函') {
    const ot = R.openType || '已主动公开'
    m =
      ot === '已主动公开'
        ? { kind: '可以公开 · 已主动公开', qx: '已主动公开（《条例》第36条一项）', deliver: '政府网站已公开 → 答复告知获取链接，无需附件' }
        : { kind: '可以公开 · 予以公开', qx: '予以公开（《条例》第36条二项）', deliver: '政府网站未公开、仅共享库检索到 → 答复随函附送材料附件' }
  } else {
    const template = R.templateVerdict || {}
    const aiCondition = template.name
      ? `${template.name}${template.law ? `（${template.law}）` : ''}`
      : (R.qingxing || '由后台 AI 判定具体情形')
    const map = {
      不予受理告知书: { kind: '疑似不予受理', qx: '信访/举报/咨询/重复申请（《条例》第39条等）', deliver: '系统自动拟稿，发文前须经办人确认' },
      非公开类答复函: { kind: '不予公开', qx: aiCondition, deliver: '仅出具不予公开答复，不附材料' },
      无法提供答复函: { kind: '无法提供', qx: aiCondition, deliver: '告知无法提供，不附材料' },
      第三方征求意见: { kind: '涉第三方', qx: '需书面征求第三方意见（《条例》第32条）', deliver: '先征求第三方意见，暂不出答复' },
      补正通知: { kind: '需补正', qx: '形式审查：申请描述不明确', deliver: '告知一次性补正事项' },
    }
    m = map[R.doc] || map['补正通知']
  }
  if (R.doc === '非公开类答复函' && conf === '高') conf = '中'
  const defaultVal = R.doc + '|' + (R.openType || '')
  return {
    ...m,
    conf,
    suggest: humanizeDecisionText(R.suggest, R),
    defaultVal,
    factSignals: R.factSignals || [],
  }
})
const adviceEdited = computed(() => adviceMeta.value && selectedType.value !== adviceMeta.value.defaultVal)

function adviceToDoc() {
  const [doc, ot] = selectedType.value.split('|')
  adviceVisible.value = false
  openDoc(doc, ot)
}

// ============ 文书生成弹窗 ============
const docVisible = ref(false)
const docType = ref('')
const docOpenType = ref('')
const docData = ref(null)
const docBody = ref(null)
const confirmChecks = ref([])

const CONFIRM_BASE = ['申请人信息与收件一致', '情形认定与法条一致', '答复口径妥当']
const isReply = computed(() => docType.value.includes('答复函'))
const docLink = computed(() => (docData.value && docData.value.link) || '')
// 本机构未登记文号：文书用了回退通用文号，须提示 + 增加一项确认（引导联系管理员新建 / 确认用通用文号）
const wenhaoUnbound = computed(() => docData.value && docData.value.wenhao_bound === false)
const CONFIRM_ITEMS = computed(() => {
  const items = [...CONFIRM_BASE]
  if (docLink.value) items.push('链接真实性')
  if (wenhaoUnbound.value) items.push('文号确认（本机构未登记，已联系管理员新建或确认使用通用文号）')
  return items
})
const confirmGate = computed(() => confirmChecks.value.length === CONFIRM_ITEMS.value.length)

function onLegacyDocumentInput(event) {
  docData.value.body = event.currentTarget.innerHTML
  const number = event.currentTarget.querySelector('.letter-number')?.textContent?.trim()
  if (number !== undefined) docData.value.no = number
}

function onLegacyDocumentNumberInput(value) {
  if (!docData.value) return
  if (docBody.value) docData.value.body = docBody.value.innerHTML
  const wrapper = document.createElement('div')
  wrapper.innerHTML = docData.value.body || ''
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
  docData.value.body = wrapper.innerHTML
  nextTick(() => {
    if (docBody.value) docBody.value.innerHTML = docData.value.body
  })
}

// 过程性文书（非答复函）：出具后走 interim-doc 留痕，不办结
const INTERIM_DOCS = ['补正通知', '第三方征求意见', '不予受理告知书', '延期答复通知']
const docLoading = ref(false)
const docFinishing = ref(false)

async function openDoc(type, openType, qingxingCode = '') {
  if (!cur.value) return
  docType.value = type
  docOpenType.value = openType || ''
  docData.value = null
  confirmChecks.value = []
  docVisible.value = true
  docLoading.value = true
  const target = cur.value.id
  const qingxing = qingxingCode ? [qingxingCode] : (curResult.value?.qingxingCodes || [])
  try {
    const data = await generateDoc({ case_id: target, doc_type: type, open_type: openType || '', qingxing, adopted: collectAdopted() })
    if (docVisible.value && cur.value && cur.value.id === target && docType.value === type) {
      docData.value = data
    }
  } catch (e) {
    ElMessage.error('生成文书失败：' + e.message)
    docVisible.value = false
  } finally {
    docLoading.value = false
  }
}

async function saveDraft() {
  if (!isReply.value || !cur.value || docFinishing.value) return
  docFinishing.value = true
  try {
    if (docBody.value) docData.value.body = docBody.value.innerHTML
    await saveResponseDocumentDraft(cur.value.id, {
      doc_type: docType.value,
      open_type: docOpenType.value,
      attach: docData.value?.attach || [],
      body: docData.value?.body || '',
      adopted: docData.value?.adopted || collectAdopted(),
    })
    ElMessage.success('答复函草稿已保存')
    await refreshCurrent()
  } catch (e) {
    ElMessage.error('保存草稿失败：' + (e.message || '请重试'))
  } finally {
    docFinishing.value = false
  }
}
function exportWord() { ElMessage.success('已导出 Word 文书') }
const finalDownloadLoading = ref(false)
const packageDownloadLoading = ref(false)
const attachmentDownloadLoading = ref(null)
async function downloadFinalDocument() {
  if (!cur.value?.id || finalDownloadLoading.value) return
  if (!(await confirmReplyDownload())) return
  finalDownloadLoading.value = true
  try {
    await downloadDocument(cur.value.id)
    ElMessage.success('答复函已下载')
  } catch (e) {
    ElMessage.error('下载失败：' + (e.message || '请重试'))
  } finally {
    finalDownloadLoading.value = false
  }
}
async function downloadAll() {
  if (!cur.value?.id || packageDownloadLoading.value) return
  if (!(await confirmReplyDownload())) return
  packageDownloadLoading.value = true
  try {
    await downloadPackage(cur.value.id)
    ElMessage.success('办结材料已打包下载')
  } catch (e) {
    ElMessage.error('打包下载失败：' + (e.message || '请重试'))
  } finally {
    packageDownloadLoading.value = false
  }
}
async function downloadSingleAttachment(index, name) {
  if (!cur.value?.id || attachmentDownloadLoading.value !== null) return
  if (!(await confirmReplyDownload())) return
  attachmentDownloadLoading.value = index
  try {
    await downloadAttachment(cur.value.id, index + 1, name)
    ElMessage.success('随函附件已下载')
  } catch (e) {
    ElMessage.error('附件下载失败：' + (e.message || '请重试'))
  } finally {
    attachmentDownloadLoading.value = null
  }
}

// 答复函确认办结：落库 → 返回列表（列表重新挂载自动刷新）
async function confirmFinish() {
  if (!confirmGate.value || !cur.value || docFinishing.value) return
  docFinishing.value = true
  const id = cur.value.id
  try {
    await finishCase(id, {
      doc_type: docType.value,
      open_type: docOpenType.value,
      attach: docData.value?.attach || [],
      body: docData.value?.body || '',
      adopted: docData.value?.adopted || collectAdopted(),
    })
    ElMessage.success(`${id} 已确认答复并办结归档`)
    docVisible.value = false
    router.push('/list')
  } catch (e) {
    ElMessage.error('确认办结失败：' + e.message)
  } finally {
    docFinishing.value = false
  }
}

// 过程性文书：留痕不办结，留在详情
async function saveInterim() {
  if (!cur.value || docFinishing.value) return
  docFinishing.value = true
  const id = cur.value.id
  try {
    await interimDoc(id, { doc_type: docType.value, body: docData.value?.body || '' })
    ElMessage.success(`《${docData.value?.title || docType.value}》已留痕（不办结）`)
    docVisible.value = false
    if (cur.value && cur.value.id === id) cur.value.doc = docType.value
  } catch (e) {
    ElMessage.error('文书留痕失败：' + e.message)
  } finally {
    docFinishing.value = false
  }
}
</script>

<template>
  <div class="page" v-loading="detailLoading">
    <!-- 返回条 + 编号 + 状态 -->
    <div class="back-bar">
      <el-button text class="back-btn" @click="goBack"><el-icon><ArrowLeft /></el-icon> 返回列表</el-button>
      <template v-if="cur">
        <!-- 受理编号：收件登记即生成的唯一流水号，全程可见（区别于发文文号——文号办结出函才有） -->
        <span class="bb-id">受理编号 {{ cur.id }}</span>
        <!-- 去认领态：待认领不作为状态展示（去办理即进入办理） -->
        <el-tag v-if="cur.status && cur.status !== '待认领'" size="small" effect="plain" :type="curDone ? 'success' : 'primary'">{{ cur.status }}</el-tag>
        <div class="spacer"></div>
        <el-button v-if="cur.hasResponseDocument" size="small" type="primary" plain @click="responseDocumentVisible = true">
          <el-icon><Document /></el-icon> 查看答复函
        </el-button>
      </template>
    </div>

    <section v-if="cur" class="analysis-bar" :class="`is-${cur.aiState || (cur.aiDone ? 'done' : 'idle')}`">
      <div class="analysis-icon"><el-icon><MagicStick /></el-icon></div>
      <div class="analysis-copy">
        <div class="analysis-title">
          <span>AI研判</span>
          <el-tag :type="analysisStatus.type" effect="plain" size="small">{{ analysisStatus.text }}</el-tag>
          <span v-if="cur.aiRunNo" class="analysis-run">第 {{ cur.aiRunNo }} 次</span>
        </div>
        <div class="analysis-detail">{{ analysisStatus.detail }}</div>
        <div v-if="analysisActive && analysisProgress.total" class="analysis-progress">
          <el-progress :percentage="analysisProgress.percent" :show-text="false" :stroke-width="5" />
          <span>{{ analysisProgress.completed }}/{{ analysisProgress.total }}</span>
        </div>
      </div>
      <el-button
        v-if="canHandle && !curDone"
        type="primary"
        plain
        :loading="analysisActive"
        :disabled="analysisActive"
        @click="runDetailAI"
      >
        <el-icon v-if="!analysisActive">
          <Refresh v-if="cur.aiDone || ['done', 'error'].includes(cur.aiState)" />
          <MagicStick v-else />
        </el-icon>
        {{ analysisActionText }}
      </el-button>
    </section>

    <section v-if="cur && cur.assistLetterCount" class="assist-letter-strip">
      <div class="assist-letter-strip-icon"><el-icon><Document /></el-icon></div>
      <div class="assist-letter-strip-copy">
        <strong>协助查询函 {{ cur.assistLetterCount }} 份</strong>
        <span>{{ assistLetterTargets || '已生成协助查询函' }}</span>
      </div>
      <el-button type="primary" plain @click="assistLetterVisible = true">
        {{ canEditAssistLetters ? '查看并修改' : '查看函件' }}
      </el-button>
    </section>

    <section v-if="cur && cur.hasThirdPartyLetter" class="assist-letter-strip">
      <div class="assist-letter-strip-icon"><el-icon><Document /></el-icon></div>
      <div class="assist-letter-strip-copy">
        <strong>征求第三方意见函</strong>
        <span>{{ cur.thirdPartyLetter?.recipient_name || '已生成函件' }}</span>
      </div>
      <el-button type="primary" plain @click="thirdPartyLetterVisible = true">
        {{ canEditAssistLetters ? '查看并修改' : '查看函件' }}
      </el-button>
    </section>

    <template v-if="cur">
      <!-- ===== 已办结：单栏 ===== -->
      <div v-if="curDone" class="detail-single">
        <el-card shadow="never" class="sub-card">
          <div class="card-h"><h3>申请人信息</h3></div>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="申请人/单位">{{ cur.applicant }}（{{ cur.type }}）</el-descriptions-item>
            <el-descriptions-item label="身份证号">{{ cur.idcard }}</el-descriptions-item>
            <el-descriptions-item label="联系电话">{{ cur.phoneFull || cur.phone }}</el-descriptions-item>
            <el-descriptions-item label="申请渠道">{{ cur.channel }}</el-descriptions-item>
            <el-descriptions-item label="指定答复方式">{{ cur.replyWay }}</el-descriptions-item>
            <el-descriptions-item label="申请获取方式">{{ cur.getWay }}</el-descriptions-item>
            <el-descriptions-item label="收到日期">{{ cur.date }}</el-descriptions-item>
            <el-descriptions-item label="答复截止">{{ cur.due }}</el-descriptions-item>
          </el-descriptions>
          <div class="field-lb">申请内容</div>
          <ScrollableTextPreview class="content-box" label="申请内容" :text="cur.content" />
          <div class="field-lb">用途描述</div>
          <ScrollableTextPreview class="content-box" label="用途描述" :text="cur.purpose" />
        </el-card>

        <el-card shadow="never" class="sub-card">
          <div class="card-h">
            <h3>办结结果</h3>
            <div class="spacer"></div>
            <el-button size="small" type="primary" plain :loading="packageDownloadLoading" @click="downloadAll">
              <el-icon><Files /></el-icon> 打包下载
            </el-button>
          </div>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="答复文书">{{ cur.doc === '部分公开答复函' ? '答复函' : (cur.doc && cur.doc !== '—' ? cur.doc : '答复函') }}<span v-if="cur.openType" class="muted"> · {{ cur.openType }}</span></el-descriptions-item>
            <el-descriptions-item label="办结状态"><span class="ok-text">已办结</span></el-descriptions-item>
            <el-descriptions-item label="归档留痕">模板 / 情形 / 采纳依据 / 定稿人 / 时间 已归档，可倒查</el-descriptions-item>
          </el-descriptions>
          <div class="field-lb">答复文书（正式定稿）</div>
          <div class="file-row">
            <el-icon><Document /></el-icon>
            <span>答复函.docx</span>
            <el-button size="small" plain :loading="finalDownloadLoading" @click="downloadFinalDocument">
              <el-icon><Download /></el-icon> 下载
            </el-button>
          </div>
          <template v-if="cur.attach && cur.attach.length">
            <div class="field-lb">随函附件（共 {{ cur.attach.length }} 项，随答复送达）</div>
            <div v-for="(a, index) in cur.attach" :key="`${index}-${a}`" class="file-row">
              <el-icon><Paperclip /></el-icon>
              <span>{{ a }}</span>
              <el-button
                size="small"
                plain
                :loading="attachmentDownloadLoading === index"
                :disabled="attachmentDownloadLoading !== null && attachmentDownloadLoading !== index"
                @click="downloadSingleAttachment(index, a)"
              >
                <el-icon><Download /></el-icon> 下载
              </el-button>
            </div>
          </template>
        </el-card>
      </div>

      <!-- ===== 单项、多项统一：申请信息 → 逐项研判办理台 ===== -->
      <div v-else-if="cur.itemized" class="detail-single v2-workflow">
        <div class="application-overview">
          <el-card shadow="never" class="sub-card application-info-card">
            <div class="card-h"><h3>申请信息</h3></div>
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="申请人/单位">{{ cur.applicant }}（{{ cur.type }}）</el-descriptions-item>
              <el-descriptions-item label="身份证号">{{ cur.idcard }}</el-descriptions-item>
              <el-descriptions-item label="联系电话">{{ cur.phoneFull || cur.phone }}</el-descriptions-item>
              <el-descriptions-item label="申请渠道">{{ cur.channel }}</el-descriptions-item>
              <el-descriptions-item label="收到日期">{{ cur.date }}</el-descriptions-item>
              <el-descriptions-item label="答复截止">{{ cur.due }}</el-descriptions-item>
            </el-descriptions>
            <div class="field-lb">申请内容</div>
            <ScrollableTextPreview class="content-box" label="申请内容" :text="cur.content" />
            <div class="field-lb">用途描述</div>
            <ScrollableTextPreview class="content-box" label="用途描述" :text="cur.purpose" />
          </el-card>
          <ApplicantOriginal inline :case-data="cur" class="application-original" />
        </div>

        <el-card v-if="cur.items?.length" shadow="never" class="sub-card v2-work-card judgment-work-card">
          <div class="card-h judgment-card-head"><h3>逐项研判办理台</h3></div>
          <CompositeWorkbench
            :case-data="cur"
            :manual-review="manualReview"
            :can-handle="canHandle"
            @reload="refreshCurrent"
          />
        </el-card>
      </div>

      <!-- ===== 未办结：两栏办理台 ===== -->
      <div v-else class="detail-grid">
        <!-- 左：申请人信息 + AI 建议文书 -->
        <div class="detail-left">
          <el-card shadow="never" class="sub-card">
            <div class="card-h"><h3>申请人信息</h3>
              <div class="spacer"></div>
              <el-button text type="primary" size="small" @click="viewer?.open(cur)">查看申请原件</el-button>
            </div>
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="申请人/单位">{{ cur.applicant }}（{{ cur.type }}）</el-descriptions-item>
              <el-descriptions-item label="身份证号">{{ cur.idcard }}</el-descriptions-item>
              <el-descriptions-item label="联系电话">{{ cur.phoneFull || cur.phone }}</el-descriptions-item>
              <el-descriptions-item label="申请渠道">{{ cur.channel }}</el-descriptions-item>
              <el-descriptions-item label="指定答复方式">{{ cur.replyWay }}</el-descriptions-item>
              <el-descriptions-item label="申请获取方式">{{ cur.getWay }}</el-descriptions-item>
              <el-descriptions-item label="收到日期">{{ cur.date }}</el-descriptions-item>
              <el-descriptions-item label="答复截止">{{ cur.due }}</el-descriptions-item>
            </el-descriptions>
            <div class="field-lb">申请内容</div>
            <ScrollableTextPreview class="content-box" label="申请内容" :text="cur.content" />
            <div class="field-lb">用途描述</div>
            <ScrollableTextPreview class="content-box" label="用途描述" :text="cur.purpose" />
          </el-card>

          <el-card v-if="detailAiShow && curResult" shadow="never" class="sub-card">
            <div class="card-h"><h3>AI 建议文书</h3></div>
            <div class="doc-actions">
              <template v-if="!canHandle">
                <span class="da-lbl da-readonly">只读：当前角色对办件工作台为「查看」权限，不可办理</span>
              </template>
              <template v-else>
                <span class="da-lbl">AI 建议生成：</span>
                <el-button type="primary" size="small" @click="showAdvice">生成《{{ curResult.doc }}》</el-button>
              </template>
            </div>
          </el-card>
        </div>

        <!-- 右：泰小助常驻检索面板（sticky） -->
        <div class="detail-right">
          <el-card shadow="never" class="sub-card ai-card ai-panel">
            <div class="ai-head">
              <div class="ai-av">AI</div>
              <b>泰小助 · 跨来源检索</b>
              <span class="ai-online"><i></i>在线</span>
            </div>
            <div class="ai-body">
              <div v-if="!detailAiRunning && !detailAiShow" class="ai-empty">
                <div class="ai-empty-srcs">
                  <span class="ai-src-chip">公开网站库</span>
                  <span class="ai-src-chip">资料共享库</span>
                  <span class="ai-src-chip">法律法规库</span>
                </div>
                <div class="ai-empty-title">{{ analysisStatus.text }}</div>
                <div class="ai-empty-detail">{{ analysisStatus.detail }}</div>
              </div>
              <div v-else-if="detailAiRunning" class="ai-loading">
                <div v-for="(s, i) in detailAiSteps" :key="i" class="ai-step">· {{ s }}</div>
              </div>
              <div v-else-if="detailAiShow && curResult">
                <div v-for="g in (curResult.groups || [])" :key="g.src" class="src-group">
                  <div class="src-title"><i class="dot"></i>{{ g.src }}（{{ g.items.length }}）</div>
                  <div class="src-item" v-for="(it, idx) in g.items" :key="g.src + '|' + idx" :class="{ adopted: isAdopted(g.src, idx) }">
                    <div class="si-t">
                      <a v-if="it.url" :href="it.url" target="_blank" rel="noopener noreferrer" class="si-link" :title="'在政府网打开：' + it.t">{{ it.t }}<span class="si-ext">↗</span></a>
                      <template v-else>{{ it.t }}</template>
                      <span class="si-rel">相关 {{ it.rel }}%</span>
                    </div>
                    <div class="si-d">{{ it.d }}</div>
                    <div class="si-foot">
                      <span class="si-src">{{ g.src }} · {{ hitFromLabel(it) }}</span>
                      <el-button
                        size="small"
                        :type="isAdopted(g.src, idx) ? 'success' : 'default'"
                        :plain="!isAdopted(g.src, idx)"
                        @click="toggleAdopt(g.src, idx)"
                      >
                        {{ isAdopted(g.src, idx) ? '✓ 已采纳' : (g.src === '公开网站库' ? '采纳信息' : '采纳依据') }}
                      </el-button>
                    </div>
                  </div>
                </div>
                <div class="suggest">
                  <div class="sug-lbl"><el-icon><MagicStick /></el-icon> AI 研判建议</div>
                  <div class="sug-txt" v-html="curResult.suggest"></div>
                </div>
              </div>
            </div>
          </el-card>
        </div>
      </div>
    </template>

    <!-- ============ 答复建议弹窗 ============ -->
    <el-dialog v-model="adviceVisible" title="泰小助 · 答复建议" width="560px">
      <div v-if="adviceLoading" class="advice-loading">正在加载跨来源检索结论…</div>
      <div v-else-if="adviceMeta">
        <div class="adv-concl">
          <div class="adv-kind">{{ adviceMeta.kind }}</div>
        </div>
        <el-alert
          v-for="s in adviceMeta.factSignals" :key="s.code"
          type="error" :closable="false" show-icon class="adv-note"
          :title="'系统查得：' + s.note"
        />
        <!-- 人工复核开启：展示「经办人研判」纠偏项；关闭：直接采信 AI 研判结论 -->
        <template v-if="manualReview">
          <div class="adv-edit">
            <span class="adv-edit-k">经办人研判</span>
            <el-select v-model="selectedType" class="adv-select">
              <el-option v-for="o in TYPE_OPTS" :key="o.v" :label="o.t" :value="o.v" />
            </el-select>
          </div>
          <div class="adv-hint" :class="{ changed: adviceEdited }">
            {{ adviceEdited ? '已由经办人修正，将以此为准' : '与建议一致' }}
          </div>
        </template>
        <div class="adv-line"><span>答复交付</span>{{ adviceMeta.deliver }}</div>
        <el-alert
          v-if="selectedType.startsWith('非公开') || selectedType.startsWith('不予受理')"
          type="warning" :closable="false" show-icon class="adv-note"
        >高风险定性，须经办人核实法条后担责</el-alert>
        <div class="adv-reason">
          <div class="ar-t">研判理由</div>
          <div class="ar-b">命中情形：{{ adviceMeta.qx }}。<span v-html="adviceMeta.suggest"></span></div>
        </div>
      </div>
      <template #footer>
        <el-button plain @click="adviceVisible = false">关闭</el-button>
        <el-button type="primary" @click="adviceToDoc">确认并生成文书</el-button>
      </template>
    </el-dialog>

    <!-- ============ 文书生成弹窗 ============ -->
    <el-dialog v-model="docVisible" :title="'生成文书 · ' + docType" width="1040px" top="5vh">
      <div v-if="docLoading" class="doc-loading" v-loading="true" element-loading-text="泰小助正在套用模板与法条生成文书…"></div>
      <div v-else-if="docData" class="doc-modal">
        <div class="dm-left">
          <div class="doc-paper">
            <div class="doc-title">{{ docData.title }}</div>
            <div
              ref="docBody"
              class="doc-body"
              contenteditable="true"
              @input="onLegacyDocumentInput"
              @click="openDocumentPreviewLink"
              @pointerover="decorateDocumentPreviewLink"
              v-html="docData.body"
            ></div>
          </div>
          <div v-if="docData.attach && docData.attach.length" class="doc-annex">
            <div class="annex-title">随附材料（随答复送达，共 {{ docData.attach.length }} 项）</div>
            <div v-for="(a, i) in docData.attach" :key="a" class="annex-row">
              <el-icon><Paperclip /></el-icon>
              <span class="annex-name">{{ i + 1 }}. {{ a }}</span>
            </div>
          </div>
        </div>
        <div class="dm-right">
          <el-alert v-if="wenhaoUnbound" type="warning" :closable="false" show-icon class="risk-bar">
            <template #title>
              <b>文号未登记：</b>机构「{{ docData.org_name || '本机构' }}」尚未在「文号管理」登记文号，当前文书已临时使用通用文号「{{ docData.no }}」。请联系管理员在「文号管理」新建本机构文号，或确认使用通用文号后于下方勾选确认。
            </template>
          </el-alert>
          <el-alert v-if="docData.risk" type="warning" :closable="false" show-icon class="risk-bar">
            <template #title><b>风险提示：</b>{{ docData.risk }}</template>
          </el-alert>
          <div class="ki-card">
            <div class="ki-head">关键信息核对</div>
            <div class="ki-row"><span class="ki-k">申请人/单位</span><span class="ki-v">{{ cur && cur.applicant }}（{{ cur && cur.type }}）</span></div>
            <div class="ki-row"><span class="ki-k">证件/代码</span><span class="ki-v">{{ cur && cur.idcard }}</span></div>
            <div class="ki-row"><span class="ki-k">联系电话</span><span class="ki-v">{{ cur && (cur.phoneFull || cur.phone) }}</span></div>
            <div class="ki-row"><span class="ki-k">收到日期</span><span class="ki-v">{{ cur && cur.date }}</span></div>
            <div class="ki-row"><span class="ki-k">答复截止</span><span class="ki-v">{{ cur && cur.due }}</span></div>
            <div v-if="isReply" class="ki-row ki-row-input">
              <span class="ki-k">答复文号</span>
              <el-input
                v-model="docData.no"
                class="ki-number-input"
                maxlength="100"
                placeholder="请输入答复文号"
                @input="onLegacyDocumentNumberInput"
              />
            </div>
            <div v-if="adopted.length" class="ki-row"><span class="ki-k">采纳依据</span><span class="ki-v"><span class="ok-text">已采纳 {{ adopted.length }} 条</span></span></div>
            <div class="ki-content-lb">申请内容</div>
            <div class="ki-content">{{ cur && cur.content }}</div>
          </div>
          <div v-if="isReply" class="doc-confirm">
            <div class="dc-h"><el-icon><Warning /></el-icon> 出函前确认（须逐项勾选后方可办结）</div>
            <el-checkbox-group v-model="confirmChecks" class="dc-items">
              <el-checkbox v-for="(t, i) in CONFIRM_ITEMS" :key="i" :value="i" class="dc-item">
                <template v-if="t === '链接真实性'">
                  <span class="dc-label">链接真实性</span>
                  <a :href="docLink" target="_blank" rel="noopener noreferrer" class="dc-link" @click.stop>{{ docLink }}</a>
                </template>
                <template v-else>{{ t }}</template>
              </el-checkbox>
            </el-checkbox-group>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button plain @click="docVisible = false">取消</el-button>
        <el-button v-if="isReply" plain :loading="docFinishing" :disabled="docLoading" @click="saveDraft">保存草稿</el-button>
        <template v-if="isReply">
          <el-button type="primary" :loading="docFinishing" :disabled="!confirmGate || docLoading" @click="confirmFinish">确定结论并生成答复函</el-button>
        </template>
        <el-button v-else-if="INTERIM_DOCS.includes(docType)" type="primary" :loading="docFinishing" :disabled="docLoading" @click="saveInterim">出具并留痕</el-button>
        <el-button v-else type="primary" :disabled="docLoading" @click="exportWord">导出 Word 文书</el-button>
      </template>
    </el-dialog>

    <AssistLetterDialog
      v-if="cur"
      v-model="assistLetterVisible"
      :case-id="cur.id"
      :can-edit="canEditAssistLetters"
      :initial-letters="cur.assistLetters"
      @saved="refreshCurrent"
    />

    <ThirdPartyLetterDialog
      v-if="cur"
      v-model="thirdPartyLetterVisible"
      :case-id="cur.id"
      :can-edit="canEditAssistLetters"
      :initial-letter="cur.thirdPartyLetter"
      @saved="refreshCurrent"
    />

    <ResponseDocumentDialog
      v-if="cur"
      v-model="responseDocumentVisible"
      :case-id="cur.id"
    />

    <!-- 查看申请原件（复合件/普通件复用） -->
    <ApplicantOriginal ref="viewer" />
  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: none; }
}

/* 返回条 */
.back-bar { display: flex; align-items: center; gap: 12px; margin-bottom: var(--sp-lg); }
.back-btn { font-size: 13px; padding: 0; }
.bb-id { font-size: 17px; font-weight: 600; }

/* 办件级 AI 研判状态：页面只呈现任务状态，防重由后端原子状态负责。 */
.analysis-bar {
  display: flex; align-items: center; gap: 12px; min-height: 66px;
  margin-bottom: var(--sp-lg); padding: 10px 14px;
  border: 1px solid #DCE3EE; border-left: 3px solid #7B8BA5; border-radius: 6px;
  background: #F7F9FC;
}
.analysis-bar.is-pending, .analysis-bar.is-running { border-left-color: var(--primary); background: #F5F8FF; }
.analysis-bar.is-done { border-left-color: var(--success); background: #F5FAF6; }
.analysis-bar.is-error { border-left-color: var(--danger); background: #FFF7F7; }
.analysis-icon {
  display: flex; align-items: center; justify-content: center; flex: 0 0 34px;
  width: 34px; height: 34px; border-radius: 6px; color: var(--primary); background: #E8F0FF;
}
.analysis-copy { min-width: 0; flex: 1; }
.analysis-title { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600; }
.analysis-run { color: var(--text-3); font-size: 12px; font-weight: 400; }
.analysis-detail { margin-top: 4px; color: var(--text-2); font-size: 12.5px; line-height: 1.5; word-break: break-word; }
.analysis-progress { display: grid; grid-template-columns: minmax(120px, 260px) auto; align-items: center; gap: 8px; margin-top: 7px; color: var(--text-3); font-size: 11.5px; }
.analysis-bar > .el-button { flex-shrink: 0; }
.assist-letter-strip { display: flex; align-items: center; gap: 12px; margin: 0 0 var(--sp-md); padding: 13px 16px; border: 1px solid #f0c36a; border-left: 3px solid #e6a23c; border-radius: 6px; background: #fffaf0; }
.assist-letter-strip-icon { display: flex; align-items: center; justify-content: center; width: 34px; height: 34px; border-radius: 6px; background: #fff0cf; color: #a76b00; font-size: 18px; flex: 0 0 auto; }
.assist-letter-strip-copy { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1; }
.assist-letter-strip-copy strong { color: #704700; font-size: 14px; }
.assist-letter-strip-copy span { color: var(--text-2); font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.assist-letter-strip > .el-button { flex: 0 0 auto; }

/* 布局：两栏办理台 / 已办结单栏 */
.detail-grid { display: grid; grid-template-columns: 1fr 380px; gap: var(--sp-lg); align-items: start; }
.detail-left { display: flex; flex-direction: column; gap: var(--sp-md); min-width: 0; }
.detail-right { min-width: 0; }
.ai-panel { position: sticky; top: 76px; }
.detail-single { display: flex; flex-direction: column; gap: var(--sp-md); max-width: 840px; }
/* 逐项研判办理台含两栏，840px 太窄会令右侧留白且研判台被挤——撑满主内容区 */
.detail-single.v2-workflow { max-width: none; min-width: 0; }
.application-overview { display: grid; grid-template-columns: minmax(0, 1fr) clamp(280px, 22vw, 340px); gap: var(--sp-md); align-items: stretch; min-width: 0; }
.application-info-card, .application-original { min-width: 0; }
.v2-work-card :deep(.el-card__body) { padding: 18px; }
.judgment-work-card :deep(.el-card__body) { padding: 22px 24px; }
.judgment-card-head { margin-bottom: 20px; padding-bottom: 16px; border-bottom: 1px solid var(--border); }
.judgment-card-head h3 { font-size: 16px; }
@media (max-width: 1100px) {
  .detail-grid { grid-template-columns: 1fr; }
  .ai-panel { position: static; }
  .application-overview { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .detail-single.v2-workflow { padding-bottom: 64px; }
  .analysis-bar { display: grid; grid-template-columns: 34px minmax(0, 1fr); align-items: start; }
  .analysis-title { flex-wrap: wrap; }
  .analysis-bar > .el-button { grid-column: 2; justify-self: start; margin-left: 0; }
  .assist-letter-strip { align-items: flex-start; flex-wrap: wrap; }
  .assist-letter-strip > .el-button { margin-left: 46px; }
  .analysis-progress { grid-template-columns: minmax(100px, 1fr) auto; }
  .judgment-work-card :deep(.el-card__body) { padding: 16px; }
}

.sub-card { border: 1px solid var(--border); border-radius: var(--r-md); }
.card-h { display: flex; align-items: center; margin-bottom: var(--sp-md); }
.card-h h3 { font-size: 15px; font-weight: 600; }
.card-h .spacer { flex: 1; }
.field-lb { margin: var(--sp-md) 0 6px; color: var(--text-2); font-size: 13px; }
.content-box {
  background: #F7F9FE; border: 1px solid var(--border); border-radius: var(--r-md);
  padding: var(--sp-md); line-height: 1.8; font-size: 13.5px;
}
.muted { color: var(--text-3); font-size: 12px; }
.ok-text { color: #2E7D32; }
.file-row {
  display: flex; align-items: center; gap: 10px; padding: 9px 12px;
  background: #F7F9FE; border: 1px solid var(--border); border-radius: var(--r-base);
  margin-bottom: 8px; font-size: 13px;
}
.file-row span { flex: 1; }
.file-row .el-icon { color: var(--primary); }
.review-box { width: 100%; border: 1px solid #F0E1C4; background: #FBF7EE; border-radius: var(--r-md); padding: 12px 14px; }
.rb-hint { display: flex; align-items: center; gap: 6px; font-size: 13px; color: #8A6100; margin-bottom: 10px; }
.rb-acts { display: flex; justify-content: flex-end; gap: 10px; }
.doc-actions { display: flex; align-items: center; gap: var(--sp-sm); flex-wrap: wrap; }
.da-lbl { font-size: 13px; color: var(--text-2); }

/* AI 面板 */
.ai-card :deep(.el-card__body) { padding: 0; }
.ai-head {
  background: var(--ai-gradient); color: #fff; padding: var(--sp-md);
  display: flex; align-items: center; gap: var(--sp-sm);
}
.ai-head b { font-size: 14px; }
.ai-av { width: 26px; height: 26px; border-radius: var(--r-base); background: rgba(255,255,255,.2); display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 12px; }
.ai-online { margin-left: auto; font-size: 11px; opacity: .9; display: inline-flex; align-items: center; gap: 5px; }
.ai-online i { width: 6px; height: 6px; border-radius: 50%; background: #7CF29B; display: inline-block; }
.ai-body { padding: var(--sp-md); max-height: calc(100vh - 160px); overflow-y: auto; }
.ai-empty { text-align: center; padding: var(--sp-lg) 0; }
.ai-empty-srcs { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; margin-bottom: var(--sp-md); }
.ai-empty-title { color: var(--text); font-size: 13px; font-weight: 600; }
.ai-empty-detail { max-width: 280px; margin: 6px auto 0; color: var(--text-2); font-size: 12px; line-height: 1.6; }
.ai-src-chip { font-size: 12px; color: var(--primary); background: var(--primary-light, #EEF4FF); border-radius: var(--r-round); padding: 4px 12px; }
.ai-loading { padding: var(--sp-sm) 0; }
.ai-step { font-size: 12.5px; color: var(--text-2); margin: 6px 0; }
.src-group { margin-bottom: var(--sp-md); }
.src-title { font-size: 12px; color: var(--text-2); margin-bottom: 6px; display: flex; align-items: center; gap: 6px; }
.src-title .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--primary); }
.src-item { border: 1px solid var(--border); border-radius: var(--r-base); padding: 10px; margin-bottom: 8px; font-size: 12.5px; transition: .15s; }
.src-item.adopted { border-color: var(--success); background: #EEF9F0; }
.si-t { font-weight: 500; color: var(--text); display: flex; align-items: center; gap: 6px; }
.si-link { color: var(--text); text-decoration: none; display: inline-flex; align-items: center; gap: 3px; transition: color .15s; }
.si-link:hover { color: var(--primary); text-decoration: underline; }
.si-ext { font-size: 12px; color: var(--text-2); }
.si-link:hover .si-ext { color: var(--primary); }
.si-rel { margin-left: auto; font-size: 11px; color: var(--success); font-weight: 600; }
.si-d { color: var(--text-2); margin-top: 3px; }
.si-foot { display: flex; align-items: center; margin-top: 6px; }
.si-src { font-size: 11px; color: var(--primary); }
.si-foot .el-button { margin-left: auto; }
.suggest { background: #EEF3FF; border: 1px solid #C9D8FF; border-radius: var(--r-md); padding: var(--sp-md); margin-top: var(--sp-md); }
.sug-lbl { font-size: 11px; color: var(--primary-dark); font-weight: 600; display: flex; align-items: center; gap: 6px; }
.sug-txt { font-size: 13px; margin-top: 6px; color: var(--text); line-height: 1.7; }

/* 答复建议弹窗 */
.advice-loading { padding: var(--sp-lg) 0; text-align: center; color: var(--text-2); font-size: 13px; }
.adv-concl {
  display: flex; align-items: baseline; gap: 12px;
  background: #EDF1F7; border-left: 3px solid var(--primary); border-radius: var(--r-base);
  padding: 12px 16px; margin-bottom: 14px;
}
.adv-kind { font-size: 18px; font-weight: 700; color: #12224C; }
.adv-conf { margin-left: auto; font-size: 12px; color: var(--text-2); }
.adv-conf b { color: var(--text); margin-left: 5px; font-size: 14px; }
.adv-edit { display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }
.adv-edit-k { font-size: 13px; color: var(--text-2); flex-shrink: 0; }
.adv-select { flex: 1; max-width: 340px; }
.adv-hint { font-size: 12px; color: var(--text-3); margin-bottom: 14px; }
.adv-hint.changed { color: #8A6100; }
.adv-line { display: flex; gap: 12px; font-size: 13px; padding: 5px 0; color: var(--text); margin-bottom: 10px; }
.adv-line span { width: 64px; flex-shrink: 0; color: var(--text-2); }
.adv-note { margin-bottom: 14px; }
.adv-reason { border: 1px solid var(--border); border-radius: var(--r-base); }
.ar-t { padding: 9px 14px; font-size: 13px; color: var(--primary-dark); border-bottom: 1px solid var(--border); }
.ar-b { padding: 10px 14px; color: var(--text-2); line-height: 1.7; font-size: 12.5px; }

/* 文书生成弹窗 */
.doc-modal { display: grid; grid-template-columns: 1fr 340px; gap: 0; }
.doc-loading { min-height: 200px; }
.dm-left { overflow-y: auto; max-height: 70vh; padding-right: var(--sp-md); border-right: 1px solid var(--border); }
.dm-right { padding-left: var(--sp-md); overflow-y: auto; max-height: 70vh; }
.doc-paper {
  border: 1px solid var(--border); border-radius: var(--r-md); padding: var(--sp-xl);
  font-size: 14px; line-height: 2; font-family: "SimSun", "宋体", serif; background: #fff;
  outline: none; transition: border-color .15s, box-shadow .15s;
}
.doc-paper:hover { border-color: var(--primary-light); }
.doc-body { outline: none; }
.doc-body:focus { box-shadow: 0 0 0 3px rgba(37, 99, 235, .08); }
.doc-paper :deep(.hl), .doc-paper .hl { background: #FBF3E4; padding: 0 3px; border-radius: 3px; }
.doc-body :deep(.letter-number) { margin: 0 0 18px; text-align: right; text-indent: 0; }
.doc-body :deep(.letter-signature) { margin: 22px 0 0; text-align: right; text-indent: 0; }
.doc-body :deep(.letter-contact) { margin: 18px 0 0; text-indent: 2em; }
.doc-body :deep(a[href]) { color: #1D5FD1; cursor: pointer; overflow-wrap: anywhere; text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 3px; }
.doc-body :deep(a[href]::after) { content: "↗"; display: inline-block; margin-left: 4px; color: #5E7496; font-family: sans-serif; font-size: .76em; text-decoration: none; }
.doc-body :deep(a[href]:hover), .doc-body :deep(a[href]:focus-visible) { color: #174BA4; background: #EEF4FF; outline: none; }
.doc-body :deep(a[href]:hover::after), .doc-body :deep(a[href]:focus-visible::after) { color: #174BA4; }
.doc-title { text-align: center; font-size: 20px; font-weight: 700; color: #111; font-family: "SimHei", "黑体", sans-serif; margin-bottom: 4px; }
.doc-annex { margin-top: 14px; padding: 12px 14px; background: #F7F9FE; border: 1px solid var(--border); border-radius: var(--r-md); }
.annex-title { font-size: 13px; color: var(--text-2); margin-bottom: 8px; font-family: sans-serif; }
.annex-row { display: flex; align-items: center; gap: 8px; font-size: 13px; padding: 6px 8px; font-family: sans-serif; }
.annex-row .el-icon { color: var(--primary); }
.annex-name { color: var(--text); }
.doc-confirm { border: 1px dashed #E0C88A; background: #FDF7EA; border-radius: 6px; padding: 10px 14px; margin: var(--sp-md) 0 0; font-family: -apple-system, "PingFang SC", sans-serif; }
.dc-h { display: flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 600; color: #9A6800; margin-bottom: 8px; }
.dc-items { display: flex; flex-direction: column; gap: 10px; }
.dc-item { height: auto; align-items: flex-start; white-space: normal; }
.dc-item :deep(.el-checkbox__label) { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; line-height: 1.5; }
.dc-label { color: var(--text); }
.dc-link { color: var(--primary); font-size: 12px; word-break: break-all; text-decoration: underline; }
.dc-link:hover { color: var(--primary-dark); }
.risk-bar { margin-bottom: var(--sp-md); }
.ki-card { border: 1px solid var(--border); border-radius: var(--r-md); overflow: hidden; }
.ki-head { background: #F4F7FE; padding: 9px 14px; font-size: 13px; font-weight: 600; color: #12224C; border-bottom: 1px solid var(--border); }
.ki-row { display: flex; gap: 10px; padding: 8px 14px; font-size: 12.5px; border-bottom: 1px solid #F0F3F8; }
.ki-k { width: 76px; flex-shrink: 0; color: var(--text-2); }
.ki-v { flex: 1; color: var(--text); word-break: break-all; }
.ki-row-input { align-items: center; }
.ki-number-input { min-width: 0; flex: 1; }
.ki-content-lb { padding: 10px 14px 4px; font-size: 12px; color: var(--text-2); }
.ki-content { margin: 0 14px 12px; padding: 8px 10px; background: #F7F9FE; border: 1px solid var(--border); border-radius: var(--r-base); font-size: 12.5px; line-height: 1.6; color: var(--text); }
</style>
