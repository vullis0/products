<script setup>
// 收件分流列表：疑似需补正 / 疑似不予受理（对齐 xxgk demo 的两个轻量列表页）。
// 一个组件按 props.kind 复用，差异仅在标题/列名/操作文案。数据来自 /api/cases?tab=supplement|reject。
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getCase, getCases, divertReview } from '../../api/index.js'
import ApplicantOriginal from '../../components/ApplicantOriginal.vue'
import { useAuthStore } from '../../stores/auth.js'

const auth = useAuthStore()
// 分流复核是实体法律处置（转办理/出具文书），后端归 list『办理』；此处同口径网关。
const canReview = computed(() => auth.can('list', '办理'))

const props = defineProps({ kind: { type: String, required: true } })

const CONF = {
  supplement: {
    sub: '收件判类研判为「内容指向不明确、疑似需补正」的申请件。人工复核后可转办理或出具补正通知书。',
    reasonCol: '疑似原因（内容指向不明确）',
    empty: '暂无疑似需补正件',
    reviewTitle: '人工复核 · 申请内容指向判定',
    verdict: '系统研判：申请内容指向不够明确，未能确定所需公开的具体信息，疑似需补正。',
    passLabel: '指向明确 · 转办理',
    confirmLabel: '确需补正 · 生成补正通知书',
  },
  reject: {
    sub: '收件判类研判为「疑似不予受理」的申请件（信访举报/重复申请/非本机关等）。人工复核后可转办理或出具不予受理告知书。',
    reasonCol: '疑似不予受理情形',
    empty: '暂无疑似不予受理件',
    reviewTitle: '人工复核 · 是否不予受理',
    verdict: '系统研判：疑似属不予受理情形。',
    passLabel: '不属不予受理 · 转办理',
    confirmLabel: '确需不予受理 · 出具告知书',
  },
}
const conf = computed(() => CONF[props.kind])

const loading = ref(false)
const rows = ref([])
async function load() {
  loading.value = true
  try {
    rows.value = await getCases(props.kind)
  } catch (e) {
    ElMessage.error('加载失败：' + (e.message || e))
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch(() => props.kind, load)   // 补正/不予受理切换时复用组件，需重新拉数

// 查看原件
const viewer = ref(null)
const originalLoadingId = ref('')
async function viewOriginal(row) {
  originalLoadingId.value = row.id
  try {
    viewer.value?.open(await getCase(row.id))
  } catch (e) {
    ElMessage.error('加载申请原件失败：' + (e.message || e))
  } finally {
    originalLoadingId.value = ''
  }
}

// 人工复核
const reviewVisible = ref(false)
const reviewRow = ref(null)
const reviewing = ref(false)
function openReview(row) {
  reviewRow.value = row
  reviewVisible.value = true
}
async function doReview(action) {
  if (!reviewRow.value || reviewing.value) return
  reviewing.value = true
  const id = reviewRow.value.id
  try {
    const res = await divertReview(id, props.kind, action)
    if (action === 'pass') {
      ElMessage.success(`${id} 已转入依申请公开办理`)
    } else {
      ElMessage.success(`已出具《${res.doc_type}》${props.kind === 'reject' ? '，该件办结' : '，待补正到达'}`)
    }
    reviewVisible.value = false
    await load()   // 复核后该件多半离开本列表，刷新
  } catch (e) {
    ElMessage.error('复核失败：' + (e.message || e))
  } finally {
    reviewing.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div class="page-sub">{{ conf.sub }}</div>
    </div>

    <div class="toolbar">
      <span class="count-label">共 {{ rows.length }} 件</span>
    </div>

    <el-card shadow="never" class="table-card">
      <el-table :data="rows" v-loading="loading" stripe style="width:100%">
        <el-table-column type="index" label="编号" width="60" align="center" />
        <el-table-column label="申请主体" min-width="140">
          <template #default="{ row }">
            <b>{{ row.applicant }}</b>
          </template>
        </el-table-column>
        <el-table-column label="申请内容" min-width="300">
          <template #default="{ row }">
            <div class="clip" :title="row.content">
              <span v-if="row.content">{{ row.content }}</span>
              <span v-else class="miss">（申请内容缺失）</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="conf.reasonCol" min-width="240">
          <template #default="{ row }">
            <el-tag :type="kind === 'reject' ? 'info' : 'warning'" size="small" effect="plain">{{ row.divertReason || '—' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="recvDate" label="收件时间" width="120" align="center" />
        <el-table-column label="操作" width="180" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              size="small"
              :loading="originalLoadingId === row.id"
              @click="viewOriginal(row)"
            >查看原件</el-button>
            <el-button v-if="canReview" link type="primary" size="small" @click="openReview(row)">人工复核</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty">{{ conf.empty }}</div>
        </template>
      </el-table>
    </el-card>

    <ApplicantOriginal ref="viewer" />

    <!-- 人工复核弹窗 -->
    <el-dialog v-model="reviewVisible" :title="conf.reviewTitle" width="560px">
      <template v-if="reviewRow">
        <div class="rv-card">
          <div class="rv-head">{{ reviewRow.applicant }}（{{ reviewRow.type }}）</div>
          <div class="rv-lb">申请内容</div>
          <div class="rv-content">
            <span v-if="reviewRow.content">{{ reviewRow.content }}</span>
            <span v-else class="miss">（未填写申请内容）</span>
          </div>
        </div>
        <div class="rv-hint">
          {{ conf.verdict }}
          <div v-if="reviewRow.divertReason" class="rv-reason">
            <el-tag :type="kind === 'reject' ? 'info' : 'warning'" size="small" effect="plain">{{ reviewRow.divertReason }}</el-tag>
          </div>
        </div>
      </template>
      <template #footer>
        <el-button @click="reviewVisible = false">取消</el-button>
        <el-button :loading="reviewing" @click="doReview('pass')">{{ conf.passLabel }}</el-button>
        <el-button type="primary" :loading="reviewing" @click="doReview('confirm')">{{ conf.confirmLabel }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page-head { margin-bottom: var(--sp-lg); }
.page-sub { color: var(--text-2); font-size: 13px; }
.toolbar { display: flex; align-items: center; margin-bottom: var(--sp-md); }
.count-label { color: var(--text-2); font-size: 13px; }
.table-card { border: 1px solid var(--border); border-radius: var(--r-lg); }
.clip { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.miss { color: var(--danger); }
.empty { color: var(--text-3); padding: 28px; font-size: 13px; }

.rv-card { background: var(--bg, #F7F9FE); border: 1px solid var(--border); border-radius: var(--r-md); padding: 14px; }
.rv-head { font-size: 14px; font-weight: 600; color: var(--text); margin-bottom: 8px; }
.rv-lb { font-size: 12px; color: var(--text-3); margin-bottom: 4px; }
.rv-content { font-size: 13px; color: var(--text); line-height: 1.7; }
.rv-hint { margin-top: 14px; font-size: 13px; color: var(--text-2); line-height: 1.7; }
.rv-reason { margin-top: 8px; }
</style>
