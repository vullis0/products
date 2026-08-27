# 专利撰写 · 人工主导 + 全程溯源

一条**人工主导、全程可溯源、由确定性代码守卫**的中文专利撰写流水线。AI 每步先出结构化草稿，
人审阅/编辑/批注后定稿，代码守住 CNIPA 格式与溯源底线。

- **设计理由与取舍**（为什么是工作流而非 agent/skill、能改进什么）：见 [`docs/DESIGN.md`](docs/DESIGN.md)
- **结构与驱动**（有什么、在哪、怎么跑起来）：见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

## 三条架构铁律

1. **单一事实源，人机同轨** — 每阶段产物是一份结构化 Pydantic 模型；AI 生成它、人编辑它、
   下游读它，同一份数据。markdown/docx/前端只是它的渲染视图。
2. **溯源是数据契约** — 每条在先专利是一个 `Citation`（稳定 id + 公开号 + url + 快照 + 时间戳），
   从检索一路结构化传到终稿；正文用 `[[cite:<id>]]` 标记，校验层拦截虚构引用。
3. **人工是一等公民** — 可编辑任意字段（回流主轨）、逐条增删对比专利、逐撞车点采纳/否决、
   给定点指令让 AI 局部改写（非整段重跑）；每轮修改进 `revisions` 审计记录。

## 流程（5 阶段）

`归一化 → 技术交底书 → 专利检索(+智能筛选8篇) → 逐篇撞车比对(逐撞车点采纳) → 终稿`

每步出草稿即停，人拍板才进下一步；也可用「⚡ 一键撰写」全自动跑完（中途问几个关键问题，
全自动采纳、结果仍可编辑）。

## 终稿检查与正式导出

终稿生成后显示“必改 / 建议 / 待确认”三类问题。正式导出不信任前端缓存，后端会重新检查；
存在未豁免的客观必改项时返回 HTTP 409，建议和待确认不阻断导出。有真实附图但未选择摘要附图时，
系统默认使用图1并提示人工确认，也可在终稿页切换为其他有效图号。

正式 ZIP 按以下固定顺序输出：

- 无图（3份）：`01-说明书摘要.docx`、`02-权利要求书.docx`、`03-说明书.docx`。
- 有图（5份）：`01-说明书摘要.docx`、`02-摘要附图.docx`、`03-权利要求书.docx`、
  `04-说明书.docx`、`05-说明书附图.docx`。

内部对比来源、规避说明、终稿术语锁和带文件名/行号的源码核验只用于网页审阅，不进入正式申报正文。
正式附图检查黑白或近灰度、非空和基本可辨识度；位图短边至少472像素、长边至少709像素，
SVG 显式线宽不小于1像素（约0.75磅），无法可靠判定的项目进入待确认。人工“不适用”只开放给规则明确
允许豁免的问题且必须填写理由；对应问题正文、字段或权项变化后，旧豁免因问题指纹变化自动失效。

## 运行（沙盒）

```bash
# 1. 核心依赖（无 ML/浏览器）
.venv/bin/python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements-core.txt

# 2. 配置密钥（不进代码）
cp .env.example .env      # 填 PATENT_API_KEY / DEEPSEEK_API_KEY；可选 ANYSEARCH_API_KEY

# 3. 起服务（UI 在 /，API 在 /api/*，单端口）
.venv/bin/python -m uvicorn app.server:app --host 0.0.0.0 --port 8800
# 打开 http://<host>:8800/

# 4.（可选）CNIPA 实时检索
.venv/bin/python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements-cnipa.txt
.venv/bin/python -m playwright install chromium

# 5.（可选）服务端流程图配图：mmdc 复用 Playwright Chromium，见 .asteam/setup.sh
```

作为 asteam 托管产品：`products/patent-v2/app.toml`（daemon 读 `$PORT` 起、`/api/health` 探活）。
前端源码在 `web/`，构建产物在 `app/web_dist/`（随包发布，开箱即跑）。

## 技术栈

FastAPI + 自研 `StructuredRunner`（OpenAI 兼容 SDK → DeepSeek，强制 Pydantic 结构化输出）+
SQLite 单一真相源 + React/Vite 前端。**不依赖任何 agent 框架**——这是刻意的确定性工作流选择，
理由见 `docs/DESIGN.md`。

## 测试

```bash
.venv/bin/python -m pytest tests/ -q
```
