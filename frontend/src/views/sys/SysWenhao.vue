<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getWenhao, createWenhao, updateWenhao, deleteWenhao, getOrgDirectory } from '@/api/index.js'

const rows = ref([])
const loading = ref(false)
const kw = ref('')

// 机构简称级联：一级=机构类型（工作部门/直属机构/乡镇），二级=机构简称，数据来自机构名录
const CAT_ORDER = [
  { key: '工作部门', label: '县政府工作部门' },
  { key: '直属机构', label: '县政府直属机构' },
  { key: '乡镇', label: '乡镇人民政府' },
]
const orgCascader = ref([])
const orgById = ref({})
async function loadOrgs() {
  try {
    const list = await getOrgDirectory()
    orgById.value = Object.fromEntries(list.map(o => [String(o.id), o]))
    orgCascader.value = CAT_ORDER
      .map(c => ({
        value: c.key, label: c.label,
        children: list.filter(o => o.type === c.key).map(o => ({ value: o.id, label: o.short || o.name })),
      }))
      .filter(g => g.children.length)
  } catch { /* 拉取失败不阻断 */ }
}

async function load() {
  loading.value = true
  try { rows.value = await getWenhao(kw.value) }
  catch (e) { ElMessage.error('加载文号失败：' + e.message) }
  finally { loading.value = false }
}
onMounted(() => { load(); loadOrgs() })

function onSearch() { load() }
function onReset() { kw.value = ''; load() }

// ── 新增 / 编辑弹窗 ──
const dlgVisible = ref(false)
const dlgMode = ref('new')
const formRef = ref(null)
const form = reactive({ id: null, no: '', org_id: null, org: '', alias: '' })
const rules = {
  org_id: [{ required: true, message: '请选择机构（类型 → 简称）', trigger: 'change' }],
  no: [{ required: true, message: '请输入文号，如 泰依复〔2026〕', trigger: 'blur' }],
}
// 选中机构简称 → 同步别名；若该机构已有文号，提醒并转为编辑该文号（机构置灰）
function onOrgPick(orgId) {
  const selected = orgById.value[String(orgId)]
  form.org = selected?.name || ''
  form.alias = selected?.short || ''
  if (dlgMode.value !== 'new') return
  const exist = rows.value.find(r =>
    (r.org_id != null && String(r.org_id) === String(orgId)) || r.org === form.org
  )
  if (exist) {
    ElMessageBox.confirm(
      `机构「${form.alias || form.org}」已存在文号「${exist.no}」，是否切换为编辑该文号？`,
      '文号已存在',
      { confirmButtonText: '编辑该文号', cancelButtonText: '重新选择', type: 'warning' }
    ).then(() => {
      // 转编辑：带入已存在文号，机构置灰
      dlgMode.value = 'edit'
      Object.assign(form, { ...exist })
    }).catch(() => {
      // 重新选择：清空机构
      form.org_id = null; form.org = ''; form.alias = ''
    })
  }
}

function openNew() {
  dlgMode.value = 'new'
  Object.assign(form, { id: null, no: '', org_id: null, org: '', alias: '' })
  dlgVisible.value = true
}
function openEdit(row) {
  dlgMode.value = 'edit'
  Object.assign(form, { ...row })
  dlgVisible.value = true
}

const saving = ref(false)
async function submit() {
  await formRef.value.validate()
  saving.value = true
  try {
    const payload = { no: form.no, org_id: form.org_id, org: form.org, alias: form.alias }
    if (dlgMode.value === 'new') await createWenhao(payload)
    else await updateWenhao(form.id, payload)
    ElMessage.success(dlgMode.value === 'new' ? '新增文号成功' : '已保存')
    dlgVisible.value = false
    await load()
  } catch (e) { ElMessage.error('保存失败：' + e.message) }
  finally { saving.value = false }
}

function onDelete(row) {
  ElMessageBox.confirm(`确认删除文号「${row.no}」？`, '删除文号',
    { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' })
    .then(async () => {
      try { await deleteWenhao(row.id); ElMessage.success('已删除'); await load() }
      catch (e) { ElMessage.error('删除失败：' + e.message) }
    }).catch(() => {})
}
</script>

<template>
  <div class="page">

    <el-card shadow="never" class="main-card" v-loading="loading">
      <div class="card-toolbar">
        <div class="filter">
          <el-input v-model="kw" placeholder="文号 / 机构名称 / 机构别名" clearable
                    size="small" style="width:280px" @keyup.enter="onSearch" @clear="onReset" />
          <el-button size="small" @click="onSearch">查询</el-button>
          <el-button size="small" text @click="onReset">重置</el-button>
          <span class="cnt">共 <b>{{ rows.length }}</b> 条</span>
        </div>
        <el-button type="primary" size="small" @click="openNew">+ 新增文号</el-button>
      </div>

      <el-table :data="rows" border stripe style="width:100%">
        <el-table-column prop="id" label="自增编号" width="96" align="center">
          <template #default="{ row }"><b>{{ row.id }}</b></template>
        </el-table-column>
        <el-table-column prop="no" label="文号" min-width="200">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column prop="org" label="机构名称" min-width="220" />
        <el-table-column prop="alias" label="机构别名" width="140">
          <template #default="{ row }"><el-tag size="small" type="info" effect="plain">{{ row.alias || '—' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="140" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="onDelete(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>未找到匹配的文号</template>
      </el-table>
    </el-card>

    <!-- 新增 / 编辑弹窗 -->
    <el-dialog
      v-model="dlgVisible"
      :title="dlgMode === 'new' ? '新增文号' : '编辑文号'"
      width="480px" align-center destroy-on-close
    >
      <el-form :model="form" :rules="rules" ref="formRef" label-width="88px">
        <el-form-item label="机构简称" prop="org_id">
          <el-cascader
            v-model="form.org_id"
            :options="orgCascader"
            :props="{ emitPath: false, expandTrigger: 'hover' }"
            @change="onOrgPick"
            :disabled="dlgMode === 'edit'"
            placeholder="请选择机构（机构类型 → 机构简称）"
            style="width:100%"
            filterable clearable
          />
        </el-form-item>
        <el-form-item label="文号" prop="no"><el-input v-model="form.no" placeholder="如 泰依复〔2026〕" /></el-form-item>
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

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }
.card-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--sp-md); gap: 12px; }
.filter { display: flex; align-items: center; gap: 8px; }
.cnt { font-size: 12px; color: var(--text-3); margin-left: 6px; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; color: var(--text); }
.foot-note { margin-top: 14px; font-size: 12px; color: var(--text-3); }
</style>
