// 菜单结构（照 demo 的 MENU 分组），同时驱动侧栏与面包屑
// icon 使用 Element Plus 图标组件名（全局注册）
export const MENU = [
  {
    group: '收件工作台',
    items: [
      { path: '/intake', id: 'intake', title: '智能收件登记', icon: 'Postcard' },
      { path: '/supplement', id: 'supplement', title: '疑似需补正申请件', icon: 'EditPen' },
      { path: '/reject', id: 'reject', title: '疑似不予受理', icon: 'CircleClose' },
    ],
  },
  {
    group: '办件工作台',
    items: [
      // 办件总览 + 办件管理已合并为「依申请公开管理」（顶部统计 + 全量办件管理）
      // badge 由 AppLayout 按真实数据动态计算（/list=未办结件数，/risk=风险条数），此处不写死
      { path: '/list', id: 'list', title: '依申请公开管理', icon: 'Tickets' },
      { path: '/risk', id: 'risk', title: '风险预警', icon: 'WarningFilled' },
      { path: '/doc-risk', id: 'doc-risk', title: '文书风险识别', icon: 'DocumentChecked' },
    ],
  },
  {
    group: '知识库管理',
    items: [
      { path: '/kb/share', id: 'kb-share', title: '资料共享', icon: 'Files' },
      { path: '/kb/history', id: 'kb-history', title: '历史件', icon: 'Collection' },
      { path: '/kb/web', id: 'kb-web', title: '公开网站', icon: 'Connection' },
      { path: '/kb/law', id: 'kb-law', title: '法律法规', icon: 'Reading' },
    ],
  },
  {
    group: '系统管理',
    items: [
      { path: '/sys/role', id: 'sys-role', title: '角色权限', icon: 'Lock' },
      { path: '/sys/flow', id: 'sys-flow', title: '研判确认配置', icon: 'SetUp' },
      { path: '/sys/risk', id: 'sys-risk', title: '风险规则配置', icon: 'Setting' },
      { path: '/sys/model', id: 'sys-model', title: '模型管理', icon: 'Cpu' },
      { path: '/sys/org', id: 'sys-org', title: '组织机构', icon: 'OfficeBuilding' },
      { path: '/sys/wenhao', id: 'sys-wenhao', title: '文号管理', icon: 'Tickets' },
      { path: '/sys/acct', id: 'sys-acct', title: '账号管理', icon: 'User' },
    ],
  },
]

// 扁平化：path -> { title, group }
export const MENU_INDEX = MENU.reduce((acc, g) => {
  g.items.forEach((it) => {
    acc[it.path] = { title: it.title, group: g.group }
  })
  return acc
}, {})

// 路由 path → 对应的权限菜单 id（用于按页权限拦截；无对应权限点返回 null=不拦，如登录页）。
// 子路由归属：办件详情 /case/:id 归 list；新增账号 /sys/acct/new 归 sys-acct。
export function permIdForPath(path) {
  for (const g of MENU) {
    for (const it of g.items) if (it.path === path) return it.id
  }
  if (path.startsWith('/case')) return 'list'
  if (path.startsWith('/sys/acct')) return 'sys-acct'
  return null
}

// 按当前权限，返回该用户「首个可见菜单」的 path（登录落地/无权改道用）。全无权限返回 null。
export function firstAllowedPath(can) {
  for (const g of MENU) {
    for (const it of g.items) if (can(it.id, '查看')) return it.path
  }
  return null
}
