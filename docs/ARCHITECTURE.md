# patent-agno2 架构与驱动说明

一句话定位：**人工主导、全程可溯源的中文专利撰写流水线**。每一步 AI 先出结构化草稿，
人审阅/编辑/批注后定稿，反馈回流后再生成——AI 是「打草稿的资深代理师」，人是「拍板的审阅人」。

---

## 1. 分层架构

```
前端 (web/, React+Vite)              后端 (app/, FastAPI)                 数据/外部
─────────────────────────           ──────────────────────────          ─────────────
Chat.tsx      流程编排/时间线         app/server.py  create_app 入口       SQLite (runtime/patent.db)
StageEditor   每阶段编辑器            app/api.py     所有 HTTP 路由         = 单一真相源
DocumentView  文档式渲染(公式/表格/   app/workflow/engine.py  Workflow     DeepSeek (openai 兼容)
              引用chip)               = 编排骨架(每阶段一个方法)            AnySearch / CNIPA
Comparison    逐篇撞车+采纳           app/runner.py  StructuredRunner       (专利检索)
SearchPanel   检索+黑洞进度           = 包 LLM、注入 skill、强制结构化输出
FlowCinema    ⚡一键撰写动画          app/skills.py  资深代理师 persona
                                     app/prompts.py + templates.py 各阶段指令/格式模板
                                     app/models.py  Pydantic 模型(结构化真相)
                                     app/search/    anysearch.py + cnipa.py
                                     app/ingest.py  上传解析(pdf/docx/md/xlsx)
                                     app/renderers.py 导出(markdown/docx/pandoc)
```

**关键点**：`app/models.py` 的 Pydantic 模型是「结构化真相」——每阶段产出都是一个模型对象
（ProjectBrief / DisclosureDraft / SearchResult / PatentComparison / FinalPatentDraft），
存进 SQLite。前端表单、文档视图、导出都是同一份模型的不同「视图」，不会各存一份漂移。

---

## 2. 驱动方式

**前端编排 + 每阶段一次「结构化 LLM 调用」**：

- 流程 5 阶段：`intake 归一化 → disclosure 交底书 → search 检索 → comparison 比对 → final_draft 终稿`。
- 前端（`Chat.tsx` 的 `submitAndSearch`/`generateFinal`、`Comparison` 自动比对、`FlowCinema` 一键流）
  按顺序调各阶段端点；**没有一个「后端一把梭」的大引擎**——每步独立、可暂停、可人工介入。
- 每个阶段在 `engine.py` 里是一个方法：`_run_intake / _run_disclosure / _run_search +
  rerank_citations / compare_one / _run_final_draft`。方法内部调 `runner.run(instructions=…,
  prompt=…, response_model=SomeModel)`。
- `StructuredRunner.run`（`runner.py`）：
  1. system prompt = **`skills.py` 的 persona（base_instructions）** + 该阶段 `prompts.py` 指令；
  2. 用 DeepSeek 的 `response_format=json_object` 强制返回 JSON；
  3. 按 `response_model`（Pydantic）校验，失败重试；截断报 `TruncationError`。
  → 所以「LLM 自由发挥」被夹在 **persona + 阶段指令 + 结构化 schema** 三层约束里。

**人在环中（human-in-the-loop）**：每阶段出草稿即停，`status` 走
`not_started → ready_for_review → approved`；人点「已完成」才 reveal 下一步。

---

## 3. skill / workflow 调用（两层含义）

**(a) skill 层 = persona**（`app/skills.py` 的 `PATENT_AGENT_SKILL`）：一段"资深中国专利代理师"
系统指令，**每次 LLM 调用都前置注入**（`runner.base_instructions`）。它承载不随阶段变的领域规矩
（专利法/审查指南、claims 格式、溯源纪律、图接地、不得插图等）。

**(b) workflow = 阶段方法**（`engine.py`）：每个阶段对应一个"技能动作"——归一化、写交底书、
派生检索词、智能筛选、逐篇比对、组装终稿、局部改写、提澄清问题。这些已被抽成**独立可移植的纯函数库
`/workspace/patent-skills`**（9 个 Agent Skills + `patent_skills/` 纯函数），可在别的 agent 框架里跑；
本产品是它们的一个「带 DB + Web + 人审」的宿主实现。

调用链示例（终稿）：
`api /run/final_draft → engine._run_final_draft → 组 citation pool(仅已采纳) + 图接地指令
→ runner.run(FINAL_DRAFT_INSTRUCTIONS + persona, prompt, FinalPatentDraft)
→ validate_draft_citations 删虚构引用 → _enforce_figures / _normalize_claims → 存库`。

---

## 4. 如何一步步引导改善产出（改善回环）

产出质量不是靠「一次生成得好」，而是靠**回流机制**层层收紧：

1. **知识库热启动**：上传材料(`attachments`)抽成文本，`_extra_context` 在 **intake/disclosure**
   注入（终稿不注入原文，防照抄）。提问即带上资料，回答更准。
2. **澄清问题**：`generate_questions`（raise_questions 技能）针对某阶段找出"答了能提准确度"的少量问题；
   人回答后存 `questions`，下次生成经 `_extra_context` 带回——闭环。
3. **批注 + 局部改写**：文档视图选中即批注；`refine_field` 按指令只改一个字段；标注派生的 feedback
   也经 `_extra_context` 回流。改错了可撤销（revisions）。
4. **检索策展**：检索得到候选池 → `rerank_citations` 自动筛最相关 ≤8（精选，rank 0–7），其余留作备用
   （rank≥900）；比对只跑精选 8 篇。
5. **逐撞车点采纳/否决**：`compare_one` 输出逐字对齐的撞车点，经 `_enforce_verbatim_pairs`（NFKC 归一化
   子串校验）挡掉拼接/臆造引文；人逐点采纳。**只有已采纳的文献进终稿引用池**。
6. **终稿硬约束**：引用池=已采纳；`[[cite:id]]` 溯源 + `validate_draft_citations` 删虚构；图接地
   （真实图数 n → 无图则删附图说明、不出现图N）；claims 格式；数据类内容→表格（不得插图）。

**贯穿全程的两条铁律**：① 一切引用可溯源（`[[cite:id]]` → references）；
② AI 只加工「真实存在的数据」，不编造（图、引文、数值都有对应的存在性/子串校验）。

---

## 5. 部署

- daemon 托管产品 `products/patent-v2/`（`start.sh` 跑 `app.server:app`，读 `$PORT`）——现行唯一实例。
- 前端 `web/` 构建进 `app/web_dist/`，由 FastAPI 同端口 serve（UI 在 `/`，API 在 `/api/*`）。
- 改后端必须重启 daemon 实例才生效（前端改动重新 build 即可，静态文件热更）。
- 密钥只在 `.env`（`PATENT_API_KEY` / `ANYSEARCH_API_KEY`），不进代码。
