# AI 设计师个人作品集首版 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `myweb` 中实现一个可运行、可预览的 React + Vite 暗色 AI 设计师个人作品集单页。

**Architecture:** 用 Vite 提供最小 React 应用，`App.jsx` 编排五个区块组件。所有个人资料和媒体资源放在 `src/data/content.js`，CSS 令牌与页面样式分离，IntersectionObserver 为区块增加轻量进入动效。

**Tech Stack:** React 18、Vite、原生 CSS、Lucide React 图标。

---

### Task 1: 初始化 Vite 项目与内容数据

**Files:**
- Create: `myweb/package.json`
- Create: `myweb/index.html`
- Create: `myweb/src/main.jsx`
- Create: `myweb/src/data/content.js`

- [ ] **Step 1: 写入 Vite 配置与启动脚本**，配置 `dev`、`build`、`preview` 命令并加入 `react`、`react-dom`、`lucide-react` 依赖。
- [ ] **Step 2: 写入内容数据**，定义品牌、个人资料、统计、项目、能力、导航、联系方式与远程媒体占位 URL。
- [ ] **Step 3: 写入入口**，在 `main.jsx` 挂载 `App` 并引入全局样式。

### Task 2: 创建页面区块组件

**Files:**
- Create: `myweb/src/App.jsx`
- Create: `myweb/src/components/SectionLabel.jsx`
- Create: `myweb/src/components/HeroSection.jsx`
- Create: `myweb/src/components/AboutSection.jsx`
- Create: `myweb/src/components/WorkSection.jsx`
- Create: `myweb/src/components/CapabilitiesSection.jsx`
- Create: `myweb/src/components/ContactSection.jsx`

- [ ] **Step 1: 实现 App 编排**，消费数据并使用 IntersectionObserver 为区块追加 `is-visible`。
- [ ] **Step 2: 实现 Hero**，完成视频背景、导航锚点、联系按钮、状态信息和首屏标题。
- [ ] **Step 3: 实现 About**，完成图像、介绍、联系方式和统计数据。
- [ ] **Step 4: 实现 Work**，按主卡/次卡交错结构渲染项目。
- [ ] **Step 5: 实现 Capabilities 与 Contact**，完成能力卡、邮箱、社交链接、返回顶部动作。

### Task 3: 实现暗色视觉系统与响应式布局

**Files:**
- Create: `myweb/src/styles/tokens.css`
- Create: `myweb/src/styles/global.css`

- [ ] **Step 1: 定义令牌**，包括黑曜背景、冷白文字、荧光青强调色、8px 间距刻度、8px/12px 圆角、边框与动画时长。
- [ ] **Step 2: 实现全局 reset、版心、滚动条、按钮、导航和区块基础样式**。
- [ ] **Step 3: 实现项目卡片、人物图、能力卡和联系区的非对称布局与 hover 状态**。
- [ ] **Step 4: 添加 `max-width: 900px` 响应式规则和 `prefers-reduced-motion` 降级。**

### Task 4: 构建验证与本地预览

**Files:**
- Modify: `myweb/src/data/content.js`（仅在媒体 URL 不可访问时切换备用 URL）

- [ ] **Step 1: 运行 `npm install` 安装依赖**。
- [ ] **Step 2: 运行 `npm run build`，确认构建成功且无编译错误**。
- [ ] **Step 3: 启动 `npm run dev -- --host 0.0.0.0`，确认本地 URL 可访问并检查五个区块与锚点跳转**。
- [ ] **Step 4: 使用桌面浏览器检查 1440px 左右视口，确认内容不重叠、版心受控、视频失败时仍有背景色兜底**。
