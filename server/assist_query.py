"""申请诉求的机构职责归属预判与协助机构推荐。

本模块只判断职责覆盖并推荐可能的协助机构，不自行改变公开性结论。职责语义由模型判断；
本地代码只负责按账号绑定关系读取机构职责、校验模型输出和汇总推荐。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import legal, llm


PROMPT_VERSION = "assist-query-duty-v6"


class AssistQueryError(RuntimeError):
    """协助查询评测无法形成有效结果。"""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetAgency(_StrictModel):
    directory_org_id: int
    agency_name: str
    duty_evidence: list[str] = Field(default_factory=list, max_length=4)


class ItemJudgement(_StrictModel):
    item_no: int = Field(ge=1)
    decision: Literal["ASSIST_REQUIRED", "NO_ASSIST", "UNCERTAIN"]
    target_agencies: list[TargetAgency] = Field(default_factory=list, max_length=5)
    current_duty_evidence: list[str] = Field(default_factory=list, max_length=4)
    reason: str
    confidence: float = Field(ge=0, le=1)
    review_reasons: list[str] = Field(default_factory=list, max_length=5)


class ModelJudgement(_StrictModel):
    items: list[ItemJudgement]


SYSTEM_PROMPT = """你是政府信息公开办理中的机构职责归属助手。

输入已经由系统账号信息确定当前政府机构，并提供该机构及其他候选机构的职责原文。请逐项
比较申请事项与职责范围，判断当前机构能否独立承担查询职责，并预先推荐可能需要参与查询的
其他政府机构。该结果仅供经办人以后人工选择协助查询函时使用，不改变当前公开性研判结论。

判断只能依据输入的职责原文，不得依据预设地区、机构名称、申请主题关键词表、文书标题或
固定的“事项到部门”映射。找到职责明确匹配的其他机构时输出 ASSIST_REQUIRED；如有多个机构
职责明确匹配，返回全部匹配机构并按匹配度从高到低排序，最多 5 个。当前机构职责明确覆盖且
不需其他机构参与时输出 NO_ASSIST；职责文本不足
以形成明确归属时输出 UNCERTAIN。协调、指导、监督等职责不能自动扩大为未明确记载的实体
业务职责。

target_agencies 必须从输入的 duty_directory 中选择，并同时返回完全一致的 directory_org_id
和 agency_name。职责证据必须逐字摘录对应 duty，不得改写。这里只判断职责覆盖，不断言
材料实际存在或已由某机构制作、获取、保存，不判断是否公开、不选择答复法条，不作最终
行政结论，也不重新判断是否应当出具协助查询函。只输出符合 JSON Schema 的 JSON。
"""


def list_directory_agencies(conn) -> list[dict[str, Any]]:
    """读取已录入且具有职责全文的政府机构名录。"""
    return [
        dict(row)
        for row in conn.execute(
            """SELECT id,name,short,type,duty,source
               FROM orgs
               WHERE length(trim(COALESCE(duty,''))) > 0
               ORDER BY sort,id"""
        ).fetchall()
    ]


def load_agency_by_org_id(conn, org_id: int) -> dict[str, Any]:
    """按系统机构主键读取职责；主键必须来自账号或办件受理机构。"""
    row = conn.execute(
        """SELECT id,name,short,type,duty,source
           FROM orgs WHERE id=?""",
        (org_id,),
    ).fetchone()
    if not row:
        raise AssistQueryError(f"机构不存在：org_id={org_id}")
    if not (row["duty"] or "").strip():
        raise AssistQueryError(f"机构“{row['name']}”尚未录入职责")
    return {
        "org_id": int(row["id"]),
        "org_name": row["name"],
        "org_short": row["short"] or "",
        "org_type": row["type"] or "",
        "duty": row["duty"],
    }


def load_user_agency(conn, username: str) -> dict[str, Any]:
    """严格按账号 ``org_id`` 读取当前机构及职责，不做名称匹配或模型推断。"""
    user = conn.execute(
        """SELECT username,name AS user_name,org,org_id,status
           FROM users WHERE username=?""",
        (username,),
    ).fetchone()
    if not user:
        raise AssistQueryError(f"账号不存在：{username}")
    if (user["status"] or "启用") != "启用":
        raise AssistQueryError(f"账号已停用：{username}")
    if user["org_id"] is None:
        raise AssistQueryError(f"账号未绑定机构：{username}")
    try:
        agency = load_agency_by_org_id(conn, int(user["org_id"]))
    except AssistQueryError as exc:
        raise AssistQueryError(f"账号“{username}”绑定机构配置无效：{exc}") from exc
    return {"username": user["username"], **agency}


def request_items_from_structure(structure: dict[str, Any] | None) -> list[dict[str, Any]]:
    """把现有收件结构化结果投影为职责评测输入，不改变证据原文。"""
    items: list[dict[str, Any]] = []
    for group in (structure or {}).get("groups") or []:
        for item in group.get("items") or []:
            request = str(item.get("normalized_request") or item.get("raw_quote") or "").strip()
            if not request:
                continue
            intent = item.get("search_intent") or {}
            items.append(
                {
                    "item_no": len(items) + 1,
                    "request": request,
                    "requested_object": str(item.get("requested_object") or "").strip(),
                    "agency_hint": str(item.get("agency") or "").strip(),
                    "location": str(item.get("location") or "").strip(),
                    "search_tags": list(dict.fromkeys(
                        str(value).strip()
                        for key in ("exact_phrases", "document_names", "subjects", "agencies", "locations")
                        for value in (intent.get(key) or [])
                        if str(value).strip()
                    ))[:8],
                }
            )
    return items


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _evidence_supported(evidence: str, duty: str) -> bool:
    snippet = _compact(evidence)
    return bool(snippet) and snippet in _compact(duty)


def normalized_target_agencies(targets: Any) -> list[dict[str, Any]]:
    """保留最多五个不同的有效协助机构，并保持匹配度顺序。"""
    if not isinstance(targets, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[tuple[Any, str]] = set()
    for target in targets:
        if not isinstance(target, dict):
            continue
        key = (
            target.get("directory_org_id"),
            str(target.get("agency_name") or "").strip(),
        )
        if not key[1] or key in seen:
            continue
        seen.add(key)
        result.append(target)
        if len(result) == 5:
            break
    return result


def _normalize_targets(assessment: dict[str, Any] | None) -> dict[str, Any]:
    normalized = dict(assessment or {})
    normalized["target_agencies"] = normalized_target_agencies(
        normalized.get("target_agencies")
    )
    return normalized


def assess_requests(
    request_items: list[dict[str, Any]],
    agency: dict[str, Any],
    directory: list[dict[str, Any]],
) -> dict[str, Any]:
    """让 LLM 逐项推荐协助机构，代码只校验职责引文和汇总。"""
    if not request_items:
        raise AssistQueryError("没有可评测的申请事项")
    if len(request_items) > 50:
        raise AssistQueryError("单次最多评测 50 个申请事项")
    if not directory:
        raise AssistQueryError("尚未录入任何政府机构职责，不能进行职责研判")

    schema = ModelJudgement.model_json_schema()
    payload = {
        "prompt_version": PROMPT_VERSION,
        "current_agency": {
            "directory_org_id": agency["org_id"],
            "agency_name": agency["org_name"],
            "duty": agency["duty"],
        },
        "request_items": request_items,
        "duty_directory": [
            {
                "directory_org_id": candidate["id"],
                "agency_name": candidate["name"],
                "short_name": candidate.get("short") or "",
                "organization_type": candidate.get("type") or "",
                "duty": candidate.get("duty") or "",
            }
            for candidate in directory if int(candidate["id"]) != int(agency["org_id"])
        ],
        "JSON_SCHEMA": schema,
    }
    response = llm.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            },
        ],
        temperature=0,
        max_tokens=None,
        response_format={"type": "json_object"},
        timeout=float(os.getenv("ASSIST_QUERY_LLM_TIMEOUT", "90")),
        reasoning_effort=(
            os.getenv("ASSIST_QUERY_LLM_REASONING_EFFORT", "medium").strip() or None
        ),
    )
    if not response.get("live"):
        raise AssistQueryError("在线 LLM 不可用；职责研判不允许用规则或 Mock 冒充模型结果")
    raw = llm.parse_json_object(response.get("text") or "")
    try:
        parsed = ModelJudgement.model_validate(raw)
    except ValidationError as exc:
        raise AssistQueryError(f"LLM 职责研判结果不符合 Schema：{exc.errors()[:3]}") from exc

    expected_numbers = [int(item["item_no"]) for item in request_items]
    actual_numbers = [item.item_no for item in parsed.items]
    if actual_numbers != expected_numbers:
        raise AssistQueryError(
            f"LLM 返回事项序号不完整：期望 {expected_numbers}，实际 {actual_numbers}"
        )

    candidate_by_id = {
        int(candidate["id"]): candidate
        for candidate in directory if int(candidate["id"]) != int(agency["org_id"])
    }
    output_items: list[dict[str, Any]] = []
    for judgement in parsed.items:
        result = judgement.model_dump(mode="json")
        review_reasons = list(result["review_reasons"])
        for evidence in result["current_duty_evidence"]:
            if not _evidence_supported(evidence, agency["duty"]):
                review_reasons.append(f"本机关职责引文无法逐字核验：{evidence}")
        for target in result["target_agencies"]:
            target_org = candidate_by_id.get(int(target["directory_org_id"]))
            if target_org is None or target_org["name"] != target["agency_name"]:
                raise AssistQueryError(
                    f"LLM 返回了职责名录外的机构，或机构 ID 与名称不一致：{target['agency_name']}"
                )
            for evidence in target["duty_evidence"]:
                if not _evidence_supported(evidence, target_org.get("duty") or ""):
                    review_reasons.append(
                        f"{target['agency_name']}职责引文无法逐字核验：{evidence}"
                    )
        if result["decision"] == "ASSIST_REQUIRED" and not result["target_agencies"]:
            review_reasons.append("模型判定需要协助查询，但未给出有职责依据的目标机关")
        if result["decision"] != "ASSIST_REQUIRED" and result["target_agencies"]:
            review_reasons.append("模型结论与协助机构列表不一致")
        if result["decision"] == "UNCERTAIN":
            review_reasons.append("机构职责不足以形成明确判断")
        if result["confidence"] < 0.65:
            review_reasons.append("模型置信度低于 0.65")
        result["review_reasons"] = list(dict.fromkeys(review_reasons))
        result["needs_assistance"] = result["decision"] == "ASSIST_REQUIRED"
        result["llm_live"] = True
        output_items.append(result)

    assist_item_nos = [item["item_no"] for item in output_items if item["needs_assistance"]]
    review_item_nos = [item["item_no"] for item in output_items if item["review_reasons"]]
    if assist_item_nos:
        conclusion = "ASSIST_REQUIRED"
    elif review_item_nos:
        conclusion = "REVIEW_REQUIRED"
    else:
        conclusion = "NO_ASSIST"
    return {
        "prompt_version": PROMPT_VERSION,
        "current_agency": {
            "directory_org_id": int(agency["org_id"]),
            "agency_name": agency["org_name"],
        },
        "conclusion": conclusion,
        "assist_required": conclusion == "ASSIST_REQUIRED",
        "assist_item_nos": assist_item_nos,
        "review_item_nos": review_item_nos,
        "human_review_required": bool(review_item_nos),
        "items": output_items,
        "llm_live": True,
    }


def unavailable_assessment(
    request_items: list[dict[str, Any]], reason: str
) -> dict[str, Any]:
    """职责配置或在线模型不可用时返回可持久化的人工核验结果。"""
    message = str(reason or "职责研判暂不可用").strip()
    items = [
        {
            "item_no": int(item["item_no"]),
            "decision": "UNCERTAIN",
            "target_agencies": [],
            "current_duty_evidence": [],
            "reason": message,
            "confidence": 0,
            "review_reasons": [message],
            "needs_assistance": False,
            "llm_live": False,
        }
        for item in request_items
    ]
    return {
        "prompt_version": PROMPT_VERSION,
        "conclusion": "REVIEW_REQUIRED",
        "assist_required": False,
        "assist_item_nos": [],
        "review_item_nos": [item["item_no"] for item in items],
        "human_review_required": True,
        "items": items,
        "llm_live": False,
    }


def assess_with_account(
    conn,
    request_items: list[dict[str, Any]],
    username: str,
) -> dict[str, Any]:
    """使用当前认证账号绑定的机构职责研判申请事项。"""
    agency = load_user_agency(conn, username)
    return assess_requests(request_items, agency, list_directory_agencies(conn))


def assess_with_org(
    conn,
    request_items: list[dict[str, Any]],
    org_id: int,
) -> dict[str, Any]:
    """后台任务使用服务端保存的账号机构快照进行职责研判。"""
    agency = load_agency_by_org_id(conn, org_id)
    return assess_requests(request_items, agency, list_directory_agencies(conn))


def apply_operator_selection(
    advice_result: dict[str, Any],
    item_assessment: dict[str, Any],
) -> dict[str, Any]:
    """经办人明确选择协助查询后，应用职责推荐并替换当前候选结论。"""
    merged = dict(advice_result or {})
    assessment = _normalize_targets(item_assessment)
    merged["assistAssessment"] = assessment
    merged["assistPromptVersion"] = PROMPT_VERSION
    merged["assistApplied"] = True
    merged["assistSource"] = "operator"

    review_reasons = [
        str(value).strip()
        for value in assessment.get("review_reasons") or []
        if str(value).strip()
    ]
    targets = [
        str(target.get("agency_name") or "").strip()
        for target in assessment.get("target_agencies") or []
        if str(target.get("agency_name") or "").strip()
    ]
    required_actions = list(review_reasons)
    if not targets:
        required_actions.append("确认协助查询对象")
    reason = str(assessment.get("reason") or "").strip()
    target_note = f"推荐协助机构：{'、'.join(targets)}" if targets else "暂未匹配到职责明确的协助机构"
    law = next(
        (item.get("law") for item in legal.DOC_TYPES if item.get("code") == "协助查询函"),
        "",
    )
    groups = [
        group for group in merged.get("groups") or []
        if group.get("src") != "法律法规库"
    ]
    hits = [
        hit for hit in merged.get("hits") or []
        if hit.get("src") != "法律法规库"
    ]
    merged.update(
        {
            "doc": "协助查询函",
            "openType": "",
            "qingxing": "经办人已设为协助查询函",
            "qingxingCodes": [],
            "lawRefs": (
                [f"《中华人民共和国政府信息公开条例》{law}"] if law else []
            ),
            "templateVerdict": None,
            "defaultAdopted": [],
            "groups": groups,
            "hits": hits,
            "confidence": round(float(assessment.get("confidence") or 0) * 100),
            "suggest": "。".join(
                value.rstrip("。；; ") for value in (reason, target_note) if value
            ),
            "decisionStatus": "ready" if targets else "needs_facts",
            "requiredActions": list(dict.fromkeys(required_actions)),
            "llm_live": bool(assessment.get("llm_live", True)),
        }
    )
    return merged


def _coerce_advice_result(advice_result: Any) -> dict[str, Any]:
    if isinstance(advice_result, str):
        try:
            advice_result = json.loads(advice_result or "{}")
        except (TypeError, json.JSONDecodeError):
            return {}
    return advice_result if isinstance(advice_result, dict) else {}


def operator_selection_applied(advice_result: Any) -> bool:
    """是否为当前版本由经办人明确选择产生的协助查询结论。"""
    return _coerce_advice_result(advice_result).get("assistApplied") is True


def selected_target_agencies(advice_result: Any) -> list[dict[str, Any]]:
    """读取经办人已确认的协助单位，兼容数据库中的 JSON 字符串。"""
    advice_result = _coerce_advice_result(advice_result)
    if advice_result.get("assistApplied") is not True:
        return []
    assessment = advice_result.get("assistAssessment")
    if not isinstance(assessment, dict):
        return []
    targets = assessment.get("target_agencies")
    if not isinstance(targets, list):
        return []
    return normalized_target_agencies(targets)


def attach_duty_assessment(
    advice_result: dict[str, Any],
    item_assessment: dict[str, Any],
    *,
    org_id: int | None,
) -> dict[str, Any]:
    """保存预计算职责归属，不改变公开性结论或触发协助查询流程。"""
    merged = dict(advice_result or {})
    merged["dutyAssessment"] = _normalize_targets(item_assessment)
    merged["dutyPromptVersion"] = PROMPT_VERSION
    merged["dutyOrgId"] = int(org_id) if org_id is not None else None
    return merged
