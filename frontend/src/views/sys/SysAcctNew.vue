<script setup>
import { ref, reactive, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { createUser, getOrgDirectory, getRoles } from '@/api/index.js'
import { validateContactPhone } from '@/utils/contactPhone.js'

const router = useRouter()

const roleOptions = ref(['系统管理员', '经办人员', '综合岗位人员', '负责人'])
async function loadRoles() {
  try {
    const rows = await getRoles()
    const names = (rows || []).map((row) => row.name).filter(Boolean)
    if (names.length) roleOptions.value = names
  } catch { /* 保留内置角色兜底，不阻断新增账号 */ }
}

// 机构简称级联选择：一级=政府门户栏目类型（工作部门/直属机构/乡镇），二级=该类型下机构（显示简称）。
// 数据源用机构名录（source='crawl' 的权威机构）；级联值取机构全称，后端按 name 关联。
const CAT_ORDER = [
  { key: '工作部门', label: '县政府工作部门' },
  { key: '直属机构', label: '县政府直属机构' },
  { key: '乡镇', label: '乡镇人民政府' },
]
const orgCascader = ref([])
async function loadOrgs() {
  try {
    const list = await getOrgDirectory()   // 扁平：{ name, short, type, ... }
    orgCascader.value = CAT_ORDER
      .map(c => ({
        value: c.key, label: c.label,
        children: list.filter(o => o.type === c.key).map(o => ({ value: o.name, label: o.short || o.name })),
      }))
      .filter(g => g.children.length)
  } catch { /* 机构选项拉取失败不阻断 */ }
}
onMounted(() => { loadOrgs(); loadRoles() })

const formRef = ref(null)
const form = reactive({ username: '', name: '', phone: '', role: '经办人员', org: '', password: '' })
const rules = {
  username: [
    { required: true, message: '请输入账号名称', trigger: 'blur' },
    { pattern: /^[a-z0-9_]{3,20}$/, message: '3-20位小写字母/数字/下划线', trigger: 'blur' }
  ],
  name: [{ required: true, message: '请输入账号姓名', trigger: 'blur' }],
  phone: [{ validator: validateContactPhone, trigger: 'blur' }],
  role: [{ required: true, message: '请选择角色', trigger: 'change' }],
  org:  [{ required: true, message: '请选择机构简称', trigger: 'change' }],
}

const submitting = ref(false)
async function submit() {
  await formRef.value.validate()
  submitting.value = true
  try {
    await createUser({
      username: form.username,
      name: form.name,
      phone: form.phone,
      role: form.role,
      org: form.org,
      password: form.password,
    })
    ElMessage({ type: 'success', message: `账号「${form.username}」已创建，初始密码${form.password ? '为自定义密码' : '为系统默认密码'}` })
    router.push('/sys/acct')   // 返回列表，列表页 onMounted 会重新拉取
  } catch (e) {
    ElMessage({ type: 'error', message: e.message || '新增失败' })
  } finally {
    submitting.value = false
  }
}

function cancel() { router.push('/sys/acct') }
</script>

<template>
  <div class="page">
    <div class="page-head">
      <el-button class="back-btn" text @click="cancel">← 返回账号管理</el-button>
    </div>

    <el-card shadow="never" class="main-card">
      <el-form
        :model="form"
        :rules="rules"
        ref="formRef"
        label-width="96px"
        class="acct-form"
      >
        <el-form-item label="账号名称" prop="username">
          <el-input
            v-model="form.username"
            placeholder="3-20位小写字母/数字/下划线，用于登录"
            maxlength="20"
          />
        </el-form-item>

        <el-form-item label="账号姓名" prop="name">
          <el-input v-model="form.name" placeholder="真实姓名" maxlength="20" />
        </el-form-item>

        <el-form-item label="联系电话" prop="phone">
          <el-input
            v-model.trim="form.phone"
            placeholder="手机号码或座机，如 0577-67590053"
            maxlength="13"
            inputmode="tel"
          />
        </el-form-item>

        <el-form-item label="角色" prop="role">
          <el-select v-model="form.role" placeholder="请选择角色" style="width:100%">
            <el-option v-for="opt in roleOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>

        <el-form-item label="机构简称" prop="org">
          <el-cascader
            v-model="form.org"
            :options="orgCascader"
            :props="{ emitPath: false, expandTrigger: 'hover' }"
            placeholder="请选择所属机构（机构类型 → 机构简称）"
            style="width:100%"
            filterable clearable
          />
        </el-form-item>

        <el-form-item label="初始密码" prop="password">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            placeholder="留空则使用系统默认密码"
            maxlength="32"
          />
        </el-form-item>

        <el-form-item>
          <span class="hint-text">初始密码留空时使用系统默认密码，首次登录请修改</span>
        </el-form-item>

        <el-form-item class="form-actions">
          <el-button @click="cancel">取消</el-button>
          <el-button type="primary" :loading="submitting" @click="submit">确定新增</el-button>
        </el-form-item>
      </el-form>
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
.back-btn { margin-bottom: 6px; padding-left: 0; }
.page-title { font-size: 20px; font-weight: 600; }

.main-card { border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow); }
.main-card :deep(.el-card__body) { padding: var(--sp-lg); }

.acct-form { max-width: 520px; }
.form-actions :deep(.el-form-item__content) { justify-content: flex-end; }

.hint-text { font-size: 12px; color: var(--text-3); }
</style>
