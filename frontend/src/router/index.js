import { createRouter, createWebHashHistory } from 'vue-router'
import AppLayout from '../layouts/AppLayout.vue'
import { permIdForPath, firstAllowedPath } from './menu.js'

// 登录页（在 AppLayout 之外，无侧栏）
import Login from '../views/auth/Login.vue'
// 收件工作台
import IntakeRegister from '../views/intake/IntakeRegister.vue'
import DivertList     from '../views/intake/DivertList.vue'
// 办件工作台
import CaseList       from '../views/case/CaseList.vue'
import CaseDetail     from '../views/case/CaseDetail.vue'
import RiskWarning    from '../views/case/RiskWarning.vue'
import DocRisk        from '../views/case/DocRisk.vue'
// 知识库管理
import KbShare        from '../views/kb/KbShare.vue'
import KbWeb          from '../views/kb/KbWeb.vue'
import KbLaw          from '../views/kb/KbLaw.vue'
import KbHistory      from '../views/kb/KbHistory.vue'
// 系统管理
import SysRole        from '../views/sys/SysRole.vue'
import SysFlow        from '../views/sys/SysFlow.vue'
import SysRisk        from '../views/sys/SysRisk.vue'
import SysModel       from '../views/sys/SysModel.vue'
import SysOrg         from '../views/sys/SysOrg.vue'
import SysWenhao      from '../views/sys/SysWenhao.vue'
import SysAcct        from '../views/sys/SysAcct.vue'
import SysAcctNew     from '../views/sys/SysAcctNew.vue'

const routes = [
  { path: '/login', component: Login, meta: { public: true } },
  {
    path: '/',
    component: AppLayout,
    redirect: '/list',
    children: [
      // 收件工作台
      { path: '/intake',    component: IntakeRegister, meta: { title: '智能收件登记', group: '收件工作台' } },
      { path: '/supplement', component: DivertList, props: { kind: 'supplement' }, meta: { title: '疑似需补正申请件', group: '收件工作台' } },
      { path: '/reject',     component: DivertList, props: { kind: 'reject' },     meta: { title: '疑似不予受理',     group: '收件工作台' } },
      // 办件工作台（办件总览 + 办件管理已合并为「依申请公开管理」；旧 /overview 由末尾通配兜底到 /list）
      { path: '/list',      component: CaseList,       meta: { title: '依申请公开管理', group: '办件工作台' } },
      { path: '/case/:id',  component: CaseDetail,     meta: { title: '办件详情', group: '办件工作台', crumb: { group: '办件工作台', title: '办件详情' } } },
      { path: '/risk',      component: RiskWarning,    meta: { title: '风险预警',     group: '办件工作台' } },
      { path: '/doc-risk',  component: DocRisk,        meta: { title: '文书风险识别', group: '办件工作台' } },
      // 知识库管理
      { path: '/kb/share',  component: KbShare,        meta: { title: '资料共享',     group: '知识库管理' } },
      { path: '/kb/history', component: KbHistory, meta: { title: '历史件', group: '知识库管理' } },
      { path: '/kb/web',    component: KbWeb,          meta: { title: '公开网站',     group: '知识库管理' } },
      { path: '/kb/law',    component: KbLaw,          meta: { title: '法律法规',     group: '知识库管理' } },
      // 系统管理
      { path: '/sys/role',  component: SysRole,        meta: { title: '角色权限',     group: '系统管理' } },
      { path: '/sys/flow',  component: SysFlow,        meta: { title: '研判确认配置', group: '系统管理' } },
      { path: '/sys/risk',  component: SysRisk,        meta: { title: '风险规则配置', group: '系统管理' } },
      { path: '/sys/model', component: SysModel,       meta: { title: '模型管理',     group: '系统管理' } },
      { path: '/sys/org',   component: SysOrg,         meta: { title: '组织机构',     group: '系统管理' } },
      { path: '/sys/wenhao', component: SysWenhao,     meta: { title: '文号管理',     group: '系统管理' } },
      { path: '/sys/acct',  component: SysAcct,        meta: { title: '账号管理',     group: '系统管理' } },
      { path: '/sys/acct/new', component: SysAcctNew,  meta: { title: '新增账号',     group: '系统管理' } },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/list' },
]

const router = createRouter({
  // hash 模式：配合 base './'，落根无子路径前缀也能正确路由
  history: createWebHashHistory(),
  routes,
})

// 全站登录拦截开关：true=未登录访问非 public 页 → 跳登录页（带 redirect 回原页）。
// 与后端 AUTH_ENFORCE 同步：前端负责跳转体验，后端中间件才是真正的 401 兜底。
const ENFORCE_AUTH = true

router.beforeEach(async (to) => {
  const { useAuthStore } = await import('../stores/auth.js')
  const auth = useAuthStore()
  await auth.hydrate()          // 首次导航完成会话水合（读 token → /auth/me）

  // 已登录访问登录页 → 跳到首个有权页（无权限则留在登录页）
  if (to.path === '/login' && auth.isLoggedIn) return firstAllowedPath(auth.can) || true

  // 未登录拦截（与后端 AUTH_ENFORCE 同步）：跳登录页并记 redirect 回原页
  if (ENFORCE_AUTH && !to.meta.public && !auth.isLoggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }

  // 按页权限拦截：已登录用户访问「无查看权限」的页，直接改道到首个有权页——
  // 从源头阻止无权页面挂载后发接口（否则触发一片 403，如仅收件权限账号误入依申请公开管理）。
  if (auth.isLoggedIn && !to.meta.public) {
    const pid = permIdForPath(to.path)
    if (pid && !auth.can(pid, '查看')) {
      const dest = firstAllowedPath(auth.can)
      return dest && dest !== to.path ? dest : true
    }
  }
  return true
})

export default router
