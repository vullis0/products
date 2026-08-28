# AI 设计师个人作品集首版设计规格

## 目标

构建一个暗色、高级、克制且带有科技感的 PC 端 AI 设计师个人作品集单页，先使用可替换的占位内容与媒体资源，确保可以在本地运行和预览。

## 视觉方向

采用“黑曜实验室”方向：近黑背景 `#090A0C`，冷白文字、雾灰辅助文字、荧光青作为少量强调色。页面以“个人设计档案”为叙事线索，使用细线、编号、状态标签和非对称大图布局，避免模板化三列网格和大面积渐变。

## 页面结构

1. **Hero**：全屏视频背景，深色遮罩与细微噪点层；顶部品牌标识、居中锚点导航、右侧联系按钮；左下主标题与身份副标题；底部显示年份、地点、合作状态和滚动提示。
2. **About**：人物占位图、个人介绍、邮箱/社交联系方式和三项项目数据，使用 `01` 编号。
3. **Selected Work**：四个项目，采用一张大主卡和三张交错宽度卡片；图片可由数据文件替换；hover 只进行轻微上移、图片缩放与信息层显现。
4. **Capabilities**：四张能力卡片，展示 AI-native thinking、Visual systems、Prototyping、Creative direction。
5. **Contact**：接近整屏高度的收尾区，包含大标题、邮箱、社交链接、返回顶部动作和状态标识。

## 内容与数据

所有可替换文本、项目数据、图片 URL、视频 URL、联系方式放在 `src/data/content.js`。组件只消费数据，不在 JSX 中散落个人资料。

## 技术架构

- React + Vite，使用原生 CSS，不引入 UI 组件库。
- `src/App.jsx` 负责区块编排与滚动进入状态。
- `src/components/` 存放五个区块组件与共享的 `SectionLabel`、`ArrowUpRight` 等小组件。
- `src/styles/tokens.css` 定义颜色、间距、圆角、阴影和动画令牌；`src/styles/global.css` 定义布局、响应式和组件样式。
- Hero 视频使用 `autoPlay muted loop playsInline`，同时提供 poster 静态图和无视频时的背景色兜底。
- 使用 IntersectionObserver 为区块添加一次性 `is-visible` 类；导航采用原生锚点与 `scroll-behavior: smooth`。

## 响应式与可访问性

- 内容版心最大宽度 `1700px`，左右 padding 在大屏为 `48px`，窄屏递减为 `24px`。
- PC 端优先，`max-width: 900px` 时项目布局改为单列，导航隐藏为简洁菜单提示，所有文字和按钮保持可读。
- 图片具有明确 `alt`，装饰性视频设置 `aria-hidden`，按钮提供可见文本和焦点状态。
- 尊重 `prefers-reduced-motion`，关闭非必要过渡和进入动画。

## 验证标准

- `npm run build` 成功生成 Vite 构建产物。
- 开发服务器可以访问首页，五个区块均可见，导航能跳转到对应区块，联系按钮能滚动到收尾区。
- 桌面宽度约 1440px 时版心不超过 1700px，项目卡片不重叠；窄屏时内容不溢出。
