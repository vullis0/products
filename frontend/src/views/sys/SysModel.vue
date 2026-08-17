<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getModels, createModel, updateModel, enableModel, testModel } from '@/api/index.js'

const models = ref([])
const loading = ref(false)

async function load() {
  loading.value = true
  try { models.value = await getModels() }
  catch (e) { ElMessage.error('加载模型列表失败：' + e.message) }
  finally { loading.value = false }
}
onMounted(load)

const enabledCount = computed(() => models.value.filter(m => m.enabled).length)

// ── 启用（互斥，后端置其余为禁用） ──
async function onEnable(row) {
  try {
    await enableModel(row.id)
    // 本地互斥更新，避免整表重拉
    models.value.forEach(m => { m.enabled = (m.id === row.id) })
    ElMessage.success(`已启用「${row.name}」`)
  } catch (e) { ElMessage.error('启用失败：' + e.message) }
}

// ── 测试连接（真实探测，后端 3s 超时） ──
const testingId = ref(null)
async function onTest(row) {
  testingId.value = row.id
  try {
    const r = await testModel(row.id)
    r.ok ? ElMessage.success(`「${row.name}」${r.msg}`) : ElMessage.warning(`「${row.name}」${r.msg}`)
  } catch (e) { ElMessage.error('测试失败：' + e.message) }
  finally { testingId.value = null }
}

// ── 新增 / 编辑配置弹窗 ──
const dlgVisible = ref(false)
const dlgMode = ref('edit')   // 'edit' | 'new'
const formRef = ref(null)
const blank = () => ({
  id: null, name: '', base: '', use: '', deploy: '本地私有化',
  addr: '', model_id: '', api_key: '', temperature: '0.2', timeout: '60'
})
const form = reactive(blank())
const rules = {
  name: [{ required: true, message: '请输入模型名称', trigger: 'blur' }],
  addr: [{ required: true, message: '请输入接口地址', trigger: 'blur' }],
}
const DEPLOYS = ['本地私有化', '私有云', 'API 接入']

function openNew() {
  dlgMode.value = 'new'
  Object.assign(form, blank())
  dlgVisible.value = true
}
function openEdit(row) {
  dlgMode.value = 'edit'
  Object.assign(form, { ...blank(), ...row, api_key: '' })  // 密钥不回填，留空=不修改
  dlgVisible.value = true
}

const saving = ref(false)
async function submit() {
  await formRef.value.validate()
  saving.value = true
  try {
    const payload = {
      name: form.name, base: form.base, use: form.use, deploy: form.deploy,
      addr: form.addr, model_id: form.model_id,
      temperature: form.temperature, timeout: form.timeout,
    }
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    if (dlgMode.value === 'new') await createModel(payload)
    else await updateModel(form.id, payload)
    ElMessage.success(dlgMode.value === 'new' ? '新增对接成功' : '配置已保存')
    dlgVisible.value = false
    await load()
  } catch (e) { ElMessage.error('保存失败：' + e.message) }
  finally { saving.value = false }
}
</script>

<template>
  <div class="page">

    <el-card shadow="never" class="main-card" v-loading="loading">
      <div class="card-toolbar" style="justify-content:flex-start">
        <el-button type="primary" size="small" @click="openNew">+ 新增对接</el-button>
      </div>

      <el-table :data="models" border stripe style="width:100%">
        <el-table-column type="index" label="编号" width="60" align="center" />
        <el-table-column prop="name" label="模型名称" min-width="180">
          <template #default="{ row }"><b>{{ row.name }}</b></template>
        </el-table-column>
        <el-table-column prop="base" label="基座 / 版本" min-width="150" />
        <el-table-column prop="use" label="用途" min-width="150" />
        <el-table-column prop="deploy" label="部署方式" width="110" align="center">
          <template #default="{ row }"><el-tag size="small" type="info" effect="plain">{{ row.deploy }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="addr" label="接口地址" min-width="180">
          <template #default="{ row }"><span class="mono">{{ row.addr }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <span v-if="row.enabled" class="m-on"><i></i>启用中</span>
            <span v-else class="m-off">已禁用</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="220" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑配置</el-button>
            <el-button link type="primary" size="small" :loading="testingId === row.id" @click="onTest(row)">测试连接</el-button>
            <el-button v-if="!row.enabled" link type="success" size="small" @click="onEnable(row)">启用</el-button>
            <span v-else class="cur-tag">当前启用</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新增 / 编辑弹窗 -->
    <el-dialog
      v-model="dlgVisible"
      :title="dlgMode === 'new' ? '新增模型对接' : `编辑模型对接 · ${form.name}`"
      width="560px" align-center destroy-on-close
    >
      <el-form :model="form" :rules="rules" ref="formRef" label-width="96px" class="m-form">
        <el-form-item label="模型名称" prop="name"><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="基座 / 版本"><el-input v-model="form.base" placeholder="如 Qwen2.5-32B · 政务微调" /></el-form-item>
        <el-form-item label="用途"><el-input v-model="form.use" placeholder="研判 · 检索 · 文书生成" /></el-form-item>
        <el-form-item label="部署方式">
          <el-select v-model="form.deploy" style="width:100%">
            <el-option v-for="d in DEPLOYS" :key="d" :label="d" :value="d" />
          </el-select>
        </el-form-item>
        <el-form-item label="接口地址" prop="addr"><el-input v-model="form.addr" /></el-form-item>
        <el-form-item label="模型标识"><el-input v-model="form.model_id" placeholder="传给接口的 model 名，如 qwen2.5-govt" /></el-form-item>
        <el-form-item label="API 密钥">
          <el-input v-model="form.api_key" type="password" show-password
                    :placeholder="dlgMode === 'edit' ? '●●●●（留空则不修改）' : '内网私有化可留空'" />
        </el-form-item>
        <el-form-item label="温度"><el-input v-model="form.temperature" style="width:120px" /></el-form-item>
        <el-form-item label="超时(秒)"><el-input v-model="form.timeout" style="width:120px" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlgVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">
          {{ dlgMode === 'new' ? '确定新增' : '保存配置' }}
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

.stat-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: var(--sp-md); margin-bottom: var(--sp-lg); }
.stat { background: var(--surface, #fff); border: 1px solid var(--border); border-radius: var(--r-lg); padding: 16px 18px; box-shadow: var(--shadow); }
.stat.primary { border-left: 3px solid var(--primary); }
.stat .k { font-size: 12px; color: var(--text-3); margin-bottom: 6px; }
.stat .v { font-size: 26px; font-weight: 600; color: var(--text); }
.stat .v small { font-size: 13px; font-weight: 400; color: var(--text-3); }
.stat .v.txt { font-size: 18px; color: #2A3A54; }

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }
.card-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--sp-md); }
.toolbar-tip { font-size: 12px; color: var(--text-3); }

.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; color: var(--text-2); }
.m-on { display: inline-flex; align-items: center; gap: 6px; color: #2E7D32; font-size: 12.5px; font-weight: 600; }
.m-on i { width: 7px; height: 7px; border-radius: 50%; background: var(--success, #2E7D32); }
.m-off { color: var(--text-3); font-size: 12.5px; }
.cur-tag { color: var(--text-3); font-size: 12px; padding: 0 6px; }
.m-form :deep(.el-form-item) { margin-bottom: 14px; }
</style>
