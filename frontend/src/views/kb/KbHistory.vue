<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAuthStore } from '../../stores/auth.js'
import {
  archiveHistoricalCase,
  createHistoricalApplicationForm,
  createHistoricalCase,
  deleteHistoricalCase,
  deleteHistoricalDocument,
  downloadHistoricalCase,
  getHistoricalCase,
  getHistoricalCases,
  getHistoricalDocumentContent,
  getHistoricalDocumentFile,
  recognizeHistoricalCase,
  updateHistoricalCase,
  uploadHistoricalDocument,
} from '../../api/index.js'

const auth = useAuthStore()
const canManage = computed(() => auth.can('kb-history', '办理'))
const pageMode = ref('list')
const step = ref(1)
const loading = ref(false)
const saving = ref(false)
const recognizing = ref(false)
const archiving = ref(false)
const uploadingRole = ref('')
const keyword = ref('')
const rows = ref([])
const activeCase = ref(null)
const confirmedFields = ref([])
const manualApplicationVisible = ref(false)
const manualApplicationSaving = ref(false)
const manualApplicationFormRef = ref(null)

function emptyManualApplication() {
  return {
    applicant_type: '个人',
    applicant: '',
    work_unit: '',
    id_type: '',
    idcard: '',
    representative: '',
    contact_name: '',
    phone: '',
    email: '',
    address: '',
    postcode: '',
    request_content: '',
    purpose: '',
    preferred_formats: [],
    delivery_methods: [],
    signature: '',
    apply_date: '',
  }
}

const manualApplication = reactive(emptyManualApplication())
const manualApplicationRules = {
  applicant: [{ required: true, message: '请输入申请人姓名或单位名称', trigger: 'blur' }],
  request_content: [{ required: true, message: '请输入申请内容', trigger: 'blur' }],
  apply_date: [{ required: true, message: '请选择申请日期', trigger: 'change' }],
}

const fieldDefinitions = [
  { key: 'original_case_no', label: '原办件编号' },
  { key: 'applicant', label: '申请人' },
  { key: 'received_date', label: '收到日期' },
  { key: 'request_content', label: '申请内容', multiline: true },
  { key: 'reply_no', label: '答复文号' },
  { key: 'reply_date', label: '答复日期' },
  { key: 'reply_result', label: '答复内容梳理', multiline: true },
]
const archiveFactDefinitions = fieldDefinitions.filter(field => !field.multiline)
const form = reactive(Object.fromEntries(fieldDefinitions.map(field => [field.key, ''])))

function emptyUnpersistedCase() {
  return {
    id: '',
    status: 'DRAFT',
    recognition_status: 'NOT_STARTED',
    recognition: {},
    confirmed_fields: [],
    documents: [],
    ...Object.fromEntries(fieldDefinitions.map(field => [field.key, ''])),
  }
}

const documents = computed(() => activeCase.value?.documents || [])
const applicationDocument = computed(() => documents.value.find(item => item.role === 'APPLICATION') || null)
const replyDocument = computed(() => documents.value.find(item => item.role === 'FINAL_REPLY') || null)
const attachmentDocuments = computed(() => documents.value.filter(item => item.role === 'ATTACHMENT'))
const recognitionAttempted = computed(() => ['COMPLETED', 'FAILED'].includes(activeCase.value?.recognition_status))
const archiveReady = computed(() => (
  !!applicationDocument.value
  && !!replyDocument.value
  && recognitionAttempted.value
  && fieldDefinitions.every(field => confirmedFields.value.includes(field.key))
))
const isArchived = computed(() => activeCase.value?.status === 'ARCHIVED')
const requestLines = computed(() => numberedLines(form.request_content))
const replyLines = computed(() => numberedLines(form.reply_result))

function applyCase(value) {
  activeCase.value = value
  fieldDefinitions.forEach(field => { form[field.key] = value?.[field.key] || '' })
  confirmedFields.value = [...(value?.confirmed_fields || [])]
}

function formatSize(value) {
  const bytes = Number(value || 0)
  if (!bytes) return '—'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function documentType(document) {
  const extension = (document?.original_name || '').split('.').pop()?.toLowerCase()
  if (extension === 'pdf') return 'PDF'
  if (['doc', 'docx'].includes(extension)) return 'Word'
  if (['jpg', 'jpeg', 'png', 'bmp', 'tif', 'tiff', 'webp'].includes(extension)) return '照片'
  return extension?.toUpperCase() || '文件'
}

function numberedLines(value) {
  return String(value || '')
    .split(/\r?\n|(?<=[；;])\s*(?=\d+[.、]\s*)/)
    .map(line => line.trim())
    .filter(Boolean)
    .map((line, index) => {
      const match = line.match(/^(\d+)[.、]\s*(.*)$/)
      return {
        key: `${index}-${line}`,
        number: match?.[1] || '',
        text: (match?.[2] || line).replace(/[；;]\s*$/, ''),
      }
    })
}

function materialSummary(item) {
  const docs = item.documents || []
  const applications = docs.filter(document => document.role === 'APPLICATION').length
  const replies = docs.filter(document => document.role === 'FINAL_REPLY').length
  const attachments = docs.filter(document => document.role === 'ATTACHMENT').length
  return `申请函 ${applications} · 答复函 ${replies}${attachments ? ` · 附件 ${attachments}` : ''}`
}

function statusText(item) {
  if (item.status === 'ARCHIVED') return '已归档'
  if (item.recognition_status === 'FAILED') return '识别失败'
  if (item.recognition_status === 'COMPLETED') return '待核对'
  return '草稿'
}

function statusType(item) {
  if (item.status === 'ARCHIVED') return 'success'
  if (item.recognition_status === 'FAILED') return 'danger'
  if (item.recognition_status === 'COMPLETED') return 'warning'
  return 'info'
}

async function loadList() {
  loading.value = true
  try {
    rows.value = await getHistoricalCases(keyword.value.trim())
  } catch (error) {
    ElMessage.error('加载历史件失败：' + error.message)
  } finally {
    loading.value = false
  }
}

function createCase() {
  clearPreview()
  applyCase(emptyUnpersistedCase())
  pageMode.value = 'workbench'
  step.value = 1
}

async function openCase(row) {
  loading.value = true
  try {
    const detail = await getHistoricalCase(row.id)
    applyCase(detail)
    pageMode.value = 'workbench'
    step.value = detail.status === 'ARCHIVED'
      ? 3
      : (['COMPLETED', 'FAILED'].includes(detail.recognition_status) ? 2 : 1)
    if (step.value === 2 && detail.documents?.length) await selectDocument(detail.documents[0])
  } catch (error) {
    ElMessage.error('加载历史件失败：' + error.message)
  } finally {
    loading.value = false
  }
}

async function backToList() {
  clearPreview()
  activeCase.value = null
  pageMode.value = 'list'
  await loadList()
}

async function removeCase(row) {
  try {
    await ElMessageBox.confirm('确认删除该历史件草稿及其全部上传材料？', '删除草稿', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
    await deleteHistoricalCase(row.id)
    ElMessage.success('历史件草稿已删除')
    await loadList()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error('删除失败：' + (error.message || error))
  }
}

async function ensurePersistedCase() {
  if (activeCase.value?.id) return { value: activeCase.value, created: false }
  const created = await createHistoricalCase()
  applyCase(created)
  return { value: created, created: true }
}

async function discardFailedFirstDraft(caseId) {
  if (!caseId) return
  try {
    await deleteHistoricalCase(caseId)
    if (activeCase.value?.id === caseId) applyCase(emptyUnpersistedCase())
  } catch (error) {
    ElMessage.warning('空草稿清理失败，请返回列表后删除：' + error.message)
  }
}

async function handleUpload(role, event) {
  const files = Array.from(event.target.files || [])
  event.target.value = ''
  if (!files.length || !activeCase.value) return
  uploadingRole.value = role
  let createdDraftId = ''
  let materialStored = false
  try {
    const persisted = await ensurePersistedCase()
    let current = persisted.value
    if (persisted.created) createdDraftId = current.id
    for (const file of files) {
      current = await uploadHistoricalDocument(current.id, role, file)
      materialStored = true
    }
    applyCase(current)
    const uploadedNames = new Set(files.map(file => file.name))
    const extractionFailed = (current.documents || []).some(document => (
      document.role === role
      && uploadedNames.has(document.original_name)
      && document.extraction_status === 'FAILED'
    ))
    if (extractionFailed) {
      ElMessage.warning('材料已上传，但文字提取失败，请核对原件并人工录入')
    } else {
      ElMessage.success(role === 'ATTACHMENT' ? `已上传 ${files.length} 份附件` : '材料已上传并完成文字提取')
    }
  } catch (error) {
    if (createdDraftId && !materialStored) await discardFailedFirstDraft(createdDraftId)
    ElMessage.error('上传失败：' + error.message)
  } finally {
    uploadingRole.value = ''
  }
}

function openManualApplication() {
  Object.assign(
    manualApplication,
    emptyManualApplication(),
    applicationDocument.value?.source_type === 'MANUAL_FORM'
      ? applicationDocument.value.manual_form || {}
      : {},
  )
  manualApplicationVisible.value = true
}

async function submitManualApplication() {
  if (!activeCase.value) return
  try {
    await manualApplicationFormRef.value?.validate()
  } catch {
    return
  }
  manualApplicationSaving.value = true
  let createdDraftId = ''
  try {
    const persisted = await ensurePersistedCase()
    if (persisted.created) createdDraftId = persisted.value.id
    applyCase(await createHistoricalApplicationForm(persisted.value.id, {
      ...manualApplication,
      preferred_formats: [...manualApplication.preferred_formats],
      delivery_methods: [...manualApplication.delivery_methods],
    }))
    manualApplicationVisible.value = false
    ElMessage.success('申请函已生成并完成文字提取')
  } catch (error) {
    if (createdDraftId) await discardFailedFirstDraft(createdDraftId)
    ElMessage.error('生成申请函失败：' + error.message)
  } finally {
    manualApplicationSaving.value = false
  }
}

async function removeDocument(document) {
  try {
    await ElMessageBox.confirm(`确认移除“${document.original_name}”？`, '移除材料', {
      type: 'warning', confirmButtonText: '移除', cancelButtonText: '取消',
    })
    applyCase(await deleteHistoricalDocument(activeCase.value.id, document.id))
    if (activeDocument.value?.id === document.id) clearPreview()
    ElMessage.success('材料已移除')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error('移除失败：' + (error.message || error))
  }
}

function updatePayload() {
  return {
    ...Object.fromEntries(fieldDefinitions.map(field => [field.key, form[field.key] || ''])),
    confirmed_fields: confirmedFields.value,
  }
}

async function saveReview(showMessage = true) {
  if (!activeCase.value?.id || isArchived.value) return activeCase.value
  saving.value = true
  try {
    const updated = await updateHistoricalCase(activeCase.value.id, updatePayload())
    applyCase(updated)
    if (showMessage) ElMessage.success('核对结果已保存')
    return updated
  } catch (error) {
    if (showMessage) ElMessage.error('保存失败：' + error.message)
    throw error
  } finally {
    saving.value = false
  }
}

async function runRecognition() {
  if (!applicationDocument.value || !replyDocument.value) {
    ElMessage.warning('请先上传申请函和答复函')
    return
  }
  recognizing.value = true
  try {
    const result = await recognizeHistoricalCase(activeCase.value.id)
    applyCase(result)
    step.value = 2
    await selectDocument(result.documents[0])
    if (result.recognition_status === 'FAILED') {
      ElMessage.warning(result.recognition_error || '识别失败，请人工录入并核对')
    } else {
      ElMessage.success('识别完成，请逐项核对')
    }
  } catch (error) {
    ElMessage.error('识别失败：' + error.message)
  } finally {
    recognizing.value = false
  }
}

async function showArchivePreview() {
  try {
    await saveReview(false)
    if (!archiveReady.value) {
      ElMessage.warning('请核对全部识别字段')
      return
    }
    step.value = 3
  } catch { /* saveReview already reported */ }
}

async function finishArchive() {
  archiving.value = true
  try {
    await saveReview(false)
    applyCase(await archiveHistoricalCase(activeCase.value.id))
    step.value = 3
    ElMessage.success('历史件已归档')
  } catch (error) {
    if (error?.message) ElMessage.error('归档失败：' + error.message)
  } finally {
    archiving.value = false
  }
}

async function downloadArchive() {
  try {
    await downloadHistoricalCase(activeCase.value.id, `${activeCase.value.title || '历史件'}-完整档案.zip`)
  } catch (error) {
    ElMessage.error('下载失败：' + error.message)
  }
}

function confidenceFor(key) {
  return activeCase.value?.recognition?.fields?.[key]?.confidence
}

function fieldAutosize(field) {
  if (!field.multiline) return undefined
  return field.key === 'reply_result'
    ? { minRows: 4, maxRows: 10 }
    : { minRows: 2, maxRows: 5 }
}

const activeDocument = ref(null)
const previewLoading = ref(false)
const previewFormat = ref('')
const previewHtml = ref('')
const previewText = ref('')
const previewUrl = ref('')
const previewDialogVisible = ref(false)
let objectUrl = ''

function clearPreview() {
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = ''
  activeDocument.value = null
  previewFormat.value = ''
  previewHtml.value = ''
  previewText.value = ''
  previewUrl.value = ''
}

async function selectDocument(document, dialog = false) {
  clearPreview()
  activeDocument.value = document
  previewLoading.value = true
  if (dialog) previewDialogVisible.value = true
  try {
    const content = await getHistoricalDocumentContent(activeCase.value.id, document.id)
    previewFormat.value = content.format || 'unsupported'
    previewHtml.value = content.html || ''
    previewText.value = content.text || content.message || ''
    if (['pdf', 'image'].includes(previewFormat.value)) {
      objectUrl = URL.createObjectURL(await getHistoricalDocumentFile(activeCase.value.id, document.id))
      previewUrl.value = objectUrl
    }
  } catch (error) {
    previewText.value = error.message
    previewFormat.value = 'unsupported'
  } finally {
    previewLoading.value = false
  }
}

onMounted(loadList)
onBeforeUnmount(clearPreview)
</script>

<template>
  <div class="history-page" v-loading="loading">
    <template v-if="pageMode === 'list'">
      <header class="list-head">
        <div><h1>历史件</h1><p>归档并查阅已办结的申请材料与答复材料</p></div>
        <el-button v-if="canManage" type="primary" @click="createCase"><el-icon><Upload /></el-icon>上传历史件</el-button>
      </header>
      <div class="list-toolbar">
        <el-input v-model="keyword" clearable placeholder="搜索办件编号、申请人、申请内容或答复文号" @keyup.enter="loadList" @clear="loadList">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button @click="loadList"><el-icon><Search /></el-icon>查询</el-button>
      </div>
      <div class="history-table">
        <el-table :data="rows" stripe style="width:100%">
          <el-table-column prop="original_case_no" label="原办件编号" min-width="170">
            <template #default="{ row }"><b>{{ row.original_case_no || '未识别编号' }}</b></template>
          </el-table-column>
          <el-table-column prop="applicant" label="申请人" width="120"><template #default="{ row }">{{ row.applicant || '—' }}</template></el-table-column>
          <el-table-column prop="request_content" label="申请内容" min-width="250" show-overflow-tooltip><template #default="{ row }">{{ row.request_content || '—' }}</template></el-table-column>
          <el-table-column prop="reply_no" label="答复文号" min-width="170"><template #default="{ row }">{{ row.reply_no || '—' }}</template></el-table-column>
          <el-table-column label="材料" min-width="180"><template #default="{ row }">{{ materialSummary(row) }}</template></el-table-column>
          <el-table-column label="状态" width="96" align="center"><template #default="{ row }"><el-tag :type="statusType(row)" effect="plain">{{ statusText(row) }}</el-tag></template></el-table-column>
          <el-table-column label="归档时间" width="160"><template #default="{ row }">{{ row.archived_at || row.updated_at || '—' }}</template></el-table-column>
          <el-table-column label="操作" width="140" fixed="right" align="center">
            <template #default="{ row }">
              <el-button link type="primary" @click="openCase(row)">{{ row.status === 'ARCHIVED' ? '查看' : '继续整理' }}</el-button>
              <el-button v-if="canManage && row.status !== 'ARCHIVED'" link type="danger" @click="removeCase(row)">删除</el-button>
            </template>
          </el-table-column>
          <template #empty><el-empty description="暂无历史件" :image-size="72" /></template>
        </el-table>
      </div>
    </template>

    <template v-else>
      <header class="work-head">
        <div class="work-title"><el-button text circle aria-label="返回历史件列表" @click="backToList"><el-icon><ArrowLeft /></el-icon></el-button><div><span>历史件 / {{ isArchived ? '查阅' : '归档' }}</span><h1>{{ activeCase?.original_case_no || '新增历史件' }}</h1></div></div>
        <div class="work-actions">
          <el-button v-if="!isArchived && canManage && activeCase?.id" :loading="saving" @click="saveReview()"><el-icon><Document /></el-icon>保存草稿</el-button>
          <el-button v-if="isArchived" type="primary" @click="downloadArchive"><el-icon><Download /></el-icon>下载完整档案</el-button>
          <el-button v-else-if="canManage && activeCase?.id" type="primary" :disabled="!archiveReady" :loading="archiving" @click="finishArchive"><el-icon><FolderChecked /></el-icon>完成归档</el-button>
        </div>
      </header>

      <div class="step-strip">
        <button v-for="item in [{ n: 1, t: '整理材料' }, { n: 2, t: '识别核对' }, { n: 3, t: '归档预览' }]" :key="item.n" :class="{ active: step === item.n, done: step > item.n }" :disabled="isArchived || (item.n === 2 && !recognitionAttempted) || (item.n === 3 && !archiveReady)" @click="step = item.n">
          <span>{{ item.n }}</span>{{ item.t }}
        </button>
      </div>

      <section v-if="step === 1" class="organize-stage">
        <div class="role-row">
          <div class="role-icon"><el-icon><Postcard /></el-icon></div>
          <div class="role-title"><b>申请函</b><span>必传 · 1 份 · 支持照片、PDF、Word</span></div>
          <div v-if="applicationDocument" class="primary-file">
            <span class="file-kind">{{ documentType(applicationDocument) }}</span><span><b>{{ applicationDocument.original_name }}</b><small>{{ formatSize(applicationDocument.file_size) }}{{ applicationDocument.page_count ? ` · ${applicationDocument.page_count} 页` : '' }}</small></span>
            <el-tag v-if="applicationDocument.extraction_status === 'FAILED'" type="danger" effect="plain">提取失败</el-tag><el-tag v-else type="success" effect="plain">已提取</el-tag>
            <el-tooltip v-if="canManage" content="移除"><el-button text circle type="danger" @click="removeDocument(applicationDocument)"><el-icon><Delete /></el-icon></el-button></el-tooltip>
          </div>
          <div v-else class="empty-file">尚未上传申请函</div>
          <div v-if="canManage" class="role-actions">
            <el-button data-testid="manual-application-open" @click="openManualApplication"><el-icon><EditPen /></el-icon>{{ applicationDocument?.source_type === 'MANUAL_FORM' ? '重新填写' : '手动填写' }}</el-button>
            <label class="el-button upload-label" :class="{ 'is-disabled': uploadingRole === 'APPLICATION' }"><el-icon><Upload /></el-icon>{{ applicationDocument ? '替换文件' : '选择文件' }}<input type="file" accept="image/*,.pdf,.doc,.docx" :disabled="!!uploadingRole" @change="handleUpload('APPLICATION', $event)"></label>
          </div>
        </div>

        <div class="role-row">
          <div class="role-icon reply"><el-icon><DocumentChecked /></el-icon></div>
          <div class="role-title"><b>答复函</b><span>必传 · 1 份 · 支持 PDF、Word</span></div>
          <div v-if="replyDocument" class="primary-file">
            <span class="file-kind reply">{{ documentType(replyDocument) }}</span><span><b>{{ replyDocument.original_name }}</b><small>{{ formatSize(replyDocument.file_size) }}{{ replyDocument.page_count ? ` · ${replyDocument.page_count} 页` : '' }}</small></span>
            <el-tag v-if="replyDocument.extraction_status === 'FAILED'" type="danger" effect="plain">提取失败</el-tag><el-tag v-else type="success" effect="plain">已提取</el-tag>
            <el-tooltip v-if="canManage" content="移除"><el-button text circle type="danger" @click="removeDocument(replyDocument)"><el-icon><Delete /></el-icon></el-button></el-tooltip>
          </div>
          <div v-else class="empty-file">尚未上传答复函</div>
          <label v-if="canManage" class="el-button upload-label" :class="{ 'is-disabled': uploadingRole === 'FINAL_REPLY' }"><el-icon><Upload /></el-icon>{{ replyDocument ? '替换' : '选择文件' }}<input type="file" accept=".pdf,.doc,.docx" :disabled="!!uploadingRole" @change="handleUpload('FINAL_REPLY', $event)"></label>
        </div>

        <div class="role-row attachment-row">
          <div class="role-icon attachment"><el-icon><Paperclip /></el-icon></div>
          <div class="role-title"><b>附件</b><span>选传 · 可上传多份 PDF、Word、Excel、图片或文本</span></div>
          <div class="attachment-list">
            <div v-for="document in attachmentDocuments" :key="document.id" class="attachment-file"><el-icon><Document /></el-icon><span>{{ document.original_name }}</span><small>{{ documentType(document) }} · {{ formatSize(document.file_size) }}</small><el-button v-if="canManage" text circle type="danger" @click="removeDocument(document)"><el-icon><Delete /></el-icon></el-button></div>
            <div v-if="!attachmentDocuments.length" class="empty-file">暂无附件</div>
          </div>
          <label v-if="canManage" class="el-button upload-label"><el-icon><Plus /></el-icon>添加附件<input type="file" accept=".pdf,.doc,.docx,.xls,.xlsx,.txt,.md,image/*" multiple :disabled="!!uploadingRole" @change="handleUpload('ATTACHMENT', $event)"></label>
        </div>
        <footer class="stage-foot"><span>已上传 {{ documents.length }} 个文件</span><el-button v-if="canManage" type="primary" :disabled="!applicationDocument || !replyDocument" :loading="recognizing" @click="runRecognition">开始识别<el-icon><Right /></el-icon></el-button></footer>
      </section>

      <section v-else-if="step === 2" class="review-stage">
        <aside class="document-rail">
          <div class="rail-head"><b>材料目录</b><span>{{ documents.length }} 个文件</span></div>
          <div class="rail-group"><div class="rail-label">申请函</div><button v-if="applicationDocument" :class="{ active: activeDocument?.id === applicationDocument.id }" @click="selectDocument(applicationDocument)"><el-icon><Postcard /></el-icon><span>{{ applicationDocument.original_name }}</span><small>{{ documentType(applicationDocument) }}</small></button></div>
          <div class="rail-group"><div class="rail-label">答复函</div><button v-if="replyDocument" :class="{ active: activeDocument?.id === replyDocument.id }" @click="selectDocument(replyDocument)"><el-icon><DocumentChecked /></el-icon><span>{{ replyDocument.original_name }}</span><small>{{ documentType(replyDocument) }}</small></button></div>
          <div v-if="attachmentDocuments.length" class="rail-group"><div class="rail-label">附件</div><button v-for="document in attachmentDocuments" :key="document.id" :class="{ active: activeDocument?.id === document.id }" @click="selectDocument(document)"><el-icon><Paperclip /></el-icon><span>{{ document.original_name }}</span><small>{{ documentType(document) }}</small></button></div>
        </aside>
        <main class="document-preview" v-loading="previewLoading">
          <div class="preview-toolbar"><span><b>{{ activeDocument ? ({ APPLICATION: '申请函', FINAL_REPLY: '答复函', ATTACHMENT: '附件' }[activeDocument.role]) : '材料预览' }}</b><template v-if="activeDocument"> / {{ activeDocument.original_name }}</template></span></div>
          <div class="preview-canvas">
            <iframe v-if="previewFormat === 'pdf' && previewUrl" :src="previewUrl" title="PDF 原件预览"></iframe>
            <img v-else-if="previewFormat === 'image' && previewUrl" :src="previewUrl" :alt="activeDocument?.original_name">
            <iframe v-else-if="previewFormat === 'html'" :srcdoc="previewHtml" title="Word 原件预览"></iframe>
            <pre v-else-if="previewFormat === 'text'">{{ previewText }}</pre>
            <el-empty v-else :description="previewText || '选择材料查看原件'" :image-size="72" />
          </div>
        </main>
        <aside class="field-review">
          <div class="field-review-head"><div><b>识别结果</b><span>{{ confirmedFields.length }}/{{ fieldDefinitions.length }} 已核对</span></div><el-tag :type="activeCase.recognition_status === 'FAILED' ? 'danger' : 'success'" effect="plain">{{ activeCase.recognition_status === 'FAILED' ? '识别失败' : '识别完成' }}</el-tag></div>
          <el-alert v-if="activeCase.recognition_status === 'FAILED'" :title="activeCase.recognition_error" type="warning" :closable="false" show-icon />
          <div class="field-list">
            <label v-for="field in fieldDefinitions" :key="field.key" class="field-row" :class="{ uncertain: confidenceFor(field.key) != null && confidenceFor(field.key) < 80 }">
              <div class="field-label"><span>{{ field.label }}</span><small v-if="confidenceFor(field.key) != null">{{ confidenceFor(field.key) }}%</small><small v-else>人工录入</small></div>
              <el-date-picker v-if="field.key.endsWith('_date')" v-model="form[field.key]" :disabled="isArchived || !canManage" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" />
              <el-input v-else v-model="form[field.key]" :disabled="isArchived || !canManage" :type="field.multiline ? 'textarea' : 'text'" :autosize="fieldAutosize(field)" />
              <el-checkbox v-model="confirmedFields" :disabled="isArchived || !canManage" :value="field.key">已核对</el-checkbox>
            </label>
          </div>
          <div class="field-foot"><el-button @click="step = 1"><el-icon><Back /></el-icon>返回整理</el-button><el-button v-if="canManage" type="primary" :disabled="!archiveReady" :loading="saving" @click="showArchivePreview">生成归档预览<el-icon><Right /></el-icon></el-button></div>
        </aside>
      </section>

      <section v-else class="archive-stage">
        <div class="archive-heading"><span class="archive-icon"><el-icon><Collection /></el-icon></span><div><small>历史件完整档案</small><h2>{{ activeCase.original_case_no || '未识别编号' }}</h2><p>申请函 1 份 · 答复函 1 份 · 附件 {{ attachmentDocuments.length }} 份</p></div><el-tag :type="isArchived ? 'success' : 'warning'" effect="plain">{{ isArchived ? '已归档' : '待归档' }}</el-tag></div>
        <dl class="archive-facts"><div v-for="field in archiveFactDefinitions" :key="field.key" class="archive-fact"><dt>{{ field.label }}</dt><dd>{{ form[field.key] || '—' }}</dd></div></dl>

        <section class="archive-content-section request-section">
          <header class="archive-section-head"><div><span class="archive-section-icon"><el-icon><Postcard /></el-icon></span><div><h3>申请内容</h3><p>原申请事项</p></div></div><span>{{ requestLines.length }} 项</span></header>
          <div v-if="requestLines.length" class="archive-numbered-list">
            <div v-for="(item, index) in requestLines" :key="item.key" class="archive-numbered-item"><span>{{ item.number || index + 1 }}</span><p>{{ item.text }}</p></div>
          </div>
          <el-empty v-else description="暂无申请内容" :image-size="56" />
        </section>

        <section class="archive-content-section reply-section">
          <header class="archive-section-head"><div><span class="archive-section-icon"><el-icon><DocumentChecked /></el-icon></span><div><h3>答复内容梳理</h3><p>按答复函逐项整理</p></div></div><span>{{ replyLines.length }} 项</span></header>
          <div v-if="replyLines.length" class="archive-numbered-list">
            <div v-for="(item, index) in replyLines" :key="item.key" class="archive-numbered-item"><span>{{ item.number || index + 1 }}</span><p>{{ item.text }}</p></div>
          </div>
          <el-empty v-else description="暂无答复内容" :image-size="56" />
        </section>

        <section class="archive-material-section">
          <header class="archive-section-head"><div><span class="archive-section-icon"><el-icon><Paperclip /></el-icon></span><div><h3>归档材料</h3><p>申请函、答复函及附件</p></div></div><span>{{ documents.length }} 个文件</span></header>
          <div class="archive-documents"><button v-for="document in documents" :key="document.id" @click="selectDocument(document, true)"><el-icon><Document /></el-icon><span>{{ document.original_name }}</span><small>{{ { APPLICATION: '申请函', FINAL_REPLY: '答复函', ATTACHMENT: '附件' }[document.role] }} · {{ documentType(document) }}</small><el-icon><View /></el-icon></button></div>
        </section>
        <footer class="stage-foot"><el-button v-if="!isArchived" @click="step = 2"><el-icon><Back /></el-icon>返回核对</el-button><el-button v-if="isArchived" type="primary" @click="downloadArchive"><el-icon><Download /></el-icon>下载完整档案</el-button><el-button v-else-if="canManage" type="primary" :loading="archiving" @click="finishArchive"><el-icon><FolderChecked /></el-icon>完成归档</el-button></footer>
      </section>
    </template>

    <el-dialog v-model="previewDialogVisible" :title="activeDocument?.original_name || '材料预览'" width="min(960px, calc(100vw - 24px))" top="4vh">
      <div class="dialog-preview" v-loading="previewLoading"><iframe v-if="previewFormat === 'pdf' && previewUrl" :src="previewUrl" title="PDF 原件预览"></iframe><img v-else-if="previewFormat === 'image' && previewUrl" :src="previewUrl" :alt="activeDocument?.original_name"><iframe v-else-if="previewFormat === 'html'" :srcdoc="previewHtml" title="Word 原件预览"></iframe><pre v-else>{{ previewText }}</pre></div>
    </el-dialog>

    <el-dialog
      v-model="manualApplicationVisible"
      class="manual-application-dialog"
      title="手动填写申请函"
      width="min(920px, calc(100vw - 24px))"
      top="4vh"
      :close-on-click-modal="false"
    >
      <el-form
        ref="manualApplicationFormRef"
        :model="manualApplication"
        :rules="manualApplicationRules"
        label-position="top"
        class="manual-application-form"
        data-testid="manual-application-form"
        @submit.prevent="submitManualApplication"
      >
        <section class="manual-form-section">
          <header class="manual-section-head"><span>1</span><h3>申请人信息</h3></header>
          <div class="manual-form-grid">
            <el-form-item label="申请人类型" class="span-2">
              <el-radio-group v-model="manualApplication.applicant_type">
                <el-radio-button value="个人">个人</el-radio-button>
                <el-radio-button value="单位">法人或其他组织</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item :label="manualApplication.applicant_type === '单位' ? '单位名称' : '申请人姓名'" prop="applicant">
              <el-input v-model="manualApplication.applicant" maxlength="200" data-testid="manual-applicant" />
            </el-form-item>
            <template v-if="manualApplication.applicant_type === '单位'">
              <el-form-item label="负责人"><el-input v-model="manualApplication.representative" maxlength="100" /></el-form-item>
              <el-form-item label="联系人"><el-input v-model="manualApplication.contact_name" maxlength="100" /></el-form-item>
            </template>
            <template v-else>
              <el-form-item label="工作单位"><el-input v-model="manualApplication.work_unit" maxlength="200" /></el-form-item>
              <el-form-item label="证件名称"><el-input v-model="manualApplication.id_type" maxlength="50" /></el-form-item>
              <el-form-item label="证件号码"><el-input v-model="manualApplication.idcard" maxlength="100" /></el-form-item>
            </template>
            <el-form-item label="联系电话"><el-input v-model="manualApplication.phone" maxlength="50" /></el-form-item>
            <el-form-item label="电子邮箱"><el-input v-model="manualApplication.email" maxlength="200" /></el-form-item>
            <el-form-item label="通信地址"><el-input v-model="manualApplication.address" maxlength="500" /></el-form-item>
            <el-form-item label="邮政编码"><el-input v-model="manualApplication.postcode" maxlength="20" /></el-form-item>
          </div>
        </section>

        <section class="manual-form-section">
          <header class="manual-section-head"><span>2</span><h3>申请信息</h3></header>
          <div class="manual-form-grid">
            <el-form-item label="申请内容" prop="request_content" class="span-2">
              <el-input v-model="manualApplication.request_content" type="textarea" :autosize="{ minRows: 5, maxRows: 12 }" maxlength="12000" show-word-limit data-testid="manual-request-content" />
            </el-form-item>
            <el-form-item label="用途描述" class="span-2">
              <el-input v-model="manualApplication.purpose" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" maxlength="4000" show-word-limit />
            </el-form-item>
          </div>
        </section>

        <section class="manual-form-section">
          <header class="manual-section-head"><span>3</span><h3>提供与送达</h3></header>
          <div class="manual-form-grid">
            <el-form-item label="信息提供格式">
              <el-checkbox-group v-model="manualApplication.preferred_formats" class="manual-choice-group">
                <el-checkbox value="纸质">纸质</el-checkbox>
                <el-checkbox value="电子文档">电子文档</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="获取信息方式">
              <el-checkbox-group v-model="manualApplication.delivery_methods" class="manual-choice-group">
                <el-checkbox value="邮寄">邮寄</el-checkbox>
                <el-checkbox value="电子邮件">电子邮件</el-checkbox>
                <el-checkbox value="当面领取">当面领取</el-checkbox>
                <el-checkbox value="现场查阅">现场查阅</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <el-form-item label="申请人/代理人签名（盖章）">
              <el-input v-model="manualApplication.signature" maxlength="100" />
            </el-form-item>
            <el-form-item label="申请日期" prop="apply_date">
              <el-date-picker v-model="manualApplication.apply_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" data-testid="manual-apply-date" />
            </el-form-item>
          </div>
        </section>
      </el-form>
      <template #footer>
        <el-button @click="manualApplicationVisible = false">取消</el-button>
        <el-button type="primary" :loading="manualApplicationSaving" data-testid="manual-application-submit" @click="submitManualApplication"><el-icon><DocumentAdd /></el-icon>生成申请函</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.history-page { min-height: calc(100vh - 104px); color: var(--text); letter-spacing: 0; }
.history-page h1 { font-size: 24px; line-height: 1.35; letter-spacing: 0; }
.list-head, .work-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.list-head p { color: var(--text-3); margin-top: 2px; }
.list-toolbar { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 14px; background: var(--surface); border: 1px solid var(--border); border-bottom: 0; }
.list-toolbar .el-input { width: min(430px, 100%); }
.history-table { background: var(--surface); border: 1px solid var(--border); }
.work-title, .work-actions { display: flex; align-items: center; gap: 8px; }
.work-title > div { display: flex; flex-direction: column; }
.work-title span { color: var(--text-3); font-size: 12px; }
.work-title h1 { font-size: 20px; }
input[type='file'] { display: none; }
.upload-label { display: inline-flex; cursor: pointer; }
.role-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; white-space: nowrap; }
.step-strip { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); max-width: 720px; margin: 0 auto 20px; }
.step-strip button { position: relative; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 10px; border: 0; background: transparent; color: var(--text-3); cursor: pointer; }
.step-strip button::after { content: ''; position: absolute; left: 62%; right: -38%; top: 50%; height: 1px; background: var(--border); }
.step-strip button:last-child::after { display: none; }
.step-strip button span { position: relative; z-index: 1; display: inline-flex; width: 26px; height: 26px; align-items: center; justify-content: center; border: 1px solid var(--border); border-radius: 50%; background: var(--surface); }
.step-strip button.active { color: var(--primary); font-weight: 600; }
.step-strip button.active span { background: var(--primary); border-color: var(--primary); color: #fff; }
.step-strip button.done span { border-color: var(--primary); color: var(--primary); }
.step-strip button:disabled { cursor: default; }
.organize-stage, .archive-stage { max-width: 1040px; margin: 0 auto; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
.role-row { display: grid; grid-template-columns: 44px 210px minmax(260px, 1fr) auto; align-items: center; gap: 14px; padding: 22px; border-bottom: 1px solid var(--border); }
.role-icon { display: flex; width: 42px; height: 42px; align-items: center; justify-content: center; border-radius: 6px; background: #eef3ff; color: var(--primary); font-size: 20px; }
.role-icon.reply { background: #edf8f3; color: #27825f; }
.role-icon.attachment { background: #fff5e8; color: #a76712; }
.role-title { display: flex; flex-direction: column; }
.role-title b { font-size: 15px; }
.role-title span { color: var(--text-3); font-size: 12px; }
.primary-file { display: grid; grid-template-columns: 42px minmax(0, 1fr) auto 32px; align-items: center; gap: 10px; min-width: 0; padding: 9px 10px; border: 1px solid var(--border); border-radius: 5px; }
.primary-file > span:nth-child(2) { display: flex; min-width: 0; flex-direction: column; }
.primary-file b, .attachment-file span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.primary-file small, .attachment-file small { color: var(--text-3); }
.file-kind { display: flex; width: 40px; height: 40px; align-items: center; justify-content: center; border-radius: 5px; background: #eef3ff; color: var(--primary); font-size: 10px; }
.file-kind.reply { background: #edf8f3; color: #27825f; }
.empty-file { color: var(--text-3); }
.attachment-row { align-items: start; }
.attachment-list { display: grid; gap: 6px; }
.attachment-file { display: grid; grid-template-columns: 20px minmax(0, 1fr) auto 32px; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 5px; }
.stage-foot { display: flex; align-items: center; justify-content: flex-end; gap: 8px; padding: 15px 20px; background: #fafbfc; }
.stage-foot > span { margin-right: auto; color: var(--text-3); }
.review-stage { display: grid; grid-template-columns: minmax(190px, 240px) minmax(360px, 1fr) minmax(300px, 350px); height: calc(100vh - 210px); min-height: 600px; background: var(--surface); border: 1px solid var(--border); overflow: hidden; }
.document-rail, .field-review { min-height: 0; overflow-y: auto; }
.document-rail { border-right: 1px solid var(--border); }
.rail-head, .field-review-head { display: flex; min-height: 52px; align-items: center; justify-content: space-between; padding: 0 14px; border-bottom: 1px solid var(--border); }
.rail-head span, .field-review-head span { color: var(--text-3); font-size: 12px; }
.field-review-head > div { display: flex; flex-direction: column; }
.rail-group { padding: 10px 8px 2px; }
.rail-label { padding: 0 7px 5px; color: var(--text-3); font-size: 11px; }
.rail-group button { display: grid; grid-template-columns: 22px minmax(0, 1fr); width: 100%; align-items: center; gap: 6px; min-height: 43px; padding: 7px; border: 0; border-radius: 5px; background: transparent; color: var(--text-2); text-align: left; cursor: pointer; }
.rail-group button.active { background: #edf3ff; color: var(--primary-dark); }
.rail-group button span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rail-group button small { grid-column: 2; color: var(--text-3); font-size: 10px; }
.document-preview { display: flex; min-width: 0; min-height: 0; flex-direction: column; background: #e9edf3; }
.preview-toolbar { display: flex; min-height: 52px; flex-shrink: 0; align-items: center; padding: 0 14px; background: #fff; border-bottom: 1px solid var(--border); color: var(--text-2); }
.preview-toolbar > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.preview-canvas { display: flex; min-height: 0; flex: 1; align-items: center; justify-content: center; overflow: auto; padding: 16px; }
.preview-canvas iframe { width: 100%; height: 100%; border: 0; background: #fff; }
.preview-canvas img { max-width: 100%; max-height: 100%; object-fit: contain; box-shadow: var(--shadow); }
.preview-canvas pre, .dialog-preview pre { width: 100%; white-space: pre-wrap; overflow-wrap: anywhere; }
.field-review { display: flex; flex-direction: column; border-left: 1px solid var(--border); }
.field-review > .el-alert { border-radius: 0; }
.field-list { min-height: 0; flex: 1; overflow-y: auto; }
.field-row { display: block; padding: 11px 14px; border-bottom: 1px solid #edf0f5; }
.field-row.uncertain { background: #fff9ed; }
.field-label { display: flex; justify-content: space-between; margin-bottom: 5px; color: var(--text-2); font-size: 12px; }
.field-label small { color: var(--text-3); }
.field-row.uncertain .field-label small { color: #b46d00; }
.field-row .el-checkbox { margin-top: 4px; }
.field-row .el-date-editor { width: 100%; }
.field-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px; border-top: 1px solid var(--border); background: #fff; }
.archive-stage { max-width: 1180px; }
.archive-heading { display: grid; grid-template-columns: 58px minmax(0, 1fr) auto; align-items: center; gap: 14px; padding: 24px 26px 20px; border-bottom: 1px solid var(--border); }
.archive-icon { display: flex; width: 54px; height: 54px; align-items: center; justify-content: center; border-radius: 8px; background: #edf3ff; color: var(--primary); font-size: 25px; }
.archive-heading small, .archive-heading p { color: var(--text-3); }
.archive-heading h2 { font-size: 18px; letter-spacing: 0; }
.archive-facts { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); background: #fafbfc; border-bottom: 1px solid var(--border); }
.archive-fact { min-width: 0; padding: 15px 18px; border-right: 1px solid var(--border); }
.archive-fact:last-child { border-right: 0; }
.archive-fact dt { margin-bottom: 5px; color: var(--text-3); font-size: 12px; }
.archive-fact dd { overflow-wrap: anywhere; color: var(--text); font-weight: 600; }
.archive-content-section, .archive-material-section { padding: 22px 26px 24px; border-bottom: 1px solid var(--border); }
.archive-section-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 15px; }
.archive-section-head > div { display: flex; min-width: 0; align-items: center; gap: 10px; }
.archive-section-head > span { color: var(--text-3); font-size: 12px; white-space: nowrap; }
.archive-section-icon { display: flex; width: 34px; height: 34px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 6px; background: #edf3ff; color: var(--primary); }
.archive-section-head h3 { font-size: 15px; line-height: 1.35; }
.archive-section-head p { margin-top: 1px; color: var(--text-3); font-size: 12px; }
.archive-numbered-list { max-width: 980px; border-top: 1px solid #e7eaf0; }
.archive-numbered-item { display: grid; grid-template-columns: 30px minmax(0, 1fr); gap: 12px; padding: 11px 4px; border-bottom: 1px solid #edf0f4; }
.archive-numbered-item > span { display: flex; width: 26px; height: 26px; align-items: center; justify-content: center; border-radius: 50%; background: #edf3ff; color: var(--primary); font-size: 12px; font-weight: 600; }
.archive-numbered-item p { padding-top: 2px; line-height: 1.7; overflow-wrap: anywhere; }
.reply-section { background: #fcfdfd; }
.reply-section .archive-section-icon, .reply-section .archive-numbered-item > span { background: #eaf6f1; color: #28785e; }
.archive-material-section { padding-bottom: 18px; }
.archive-material-section .archive-section-icon { background: #fff5e8; color: #a76712; }
.archive-documents { display: grid; border-top: 1px solid var(--border); }
.archive-documents button { display: grid; grid-template-columns: 20px minmax(0, 1fr) auto 20px; align-items: center; gap: 10px; padding: 11px 4px; border: 0; border-bottom: 1px solid var(--border); background: #fff; text-align: left; cursor: pointer; }
.archive-documents button:hover { background: #fafbfc; }
.archive-documents small { color: var(--text-3); }
.dialog-preview { height: min(72vh, 760px); display: flex; align-items: center; justify-content: center; background: #e9edf3; }
.dialog-preview iframe { width: 100%; height: 100%; border: 0; background: #fff; }
.dialog-preview img { max-width: 100%; max-height: 100%; object-fit: contain; }
.manual-application-form { max-height: min(68vh, 720px); overflow-y: auto; padding-right: 12px; }
.manual-form-section { padding: 4px 2px 18px; border-bottom: 1px solid var(--border); }
.manual-form-section + .manual-form-section { padding-top: 20px; }
.manual-form-section:last-child { padding-bottom: 0; border-bottom: 0; }
.manual-section-head { display: flex; align-items: center; gap: 9px; margin-bottom: 14px; }
.manual-section-head span { display: inline-flex; width: 24px; height: 24px; flex-shrink: 0; align-items: center; justify-content: center; border-radius: 50%; background: #edf3ff; color: var(--primary); font-size: 12px; font-weight: 600; }
.manual-section-head h3 { font-size: 15px; line-height: 1.4; letter-spacing: 0; }
.manual-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 18px; }
.manual-form-grid .span-2 { grid-column: 1 / -1; }
.manual-form-grid :deep(.el-date-editor) { width: 100%; }
.manual-choice-group { display: flex; min-height: 32px; align-items: center; flex-wrap: wrap; gap: 4px 16px; }
.manual-choice-group :deep(.el-checkbox) { margin-right: 0; }

@media (max-width: 900px) {
  .role-row { grid-template-columns: 42px minmax(160px, .6fr) minmax(260px, 1.4fr); }
  .role-row > .upload-label, .role-row > .role-actions { grid-column: 3; justify-self: start; }
  .review-stage { grid-template-columns: 190px minmax(320px, 1fr); height: auto; }
  .field-review { grid-column: 1 / -1; border-left: 0; border-top: 1px solid var(--border); }
  .document-preview { min-height: 560px; }
  .archive-facts { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .archive-fact:nth-child(3n) { border-right: 0; }
}

@media (max-width: 720px) {
  .history-page h1 { font-size: 20px; }
  .list-head, .work-head { align-items: flex-start; }
  .list-head p { display: none; }
  .work-actions .el-button:not(.el-button--primary) { display: none; }
  .list-toolbar { flex-wrap: wrap; }
  .list-toolbar .el-input { width: 100%; }
  .step-strip { margin-bottom: 12px; }
  .step-strip button { align-items: center; font-size: 12px; }
  .role-row { grid-template-columns: 38px minmax(0, 1fr); padding: 14px; align-items: start; }
  .role-title { padding-top: 3px; }
  .primary-file, .attachment-list, .role-row > .empty-file { grid-column: 2; }
  .role-row > .upload-label, .role-row > .role-actions { grid-column: 2; justify-self: start; }
  .role-actions { flex-wrap: wrap; justify-content: flex-start; }
  .primary-file { grid-template-columns: 36px minmax(0, 1fr) 32px; }
  .primary-file > .el-tag { display: none; }
  .review-stage { grid-template-columns: minmax(0, 1fr); }
  .document-rail { max-height: 390px; border-right: 0; border-bottom: 1px solid var(--border); }
  .document-preview { min-height: 460px; }
  .preview-canvas { padding: 8px; }
  .archive-stage { padding: 0; }
  .archive-heading { grid-template-columns: 48px minmax(0, 1fr); padding: 18px 16px; }
  .archive-heading > .el-tag { grid-column: 2; justify-self: start; }
  .archive-icon { width: 44px; height: 44px; }
  .archive-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .archive-fact, .archive-fact:nth-child(3n) { border-right: 1px solid var(--border); }
  .archive-fact:nth-child(2n) { border-right: 0; }
  .archive-content-section, .archive-material-section { padding: 18px 16px 20px; }
  .archive-numbered-item { grid-template-columns: 28px minmax(0, 1fr); gap: 8px; }
  .archive-numbered-item p { line-height: 1.6; }
  .archive-documents button { grid-template-columns: 20px minmax(0, 1fr) 20px; }
  .archive-documents small { grid-column: 2; }
  .manual-application-form { max-height: 70vh; padding-right: 4px; }
  .manual-form-grid { grid-template-columns: minmax(0, 1fr); column-gap: 0; }
  .manual-form-grid .span-2 { grid-column: 1; }
}

@media (max-width: 480px) {
  .archive-facts { grid-template-columns: minmax(0, 1fr); }
  .archive-fact,
  .archive-fact:nth-child(2n),
  .archive-fact:nth-child(3n) { padding: 11px 16px; border-right: 0; border-bottom: 1px solid var(--border); }
  .archive-fact:last-child { border-bottom: 0; }
}
</style>
