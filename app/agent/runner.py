"""Agent orchestration runner — DeepSeek V4 thinking-mode + tool-calling loop.

This is the conversational SPINE of Demo2. It sits ABOVE the deterministic
kernel: the model drives a multi-turn dialogue, decides which kernel tool to
call (ask a clarifying question, refine a field, run a stage…), and the tool
does the actual work under the kernel's guards. The model never edits payloads
directly — it only calls typed tools, so anti-fabrication / format / provenance
guarantees stay code-enforced.

DeepSeek thinking-mode contract (verified in P0 spike):
  * enable via ``extra_body={"thinking": {"type": "enabled"}}`` + reasoning_effort;
  * the model returns ``reasoning_content`` alongside ``content``;
  * with ``tools`` set, EVERY subsequent request MUST echo back the assistant's
    ``reasoning_content`` or the API 400s — so we rebuild the assistant message
    explicitly (content + reasoning_content + tool_calls) instead of relying on
    the SDK object round-trip.
  * loop sub-turns until the model stops emitting tool_calls (final answer).
  * thinking mode ignores temperature/top_p/penalties — we don't send them.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.runner import ModelConfig, ModelConfigurationError, call_with_retry

_log = logging.getLogger("patent.agent")


@dataclass
class Tool:
    """A callable the agent may invoke. ``fn(args: dict) -> str`` returns the
    tool result (a short string the model reads; JSON-encode structured data).
    ``schema`` is the JSON-Schema ``parameters`` object (OpenAI function form)."""

    name: str
    description: str
    schema: dict
    fn: Callable[[dict], str]
    # A terminal tool ends the turn after it runs (e.g. ask_user surfaces a
    # structured question and waits for the human's next turn).
    terminal: bool = False

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.schema}}


@dataclass
class Step:
    """One sub-turn of the agent loop, surfaced to the UI (incl. thinking)."""
    reasoning: str = ""
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)   # [{name, args}]
    tool_results: list[dict] = field(default_factory=list)  # [{name, result}]


def _assistant_message(m: Any) -> dict:
    """Rebuild the assistant message EXPLICITLY so reasoning_content is echoed
    back on the next request (required with tools, else 400)."""
    d: dict = {"role": "assistant", "content": m.content or ""}
    rc = getattr(m, "reasoning_content", None)
    if rc:
        d["reasoning_content"] = rc
    if m.tool_calls:
        d["tool_calls"] = [{
            "id": tc.id, "type": "function",
            "function": {"name": tc.function.name, "arguments": tc.function.arguments},
        } for tc in m.tool_calls]
    return d


class AgentRunner:
    """Runs one user turn through the thinking + tool-calling loop.

    Stateless w.r.t. conversation: the caller owns ``messages`` (persisted per
    project) and passes it in; we mutate+return it plus the per-sub-turn steps.
    """

    def __init__(self, config: ModelConfig, max_subturns: int = 10) -> None:
        self.config = config
        self.max_subturns = max_subturns

    def _client(self):
        if not self.config.api_key:
            raise ModelConfigurationError(
                "Missing model API key. Set DEEPSEEK_API_KEY in .env and restart the backend.")
        from openai import OpenAI
        # 长思考场景（reasoning_effort=max）单轮可能数分钟；设 10min 超时，避免 network error
        return OpenAI(api_key=self.config.api_key, base_url=self.config.base_url, timeout=600.0)

    def run(
        self,
        messages: list[dict],
        tools: list[Tool],
        *,
        on_step: Optional[Callable[[Step], None]] = None,
        max_subturns: Optional[int] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> tuple[list[dict], list[Step]]:
        """Drive the loop until the model returns a final answer (no tool_calls).

        Returns (messages, steps). ``messages`` now includes the assistant's
        final reply + all intermediate tool exchanges (persist it). ``on_step``
        is called after each sub-turn for streaming the thinking/answer to UI.
        ``max_subturns`` overrides the instance default for this turn (a 一键冲刺
        chains many stage tools + refines and needs a higher cap).
        ``should_cancel`` is polled at each sub-turn boundary; when it returns
        True (e.g. the SSE client disconnected / user hit ESC) the loop stops
        cleanly so no half-applied turn keeps running in the background."""
        client = self._client()
        registry = {t.name: t for t in tools}
        specs = [t.spec() for t in tools]
        steps: list[Step] = []
        extra = {"thinking": {"type": "enabled"}}
        cap = max_subturns or self.max_subturns

        for _ in range(cap):
            if should_cancel is not None and should_cancel():
                break
            terminal_hit = False
            # 流式调用：边出 token 边可中断（should_cancel 秒级生效，不必等整轮返回）。
            # 先把整轮累积完再落 messages/跑工具——中途被取消就整轮丢弃，保持消息序一致。
            # 单个子轮（建流 + 消费流）整体包一层瞬时错误重试：上游网关偶发
            # "Upstream service temporarily unavailable"/5xx/闪断时，自动退避重试整个子轮
            # （此刻 messages 尚未被改写，重试即干净重来），不让一次抖动打死整轮对话。
            def _run_subturn() -> dict:
                stream = client.chat.completions.create(
                    model=self.config.model_id,
                    messages=messages,
                    tools=specs,
                    reasoning_effort=self.config.reasoning_effort or "max",
                    max_tokens=self.config.max_tokens,
                    extra_body=extra,
                    stream=True,
                )
                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                tc_acc: dict[int, dict] = {}   # index -> {id,name,args}
                canceled = False
                try:
                    for chunk in stream:
                        if should_cancel is not None and should_cancel():
                            canceled = True
                            break
                        choices = getattr(chunk, "choices", None) or []
                        if not choices:
                            continue
                        delta = choices[0].delta
                        rc = getattr(delta, "reasoning_content", None)
                        if rc:
                            reasoning_parts.append(rc)
                        if getattr(delta, "content", None):
                            content_parts.append(delta.content)
                        for tc in (getattr(delta, "tool_calls", None) or []):
                            a = tc_acc.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                            if getattr(tc, "id", None):
                                a["id"] = tc.id
                            fn = getattr(tc, "function", None)
                            if fn and getattr(fn, "name", None):
                                a["name"] = fn.name
                            if fn and getattr(fn, "arguments", None):
                                a["args"] += fn.arguments
                finally:
                    try: stream.close()
                    except Exception: pass
                return {"content_parts": content_parts, "reasoning_parts": reasoning_parts,
                        "tc_acc": tc_acc, "canceled": canceled}

            sub = call_with_retry(_run_subturn, should_cancel=should_cancel,
                                  what=f"agent({self.config.model_id})")
            content_parts = sub["content_parts"]
            reasoning_parts = sub["reasoning_parts"]
            tc_acc = sub["tc_acc"]
            canceled = sub["canceled"]
            if canceled:
                break   # 整轮丢弃，messages 仍是上一轮结束时的一致状态

            content = "".join(content_parts)
            reasoning = "".join(reasoning_parts)
            calls = [{"id": tc_acc[i]["id"] or f"call_{i}", "name": tc_acc[i]["name"], "args": tc_acc[i]["args"]}
                     for i in sorted(tc_acc) if tc_acc[i]["name"]]
            step = Step(reasoning=reasoning, content=content,
                        tool_calls=[{"name": c["name"], "args": c["args"]} for c in calls])
            # 重建 assistant 消息（含 reasoning_content + tool_calls），保持带工具请求的契约。
            asst: dict = {"role": "assistant", "content": content or ""}
            if reasoning:
                asst["reasoning_content"] = reasoning
            if calls:
                asst["tool_calls"] = [{
                    "id": c["id"], "type": "function",
                    "function": {"name": c["name"], "arguments": c["args"] or "{}"},
                } for c in calls]
            messages.append(asst)

            if not calls:
                steps.append(step)
                if on_step:
                    on_step(step)
                break

            for c in calls:
                name = c["name"]
                try:
                    args = json.loads(c["args"] or "{}")
                except Exception:
                    args = {}
                tool = registry.get(name)
                if tool is None:
                    result = f"[错误] 未知工具 {name}"
                else:
                    try:
                        result = tool.fn(args)
                    except Exception as exc:   # tool failure is data, not a crash
                        result = f"[工具执行失败] {name}: {exc}"
                step.tool_results.append({"name": name, "result": result})
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
                if tool is not None and tool.terminal:
                    terminal_hit = True
            steps.append(step)
            if on_step:
                on_step(step)
            if terminal_hit:
                break
        else:
            _log.warning("agent loop hit max_subturns=%s without final answer", cap)

        return messages, steps
