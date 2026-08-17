"""LLM 抽象层：统一 chat 接口。
- 默认接 DeepSeek（OpenAI 兼容）；改 env 即可切通义千问 / 智谱 / 本地 vLLM。
- 无 key 或网络失败时自动降级 Mock，保证全流程可跑；配上 key 立即转真。
- 密钥只走环境变量，绝不进代码库。

切换示例（正式私有化时）：
    LLM_BASE_URL=http://内网:8000/v1   LLM_MODEL=Qwen2.5-72B-Instruct   LLM_API_KEY=xxx
"""
import os
import json
from pathlib import Path
import httpx


def _load_local_env():
    """Load project-local .env without adding a dependency."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_local_env()

# 预置国产 provider，减少客户配置心智
PROVIDERS = {
    "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat"),
    "openai": ("https://api.openai.com/v1", "gpt-5.6-sol"),
    "qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    "zhipu": ("https://open.bigmodel.cn/api/paas/v4", "glm-4-plus"),
    "moonshot": ("https://api.moonshot.cn/v1", "moonshot-v1-8k"),
}


def _db_model():
    """取启用中的模型对接配置（模型管理页维护）。
    仅当 addr 与 api_key 均已配置时才生效——种子里的私有化占位（空 key）不会覆盖 env，
    保证当前 env LLM 零回归；真私有化填好地址+密钥并启用后，即驱动实时推理。"""
    try:
        from . import db
        conn = db.get_conn()
        r = conn.execute(
            "SELECT name,addr,model_id,api_key FROM models WHERE enabled=1 ORDER BY sort,id LIMIT 1"
        ).fetchone()
        conn.close()
        if r and (r["addr"] or "").strip() and (r["api_key"] or "").strip():
            return dict(r)
    except Exception:
        pass
    return None


def _config():
    m = _db_model()
    if m:
        # 模型管理页启用的模型（已配 addr+key）覆盖 env
        return ("model:" + (m["name"] or ""), m["addr"], m["model_id"] or "", m["api_key"])
    provider = os.getenv("LLM_PROVIDER", "deepseek").lower()
    base, model = PROVIDERS.get(provider, PROVIDERS["deepseek"])
    base = os.getenv("LLM_BASE_URL", base)
    model = os.getenv("LLM_MODEL", model)
    key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
    # 占位符 key（安全整改后的待填值）视为无 key，避免误判 live
    if not key or "REPLACE" in key or key.startswith("sk-REP"):
        key = ""
    return provider, base, model, key


def _optional_bool(name: str) -> bool | None:
    """读取可选布尔环境变量，无法识别时不传参。"""
    value = os.getenv(name, "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return None


def _wire_api() -> str:
    value = os.getenv("LLM_WIRE_API", "chat_completions").strip().lower()
    value = value.replace("-", "_")
    if value in ("response", "responses"):
        return "responses"
    return "chat_completions"


def status() -> dict:
    provider, base, model, key = _config()
    # provider 形如 "model:<模型名称>" 时，标记来源为模型管理页
    src = "模型管理" if provider.startswith("model:") else provider
    active = provider.split("model:", 1)[1] if provider.startswith("model:") else model
    return {"provider": src, "model": active, "live": bool(key), "base": base, "wire_api": _wire_api()}


def parse_json_object(text: str):
    """从 LLM 输出里稳健地取出**第一个完整 JSON 对象**，取不到返回 None。
    为什么要这层：部分模型/中转（实测 gpt-5.4 经 penguinapi）会把同一段 JSON
    重复拼接输出 `{...}{...}{...}`，或用 ```json ``` 包裹；直接 json.loads 整串会因
    “Extra data”报错。这里剥掉代码围栏、从首个 `{` 起用 raw_decode 只解析一个对象，
    忽略其后的重复/杂质。"""
    if not text:
        return None
    s = text.strip()
    # 剥 markdown 代码围栏 ```json ... ```
    if s.startswith("```"):
        s = s.strip("`")
        nl = s.find("\n")
        if nl != -1 and s[:nl].strip().lower() in ("json", ""):
            s = s[nl + 1:]
    i = s.find("{")
    if i == -1:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[i:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def chat(messages, temperature: float = 0.3, max_tokens: int | None = None,
         response_format: dict | None = None, timeout: float | None = None,
         retries: int = 0, reasoning_effort: str | None = None) -> dict:
    """返回模型文本、在线状态及网关响应元数据。

    live=False 表示走了 Mock 兜底；error 用稳定错误码区分请求失败、
    空响应和 token 截断，调用方据此决定是否进入人工核对。
    response_format={"type":"json_object"} 时要求模型输出严格 JSON（用于结构化抽取）。"""
    provider, base, model, key = _config()
    if not key:
        return {"text": _mock(messages), "live": False}
    # 超时可配置：交互式研判/判类收紧，避免中转站卡死拖满 40s（早降级、请求更短、更不易被反代掐断）
    to = timeout if timeout is not None else float(os.getenv("LLM_TIMEOUT", "40"))
    # 连接超时单独收紧：模型地址不可达时（如演示环境连不通内网 10.x）3s 内快速失败→降级，
    # 不必卡满读超时；可达但推理慢的模型仍享用完整读超时 to。生产内网连得通、无影响。
    connect_to = float(os.getenv("LLM_CONNECT_TIMEOUT", "3"))
    http_timeout = httpx.Timeout(to, connect=connect_to)
    effort = (
        reasoning_effort
        if reasoning_effort is not None
        else os.getenv("LLM_REASONING_EFFORT", "")
    )
    effort = effort.strip()
    store = _optional_bool("LLM_STORE")
    last_err = None
    last_error = ""
    last_metadata = {}
    wire_api = _wire_api()
    active_response_format = response_format
    attempts_left = max(1, retries + 1)
    structured_retry_available = wire_api == "chat_completions" and bool(response_format)
    while attempts_left > 0:
        attempts_left -= 1
        try:
            if wire_api == "responses":
                result = _post_responses(
                    base, model, key, messages, temperature, max_tokens,
                    active_response_format, effort, store, http_timeout,
                )
            else:
                payload = {"model": model, "messages": messages,
                           "temperature": temperature}
                if max_tokens is not None:
                    payload["max_tokens"] = max_tokens
                if active_response_format:
                    payload["response_format"] = active_response_format
                if effort:
                    payload["reasoning_effort"] = effort
                if store is not None:
                    payload["store"] = store
                r = httpx.post(
                    f"{base.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=http_timeout,
                )
                r.raise_for_status()
                data = r.json()
                choice = data["choices"][0]
                content = (choice.get("message") or {}).get("content")
                result = {"text": content if isinstance(content, str) else ""}
                if isinstance(data.get("model"), str):
                    result["model"] = data["model"]
                if choice.get("finish_reason") is not None:
                    result["finish_reason"] = choice["finish_reason"]
                if isinstance(data.get("usage"), dict):
                    result["usage"] = data["usage"]
            text = result.get("text") or ""
            last_metadata = {
                key: result[key]
                for key in ("model", "finish_reason", "usage")
                if key in result
            }
            if not text.strip():
                finish_reason = str(result.get("finish_reason") or "").lower()
                last_error = (
                    "MODEL_OUTPUT_TRUNCATED"
                    if finish_reason in ("length", "max_tokens", "max_output_tokens")
                    else "MODEL_EMPTY_OUTPUT"
                )
                if structured_retry_available:
                    # Some OpenAI-compatible gateways return reasoning but an empty
                    # content field in native JSON mode. Retry once with prompt-only JSON.
                    active_response_format = None
                    structured_retry_available = False
                    attempts_left += 1
                continue
            return {**result, "live": True}
        except Exception as e:  # 网络/额度/鉴权/超时 → 重试一次，仍失败则降级 Mock（不阻断业务）
            last_err = e
            last_error = "MODEL_REQUEST_ERROR"
            last_metadata = {"error_type": type(e).__name__}
            continue
    error_detail = type(last_err).__name__ if last_err is not None else last_error
    return {
        "text": _mock(messages) + f"\n\n（提示：在线模型暂不可用，已降级本地示例。{error_detail}）",
        "live": False,
        "error": last_error or "MODEL_REQUEST_ERROR",
        **last_metadata,
    }


def _responses_url(base: str) -> str:
    base = base.rstrip("/")
    if base.endswith("/responses"):
        return base
    if base.endswith("/v1"):
        return f"{base}/responses"
    return f"{base}/v1/responses"


def _responses_input(messages) -> tuple[str | None, list[dict]]:
    instructions = []
    inputs = []
    for msg in messages or []:
        role = (msg.get("role") or "user").strip()
        content = msg.get("content") or ""
        if role == "system":
            instructions.append(content)
        else:
            inputs.append({"role": role, "content": content})
    return ("\n\n".join(instructions) or None), inputs


def _responses_text(data: dict) -> str:
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    parts = []
    for item in data.get("output") or []:
        if item.get("type") == "message":
            for content in item.get("content") or []:
                if isinstance(content.get("text"), str):
                    parts.append(content["text"])
        elif isinstance(item.get("text"), str):
            parts.append(item["text"])
    text = "\n".join(p for p in parts if p).strip()
    if text:
        return text
    choices = data.get("choices") or []
    if choices:
        msg = choices[0].get("message") or {}
        if isinstance(msg.get("content"), str):
            return msg["content"]
    return ""


def _post_responses(base, model, key, messages, temperature, max_tokens,
                    response_format, effort, store, http_timeout) -> dict:
    instructions, inputs = _responses_input(messages)
    # Some local Responses-compatible gateways reject OpenAI's structured
    # `text.format` parameter with 5xx while accepting plain Responses calls.
    # Keep strict JSON in the prompt and let callers validate/repair the text.
    if response_format:
        hint = "只输出一个合法 JSON 对象，不要使用 Markdown 代码块或额外解释。"
        instructions = f"{instructions}\n\n{hint}" if instructions else hint
    payload = {
        "model": model,
        "input": inputs,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_output_tokens"] = max_tokens
    if instructions:
        payload["instructions"] = instructions
    if effort:
        payload["reasoning"] = {"effort": effort}
    if store is not None:
        payload["store"] = store
    r = httpx.post(
        _responses_url(base),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=http_timeout,
    )
    r.raise_for_status()
    data = r.json()
    result = {"text": _responses_text(data)}
    if isinstance(data.get("model"), str):
        result["model"] = data["model"]
    incomplete = data.get("incomplete_details") or {}
    finish_reason = incomplete.get("reason") or data.get("status")
    if finish_reason is not None:
        result["finish_reason"] = finish_reason
    if isinstance(data.get("usage"), dict):
        result["usage"] = data["usage"]
    return result


def _mock(messages) -> str:
    """无 key 时的确定性兜底：基于用户问题关键词给规则化答复，界面/流程照常演示。"""
    q = messages[-1]["content"] if messages else ""
    if "不予公开" in q:
        return ("「不予公开」法定情形（《条例》第14—16、36条）：①国家秘密（第14条）②公开会危及国家安全、公共安全、经济安全、社会稳定的（第14条）"
                "③商业秘密、个人隐私等公开会损害第三方合法权益的（第15条）④内部事务信息、过程性信息、行政执法案卷信息（第16条，可以不予公开）。\n"
                "答复不予公开时依第36条第（三）项告知理由。\n"
                "⚠ 定性属高风险，AI 仅供参考，须经办人员复核担责。")
    if "第三方" in q:
        return ("涉第三方（《条例》第32条）：应书面征求第三方意见，15个工作日内反馈；逾期未反馈由行政机关决定是否公开；"
                "第三方不同意且理由合理的可不予公开。")
    if "举报" in q or "信访" in q:
        return ("以政府信息公开申请形式进行信访/投诉/举报的，依《条例》第39条不作为公开申请处理，建议引导走信访渠道。")
    if "延期" in q or "期限" in q:
        return ("答复期限（《条例》第33条）：一般20个工作日内答复；需延期的经工作机构负责人同意后可再延最长20个工作日，并告知申请人。")
    if "补正" in q or "不明确" in q:
        return ("申请内容不明确的（《条例》第30条）：7个工作日内一次性告知补正事项，答复期限自收到补正之日起算；逾期无正当理由不补正视为放弃。")
    if "主动公开" in q or "已公开" in q:
        return ("已主动公开的信息（《条例》第36条一项）：告知申请人获取的方式和途径即可，无需再提供。")
    return ("这个问题需要结合具体申请件研判。可在办件详情点「AI 检索」，我会结合【公开网站/资料共享/法规及答复模板】"
            "给出研判与文书建议。最终定性由经办人把关。（当前为本地示例回答，配置 LLM_API_KEY 后转真实模型）")
