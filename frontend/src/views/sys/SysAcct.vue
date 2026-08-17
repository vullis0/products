<script setup>
import { ref, reactive, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getUsers, toggleUser, resetUserPwd, updateUser, deleteUser, getOrgDirectory, getRoles } from '@/api/index.js'
import { validateContactPhone } from '@/utils/contactPhone.js'

const router = useRouter()

// 账号列表来自后端 GET /api/users；enabled 由 status('启用'/'停用') 归一
const accounts = ref([])
const loading = ref(false)

const roleOptions = ref(['系统管理员', '经办人员', '综合岗位人员', '负责人'])
async function loadRoles() {
  try {
    const rows = await getRoles()
    const names = (rows || []).map((row) => row.name).filter(Boolean)
    if (names.length) roleOptions.value = names
  } catch { /* 保留内置角色兜底，不阻断账号管理 */ }
}

// 机构级联（与新增账号页一致）：一级=机构类型，二级=机构（显示简称），值取机构全称
const CAT_ORDER = [
  { key: '工作部门', label: '县政府工作部门' },
  { key: '直属机构', label: '县政府直属机构' },
  { key: '乡镇', label: '乡镇人民政府' },
]
const orgCascader = ref([])
async function loadOrgs() {
  try {
    const list = await getOrgDirectory()
    orgCascader.value = CAT_ORDER
      .map(c => ({
        value: c.key, label: c.label,
        children: list.filter(o => o.type === c.key).map(o => ({ value: o.name, label: o.short || o.name })),
      }))
      .filter(g => g.children.length)
  } catch { /* 机构选项拉取失败不阻断 */ }
}

async function load() {
  loading.value = true
  try {
    const rows = await getUsers()
    accounts.value = rows.map(u => ({ ...u, enabled: u.status === '启用' }))
  } catch (e) {
    ElMessage.error('加载账号列表失败：' + e.message)
  } finally {
    loading.value = false
  }
}

onMounted(() => { load(); loadOrgs(); loadRoles() })

// 新增账号：跳转独立页面
function goAdd() { router.push('/sys/acct/new') }

// ── 编辑账号（弹窗，username 主键只读；调 PUT /api/users/{username}） ──
const editVisible = ref(false)
const editRef = ref(null)
const editSubmitting = ref(false)
const editForm = reactive({ username: '', name: '', phone: '', role: '', org: '', title: '' })
const editRules = {
  name: [{ required: true, message: '请输入账号姓名', trigger: 'blur' }],
  phone: [{ validator: validateContactPhone, trigger: 'blur' }],
  role: [{ required: true, message: '请选择角色', trigger: 'change' }],
  org: [{ required: true, message: '请选择机构', trigger: 'change' }],
}
function openEdit(row) {
  Object.assign(editForm, {
    username: row.username, name: row.name || '', phone: row.phone || '',
    role: row.role || '经办人员', org: row.org || '', title: row.title || '',
  })
  editVisible.value = true
}
async function submitEdit() {
  await editRef.value.validate()
  editSubmitting.value = true
  try {
    await updateUser(editForm.username, {
      name: editForm.name, phone: editForm.phone,
      role: editForm.role, org: editForm.org, title: editForm.title,
    })
    ElMessage.success(`账号「${editForm.username}」已更新`)
    editVisible.value = false
    load()
  } catch (e) {
    ElMessage.error('保存失败：' + (e.message || '请稍后重试'))
  } finally {
    editSubmitting.value = false
  }
}

// ── 重置密码（可自定义，留空=系统默认密码；调 POST /api/users/{username}/reset-pwd） ──
function resetPwd(row) {
  ElMessageBox.prompt(
    `重置账号「${row.username}」的密码。可输入自定义密码，留空则重置为系统默认密码。`,
    '重置密码',
    {
      confirmButtonText: '确认重置', cancelButtonText: '取消',
      inputPlaceholder: '留空使用系统默认密码', inputType: 'password',
      inputValidator: (v) => (!v || v.length >= 6) || '自定义密码至少 6 位',
    }
  ).then(async ({ value }) => {
    try {
      await resetUserPwd(row.username, value || '')
      ElMessage.success(`账号「${row.username}」密码已重置${value ? '为自定义密码' : '为系统默认密码'}`)
    } catch (e) {
      ElMessage.error('重置失败：' + e.message)
    }
  }).catch(() => {})
}

// ── 删除账号（后端防呆：不能删自己/最后一个启用系统管理员；二次确认） ──
function removeAcct(row) {
  ElMessageBox.confirm(
    `确认删除账号「${row.username} / ${row.name}」？删除后该账号立即失效、无法登录，操作不可撤销。`,
    '删除账号',
    { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }
  ).then(async () => {
    try {
      await deleteUser(row.username)
      ElMessage.success(`账号「${row.username}」已删除`)
      load()
    } catch (e) {
      ElMessage.error('删除失败：' + (e.message || '请稍后重试'))
    }
  }).catch(() => {})
}

// ── 停用 / 启用（真实调 POST /api/users/{username}/toggle） ──
function toggleAcct(row) {
  const action = row.enabled ? '停用' : '启用'
  ElMessageBox.confirm(
    `确认${action}账号「${row.username} / ${row.name}」？`,
    `${action}账号`,
    {
      confirmButtonText: `确认${action}`,
      cancelButtonText: '取消',
      type: row.enabled ? 'warning' : 'info'
    }
  ).then(async () => {
    try {
      const res = await toggleUser(row.username)
      row.status = res.status
      row.enabled = res.status === '启用'
      ElMessage({
        type: row.enabled ? 'success' : 'info',
        message: `账号「${row.username}」已${res.status}`
      })
    } catch (e) {
      ElMessage.error(`${action}失败：` + e.message)
    }
  }).catch(() => {})
}
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="main-card">
      <div class="card-toolbar">
        <span class="toolbar-tip">
          共 {{ accounts.length }} 个账号，启用
          {{ accounts.filter(a => a.enabled).length }} 个
        </span>
        <el-button type="primary" size="small" @click="goAdd">+ 新增账号</el-button>
      </div>

      <el-table :data="accounts" v-loading="loading" border stripe style="width:100%">
        <el-table-column prop="username" label="账号" min-width="120">
          <template #default="{ row }">
            <span class="mono">{{ row.username }}</span>
          </template>
        </el-table-column>

        <el-table-column prop="name" label="姓名" width="100" />

        <el-table-column prop="org" label="所属机构" min-width="120" />

        <el-table-column prop="role" label="角色" width="130">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.role === '系统管理员' ? 'danger' : 'info'"
              effect="plain"
            >{{ row.role }}</el-tag>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="80" align="center">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.enabled ? 'success' : 'info'"
              effect="light"
            >{{ row.enabled ? '启用' : '停用' }}</el-tag>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="270" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">
              编辑
            </el-button>
            <el-divider direction="vertical" />
            <el-button link type="primary" size="small" @click="resetPwd(row)">
              重置密码
            </el-button>
            <el-divider direction="vertical" />
            <el-button
              link
              :type="row.enabled ? 'danger' : 'success'"
              size="small"
              @click="toggleAcct(row)"
            >{{ row.enabled ? '停用' : '启用' }}</el-button>
            <el-divider direction="vertical" />
            <el-button link type="danger" size="small" @click="removeAcct(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 编辑账号弹窗：username 主键只读 -->
    <el-dialog v-model="editVisible" title="编辑账号" width="480px">
      <el-form :model="editForm" :rules="editRules" ref="editRef" label-width="88px">
        <el-form-item label="账号名称">
          <el-input :model-value="editForm.username" disabled />
        </el-form-item>
        <el-form-item label="账号姓名" prop="name">
          <el-input v-model="editForm.name" maxlength="20" />
        </el-form-item>
        <el-form-item label="联系电话" prop="phone">
          <el-input
            v-model.trim="editForm.phone"
            maxlength="13"
            placeholder="手机号码或座机，如 0577-67590053"
            inputmode="tel"
          />
        </el-form-item>
        <el-form-item label="角色" prop="role">
          <el-select v-model="editForm.role" style="width:100%">
            <el-option v-for="opt in roleOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>
        <el-form-item label="所属机构" prop="org">
          <el-cascader
            v-model="editForm.org"
            :options="orgCascader"
            :props="{ emitPath: false, expandTrigger: 'hover' }"
            placeholder="请选择所属机构（机构类型 → 机构简称）"
            style="width:100%"
            filterable clearable
          />
        </el-form-item>
        <el-form-item label="职务">
          <el-input v-model="editForm.title" maxlength="20" placeholder="如 科长 / 主办（可空）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="editSubmitting" @click="submitEdit">保存</el-button>
      </template>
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

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }

.card-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--sp-md);
}
.toolbar-tip { font-size: 12px; color: var(--text-3); }

.mono { font-family: 'Courier New', Courier, monospace; font-size: 13px; }
.hint-text { font-size: 12px; color: var(--text-3); }
</style>
