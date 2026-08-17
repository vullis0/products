<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getKb, uploadKb, deleteKb, probeKbName, getKbContent } from '../../api/index.js'

const title = '法律法规'
const group = '知识库管理'

// 表格数据来自后端 GET /api/kb?kind=law
// 后端条目字段 {id,kind,name,meta,category,status,url}，归一到模板字段
const tableData = ref([])
const loading = ref(false)

function normalizeItem(r) {
  return {
    id: r.id,
    name: r.name,
    status: r.status || '现行有效',
    effectDate: r.effect_date || r.published_at || '—',
  }
}

async function load() {
  loading.value = true
  try {
    const rows = await getKb('law')
    tableData.value = rows.map(normalizeItem)
  } catch (e) {
    ElMessage.error('加载法律法规库失败：' + e.message)
  } finally {
    loading.value = false
  }
}

onMounted(load)

// 上传/新增弹窗
const dialogVisible = ref(false)
const uploading = ref(false)
const nameLoading = ref(false)   // 从文档内容识别法规名称中
const formRef = ref(null)
const lawForm = reactive({
  name: '',
  file: null,
})
const lawRules = {
  name: [{ required: true, message: '请输入法规名称', trigger: 'blur' }],
}

function openAdd() {
  lawForm.name = ''
  lawForm.file = null
  nameLoading.value = false
  dialogVisible.value = true
}

async function handleFileChange(file) {
  lawForm.file = file.raw
  // 法规名称从文档正文识别（不是文件名）；识别失败回退文件名去后缀
  lawForm.name = ''
  nameLoading.value = true
  try {
    const res = await probeKbName(file.raw)
    lawForm.name = (res && res.name) ? res.name : file.name.replace(/\.[^.]+$/, '')
  } catch (e) {
    lawForm.name = file.name.replace(/\.[^.]+$/, '')
    ElMessage.warning('未能自动识别法规名称，请手动核对')
  } finally {
    nameLoading.value = false
  }
}

function handleExceed() {
  ElMessage.warning('每次只能上传一个文件')
}

function submitForm() {
  formRef.value.validate(async valid => {
    if (!valid) return
    if (!lawForm.file) {
      ElMessage.warning('请先选择法规文件后上传')
      return
    }
    const nm = lawForm.name.trim()
    // 前端即时判重（后端入库时再兜底校验）
    if (tableData.value.some(r => r.name === nm)) {
      ElMessage.error(`法规名称已存在：${nm}，请勿重复入库`)
      return
    }
    uploading.value = true
    try {
      // 真实上传：解析→切片→入库→向量化（供 AI 研判引用）；name=核对后的法规名称
      const res = await uploadKb(lawForm.file, 'law', nm)
      ElMessage.success(`已解析入库，切片 ${res.chunks} 段，向量 ${res.vectors} 条`)
      dialogVisible.value = false
      await load()
    } catch (e) {
      ElMessage.error(e.message || '上传失败')
    } finally {
      uploading.value = false
    }
  })
}

// 查看全文（渲染上传原文件；无原件时回退切片并提示）
const viewVisible = ref(false)
const viewLoading = ref(false)
const viewTitle   = ref('')
const viewFormat  = ref('text')   // html | pdf | text | unsupported
const viewHtml    = ref('')
const viewText    = ref('')
const viewFileUrl = ref('')
const viewFallback = ref(false)

async function handleView(row) {
  viewTitle.value = row.name
  viewFormat.value = 'text'
  viewHtml.value = ''; viewText.value = ''; viewFileUrl.value = ''; viewFallback.value = false
  viewLoading.value = true
  viewVisible.value = true
  try {
    const res = await getKbContent(row.id)
    viewFormat.value  = (res && res.format) || 'text'
    viewHtml.value    = (res && res.html) || ''
    viewText.value    = (res && res.text) || ''
    viewFallback.value = !!(res && res.fallback)
    if (viewFormat.value === 'pdf') viewFileUrl.value = `api/kb/${row.id}/file`
    if (viewFormat.value === 'unsupported') viewText.value = '（该文件类型暂不支持页面内渲染，请下载原件查看）'
    if (viewFormat.value === 'text' && !viewText.value) viewText.value = '（该法规暂无可显示的正文内容）'
  } catch (e) {
    viewVisible.value = false
    ElMessage.error('加载全文失败：' + (e.message || e))
  } finally {
    viewLoading.value = false
  }
}

// 删除（真实调用后端，连带清理法条切片+向量）
async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除法规《${row.name}》？其法条将同时从向量库移除，AI 研判不再引用。`,
      '删除确认', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch {
    return // 用户取消
  }
  try {
    await deleteKb(row.id)
    ElMessage.success('已删除')
    await load()
  } catch (e) {
    ElMessage.error('删除失败：' + e.message)
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div class="page-sub">依申请公开办理与文书法条引用的依据，上传后条文入向量库供 AI 研判参考</div>
    </div>

    <!-- 提示条 -->
    <div class="notice-bar">
      <el-icon color="var(--primary)"><InfoFilled /></el-icon>
      <span>当前已入库 <b>{{ tableData.length }}</b> 部法规。AI 辅助研判时将自动引用相关法条（如《政府信息公开条例》第36条），并在研判结论中注明出处。</span>
    </div>

    <!-- 操作栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <span class="count-label">共 {{ tableData.length }} 部法规</span>
      </div>
      <el-button type="primary" @click="openAdd">
        <el-icon><Upload /></el-icon>上传法规 / 新增
      </el-button>
    </div>

    <!-- 表格 -->
    <el-card shadow="never" class="table-card">
      <el-table :data="tableData" v-loading="loading" stripe style="width:100%">
        <el-table-column type="index" label="序号" width="64" align="center" />
        <el-table-column prop="name" label="法律法规名称" min-width="260">
          <template #default="{ row }">
            <span class="law-name">{{ row.name }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="effectDate" label="施行日期" width="110" />
        <el-table-column prop="status" label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag type="success" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="130" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="handleView(row)">查看全文</el-button>
            <el-button link type="danger" size="small" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 上传/新增弹窗 -->
    <el-dialog v-model="dialogVisible" title="上传法规 / 新增" width="520px" :close-on-click-modal="false">
      <el-form ref="formRef" :model="lawForm" :rules="lawRules" label-width="90px" class="law-form">
        <el-form-item label="上传文件">
          <el-upload
            :limit="1"
            :auto-upload="false"
            :on-change="handleFileChange"
            :on-exceed="handleExceed"
            :show-file-list="true"
            accept=".pdf,.docx,.doc,.txt"
            drag
            class="upload-dragger"
          >
            <el-icon class="upload-icon"><UploadFilled /></el-icon>
            <div class="upload-hint">拖拽法规文件到此处，或 <em>点击上传</em></div>
            <template #tip>
              <div class="upload-tip">支持 PDF / Word / TXT；条文将解析切片并入向量库供 AI 研判引用</div>
            </template>
          </el-upload>
        </el-form-item>
        <el-form-item label="法规名称" prop="name">
          <el-input
            v-model="lawForm.name"
            placeholder="选择文件后自动识别，可手动核对修改"
            maxlength="80"
            :disabled="nameLoading"
          >
            <template #suffix>
              <el-icon v-if="nameLoading" class="is-loading"><Loading /></el-icon>
            </template>
          </el-input>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitForm">确认入库</el-button>
      </template>
    </el-dialog>

    <!-- 查看全文弹窗 -->
    <el-dialog
      v-model="viewVisible"
      :title="viewTitle || '法规全文'"
      width="760px"
      top="6vh"
      class="law-fulltext-dialog"
    >
      <div v-if="viewFallback" class="law-fulltext-hint">⚠ 该法规未保存原文件，以下为入库切片拼接的正文；重新上传后即可查看原件版式。</div>
      <div v-loading="viewLoading" class="law-fulltext">
        <iframe v-if="viewFormat==='pdf'" :src="viewFileUrl" class="law-pdf" frameborder="0"></iframe>
        <div v-else-if="viewFormat==='html'" class="law-doc" v-html="viewHtml"></div>
        <pre v-else class="law-pre">{{ viewText }}</pre>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: none; }
}
.page-head { margin-bottom: var(--sp-lg); }
.page-title { font-size: 20px; font-weight: 600; margin-bottom: var(--sp-xs); }
.page-sub { color: var(--text-2); font-size: 13px; }

.notice-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px var(--sp-md);
  margin-bottom: var(--sp-md);
  background: #F4F7FE;
  border: 1px solid var(--border);
  border-left: 3px solid var(--primary);
  border-radius: var(--r-md);
  font-size: 13px;
  color: var(--text-2);
}
.notice-bar b { color: var(--text); }

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sp-md);
}
.count-label { font-size: 13px; color: var(--text-2); }

.table-card {
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  box-shadow: var(--shadow);
}

.law-name { font-weight: 500; }

.law-form { padding: 0 var(--sp-sm); }

/* 查看全文弹窗 */
.law-fulltext-hint {
  font-size: 12.5px;
  color: var(--text-2);
  margin-bottom: var(--sp-sm);
}
.law-fulltext {
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 66vh;
  overflow-y: auto;
  font-size: 13.5px;
  line-height: 1.85;
  color: var(--text);
  background: #FAFBFD;
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  padding: var(--sp-md);
  min-height: 120px;
}
.law-fulltext .law-pdf { width: 100%; height: 64vh; display: block; }
.law-fulltext .law-doc { white-space: normal; }
.law-fulltext .law-doc :deep(p) { margin: 0 0 8px; }
.law-fulltext .law-doc :deep(h1),
.law-fulltext .law-doc :deep(h2),
.law-fulltext .law-doc :deep(h3) { font-weight: 600; margin: 14px 0 8px; }
.law-fulltext .law-doc :deep(table) { border-collapse: collapse; width: 100%; margin: 8px 0; }
.law-fulltext .law-doc :deep(td),
.law-fulltext .law-doc :deep(th) { border: 1px solid var(--border); padding: 4px 8px; }
.law-fulltext .law-pre { margin: 0; white-space: pre-wrap; word-break: break-word; font-family: inherit; }

.upload-dragger { width: 100%; }
.upload-dragger :deep(.el-upload-dragger) { padding: var(--sp-lg); }
.upload-icon {
  font-size: 40px;
  color: var(--text-3);
  margin-bottom: var(--sp-sm);
}
.upload-hint {
  font-size: 13px;
  color: var(--text-2);
}
.upload-hint em {
  color: var(--primary);
  font-style: normal;
}
.upload-tip {
  font-size: 12px;
  color: var(--text-3);
  margin-top: 4px;
  text-align: center;
}
</style>
