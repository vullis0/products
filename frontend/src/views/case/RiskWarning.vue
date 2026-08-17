<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getRisks } from '../../api/index.js'

const router = useRouter()

const loading = ref(false)
const rows = ref([])
// 统计卡（高/中风险、今日已扫），优先用后端返回，缺失则按清单前端算
const high = ref(0)
const mid = ref(0)
const scanned = ref(0)

const levelOrder = { 高: 0, 中: 1, 低: 2 }

async function load() {
  loading.value = true
  try {
    const data = await getRisks()
    const items = data.items || []
    rows.value = [...items].sort((a, b) => levelOrder[a.level] - levelOrder[b.level])
    high.value = data.high ?? items.filter((r) => r.level === '高').length
    mid.value = data.mid ?? items.filter((r) => r.level === '中').length
    scanned.value = data.scanned ?? items.length
  } catch (e) {
    ElMessage.error('加载风险预警失败：' + e.message)
  } finally {
    loading.value = false
  }
}

onMounted(load)

const stats = computed(() => [
  { key: '高风险 · 待复核', value: high.value, unit: '项', cls: 'danger' },
  { key: '中风险', value: mid.value, unit: '项', cls: 'warn' },
  { key: '今日已扫描', value: scanned.value, unit: '件', cls: 'plain' },
])

function levelType(l) {
  return l === '高' ? 'danger' : l === '中' ? 'warning' : 'info'
}
function catColor(cat) {
  return cat === '法律'
    ? { bg: '#EEF3FF', fg: 'var(--primary-dark)' }
    : { bg: '#FBF3E4', fg: '#8A6100' }
}

function handleReview(row) {
  // 直通办件详情整页办理台，复核该件
  router.push('/case/' + row.id)
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div class="page-sub">法律与舆情双维度扫描，高风险件人工复核担责</div>
    </div>

    <!-- 扫描 banner -->
    <div class="scan-banner">
      <el-icon class="banner-ic"><Warning /></el-icon>
      <div>
        <b>风险扫描运行中</b>
        <span>每日 08:00 定时全量扫描 + 收件/答复实时触发 · 最近一次扫描：今日 08:00，共扫描 {{ scanned }} 件，命中 {{ rows.length }} 项待复核</span>
      </div>
    </div>

    <!-- 统计卡片 -->
    <div class="stat-row">
      <div v-for="s in stats" :key="s.key" class="stat" :class="s.cls">
        <div class="k">{{ s.key }}</div>
        <div class="v">{{ s.value }}<small> {{ s.unit }}</small></div>
      </div>
    </div>

    <!-- 风险待复核清单 -->
    <el-card shadow="never" class="ts-card">
      <div class="card-h">
        <h3>风险待复核清单</h3>
      </div>
      <el-table v-loading="loading" :data="rows" style="width: 100%">
        <el-table-column prop="id" label="申请件编号" min-width="180">
          <template #default="{ row }">
            <span class="mono">{{ row.id }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="applicant" label="申请人" width="130">
          <template #default="{ row }">
            <b>{{ row.applicant }}</b>
          </template>
        </el-table-column>
        <el-table-column label="风险类型" width="110">
          <template #default="{ row }">
            <span
              class="cat-tag"
              :style="{ background: catColor(row.cat).bg, color: catColor(row.cat).fg }"
              >{{ row.cat }}风险</span
            >
          </template>
        </el-table-column>
        <el-table-column label="等级" width="90">
          <template #default="{ row }">
            <el-tag :type="levelType(row.level)" effect="light" size="small">{{ row.level }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="rule" label="触发规则" min-width="280" show-overflow-tooltip />
        <el-table-column prop="suggest" label="处置建议" min-width="240" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="sub-text">{{ row.suggest }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button size="small" plain @click="handleReview(row)">复核办理</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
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

/* 扫描 banner */
.scan-banner {
  display: flex; align-items: center; gap: 12px;
  padding: 12px 16px; border-radius: var(--r-md);
  background: #FBF3E4; border: 1px solid #F0E1C4;
  border-left: 3px solid var(--warning);
  margin-bottom: var(--sp-lg);
}
.scan-banner .banner-ic { font-size: 22px; color: #8A6100; flex-shrink: 0; }
.scan-banner b { display: block; font-size: 13.5px; color: var(--text); }
.scan-banner span { font-size: 12px; color: var(--text-2); }

/* 统计卡片 */
.stat-row {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--sp-md);
  margin-bottom: var(--sp-lg);
}
.stat {
  border-radius: var(--r-lg);
  padding: var(--sp-lg);
  border: 1px solid #DCE3EE;
  background: #EDF1F7;
}
.stat .k { font-size: 13px; color: var(--text-2); }
.stat .v { font-size: 30px; font-weight: 700; margin-top: 6px; color: #2A3A54; }
.stat .v small { font-size: 14px; font-weight: 400; color: var(--text-3); }
.stat.warn { background: #FBF3E4; border-color: #F0E1C4; }
.stat.warn .v { color: #B9821C; }
.stat.danger { background: #FEEAEA; border-color: #F3C9C9; }
.stat.danger .v { color: #B4433E; }

.ts-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.card-h { display: flex; align-items: center; margin-bottom: var(--sp-md); }
.card-h h3 { font-size: 15px; font-weight: 600; }

.cat-tag {
  display: inline-flex; align-items: center;
  font-size: 12px; padding: 2px 10px; border-radius: var(--r-round);
}
.mono { font-variant-numeric: tabular-nums; color: var(--text); }
.sub-text { color: var(--text-2); }
</style>
