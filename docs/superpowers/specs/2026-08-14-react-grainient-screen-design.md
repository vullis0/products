# React Grainient 大屏迁移设计

## 目标

将扫码报名与大屏抽奖页面迁移为 React，并使用 Grainient 的 OGL/WebGL shader 作为统一动态背景，同时保持现有抽奖接口、主持人后台和业务状态不变。

## 架构

- `public/screen.html` 只提供 React 根节点并加载构建产物。
- `client/screen/` 保存 React 页面、Grainient 组件和样式入口。
- esbuild 将 JSX、React、OGL 和页面逻辑打包为 `public/screen-bundle.js`。
- `prestart` 在服务启动前构建；测试和检查命令也验证构建产物。

## 行为

- 页面首次加载并行请求二维码和公开状态，随后通过 SSE 接收实时状态。
- `/screen?view=register` 始终显示二维码报名阶段；`/screen` 根据待机、滚动、揭晓状态切换。
- Grainient 使用用户给出的蓝黑参数，位于所有内容下方。
- WebGL2 初始化失败时保留静态蓝色渐变；页面隐藏或背景离屏时暂停渲染。
- `prefers-reduced-motion` 下只渲染静态帧。
- 现有彩纸动画保留，但继续尊重低动态偏好。

## 验证

- 自动测试锁定 React 根节点、构建产物和报名视图参数。
- 浏览器覆盖扫码报名、滚动开奖、揭晓三种状态以及 WebGL 不可用降级。
- 桌面和手机截图检查无空白、遮挡或溢出，并采集首屏与帧率数据。
