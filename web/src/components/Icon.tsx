// 极简线性图标（Feather/Lucide 风）——取代原彩色 emoji，消除专业工具界面里的突兀感。
// 单色描边用 currentColor，跟随主题色（--ink/--accent…）自动变色；1.5px stroke、圆角线帽。
// 用法：<Icon name="doc" />（默认 1em，随字号）或 <Icon name="bell" size={16} />。
// 功能性字符（✓▾▸✕↶⟳⇥⤢）不在此列——它们本就极简、保留原样。

import type { CSSProperties } from 'react'

export type IconName =
  | 'paperclip' | 'doc' | 'target' | 'wrench' | 'chat' | 'palette' | 'books'
  | 'history' | 'stethoscope' | 'bell' | 'search' | 'download' | 'scale'
  | 'menu' | 'brain' | 'clipboard' | 'warn' | 'bolt' | 'sparkles' | 'pen'
  | 'moon' | 'sun' | 'flowchart' | 'info' | 'check-circle' | 'x-circle'
  | 'edit' | 'star'

// 每个图标的 <path>/<primitive> 内容（在 24x24 viewBox、stroke 模式下绘制）。
const PATHS: Record<IconName, JSX.Element> = {
  // 回形针（资料库/附件）
  paperclip: <path d="M21 8.5l-9.2 9.2a4 4 0 0 1-5.7-5.7l9.2-9.2a2.7 2.7 0 0 1 3.8 3.8l-9.2 9.2a1.3 1.3 0 0 1-1.9-1.9l8.5-8.5" />,
  // 文档（交底书）
  doc: <><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5" /><path d="M9 13h6M9 17h6" /></>,
  // 靶心（新颖点/目标）
  target: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="4" /><circle cx="12" cy="12" r="1" /></>,
  // 扳手（补强/工具）
  wrench: <path d="M14.7 6.3a4 4 0 0 0-5.2 5l-6 6a1.7 1.7 0 0 0 2.4 2.4l6-6a4 4 0 0 0 5-5.2l-2.6 2.6-2.2-.4-.4-2.2z" />,
  // 对话气泡
  chat: <path d="M21 11.5a8 8 0 0 1-11.6 7.1L4 20l1.4-5.4A8 8 0 1 1 21 11.5z" />,
  // 调色板（流程图/绘图）
  palette: <><path d="M12 3a9 9 0 1 0 0 18 2 2 0 0 0 2-2 2 2 0 0 1 2-2h1.5a3.5 3.5 0 0 0 3.5-3.5C21 6.7 17 3 12 3z" /><circle cx="7.5" cy="10.5" r="1" /><circle cx="12" cy="7.5" r="1" /><circle cx="16.5" cy="10.5" r="1" /></>,
  // 书堆（对比文献）
  books: <><path d="M4 19V6a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v13" /><path d="M9 19V8a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v11" /><path d="M4 19h16" /><path d="M14 19l2.5-11 3 .7L17 19" /></>,
  // 时钟（历史版本）
  history: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>,
  // 听诊器（可专利性评估）
  stethoscope: <><path d="M5 3v5a4 4 0 0 0 8 0V3" /><path d="M9 15v1a5 5 0 0 0 10 0v-2" /><circle cx="19" cy="12" r="2" /></>,
  // 铃铛（通知）
  bell: <><path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" /><path d="M13.7 21a2 2 0 0 1-3.4 0" /></>,
  // 放大镜（检索）
  search: <><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></>,
  // 下载
  download: <><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="M7 10l5 5 5-5" /><path d="M12 15V3" /></>,
  // 天平（比对）
  scale: <><path d="M12 3v18" /><path d="M6 21h12" /><path d="M3 8l4-4 4 4" /><path d="M13 8l4-4 4 4" /><path d="M3 8a4 2 0 0 0 8 0" /><path d="M13 8a4 2 0 0 0 8 0" /></>,
  // 汉堡菜单
  menu: <path d="M4 6h16M4 12h16M4 18h16" />,
  // 脑（深度思考）
  brain: <path d="M9.5 4a2.5 2.5 0 0 0-2.4 3.2A2.5 2.5 0 0 0 5 12a2.5 2.5 0 0 0 2 4 2.5 2.5 0 0 0 5 .5V4.5A2.5 2.5 0 0 0 9.5 4zm5 0a2.5 2.5 0 0 1 2.4 3.2A2.5 2.5 0 0 1 19 12a2.5 2.5 0 0 1-2 4 2.5 2.5 0 0 1-5 .5" />,
  // 剪贴板（待办/复制）
  clipboard: <><rect x="8" y="3" width="8" height="4" rx="1" /><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2" /></>,
  // 警告三角
  warn: <><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" /><path d="M12 9v4" /><path d="M12 17h.01" /></>,
  // 闪电（一键/冲刺）
  bolt: <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8z" />,
  // 星火（AI 优化）
  sparkles: <><path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6L12 3z" /><path d="M18 15l.8 2.2L21 18l-2.2.8L18 21l-.8-2.2L15 18l2.2-.8L18 15z" /></>,
  // 钢笔（改写/批注）
  pen: <><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z" /></>,
  // 月亮（暗色主题）
  moon: <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />,
  // 太阳（亮色主题）
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>,
  // 流程图（节点图）
  flowchart: <><rect x="4" y="3" width="7" height="5" rx="1" /><rect x="13" y="16" width="7" height="5" rx="1" /><path d="M7.5 8v4a2 2 0 0 0 2 2h7" /></>,
  // 信息（通知 info）
  info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v5" /><path d="M12 8h.01" /></>,
  // 成功勾（通知 success）
  'check-circle': <><circle cx="12" cy="12" r="9" /><path d="m8.5 12 2.5 2.5 4.5-5" /></>,
  // 失败叉（通知 error）
  'x-circle': <><circle cx="12" cy="12" r="9" /><path d="m9 9 6 6M15 9l-6 6" /></>,
  // 编辑（铅笔）
  edit: <><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z" /></>,
  // 星标（收藏/当前版本）
  star: <path d="M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8-6.2-3.3-6.2 3.3 1.2-6.8-5-4.9 6.9-1z" />,
}

export function Icon({ name, size, className, style, strokeWidth = 1.6 }: {
  name: IconName
  size?: number | string        // 默认 1em，随字号缩放
  className?: string
  style?: CSSProperties
  strokeWidth?: number
}) {
  const s = size ?? '1em'
  return (
    <svg
      className={className}
      style={{ display: 'inline-block', verticalAlign: '-0.14em', flex: 'none', ...style }}
      width={s} height={s} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={strokeWidth}
      strokeLinecap="round" strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  )
}
