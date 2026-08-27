# 重构计划：从"交底书迭代"转向"终稿迭代"

## 当前架构问题
- Agent 在交底书阶段进行深度澄清和多轮优化（max_subturns 28）
- 终稿阶段只是一次性生成，用户只能通过 refine_final_field 逐字段修改
- 用户目标：生成**质量非常高的终稿**，而非交底书

## 改造目标
**新流程**：给技术点 → 归一化 → 交底书（快速生成） → 检索 → 比对 → **终稿（反复优化、多轮迭代）**

## 核心改动

### 1. 调整 Orchestrator 系统提示（app/agent/orchestrator.py）
**现状**：强调"交底书是关键的中间产物"，交底书完善后才生成终稿  
**改为**：
- 交底书定位为"快速草稿"，只需包含核心信息即可进入检索
- 终稿是**最终交付物**，需要多轮打磨
- 归一化时机提前：核心字段齐备即可，不要过度打磨交底书
- 终稿阶段增加agent主动优化：自评、追问、迭代改进

### 2. 修改流水线状态判断（app/agent/tools.py）
**_pipeline_status() 函数**：
- 当前："打磨终稿（用 refine_final_field 改权项/说明书/摘要，或提示用户导出三册申请文书）"
- 改为："优化终稿（自评质量→据扣分项主动改进→追问缺失细节→迭代优化，直到高质量）"

### 3. 增加终稿自评工具（app/agent/tools.py）
```python
def _get_final_patentability(_args: dict) -> str:
    """终稿质量自评：CNIPA格式规范性、技术公开充分性、权利要求保护范围、引用正确性"""
    # 类似 get_patentability 但针对 FINAL_DRAFT
    # 返回：格式问题、缺失细节、可改进点
```

### 4. 调整子轮数限制
- 交底书阶段：减少到 10-12 subturns（快速生成，不过度打磨）
- 终稿阶段：提高到 20-28 subturns（允许多轮迭代）

### 5. 修改系统提示重点

**交底书阶段（简化）**：
```
【交底书阶段目标】快速形成技术描述草稿，包含：
- 技术领域、要解决的问题、核心创新点、实施方式
- 关键信息齐备即可，无需过度打磨
- 达到归一化时机立即进入检索，不要反复修改交底书
```

**终稿阶段（强化）**：
```
【终稿阶段目标】生成符合国家标准的高质量专利申请文书：
- 生成后主动自评（get_final_patentability）
- 据自评结果主动优化：
  * 格式问题 → 用 refine_final_field 修正
  * 技术细节缺失 → ask_user 追问关键参数
  * 权利要求不清晰 → 重写权项
  * 说明书公开不充分 → 补充实施例
- 多轮迭代直到质量达标（自评 ≥ 85分）
- 最后提示用户导出
```

### 6. Prompt 模板调整（app/prompts.py）

**DISCLOSURE_INSTRUCTIONS**：简化，减少质量要求  
**FINAL_DRAFT_INSTRUCTIONS**：增强，加入多轮优化指引

### 7. 终稿生成后的自动优化流程

在 `_run_final_draft` 生成后，agent 应该：
1. 调用 `get_final_draft` 查看内容
2. 调用 `get_final_patentability` 自评质量
3. 据自评结果主动改进（refine_final_field）
4. 若有关键参数缺失，ask_user 追问
5. 改进后再次自评，直到质量达标

## 实施步骤

1. ✅ 修改 `ORCHESTRATION_PROMPT`（app/agent/orchestrator.py）
2. ✅ 修改 `_pipeline_status()` 的终稿阶段提示（app/agent/tools.py）
3. ✅ 添加 `_get_final_patentability` 工具（app/agent/tools.py）
4. ✅ 调整子轮数：chat_turn() 中根据阶段动态调整
5. ✅ 简化 DISCLOSURE 相关 prompt（app/prompts.py）
6. ✅ 强化 FINAL_DRAFT 相关 prompt（app/prompts.py）

## 预期效果

- 交底书阶段：用户输入 → 3-5轮澄清 → 快速生成交底书 → 进入检索
- 终稿阶段：生成初版 → agent自评 → 主动优化 → 追问细节 → 多轮迭代 → 高质量终稿
- 用户感受：不再纠缠于交底书细节，重心在打磨最终的专利申请文书

## 保留的约束

- 反捏造铁律：始终有效，缺数据留 ［待填写：…］
- 引用溯源：只引用真实检索到的专利
- 架构不变：仍是 agent + tools 架构
