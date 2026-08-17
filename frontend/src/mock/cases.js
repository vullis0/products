// 办件工作台 · 纯展示/配置常量（非业务数据；真实数据全部走后端 API）。
// 说明：原演示案件数组与经办人→科室写死映射已随 RBAC 纯化移除
// （案件受理机构名改由后端 org 数据驱动）。此处仅保留与后端解耦的纯展示映射。

// 申请内容 → 业务类别（列表标签展示用，纯文本关键词归类，无身份/机构写死）
export function itemCategory(c) {
  const t = c.content || ''
  if (t.includes('举报') || t.includes('投诉')) return '信访举报'
  if (t.includes('排污') || t.includes('环境') || t.includes('企业')) return '生态环境'
  if (t.includes('征地') || t.includes('补偿') || t.includes('道路')) return '征地补偿'
  if (t.includes('宅基地')) return '宅基地'
  if (t.includes('土地') || t.includes('出让')) return '土地出让'
  if (t.includes('工程') || t.includes('招投标') || t.includes('立项')) return '工程建设'
  return '其他'
}

// 经办人只选择高层研判类型；官方模板具体情形由后台 AI 补判。
export const TYPE_OPTS = [
  { v: '公开类答复函|已主动公开', t: '可以公开 · 已主动公开（告知网站链接）' },
  { v: '公开类答复函|予以公开', t: '可以公开 · 予以公开（随函附材料）' },
  { v: '非公开类答复函|', t: '不予公开' },
  { v: '无法提供答复函|', t: '无法提供' },
  { v: '第三方征求意见|', t: '第三方征求意见' },
]
