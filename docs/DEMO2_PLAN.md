# Demo2 建设方案（Plan）

> 在 Demo1（≤v24，且 v25–v29 的 benchmark/可专利性闸门/发散维度/批注导入/对比表已并入）基础上的一轮结构性重构。
> 本文 = 需求全集 + 架构决策 + 技术基座 + 逐项排期。产物定位、Agent 形态、第二评审模型、流程图深度均已与需求方锁定。

---

## 0. 一句话定位
一条 **对话驱动、Agent 编排、确定性内核守卫** 的中文**交底书**生成流水线：用户多轮对话补信息，Agent 逐个提问（一次一个、CC 选项式）、信息够了才启动对应内核工具、可直接改产出物；最终产物是**合格的正式交底书**（不再是 4 册专利终稿）。

## 1. 已锁定决策
| 项 | 决策 |
|---|---|
| 最终产物 | **只做正式交底书**；砍 4 册专利终稿；终稿页改造成「提问-反馈 MD 表 + 版本存档」 |
| Agent 形态 | **薄编排层 + 确定性内核**；工具集含"直接改 artifact"；自动/手动双档 |
| 多轮/思考基座 | **DeepSeek V4 思考模式 + 工具调用**（见 §3）；**全线 deepseek-v4-flash 正式版**（Agent 能力已超 v4-pro，2026-08 公测上线，调用方式不变），effort=max |
| 第二评审模型 | **Kimi K2/K3（Moonshot，OpenAI 兼容）**——生成正式交底书环节双模型自评 |
| 流程图编辑 | **mermaid 源码编辑 + 横竖模版 + CNIPA 白底黑框标准样式**（先做这一档，不做拖拽 WYSIWYG） |
| 用词规范 | **精编规范表 + 真实交底书 few-shot + 去 AI 腔**（不训练模型） |

## 2. 目标链路
```
对话 / 文件上传（顶部分类下拉）
   → 归一化（生成交底书初版，后续按对话不断迭代）
   → 检索（分类导向；方向不明则选项式问用户）
   → 对比（每篇一张 MD 表，点行→右侧原文定位）
   → 生成/总结新颖点
   → 正式交底书（DeepSeek + Kimi 双模型自评）
全程：Agent 逐个提问补信息，够了才推进；任意产出物存版本、可回退。
```
分类枚举（下拉）：通用 / 半导体·电路 / 材料 / 化学·医药 / 机械·结构 / 电子 / 通信 / 算法·技术 / 生物 / 能源 / 其他。

## 3. 技术基座：DeepSeek V4 思考模式 + 工具调用
这是 Demo2 的脊梁，直接支撑 #2（Agent 多轮）与 #11（思考过程可见）。

**Agent 循环**（单个 user 轮内可多次 thinking + tool call）：
```
thinking → tool_call → tool_result → thinking → tool_call → … → 最终 content（tool_calls=None 时收尾）
```

**工程约束（务必遵守，否则 400）**
- 请求开启思考：`extra_body={"thinking": {"type": "enabled"}}` + `reasoning_effort`（agent 用 `max`）。
- **带 `tools` 的请求，后续所有请求必须完整回传 `reasoning_content`**；实现上直接 `messages.append(response.choices[0].message)`（自带 content + reasoning_content + tool_calls）。
- 循环直到 `tool_calls is None`，其间每个 tool 结果以 `{"role":"tool","tool_call_id":…,"content":…}` 追加。
- 思考模式**不支持** `temperature/top_p/presence_penalty/frequency_penalty`（设了不报错但不生效）。
- effort 映射：v4-pro 下 `low→high / high→high / xhigh→max / max→max`；v4-flash 下 `low→low / high→high / xhigh→high / max→max`。（2026-08 初 pro 映射将更新，接入时复核。）

**模型选型（更新）**：DeepSeek-V4-Flash **正式版**（2026-08 公测）Agent 基准已**远超 V4-Pro-Preview**，故 **Agent 编排与各阶段工具统一用 `deepseek-v4-flash` + effort=max**——单一模型、成本更低、调用方式不变，不再引入 pro/flash 双档。第二评审仍用 Kimi（异源防自嗨）。

**对我们代码的影响**
- 新增一条 **Agent 编排路径（tool-calling 循环 + reasoning_content 捕获/回传）**，与现有 `StructuredRunner`（各阶段 `response_format=json_object` 结构化输出）**分工**：Agent 负责"对话+决定调哪个工具"，工具内部仍走结构化阶段函数（守卫不变）。
- `reasoning_content` 落库/透传 → 前端每步可折叠展示"AI 思考过程"（#11，基本白送）。

## 4. 工具契约（Agent 的"手" = 现有确定性函数）
Agent 只"派活"，动刀的是带守卫的内核工具，每次改动=一次可审计、可回退的 revision：
| 工具 | 作用 | 复用现状 |
|---|---|---|
| `ask_clarifying(question, options[])` | 逐个选项式提问（3 选项 + 第4项自填） | ClarifyingQuestion 扩结构化选项 |
| `ingest / normalize` | 上传抽取 / 归一化成交底书初版 | 已有（轻量抽取 + `_run_disclosure`） |
| `refine_field(stage, field, instruction, list_index?)` | **对话直接改某字段/某列表项**，其余逐字保留 | 已有（v28 逐字段改写） |
| `apply_annotation` | 逐字段落实批注 | 已有（v28） |
| `search(terms, category)` | 检索词生成 + 检索 | 已有，需分类导向重写 |
| `compare_one` | 逐篇撞车比对（MD 表 / 定位） | 已有（v29 两级表） |
| `position_novelty` | 收敛新颖点 | 已有 |
| `self_eval_dual` | 双模型自评（DeepSeek + Kimi） | 自评框架已有，接第二模型 |
| `run_stage / regenerate` | 重跑某阶段 | 已有 |

守卫铁律不动：反捏造（缺数据留白 `［待填写：…］`）、逐字撞车校验、引用池 `[[cite:id]]`、格式规范、revisions 审计。

## 5. 十二项需求 → 现状与归期
| # | 需求 | 现状 | 归期 | 备注 |
|---|---|---|---|---|
| 1 | 左栏常驻 + 分类下拉 + 新链路 | 左栏/流程导航已有 | 一期 | 加分类枚举；产物切交底书 |
| 2 | 主 Agent 多轮 / 逐个提问 / 选项式 / 自动·手动 | 无（Demo1 删了 chat） | 一期 | **脊梁**，基座见 §3 |
| 3 | 双模型自评（DeepSeek + Kimi） | 自评框架已有 | 二期 | 需 Moonshot key |
| 4 | Benchmark / 授权专利反推 / 模型能力对比 | v25 骨架已有 | 三期 | 扩多模型对比 |
| 5 | 流程图 mermaid 在线编辑 + 模版 + 标准样式 | 服务端渲染已有 | 三期 | 源码编辑档 |
| 6 | 检索重写：分类导向 / 方向选项 / 检索词优化 | 已有 basic | 二期 | 挂 §4 选项式提问 |
| 7 | 交底书用词规范 | 去 AI 腔已有 | 二期 | 规范表 + few-shot |
| 8 | 对比重构：每篇一表 / 多同向撞车点 / 优先级 / 点行定位 | **v29 已做 ~80%** | 二期 | 列头改 + 分类预设维度词 |
| 9 | 去除表单样式 | 双视图已有 | 二期 | 删表单视图 |
| 10 | 终稿页→提问-反馈 MD 表 + 版本存档 | history 已有 | 三期 | 加 Q&A 表 |
| 11 | 每步思考过程可见 | 无 | 三期 | §3 已备 reasoning_content，白送 |
| 12 | 批注不丢 / 增删改撤销 / 单独提交小修 | **v28 已做 ~85%** | 三期 | 补逐条编辑·撤销·新增 |

## 6. 排期（2 周 = 10 工作日；第三期为 buffer/加分）
| 期 | 天 | 任务 | 依赖/风险 |
|---|---|---|---|
| **P0 探险** | D1 上午 | 最小 Agent 闭环：thinking+tools 跑通"提一个问 + 调 `refine_field` 改交底书 + 回传 reasoning_content" | **先探掉最大风险** |
| **一期·脊梁** | D1 下午–D2 | Runner 扩 tool-calling 循环 + reasoning_content 捕获/回传；工具注册表 | tool-calling 稳定性 |
| | D2–D4 | 薄 Agent 编排层：对话页回归、逐个选项式提问、"信息够没够"判定、自动/手动双档 | 手感需来回调 |
| | D4 | Agent→artifact 直接改（refine_field 等接入 + 版本存档 + 定位高亮） | 复用 v28/v29 |
| | D4 | 分类枚举下拉 | 易 |
| | D5 | 产物切"正式交底书"、下线 4 册终稿、一期联调 | |
| **二期·质量** | D6 | #3 Kimi 第二评审（双模型自评） | **需 Moonshot key** |
| | D7 | #6 检索重写（分类导向 + 方向选项 + 检索词优化） | |
| | D8 | #7 用词规范（规范表 + few-shot + 去 AI 腔） | |
| | D9 | #8 对比列头重构 + 分类预设维度词；#9 去表单 | 多为差量 |
| | D10 | 二期联调 + benchmark 快速回归 | |
| **三期·增强** | D11–D14（buffer） | #5 mermaid 源码编辑+模版+标准样式(~1.5d)；#10 Q&A MD 表+存档整合(~1d)；#12 批注编辑/撤销/新增(~0.5d)；#11 思考过程折叠(~0.5d)；#4 benchmark 多模型对比(~1d) | 顺则多交付，不影响主线 |

**结论**：一期+二期 = 可对外演示的完整 Demo2，**2 周现实可达（紧）**；三期当 buffer，不写进 2 周硬承诺。#11 因 §3 基座已就绪，从"可能砍"升级为"低成本必得"。

## 7. 风险与外部依赖
1. **Agent 层稳定性**——tool-calling 可靠度、"信息够没够"判定、"改 artifact 但守卫不丢"。→ D1 用 P0 探险最小闭环先验证再堆功能。（§3 的原生 thinking+tools 已大幅降险。）
2. **Moonshot(Kimi) API key**——没有则 #3 阻塞。**需你提供**。
3. **交互手感调优**——问得对不对、选项合不合理、自动/手动手感，吃你我评审来回节奏。
4. **单一模型简化**——已确认全线用 `deepseek-v4-flash` 正式版（Agent 能力超 v4-pro），不再需要 pro/flash 双档配置，风险与成本同步下降。

## 8. 不改的铁律（Demo1 继承）
- 反捏造第一优先：缺数据留白 `［待填写：…］`，绝不编造数值/材料/公开号。
- 每处在先技术 `[[cite:id]]` 可溯源；撞车点只来自真实全文（逐字校验）。
- 人是一等公民：任意产出可编辑/回退，每次改动进 revisions 审计。
- Agent 只编排，守卫由确定性内核代码强制——**要 agent 的交互感，不要 agent 的不可控**。

## 9. 密钥（不进代码，仅 .env）
`DEEPSEEK_API_KEY` / `PATENT_API_KEY`（已有）、`ANYSEARCH_API_KEY`（已有）、**新增 `MOONSHOT_API_KEY`（Kimi）**。`.env` 已 gitignore；打包只发 `.env.example`。
