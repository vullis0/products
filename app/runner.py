"""
Structured-output LLM runner (hardened).

Improvements over the old runner:
  * Uses the provider's native ``response_format={"type": "json_object"}`` so
    the model is constrained to emit JSON instead of merely being *asked* to.
  * Retries on parse/validation failure, feeding the error back to the model
    ("your JSON failed with: ...; return corrected JSON") — the old version
    made one attempt and raised.
  * Same robust extraction (strip fences, brace-slice) as a last resort.

Still talks to DeepSeek's OpenAI-compatible endpoint directly. We keep the
name honest: this is an LLM pipeline runner, not an agent framework wrapper.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Type, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")

_log = logging.getLogger("patent.runner")


# 上游 LLM 网关偶发瞬时故障（如内网代理返回 "Upstream service temporarily
# unavailable"、429、502/503/504、连接闪断/超时）。这类是可自愈的，一次抖动不该把
# 整轮对话/整个阶段打死——统一在此判定「是否瞬时、可重试」，鉴权/参数等确定性错误不重试。
_TRANSIENT_SUBSTRINGS = (
    "temporarily unavailable",
    "overloaded",
    "server is busy",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "try again",
    "rate limit",
    "too many requests",
    "connection reset",
    "connection aborted",
    "timed out",
    "timeout",
)


def is_transient_error(exc: BaseException) -> bool:
    """判断异常是否为可重试的瞬时故障（网络/网关/限流），而非确定性错误（鉴权/参数/schema）。"""
    # 优先按 openai SDK 的异常类型判定——最可靠。
    try:
        from openai import (
            APIConnectionError,
            APITimeoutError,
            InternalServerError,
            RateLimitError,
            APIStatusError,
        )
        if isinstance(exc, (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError)):
            return True
        # 其它带 HTTP 状态码的：仅 5xx / 429 视为瞬时（4xx 多为鉴权/参数，重试无益）。
        if isinstance(exc, APIStatusError):
            code = getattr(exc, "status_code", None)
            if code is not None:
                return code == 429 or 500 <= int(code) < 600
    except Exception:
        pass
    # 兜底：按报文子串判定（网关把上游故障包装成普通 200/文本或非 SDK 异常时）。
    msg = str(getattr(exc, "message", "") or exc).lower()
    return any(s in msg for s in _TRANSIENT_SUBSTRINGS)


def call_with_retry(
    fn: Callable[[], R],
    *,
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 8.0,
    should_cancel: Optional[Callable[[], bool]] = None,
    what: str = "LLM call",
) -> R:
    """执行 ``fn``，遇瞬时故障时指数退避重试；确定性错误立即抛出。

    - ``max_retries`` 次额外重试（总尝试 = max_retries+1）。
    - ``should_cancel`` 在每次退避等待的分片里轮询；被取消则立刻抛出末次异常，不再空等。
    """
    last_exc: Optional[BaseException] = None
    for attempt in range(max_retries + 1):
        if should_cancel is not None and should_cancel():
            break
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries or not is_transient_error(exc):
                raise
            delay = min(base_delay * (2 ** attempt), max_delay)
            _log.warning(
                "[retry] %s 瞬时失败（第 %d/%d 次）：%s；%.1fs 后重试",
                what, attempt + 1, max_retries, exc, delay,
            )
            # 分片 sleep，便于中途取消（ESC/断连）时秒级退出。
            waited = 0.0
            while waited < delay:
                if should_cancel is not None and should_cancel():
                    break
                step = min(0.25, delay - waited)
                time.sleep(step)
                waited += step
    assert last_exc is not None
    raise last_exc


def _log_cache_usage(usage: Any, model_id: str) -> None:
    """Surface DeepSeek prefix-cache stats (hit/miss input tokens) so we can see
    whether prompt ordering is actually landing cache hits. Best-effort."""
    if usage is None:
        return
    hit = getattr(usage, "prompt_cache_hit_tokens", None)
    miss = getattr(usage, "prompt_cache_miss_tokens", None)
    if hit is None and miss is None:
        return
    total = (hit or 0) + (miss or 0)
    ratio = (hit or 0) / total if total else 0.0
    _log.info("[cache] hit=%s miss=%s (%.0f%%) model=%s", hit, miss, ratio * 100, model_id)


class ModelConfigurationError(RuntimeError):
    pass


@dataclass
class ModelConfig:
    api_key: Optional[str]
    base_url: str = "https://api.deepseek.com"
    model_id: str = "deepseek-v4-flash"
    # 现全线走 deepseek-v4-flash + reasoning_effort=max（快且推理充分）。fast 档保留同名，
    # 双档路由退化为同一模型，run(fast=) 仍可用但不再切换模型。
    fast_model_id: str = "deepseek-v4-flash"
    temperature: float = 0.2
    # 8192 was deepseek-chat's hard output ceiling; the V4 series accepts far
    # more (65536+). v4-flash 的内部推理与输出共享该预算——给足余量，避免 ≥3000 字
    # 交底书/终稿一次吐不完被截断。Tunable via env。
    max_tokens: int = 16384
    # DeepSeek reasoning 力度（low/medium/high/max）；空串则不发该参数。
    reasoning_effort: str = "max"

    def _extra_body(self) -> dict:
        return {"reasoning_effort": self.reasoning_effort} if self.reasoning_effort else {}


class StructuredRunner:
    """Runs structured-output LLM calls with retry + validation."""

    def __init__(self, config: ModelConfig, max_retries: int = 2,
                 base_instructions: str = "") -> None:
        self.config = config
        self.max_retries = max_retries
        # A shared persona/style/domain "skill" prepended to every call's system
        # prompt, ahead of the stage-specific instructions (see app/skills.py).
        self.base_instructions = base_instructions

    def _client(self):
        if not self.config.api_key:
            raise ModelConfigurationError(
                "Missing model API key. Set DEEPSEEK_API_KEY in .env and "
                "restart the backend."
            )
        from openai import OpenAI

        return OpenAI(api_key=self.config.api_key, base_url=self.config.base_url)

    def run(
        self,
        *,
        instructions: list[str],
        prompt: str,
        response_model: Type[T],
        fast: bool = False,
        effort: Optional[str] = None,
    ) -> T:
        client = self._client()
        # 双档：轻活走 fast_model_id（快/省），重活走 model_id（质量）。
        model_id = self.config.fast_model_id if fast else self.config.model_id
        # 每次调用可覆盖推理档：机械性改写（如用词规范化）用 low 更快更省。
        extra_body = {"reasoning_effort": effort} if effort else self.config._extra_body()
        head = [self.base_instructions] if self.base_instructions else []
        system_prompt = "\n\n".join(head + list(instructions))
        schema_text = json.dumps(
            response_model.model_json_schema(), ensure_ascii=False, indent=2
        )
        base_user = (
            "只返回一个符合下述 JSON Schema 的 JSON 对象，不要 markdown 代码围栏、"
            "不要解释、不要多余文本。\n\n"
            f"JSON Schema:\n{schema_text}\n\n任务:\n{prompt}"
        )

        last_error: Optional[Exception] = None
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": base_user},
        ]

        for attempt in range(self.max_retries + 1):
            completion = call_with_retry(
                lambda: client.chat.completions.create(
                    model=model_id,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                    response_format={"type": "json_object"},
                    messages=messages,
                    extra_body=extra_body,
                ),
                what=f"structured({model_id})",
            )
            choice = completion.choices[0]
            _log_cache_usage(getattr(completion, "usage", None), model_id)
            text = self._coerce_text(choice.message.content)
            # 输出被 max_tokens 截断（如 ≥3000 字交底书/终稿一次吐不完）：不直接失败，
            # 而是让模型【从截断处紧接着续写】、把剩余 JSON 补齐后再拼起来解析。
            truncated = getattr(choice, "finish_reason", None) == "length"
            if truncated:
                text = self._continue_truncated(client, messages, text, model_id)
            try:
                return self._extract(text, response_model)
            except Exception as exc:  # parse/validation failure -> feed back
                last_error = exc
                if truncated:
                    # 续写后仍拼不成完整 JSON：不要再拿超长文本反复重试（更贵且还会截断），
                    # 直接给出可操作的提示。
                    raise ValueError(
                        f"模型输出超过 {self.config.max_tokens} tokens 上限，自动续写后仍无法拼成"
                        "完整结果。请精简本阶段内容（如减少权利要求条数或缩短实施方式）后重试。"
                    ) from exc
                if attempt >= self.max_retries:
                    break
                messages.append({"role": "assistant", "content": text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"上一次输出无法解析/校验失败：{exc}. "
                            "请只返回修正后的、严格符合 Schema 的 JSON 对象。"
                        ),
                    }
                )

        raise ValueError(
            f"Model did not return valid {response_model.__name__} after "
            f"{self.max_retries + 1} attempts: {last_error}"
        )

    def _continue_truncated(self, client, base_messages, partial: str, model_id: str, max_rounds: int = 3) -> str:
        """把被 max_tokens 截断的 JSON 续写补齐并拼接返回。

        对每一轮：把目前累计的（不完整）JSON 作为 assistant 消息回填，让模型【从截断处
        紧接着】续写剩余内容（不重复、不重开头、不加围栏），并【不设 json_object 格式】以免
        模型另起一个新对象。若续写仍被截断则继续下一轮，最多 max_rounds 轮。best-effort：
        续写失败/异常就返回目前累计文本，交由上层解析或报清晰错误。"""
        acc = partial
        for _ in range(max_rounds):
            msgs = list(base_messages) + [
                {"role": "assistant", "content": acc},
                {"role": "user", "content": (
                    "你上一条 JSON 因长度限制被截断了。请从被截断的【最后一个字符】紧接着继续输出"
                    "剩余内容：一个字符都不要重复、不要重新开头、不要解释、不要代码围栏，直到把这个"
                    "JSON 对象补完整。"
                )},
            ]
            try:
                completion = call_with_retry(
                    lambda: client.chat.completions.create(
                        model=model_id,
                        temperature=self.config.temperature,
                        max_tokens=self.config.max_tokens,
                        messages=msgs,
                        extra_body=self.config._extra_body(),
                    ),
                    what=f"continue({model_id})",
                )
            except Exception:
                break
            choice = completion.choices[0]
            _log_cache_usage(getattr(completion, "usage", None), model_id)
            piece = (self._coerce_text(choice.message.content) or "").strip()
            if piece.startswith("```"):   # 偶发围栏：丢掉首行 ```lang
                piece = piece.split("\n", 1)[-1]
            if not piece:
                break
            acc += piece
            if getattr(choice, "finish_reason", None) != "length":
                break
        return acc

    @staticmethod
    def _coerce_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(str(item))
            return "".join(parts)
        if content is None:
            raise ValueError("Model returned empty content.")
        return str(content)

    @staticmethod
    def _extract(content: str, response_model: Type[T]) -> T:
        normalized = content.strip()
        if normalized.startswith("```"):
            lines = normalized.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            normalized = "\n".join(lines).strip()
        try:
            return response_model.model_validate_json(normalized)
        except Exception:
            pass
        start, end = normalized.find("{"), normalized.rfind("}")
        if start != -1 and end != -1 and end > start:
            return response_model.model_validate_json(normalized[start : end + 1])
        raise ValueError("No valid JSON object found in model output.")
