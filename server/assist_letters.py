"""Compose assist-query letters grouped by recipient set.

The workflow supplies confirmed case items and organization context. This module
does not access the database or call a model; it owns recipient grouping and the
formal letter wording so every caller produces the same documents.
"""

from __future__ import annotations

import html
import json
import re
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from . import assist_query, documents


class AssistLetterError(ValueError):
    """Confirmed assist items cannot be rendered into recipient letters."""


def storage_metadata(letter: Mapping[str, Any]) -> dict[str, Any]:
    """Return the stable routing facts stored beside an editable letter body."""
    return {
        "target_org_id": letter.get("target_org_id"),
        "target_org_ids": list(letter.get("target_org_ids") or []),
        "target_names": _target_names(letter),
        "target_name": _clean(letter.get("target_name")),
        "item_nos": [int(no) for no in letter.get("item_nos") or [] if int(no) > 0],
        "document_no": _clean(letter.get("document_no")),
    }


def stored_view(row: Mapping[str, Any], *, include_body: bool = False) -> dict[str, Any]:
    """Normalize a persisted document for generation, list, and detail callers."""
    data = dict(row)
    try:
        metadata = json.loads(data.get("metadata_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    target_org_ids = metadata.get("target_org_ids")
    if not isinstance(target_org_ids, list):
        target_org_ids = []
    if not target_org_ids and metadata.get("target_org_id") is not None:
        target_org_ids = [metadata.get("target_org_id")]
    title = _clean(data.get("title")) or "协助查询函"
    target_name = _clean(metadata.get("target_name"))
    if not target_name:
        match = re.match(r"^协助查询函（致(.+)）$", title)
        target_name = _clean(match.group(1)) if match else ""
    target_names = _target_names({**metadata, "target_name": target_name})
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
        "title": title,
        "target_org_id": metadata.get("target_org_id"),
        "target_org_ids": target_org_ids,
        "target_names": target_names,
        "target_name": target_name,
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


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _esc(value: Any) -> str:
    return html.escape(_clean(value), quote=True)


def _target_names(letter: Mapping[str, Any]) -> list[str]:
    names = letter.get("target_names")
    if isinstance(names, list):
        values = [_clean(name) for name in names]
    else:
        values = [_clean(name) for name in _clean(letter.get("target_name")).split("、")]
    return list(dict.fromkeys(name for name in values if name))


def recipient_key(letter: Mapping[str, Any]) -> tuple[str, ...]:
    """Return an order-independent key for a letter's selected agency set."""
    return tuple(sorted({
        re.sub(r"\s+", "", name).casefold()
        for name in _target_names(letter)
        if re.sub(r"\s+", "", name)
    }))


_ITEM_NUMBER_PREFIX = re.compile(r"^\s*(?P<number>\d{1,3})\s*[、,，.．。)）]\s*")


def _item_text(item: Mapping[str, Any]) -> str:
    text = _clean(item.get("text_resolved") or item.get("text"))
    match = _ITEM_NUMBER_PREFIX.match(text)
    try:
        item_no = int(item.get("no"))
    except (TypeError, ValueError):
        item_no = 0
    if match and int(match.group("number")) == item_no:
        text = text[match.end():]
    return text.strip()


def _target_key(target: Mapping[str, Any]) -> tuple[str, str]:
    name = re.sub(r"\s+", "", _clean(target.get("agency_name")))
    return "name", name


def _purpose_text(case: Mapping[str, Any]) -> str:
    return re.sub(r"\s+", "", _clean(case.get("purpose"))).rstrip(
        "，,。；;：:、！？!?"
    )


def _display_org_name(org: Mapping[str, Any]) -> str:
    return _clean(
        org.get("document_name")
        or org.get("org_name")
        or org.get("org_short")
        or org.get("name")
        or org.get("org")
    ) or "办理机关"


def _feedback_office(org_name: str, org: Mapping[str, Any]) -> str:
    department = _clean(org.get("contact_department"))
    if not department:
        return org_name
    if department in org_name or org_name in department:
        return department
    return f"{org_name}{department}"


def _numbered_items(items: Sequence[Mapping[str, Any]]) -> str:
    rows = []
    for index, item in enumerate(items, 1):
        text = _item_text(item).rstrip("；;。")
        if not text:
            raise AssistLetterError(f"第{item.get('no') or index}项缺少申请内容")
        terminator = "。" if index == len(items) else "；"
        rows.append(
            f'<span class="assist-query-item">{index}、{_esc(text)}{terminator}</span>'
        )
    return "".join(rows)


def compose(
    case: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    *,
    org: Mapping[str, Any] | None = None,
    actor: Mapping[str, Any] | None = None,
    issue_date: str | None = None,
) -> list[dict[str, Any]]:
    """Return one formal letter per recipient set, merging all matching items.

    Items with the same selected agencies share one joint letter. Recipient-set
    order follows the first matching item; item order follows the application.
    """
    grouped: OrderedDict[tuple[str, ...], dict[str, Any]] = OrderedDict()
    for item in sorted(items, key=lambda value: int(value.get("no") or 0)):
        targets = assist_query.selected_target_agencies(item.get("advise_result"))
        seen: set[tuple[str, str]] = set()
        recipients: list[dict[str, Any]] = []
        for target in targets:
            name = _clean(target.get("agency_name"))
            key = _target_key(target)
            if not name or not key[1] or key in seen:
                continue
            seen.add(key)
            recipients.append({
                "key": key[1],
                "name": name,
                "org_id": target.get("directory_org_id"),
            })
        if not recipients:
            continue
        recipient_key = tuple(sorted(recipient["key"] for recipient in recipients))
        org_ids = list(dict.fromkeys(
            recipient["org_id"] for recipient in recipients
            if recipient["org_id"] is not None
        ))
        group = grouped.setdefault(
            recipient_key,
            {
                "target_org_id": org_ids[0] if len(org_ids) == 1 else None,
                "target_org_ids": org_ids,
                "target_names": [recipient["name"] for recipient in recipients],
                "target_name": "、".join(recipient["name"] for recipient in recipients),
                "items": [],
            },
        )
        group["items"].append(item)

    if not grouped:
        return []

    org = org or {}
    actor = actor or {}
    org_name = _display_org_name(org)
    applicant = _clean(case.get("applicant")) or "申请人"
    received = documents.format_document_date(case.get("recv_date")) or "____年__月__日"
    issued = documents.format_document_date(issue_date or date.today().isoformat())
    year_match = re.match(r"^(\d{4})", issue_date or date.today().isoformat())
    document_no = f"{year_match.group(1) if year_match else date.today().year} 年 ___ 号"
    contact_name = _clean(actor.get("name") or actor.get("username")) or "经办人"
    contact_phone = _clean(actor.get("phone") or org.get("org_phone") or org.get("phone")) or "________"
    feedback_office = _feedback_office(org_name, org)
    purpose = _purpose_text(case)
    purpose_clause = (
        f"申请内容为：{_esc(purpose)}，根据《中华人民共和国政府信息公开条例》申请公开如下信息："
        if purpose
        else "申请公开如下信息："
    )

    letters: list[dict[str, Any]] = []
    for group in grouped.values():
        recipient_items = group.pop("items")
        target_name = group["target_name"]
        item_nos = [int(item.get("no") or 0) for item in recipient_items]
        body = (
            '<section class="assist-query-letter">'
            '<h1 class="assist-query-title">协助查询函</h1>'
            f'<p class="assist-query-number">{_esc(document_no)}</p>'
            f'<p class="assist-query-recipient">{_esc(target_name)}：</p>'
            '<p class="assist-query-paragraph">'
            f"本机关于{_esc(received)}收到{_esc(applicant)}提出的政府信息公开申请，"
            f"{purpose_clause}"
            f"{_numbered_items(recipient_items)}"
            "</p>"
            '<p class="assist-query-paragraph">'
            "请协助查询上述相关内容，并将查询结果于收到本函之日起5个工作日内"
            f"书面反馈至{_esc(feedback_office)}（联系人：{_esc(contact_name)}，"
            f"电话：{_esc(contact_phone)}）。"
            "</p>"
            '<div class="assist-query-signature">'
            f"<p>{_esc(org_name)}</p><p>{_esc(issued)}</p>"
            "</div>"
            "</section>"
        )
        letters.append({
            **group,
            "item_nos": item_nos,
            "title": f"协助查询函（致{target_name}）",
            "document_no": document_no,
            "body": body,
        })
    return letters
