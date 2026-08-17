"""旧版复合办件的确定性答复文书编排。

该模块只接收数据库中已确认的分项和机构上下文，不访问数据库、不调用模型。
缺少交付材料、公开链接或法定情形时直接拒绝成文，避免用申请事项或占位文本补齐。
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from . import documents, legal, request_items


LEGACY_DOCUMENT_TYPE = "部分公开答复函"
LEGACY_OPEN_TYPE = "逐项答复"
DOCUMENT_FORMAT_VERSION = 10


class InvalidCompositeDocument(ValueError):
    """已确认分项不足以生成准确答复文书。"""


_DENIED_ALIASES = {
    "商业秘密": "BK2",
    "个人隐私": "BK2",
    "商业秘密、个人隐私": "BK2",
    "三安全一稳定": "BK3",
    "涉及“三安全一稳定”": "BK3",
    "法律法规禁止公开": "BK4",
    "内部事务": "BK5",
    "内部事务信息": "BK5",
    "过程性": "BK6",
    "过程性信息": "BK6",
    "行政执法案卷信息": "BK7",
    "第三方信息": "BK8",
    "涉及第三方合法权益": "BK8",
    "特别查询途径": "BK9",
    "档案馆保管": "BK10",
}

_UNAVAILABLE_ALIASES = {
    "信息不存在": "WF1",
    "申请的信息不存在": "WF1",
    "本机关不存在": "WF1",
    "不属于本机关公开": "WF2",
    "非本机关制作或保存": "WF2",
    "需加工、分析": "WF3",
    "需加工、分析的信息": "WF3",
    "补正后仍不明确": "WF4",
    "补正后申请内容仍不明确": "WF4",
}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _assist_feedback_paragraph(item: Mapping[str, Any]) -> str:
    """把已完成的协助查询对象和回执结果写入最终答复正文。"""
    if item.get("pre_letter") != "assist":
        return ""
    reply = item.get("pre_letter_reply")
    if not isinstance(reply, Mapping):
        return ""
    result = _clean(reply.get("result"))
    if not result:
        return ""
    advice = item.get("advise_result")
    assessment = advice.get("assistAssessment") if isinstance(advice, Mapping) else None
    raw_targets = assessment.get("target_agencies") if isinstance(assessment, Mapping) else []
    names = list(dict.fromkeys(
        _clean(target.get("agency_name"))
        for target in (raw_targets or [])
        if isinstance(target, Mapping) and _clean(target.get("agency_name"))
    ))
    target_text = "、".join(names) or "有关单位"
    return (
        '<p class="letter-paragraph">'
        f"为核实上述政府信息的制作、保存情况，本机关已向{_esc(target_text)}发出协助查询函。"
        f"协助查询反馈为：{_esc(result)}。"
        "</p>"
    )


def _esc(value: Any) -> str:
    return html.escape(_clean(value), quote=True)


def _compact_document_text(value: Any) -> str:
    return re.sub(r"\s+", "", _clean(value))


def _strip_terminal_punctuation(value: Any) -> str:
    return _compact_document_text(value).rstrip("，,。；;：:、！？!?")


def _application_content(
    case: Mapping[str, Any], items: Sequence[Mapping[str, Any]]
) -> str:
    content = _strip_terminal_punctuation(case.get("content"))
    if content:
        return content
    return "；".join(
        f"{int(item.get('no') or index)}、{_strip_terminal_punctuation(item.get('text'))}"
        for index, item in enumerate(items, 1)
        if _strip_terminal_punctuation(item.get("text"))
    )


def application_restatement(
    case: Mapping[str, Any], items: Sequence[Mapping[str, Any]]
) -> dict[str, str]:
    """Return the evidence-backed application text shared by formal letters."""
    application_statement = _strip_terminal_punctuation(
        case.get("application_statement")
    )
    application_content = _application_content(case, items)
    supplemental_purpose = _strip_terminal_punctuation(
        case.get("supplemental_purpose")
    )
    purpose = _strip_terminal_punctuation(case.get("purpose"))

    if (
        not supplemental_purpose
        and application_statement
        and application_content
        and purpose
        and application_statement.startswith(application_content)
    ):
        trailing_statement = application_statement[len(application_content):].lstrip(
            "，,。；;：:、！？!?"
        )
        if trailing_statement.startswith(purpose):
            application_statement = application_content
            supplemental_purpose = trailing_statement

    if (
        supplemental_purpose
        and application_statement
        and supplemental_purpose in application_statement
    ):
        supplemental_purpose = ""

    return {
        "supplemental_purpose": supplemental_purpose,
        "application_content": application_statement or application_content,
    }


def _normalized_law(value: Any) -> str:
    law = re.sub(r"\s+", "", _clean(value))
    law = law.replace("（", "(").replace("）", ")")
    law = re.sub(r"条第\(([一二三四五六七八九十]+)\)项", r"条\1项", law)
    law = re.sub(r"条第([一二三四五六七八九十]+)项", r"条\1项", law)
    return law.replace("(", "").replace(")", "")


def _valid_http_url(value: Any) -> str:
    url = _clean(value)
    if not url or any(ord(ch) < 32 for ch in url):
        return ""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username or parsed.password:
        return ""
    return url


def _resolve_qingxing(item: Mapping[str, Any], category: str) -> Mapping[str, Any]:
    no = item.get("no")
    qingxing_code = _clean(item.get("qingxing_code"))
    reason = _clean(item.get("reason"))
    law = _normalized_law(item.get("law"))
    options = list(legal.QINGXING_BY_CATEGORY[category])
    by_name = {q["name"]: q for q in options}
    aliases = _DENIED_ALIASES if category == "不予公开" else _UNAVAILABLE_ALIASES

    code = qingxing_code or aliases.get(reason)
    picked = legal.QINGXING_BY_CODE.get(code) if code else by_name.get(reason)
    if picked is not None and picked["category"] != category:
        picked = None
    if picked is None and law:
        matches = [q for q in options if law in _normalized_law(q["law"])]
        if len(matches) == 1:
            picked = matches[0]
    if picked is None:
        raise InvalidCompositeDocument(f"第{no}项未确认可识别的{category}法定情形")

    canonical_law = _normalized_law(picked["law"])
    if law and law not in canonical_law and canonical_law not in law:
        raise InvalidCompositeDocument(
            f"第{no}项确认的法条与法定情形「{picked['name']}」不一致"
        )
    return picked


def _selected_hits(items: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    adopted: list[dict[str, Any]] = []
    adopted_keys: set[tuple[str, str]] = set()
    by_item: dict[int, list[dict[str, Any]]] = {}

    for item in items:
        no = int(item.get("no") or 0)
        hits = {
            f"{_clean(hit.get('src'))}|{_clean(hit.get('t'))}": hit
            for hit in (item.get("hits") or [])
            if isinstance(hit, Mapping) and _clean(hit.get("t"))
        }
        selected: list[dict[str, Any]] = []
        for raw_key in item.get("adopted") or []:
            key = _clean(raw_key)
            hit = hits.get(key)
            if hit is None:
                raise InvalidCompositeDocument(f"第{no}项存在已失效的上下文引用：{key or '空引用'}")
            entry = {
                "src": _clean(hit.get("src")),
                "title": _clean(hit.get("t")),
                "url": _valid_http_url(hit.get("url")),
            }
            navigation_path = _clean(hit.get("navigation_path"))
            if navigation_path:
                entry["navigation_path"] = navigation_path
            if hit.get("kb_id") is not None:
                entry["kb_id"] = hit.get("kb_id")
            selected.append(entry)
            dedupe_key = (entry["src"], entry["title"])
            if dedupe_key not in adopted_keys:
                adopted_keys.add(dedupe_key)
                adopted.append(entry)
        by_item[no] = selected
    return adopted, by_item


def _register_attachments(
    item: Mapping[str, Any],
    selected: Sequence[Mapping[str, Any]],
    attachments: list[str],
    attachment_map: list[dict[str, Any]],
) -> list[int]:
    no = int(item.get("no") or 0)
    names = list(dict.fromkeys(_clean(name) for name in (item.get("attach") or []) if _clean(name)))
    if not names:
        raise InvalidCompositeDocument(f"第{no}项为随函提供，但尚未确认真实随函材料")

    selected_shared = {
        _clean(entry.get("title"))
        for entry in selected
        if _clean(entry.get("src")) == "资料共享库"
    }
    unauthorized = [name for name in names if name not in selected_shared]
    if unauthorized:
        raise InvalidCompositeDocument(
            f"第{no}项随函材料未关联已采纳的资料共享库证据：{'、'.join(unauthorized)}"
        )

    refs: list[int] = []
    for name in names:
        if name not in attachments:
            attachments.append(name)
            attachment_map.append({"no": len(attachments), "name": name, "item_nos": [no]})
        attachment_no = attachments.index(name) + 1
        refs.append(attachment_no)
        mapping = attachment_map[attachment_no - 1]
        if no not in mapping["item_nos"]:
            mapping["item_nos"].append(no)
    return refs


def _applicant_reference(case: Mapping[str, Any]) -> str:
    applicant_type = _clean(case.get("applicant_type"))
    return "贵单位" if "单位" in applicant_type or "法人" in applicant_type else "您"


def _personalize_clause(value: Any, reference: str) -> str:
    return _clean(value).replace("你（单位）", reference).replace("你", reference)


def _public_url_html(url: Any) -> str:
    value = _valid_http_url(url)
    return (
        f'<a href="{_esc(value)}" target="_blank" rel="noopener noreferrer" '
        f'title="在新窗口打开">'
        f'{_esc(value)}</a>'
    )


def _join_public_urls(urls: Sequence[str]) -> str:
    entries = [_public_url_html(url) for url in urls]
    if len(entries) <= 1:
        return entries[0] if entries else ""
    return "、".join(entries[:-1]) + "和" + entries[-1]


def _public_columns(links: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    columns: dict[str, list[str]] = {}
    for entry in links:
        navigation_path = _clean(entry.get("navigation_path"))
        if not navigation_path:
            navigation_path = "【待补充文章所在栏目】"
        url = _valid_http_url(entry.get("url"))
        if url and url not in columns.setdefault(navigation_path, []):
            columns[navigation_path].append(url)
    return columns


def _public_access_html(links: Sequence[Mapping[str, Any]]) -> str:
    columns = _public_columns(links)

    descriptions = []
    for navigation_path, urls in columns.items():
        url_label = "网址链接为" if len(urls) == 1 else "网址链接分别为"
        descriptions.append(
            f'“{_esc(navigation_path)}”栏目'
            f'（{url_label}：{_join_public_urls(urls)}）'
        )
    if len(descriptions) == 1:
        description = descriptions[0]
        return description.replace("栏目（", "栏目获取相关信息（", 1)
    return "以下栏目获取相关信息：" + "；".join(
        f"{index}. {description}" for index, description in enumerate(descriptions, 1)
    )


def _active_public_reply_html(
    links: Sequence[Mapping[str, Any]], reference: str, *, subject: str = ""
) -> str:
    """把申请事项直接作为主语，按查明事实、依据、获取方式编排答复。"""
    columns = _public_columns(links)
    if len(columns) == 1:
        navigation_path, urls = next(iter(columns.items()))
        url_label = "网址链接为" if len(urls) == 1 else "网址链接分别为"
        return (
            f'{_esc(subject)}已在“{_esc(navigation_path)}”栏目主动公开。根据'
            "《中华人民共和国政府信息公开条例》第三十六条第（一）项规定，"
            f"建议{_esc(reference)}通过该栏目获取相关信息"
            f"（{url_label}：{_join_public_urls(urls)}）。"
        )

    locations = []
    for index, (navigation_path, urls) in enumerate(columns.items(), 1):
        url_label = "网址链接为" if len(urls) == 1 else "网址链接分别为"
        locations.append(
            f'{index}. “{_esc(navigation_path)}”栏目'
            f"（{url_label}：{_join_public_urls(urls)}）"
        )
    return (
        f"{_esc(subject)}已在以下栏目主动公开："
        + "；".join(locations)
        + "。根据《中华人民共和国政府信息公开条例》第三十六条第（一）项规定，"
        + f"建议{_esc(reference)}通过上述栏目获取相关信息。"
    )


def _consistent_item_number_prefixes(
    items: Sequence[Mapping[str, Any]],
) -> dict[int, str]:
    """Return item-number prefixes only when the whole list proves the structure."""
    if len(items) < 2:
        return {}
    prefixes: dict[int, str] = {}
    has_explicit_delimiter = False
    for item in items:
        no = int(item.get("no") or 0)
        text = _compact_document_text(item.get("text"))
        if no < 1 or not text.startswith(str(no)):
            return {}
        match = re.match(rf"^{re.escape(str(no))}[、.．，,：:）)]?", text)
        if not match:
            return {}
        prefix = match.group(0)
        prefixes[no] = prefix
        has_explicit_delimiter = has_explicit_delimiter or prefix != str(no)
    return prefixes if has_explicit_delimiter else {}


def _item_heading(
    item: Mapping[str, Any],
    reference: str,
    *,
    structural_prefix: str = "",
    direct_continuation: bool = False,
) -> str:
    no = int(item.get("no") or 0)
    raw_text = _compact_document_text(item.get("text"))
    text = _compact_document_text(request_items.display_request_text(
        item.get("text"),
        source_label=item.get("source_label"),
        group_raw_text=item.get("source_group_text"),
    ))
    if structural_prefix and text == raw_text and text.startswith(structural_prefix):
        text = text[len(structural_prefix):].lstrip()
    if no < 1 or not text:
        raise InvalidCompositeDocument("分项序号或证据原文缺失，无法生成逐项答复")
    separator = ""
    if not direct_continuation and not text.endswith(("，", "。", "；", "：", "！", "？")):
        separator = "；"
    return (
        f'<p class="letter-item-heading">{no}、{_esc(reference)}申请的信息：'
        f'{_esc(text)}{separator}</p>'
    )


def _denied_text(item: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    qingxing = _resolve_qingxing(item, "不予公开")
    text = qingxing["clause"]
    if qingxing["code"] == "BK3":
        text = text.replace("你申请公开的信息由于×××原因（说明理由），", "")
    return _esc(text), qingxing


def _unavailable_text(item: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    qingxing = _resolve_qingxing(item, "无法提供")
    no = int(item.get("no") or 0)
    if qingxing["code"] == "WF4" and not _clean(item.get("reason")):
        raise InvalidCompositeDocument(
            f"第{no}项属于补正后仍不明确，旧版分项缺少补正通知及提交日期，不能自动成文"
        )
    return _esc(qingxing["clause"]), qingxing


def compose(
    case: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    *,
    org: Mapping[str, Any],
    document_number: str,
    issue_date: str,
    allow_missing_public_links: bool = False,
) -> dict[str, Any]:
    """根据已确认旧版分项生成逐项答复文书。"""
    applicant = _clean(case.get("applicant"))
    org_name = _clean(
        org.get("document_name") or org.get("org_name") or org.get("org_short") or org.get("org")
    )
    if not applicant:
        raise InvalidCompositeDocument("申请人信息缺失，无法生成答复文书")
    if not org_name:
        raise InvalidCompositeDocument("办件所属受理机关缺失，无法生成答复文书")
    if not _clean(issue_date):
        raise InvalidCompositeDocument("成文日期缺失，无法生成答复文书")
    if not items:
        raise InvalidCompositeDocument("复合办件没有可答复的申请事项")
    if any(not bool(item.get("confirmed")) for item in items):
        raise InvalidCompositeDocument("尚有申请事项未完成人工确认")
    pending_external = [
        int(item.get("no") or 0)
        for item in items
        if item.get("pre_letter") in {"thirdparty", "assist"}
        and item.get("pre_letter_ok") != 0
        and not item.get("pre_letter_reply")
    ]
    if pending_external:
        raise InvalidCompositeDocument(
            f"第{'、'.join(str(no) for no in pending_external)}项尚待外部反馈，不能生成答复函"
        )

    adopted, adopted_by_item = _selected_hits(items)
    attachments: list[str] = []
    attachment_map: list[dict[str, Any]] = []
    paragraphs = []
    reference = _applicant_reference(case)
    if _clean(document_number):
        paragraphs.append(f"<p class=\"letter-number\">{_esc(document_number)}</p>")
    paragraphs.append(f'<p class="letter-recipient">{_esc(applicant)}：</p>')
    recv_date = documents.format_document_date(case.get("recv_date") or case.get("date"))
    receipt = f"本机关于{_esc(recv_date)}收到" if recv_date else "本机关收到"
    restatement = application_restatement(case, items)
    supplemental_purpose = restatement["supplemental_purpose"]
    application_content = restatement["application_content"]
    complete_application = "；".join(
        part for part in (supplemental_purpose, application_content) if part
    )
    intro = f"{receipt}{reference}提出的政府信息公开申请。"
    intro += f"申请内容为：{complete_application}。经审查，现答复如下："
    paragraphs.append(f'<p class="letter-intro">{_esc(intro)}</p>')

    summary = {"public": 0, "denied": 0, "unavailable": 0, "partial": 0}
    warnings: list[str] = []
    if any(
        entry.get("src") == "公开网站库"
        and entry.get("url")
        and not entry.get("navigation_path")
        for entry in adopted
    ):
        warnings.append("已主动公开证据缺少所属栏目路径")
    delivery_keys: set[tuple[str, str]] = set()
    missing_public_link_item_nos: list[int] = []

    structural_prefixes = _consistent_item_number_prefixes(items)
    for item in items:
        no = int(item.get("no") or 0)
        doc_type = _clean(item.get("type"))
        open_type = _clean(item.get("open_type"))
        if doc_type == "可以查阅答复函":
            open_type = "可以查阅"
        selected = adopted_by_item.get(no, [])
        explanation = (
            "" if doc_type == "非公开类答复函"
            else _clean(item.get("reply_explanation"))
        )
        assist_feedback = _assist_feedback_paragraph(item)
        segments = item.get("reply_segments") or []
        direct_continuation = (
            doc_type in {"公开类答复函", "可以查阅答复函"}
            and open_type in {"已主动公开", "予以公开", "可以查阅"}
            and not explanation
            and not assist_feedback
            and not segments
        )
        paragraphs.append(
            _item_heading(
                item,
                reference,
                structural_prefix=structural_prefixes.get(no, ""),
                direct_continuation=direct_continuation,
            )
        )

        if explanation:
            ending = "" if explanation.endswith(("。", "；", "！", "？")) else "。"
            paragraphs.append(
                f'<p class="letter-paragraph">{_esc(explanation)}{ending}</p>'
            )

        if assist_feedback:
            paragraphs.append(assist_feedback)

        if segments:
            segment_categories: set[str] = set()
            for segment_index, segment in enumerate(segments, 1):
                if not isinstance(segment, Mapping):
                    raise InvalidCompositeDocument(f"第{no}项第{segment_index}个答复分段无效")
                code = _clean(segment.get("qingxing_code"))
                verdict = legal.verdict_option(code)
                if not verdict:
                    raise InvalidCompositeDocument(
                        f"第{no}项第{segment_index}个答复分段未选择有效的正式答复情形"
                    )
                response_text = _clean(segment.get("response_text"))
                if not response_text:
                    raise InvalidCompositeDocument(
                        f"第{no}项第{segment_index}个答复分段尚未填写事实与处理说明"
                    )
                segment_keys = {
                    _clean(key) for key in (segment.get("adopted") or []) if _clean(key)
                }
                segment_selected = [
                    entry for entry in selected
                    if not segment_keys
                    or f"{entry.get('src', '')}|{entry.get('title', '')}" in segment_keys
                ]
                suffix = ""
                if code == "GK1":
                    links = [
                        entry for entry in segment_selected
                        if entry.get("src") == "公开网站库" and entry.get("url")
                    ]
                    if links:
                        suffix = f"建议{_esc(reference)}通过{_public_access_html(links)}。"
                        delivery_keys.update((entry["src"], entry["title"]) for entry in links)
                    elif not allow_missing_public_links:
                        raise InvalidCompositeDocument(
                            f"第{no}项第{segment_index}个答复分段为已主动公开，但尚未采纳真实公开链接"
                        )
                    else:
                        missing_public_link_item_nos.append(no)
                        suffix = (
                            f'<span class="missing-public-link" data-missing-public-link="{no}">'
                            f'【待补充第{no}项公开链接】</span>'
                        )
                        warnings.append(f"第{no}项尚未采纳公开信息，请在答复函编辑中补充真实链接")
                    segment_categories.add("public")
                elif code in {"GK2", "GK4"}:
                    names = [
                        _clean(entry.get("title")) for entry in segment_selected
                        if _clean(entry.get("src")) == "资料共享库" and _clean(entry.get("title"))
                    ]
                    segment_item = dict(item)
                    segment_item["attach"] = names
                    refs = _register_attachments(
                        segment_item, segment_selected, attachments, attachment_map
                    )
                    suffix = f"（见{'、'.join(f'附件{ref}' for ref in refs)}）"
                    segment_categories.add("partial" if code == "GK4" else "public")
                elif code.startswith("BK"):
                    segment_categories.add("denied")
                elif code.startswith("WF"):
                    segment_categories.add("unavailable")
                else:
                    segment_categories.add("public")

                scope = _clean(segment.get("scope"))
                scope_html = f"<strong>其中，{_esc(scope)}：</strong>" if scope else ""
                separator = "" if response_text.endswith(("。", "；", "！", "？")) else "。"
                paragraphs.append(
                    f'<p class="letter-paragraph">{scope_html}{_esc(response_text)}{separator}{suffix}</p>'
                )

            if len(segment_categories) == 1:
                only = next(iter(segment_categories))
                summary[only] += 1
            else:
                summary["partial"] += 1
            warnings.append(f"第{no}项采用多段答复，请复核每个分段的事实、结论和依据")
            continue

        if doc_type in {"公开类答复函", "可以查阅答复函"}:
            summary["public"] += 1
            if open_type == "已主动公开":
                links = [
                    entry for entry in selected
                    if entry.get("src") == "公开网站库" and entry.get("url")
                ]
                if not links:
                    if not allow_missing_public_links:
                        raise InvalidCompositeDocument(f"第{no}项为已主动公开，但尚未采纳真实公开链接")
                    missing_public_link_item_nos.append(no)
                    access_html = (
                        f'<span class="missing-public-link" data-missing-public-link="{no}">'
                        f'【待补充第{no}项公开链接】</span>'
                    )
                    access_text = f"建议{_esc(reference)}通过{access_html}获取相关信息。"
                    warnings.append(f"第{no}项尚未采纳公开信息，请在答复函编辑中补充真实链接")
                else:
                    access_text = ""
                clause = (
                    _active_public_reply_html(
                        links,
                        reference,
                        subject="" if direct_continuation else "该信息",
                    )
                    if links
                    else (
                        ("" if direct_continuation else "该信息")
                        + "已主动公开。根据《中华人民共和国政府信息公开条例》"
                        f"第三十六条第（一）项规定，{access_text}"
                    )
                )
                paragraphs.append(f'<p class="letter-paragraph">{clause}</p>')
                delivery_keys.update((entry["src"], entry["title"]) for entry in links)
            elif open_type == "予以公开":
                refs = _register_attachments(item, selected, attachments, attachment_map)
                ref_text = "、".join(f"附件{ref}" for ref in refs)
                clause = (
                    ("" if direct_continuation else "该信息")
                    + "属于可以公开范围。根据《中华人民共和国政府信息公开条例》"
                    "第三十六条第（二）项规定，本机关将相关信息随本答复函"
                    f"一并寄送给{_esc(reference)}，请查收"
                )
                paragraphs.append(f'<p class="letter-paragraph">{clause}（见{ref_text}）。</p>')
            elif open_type == "可以查阅":
                address = _clean(org.get("org_address") or org.get("address"))
                phone = _clean(org.get("org_phone") or org.get("phone"))
                if not address or not phone:
                    raise InvalidCompositeDocument(f"第{no}项安排查阅，但受理机关地址或联系电话未维护")
                clause = (
                    ("" if direct_continuation else "该信息")
                    + "属于可以公开范围，但因公开成本过高，根据"
                    "《中华人民共和国政府信息公开条例》第四十条规定，"
                    f"{_esc(reference)}可至{_esc(org_name)}现场查阅、抄录。"
                    f"地址：{_esc(address)}，电话：{_esc(phone)}。"
                )
                paragraphs.append(f'<p class="letter-paragraph">{clause}</p>')
            else:
                raise InvalidCompositeDocument(f"第{no}项未确认可以公开的具体提供方式")
        elif doc_type == "非公开类答复函":
            summary["denied"] += 1
            denied, _ = _denied_text(item)
            paragraphs.append(
                f'<p class="letter-paragraph">{denied.replace("你", _esc(reference))}</p>'
            )
            warnings.append(f"第{no}项为不予公开结论，请复核法定情形与法定依据")
        elif doc_type == "无法提供答复函":
            summary["unavailable"] += 1
            unavailable, _ = _unavailable_text(item)
            paragraphs.append(
                f'<p class="letter-paragraph">{unavailable.replace("你", _esc(reference))}</p>'
            )
        elif doc_type == "部分公开答复函":
            summary["partial"] += 1
            refs = _register_attachments(item, selected, attachments, attachment_map)
            ref_text = "、".join(f"附件{ref}" for ref in refs)
            clause = _esc(_personalize_clause(legal.QINGXING_BY_CODE["GK4"]["clause"], reference))
            paragraphs.append(f'<p class="letter-paragraph">{clause}（见{ref_text}）</p>')
            warnings.append(f"第{no}项为部分公开结论，请复核区分处理范围")
        else:
            raise InvalidCompositeDocument(f"第{no}项答复类型不受旧版复合文书支持：{doc_type or '空'}")

    for entry in adopted:
        if (entry["src"], entry["title"]) in delivery_keys:
            entry["delivery"] = True

    review_org = _clean(org.get("review_org"))
    if not review_org:
        review_org = _clean(org.get("org_parent_name")) or "泰顺县人民政府"
        warnings.append("受理机关尚未配置行政复议机关，本稿暂按兼容值生成，请出函前核对")
    litigation_court = _clean(org.get("litigation_court")) or "具有管辖权的人民法院"
    paragraphs.append(
        f'<p class="letter-remedy">如{_esc(reference)}认为本机关本次答复不符合'
        "《中华人民共和国政府信息公开条例》规定要求，"
        "可根据《中华人民共和国行政复议法》和《中华人民共和国行政诉讼法》规定，"
        f"在收到本答复之日起60日内向{_esc(review_org)}提起行政复议，"
        f"或在6个月内向{_esc(litigation_court)}提起行政诉讼。</p>"
    )
    if attachments:
        paragraphs.append('<p class="letter-attachments-heading">附件：</p>')
        paragraphs.extend(
            f'<p class="letter-attachment-item">{index}. {_esc(name)}</p>'
            for index, name in enumerate(attachments, 1)
        )
    contact_department = _clean(org.get("contact_department"))
    contact = [
        f"联系单位及科室：{_esc(org_name)}{_esc(contact_department)}"
        if contact_department else f"联系单位：{_esc(org_name)}"
    ]
    contact_phone = _clean(org.get("actor_phone") or org.get("phone") or org.get("org_phone"))
    if contact_phone:
        contact.append(f"联系电话：{_esc(contact_phone)}")
    paragraphs.append(
        f"<p class=\"letter-signature\">{_esc(org_name)}<br>{_esc(issue_date)}</p>"
    )
    paragraphs.append(f'<p class="letter-contact">（{"，".join(contact)}）</p>')

    if not _clean(document_number):
        warnings.append("办件所属受理机关尚未绑定答复文号，请绑定后再正式出函")
    warnings.append("正式出函前请复核逐项结论、交付材料、获取途径和救济告知")

    return {
        "doc_type": LEGACY_DOCUMENT_TYPE,
        "open_type": LEGACY_OPEN_TYPE,
        "title": "答复函",
        "sub": "",
        "no": _clean(document_number),
        "body": "".join(paragraphs),
        "risk": "；".join(dict.fromkeys(warnings)) + "。",
        "warnings": list(dict.fromkeys(warnings)),
        "attach": attachments,
        "attach_map": attachment_map,
        "adopted": adopted,
        "org_name": org_name,
        "issue_date": _clean(issue_date),
        "item_count": len(items),
        "summary": summary,
        "missing_public_link_item_nos": missing_public_link_item_nos,
    }
