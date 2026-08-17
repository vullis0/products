// 权限点字典（搬自 demo 的 roleTabsPage 模型）——角色权限矩阵按此渲染。
// 权限模型：每个二级菜单配 功能权限(无/查看/办理) + 数据权限(全部数据/本机关/仅本人/无)。
// 持久化在后端 roles.perms（JSON: {fn:{menuId:级别}, dp:{menuId:范围}}）。
//
// 单元E：『依申请公开办理』拆为 3 个 tab 子权限点——功能权限(fn)各自独立管控
// (待我处理/待外部反馈/已办理)，数据范围(dp)沿用一份 dp['list']（不逐 tab 拆，
// 机构隔离 G0b 零改动）。矩阵里父行 list 只配数据范围，4 个子行各配功能权限。

// 依申请公开办理 · 3 个 tab 子权限点（对应 CaseList 3 个 Tab / 后端 list_cases tab）
export const LIST_SUBS = [
  { id: 'list.todo', t: '待我处理', tab: 'todo' },
  { id: 'list.suspend', t: '待外部反馈', tab: 'suspend' },
  { id: 'list.done', t: '已办理', tab: 'done' },
]

// 功能菜单树：一级分组 → 二级菜单（ops 仅作说明，矩阵按 菜单 粒度配权限）
// 带 subs 的菜单：本行(id)只配数据范围，subs 各配功能权限（fn 用子 id，dp 沿用父 id）
export const PERM_TREE = [
  { g: '收件工作台', menus: [
    { id: 'intake', t: '智能收件登记', ops: ['查看', '上传原件', 'OCR识别核对', 'AI判类确认', '归入经办池'] },
    { id: 'supplement', t: '疑似需补正申请件', ops: ['查看', '人工复核', '生成补正通知书', '转办理'] },
    { id: 'reject', t: '疑似不予受理', ops: ['查看', '人工复核', '出具不予受理告知书', '转办理'] },
  ] },
  { g: '办件工作台', menus: [
    { id: 'list', t: '依申请公开办理', subs: LIST_SUBS,
      ops: ['查看', '认领办件', 'AI检索研判', '采纳依据', '生成文书', '确认答复并办结', '延期答复', '导出/下载', '查看原件'] },
    { id: 'risk', t: '风险预警', ops: ['查看', '复核办理'] },
    { id: 'doc-risk', t: '文书风险识别', ops: ['查看', '文书合规检测'] },
  ] },
  { g: '知识库管理', menus: [
    { id: 'kb-share', t: '资料共享管理', ops: ['查看', '上传资料', '下载', '删除'] },
    { id: 'kb-history', t: '历史件管理', ops: ['查看', '上传历史件', '识别核对', '归档', '下载'] },
    { id: 'kb-web', t: '公开网站管理', ops: ['查看', '新增网址', '编辑', '检索测试'] },
    { id: 'kb-law', t: '法律法规管理', ops: ['查看', '新增法规', '查看全文'] },
  ] },
  { g: '系统管理', menus: [
    { id: 'sys-role', t: '角色权限管理', ops: ['查看', '新增角色', '编辑权限'] },
    { id: 'sys-flow', t: '研判确认配置', ops: ['查看', '配置确认方式'] },
    { id: 'sys-risk', t: '风险规则配置', ops: ['查看', '新增规则', '编辑', '停用'] },
    { id: 'sys-model', t: '模型管理', ops: ['查看', '新增对接', '编辑配置', '测试连接', '启用/禁用'] },
    { id: 'sys-org', t: '组织机构管理', ops: ['查看', '新增机构', '配置别名'] },
    { id: 'sys-wenhao', t: '文号管理', ops: ['查看', '新增文号', '编辑', '删除'] },
    { id: 'sys-acct', t: '账号管理', ops: ['查看', '新增账号', '重置密码', '启用/停用'] },
  ] },
]

// 功能权限级别：办理=含该菜单全部操作，查看=只读，无=不可见
export const PERM_LEVELS = ['无', '查看', '办理']
// 数据权限范围：该菜单可见的数据范围
export const DATA_SCOPES = ['全部数据', '本机关', '仅本人', '无']

// 依申请公开 3 个子权限点 id（前后端共用）
export const LIST_SUB_IDS = LIST_SUBS.map(s => s.id)

// 功能权限(fn)覆盖的权限点 id：普通菜单用自身 id，带 subs 的菜单用其子 id（父 id 不进 fn）
export const FN_IDS = PERM_TREE.flatMap(g => g.menus.flatMap(m => (m.subs ? m.subs.map(s => s.id) : [m.id])))
// 数据范围(dp)覆盖的菜单 id：一律用菜单自身 id（带 subs 的父 id 作为共享数据范围键）
export const DP_IDS = PERM_TREE.flatMap(g => g.menus.map(m => m.id))
// 兼容旧引用
export const MENU_IDS = DP_IDS

// 空白权限（新角色默认全『无』）——fn 含 4 子点，dp 含 list 单键
export const blankPerms = () => ({
  fn: Object.fromEntries(FN_IDS.map(id => [id, '无'])),
  dp: Object.fromEntries(DP_IDS.map(id => [id, '无'])),
})
