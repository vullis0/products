// 登录会话 store（Pinia）。持有当前用户 + perms（功能/数据权限）；负责登录/登出/水合。
// token 存 localStorage（api 层请求自动带 Authorization 头），刷新后 boot 时调 /auth/me 复原。
// perms 驱动前端网关：菜单/操作按钮按 can(menuId, level) 显隐（与后端 require_perm 同口径）。
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import * as api from '../api/index.js'

const FN_RANK = { 无: 0, 查看: 1, 办理: 2 }

export const useAuthStore = defineStore('auth', () => {
  const user = ref(null)
  const perms = ref(null)    // { fn:{menuId:级别}, dp:{menuId:范围} } | null
  const ready = ref(false)   // 是否已完成首次水合（守卫等它）
  const isLoggedIn = computed(() => !!user.value)

  // 功能权限判定：fn[menuId] ≥ level（无<查看<办理）。与后端 require_perm 同口径。
  // - perms 为 null（enforce 开且未登录）：读默认允、写默认拒（写接口后端仍 401/403 兜底）。
  // - 缺该菜单项：读允写拒。
  // 单元E：父级 'list'（依申请公开菜单/整体）无自身 fn 时，取 4 个 tab 子点的最高级别
  //        （任一子 tab 满足即视为满足 → 菜单可见性、整体可操作性判断）。
    const LIST_SUBS = ['list.todo', 'list.suspend', 'list.done']
  function can(menuId, level = '查看') {
    const need = FN_RANK[level] ?? 1
    if (!perms.value) return level !== '办理'
    const fn = perms.value.fn || {}
    if (menuId === 'list' && fn['list'] == null) {
      const best = Math.max(0, ...LIST_SUBS.map((k) => FN_RANK[fn[k]] ?? 0))
      return best >= need
    }
    const cur = fn[menuId]
    if (cur == null) return level !== '办理'
    return (FN_RANK[cur] ?? 0) >= need
  }

  async function login(username, password) {
    const res = await api.login(username, password)
    api.setToken(res.token)
    await hydrateFromServer()   // 登录后拉全上下文（含 perms）
    return user.value
  }

  function logout() {
    // 立即清本地会话态 → 跳转不被网络阻塞。先发 logout（此刻 token 仍在，后端才能定位会话删除），
    // 再清 token/user/perms；服务端会话删除在后台完成，失败也不影响本地已登出。
    api.logout().catch(() => { /* 后端失败也已清本地，形同登出 */ })
    api.setToken('')
    user.value = null
    perms.value = null
  }

  // 拉当前上下文：会话用户或 demo 默认操作人（后端 /auth/me 已按 enforce 决定）
  async function hydrateFromServer() {
    try {
      const { user: u, perms: p } = await api.getMe()
      user.value = u || null
      perms.value = p || null
      if (!u && api.getToken()) api.setToken('')   // token 失效则清掉
    } catch {
      user.value = null
      perms.value = null
    }
  }

  // boot 水合：无论有无 token 都问一次后端（demo 也要拿到默认 perms 以驱动网关）
  async function hydrate() {
    if (ready.value) return
    await hydrateFromServer()
    ready.value = true
  }

  return { user, perms, ready, isLoggedIn, can, login, logout, hydrate }
})
