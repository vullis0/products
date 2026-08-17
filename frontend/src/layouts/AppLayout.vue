<script setup>
import { computed, reactive, ref, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { MENU, MENU_INDEX } from '../router/menu.js'
import { getCaseCounts, getRisks, getProfile, updateProfile, changePassword } from '../api/index.js'
import { useAuthStore } from '../stores/auth.js'
import { BRAND } from '../config/brand.js'
import Copilot from '../components/Copilot.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const SIDEBAR_COLLAPSED_KEY = 'ysgk-sidebar-collapsed'
const sidebarCollapsed = ref(localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === 'true')

function toggleSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(sidebarCollapsed.value))
}

// 顶栏当前用户：已登录用真实账号，未登录留空并显示"登录"入口（当前不强制登录）
const curUser = computed(() => auth.user)
const avatarCh = computed(() => (auth.user?.name || '').slice(0, 1) || '未')

function onLogout() {
  auth.logout()               // 同步清本地态 + 后台删服务端会话
  router.replace('/login')    // 立即跳登录页（replace：返回键不回到已登出的内页）
  ElMessage.success('已退出登录')
}

// ── 顶栏用户下拉命令分发 ──
function onUserCmd(cmd) {
  if (cmd === 'logout') onLogout()
  else if (cmd === 'profile') openProfile()
}

// ── 个人信息（本人自助：查看资料 / 改电话 / 改密码） ──
const profileVisible = ref(false)
const profileTab = ref('info')
const profileLoading = ref(false)
const savingPhone = ref(false)
const savingPwd = ref(false)
const profile = reactive({ username: '', name: '', org: '', role: '', title: '', phone: '' })
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })

async function openProfile() {
  profileVisible.value = true
  profileTab.value = 'info'
  Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' })
  profileLoading.value = true
  try {
    const p = await getProfile()
    Object.assign(profile, {
      username: p.username || '', name: p.name || '', org: p.org_name || p.org || '',
      role: p.role || '', title: p.title || '', phone: p.phone || '',
    })
  } catch (e) {
    ElMessage.error(e.message || '获取个人信息失败')
  } finally {
    profileLoading.value = false
  }
}

async function savePhone() {
  savingPhone.value = true
  try {
    await updateProfile({ phone: profile.phone.trim() })
    ElMessage.success('联系电话已更新')
  } catch (e) {
    ElMessage.error(e.message || '保存失败')
  } finally {
    savingPhone.value = false
  }
}

async function savePassword() {
  if (!pwdForm.old_password) return ElMessage.warning('请输入当前密码')
  if (!pwdForm.new_password || pwdForm.new_password.length < 6) return ElMessage.warning('新密码至少 6 位')
  if (pwdForm.new_password !== pwdForm.confirm) return ElMessage.warning('两次输入的新密码不一致')
  savingPwd.value = true
  try {
    await changePassword(pwdForm.old_password, pwdForm.new_password)
    ElMessage.success('密码已修改，请牢记新密码')
    Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' })
    profileTab.value = 'info'
  } catch (e) {
    ElMessage.error(e.message || '修改失败')
  } finally {
    savingPwd.value = false
  }
}

const crumb = computed(() => {
  if (route.meta?.crumb) return route.meta.crumb   // 非菜单页（如办件详情）用路由自带面包屑
  const info = MENU_INDEX[route.path]
  return info || { group: '办件工作台', title: '依申请公开管理' }
})

// 菜单网关（G0d）：按当前上下文 perms 过滤——功能级为『无』的菜单不显示；整组无可见项则隐藏该组。
// demo（无登录）后端返回默认操作人=系统管理员全 perms → 全显示，零回归。
const visibleMenu = computed(() =>
  MENU.map((g) => ({ ...g, items: g.items.filter((it) => auth.can(it.id, '查看')) }))
      .filter((g) => g.items.length),
)

// 侧栏徽标：按真实数据算，无数据即不显示（不再写死 mock 数字）
// /list=未办结件数，/risk=风险预警条数。徽标非关键信息，拉取失败静默。
// 权限埋点：只在有查看权限时才请求，避免无权账号（如仅收件权限）触发 403。
const badges = reactive({ '/list': 0, '/risk': 0 })
async function refreshBadges() {
  try {
    if (auth.can('list', '查看')) {
      const counts = await getCaseCounts()
      badges['/list'] = Number(counts.todo || 0)
    } else {
      badges['/list'] = 0
    }
  } catch { /* 徽标失败不打断主流程 */ }
  try {
    if (auth.can('risk', '查看')) {
      badges['/risk'] = ((await getRisks()).items || []).length
    } else {
      badges['/risk'] = 0
    }
  } catch { /* 徽标失败不打断主流程 */ }
}
onMounted(refreshBadges)
// 切换页面时刷新，办结/建件/认领后回到相关页即为最新
watch(() => route.path, refreshBadges)
</script>

<template>
  <div class="app">
    <!-- ===== 深色左侧 Sidebar ===== -->
    <aside id="primary-sidebar" class="sidebar" :class="{ collapsed: sidebarCollapsed }">
      <div class="brand">
        <div class="logo">{{ BRAND.logoChar }}</div>
        <div class="txt">
          <b>{{ BRAND.shortName }}</b>
          <span>{{ BRAND.subtitle }}</span>
        </div>
      </div>

      <button
        type="button"
        class="sidebar-toggle"
        :aria-label="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
        :aria-expanded="!sidebarCollapsed"
        aria-controls="primary-sidebar"
        :title="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="toggleSidebar"
      >
        <el-icon><Expand v-if="sidebarCollapsed" /><Fold v-else /></el-icon>
      </button>

      <nav class="nav">
        <div v-for="g in visibleMenu" :key="g.group" class="nav-group">
          <div class="gt">{{ g.group }}</div>
          <router-link
            v-for="it in g.items"
            :key="it.path"
            :to="it.path"
            class="nav-item"
            active-class="active"
            :title="it.title"
          >
            <el-icon class="ic"><component :is="it.icon" /></el-icon>
            <span>{{ it.title }}</span>
            <span v-if="badges[it.path]" class="badge">{{ badges[it.path] }}</span>
          </router-link>
        </div>
      </nav>
    </aside>

    <!-- ===== 主内容区 ===== -->
    <div class="main">
      <div class="topbar">
        <div class="crumb">{{ crumb.group }} / <b>{{ crumb.title }}</b></div>
        <div class="spacer"></div>
        <div v-if="curUser" class="user">
          <div class="avatar">{{ avatarCh }}</div>
          <span>{{ curUser.name }}　·　{{ curUser.org }}</span>
          <el-dropdown trigger="click" @command="onUserCmd">
            <el-icon class="user-caret"><ArrowDown /></el-icon>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ curUser.role }}{{ curUser.title ? '·' + curUser.title : '' }}</el-dropdown-item>
                <el-dropdown-item command="profile" divided>
                  <el-icon><User /></el-icon>&nbsp;个人信息
                </el-dropdown-item>
                <el-dropdown-item command="logout">
                  <el-icon><SwitchButton /></el-icon>&nbsp;退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <router-link v-else to="/login" class="login-link">登录</router-link>
      </div>

      <div class="content">
        <router-view />
      </div>
    </div>

    <!-- 全局泰小助（每页常驻，对齐 demo 全站 Copilot） -->
    <Copilot />

    <!-- 个人信息（本人自助：基本信息 + 修改密码） -->
    <el-dialog v-model="profileVisible" title="个人信息" width="min(480px, calc(100vw - 24px))" :close-on-click-modal="false" append-to-body>
      <el-tabs v-model="profileTab" v-loading="profileLoading">
        <el-tab-pane label="基本信息" name="info">
          <el-form label-width="76px" class="pf-form">
            <el-form-item label="账号"><el-input :model-value="profile.username" disabled /></el-form-item>
            <el-form-item label="姓名"><el-input :model-value="profile.name" disabled /></el-form-item>
            <el-form-item label="所属机构"><el-input :model-value="profile.org" disabled /></el-form-item>
            <el-form-item label="角色"><el-input :model-value="profile.role + (profile.title ? '·' + profile.title : '')" disabled /></el-form-item>
            <el-form-item label="联系电话">
              <el-input v-model="profile.phone" placeholder="请输入联系电话" maxlength="20" />
            </el-form-item>
          </el-form>
          <div class="pf-foot">
            <el-button type="primary" :loading="savingPhone" @click="savePhone">保存联系电话</el-button>
          </div>
        </el-tab-pane>
        <el-tab-pane label="修改密码" name="pwd">
          <el-form label-width="90px" class="pf-form" @submit.prevent>
            <el-form-item label="当前密码">
              <el-input v-model="pwdForm.old_password" type="password" show-password placeholder="请输入当前密码" />
            </el-form-item>
            <el-form-item label="新密码">
              <el-input v-model="pwdForm.new_password" type="password" show-password placeholder="至少 6 位" />
            </el-form-item>
            <el-form-item label="确认新密码">
              <el-input v-model="pwdForm.confirm" type="password" show-password placeholder="请再次输入新密码" @keyup.enter="savePassword" />
            </el-form-item>
          </el-form>
          <div class="pf-foot">
            <el-button type="primary" :loading="savingPwd" @click="savePassword">确认修改</el-button>
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>
  </div>
</template>

<style scoped>
.app { display: flex; min-height: 100vh; }

/* 个人信息弹窗 */
.pf-form { margin-top: 4px; }
.pf-foot { text-align: right; margin-top: 8px; }

/* ===== Sidebar ===== */
.sidebar {
  width: 232px;
  background: var(--sidebar-bg);
  color: var(--sidebar-text);
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  position: sticky;
  top: 0;
  height: 100vh;
  transition: width .2s ease;
}
.sidebar.collapsed { width: 64px; }
.brand {
  padding: 20px var(--sp-md);
  display: flex;
  align-items: center;
  gap: 10px;
  border-bottom: 1px solid rgba(255, 255, 255, .08);
}
.brand .logo {
  width: 34px; height: 34px;
  border-radius: var(--r-md);
  background: var(--ai-gradient);
  display: flex; align-items: center; justify-content: center;
  font-weight: 700; color: #fff; font-size: 16px; flex-shrink: 0;
}
.brand .txt b { color: #fff; font-size: 14px; display: block; line-height: 1.3; }
.brand .txt span { font-size: 11px; color: var(--sidebar-brand-sub); }
.sidebar-toggle {
  position: absolute;
  top: 72px;
  right: -14px;
  z-index: 11;
  width: 28px;
  height: 28px;
  border: 1px solid var(--border);
  border-radius: var(--r-round);
  background: var(--surface);
  color: var(--text-2);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  box-shadow: var(--shadow);
  transition: color .15s ease, border-color .15s ease, box-shadow .15s ease;
}
.sidebar-toggle:hover {
  color: var(--primary);
  border-color: var(--primary-light);
  box-shadow: 0 2px 8px rgba(20, 40, 80, .16);
}
.sidebar-toggle:focus-visible { outline: 2px solid var(--primary-light); outline-offset: 2px; }
.sidebar-toggle .el-icon { font-size: 15px; }

.nav { padding: var(--sp-sm); flex: 1; overflow-y: auto; scrollbar-width: thin; scrollbar-color: rgba(255,255,255,.22) transparent; }
.nav::-webkit-scrollbar { width: 6px; }
.nav::-webkit-scrollbar-track { background: transparent; }
.nav::-webkit-scrollbar-thumb { background: rgba(255,255,255,.18); border-radius: 3px; }
.nav::-webkit-scrollbar-thumb:hover { background: rgba(255,255,255,.32); }
.nav-group { margin-top: var(--sp-md); }
.nav-group > .gt {
  font-size: 11px; color: var(--sidebar-group);
  padding: 6px var(--sp-md); letter-spacing: .5px;
}
.nav-item {
  display: flex; align-items: center; gap: 10px;
  padding: 10px var(--sp-md);
  border-radius: var(--r-base);
  color: var(--sidebar-text);
  font-size: 13.5px; margin: 2px 0;
  transition: .15s; width: 100%; text-align: left;
}
.nav-item:hover { background: rgba(255, 255, 255, .06); color: #fff; }
.nav-item.active { background: var(--primary); color: #fff; font-weight: 500; }
.nav-item .ic { width: 18px; height: 18px; flex-shrink: 0; font-size: 18px; }
.nav-item .badge {
  margin-left: auto; background: var(--danger); color: #fff;
  font-size: 11px; padding: 0 6px; border-radius: var(--r-round);
  min-width: 18px; text-align: center; line-height: 18px;
}
.sidebar.collapsed .brand { justify-content: center; padding-inline: 12px; }
.sidebar.collapsed .brand .txt,
.sidebar.collapsed .nav-group > .gt,
.sidebar.collapsed .nav-item > span:not(.badge) { display: none; }
.sidebar.collapsed .nav { padding: 8px 7px; }
.sidebar.collapsed .nav-group { margin-top: 10px; }
.sidebar.collapsed .nav-item { position: relative; justify-content: center; padding: 10px 8px; }
.sidebar.collapsed .nav-item .badge {
  position: absolute;
  top: 1px;
  right: -5px;
  min-width: 16px;
  padding: 0 4px;
  line-height: 16px;
}

/* ===== Main ===== */
.main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.topbar {
  height: 56px; background: var(--surface);
  border-bottom: 1px solid var(--border);
  display: flex; align-items: center;
  padding: 0 var(--sp-lg); gap: var(--sp-md);
  position: sticky; top: 0; z-index: 10;
}
.topbar .crumb { color: var(--text-2); font-size: 13px; }
.topbar .crumb b { color: var(--text); }
.topbar .spacer { flex: 1; }
.topbar .user { display: flex; align-items: center; gap: var(--sp-sm); font-size: 13px; }
.topbar .avatar {
  width: 32px; height: 32px; border-radius: var(--r-round);
  background: var(--primary-light); color: #fff;
  display: flex; align-items: center; justify-content: center; font-weight: 600;
}
.topbar .user .user-caret { color: var(--text-3); cursor: pointer; margin-left: 2px; }
.topbar .login-link { font-size: 13px; color: var(--primary); text-decoration: none; }
.topbar .login-link:hover { text-decoration: underline; }
.content {
  padding: var(--sp-lg) calc(var(--sp-lg) + 64px) var(--sp-lg) var(--sp-lg);
  flex: 1;
  overflow-y: auto;
}

@media (max-width: 720px) {
  .sidebar,
  .sidebar.collapsed {
    width: 58px;
    min-width: 58px;
    max-width: 58px;
    flex-basis: 58px;
  }
  .brand { justify-content: center; padding: 12px; }
  .brand .txt, .nav-group > .gt { display: none; }
  .nav { padding: 8px 6px; }
  .nav-group { margin-top: 10px; }
  .nav-item { position: relative; justify-content: center; padding: 10px 8px; }
  .nav-item > span:not(.badge) { display: none; }
  .nav-item .badge { position: absolute; top: 1px; right: 1px; min-width: 16px; padding: 0 4px; line-height: 16px; }
  .topbar { height: 50px; padding: 0 10px; gap: 8px; }
  .topbar .crumb { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .topbar .user > span { display: none; }
  .topbar .avatar { width: 30px; height: 30px; }
  .content { padding: 12px 68px 76px 12px; }
  .sidebar-toggle { display: none; }
}
</style>
