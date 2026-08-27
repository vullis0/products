# 系统 Chrome 附图渲染后备设计

## 目标

当后端环境没有 Python Playwright、也没有 Playwright 管理的 Chromium，但机器已安装 Chrome、Chromium、Edge 或 Brave 时，仍能生成符合现有约束的说明书附图 SVG 和 PNG。手机端浏览器仅发起请求和展示标准图片，不依赖手机端安装 Chrome。

## 根因

当前 `app/mermaid.py` 只扫描 Playwright 浏览器缓存，并要求 Python Playwright 可导入。当前虚拟环境没有 Playwright，缓存中也没有 Chromium，因此 `/api/projects/{pid}/figures/generate` 在读取交底书前就返回 503。机器实际安装的 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` 没有被识别。

## 方案

渲染器按以下顺序选择：

1. 已安装的 `mmdc` 和可用浏览器。
2. Python Playwright 和可用浏览器。
3. 系统浏览器的无头命令行模式。

浏览器发现顺序为显式环境变量、Playwright 缓存、操作系统常见安装路径、`PATH`。系统浏览器后备使用独立临时用户目录，关闭扩展和后台网络，把仓库内置的 `mermaid.min.js` 与待渲染源码放入临时目录。生成 SVG 时从浏览器完成后的 DOM 中取回 Base64 编码结果；生成 PNG 时把已生成 SVG 放入固定大小的白底页面并截图。所有临时文件在成功或失败后清理。

## 安全和质量

- 不访问外网，不加载远程脚本或图片。
- Mermaid 源码通过 Base64 传递，不直接拼入脚本字符串。
- SVG 转 PNG 继续先经过现有申报附图安全检查。
- 输出必须存在、非空，并校验 SVG/PNG 文件签名；失败不保留半成品。
- 保留现有 CNIPA 黑白样式、尺寸上限和现有 Playwright/mmdc 行为。

## 验证

- 单元测试覆盖系统浏览器发现、后备选择、失败清理和 SVG 视口解析。
- 在当前无 Playwright、但有 Google Chrome 的环境运行真实 Mermaid SVG/PNG 集成测试。
- 调用真实项目附图生成 API，确认返回成功、图像可读取、健康检查报告渲染可用。
- 运行相关后端测试和完整后端回归。

