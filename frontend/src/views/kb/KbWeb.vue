<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createPublicInfoSource,
  deletePublicInfoSource,
  getPublicInfoSources,
  getPublicInfoSyncStatus,
  startPublicInfoProbe,
  startPublicInfoSync,
  updatePublicInfoSource,
} from '../../api/index.js'

const WEB_CATS = ['主动公开', '财政', '工程', '征地', '政策', '公告', '民生', '其他']
const tableData = ref([])
const loading = ref(false)
const syncState = ref({
  running: false,
  job: null,
  pending_count: 0,
  failure_total: 0,
  failures: [],
  probe: { running: false, status: 'WAITING', error: '', last_checked_at: '', interval_seconds: 120 },
  interval_hours: 24,
  next_run_at: '',
})
const dialogVisible = ref(false)
const failureDialogVisible = ref(false)
const editMode = ref(false)
const editingId = ref(null)
const submitting = ref(false)
const formRef = ref(null)
let pollTimer = null
let observedJob = null

const siteForm = reactive({
  name: '', org: '', alias: '', url: '', category: '', enabled: true,
})
const siteRules = {
  name: [{ required: true, message: '请输入网站名称', trigger: 'blur' }],
  org: [{ required: true, message: '请输入组织机构', trigger: 'blur' }],
  url: [
    { required: true, message: '请输入 URL', trigger: 'blur' },
    { pattern: /^https?:\/\//, message: 'URL 须以 http:// 或 https:// 开头', trigger: 'blur' },
  ],
}

const pendingCount = computed(() => Number(syncState.value.pending_count || 0))
const probe = computed(() => syncState.value.probe || {})
const syncBusy = computed(() => !!syncState.value.running)
const sourceBusy = computed(() => syncBusy.value || !!probe.value.running)
const job = computed(() => syncState.value.job || null)
const failures = computed(() => syncState.value.failures || [])
const failureTotal = computed(() => Number(syncState.value.failure_total || 0))
const progress = computed(() => {
  if (!job.value?.source_total) return 0
  return Math.min(100, Math.round(job.value.source_done / job.value.source_total * 100))
})
const summary = computed(() => {
  if (syncState.value.running) return job.value.message || '正在同步公开信息'
  if (probe.value.running) return '正在检查公开网站是否有新增信息'
  if (pendingCount.value) return `发现 ${pendingCount.value} 条公开信息待同步`
  if (probe.value.status === 'ERROR') return probe.value.error || '公开网站更新检查失败'
  if (probe.value.last_checked_at) return `已是最新 · 最近检查 ${probe.value.last_checked_at}`
  return '正在等待首次更新检查'
})

async function loadSources(silent = false) {
  if (!silent) loading.value = true
  try {
    tableData.value = await getPublicInfoSources()
  } catch (error) {
    if (!silent) ElMessage.error(error.message || '公开信息源加载失败')
  } finally {
    if (!silent) loading.value = false
  }
}

async function refreshStatus(silent = true) {
  try {
    const next = await getPublicInfoSyncStatus()
    const previous = syncState.value
    syncState.value = next
    if (next.probe?.last_checked_at && next.probe.last_checked_at !== previous.probe?.last_checked_at) {
      await loadSources(true)
    }
    if (next.job) {
      const key = `${next.job.id}:${next.job.status}`
      if (observedJob && observedJob !== key && previous.running && !next.running) {
        if (next.job.status === 'COMPLETED') ElMessage.success(next.job.message || '公开信息同步完成')
        else ElMessage.error(next.job.error || '公开信息同步失败')
        await loadSources(true)
      }
      observedJob = key
    }
  } catch (error) {
    if (!silent) ElMessage.error(error.message || '同步状态加载失败')
  }
}

function resetForm() {
  Object.assign(siteForm, {
    name: '', org: '', alias: '', url: '', category: '', enabled: true,
  })
}

function openAdd() {
  editMode.value = false
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

function openEdit(row) {
  editMode.value = true
  editingId.value = row.id
  Object.assign(siteForm, {
    name: row.name,
    org: row.org,
    alias: row.alias,
    url: row.url,
    category: row.category,
    enabled: !!row.enabled,
  })
  dialogVisible.value = true
}

async function submitForm() {
  try {
    await formRef.value.validate()
  } catch {
    return
  }
  submitting.value = true
  try {
    const payload = { ...siteForm }
    if (editMode.value) await updatePublicInfoSource(editingId.value, payload)
    else await createPublicInfoSource(payload)
    dialogVisible.value = false
    ElMessage.success(editMode.value ? '信息源已保存' : '信息源已新增，等待增量同步')
    await loadSources(true)
  } catch (error) {
    ElMessage.error(error.message || '保存失败')
  } finally {
    submitting.value = false
  }
}

async function handleSync() {
  if (syncBusy.value || !pendingCount.value) return
  try {
    await startPublicInfoSync()
    ElMessage.success('增量同步已在后台启动')
    await refreshStatus(false)
    await loadSources(true)
  } catch (error) {
    ElMessage.error(error.message || '启动同步失败')
    await refreshStatus(true)
  }
}

async function handleProbe() {
  if (sourceBusy.value) return
  try {
    await startPublicInfoProbe()
    await refreshStatus(false)
  } catch (error) {
    ElMessage.error(error.message || '启动更新检查失败')
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除「${row.name}」？已进入检索库的公开文档会保留。`,
      '删除信息源',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' },
    )
    await deletePublicInfoSource(row.id)
    ElMessage.success('信息源已删除')
    await loadSources(true)
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error.message || '删除失败')
  }
}

function statusType(status) {
  return { 已收录: 'success', 同步中: 'primary', 失败: 'danger', 待同步: 'warning' }[status] || 'info'
}

function jobType(status) {
  return { RUNNING: 'warning', COMPLETED: 'success', ERROR: 'danger' }[status] || 'info'
}

function jobLabel(status) {
  return { RUNNING: '同步中', COMPLETED: '已完成', ERROR: '失败' }[status] || '未运行'
}

onMounted(async () => {
  await Promise.all([loadSources(), refreshStatus(false)])
  pollTimer = window.setInterval(() => refreshStatus(true), 3000)
})

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer)
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div class="page-sub">统一维护政府公开网站信息源，新增和变化的页面会进入 AI 研判检索库</div>
    </div>

    <section class="sync-panel" :class="{ running: syncState.running }">
      <div class="sync-main">
        <div class="sync-title-row">
          <span class="sync-title">公开信息增量同步</span>
          <el-tag v-if="job" :type="jobType(job.status)" size="small" effect="plain">
            {{ jobLabel(job.status) }}
          </el-tag>
          <span class="schedule">
            每 {{ Math.max(1, Math.round((probe.interval_seconds || 120) / 60)) }} 分钟检查，
            每 {{ syncState.interval_hours }} 小时自动同步
          </span>
        </div>
        <div class="sync-message">{{ summary }}</div>
        <el-progress
          v-if="syncState.running"
          class="sync-progress"
          :percentage="progress"
          :stroke-width="5"
          :show-text="false"
        />
        <div v-if="job" class="sync-metrics">
          <span>栏目 {{ job.source_done }}/{{ job.source_total }}</span>
          <span>处理 {{ job.discovered_count }}</span>
          <span>新增 {{ job.new_count }}</span>
          <span>更新 {{ job.updated_count }}</span>
          <span v-if="job.ignored_count">忽略 {{ job.ignored_count }}</span>
          <el-button
            v-if="failureTotal"
            class="metric-action"
            link
            type="danger"
            size="small"
            @click="failureDialogVisible = true"
          >
            失败 {{ failureTotal }}，查看明细
          </el-button>
          <span v-else-if="job.failed_count">历史失败 {{ job.failed_count }}</span>
        </div>
      </div>
      <el-button
        type="primary"
        :loading="syncBusy || (probe.running && !pendingCount)"
        :disabled="syncBusy || (!pendingCount && (probe.running || probe.status !== 'ERROR'))"
        @click="pendingCount ? handleSync() : handleProbe()"
      >
        <el-icon v-if="!syncBusy && !probe.running"><Refresh /></el-icon>
        {{ syncState.running
          ? '同步执行中'
          : (pendingCount
            ? `立即同步（${pendingCount}）`
            : (probe.running ? '正在检查' : (probe.status === 'ERROR' ? '重新检查' : '立即同步'))) }}
      </el-button>
    </section>

    <div class="toolbar">
      <div class="toolbar-left">
        <span>共 {{ tableData.length }} 个信息源</span>
        <span class="sep">·</span>
        <span :class="{ pending: pendingCount }">待同步 {{ pendingCount }} 个</span>
      </div>
      <el-button type="primary" :disabled="sourceBusy" @click="openAdd">
        <el-icon><Plus /></el-icon>新增网址
      </el-button>
    </div>

    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="tableData" stripe style="width:100%">
        <el-table-column type="index" label="序号" width="56" align="center" />
        <el-table-column prop="name" label="网站名称" min-width="165">
          <template #default="{ row }"><span class="site-name">{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column prop="org" label="组织机构" min-width="150" show-overflow-tooltip />
        <el-table-column prop="alias" label="机构别名" width="80" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.alias" type="info" size="small" effect="plain">{{ row.alias }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="url" label="URL 链接" min-width="250">
          <template #default="{ row }">
            <a :href="row.url" target="_blank" rel="noopener" class="url-link">{{ row.url }}</a>
          </template>
        </el-table-column>
        <el-table-column prop="category" label="分类" width="75" align="center">
          <template #default="{ row }">
            <el-tag type="info" size="small" effect="plain">{{ row.category || '其他' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="last_success_at" label="最近同步" width="145">
          <template #default="{ row }"><span class="time-text">{{ row.last_success_at || '尚未同步' }}</span></template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="85" align="center">
          <template #default="{ row }">
            <el-tooltip :disabled="!row.last_error" :content="row.last_error" placement="top">
              <el-tag :type="row.pending_count ? 'warning' : statusType(row.status)" size="small">
                {{ row.pending_count ? `待同步 ${row.pending_count}` : row.status }}
              </el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :disabled="sourceBusy" @click="openEdit(row)">编辑</el-button>
            <el-button link type="primary" size="small" tag="a" :href="row.url" target="_blank">打开</el-button>
            <el-button link type="danger" size="small" :disabled="sourceBusy" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="dialogVisible" :title="editMode ? '编辑网址' : '新增网址'" width="min(540px, 92vw)" :close-on-click-modal="false">
      <el-form ref="formRef" :model="siteForm" :rules="siteRules" label-width="90px" class="site-form">
        <el-form-item label="网站名称" prop="name">
          <el-input v-model="siteForm.name" placeholder="如：泰顺县人民政府网" maxlength="60" />
        </el-form-item>
        <el-form-item label="组织机构" prop="org">
          <el-input v-model="siteForm.org" placeholder="如：泰顺县人民政府办公室" maxlength="60" />
        </el-form-item>
        <el-form-item label="机构别名">
          <el-input v-model="siteForm.alias" placeholder="如：县府办" maxlength="20" />
        </el-form-item>
        <el-form-item label="URL 链接" prop="url">
          <el-input v-model="siteForm.url" placeholder="https://www.ts.gov.cn/col/col.../index.html" />
        </el-form-item>
        <el-form-item label="分类">
          <el-select v-model="siteForm.category" placeholder="请选择分类" style="width:100%">
            <el-option v-for="category in WEB_CATS" :key="category" :label="category" :value="category" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用同步">
          <el-switch v-model="siteForm.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitForm">{{ editMode ? '保存' : '新增' }}</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="failureDialogVisible"
      title="同步失败明细"
      width="min(720px, 92vw)"
      class="failure-dialog"
    >
      <div class="failure-summary">当前有 {{ failureTotal }} 个页面等待重试</div>
      <div class="failure-list">
        <div v-for="item in failures" :key="item.id" class="failure-item">
          <div class="failure-head">
            <span class="failure-title">{{ item.title || '未命名页面' }}</span>
            <el-tag size="small" type="info" effect="plain">{{ item.source_name }}</el-tag>
          </div>
          <div class="failure-error">{{ item.error || '同步失败' }}</div>
          <div class="failure-foot">
            <span>预计重试 {{ item.retry_at || '下次同步' }}</span>
            <el-link :href="item.url" target="_blank" rel="noopener" type="primary">
              <el-icon><Link /></el-icon>
              打开源页面
            </el-link>
          </div>
        </div>
      </div>
      <div v-if="failureTotal > failures.length" class="failure-more">
        仅展示最近 {{ failures.length }} 条
      </div>
      <template #footer>
        <el-button @click="failureDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { animation: fade .25s; }
@keyframes fade { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
.page-head { margin-bottom: var(--sp-lg); }
.page-sub { color: var(--text-2); font-size: 13px; }
.sync-panel {
  display: flex; align-items: center; justify-content: space-between; gap: 24px;
  margin-bottom: var(--sp-lg); padding: 18px 20px; border: 1px solid #dfe5ef;
  border-left: 4px solid var(--primary); border-radius: 6px; background: #fff;
}
.sync-panel.running { background: #f5f8ff; }
.sync-main { flex: 1; min-width: 0; }
.sync-title-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sync-title { color: var(--text-1); font-size: 16px; font-weight: 600; }
.schedule { color: var(--text-3); font-size: 12px; }
.sync-message { margin-top: 7px; color: var(--text-2); font-size: 13px; }
.sync-progress { max-width: 520px; margin-top: 10px; }
.sync-metrics { display: flex; gap: 16px; flex-wrap: wrap; margin-top: 8px; color: var(--text-3); font-size: 12px; }
.metric-action { min-height: auto; padding: 0; font-size: 12px; }
.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: var(--sp-md); }
.toolbar-left { display: flex; align-items: center; gap: 7px; color: var(--text-2); font-size: 13px; }
.sep, .muted { color: var(--text-3); }
.pending { color: var(--warning); }
.table-card { border: 1px solid var(--border); border-radius: 6px; box-shadow: var(--shadow); }
.site-name { font-weight: 500; }
.url-link { display: block; overflow: hidden; color: var(--primary); font-size: 12.5px; text-decoration: none; text-overflow: ellipsis; white-space: nowrap; }
.url-link:hover { text-decoration: underline; }
.time-text { color: var(--text-2); font-size: 12px; }
.site-form { padding: 0 var(--sp-sm); }
.failure-summary { margin-bottom: 12px; color: var(--text-2); font-size: 13px; }
.failure-list { max-height: 55vh; overflow-y: auto; border-top: 1px solid var(--border); }
.failure-item { padding: 14px 2px; border-bottom: 1px solid var(--border); }
.failure-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.failure-title { min-width: 0; overflow-wrap: anywhere; color: var(--text-1); font-weight: 600; }
.failure-error { margin-top: 7px; overflow-wrap: anywhere; color: var(--danger); font-size: 12px; line-height: 1.55; }
.failure-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 8px; color: var(--text-3); font-size: 12px; }
.failure-foot :deep(.el-link__inner) { gap: 4px; }
.failure-more { margin-top: 10px; color: var(--text-3); font-size: 12px; text-align: center; }
@media (max-width: 760px) {
  .sync-panel { align-items: stretch; flex-direction: column; gap: 14px; }
  .sync-panel :deep(.el-button) { width: 100%; }
  .sync-metrics :deep(.el-button) { width: auto; }
  .toolbar { align-items: stretch; flex-direction: column; }
  .toolbar > :deep(.el-button) { width: 100%; }
  .failure-foot { align-items: flex-start; flex-direction: column; }
}
</style>
