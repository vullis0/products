"""第二评审（Kimi / Moonshot）——双模型自评的【预留插桩点】。

Phase2 #3 决定滞后（等 MOONSHOT_API_KEY）。此模块把"接第二模型"这件事的位置与接口
先占好、可直接激活，避免回来时到处找线头：

激活条件：`.env` 配 `MOONSHOT_API_KEY`（可选 `MOONSHOT_MODEL` / `MOONSHOT_BASE_URL`）。
届时 `AppConfig.reviewer_model` 会被构建、`config.dual_eval_enabled` 为 True。

设计（回来时按此接线）：
  1) 生成正式交底书/自评环节，主模型(DeepSeek) 先出一份 SelfEval（已有 workflow.self_eval）。
  2) 调 `second_opinion(config.reviewer_model, base_instructions, stage_label, draft_json)`
     用【同一套 SELF_EVAL_INSTRUCTIONS/rubric】让 Kimi 独立评一遍（异源、防自嗨）。
  3) 比对两份评分：维度分差大 / 一方判"不通过" → 标记分歧，交人工复核或触发针对性修复。
  4) UI：自评面板增加"第二评审(Kimi)"列 + 分歧高亮。

尚未接线的部分（回来做）：workflow 层的 `self_eval_dual`、api 端点、前端列。
本函数本身在配了 key 时即可用（OpenAI 兼容），不是死代码。
"""
from __future__ import annotations

from typing import Optional

from app.models import SelfEval
from app.runner import ModelConfig, StructuredRunner
from app import prompts


def second_opinion(
    reviewer: Optional[ModelConfig],
    base_instructions: str,
    stage_label: str,
    rubric: str,
    draft_json: str,
) -> Optional[SelfEval]:
    """用第二模型(Kimi)对同一稿独立自评。未配置 reviewer 时返回 None（调用方降级为单模型）。"""
    if not (reviewer and reviewer.api_key):
        return None
    runner = StructuredRunner(reviewer, base_instructions=base_instructions)
    try:
        return runner.run(
            instructions=prompts.SELF_EVAL_INSTRUCTIONS,
            prompt=prompts.build_self_eval_prompt(stage_label, rubric, draft_json),
            response_model=SelfEval,
        )
    except Exception:
        return None
