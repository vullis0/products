<script setup>
import { ref, reactive, computed, onMounted, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getRoles, createRole, updateRole, deleteRole } from '@/api/index.js'
import { PERM_TREE, PERM_LEVELS, DATA_SCOPES, blankPerms } from '@/config/permTree.js'

const roles = ref([])
const activeIdx = ref(0)
const editing = ref(false)
const loading = ref(false)

// 当前角色的权限矩阵（reactive，按 menuId 键）
const fn = reactive({})
const dp = reactive({})

const current = computed(() => roles.value[activeIdx.value] || null)
// 管理员角色不可删（名称含"管理员"）
const isAdmin = computed(() => (current.value?.name || '').includes('管理员'))

function loadPerms(role) {
  const blank = blankPerms()
  const p = role?.perms || {}
  const pf = p.fn || {}
  const pd = p.dp || {}
  Object.keys(blank.fn).forEach(id => { fn[id] = pf[id] || '无' })
  Object.keys(blank.dp).forEach(id => { dp[id] = pd[id] || '无' })
}

// 矩阵行展开：带 subs 的菜单(依申请公开)→ 父行只配数据范围 + 4 个 tab 子行各配功能权限；
// 普通菜单 → 一行(功能权限 + 数据范围)。单元E per-tab 权限点渲染。
function groupRows(g) {
  const rows = []
  for (const m of g.menus) {
    if (m.subs && m.subs.length) {
      rows.push({ key: m.id, kind: 'parent', label: m.t, title: (m.ops || []).join('、'), fnKey: null, dpKey: m.id })
      for (const s of m.subs) {
        rows.push({ key: s.id, kind: 'sub', label: s.t, title: '', fnKey: s.id, dpKey: null })
      }
    } else {
      rows.push({ key: m.id, kind: 'menu', label: m.t, title: (m.ops || []).join('、'), fnKey: m.id, dpKey: m.id })
    }
  }
  return rows
}

async function load(keepIdx = true) {
  loading.value = true
  try {
    const rows = await getRoles()
    roles.value = rows
    if (!keepIdx || activeIdx.value >= rows.length) activeIdx.value = 0
    loadPerms(current.value)
  } catch (e) { ElMessage.error('加载角色失败：' + e.message) }
  finally { loading.value = false }
}
onMounted(() => load(false))

function switchRole(i) {
  if (editing.value) return   // 编辑态锁定，先保存/取消
  activeIdx.value = i
  loadPerms(current.value)
}

function startEdit() {
  editing.value = true
}
function cancelEdit() {
  editing.value = false
  loadPerms(current.value)   // 丢弃改动
}

const saving = ref(false)
async function save() {
  saving.value = true
  try {
    await updateRole(current.value.id, { perms: { fn: { ...fn }, dp: { ...dp } } })
    ElMessage.success(`已保存「${current.value.name}」`)
    editing.value = false
    await load()
  } catch (e) { ElMessage.error('保存失败：' + e.message) }
  finally { saving.value = false }
}

// ── 新增角色（即建即选，进入编辑并重命名） ──
async function addRole() {
  if (editing.value) return
  const base = '新角色'
  let n = 1
  while (roles.value.some(r => r.name === base + n)) n++
  try {
    await createRole({ name: base + n, descr: '', scope: '本机关', perms: blankPerms() })
    await load(false)
    activeIdx.value = roles.value.findIndex(r => r.name === base + n)
    if (activeIdx.value < 0) activeIdx.value = roles.value.length - 1
    loadPerms(current.value)
    editing.value = true
    startRename()
  } catch (e) { ElMessage.error('新增失败：' + e.message) }
}

// ── 在 Tab 上重命名 ──
const renaming = ref(false)
const draftName = ref('')
const nameInput = ref(null)
function startRename() {
  draftName.value = current.value.name
  renaming.value = true
  nextTick(() => nameInput.value?.focus())
}
async function commitRename() {
  if (!renaming.value) return
  const name = (draftName.value || '').trim()
  if (!name) { ElMessage.warning('角色名称不能为空'); return }
  if (roles.value.some((r, i) => i !== activeIdx.value && r.name === name)) {
    ElMessage.warning('角色名称已存在'); return
  }
  renaming.value = false
  if (name === current.value.name) return
  try {
    await updateRole(current.value.id, { name })
    await load()
  } catch (e) { ElMessage.error('重命名失败：' + e.message); load() }
}
function cancelRename() { renaming.value = false }

// ── 删除角色（管理员不可删；至少保留一个） ──
async function removeRole() {
  if (isAdmin.value) { ElMessage.warning('管理员角色不可删除'); return }
  if (roles.value.length <= 1) { ElMessage.warning('至少保留一个角色'); return }
  const name = current.value.name
  try {
    await ElMessageBox.confirm(`确认删除角色「${name}」？该操作不可撤销。`, '删除角色',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  try {
    await deleteRole(current.value.id)
    ElMessage.success(`已删除「${name}」`)
    activeIdx.value = 0
    await load(false)
  } catch (e) { ElMessage.error('删除失败：' + e.message) }
}
</script>

<template>
  <div class="page">
    <el-card shadow="never" class="main-card" v-loading="loading">
      <!-- 角色 Tab 栏 -->
      <div class="role-tabbar">
        <div class="role-tabs">
          <template v-for="(r, i) in roles" :key="r.id">
            <span v-if="i === activeIdx && renaming" class="role-tab active renaming">
              <input ref="nameInput" v-model="draftName" maxlength="20"
                     @keydown.enter.prevent="commitRename" @keydown.esc="cancelRename" @blur="commitRename" />
            </span>
            <button v-else class="role-tab" :class="{ active: i === activeIdx }"
                    @click="switchRole(i)" @dblclick="i === activeIdx && startRename()">
              {{ r.name }}
              <span v-if="i === activeIdx" class="tab-pencil" title="重命名"
                    @click.stop="startRename">✎</span>
            </button>
          </template>
          <button class="role-tab add" title="新增角色" :disabled="editing" @click="addRole">＋</button>
        </div>
        <div class="role-acts">
          <template v-if="editing">
            <el-button size="small" @click="cancelEdit">取消</el-button>
            <el-button size="small" type="primary" :loading="saving" @click="save">保存</el-button>
          </template>
          <template v-else>
            <el-button v-if="current" size="small" type="primary" @click="startEdit">编辑权限</el-button>
            <el-button v-if="current && !isAdmin" size="small" type="danger" plain @click="removeRole">删除角色</el-button>
          </template>
        </div>
      </div>

      <!-- 权限矩阵 -->
      <div class="table-scroll">
        <table class="perm-xls" :class="{ editing }">
          <thead>
            <tr>
              <th style="width:150px">一级功能</th>
              <th style="width:180px">二级功能</th>
              <th style="width:250px">功能权限</th>
              <th>数据权限</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="g in PERM_TREE" :key="g.g">
              <tr v-for="(row, ri) in groupRows(g)" :key="row.key" :class="{ 'xls-subrow': row.kind === 'sub' }">
                <td v-if="ri === 0" :rowspan="groupRows(g).length" class="xls-grp">{{ g.g }}</td>
                <td class="xls-menu" :class="{ 'xls-menu-sub': row.kind === 'sub' }" :title="row.title">
                  <span v-if="row.kind === 'sub'" class="sub-dot">·</span>{{ row.label }}
                </td>
                <td class="xls-lv">
                  <template v-if="row.fnKey">
                    <label v-for="l in PERM_LEVELS" :key="l" class="lv">
                      <input type="radio" :name="`fn_${row.fnKey}`" :value="l" v-model="fn[row.fnKey]" :disabled="!editing">
                      <span>{{ l }}</span>
                    </label>
                  </template>
                  <span v-else class="xls-na">按下方各 tab 分设</span>
                </td>
                <td class="xls-lv">
                  <template v-if="row.dpKey">
                    <label v-for="s in DATA_SCOPES" :key="s" class="lv">
                      <input type="radio" :name="`dp_${row.dpKey}`" :value="s" v-model="dp[row.dpKey]" :disabled="!editing">
                      <span>{{ s }}</span>
                    </label>
                  </template>
                  <span v-else class="xls-na">沿用「依申请公开」</span>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </el-card>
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

/* Tab 栏 */
.role-tabbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: var(--sp-md); flex-wrap: nowrap; }
.role-tabs { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 0; flex-wrap: nowrap; overflow-x: auto; padding-bottom: 4px; }
.role-tabs::-webkit-scrollbar { height: 6px; }
.role-tabs::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }
.role-tabs::-webkit-scrollbar-track { background: transparent; }
.role-tab {
  display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0;
  padding: 7px 16px; border: 1px solid var(--border); background: #F7F9FC;
  border-radius: var(--r-base); font-size: 13px; color: var(--text-2); cursor: pointer; transition: .15s;
}
.role-tab:hover { border-color: var(--primary); color: var(--primary); }
.role-tab.active { background: var(--primary); border-color: var(--primary); color: #fff; font-weight: 600; }
.role-tab.add { font-size: 16px; padding: 6px 12px; color: var(--text-3); }
.role-tab.add:disabled { opacity: .5; cursor: not-allowed; }
.tab-pencil { font-size: 12px; opacity: .85; }
.role-tab.renaming { padding: 6px 16px; }
.role-tab.renaming input {
  width: 88px; border: none; background: transparent; padding: 0;
  color: #fff; font-size: 13px; font-weight: 600; font-family: inherit; line-height: 20px;
  outline: none; caret-color: #fff;
}
.role-tab.renaming input::selection { background: rgba(255, 255, 255, .3); }
.role-acts { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
.role-meta { font-size: 12px; color: var(--text-3); }

/* 权限矩阵表 */
.table-scroll { overflow-x: auto; }
.perm-xls { width: 100%; min-width: 760px; border-collapse: collapse; font-size: 13px; }
.perm-xls th, .perm-xls td { border: 1px solid var(--border); padding: 9px 12px; text-align: left; }
.perm-xls th { background: #F4F7FC; font-weight: 600; color: var(--text-2); font-size: 12.5px; }
.xls-grp { background: #FAFBFE; font-weight: 600; color: var(--text); text-align: center; width: 150px; }
.xls-menu { color: var(--text); }
.xls-menu-sub { padding-left: 22px; color: var(--text-2); font-size: 12.5px; }
.sub-dot { color: var(--primary); margin-right: 6px; font-weight: 700; }
.xls-subrow { background: #FBFCFE; }
.xls-na { font-size: 12px; color: var(--text-3); }
.xls-lv { padding: 6px 12px; }
.lv { display: inline-flex; align-items: center; gap: 4px; margin-right: 14px; color: var(--text-2); cursor: pointer; }
.perm-xls:not(.editing) .lv { cursor: default; }
.lv input { accent-color: var(--primary); }
.lv input:disabled { cursor: default; }
.perm-xls:not(.editing) .lv input:not(:checked) { opacity: .35; }
.perm-xls:not(.editing) .lv:has(input:not(:checked)) span { color: var(--text-3); }
</style>
