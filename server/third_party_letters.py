"""Compose and finalize the editable third-party consultation letter."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from . import composite_documents, documents


class ThirdPartyLetterError(ValueError):
    """The confirmed case cannot be rendered into a consultation letter."""


RECIPIENT_TOKEN = "【第三方姓名或单位名称】"
REFERENCE_TOKEN = "【你/单位】"
VALID_RECIPIENT_TYPES = {"个人", "单位"}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _esc(value: Any) -> str:
    return html.escape(_clean(value), quote=True)


def _display_org_name(org: Mapping[str, Any]) -> str:
    return _clean(
        org.get("document_name")
        or org.get("org_name")
        or org.get("org_short")
        or org.get("name")
        or org.get("org")
    ) or "办理机关"


def _channel_clause(case: Mapping[str, Any]) -> str:
    channel = _clean(case.get("channel"))
    return f"通过{_esc(channel)}提交的" if channel else "提交的"


def compose_draft(
    case: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    *,
    org: Mapping[str, Any] | None = None,
    issue_date: str | None = None,
    document_no: str = "",
) -> dict[str, Any]:
    """Build an editable draft containing the complete application restatement."""
    if not items:
        raise ThirdPartyLetterError("本件没有申请事项，无法生成征求第三方意见函")

    org = org or {}
    restatement = composite_documents.application_restatement(case, items)
    application_content = restatement["application_content"]
    if not application_content:
        raise ThirdPartyLetterError("本件缺少完整申请陈述，无法生成征求第三方意见函")

    applicant = _clean(case.get("applicant")) or "申请人"
    received = documents.format_document_date(case.get("recv_date") or case.get("date"))
    receipt = f"本机关于{_esc(received)}收到" if received else "本机关收到"
    purpose = restatement["supplemental_purpose"]
    purpose_clause = (
        f"申请所涉项目及用途说明为：{_esc(purpose)}。" if purpose else ""
    )
    org_name = _display_org_name(org)
    org_address = _clean(org.get("org_address") or org.get("address")) or "________"
    org_postcode = _clean(org.get("postcode") or org.get("postal_code")) or "________"
    issued = documents.format_document_date(issue_date or date.today().isoformat())
    number = _clean(document_no) or f"{date.today().year} 年 ___ 号"
    item_nos = [
        int(item.get("no") or index)
        for index, item in enumerate(items, 1)
    ]

    body = (
        '<section class="third-party-letter">'
        '<h1 class="third-party-title">征求第三方意见函</h1>'
        f'<p class="third-party-number">{_esc(number)}</p>'
        f'<p class="third-party-recipient">{RECIPIENT_TOKEN}：</p>'
        '<p class="third-party-paragraph">'
        f"你好！{receipt}申请人{_esc(applicant)}{_channel_clause(case)}政府信息公开申请。"
        f"{purpose_clause}申请的主要内容：{_esc(application_content)}。"
        "</p>"
        '<p class="third-party-paragraph">'
        f"本机关认为上述信息涉及{REFERENCE_TOKEN}的合法权益。根据"
        "《中华人民共和国政府信息公开条例》第三十二条规定，特向"
        f"{REFERENCE_TOKEN}书面征求是否同意公开该信息的意见。请{REFERENCE_TOKEN}"
        "将书面意见于____年__月__日前反馈本机关，"
        f"地址：{_esc(org_address)}，邮政编码：{_esc(org_postcode)}，并在信封正面标注"
        "“政府信息公开意见征求反馈”字样。如"
        f"{REFERENCE_TOKEN}不同意公开该信息，请说明理由。后续本机关将根据"
        "《中华人民共和国政府信息公开条例》第十五条、第三十二条规定依法进行处理。"
        "请及时反馈，逾期未反馈，视为同意公开。"
        "</p>"
        '<div class="third-party-signature">'
        f"<p>{_esc(org_name)}</p><p>{_esc(issued)}</p>"
        "</div>"
        "</section>"
    )
    return {
        "title": "征求第三方意见函",
        "body": body,
        "document_no": number,
        "item_nos": item_nos,
        "recipient_name": "",
        "recipient_type": "",
        "status": "待生成",
    }


def finalize_draft(
    draft_body: str,
    *,
    recipient_name: str,
    recipient_type: str,
) -> str:
    """Apply the operator-entered recipient and the corresponding reference."""
    body = _clean(draft_body)
    name = _clean(recipient_name)
    kind = _clean(recipient_type)
    if not body:
        raise ThirdPartyLetterError("征求第三方意见函正文不能为空")
    if len(body) > 200_000:
        raise ThirdPartyLetterError("征求第三方意见函正文过长")
    if not name:
        raise ThirdPartyLetterError("请填写第三方姓名或单位名称")
    if len(name) > 200:
        raise ThirdPartyLetterError("第三方姓名或单位名称不能超过 200 字")
    if kind not in VALID_RECIPIENT_TYPES:
        raise ThirdPartyLetterError("请选择第三方类型：个人或单位")
    if RECIPIENT_TOKEN not in body:
        raise ThirdPartyLetterError("函件正文缺少第三方名称位置，请恢复默认草稿后重试")
    if REFERENCE_TOKEN not in body:
        raise ThirdPartyLetterError("函件正文缺少第三方称谓位置，请恢复默认草稿后重试")
    return body.replace(RECIPIENT_TOKEN, _esc(name)).replace(
        REFERENCE_TOKEN, "你" if kind == "个人" else "单位"
    )


def storage_metadata(letter: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "recipient_name": _clean(letter.get("recipient_name")),
        "recipient_type": _clean(letter.get("recipient_type")),
        "item_nos": [int(no) for no in letter.get("item_nos") or [] if int(no) > 0],
        "document_no": _clean(letter.get("document_no")),
    }


def stored_view(row: Mapping[str, Any], *, include_body: bool = False) -> dict[str, Any]:
    data = dict(row)
    try:
        metadata = json.loads(data.get("metadata_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    item_nos = []
    for value in metadata.get("item_nos") or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in item_nos:
            item_nos.append(number)
    result = {
        "document_id": int(data.get("id") or 0),
        "title": _clean(data.get("title")) or "征求第三方意见函",
        "recipient_name": _clean(metadata.get("recipient_name")),
        "recipient_type": _clean(metadata.get("recipient_type")),
        "item_nos": item_nos,
        "document_no": _clean(metadata.get("document_no")),
        "status": _clean(data.get("status")),
        "editor": _clean(data.get("editor")),
        "created_at": _clean(data.get("created_at")),
        "updated_at": _clean(data.get("updated_at") or data.get("created_at")),
    }
    if include_body:
        result["body"] = _clean(data.get("body"))
    return result
