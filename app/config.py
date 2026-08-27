"""Application config from environment (lean; no ML deps at import time)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.runner import ModelConfig


def _first_env(*names: str) -> str:
    for n in names:
        v = os.getenv(n)
        if v:
            return v
    return ""


@dataclass
class AppConfig:
    project_root: Path
    db_path: Path
    artifacts_root: Path
    model: ModelConfig
    search_max_parallel: int = 3
    cnipa_enabled: bool = True
    anysearch_api_key: str = ""
    anysearch_enabled: bool = True
    anysearch_proxy_url: str = ""
    agentbrowser_enabled: bool = True
    agentbrowser_bin: str = ""
    # 第二评审模型（Kimi/Moonshot，异源防自嗨）。无 MOONSHOT_API_KEY 时为 None，
    # 双模型自评（Phase2 #3）自动降级为单模型；配了 key 即可激活。见 app/dual_eval.py。
    reviewer_model: Optional[ModelConfig] = None

    @property
    def dual_eval_enabled(self) -> bool:
        return bool(self.reviewer_model and self.reviewer_model.api_key)

    @classmethod
    def from_env(cls, project_root: Path) -> "AppConfig":
        runtime = project_root / "runtime"
        model = ModelConfig(
            api_key=_first_env("PATENT_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"),
            base_url=_first_env(
                "PATENT_API_BASE_URL", "DEEPSEEK_BASE_URL", "OPENAI_BASE_URL"
            )
            or "https://api.deepseek.com",
            # deepseek-chat / deepseek-reasoner retired 2026-07-24。现全线走
            # deepseek-v4-flash + reasoning_effort=max（快且推理充分），不再用 v4-pro。
            model_id=_first_env("PATENT_MODEL_ID", "DEEPSEEK_MODEL") or "deepseek-v4-flash",
            fast_model_id=_first_env("PATENT_FAST_MODEL_ID", "DEEPSEEK_FAST_MODEL") or "deepseek-v4-flash",
            temperature=float(os.getenv("PATENT_MODEL_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("PATENT_MAX_TOKENS", "16384")),
            reasoning_effort=os.getenv("PATENT_REASONING_EFFORT", "max"),
        )
        # 第二评审（Kimi）——仅在提供 key 时构建；OpenAI 兼容端点，复用 ModelConfig/StructuredRunner。
        reviewer_key = _first_env("MOONSHOT_API_KEY", "KIMI_API_KEY")
        reviewer_model = ModelConfig(
            api_key=reviewer_key,
            base_url=_first_env("MOONSHOT_BASE_URL") or "https://api.moonshot.cn/v1",
            model_id=_first_env("MOONSHOT_MODEL", "KIMI_MODEL") or "kimi-k2-0905-preview",
            fast_model_id=_first_env("MOONSHOT_MODEL", "KIMI_MODEL") or "kimi-k2-0905-preview",
            temperature=float(os.getenv("MOONSHOT_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("PATENT_MAX_TOKENS", "16384")),
            reasoning_effort="",   # Kimi 不吃 deepseek 的 reasoning_effort
        ) if reviewer_key else None
        return cls(
            project_root=project_root,
            db_path=runtime / "patent.db",
            artifacts_root=runtime / "artifacts",
            model=model,
            search_max_parallel=int(os.getenv("PATENT_SEARCH_MAX_PARALLEL", "3")),
            cnipa_enabled=os.getenv("PATENT_CNIPA_ENABLED", "true").lower()
            not in {"0", "false", "no"},
            anysearch_api_key=_first_env("ANYSEARCH_API_KEY"),
            anysearch_enabled=os.getenv("ANYSEARCH_ENABLED", "true").lower()
            not in {"0", "false", "no"},
            anysearch_proxy_url=os.getenv("ANYSEARCH_PROXY_URL", "").strip(),
            agentbrowser_enabled=os.getenv("AGENTBROWSER_ENABLED", "true").lower()
            not in {"0", "false", "no"},
            agentbrowser_bin=os.getenv("AGENTBROWSER_BIN", ""),
            reviewer_model=reviewer_model,
        )
