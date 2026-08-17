<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getRiskRules, createRiskRule, updateRiskRule, toggleRiskRule } from '@/api/index.js'

const rules = ref([])
const loading = ref(false)

async function load() {
  loading.value = true
  try { rules.value = await getRiskRules() }
  catch (e) { ElMessage.error('加载风险规则失败：' + e.message) }
  finally { loading.value = false }
}
onMounted(load)

const enabledCount = computed(() => rules.value.filter(r => r.enabled).length)

// ── 标签辅助 ──
const typeTagType = (t) => (t === '舆情' ? 'warning' : 'danger')
const levelTagType = (l) => (l === '高' ? 'danger' : l === '中' ? 'warning' : 'info')
const isHard = (a) => (a || '').includes('硬') || (a || '').includes('阻断')
const scopeLabel = (s) => (s === 'content' ? '正文' : s === 'applicant' ? '申请人' : '—')

// ── 启停（真实 toggle） ──
async function onToggle(row) {
  try {
    const r = await toggleRiskRule(row.id)
    row.enabled = r.enabled
    ElMessage({ type: r.enabled ? 'success' : 'info', message: `规则「${row.name}」已${r.enabled ? '启用' : '停用'}` })
  } catch (e) { ElMessage.error('操作失败：' + e.message) }
}

// ── 新增 / 编辑弹窗（合一） ──
const dlgVisible = ref(false)
const dlgMode = ref('new')
const formRef = ref(null)
const blank = () => ({
  id: null, name: '', rtype: '舆情', computed: false,
  keywords: '', scope_field: 'content', trigger_desc: '', level: '中', action: '软提示'
})
const form = reactive(blank())
const formRules = {
  name: [{ required: true, message: '请输入规则名称', trigger: 'blur' }],
  trigger_desc: [{ required: true, message: '请输入触发条件描述', trigger: 'blur' }],
}
const actionOptions = ['软提示', '软提示 + 待办置顶', '软提示 + 建议按第39条处理', '硬提示', '硬提示 · 阻断出函']

function openNew() {
  dlgMode.value = 'new'
  Object.assign(form, blank())
  dlgVisible.value = true
}
function openEdit(row) {
  dlgMode.value = 'edit'
  Object.assign(form, { ...blank(), ...row })
  dlgVisible.value = true
}

const saving = ref(false)
async function submit() {
  await formRef.value.validate()
  saving.value = true
  try {
    const payload = {
      name: form.name, rtype: form.rtype, trigger_desc: form.trigger_desc,
      level: form.level, action: form.action, computed: form.computed ? 1 : 0,
      keywords: form.computed ? '' : form.keywords,
      scope_field: form.computed ? '' : form.scope_field,
    }
    if (dlgMode.value === 'new') await createRiskRule(payload)
    else await updateRiskRule(form.id, payload)
    ElMessage.success(dlgMode.value === 'new' ? '规则已新增' : '规则已更新')
    dlgVisible.value = false
    await load()
  } catch (e) { ElMessage.error('保存失败：' + e.message) }
  finally { saving.value = false }
}
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="main-card" v-loading="loading">
      <div class="card-toolbar">
        <span class="toolbar-tip">共 {{ rules.length }} 条规则，已启用 {{ enabledCount }} 条</span>
        <el-button type="primary" size="small" @click="openNew">+ 新增规则</el-button>
      </div>

      <el-table :data="rules" border stripe style="width:100%">
        <el-table-column prop="name" label="规则名称" min-width="140" />
        <el-table-column label="风险类型" width="90" align="center">
          <template #default="{ row }"><el-tag :type="typeTagType(row.rtype)" size="small" effect="light">{{ row.rtype }}</el-tag></template>
        </el-table-column>
        <el-table-column label="规则形态" width="94" align="center">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="row.computed ? 'info' : 'primary'">
              {{ row.computed ? '计算型' : '关键词' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="触发条件（敏感词/规则）" min-width="220">
          <template #default="{ row }">
            <span class="trigger-cell" :title="row.trigger_desc">{{ row.trigger_desc }}</span>
            <span v-if="!row.computed && row.keywords" class="kw-line">
              命中{{ scopeLabel(row.scope_field) }}：{{ row.keywords }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="风险等级" width="90" align="center">
          <template #default="{ row }"><el-tag :type="levelTagType(row.level)" size="small">{{ row.level }}</el-tag></template>
        </el-table-column>
        <el-table-column label="处置方式" min-width="180">
          <template #default="{ row }">
            <el-tag :type="isHard(row.action) ? 'danger' : 'warning'" size="small" effect="plain" style="margin-right:6px">
              {{ isHard(row.action) ? '硬提示' : '软提示' }}
            </el-tag>
            <span class="action-detail">{{ row.action }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="80" align="center">
          <template #default="{ row }"><el-tag :type="row.enabled ? 'success' : 'info'" size="small" effect="light">{{ row.enabled ? '启用' : '停用' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="130" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-divider direction="vertical" />
            <el-button link :type="row.enabled ? 'danger' : 'success'" size="small" @click="onToggle(row)">
              {{ row.enabled ? '停用' : '启用' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新增 / 编辑弹窗 -->
    <el-dialog
      v-model="dlgVisible"
      :title="dlgMode === 'new' ? '新增规则' : '编辑规则'"
      width="540px" align-center destroy-on-close
    >
      <el-form :model="form" :rules="formRules" ref="formRef" label-width="100px" style="padding-right:8px">
        <el-form-item label="规则名称" prop="name"><el-input v-model="form.name" placeholder="请输入规则名称" /></el-form-item>
        <el-form-item label="风险类型">
          <el-radio-group v-model="form.rtype">
            <el-radio label="舆情">舆情</el-radio>
            <el-radio label="法律">法律</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="规则形态">
          <el-radio-group v-model="form.computed">
            <el-radio :label="false">关键词命中型</el-radio>
            <el-radio :label="true">计算型（内置）</el-radio>
          </el-radio-group>
        </el-form-item>
        <template v-if="!form.computed">
          <el-form-item label="命中字段">
            <el-radio-group v-model="form.scope_field">
              <el-radio label="content">办件正文</el-radio>
              <el-radio label="applicant">申请人</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="敏感词">
            <el-input v-model="form.keywords" placeholder="逗号分隔，如 举报,检举,投诉" />
          </el-form-item>
        </template>
        <el-form-item label="触发条件" prop="trigger_desc">
          <el-input v-model="form.trigger_desc" type="textarea" :rows="2" placeholder="展示用的规则描述" />
        </el-form-item>
        <el-form-item label="风险等级">
          <el-radio-group v-model="form.level">
            <el-radio label="高">高</el-radio>
            <el-radio label="中">中</el-radio>
            <el-radio label="低">低</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="处置方式">
          <el-select v-model="form.action" style="width:100%">
            <el-option v-for="opt in actionOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlgVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">
          {{ dlgMode === 'new' ? '确定新增' : '保存' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { animation: fade .3s; }
@keyframes fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
.page-head { margin-bottom: var(--sp-lg); }
.page-title { font-size: 20px; font-weight: 600; margin-bottom: var(--sp-xs); }
.page-sub { color: var(--text-2); font-size: 13px; }

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }
.card-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--sp-md); }
.toolbar-tip { font-size: 12px; color: var(--text-3); }

.trigger-cell { display: block; max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; color: var(--text); }
.kw-line { display: block; font-size: 11.5px; color: var(--text-3); margin-top: 2px; }
.action-detail { font-size: 12px; color: var(--text-2); }
</style>
