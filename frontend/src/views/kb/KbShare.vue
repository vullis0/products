<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { SHARE_DEPTS } from '../../mock/kb.js'
import { useAuthStore } from '../../stores/auth.js'
import {
  createSharedMaterialProject,
  deleteKb,
  deleteSharedMaterialProject,
  getKb,
  getKbContent,
  getKbFile,
  getSharedMaterialProjects,
  updateSharedMaterial,
  updateSharedMaterialProject,
  uploadKb,
} from '../../api/index.js'

const auth = useAuthStore()
const tableData = ref([])
const projects = ref([])
const loading = ref(false)
const activeScope = ref('all')
const keyword = ref('')

function normalizeItem(row) {
  return {
    id: row.id,
    name: row.name,
    dept: row.department || row.meta || '—',
    type: row.category || '其他',
    projectId: row.project_id ?? null,
    projectName: row.project_name || '',
    tags: Array.isArray(row.tags) ? row.tags : [],
    uploadedBy: row.uploaded_by || '',
    uploadTime: (row.uploaded_at || '').slice(0, 10) || '—',
    size: formatSize(row.file_size),
  }
}

function formatSize(value) {
  const bytes = Number(value || 0)
  if (!bytes) return '—'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

async function load() {
  loading.value = true
  try {
    const [rows, projectRows] = await Promise.all([
      getKb('share'),
      getSharedMaterialProjects(),
    ])
    tableData.value = rows.map(normalizeItem)
    projects.value = projectRows
  } catch (error) {
    ElMessage.error('加载资料共享库失败：' + error.message)
  } finally {
    loading.value = false
  }
}

const unassignedCount = computed(() => tableData.value.filter(row => row.projectId == null).length)
const ownProjects = computed(() => projects.value.filter(project => project.editable))
const departmentOptions = computed(() => (
  [...new Set([auth.user?.org, ...SHARE_DEPTS].filter(Boolean))]
))
const activeProjectId = computed(() => (
  activeScope.value.startsWith('project:')
    ? Number(activeScope.value.slice('project:'.length))
    : null
))
const activeProject = computed(() => (
  projects.value.find(project => project.id === activeProjectId.value) || null
))
const scopeTitle = computed(() => {
  if (activeScope.value === 'unassigned') return '未归项目'
  return activeProject.value?.name || '全部资料'
})
const filteredRows = computed(() => {
  let rows = tableData.value
  if (activeScope.value === 'unassigned') {
    rows = rows.filter(row => row.projectId == null)
  } else if (activeProjectId.value != null) {
    rows = rows.filter(row => row.projectId === activeProjectId.value)
  }
  const term = keyword.value.trim().toLocaleLowerCase()
  if (!term) return rows
  return rows.filter(row => [
    row.name,
    row.dept,
    row.projectName,
    ...row.tags,
  ].some(value => String(value || '').toLocaleLowerCase().includes(term)))
})

onMounted(load)

const projectDialogVisible = ref(false)
const projectEditingId = ref(null)
const projectSubmitting = ref(false)
const uploadProjectTargetUid = ref(null)
const projectForm = reactive({ name: '' })

function openProjectDialog(project = null, uploadTargetUid = null) {
  projectEditingId.value = project?.id ?? null
  projectForm.name = project?.name || ''
  uploadProjectTargetUid.value = project ? null : uploadTargetUid
  projectDialogVisible.value = true
}

async function submitProject() {
  const name = projectForm.name.trim()
  if (!name) {
    ElMessage.warning('请输入项目名称')
    return
  }
  projectSubmitting.value = true
  try {
    let saved
    if (projectEditingId.value != null) {
      saved = await updateSharedMaterialProject(projectEditingId.value, name)
      ElMessage.success('项目名称已保存')
    } else {
      saved = await createSharedMaterialProject(name)
      if (uploadProjectTargetUid.value != null) {
        const item = uploadFiles.value.find(file => file.uid === uploadProjectTargetUid.value)
        if (item) item.projectId = saved.id
      } else {
        activeScope.value = `project:${saved.id}`
      }
      ElMessage.success('项目已创建')
    }
    projectDialogVisible.value = false
    await load()
  } catch (error) {
    ElMessage.error('项目保存失败：' + error.message)
  } finally {
    projectSubmitting.value = false
  }
}

async function removeProject(project) {
  try {
    const count = Number(project.material_count || 0)
    await ElMessageBox.confirm(
      count
        ? `删除项目“${project.name}”后，其中 ${count} 份资料将移至“未归项目”。`
        : `确认删除空项目“${project.name}”？`,
      '删除项目',
      { type: 'warning', confirmButtonText: '删除项目', cancelButtonText: '取消' },
    )
    await deleteSharedMaterialProject(project.id)
    if (activeProjectId.value === project.id) activeScope.value = 'unassigned'
    ElMessage.success(count ? '项目已删除，资料已移至未归项目' : '项目已删除')
    await load()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error('项目删除失败：' + (error.message || error))
    }
  }
}

const uploadDialogVisible = ref(false)
const uploading = ref(false)
const uploadKey = ref(0)
const uploadRef = ref(null)
const uploadFiles = ref([])
const uploadedCount = ref(0)
const uploadForm = reactive({
  dept: '',
})
const uploadProgress = computed(() => `${uploadedCount.value}/${uploadFiles.value.length}`)

async function openUpload() {
  uploadForm.dept = auth.user?.org || ''
  uploadFiles.value = []
  uploadedCount.value = 0
  uploadKey.value += 1
  uploadDialogVisible.value = true
  await nextTick()
  uploadRef.value?.clearFiles()
}

function handleFileChange(file) {
  if (!file.raw || uploadFiles.value.some(item => item.uid === file.uid)) return
  uploadFiles.value.push({
    uid: file.uid,
    file: file.raw,
    name: file.name,
    type: detectFileType(file.name),
    size: file.size,
    projectId: activeProject.value?.editable ? activeProjectId.value : '',
    tags: [],
    status: 'ready',
    error: '',
  })
}

function detectFileType(filename) {
  const extension = filename.includes('.') ? filename.split('.').pop().toLowerCase() : ''
  return {
    pdf: 'PDF', xlsx: 'Excel', xls: 'Excel', doc: 'Word', docx: 'Word', txt: '其他', md: '其他',
    png: '图片', jpg: '图片', jpeg: '图片', bmp: '图片', tif: '图片', tiff: '图片', webp: '图片',
  }[extension] || '其他'
}

function removeUploadFile(uid) {
  uploadFiles.value = uploadFiles.value.filter(item => item.uid !== uid)
}

async function submitUpload() {
  if (!uploadFiles.value.length) {
    ElMessage.warning('请至少选择一个文件')
    return
  }
  if (uploadFiles.value.some(item => !item.name.trim())) {
    ElMessage.warning('资料名称不能为空')
    return
  }
  if (!uploadForm.dept) {
    ElMessage.warning('请选择所属部门')
    return
  }
  uploading.value = true
  uploadedCount.value = 0
  let successCount = 0
  const failed = []
  try {
    for (const item of uploadFiles.value) {
      item.status = 'uploading'
      item.error = ''
      try {
        item.result = await uploadKb(
          item.file,
          'share',
          item.name.trim(),
          uploadForm.dept,
          {
            projectId: item.projectId === '' ? null : item.projectId,
            tags: item.tags,
          },
        )
        item.status = 'success'
        successCount += 1
      } catch (error) {
        item.status = 'error'
        item.error = error.message || '上传失败'
        failed.push(item)
      } finally {
        uploadedCount.value += 1
      }
    }

    if (successCount) await load()
    if (!failed.length) {
      uploadDialogVisible.value = false
      ElMessage.success(`已完成 ${successCount} 个文件的识别与入库`)
    } else {
      uploadFiles.value = failed
      uploadRef.value?.clearFiles()
      ElMessage.warning(`上传完成：成功 ${successCount} 个，失败 ${failed.length} 个`)
    }
  } finally {
    uploading.value = false
    uploadedCount.value = 0
  }
}

const editDialogVisible = ref(false)
const editSubmitting = ref(false)
const editingMaterial = ref(null)
const editForm = reactive({ projectId: '', tags: [] })
const materialProjectOptions = computed(() => {
  const owner = editingMaterial.value?.uploadedBy || ''
  return projects.value.filter(project => project.created_by === owner)
})

function openMaterialEdit(row) {
  editingMaterial.value = row
  editForm.projectId = row.projectId ?? ''
  editForm.tags = [...row.tags]
  editDialogVisible.value = true
}

async function submitMaterialEdit() {
  if (!editingMaterial.value) return
  editSubmitting.value = true
  try {
    await updateSharedMaterial(editingMaterial.value.id, {
      project_id: editForm.projectId === '' ? null : editForm.projectId,
      tags: editForm.tags,
    })
    editDialogVisible.value = false
    ElMessage.success('资料归属和标签已保存')
    await load()
  } catch (error) {
    ElMessage.error('资料保存失败：' + error.message)
  } finally {
    editSubmitting.value = false
  }
}

const viewVisible = ref(false)
const viewLoading = ref(false)
const viewTitle = ref('')
const viewFormat = ref('text')
const viewHtml = ref('')
const viewText = ref('')
const viewFileUrl = ref('')
let objectUrl = ''

function clearObjectUrl() {
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = ''
  viewFileUrl.value = ''
}

onBeforeUnmount(clearObjectUrl)

async function handleView(row) {
  clearObjectUrl()
  viewTitle.value = row.name
  viewFormat.value = 'text'
  viewHtml.value = ''
  viewText.value = ''
  viewLoading.value = true
  viewVisible.value = true
  try {
    const response = await getKbContent(row.id)
    viewFormat.value = response?.format || 'text'
    viewHtml.value = response?.html || ''
    viewText.value = response?.text || ''
    if (['pdf', 'image'].includes(viewFormat.value)) {
      objectUrl = URL.createObjectURL(await getKbFile(row.id))
      viewFileUrl.value = objectUrl
    } else if (viewFormat.value === 'unsupported') {
      viewText.value = '该文件类型暂不支持页面内预览，请下载原件查看。'
    }
  } catch (error) {
    viewVisible.value = false
    ElMessage.error('加载资料失败：' + error.message)
  } finally {
    viewLoading.value = false
  }
}

async function handleDownload(row) {
  try {
    const blob = await getKbFile(row.id)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = row.name
    link.click()
    URL.revokeObjectURL(url)
  } catch (error) {
    ElMessage.error('下载失败：' + error.message)
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除资料《${row.name}》？其检索内容也会一并移除。`,
      '删除资料',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
    await deleteKb(row.id)
    ElMessage.success('资料已删除')
    await load()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error('资料删除失败：' + (error.message || error))
    }
  }
}

function typeTagType(type) {
  return { PDF: '', Excel: 'success', Word: 'warning' }[type] || 'info'
}
</script>

<template>
  <div class="page">
    <div class="toolbar">
      <div class="toolbar-copy">
        <span class="scope-title">{{ scopeTitle }}</span>
        <span class="count-label">{{ filteredRows.length }} 份资料</span>
      </div>
      <div class="toolbar-actions">
        <el-input v-model="keyword" clearable class="search-input" placeholder="搜索名称、部门、项目或标签">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" @click="openUpload">
          <el-icon><Upload /></el-icon>上传资料
        </el-button>
      </div>
    </div>

    <div class="library-shell">
      <aside class="project-pane">
        <div class="project-pane-head">
          <span>资料项目</span>
          <el-tooltip content="新建项目" placement="top">
            <el-button text circle aria-label="新建项目" @click="openProjectDialog()">
              <el-icon><Plus /></el-icon>
            </el-button>
          </el-tooltip>
        </div>

        <button class="folder-row" :class="{ active: activeScope === 'all' }" @click="activeScope = 'all'">
          <el-icon><Files /></el-icon>
          <span class="folder-name">全部资料</span>
          <span class="folder-count">{{ tableData.length }}</span>
        </button>
        <button class="folder-row" :class="{ active: activeScope === 'unassigned' }" @click="activeScope = 'unassigned'">
          <el-icon><Document /></el-icon>
          <span class="folder-name">未归项目</span>
          <span class="folder-count">{{ unassignedCount }}</span>
        </button>

        <div class="project-divider"></div>
        <div class="project-list">
          <button
            v-for="project in projects"
            :key="project.id"
            class="folder-row project-row"
            :class="{ active: activeScope === `project:${project.id}`, 'has-actions': project.editable }"
            @click="activeScope = `project:${project.id}`"
          >
            <el-icon><Folder /></el-icon>
            <span class="folder-name" :title="`${project.name} · ${project.created_by}`">{{ project.name }}</span>
            <span class="folder-count">{{ project.material_count }}</span>
            <span v-if="project.editable" class="folder-actions">
              <el-tooltip content="重命名" placement="top">
                <el-button text circle aria-label="重命名项目" @click.stop="openProjectDialog(project)">
                  <el-icon><EditPen /></el-icon>
                </el-button>
              </el-tooltip>
              <el-tooltip content="删除项目" placement="top">
                <el-button text circle aria-label="删除项目" @click.stop="removeProject(project)">
                  <el-icon><Delete /></el-icon>
                </el-button>
              </el-tooltip>
            </span>
          </button>
          <div v-if="!projects.length" class="project-empty">暂无项目</div>
        </div>
      </aside>

      <main class="material-pane">
        <el-table :data="filteredRows" v-loading="loading" stripe height="100%" style="width:100%">
          <el-table-column prop="name" label="资料名称" min-width="220" show-overflow-tooltip>
            <template #default="{ row }"><span class="doc-name">{{ row.name }}</span></template>
          </el-table-column>
          <el-table-column prop="projectName" label="所属项目" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.projectName" class="project-cell"><el-icon><Folder /></el-icon>{{ row.projectName }}</span>
              <span v-else class="muted">未归项目</span>
            </template>
          </el-table-column>
          <el-table-column label="标签" min-width="180">
            <template #default="{ row }">
              <div v-if="row.tags.length" class="tag-list">
                <el-tag v-for="tag in row.tags.slice(0, 3)" :key="tag" size="small" effect="plain">{{ tag }}</el-tag>
                <el-tooltip v-if="row.tags.length > 3" :content="row.tags.slice(3).join('、')" placement="top">
                  <span class="more-tags">+{{ row.tags.length - 3 }}</span>
                </el-tooltip>
              </div>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column prop="dept" label="所属部门" min-width="130" show-overflow-tooltip />
          <el-table-column prop="type" label="类型" width="82" align="center">
            <template #default="{ row }">
              <el-tag :type="typeTagType(row.type)" size="small" effect="plain">{{ row.type }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="size" label="大小" width="82" align="right" />
          <el-table-column prop="uploadTime" label="上传时间" width="105" />
          <el-table-column label="操作" width="196" align="center" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="handleView(row)">查看</el-button>
              <el-button link type="primary" size="small" @click="handleDownload(row)">下载</el-button>
              <el-button link type="primary" size="small" @click="openMaterialEdit(row)">编辑</el-button>
              <el-button link type="danger" size="small" @click="handleDelete(row)">删除</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty :description="keyword ? '没有匹配的资料' : '当前文件夹暂无资料'" :image-size="72" />
          </template>
        </el-table>
      </main>
    </div>

    <el-dialog
      v-model="uploadDialogVisible"
      title="上传共享资料"
      width="min(920px, calc(100vw - 24px))"
      :close-on-click-modal="false"
      :close-on-press-escape="!uploading"
      :show-close="!uploading"
      top="4vh"
    >
      <div class="batch-upload-body">
        <div class="file-picker-item">
          <el-upload
            :key="uploadKey"
            ref="uploadRef"
            :auto-upload="false"
            :on-change="handleFileChange"
            :show-file-list="false"
            :disabled="uploading"
            accept=".pdf,.xlsx,.xls,.doc,.docx,.txt,.md,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp"
            multiple
            drag
            class="upload-dragger"
          >
            <el-icon class="upload-icon"><UploadFilled /></el-icon>
            <div class="upload-hint">拖拽多个文件到此处，或 <em>选择文件</em></div>
            <template #tip><div class="upload-tip">支持 PDF、Word、Excel、文本和图片，单个文件不超过 50 MB</div></template>
          </el-upload>
        </div>

        <section v-if="uploadFiles.length" class="upload-queue" data-testid="shared-upload-queue">
          <div class="queue-head">
            <span>待上传文件</span>
            <span>{{ uploadFiles.length }} 个</span>
          </div>
          <div
            v-for="item in uploadFiles"
            :key="item.uid"
            class="queue-item"
            :class="`is-${item.status}`"
            data-testid="shared-upload-item"
          >
            <div class="queue-file-head">
              <el-icon><Document /></el-icon>
              <span class="queue-file-name" :title="item.file.name">{{ item.file.name }}</span>
              <el-tag size="small" effect="plain" :type="typeTagType(item.type)">{{ item.type }}</el-tag>
              <span class="queue-file-size">{{ formatSize(item.size) }}</span>
              <span v-if="item.status === 'uploading'" class="queue-status">上传中</span>
              <span v-else-if="item.status === 'success'" class="queue-status success">已完成</span>
              <span v-else-if="item.status === 'error'" class="queue-status error" :title="item.error">{{ item.error }}</span>
              <el-tooltip v-if="!uploading" content="移除文件" placement="top">
                <el-button
                  text
                  circle
                  class="queue-remove"
                  aria-label="移除文件"
                  @click="removeUploadFile(item.uid)"
                >
                  <el-icon><Close /></el-icon>
                </el-button>
              </el-tooltip>
            </div>

            <div class="queue-fields">
              <div class="queue-field">
                <span class="queue-field-label">资料名称</span>
                <el-input
                  v-model="item.name"
                  maxlength="200"
                  :disabled="uploading"
                  :aria-label="`${item.file.name}的资料名称`"
                />
              </div>
              <div class="queue-field">
                <span class="queue-field-label">所属项目</span>
                <div class="queue-project-select">
                  <el-select
                    v-model="item.projectId"
                    :disabled="uploading"
                    placeholder="未归项目"
                    data-testid="shared-upload-project"
                    style="width:100%"
                  >
                    <el-option label="未归项目" value="" />
                    <el-option v-for="project in ownProjects" :key="project.id" :label="project.name" :value="project.id" />
                  </el-select>
                  <el-tooltip content="新建项目" placement="top">
                    <el-button
                      :disabled="uploading"
                      aria-label="新建项目"
                      @click="openProjectDialog(null, item.uid)"
                    >
                      <el-icon><Plus /></el-icon>
                    </el-button>
                  </el-tooltip>
                </div>
              </div>
              <div class="queue-field">
                <span class="queue-field-label">资料标签</span>
                <el-select
                  v-model="item.tags"
                  multiple
                  filterable
                  allow-create
                  default-first-option
                  :multiple-limit="12"
                  :disabled="uploading"
                  placeholder="添加标签"
                  data-testid="shared-upload-tags"
                  style="width:100%"
                />
              </div>
            </div>
          </div>
        </section>

        <el-form label-position="top" class="batch-common-form">
          <el-form-item label="所属部门" required>
            <el-select v-model="uploadForm.dept" filterable placeholder="请选择部门" style="width:100%">
              <el-option v-for="dept in departmentOptions" :key="dept" :label="dept" :value="dept" />
            </el-select>
          </el-form-item>
        </el-form>
      </div>
      <template #footer>
        <el-button :disabled="uploading" @click="uploadDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="uploading" :disabled="!uploadFiles.length" @click="submitUpload">
          {{ uploading ? `正在上传 ${uploadProgress}` : `上传 ${uploadFiles.length} 个文件` }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="editDialogVisible"
      :title="`整理资料 · ${editingMaterial?.name || ''}`"
      width="min(500px, calc(100vw - 24px))"
      :close-on-click-modal="false"
    >
      <el-form label-width="86px" class="material-form">
        <el-form-item label="所属项目">
          <el-select v-model="editForm.projectId" style="width:100%">
            <el-option label="未归项目" value="" />
            <el-option v-for="project in materialProjectOptions" :key="project.id" :label="project.name" :value="project.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="资料标签">
          <el-select
            v-model="editForm.tags"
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
      <template #footer>
        <el-button @click="editDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="editSubmitting" @click="submitMaterialEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="projectDialogVisible"
      :title="projectEditingId == null ? '新建资料项目' : '重命名项目'"
      width="min(430px, calc(100vw - 24px))"
      append-to-body
      :close-on-click-modal="false"
    >
      <el-form label-width="82px" @submit.prevent>
        <el-form-item label="项目名称" required>
          <el-input v-model="projectForm.name" maxlength="80" autofocus @keyup.enter="submitProject" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="projectDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="projectSubmitting" @click="submitProject">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="viewVisible" :title="viewTitle" width="78%" destroy-on-close @closed="clearObjectUrl">
      <div v-loading="viewLoading" class="share-preview">
        <iframe v-if="viewFormat === 'pdf'" :src="viewFileUrl" class="share-pdf" title="资料预览"></iframe>
        <img v-else-if="viewFormat === 'image'" :src="viewFileUrl" class="share-image" alt="资料预览" />
        <div v-else-if="viewFormat === 'html'" class="share-doc" v-html="viewHtml"></div>
        <pre v-else class="share-text">{{ viewText }}</pre>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { min-width: 0; animation: fade .25s; }
@keyframes fade { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: var(--sp-md); }
.toolbar-copy, .toolbar-actions { display: flex; align-items: center; gap: 12px; min-width: 0; }
.scope-title { overflow: hidden; color: var(--text); font-size: 16px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.count-label { flex-shrink: 0; color: var(--text-3); font-size: 12px; }
.search-input { width: 290px; }
.library-shell { display: grid; grid-template-columns: 224px minmax(0, 1fr); height: min(680px, calc(100vh - 196px)); min-height: 480px; overflow: hidden; border: 1px solid var(--border); border-radius: 6px; background: #fff; box-shadow: var(--shadow); }
.project-pane { min-width: 0; padding: 10px 8px; overflow: hidden; border-right: 1px solid var(--border); background: #F7F9FC; }
.project-pane-head { display: flex; align-items: center; justify-content: space-between; height: 36px; padding: 0 8px 0 10px; color: var(--text-2); font-size: 12px; font-weight: 600; }
.folder-row { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: 8px; width: 100%; min-height: 38px; padding: 6px 10px; border: 0; border-radius: 4px; background: transparent; color: var(--text-2); cursor: pointer; font: inherit; text-align: left; }
.folder-row:hover { background: #EDF2FA; }
.folder-row.active { background: #E5EDFA; color: #174E9C; font-weight: 600; }
.folder-row .el-icon { font-size: 16px; }
.folder-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.folder-count { color: var(--text-3); font-size: 11px; font-variant-numeric: tabular-nums; }
.project-divider { height: 1px; margin: 8px 10px; background: var(--border); }
.project-list { max-height: calc(100% - 132px); overflow-y: auto; }
.project-row { grid-template-columns: 18px minmax(0, 1fr) auto; position: relative; }
.project-row.has-actions:hover .folder-count { display: none; }
.folder-actions { display: none; align-items: center; margin: -4px -8px -4px 0; }
.project-row:hover .folder-actions, .project-row:focus-within .folder-actions { display: inline-flex; }
.folder-actions :deep(.el-button) { width: 25px; height: 25px; margin: 0; color: var(--text-3); }
.folder-actions :deep(.el-button:hover) { color: var(--primary); }
.project-empty { padding: 16px 10px; color: var(--text-3); font-size: 12px; text-align: center; }
.material-pane { min-width: 0; min-height: 0; overflow: hidden; }
.material-pane :deep(.el-table) { --el-table-header-bg-color: #F8FAFC; }
.material-pane :deep(.el-table__inner-wrapper::before) { display: none; }
.doc-name { color: var(--text); font-weight: 500; }
.project-cell { display: inline-flex; align-items: center; gap: 5px; min-width: 0; color: var(--text-2); }
.project-cell .el-icon { flex-shrink: 0; color: #A06A18; }
.tag-list { display: flex; align-items: center; gap: 4px; min-width: 0; overflow: hidden; }
.tag-list .el-tag { max-width: 82px; overflow: hidden; text-overflow: ellipsis; }
.more-tags { flex-shrink: 0; color: var(--text-3); font-size: 11px; cursor: default; }
.muted { color: var(--text-3); }
.material-form { padding: 0 var(--sp-sm); }
.project-select-row { display: grid; grid-template-columns: minmax(0, 1fr) 32px; gap: 8px; width: 100%; }
.project-select-row :deep(.el-button) { width: 32px; padding: 0; }
.batch-upload-body { display: grid; gap: 16px; max-height: calc(92vh - 156px); padding-right: 4px; overflow-y: auto; }
.file-picker-item { min-width: 0; }
.upload-dragger { width: 100%; }
.upload-dragger :deep(.el-upload), .upload-dragger :deep(.el-upload-dragger) { width: 100%; }
.upload-dragger :deep(.el-upload-dragger) { padding: 20px; }
.upload-icon { margin-bottom: 6px; color: var(--text-3); font-size: 36px; }
.upload-hint { color: var(--text-2); font-size: 13px; }
.upload-hint em { color: var(--primary); font-style: normal; }
.upload-tip { margin-top: 4px; color: var(--text-3); font-size: 12px; text-align: center; }
.upload-queue { min-width: 0; border-top: 1px solid var(--border); }
.queue-head { display: flex; align-items: center; justify-content: space-between; min-height: 38px; color: var(--text-2); font-size: 12px; font-weight: 600; }
.queue-head span:last-child { color: var(--text-3); font-weight: 400; font-variant-numeric: tabular-nums; }
.queue-item { min-width: 0; padding: 13px 0 15px; border-top: 1px solid var(--border); }
.queue-item:first-of-type { border-top: 0; }
.queue-item.is-error { border-left: 3px solid var(--danger); padding-left: 10px; }
.queue-file-head { display: grid; grid-template-columns: 18px minmax(120px, 1fr) auto auto minmax(0, auto) 30px; align-items: center; gap: 8px; min-height: 30px; color: var(--text-2); }
.queue-file-head > .el-icon { color: var(--text-3); font-size: 16px; }
.queue-file-name { overflow: hidden; color: var(--text); font-size: 13px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.queue-file-size { color: var(--text-3); font-size: 11px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.queue-status { overflow: hidden; color: var(--primary); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.queue-status.success { color: var(--success); }
.queue-status.error { color: var(--danger); }
.queue-remove { width: 28px; height: 28px; margin: 0; color: var(--text-3); }
.queue-fields { display: grid; grid-template-columns: minmax(190px, 1.2fr) minmax(180px, .9fr) minmax(200px, 1fr); gap: 12px; margin-top: 10px; padding-left: 26px; }
.queue-field { min-width: 0; }
.queue-field-label { display: block; margin-bottom: 5px; color: var(--text-3); font-size: 11px; }
.queue-project-select { display: grid; grid-template-columns: minmax(0, 1fr) 32px; gap: 6px; min-width: 0; }
.queue-project-select :deep(.el-button) { width: 32px; padding: 0; }
.batch-common-form { max-width: 360px; }
.batch-common-form :deep(.el-form-item) { margin-bottom: 0; }
.batch-common-form :deep(.el-form-item__label) { padding-bottom: 5px; color: var(--text-2); font-size: 12px; }
.share-preview { min-height: 180px; max-height: 70vh; overflow: auto; border: 1px solid var(--border); background: #FAFBFD; }
.share-pdf { display: block; width: 100%; height: 68vh; border: 0; }
.share-image { display: block; max-width: 100%; margin: 0 auto; }
.share-doc { padding: var(--sp-md); line-height: 1.8; }
.share-text { margin: 0; padding: var(--sp-md); white-space: pre-wrap; word-break: break-word; font-family: inherit; }
@media (max-width: 900px) {
  .toolbar { align-items: stretch; flex-direction: column; }
  .toolbar-actions { width: 100%; }
  .search-input { flex: 1; width: auto; }
  .library-shell { grid-template-columns: 1fr; height: auto; min-height: 0; overflow: visible; }
  .project-pane { overflow-x: auto; border-right: 0; border-bottom: 1px solid var(--border); white-space: nowrap; }
  .project-pane-head { display: none; }
  .project-pane > .folder-row, .project-list, .project-row { display: inline-grid; width: auto; }
  .project-list { max-height: none; overflow: visible; }
  .project-divider, .folder-actions, .project-empty { display: none; }
  .project-row:hover .folder-count { display: inline; }
  .material-pane { height: 520px; }
}
@media (max-width: 560px) {
  .toolbar-actions { align-items: stretch; flex-direction: column; }
  .toolbar-actions :deep(.el-button) { width: 100%; }
  .search-input { width: 100%; }
  .batch-upload-body { max-height: calc(96vh - 156px); }
  .upload-dragger :deep(.el-upload-dragger) { padding: 14px 10px; }
  .upload-icon { font-size: 30px; }
  .upload-tip { padding: 0 8px; line-height: 1.5; }
  .queue-file-head { grid-template-columns: 18px minmax(0, 1fr) auto 28px; gap: 6px; }
  .queue-file-size, .queue-status { grid-column: 2 / 4; }
  .queue-file-size + .queue-status { grid-column: 2 / 4; }
  .queue-remove { grid-column: 4; grid-row: 1; }
  .queue-fields { grid-template-columns: minmax(0, 1fr); gap: 10px; padding-left: 0; }
  .batch-common-form { max-width: none; }
}
</style>
