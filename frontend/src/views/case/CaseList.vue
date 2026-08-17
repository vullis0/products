<script setup>
import { reactive, ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import {
  downloadAllCaseExternalLetters,
  downloadPackage,
  getCases,
  getCaseCounts,
  startCaseAnalysis,
} from '../../api/index.js'
import { useAuthStore } from '../../stores/auth.js'
import { confirmReplyDownload } from '../../utils/replyDownload.js'
import { deadlineStatus } from '../../utils/deadlineStatus.js'
import ResponseDocumentDialog from '../../components/ResponseDocumentDialog.vue'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const responseDocumentVisible = ref(false)
const responseDocumentCaseId = ref('')
function openResponseDocument(row) {
  responseDocumentCaseId.value = row.id
  responseDocumentVisible.value = true
}

// ============ 列表状态 ============
const list = ref([])
const listLoading = ref(false)
const downloadingExternalCaseId = ref('')
const downloadingPackageCaseId = ref('')
const tabCounts = reactive({ todo: 0, suspend: 0, done: 0 })
const requestedTab = ['todo', 'suspend', 'done'].includes(String(route.query.tab || ''))
  ? String(route.query.tab)
  : 'todo'
const listTab = ref(requestedTab)
const canOperateTodo = computed(() => auth.can('list.todo', '办理'))   // 待我处理是否可操作
const tabDefs = computed(() => {
  const defs = []
  if (auth.can('list.todo', '查看')) defs.push({ k: 'todo', t: '未办结' })
  if (auth.can('list.suspend', '查看')) defs.push({ k: 'suspend', t: '待外部反馈' })
  if (auth.can('list.done', '查看')) defs.push({ k: 'done', t: '已办结' })
  return defs
})
function ensureVisibleTab() {
  if (!tabDefs.value.some((d) => d.k === listTab.value) && tabDefs.value[0]) {
    listTab.value = tabDefs.value[0].k
  }
}
// 筛选（对齐 xxgk）：业务类型下拉 + 申请主体(姓名/手机号)
const filters = reactive({ cat: '', kw: '' })

// 拉取当前 Tab 的办件列表（切 Tab / 办结后 / 点查询 重拉）——检索由后端按 kw/category 过滤
async function loadList({ silent = false } = {}) {
  if (!silent) listLoading.value = true
  try {
    list.value = await getCases(listTab.value, { kw: filters.kw, category: filters.cat })
  } catch (e) {
    if (!silent) ElMessage.error('加载办件列表失败：' + e.message)
  } finally {
    if (!silent) listLoading.value = false
  }
}

async function loadTabCounts() {
  try {
    const counts = await getCaseCounts({ kw: filters.kw, category: filters.cat })
    for (const tab of tabDefs.value) {
      tabCounts[tab.k] = Number(counts[tab.k] || 0)
    }
  } catch (e) {
    ElMessage.error('加载办件数量失败：' + e.message)
  }
}

function reloadListAndCounts() {
  loadList()
  loadTabCounts()
}

const analysisActive = (row) => ['pending', 'running'].includes(row.aiState)
const analysisStatus = (row) => {
  const state = row.aiState || (row.aiDone ? 'done' : '')
  return {
    pending: { text: '待执行', type: 'info' },
    running: { text: '研判中', type: 'warning' },
    done: { text: '已完成', type: 'success' },
    error: { text: '失败', type: 'danger' },
  }[state] || { text: '未研判', type: 'info' }
}
let analysisPoll = null
let deadlineRefreshTimer = null
function scheduleDeadlineRefresh() {
  if (deadlineRefreshTimer) clearTimeout(deadlineRefreshTimer)
  const nextDay = new Date()
  nextDay.setHours(24, 0, 5, 0)
  deadlineRefreshTimer = setTimeout(async () => {
    if (!listLoading.value) await loadList({ silent: true })
    scheduleDeadlineRefresh()
  }, Math.max(1000, nextDay.getTime() - Date.now()))
}
onMounted(() => {
  ensureVisibleTab(); reloadListAndCounts()
  scheduleDeadlineRefresh()
  analysisPoll = setInterval(() => {
    if (!listLoading.value && list.value.some(analysisActive)) loadList({ silent: true })
  }, 3500)
})
onUnmounted(() => {
  if (analysisPoll) clearInterval(analysisPoll)
  if (deadlineRefreshTimer) clearTimeout(deadlineRefreshTimer)
})
watch(listTab, (tab) => {
  if (route.query.tab !== tab) router.replace({ query: { ...route.query, tab } })
  reloadListAndCounts()
})

const rows = computed(() => {
  // done Tab 取已办结；其余 Tab（todo/suspend）后端已按 Tab 精确返回，客户端不再按状态过滤
  return listTab.value === 'done'
    ? list.value.filter((c) => c.status === '已办结')
    : list.value.slice()
})
function externalLetterCount(row) {
  return Number(row.assistLetterCount || 0) + (row.hasThirdPartyLetter ? 1 : 0)
}
async function downloadAllExternalLettersForCase(row) {
  const count = externalLetterCount(row)
  if (!count || downloadingExternalCaseId.value) return
  downloadingExternalCaseId.value = row.id
  try {
    await downloadAllCaseExternalLetters(row.id)
    ElMessage.success(`已下载该受理的 ${count} 份外部函件`)
  } catch (error) {
    ElMessage.error(`下载该受理全部函件失败：${error.message}`)
  } finally {
    downloadingExternalCaseId.value = ''
  }
}

async function downloadCasePackage(row) {
  if (!row.id || downloadingPackageCaseId.value) return
  if (!(await confirmReplyDownload())) return
  downloadingPackageCaseId.value = row.id
  try {
    await downloadPackage(row.id)
    ElMessage.success('办结材料已打包下载')
  } catch (error) {
    ElMessage.error(`打包下载失败：${error.message || '请重试'}`)
  } finally {
    downloadingPackageCaseId.value = ''
  }
}

// 业务类型下拉选项：固定类别（与后端 _CATEGORY_KW 同口径），不随过滤结果收缩
const catOptions = ['征地补偿', '宅基地', '土地出让', '工程建设', '生态环境', '信访举报', '其他']

// 收件时间取登记员在收件环节确认的时间，旧数据缺失时才回退记录创建时间。
function intakeTimeText(c) {
  return (c.intakeTime || c.date || '—').replace('T', ' ')
}

function resetFilters() {
  filters.cat = ''
  filters.kw = ''
  reloadListAndCounts()   // 清条件重拉后端全量（当前 tab + 机构范围）
}
// 点查询：把条件作为参数交后端过滤后重拉（不再纯客户端 filter）
function doQuery() {
  reloadListAndCounts()
}

// 截止时间：显示到时分秒（yyyy-MM-dd HH:mm:ss），与收件时间列格式一致；截止日期件补当日末 23:59:59
function dueDateTime(c) {
  const d = (c.due || '').trim()
  if (!d) return '—'
  return d.length <= 10 ? `${d} 23:59:59` : d.replace('T', ' ')
}

// ============ 办件级 AI 研判 ============
async function fireAssist(c) {
  if (analysisActive(c)) return
  const previousState = c.aiState
  c.aiState = 'pending'
  try {
    const result = await startCaseAnalysis(c.id)
    c.aiRunNo = result.run_no || c.aiRunNo
    c.aiDone = false
    ElMessage.success(`${c.id} 已进入 AI 研判队列，可继续办理其他件`)
  } catch (e) {
    c.aiState = previousState
    ElMessage.error('启动 AI 研判失败：' + e.message)
    loadList({ silent: true })
  }
}
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="ts-card">
      <!-- 子 Tab -->
      <el-tabs v-model="listTab" class="list-tabs">
        <el-tab-pane v-for="d in tabDefs" :key="d.k" :name="d.k">
          <template #label>
            <span class="tab-label">{{ d.t }}<span class="tab-count">（{{ tabCounts[d.k] }}）</span></span>
          </template>
        </el-tab-pane>
      </el-tabs>

      <!-- 筛选栏（对齐 xxgk：业务类型 + 申请主体） -->
      <div class="filter-bar">
        <div class="f-item">
          <label>业务类型</label>
          <el-select v-model="filters.cat" placeholder="全部" clearable size="default" style="width: 160px">
            <el-option v-for="c in catOptions" :key="c" :label="c" :value="c" />
          </el-select>
        </div>
        <div class="f-item">
          <label>申请主体</label>
          <el-input v-model="filters.kw" placeholder="姓名 / 手机号" clearable size="default" style="width: 220px" @keyup.enter="doQuery" />
        </div>
        <el-button type="primary" size="default" @click="doQuery">查询</el-button>
        <el-button size="default" plain @click="resetFilters">重置</el-button>
      </div>

      <!-- 办件列表 -->
      <el-table v-loading="listLoading" :data="rows" style="width: 100%" size="default"
                :tooltip-options="{ popperClass: 'ts-cell-tip' }">
        <el-table-column label="受理编号" width="185">
          <template #default="{ row }">
            <span class="mono accept-no" :title="row.id">{{ row.id }}</span>
          </template>
        </el-table-column>
        <el-table-column label="申请主体" min-width="150">
          <template #default="{ row }">
            <b>{{ row.applicant }}</b>
            <!-- 业务类型待人工判定标记 -->
            <div v-if="row.bizTypePending" class="pending-flag">
              <el-tag type="warning" effect="dark" size="small" round>⚠ 待人工判定</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="联系方式" width="130">
          <template #default="{ row }">
            <span class="mono">{{ row.phone || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="期限状态" width="172" align="center">
          <template #default="{ row }">
            <el-tag
              :type="deadlineStatus(row).type"
              effect="plain"
              size="small"
              class="deadline-tag"
            >{{ deadlineStatus(row).text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="收件时间" width="180">
          <template #default="{ row }">
            <span class="mono time-cell">{{ intakeTimeText(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="截止时间" width="170">
          <template #default="{ row }">
            <span class="mono time-cell">{{ dueDateTime(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="创建人" width="105">
          <template #default="{ row }">
            <span>{{ row.creator || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="AI研判" width="104" align="center">
          <template #default="{ row }">
            <el-tag :type="analysisStatus(row).type" effect="plain" size="small">
              {{ analysisStatus(row).text }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <div class="operation-actions">
              <el-button size="small" :type="listTab === 'todo' && canOperateTodo ? 'primary' : ''" plain @click="router.push('/case/' + row.id)">
                {{ listTab === 'todo' && canOperateTodo ? '去办理' : '查看' }}
              </el-button>
              <el-button v-if="row.hasResponseDocument" size="small" plain @click.stop="openResponseDocument(row)">
                <el-icon><Document /></el-icon> 查看答复函
              </el-button>
              <el-button
                v-if="listTab === 'done'"
                size="small"
                type="primary"
                plain
                :loading="downloadingPackageCaseId === row.id"
                :disabled="Boolean(downloadingPackageCaseId)"
                @click.stop="downloadCasePackage(row)"
              >
                <el-icon><Files /></el-icon>
                打包下载
              </el-button>
              <el-button
                v-if="listTab === 'suspend' && externalLetterCount(row)"
                size="small"
                plain
                :loading="downloadingExternalCaseId === row.id"
                :disabled="Boolean(downloadingExternalCaseId)"
                @click.stop="downloadAllExternalLettersForCase(row)"
              >
                <el-icon><Download /></el-icon>
                下载全部函件
              </el-button>
              <template v-if="listTab === 'todo' && canOperateTodo">
                <el-button v-if="analysisActive(row)" size="small" plain loading disabled>AI研判中</el-button>
                <el-button v-else size="small" plain @click="fireAssist(row)">
                  <el-icon>
                    <Refresh v-if="row.aiDone" />
                    <MagicStick v-else />
                  </el-icon>
                  {{ row.aiDone ? '重新研判' : '开始研判' }}
                </el-button>
              </template>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <ResponseDocumentDialog
      v-model="responseDocumentVisible"
      :case-id="responseDocumentCaseId"
    />

  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: none; }
}
/* 时间列 */
.time-cell { font-size: 12.5px; color: var(--text-2); font-variant-numeric: tabular-nums; }
.deadline-tag { white-space: nowrap; }
.operation-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.operation-actions :deep(.el-button + .el-button) { margin-left: 0; }

.ts-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.card-h { display: flex; align-items: center; margin-bottom: var(--sp-md); }
.card-h h3 { font-size: 15px; font-weight: 600; }

.list-tabs { margin-bottom: var(--sp-sm); }
.tab-label { display: inline-flex; align-items: baseline; white-space: nowrap; }
.tab-count { font-size: 0.82em; font-variant-numeric: tabular-nums; }

/* 筛选栏 */
.filter-bar {
  display: flex; flex-wrap: wrap; align-items: center;
  gap: var(--sp-md); margin-bottom: var(--sp-md);
  padding-bottom: var(--sp-md); border-bottom: 1px solid var(--border);
}
.f-item { display: flex; align-items: center; gap: 8px; }
.f-item label { font-size: 13px; color: var(--text-2); white-space: nowrap; }

/* 表格单元 */
.pending-flag { margin-top: 4px; }
.rev-line { margin-top: 5px; }
.mono { font-variant-numeric: tabular-nums; color: var(--text); }
.accept-no { font-size: 12.5px; color: var(--primary); font-weight: 600; white-space: nowrap; }
.pending-text { color: var(--text-3); }
.rt-ai { display: inline-flex; align-items: center; gap: 4px; font-size: 12.5px; color: var(--primary-dark); }
.rt-done { font-size: 12.5px; color: var(--text); }
.ai-star { font-size: 12px; color: var(--primary); }




</style>

<!-- 非 scoped：列 hover 提示气泡（申请内容）限宽换行，避免占满整屏宽度 -->
<style>
.el-popper.ts-cell-tip {
  max-width: 380px;
  white-space: normal;
  line-height: 1.7;
  word-break: break-word;
}
</style>
