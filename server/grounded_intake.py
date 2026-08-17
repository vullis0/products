"""Grounded, partially-valid application draft assembly for intelligent intake.

Deterministic extraction and semantic extraction are accepted independently.
Every accepted request item is rebound to immutable OCR evidence before it can
enter the business draft.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from . import application_draft, db, ingest, intake_structure, llm, privacy


PROMPT_VERSION = "grounded-intake-v8-unified-repair"


FIELD_NAMES = (
    "applicant_type",
    "applicant",
    "work_unit",
    "id_type",
    "idcard",
    "phone",
    "email",
    "postcode",
    "address",
    "content",
    "purpose",
    "get_way",
    "reply_way",
    "apply_date",
)

PURPOSE_LABELS = (
    "申请理由及用途",
    "所需信息的用途描述",
    "获取信息的用途",
    "用途描述",
    "申请用途",
    "使用用途",
)

ADDRESS_LABELS = (
    "通信地址",
    "通讯地址",
    "联系地址",
    "联系住址",
)

CONTENT_LABELS = (
    "所需信息的名称及内容描述",
    "所需信息的内容描述",
    "申请公开的政府信息内容描述",
    "申请公开的政府信息内容",
    "申请公开信息内容描述",
    "申请内容",
    "内容描述",
)

LEGAL_CONCLUSIONS = ("不予公开", "信息不存在", "已主动公开", "可以公开", "予以公开")
PUNCTUATION_EQUIVALENTS = str.maketrans(
    {
        "，": ",",
        "、": ",",
        "。": ".",
        "．": ".",
        "；": ";",
        "：": ":",
        "（": "(",
        "）": ")",
        "【": "[",
        "】": "]",
    }
)
_EMBEDDED_NUMBERED_MARKER = re.compile(
    r"(?:(?<=^)|(?<=[；;：:\n]))[ \t]*"
    r"(?P<label>[0-9]{1,2})[、.．][ \t]*"
)


def evidence_lines(layout: dict[str, Any], document_id: str = "D1") -> list[dict[str, Any]]:
    """Project OCR layout into stable, model-addressable evidence lines."""
    output = []
    for page in layout.get("pages") or []:
        page_no = int(page.get("page_no", len(output) + 1))
        page_lines = page.get("lines") or []
        if not page_lines and str(page.get("text") or ""):
            page_lines = [
                {
                    "text": str(page.get("text") or ""),
                    "start": int(page.get("start", 0)),
                    "end": int(page.get("end", 0)),
                    "box": [],
                }
            ]
        for line_no, line in enumerate(page_lines, 1):
            output.append(
                {
                    "line_id": f"{document_id}:P{page_no}:L{line_no:03d}",
                    "document_id": document_id,
                    "page": page_no,
                    "start": int(line.get("start", 0)),
                    "end": int(line.get("end", 0)),
                    "text": str(line.get("text") or ""),
                    "box": line.get("box") or [],
                }
            )
    return output


def model_evidence_lines(
    original: list[dict[str, Any]], redacted_layout: dict[str, Any]
) -> list[dict[str, Any]]:
    """Keep stable IDs while replacing model-visible text with redacted text."""
    redacted = evidence_lines(redacted_layout)
    if len(redacted) != len(original):
        return []
    return [
        {
            "line_id": source["line_id"],
            "text": safe["text"],
            "box": safe.get("box") or [],
        }
        for source, safe in zip(original, redacted)
    ]


def _box_bounds(line: dict[str, Any]) -> tuple[float, float, float, float] | None:
    points = line.get("box") or []
    if not isinstance(points, list):
        return None
    coordinates = [
        (float(point[0]), float(point[1]))
        for point in points
        if isinstance(point, (list, tuple)) and len(point) >= 2
    ]
    if len(coordinates) < 2:
        return None
    xs = [point[0] for point in coordinates]
    ys = [point[1] for point in coordinates]
    bounds = (min(xs), min(ys), max(xs), max(ys))
    return bounds if bounds[0] < bounds[2] and bounds[1] < bounds[3] else None


def _label_text(value: str) -> str:
    return re.sub(r"[\s:：()（）]", "", unicodedata.normalize("NFKC", value or ""))


def _field_from_layout(
    layout: dict[str, Any], labels: tuple[str, ...], *, separator: str = ""
) -> str:
    """Read a table cell whose label may be split vertically across OCR lines."""
    normalized_labels = sorted(
        {_label_text(value) for value in labels}, key=len, reverse=True
    )
    candidates: list[str] = []
    for page in layout.get("pages") or []:
        entries = []
        for line in page.get("lines") or []:
            text = str(line.get("text") or "").strip()
            bounds = _box_bounds(line)
            if text and bounds is not None:
                entries.append({"text": text, "bounds": bounds})
        short_entries = [
            entry for entry in entries if len(_label_text(entry["text"])) <= 10
        ]
        for anchor in short_entries:
            anchor_x0, _, anchor_x1, _ = anchor["bounds"]
            anchor_width = anchor_x1 - anchor_x0
            same_column = []
            for entry in short_entries:
                x0, _, x1, _ = entry["bounds"]
                overlap = max(0.0, min(anchor_x1, x1) - max(anchor_x0, x0))
                narrower = min(anchor_width, x1 - x0)
                aligned = narrower > 0 and overlap / narrower >= 0.5
                if aligned:
                    same_column.append(entry)
            same_column.sort(key=lambda entry: (entry["bounds"][1], entry["bounds"][0]))
            joined = ""
            owners = []
            for entry in same_column:
                normalized = _label_text(entry["text"])
                joined += normalized
                owners.extend([entry] * len(normalized))
            for label in normalized_labels:
                start = joined.find(label)
                if start < 0:
                    continue
                matched = owners[start : start + len(label)]
                unique_matched = list({id(entry): entry for entry in matched}.values())
                label_x1 = max(entry["bounds"][2] for entry in unique_matched)
                label_y0 = min(entry["bounds"][1] for entry in unique_matched)
                label_y1 = max(entry["bounds"][3] for entry in unique_matched)
                max_height = max(
                    entry["bounds"][3] - entry["bounds"][1]
                    for entry in unique_matched
                )
                if label_y1 - label_y0 > max_height * 6:
                    continue
                vertical_margin = max_height * 0.75
                values = [
                    entry
                    for entry in entries
                    if entry not in unique_matched
                    and entry["bounds"][0] > label_x1
                    and min(entry["bounds"][3], label_y1 + vertical_margin)
                    > max(entry["bounds"][1], label_y0 - vertical_margin)
                ]
                values.sort(key=lambda entry: (entry["bounds"][1], entry["bounds"][0]))
                value = separator.join(entry["text"] for entry in values).strip()
                if value:
                    candidates.append(value)
    return max(candidates, key=lambda value: len(_label_text(value)), default="")


def _purpose_from_layout(layout: dict[str, Any]) -> str:
    """Read a table-cell purpose when OCR interleaves vertical labels and values."""
    return _field_from_layout(layout, PURPOSE_LABELS)


def _layout_field_candidates(layout: dict[str, Any]) -> dict[str, str]:
    fields = {
        "address": _field_from_layout(layout, ADDRESS_LABELS),
        "content": _field_from_layout(layout, CONTENT_LABELS, separator="\n"),
        "purpose": _field_from_layout(layout, PURPOSE_LABELS),
    }
    return {name: value for name, value in fields.items() if value}


def extract_field_candidates(
    layout: dict[str, Any], supplied_fields: dict[str, Any] | None = None
) -> dict[str, str]:
    """Merge text and layout candidates, preserving explicit caller values last."""
    text = str((layout or {}).get("text") or "")
    fields = {
        name: str(value or "").strip()
        for name, value in ingest.extract_fields(text).items()
        if name in FIELD_NAMES
    }
    fields.update(_layout_field_candidates(layout))
    fields.update(
        {
            name: str(value).strip()
            for name, value in (supplied_fields or {}).items()
            if name in FIELD_NAMES and str(value or "").strip()
        }
    )
    return fields


def model_messages(lines: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Build a compact grounded-extraction prompt without offsets or raw spans."""
    system = """你负责从政府信息公开申请材料的 OCR 证据行中，一次识别表单字段、申请事项、案件上下文、申请叙事和收件分类。每行包含稳定 line_id、逐字 text 和 box 坐标；OCR 行顺序不等于表格单元格顺序，必须结合坐标和全文判断。
只输出一个 JSON 对象，格式为：
{"form_fields":{"applicant":{"value":"字段值","value_kind":"literal","fragments":[{"line_id":"...","quote":"逐字片段"}],"confidence":0.0,"ambiguity":[]}},"request_items":[{"fragments":[{"line_id":"D1:P1:L001","quote":"该行中的逐字片段"}],"requested_object":"信息对象","search_tags":["标签"],"confidence":0.0,"ambiguity":[]}],"case_context":[{"name":"实体逐字名称","kind":"项目或事项类型","fragments":[{"line_id":"...","quote":"逐字来源"}],"applies_to_items":[1],"confidence":0.0,"ambiguity":[]}],"narrative_segments":[{"logical_region":"application_statement/separate_purpose","role":"purpose_in_application_statement/request_lead_in/request/purpose_outside_application_statement","fragments":[{"line_id":"...","quote":"逐字片段"}],"confidence":0.0,"ambiguity":[]}],"classification":{"label":"依申请公开件/咨询/信访投诉举报","confidence":95,"nature":"简短性质","reason":"简短依据"}}
规则：
1. quote 必须逐字复制对应 evidence line 的连续子串，不得改写；跨行使用多个 fragment，且不得在下一行重复上一行末尾已经引用的字符。
2. 只识别申请公开信息的内容，不得把用途、理由、权利说明、身份信息、模板文字、附件清单或日期当成申请事项。
3. 显式连续编号通常一号一项；固定组成内部的枚举不要机械拆分。全部 request_items.fragments 按顺序合并后必须与全部 role=request 的 fragments 逐字一致，不得多出栏目文字，也不得漏掉、重复或改写请求。
4. 不得输出字符偏移。无法确认的内容省略，不得猜测。
5. 每个申请事项必须由模型输出 1-8 个 search_tags；标签只用于检索，不得包含是否公开、是否存在等法律结论。适用于申请事项的具体项目、地块、文件、事项或主体通过 case_context.applies_to_items 关联，值是从 1 开始的 request_items 序号；每个实体列出全部适用事项，不得把泛称或代称另建为实体。
6. OCR 行只表示视觉排版，不是词语或短语边界；跨行片段必须按上下文连续阅读，不得从下一行的半个词开始生成标签。
7. form_fields 必须逐一输出 applicant_type、applicant、work_unit、id_type、idcard、phone、email、postcode、address、get_way、reply_way、apply_date，不能输出 content 或 purpose。value_kind 只允许 literal、attachment_reference、missing：直接填写值用 literal；明确表示实际值由随附材料提供时，value 保留材料中的引用文字并用 attachment_reference；没有值用 missing、空 value 和空 fragments。applicant_type 的 value 只能归一为个人或单位，多名自然人仍是个人，证据引用支持该判断的原文。除 applicant_type 外，非空 value 必须能由 fragments 按顺序逐字还原。字段值必须结合 box 判断其所属单元格，并用同一姓名在签名、联系人或代表人区域的重复出现交叉核对；个人申请的姓名单元格无可读值时，若联系人、代表人或签名区域有可确认的同一自然人姓名，可以将其作为 applicant 并保留相应证据和 ambiguity。单位或职业的值只能归入 work_unit，不能归入 applicant；不得把栏目标签、申请人类型、职业、相邻单元格、斜杠或空白模板当成姓名或其他字段值。
8. narrative_segments 完整划分与申请请求及用途有关的叙述，同一物理文字不得重复引用。每段先输出 logical_region，再输出 role：承载具体请求的逻辑区域用 application_statement，其中角色只允许 purpose_in_application_statement、request_lead_in、request；另一独立用途、理由或使用目的区域用 separate_purpose，其中角色只能是 purpose_outside_application_statement。独立用途区域即使以程序性收尾句或对具体请求的代称衔接，也必须整段留在 separate_purpose，不得移入、前置或追加到完整申请陈述。
9. application_statement 区域内的完整背景、理由或用途为 purpose_in_application_statement；仅声明申请程序、依据或引出所求信息的完整文字必须归入 request_lead_in，不得混入 purpose；实质请求为 request。语义边界可以位于 OCR 行中间，但不得沿 OCR 换行或从完整语法成分中间切分理由、目的。完成后逐段复读：purpose 段不得以尚缺宾语、补语或中心语的未完成成分结束，也不得包含只承担申请程序或引出下文功能的尾句；request_lead_in 不得从目的或理由短语中间开始。
10. case_context 从整份材料识别明确给出且在语义上限定申请事项的具体实体，不受实体位于申请陈述、用途或其他物理栏位的限制。name 必须有逐字 fragments，applies_to_items 必须是非空序号数组；仅承担申请人、联系人、收件机关、受理机关或办理部门角色的名称不是案件上下文，除非材料明确表明它本身是所申请信息的对象。
11. classification 只判断收件类型，不判断是否公开、信息是否存在或法条；confidence 必须输出 0-100 的整数，并输出 label、nature 和 reason。
12. 按证据出现顺序输出。"""
    user = {"evidence_lines": lines}
    import json

    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
        },
    ]


def repair_messages(
    lines: list[dict[str, Any]],
    previous_output: dict[str, Any],
    validation_errors: list[str],
) -> list[dict[str, str]]:
    """Ask once for a complete corrected contract after validation fails."""
    base_messages = model_messages(lines)
    repair_rules = """
上一响应未通过确定性证据校验。根据 validation_errors 修复后重新输出完整 JSON 对象，不得只输出补丁或解释。
保留已经正确的内容；所有 fragment 的 line_id 必须存在，quote 必须是该 evidence line 中逐字连续的子串。跨行内容拆成多个 fragment，不得合并、补字或改写证据。"""
    payload = {
        "evidence_lines": lines,
        "previous_output": previous_output,
        "validation_errors": validation_errors,
    }
    return [
        {
            "role": "system",
            "content": base_messages[0]["content"] + repair_rules,
        },
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
    ]


def _normalized_with_map(text: str) -> tuple[str, list[int]]:
    normalized: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        value = unicodedata.normalize("NFKC", char).translate(PUNCTUATION_EQUIVALENTS)
        for output in value:
            if output.isspace():
                continue
            normalized.append(output)
            positions.append(index)
    return "".join(normalized), positions


def _bind_fragment(
    fragment: dict[str, Any], line_by_id: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any] | None, list[str]]:
    line_id = str(fragment.get("line_id") or "")
    quote = str(fragment.get("quote") or "").strip()
    line = line_by_id.get(line_id)
    if line is None:
        return None, ["UNKNOWN_EVIDENCE_LINE"]
    if not quote:
        return None, ["EMPTY_EVIDENCE_QUOTE"]

    source = line["text"]
    exact_start = source.find(quote)
    if exact_start >= 0:
        ambiguous = source.find(quote, exact_start + 1) >= 0
        return (
            {
                "line_id": line_id,
                "document_id": line["document_id"],
                "page": line["page"],
                "start": line["start"] + exact_start,
                "end": line["start"] + exact_start + len(quote),
                "text": source[exact_start : exact_start + len(quote)],
            },
            ["AMBIGUOUS_EVIDENCE_MATCH"] if ambiguous else [],
        )

    normalized_source, source_map = _normalized_with_map(source)
    normalized_quote, _ = _normalized_with_map(quote)
    normalized_start = normalized_source.find(normalized_quote)
    if normalized_quote and normalized_start >= 0:
        ambiguous = normalized_source.find(normalized_quote, normalized_start + 1) >= 0
        source_start = source_map[normalized_start]
        source_end = source_map[normalized_start + len(normalized_quote) - 1] + 1
        issues = ["NORMALIZED_EVIDENCE_MATCH"]
        if ambiguous:
            issues.append("AMBIGUOUS_EVIDENCE_MATCH")
        return (
            {
                "line_id": line_id,
                "document_id": line["document_id"],
                "page": line["page"],
                "start": line["start"] + source_start,
                "end": line["start"] + source_end,
                "text": source[source_start:source_end],
            },
            issues,
        )
    return None, ["EVIDENCE_QUOTE_NOT_FOUND"]


def _horizontal_span(line: dict[str, Any]) -> tuple[float, float] | None:
    box = line.get("box") or []
    xs = [
        float(point[0])
        for point in box
        if isinstance(point, (list, tuple)) and point
    ]
    return (min(xs), max(xs)) if len(xs) >= 2 else None


def _same_reading_column(
    first: dict[str, Any], following: dict[str, Any]
) -> bool:
    first_span = _horizontal_span(first)
    following_span = _horizontal_span(following)
    if first_span is None or following_span is None:
        return True
    overlap = max(
        0.0,
        min(first_span[1], following_span[1])
        - max(first_span[0], following_span[0]),
    )
    smaller_width = min(
        first_span[1] - first_span[0],
        following_span[1] - following_span[0],
    )
    return smaller_width > 0 and overlap / smaller_width >= 0.5


def _bind_fragment_refs(
    fragment: dict[str, Any],
    lines: list[dict[str, Any]],
    line_by_id: dict[str, dict[str, Any]],
    *,
    max_following_lines: int = 6,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Bind one model fragment, recovering exact same-column visual wrapping."""
    ref, issues = _bind_fragment(fragment, line_by_id)
    if ref is not None or issues != ["EVIDENCE_QUOTE_NOT_FOUND"]:
        return ([ref] if ref is not None else []), issues

    line_id = str(fragment.get("line_id") or "")
    quote = str(fragment.get("quote") or "").strip()
    indexes = {
        str(line.get("line_id") or ""): index
        for index, line in enumerate(lines)
    }
    start_index = indexes.get(line_id)
    if start_index is None or not quote:
        return [], issues

    first = lines[start_index]
    window = [first]
    for line in lines[start_index + 1:start_index + 1 + max_following_lines]:
        if (
            line.get("document_id") != first.get("document_id")
            or line.get("page") != first.get("page")
        ):
            break
        if _same_reading_column(first, line):
            window.append(line)
    if len(window) < 2:
        return [], issues

    source = "".join(str(line.get("text") or "") for line in window)
    normalized_source, source_map = _normalized_with_map(source)
    normalized_quote, _ = _normalized_with_map(quote)
    if not normalized_quote:
        return [], issues
    normalized_start = normalized_source.find(normalized_quote)
    if normalized_start < 0:
        return [], issues
    if normalized_source.find(normalized_quote, normalized_start + 1) >= 0:
        return [], issues

    raw_start = source_map[normalized_start]
    raw_end = source_map[normalized_start + len(normalized_quote) - 1] + 1
    first_end = len(str(first.get("text") or ""))
    if not (raw_start < first_end < raw_end):
        return [], issues

    refs = []
    offset = 0
    for line in window:
        text = str(line.get("text") or "")
        line_end = offset + len(text)
        overlap_start = max(raw_start, offset)
        overlap_end = min(raw_end, line_end)
        if overlap_start < overlap_end:
            relative_start = overlap_start - offset
            relative_end = overlap_end - offset
            refs.append(
                {
                    "line_id": str(line.get("line_id") or ""),
                    "document_id": str(line.get("document_id") or ""),
                    "page": int(line.get("page", 1)),
                    "start": int(line.get("start", 0)) + relative_start,
                    "end": int(line.get("start", 0)) + relative_end,
                    "text": text[relative_start:relative_end],
                }
            )
        offset = line_end
    if len(refs) < 2:
        return [], issues
    joined = "".join(str(value.get("text") or "") for value in refs)
    if _normalized_with_map(joined)[0] != normalized_quote:
        return [], issues
    return refs, [] if joined == quote else ["NORMALIZED_EVIDENCE_MATCH"]


def _refs_for_span(
    span: dict[str, Any], lines: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    start = int(span.get("start", -1))
    end = int(span.get("end", -1))
    document_id = str(span.get("document_id") or "D1")
    refs = []
    for line in lines:
        if line["document_id"] != document_id:
            continue
        overlap_start = max(start, line["start"])
        overlap_end = min(end, line["end"])
        if overlap_start >= overlap_end:
            continue
        relative_start = overlap_start - line["start"]
        relative_end = overlap_end - line["start"]
        refs.append(
            {
                "line_id": line["line_id"],
                "document_id": document_id,
                "page": line["page"],
                "start": overlap_start,
                "end": overlap_end,
                "text": line["text"][relative_start:relative_end],
            }
        )
    return refs


def _item_from_refs(
    refs: list[dict[str, Any]],
    *,
    producer: str,
    requested_object: str = "",
    search_tags: list[Any] | None = None,
    issues: list[str] | None = None,
) -> dict[str, Any]:
    unique_refs = []
    seen = set()
    for ref in sorted(refs, key=lambda value: (value["page"], value["start"], value["end"])):
        key = (ref["document_id"], ref["page"], ref["start"], ref["end"])
        if key not in seen:
            seen.add(key)
            unique_refs.append(ref)
    raw_quote = ingest.reflow_visual_lines(
        "\n".join(ref["text"] for ref in unique_refs if ref["text"])
    )
    clean_tags = []
    for value in search_tags or []:
        tag = ingest.reflow_visual_lines(str(value or ""))
        if not tag or any(conclusion in tag for conclusion in LEGAL_CONCLUSIONS):
            continue
        if tag not in clean_tags:
            clean_tags.append(tag)
    issue_list = list(dict.fromkeys(issues or []))
    if producer == "model" and not clean_tags:
        issue_list.append("MODEL_SEARCH_TAGS_MISSING")
    if not unique_refs or not raw_quote:
        assessment = "rejected"
        issue_list.append("MISSING_EVIDENCE")
    elif issue_list:
        assessment = "review"
    else:
        assessment = "reliable"
    return {
        "raw_quote": raw_quote,
        "normalized_request": raw_quote,
        "requested_object": str(requested_object or "").strip(),
        "search_tags": clean_tags[:8],
        "assessment": assessment,
        "evidence_refs": unique_refs,
        "producer": producer,
        "issues": list(dict.fromkeys(issue_list)),
    }


def local_request_items(
    local_structure: dict[str, Any] | None,
    lines: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    items = []
    for group in (local_structure or {}).get("groups") or []:
        for item in group.get("items") or []:
            refs = _refs_for_span(item.get("source_span") or {}, lines)
            intent = item.get("search_intent") or {}
            search_tags = list(
                dict.fromkeys(
                    str(value).strip()
                    for name in (
                        "subjects",
                        "document_numbers",
                        "document_names",
                        "exact_phrases",
                        "agencies",
                        "locations",
                        "time_ranges",
                    )
                    for value in intent.get(name) or []
                    if str(value).strip()
                )
            )
            candidate = _item_from_refs(
                refs,
                producer="deterministic",
                requested_object=item.get("requested_object") or "",
                search_tags=search_tags,
                issues=[str(value) for value in item.get("ambiguity") or []],
            )
            candidate["context_refs"] = [
                str(value) for value in item.get("context_refs") or []
                if str(value)
            ]
            expected = str(item.get("raw_quote") or "")
            actual = str((local_structure or {}).get("form_fields", {}).get("content") or "")
            if expected and expected not in actual:
                candidate["assessment"] = "review"
                candidate["issues"].append("LOCAL_QUOTE_NEEDS_CONFIRMATION")
            items.append(candidate)
    return items


def _local_contexts(
    local_structure: dict[str, Any] | None,
    lines: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    contexts = []
    for entity in ((local_structure or {}).get("case_context") or {}).get("entities") or []:
        source_text = str(entity.get("source_text") or "").strip()
        refs, evidence_issues = _field_evidence(source_text, lines)
        issues = list(
            dict.fromkeys(
                [str(value) for value in entity.get("ambiguity") or []]
                + evidence_issues
            )
        )
        contexts.append(
            {
                "context_id": str(entity.get("context_id") or ""),
                "name": str(entity.get("canonical_name") or "").strip(),
                "kind": str(entity.get("type") or "").strip(),
                "assessment": "reliable" if refs and not issues else "review" if refs else "rejected",
                "evidence_refs": refs,
                "issues": issues or (["MISSING_EVIDENCE"] if not refs else []),
            }
        )
    return contexts


def _overlay_local_semantics(
    local_structure: dict[str, Any],
    semantic_structure: dict[str, Any],
    redaction_mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Copy model semantics onto original, non-redacted deterministic spans."""
    output = json.loads(json.dumps(local_structure, ensure_ascii=False))
    semantic_fields = semantic_structure.get("form_fields") or {}
    if semantic_structure.get("reply_narrative"):
        for name in ("content", "purpose"):
            if name in semantic_fields:
                output.setdefault("form_fields", {})[name] = privacy.restore(
                    str(semantic_fields.get(name) or ""), redaction_mapping or {}
                )
    if semantic_structure.get("narrative_segments"):
        output["narrative_segments"] = [
            {
                **segment,
                "fragments": [
                    {
                        **fragment,
                        "quote": privacy.restore(
                            str(fragment.get("quote") or ""), redaction_mapping or {}
                        ),
                    }
                    for fragment in segment.get("fragments") or []
                    if isinstance(fragment, dict)
                ],
            }
            for segment in semantic_structure.get("narrative_segments") or []
            if isinstance(segment, dict)
        ]
    if semantic_structure.get("reply_narrative"):
        output["reply_narrative"] = {
            name: privacy.restore(str(value or ""), redaction_mapping or {})
            for name, value in semantic_structure["reply_narrative"].items()
        }
    if semantic_structure.get("classification"):
        output["classification"] = dict(semantic_structure["classification"])
    semantic_context = semantic_structure.get("case_context")
    if not isinstance(semantic_context, dict):
        semantic_context = {}
    source_fields = output.get("form_fields") or {}
    entities = []
    for entity in semantic_context.get("entities") or []:
        if not isinstance(entity, dict):
            continue
        source_field = str(entity.get("source_field") or "")
        source_text = str(entity.get("source_text") or "")
        canonical_name = str(entity.get("canonical_name") or "")
        source_value = str(source_fields.get(source_field) or "")
        if (
            source_field in {"content", "purpose"}
            and source_text
            and source_text in source_value
            and canonical_name
            and canonical_name in source_text
        ):
            entities.append(entity)
    entity_ids = {
        str(entity.get("context_id") or "") for entity in entities
    }

    semantic_items = {
        str(item.get("item_id") or ""): item
        for group in semantic_structure.get("groups") or []
        for item in group.get("items") or []
    }
    for group in output.get("groups") or []:
        for item in group.get("items") or []:
            semantic = semantic_items.get(str(item.get("item_id") or ""))
            if semantic is None:
                continue
            for name in (
                "requested_object",
                "requested_form",
                "time_range",
                "agency",
                "location",
                "document_number",
                "search_intent",
                "confidence",
                "ambiguity",
            ):
                item[name] = semantic.get(name)
            item["context_refs"] = [
                str(context_id)
                for context_id in semantic.get("context_refs") or []
                if str(context_id) in entity_ids
            ]
    output["case_context"] = {
        "entities": entities,
        "ambiguity": [
            str(value) for value in semantic_context.get("ambiguity") or []
        ],
    }
    return output


def model_candidates(
    payload: dict[str, Any] | None,
    lines: list[dict[str, Any]],
    redaction_mapping: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    line_by_id = {line["line_id"]: line for line in lines}
    request_items = []
    for raw_item in (payload or {}).get("request_items") or []:
        if not isinstance(raw_item, dict):
            continue
        refs = []
        issues = []
        fragments = raw_item.get("fragments") or []
        if not isinstance(fragments, list):
            fragments = []
        for fragment in fragments:
            if not isinstance(fragment, dict):
                issues.append("INVALID_EVIDENCE_FRAGMENT")
                continue
            restored_fragment = {
                **fragment,
                "quote": privacy.restore(
                    str(fragment.get("quote") or ""), redaction_mapping or {}
                ),
            }
            fragment_refs, fragment_issues = _bind_fragment_refs(
                restored_fragment, lines, line_by_id
            )
            issues.extend(fragment_issues)
            refs.extend(fragment_refs)
        candidate = _item_from_refs(
            refs,
            producer="model",
            requested_object=(
                raw_item.get("requested_object") or ""
                if "<" not in str(raw_item.get("requested_object") or "")
                else ""
            ),
            search_tags=[
                value
                for value in raw_item.get("search_tags") or []
                if "<" not in str(value)
            ],
            issues=issues,
        )
        candidate["context_refs"] = []
        request_items.append(candidate)

    contexts = []
    for raw_context in (payload or {}).get("case_context") or []:
        if not isinstance(raw_context, dict):
            continue
        refs = []
        issues = []
        for fragment in raw_context.get("fragments") or []:
            if not isinstance(fragment, dict):
                issues.append("INVALID_EVIDENCE_FRAGMENT")
                continue
            restored_fragment = {
                **fragment,
                "quote": privacy.restore(
                    str(fragment.get("quote") or ""), redaction_mapping or {}
                ),
            }
            fragment_refs, fragment_issues = _bind_fragment_refs(
                restored_fragment, lines, line_by_id
            )
            issues.extend(fragment_issues)
            refs.extend(fragment_refs)
        source_text = "".join(ref["text"] for ref in refs)
        name = privacy.restore(
            str(raw_context.get("name") or "").strip(), redaction_mapping or {}
        )
        if "<" in name:
            name = ""
        if name and _normalized_with_map(name)[0] not in _normalized_with_map(source_text)[0]:
            issues.append("CONTEXT_NORMALIZATION_UNCONFIRMED")
        applies_to_items = []
        raw_applies = raw_context.get("applies_to_items")
        if not isinstance(raw_applies, list):
            issues.append("CONTEXT_ITEM_LINKS_MISSING")
            raw_applies = []
        for value in raw_applies:
            try:
                item_index = int(value)
            except (TypeError, ValueError):
                issues.append("CONTEXT_ITEM_LINK_INVALID")
                continue
            if not 1 <= item_index <= len(request_items):
                issues.append("CONTEXT_ITEM_LINK_UNKNOWN")
                continue
            if item_index not in applies_to_items:
                applies_to_items.append(item_index)
        if not applies_to_items:
            issues.append("CONTEXT_ITEM_LINKS_EMPTY")
        assessment = "reliable" if refs and not issues else "review" if refs else "rejected"
        context_id = f"CTX{len(contexts) + 1}"
        contexts.append({
            "context_id": context_id,
            "name": name,
            "kind": str(raw_context.get("kind") or "").strip(),
            "applies_to_items": applies_to_items,
            "assessment": assessment,
            "evidence_refs": refs,
            "issues": list(dict.fromkeys(
                issues or ["MISSING_EVIDENCE"] if not refs else issues
            )),
        })
        if name and assessment != "rejected":
            for item_index in applies_to_items:
                item = request_items[item_index - 1]
                item["context_refs"] = list(dict.fromkeys([
                    *(item.get("context_refs") or []),
                    context_id,
                ]))
                item["search_tags"] = list(
                    dict.fromkeys([name, *(item.get("search_tags") or [])])
                )
    return request_items, contexts


_MODEL_FIELD_NAMES = tuple(
    name for name in FIELD_NAMES if name not in {"content", "purpose"}
)


def _model_field_values(
    payload: dict[str, Any] | None,
    lines: list[dict[str, Any]],
    redaction_mapping: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    line_by_id = {line["line_id"]: line for line in lines}
    raw_fields = (payload or {}).get("form_fields")
    if not isinstance(raw_fields, dict):
        return {}, ["MODEL_FIELDS:NOT_OBJECT"]
    values: dict[str, str] = {}
    warnings: list[str] = []
    for name in _MODEL_FIELD_NAMES:
        raw = raw_fields.get(name)
        if not isinstance(raw, dict):
            warnings.append(f"MODEL_FIELD:{name}:MISSING")
            continue
        value = privacy.restore(str(raw.get("value") or "").strip(), redaction_mapping or {})
        value_kind = str(raw.get("value_kind") or "")
        if value_kind == "missing" and not value:
            continue
        if value_kind not in {"literal", "attachment_reference"} or not value:
            warnings.append(f"MODEL_FIELD:{name}:INVALID_VALUE_KIND")
            continue
        refs = []
        field_errors = []
        for fragment in raw.get("fragments") or []:
            if not isinstance(fragment, dict):
                field_errors.append("INVALID_EVIDENCE_FRAGMENT")
                continue
            restored = {
                **fragment,
                "quote": privacy.restore(
                    str(fragment.get("quote") or ""), redaction_mapping or {}
                ),
            }
            fragment_refs, fragment_errors = _bind_fragment_refs(
                restored, lines, line_by_id
            )
            field_errors.extend(fragment_errors)
            refs.extend(fragment_refs)
        evidence = "".join(str(ref.get("text") or "") for ref in refs)
        value_supported = (
            name == "applicant_type" and value in {"个人", "单位"}
        ) or (
            name != "applicant_type"
            and bool(refs)
            and _normalized_with_map(value)[0] in _normalized_with_map(evidence)[0]
        )
        if not value_supported:
            field_errors.append("VALUE_NOT_LITERAL_IN_EVIDENCE")
        if field_errors:
            warnings.extend(
                f"MODEL_FIELD:{name}:{error}" for error in field_errors
            )
            continue
        values[name] = value
    return values, list(dict.fromkeys(warnings))


def _unified_model_semantics(
    payload: dict[str, Any] | None,
    lines: list[dict[str, Any]],
    redaction_mapping: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Validate model semantics against OCR evidence and project reply text."""
    line_by_id = {line["line_id"]: line for line in lines}
    errors: list[str] = []
    segments = []
    values: list[tuple[int, str, str]] = []
    seen: set[tuple[str, int, int]] = set()
    previous_ref: dict[str, Any] | None = None
    for segment_index, raw in enumerate((payload or {}).get("narrative_segments") or [], 1):
        if not isinstance(raw, dict):
            errors.append(f"NARRATIVE:{segment_index}:INVALID_SEGMENT")
            continue
        role = str(raw.get("role") or "")
        logical_region = str(raw.get("logical_region") or "")
        if logical_region not in {"application_statement", "separate_purpose"}:
            errors.append(f"NARRATIVE:{segment_index}:INVALID_LOGICAL_REGION")
        if role not in {
            "purpose_in_application_statement",
            "request_lead_in",
            "request",
            "purpose_outside_application_statement",
        }:
            errors.append(f"NARRATIVE:{segment_index}:INVALID_ROLE")
            continue
        if (
            logical_region == "separate_purpose"
            and role != "purpose_outside_application_statement"
        ) or (
            logical_region == "application_statement"
            and role == "purpose_outside_application_statement"
        ):
            errors.append(f"NARRATIVE:{segment_index}:REGION_ROLE_CONFLICT")
        refs = []
        for fragment_index, fragment in enumerate(raw.get("fragments") or [], 1):
            if not isinstance(fragment, dict):
                errors.append(
                    f"NARRATIVE:{segment_index}:{fragment_index}:INVALID_FRAGMENT"
                )
                continue
            restored = {
                **fragment,
                "quote": privacy.restore(
                    str(fragment.get("quote") or ""), redaction_mapping or {}
                ),
            }
            if previous_ref is not None:
                restored["quote"] = intake_structure._reconcile_cross_line_quote(
                    lines,
                    previous_line_id=str(previous_ref["line_id"]),
                    previous_quote=str(previous_ref["text"]),
                    line_id=str(restored.get("line_id") or ""),
                    quote=str(restored.get("quote") or ""),
                )
            fragment_refs, fragment_errors = _bind_fragment_refs(
                restored, lines, line_by_id
            )
            errors.extend(
                f"NARRATIVE:{segment_index}:{fragment_index}:{error}"
                for error in fragment_errors
            )
            for ref in fragment_refs:
                key = (ref["line_id"], int(ref["start"]), int(ref["end"]))
                if key in seen:
                    errors.append(
                        f"NARRATIVE:{segment_index}:{fragment_index}:DUPLICATE_FRAGMENT"
                    )
                else:
                    seen.add(key)
                    refs.append(ref)
                    previous_ref = ref
        if not refs:
            errors.append(f"NARRATIVE:{segment_index}:MISSING_EVIDENCE")
            continue
        text = "".join(str(ref.get("text") or "") for ref in refs)
        values.append((min(int(ref["start"]) for ref in refs), role, text))
        try:
            confidence = max(0.0, min(1.0, float(raw.get("confidence") or 0)))
        except (TypeError, ValueError):
            confidence = 0.0
            errors.append(f"NARRATIVE:{segment_index}:INVALID_CONFIDENCE")
        segments.append({
            "logical_region": logical_region,
            "role": role,
            "fragments": [
                {"line_id": ref["line_id"], "quote": ref["text"]} for ref in refs
            ],
            "confidence": confidence,
            "ambiguity": [str(value) for value in raw.get("ambiguity") or []],
        })

    values.sort(key=lambda value: value[0])

    def joined(roles: set[str], separator: str = "") -> str:
        return separator.join(
            text for _, role, text in values if role in roles and text
        ).strip()

    application_parts = []
    previous_role = ""
    for _, role, text in values:
        if role not in {
            "purpose_in_application_statement", "request_lead_in", "request"
        } or not text:
            continue
        if previous_role == role == "request" and application_parts:
            application_parts.append("\n")
        application_parts.append(text)
        previous_role = role

    narrative = {
        "application_statement": "".join(application_parts).strip(),
        "purpose": joined({
            "purpose_in_application_statement", "purpose_outside_application_statement"
        }, "\n"),
        "supplemental_purpose": joined(
            {"purpose_outside_application_statement"}, "\n"
        ),
        "request_content": joined({"request"}, "\n"),
    }
    if not narrative["application_statement"]:
        errors.append("NARRATIVE:NO_APPLICATION_STATEMENT")
    if not narrative["request_content"]:
        errors.append("NARRATIVE:NO_REQUEST")

    classification: dict[str, Any] = {}
    try:
        checked_classification = intake_structure.IntakeClassification.model_validate(
            (payload or {}).get("classification")
        )
    except (TypeError, ValueError):
        errors.append("CLASSIFICATION:INVALID_SCHEMA")
    else:
        class_errors = intake_structure._classification_errors(checked_classification)
        errors.extend(class_errors)
        if not class_errors:
            classification = checked_classification.model_dump(mode="json")
    return narrative, classification, list(dict.fromkeys(errors))


def _project_missing_request_narrative(
    payload: dict[str, Any] | None,
    lines: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Project model request items into the model's redundant narrative view."""
    if not isinstance(payload, dict):
        return payload
    segments = [
        segment
        for segment in payload.get("narrative_segments") or []
        if isinstance(segment, dict)
    ]
    if any(str(segment.get("role") or "") == "request" for segment in segments):
        return payload

    request_items = [
        item
        for item in payload.get("request_items") or []
        if isinstance(item, dict)
    ]
    request_items = [
        item
        for item in request_items
        if any(isinstance(value, dict) for value in item.get("fragments") or [])
    ]
    if not request_items:
        return payload

    projected_segments = []
    for item in request_items:
        try:
            confidence = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        projected_segments.append(
            {
                "logical_region": "application_statement",
                "role": "request",
                "fragments": [
                    dict(fragment)
                    for fragment in item.get("fragments") or []
                    if isinstance(fragment, dict)
                ],
                "confidence": max(0.0, min(1.0, confidence)),
                "ambiguity": list(
                    dict.fromkeys(
                        str(value) for value in item.get("ambiguity") or []
                    )
                ),
            }
        )

    line_indexes = {
        str(line.get("line_id") or ""): index for index, line in enumerate(lines)
    }

    def first_line_index(segment: dict[str, Any]) -> int:
        indexes = [
            line_indexes.get(str(fragment.get("line_id") or ""), len(lines))
            for fragment in segment.get("fragments") or []
            if isinstance(fragment, dict)
        ]
        return min(indexes, default=len(lines))

    output = json.loads(json.dumps(payload, ensure_ascii=False))
    output_segments = [
        segment
        for segment in output.get("narrative_segments") or []
        if isinstance(segment, dict)
    ]
    for projected in projected_segments:
        insert_at = next(
            (
                index
                for index, segment in enumerate(output_segments)
                if first_line_index(segment) > first_line_index(projected)
            ),
            len(output_segments),
        )
        output_segments.insert(insert_at, projected)
    output["narrative_segments"] = output_segments
    return output


def _field_line_sequence(
    value: str, lines: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    target, _ = _normalized_with_map(value)
    if not target:
        return [], []
    matches = []
    normalized_lines = [(_normalized_with_map(line["text"])[0], line) for line in lines]
    for start_index, (first_text, first_line) in enumerate(normalized_lines):
        if not first_text or not target.startswith(first_text):
            continue
        selected = [first_line]
        consumed = len(first_text)
        skipped = 0
        previous = first_line
        for line_text, line in normalized_lines[start_index + 1 :]:
            if consumed == len(target):
                break
            if not line_text or not target[consumed:].startswith(line_text):
                skipped += 1
                if skipped > 3:
                    break
                continue
            if line["document_id"] != previous["document_id"] or line["page"] != previous["page"]:
                break
            previous_bounds = _box_bounds(previous)
            current_bounds = _box_bounds(line)
            if previous_bounds is not None and current_bounds is not None:
                max_height = max(
                    previous_bounds[3] - previous_bounds[1],
                    current_bounds[3] - current_bounds[1],
                )
                if (
                    abs(current_bounds[0] - previous_bounds[0]) > max(40, max_height * 3)
                    or current_bounds[1] - previous_bounds[3] > max_height * 3
                ):
                    break
            selected.append(line)
            previous = line
            consumed += len(line_text)
            skipped = 0
        if consumed == len(target):
            matches.append(selected)
    if not matches:
        return [], []
    refs = [
        {
            "line_id": line["line_id"],
            "document_id": line["document_id"],
            "page": line["page"],
            "start": line["start"],
            "end": line["end"],
            "text": line["text"],
        }
        for line in matches[0]
    ]
    return refs, ["AMBIGUOUS_FIELD_EVIDENCE"] if len(matches) > 1 else []


def _field_evidence(value: str, lines: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    if not value:
        return [], []
    parts = [part.strip() for part in value.splitlines() if part.strip()] or [value]
    refs = []
    issues = []
    for part in parts:
        matches = []
        for line in lines:
            start = line["text"].find(part)
            if start < 0:
                continue
            matches.append(
                {
                    "line_id": line["line_id"],
                    "document_id": line["document_id"],
                    "page": line["page"],
                    "start": line["start"] + start,
                    "end": line["start"] + start + len(part),
                    "text": part,
                }
            )
        if not matches:
            issues.append("FIELD_EVIDENCE_NOT_LOCATED")
        else:
            refs.extend(matches)
            if len(matches) > 1:
                issues.append("AMBIGUOUS_FIELD_EVIDENCE")
    if refs or len(parts) > 1:
        return refs, list(dict.fromkeys(issues))
    sequence_refs, sequence_issues = _field_line_sequence(value, lines)
    if sequence_refs:
        return sequence_refs, sequence_issues
    return [], ["FIELD_EVIDENCE_NOT_LOCATED"]


def _field_candidate_score(value: Any, lines: list[dict[str, Any]]) -> tuple[int, int, int]:
    text = str(value or "").strip()
    refs, issues = _field_evidence(text, lines)
    covered = sum(len(str(ref.get("text") or "")) for ref in refs)
    complete = int(bool(text) and bool(refs) and "FIELD_EVIDENCE_NOT_LOCATED" not in issues)
    compact_length = len(re.sub(r"\s+", "", text))
    return complete, covered, compact_length


def _prefer_evidenced_field(
    current: Any, candidate: Any, lines: list[dict[str, Any]]
) -> str:
    current_text = str(current or "").strip()
    candidate_text = str(candidate or "").strip()
    candidate_score = _field_candidate_score(candidate_text, lines)
    if candidate_score[0] and candidate_score > _field_candidate_score(current_text, lines):
        return candidate_text
    return current_text


def _strictly_extends_evidenced_field(
    candidate: Any, baseline: Any, lines: list[dict[str, Any]]
) -> bool:
    candidate_text = str(candidate or "").strip()
    baseline_text = str(baseline or "").strip()
    candidate_compact = re.sub(r"\s+", "", candidate_text)
    baseline_compact = re.sub(r"\s+", "", baseline_text)
    return (
        bool(baseline_compact)
        and baseline_compact in candidate_compact
        and candidate_compact != baseline_compact
        and _field_candidate_score(candidate_text, lines)
        > _field_candidate_score(baseline_text, lines)
    )


def _deduplicate_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    fingerprints = set()
    for item in items:
        fingerprint = tuple(
            (ref["document_id"], ref["page"], ref["start"], ref["end"])
            for ref in item["evidence_refs"]
        )
        if fingerprint and fingerprint in fingerprints:
            continue
        if fingerprint:
            fingerprints.add(fingerprint)
        output.append(item)
    return output


def _split_numbered_model_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a model-bundled list while retaining exact per-segment evidence."""
    if item.get("producer") != "model" or item.get("assessment") == "rejected":
        return [item]
    refs = list(item.get("evidence_refs") or [])
    if not refs:
        return [item]

    virtual_parts: list[str] = []
    virtual_ranges: list[tuple[int, int, dict[str, Any]]] = []
    cursor = 0
    for ref in refs:
        if virtual_parts:
            virtual_parts.append("\n")
            cursor += 1
        value = str(ref.get("text") or "")
        start = cursor
        virtual_parts.append(value)
        cursor += len(value)
        virtual_ranges.append((start, cursor, ref))
    virtual_text = "".join(virtual_parts)
    markers = list(_EMBEDDED_NUMBERED_MARKER.finditer(virtual_text))
    ordinals = [int(marker.group("label")) for marker in markers]
    if len(markers) < 2 or ordinals != list(range(1, len(markers) + 1)):
        return [item]

    output = []
    for index, marker in enumerate(markers):
        segment_start = marker.end()
        segment_end = (
            markers[index + 1].start()
            if index + 1 < len(markers)
            else len(virtual_text)
        )
        while segment_start < segment_end and virtual_text[segment_start].isspace():
            segment_start += 1
        while segment_end > segment_start and virtual_text[segment_end - 1].isspace():
            segment_end -= 1
        segment_refs = []
        for ref_start, ref_end, ref in virtual_ranges:
            overlap_start = max(segment_start, ref_start)
            overlap_end = min(segment_end, ref_end)
            if overlap_start >= overlap_end:
                continue
            relative_start = overlap_start - ref_start
            relative_end = overlap_end - ref_start
            segment_refs.append(
                {
                    **ref,
                    "start": int(ref.get("start", 0)) + relative_start,
                    "end": int(ref.get("start", 0)) + relative_end,
                    "text": str(ref.get("text") or "")[
                        relative_start:relative_end
                    ],
                }
            )
        candidate = _item_from_refs(
            segment_refs,
            producer="model",
            issues=["MODEL_ITEM_SPLIT_BY_EXPLICIT_NUMBERING"],
        )
        candidate["context_refs"] = list(item.get("context_refs") or [])
        if candidate.get("assessment") != "rejected":
            output.append(candidate)
    return output or [item]


def assemble_draft(
    *,
    fields: dict[str, Any],
    field_status: dict[str, str],
    lines: list[dict[str, Any]],
    local_structure: dict[str, Any] | None,
    model_payload: dict[str, Any] | None,
    form_region_fields: dict[str, str] | None = None,
    model_issue: str = "",
    redaction_mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Merge local and model candidates without allowing either to erase evidence."""
    fields = dict(fields)
    local_form_fields = (
        dict(local_structure.get("form_fields") or {})
        if isinstance(local_structure, dict)
        else {}
    )
    for name, value in (form_region_fields or {}).items():
        local_form_fields[name] = _prefer_evidenced_field(
            local_form_fields.get(name), value, lines
        )
    effective_model_payload = _project_missing_request_narrative(
        model_payload, lines
    )
    model_fields, model_field_warnings = _model_field_values(
        effective_model_payload, lines, redaction_mapping
    ) if model_payload is not None else ({}, [])
    fields.update(model_fields)
    local_items = (
        [] if model_payload is not None else local_request_items(local_structure, lines)
    )
    local_contexts = (
        [] if model_payload is not None else _local_contexts(local_structure, lines)
    )
    semantic_items, contexts = model_candidates(
        effective_model_payload, lines, redaction_mapping
    )
    reply_narrative, classification, unified_errors = _unified_model_semantics(
        effective_model_payload, lines, redaction_mapping
    ) if model_payload is not None else ({}, {}, [])
    local_content = "".join(
        line.strip()
        for line in str(local_form_fields.get("content") or "").splitlines()
    ).strip()
    local_purpose = "".join(
        line.strip()
        for line in str(local_form_fields.get("purpose") or "").splitlines()
    ).strip()
    if local_content:
        reply_narrative["application_statement"] = local_content
    if local_purpose:
        reply_narrative["supplemental_purpose"] = local_purpose
        reply_narrative["purpose"] = local_purpose
    if model_payload is not None and reply_narrative.get("request_content"):
        request_text = _normalized_with_map(reply_narrative["request_content"])[0]
        item_text = _normalized_with_map(
            "".join(
                str(item.get("raw_quote") or "")
                for item in semantic_items
                if item.get("assessment") != "rejected"
            )
        )[0]
        if request_text != item_text:
            unified_errors.append("REQUEST_ITEMS_DO_NOT_COVER_REQUEST_CONTENT")
            unified_errors = list(dict.fromkeys(unified_errors))
    if local_content:
        fields["content"] = local_content
    elif reply_narrative.get("request_content"):
        fields["content"] = reply_narrative["request_content"]
    if local_purpose:
        fields["purpose"] = local_purpose
    elif "purpose" in reply_narrative:
        fields["purpose"] = reply_narrative["purpose"]
    semantic_items = [
        split_item
        for item in semantic_items
        for split_item in _split_numbered_model_item(item)
    ]
    contexts = local_contexts + contexts
    items = _deduplicate_items(local_items + semantic_items)

    field_slots = {}
    for name in FIELD_NAMES:
        value = str(fields.get(name) or "").strip()
        refs, issues = _field_evidence(value, lines)
        if value and refs and field_status.get(name) == "reliable" and not issues:
            assessment = "reliable"
        elif value:
            assessment = "review"
        else:
            assessment = "missing"
        field_slots[name] = {
            "value": value,
            "assessment": assessment,
            "evidence_refs": refs,
            "issues": issues,
        }

    usable_items = [item for item in items if item["assessment"] != "rejected"]
    if not field_slots["content"]["value"] and usable_items:
        content_value = "；".join(item["raw_quote"] for item in usable_items)
        content_refs = [ref for item in usable_items for ref in item["evidence_refs"]]
        field_slots["content"] = {
            "value": content_value,
            "assessment": "review",
            "evidence_refs": content_refs,
            "issues": ["CONTENT_ASSEMBLED_FROM_GROUNDED_ITEMS"],
        }

    review_targets = []
    for name, field in field_slots.items():
        if field["assessment"] == "review":
            review_targets.append({"kind": "field", "id": name, "issues": field["issues"]})
    for index, item in enumerate(items, 1):
        if item["assessment"] != "reliable":
            review_targets.append(
                {"kind": "request_item", "id": str(index), "issues": item["issues"]}
            )
    for index, context in enumerate(contexts, 1):
        if context["assessment"] != "reliable":
            review_targets.append(
                {"kind": "case_context", "id": str(index), "issues": context["issues"]}
            )
    if model_issue:
        review_targets.append(
            {"kind": "semantic_enrichment", "id": "model", "issues": [model_issue]}
        )
    if unified_errors:
        review_targets.append({
            "kind": "unified_semantics",
            "id": "model",
            "issues": unified_errors,
        })
    if model_field_warnings:
        review_targets.append({
            "kind": "model_fields",
            "id": "model",
            "issues": model_field_warnings,
        })

    return {
        "schema_version": "prototype-grounded-draft-v1",
        "fields": field_slots,
        "request_items": items,
        "case_context": contexts,
        "reply_narrative": reply_narrative,
        "classification": classification,
        "unified_errors": unified_errors,
        "model_field_warnings": model_field_warnings,
        "review": {
            "status": "NEEDS_REVIEW" if review_targets else "READY",
            "targets": review_targets,
        },
    }


def public_summary(draft: dict[str, Any]) -> dict[str, Any]:
    """Return diagnostics without OCR text, field values, or semantic names."""
    fields = draft.get("fields") or {}
    items = draft.get("request_items") or []
    contexts = draft.get("case_context") or []
    return {
        "draft_status": (draft.get("review") or {}).get("status"),
        "fields": {
            "present": sum(bool(slot.get("value")) for slot in fields.values()),
            "grounded": sum(bool(slot.get("evidence_refs")) for slot in fields.values()),
            "states": {
                state: sum(slot.get("assessment") == state for slot in fields.values())
                for state in ("reliable", "review", "missing")
            },
        },
        "request_items": {
            "count": len(items),
            "grounded": sum(bool(item.get("evidence_refs")) for item in items),
            "states": {
                state: sum(item.get("assessment") == state for item in items)
                for state in ("reliable", "review", "rejected")
            },
            "items": [
                {
                    "index": index,
                    "assessment": item.get("assessment"),
                    "raw_chars": len(str(item.get("raw_quote") or "")),
                    "evidence_refs": len(item.get("evidence_refs") or []),
                    "search_tags": len(item.get("search_tags") or []),
                    "issues": item.get("issues") or [],
                    "producer": item.get("producer"),
                }
                for index, item in enumerate(items, 1)
            ],
        },
        "case_context": {
            "count": len(contexts),
            "states": {
                state: sum(context.get("assessment") == state for context in contexts)
                for state in ("reliable", "review", "rejected")
            },
        },
        "review_issue_codes": sorted(
            {
                issue
                for target in (draft.get("review") or {}).get("targets") or []
                for issue in target.get("issues") or []
            }
        ),
    }


@dataclass(frozen=True)
class Proposal:
    run_id: str
    status: str
    structure: dict[str, Any] | None
    draft: dict[str, Any]
    errors: tuple[str, ...]
    model: str
    call_count: int

    def as_dict(self) -> dict[str, Any]:
        fields = self.draft.get("fields") or {}
        return {
            "run_id": self.run_id,
            "status": self.status,
            "structure": self.structure,
            "form_fields": {
                name: str((fields.get(name) or {}).get("value") or "")
                for name in FIELD_NAMES
            },
            "field_status": {
                name: str((fields.get(name) or {}).get("status") or "missing")
                for name in FIELD_NAMES
            },
            "errors": list(self.errors),
            "prompt_version": PROMPT_VERSION,
            "model": self.model,
            "call_count": self.call_count,
            "draft": self.draft,
        }


def _canonical_draft(
    candidate: dict[str, Any],
    structure: dict[str, Any] | None,
) -> dict[str, Any]:
    fields = {}
    for name in FIELD_NAMES:
        slot = (candidate.get("fields") or {}).get(name) or {}
        status = str(slot.get("assessment") or "missing")
        value = str(slot.get("value") or "")
        if status not in ("reliable", "review", "missing"):
            status = "review" if value else "missing"
        fields[name] = {
            "value": value,
            "raw_value": value,
            "status": status,
            "confidence": {"reliable": 0.98, "review": 0.6, "missing": 0}[status],
            "method": "grounded-ocr",
            "sources": list(slot.get("evidence_refs") or []),
        }

    request_items = []
    for item in candidate.get("request_items") or []:
        if item.get("assessment") == "rejected" or not str(
            item.get("raw_quote") or ""
        ).strip():
            continue
        refs = list(item.get("evidence_refs") or [])
        source = dict(refs[0]) if refs else {}
        source["fragments"] = refs
        source["producer"] = str(item.get("producer") or "")
        request_items.append(
            {
                "id": f"draft-item-{len(request_items) + 1}",
                "group_id": "",
                "source_label": f"申请事项{len(request_items) + 1}",
                "raw_quote": str(item.get("raw_quote") or "").strip(),
                "normalized_request": str(
                    item.get("normalized_request") or item.get("raw_quote") or ""
                ).strip(),
                "search_tags": list(item.get("search_tags") or [])[:8],
                "context_refs": list(item.get("context_refs") or []),
                "confidence": 0.98 if item.get("assessment") == "reliable" else 0.6,
                "issues": list(item.get("issues") or []),
                "source": source,
            }
        )

    entities = []
    context_ambiguity = []
    for index, context in enumerate(candidate.get("case_context") or [], 1):
        if context.get("assessment") == "rejected" or not str(
            context.get("name") or ""
        ).strip():
            continue
        refs = list(context.get("evidence_refs") or [])
        issues = list(context.get("issues") or [])
        context_id = str(context.get("context_id") or f"CTX{index}")
        entities.append(
            {
                "context_id": context_id,
                "type": str(context.get("kind") or "subject"),
                "canonical_name": str(context.get("name") or "").strip(),
                "aliases": [],
                "source_field": "ocr_evidence",
                "source_text": "\n".join(
                    str(ref.get("text") or "") for ref in refs
                ),
                "confidence": (
                    0.95 if context.get("assessment") == "reliable" else 0.6
                ),
                "ambiguity": issues,
                "evidence_refs": refs,
            }
        )
        context_ambiguity.extend(f"{context_id}:{issue}" for issue in issues)

    context_payload = {
        "entities": entities,
        "ambiguity": list(dict.fromkeys(context_ambiguity)),
    }
    request_structure = (
        json.loads(json.dumps(structure, ensure_ascii=False))
        if isinstance(structure, dict)
        else None
    )
    if request_structure is not None:
        request_structure["case_context"] = {
            "entities": [
                {
                    field: entity[field]
                    for field in intake_structure.ContextEntity.model_fields
                }
                for entity in entities
            ],
            "ambiguity": context_payload["ambiguity"],
        }
        structure_items = [
            item
            for group in request_structure.get("groups") or []
            for item in group.get("items") or []
        ]
        if len(structure_items) == len(request_items):
            for target, source in zip(structure_items, request_items):
                target["context_refs"] = list(source.get("context_refs") or [])

    page_numbers = sorted(
        {
            int(ref.get("page", 1))
            for item in request_items
            for ref in (item.get("source") or {}).get("fragments") or []
        }
    ) or [1]
    documents = list((structure or {}).get("documents") or []) or [
        {
            "document_id": "D1",
            "role": "APPLICATION",
            "page_numbers": page_numbers,
            "confidence": 1.0,
            "ambiguity": [],
        }
    ]
    missing = [
        name for name in ("applicant", "content")
        if not str(fields[name]["value"]).strip()
    ]
    review = candidate.get("review") or {}
    warning_codes = list(
        dict.fromkeys(
            str(issue)
            for target in review.get("targets") or []
            for issue in target.get("issues") or []
            if str(issue)
        )
    )
    structure_narrative = dict((structure or {}).get("reply_narrative") or {})
    reply_narrative = (
        structure_narrative
        if structure_narrative.get("application_statement")
        else dict(candidate.get("reply_narrative") or {})
    )
    structure_classification = dict((structure or {}).get("classification") or {})
    raw_classification = (
        structure_classification
        if structure_classification.get("label")
        else dict(candidate.get("classification") or {})
    )
    if not reply_narrative.get("application_statement"):
        warning_codes.append("NARRATIVE_PROJECTION_MISSING")
    if not raw_classification.get("label"):
        warning_codes.append("CLASSIFICATION_MISSING")
    warning_codes = list(dict.fromkeys(warning_codes))
    ready = review.get("status") == "READY" and not missing
    draft = application_draft.ApplicationDraft.model_validate(
        {
            "fields": fields,
            "request_items": request_items,
            "request_structure": request_structure,
            "documents": documents,
            "case_context": context_payload,
            "reply_narrative": reply_narrative,
            "classification": (
                intake_structure.classification_result(raw_classification)
                if raw_classification else {}
            ),
            "review": {
                "status": "READY" if ready and not warning_codes else "NEEDS_REVIEW",
                "missing_fields": missing,
                "warnings": warning_codes,
            },
        }
    )
    return draft.model_dump(mode="json")


def _persist_run(
    conn,
    *,
    run_id: str,
    input_hash: str,
    model: str,
    reasoning_effort: str,
    status: str,
    structure: dict[str, Any] | None,
    candidate: dict[str, Any],
    model_payload: dict[str, Any] | None,
    errors: list[str],
    case_id: str | None,
) -> None:
    response = {
        "structure": structure,
        "summary": public_summary(candidate),
        "model_payload": model_payload,
    }
    def write() -> None:
        conn.execute(
            """INSERT INTO structure_runs(
                 id,case_id,input_hash,prompt_version,model,reasoning_effort,status,
                 response_json,validation_errors_json
               ) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (
                run_id,
                case_id,
                input_hash,
                PROMPT_VERSION,
                model,
                reasoning_effort,
                status,
                json.dumps(response, ensure_ascii=False, separators=(",", ":")),
                json.dumps(errors, ensure_ascii=False, separators=(",", ":")),
            ),
        )

    db.write_with_retry(conn, write)


def propose(
    layout: dict[str, Any],
    supplied_fields: dict[str, Any] | None = None,
    *,
    conn=None,
    case_id: str | None = None,
) -> Proposal:
    """Produce one editable draft; semantic failure never erases OCR candidates."""
    text = str((layout or {}).get("text") or "")
    if not text.strip():
        raise ValueError("OCR 文本不能为空")

    form_region_fields = _layout_field_candidates(layout)
    fields = extract_field_candidates(layout, supplied_fields)
    field_status = ingest.field_status(fields)
    lines = evidence_lines(layout)

    local = intake_structure._local_proposal(layout)
    local_errors: list[str] = []
    if local is not None:
        local, local_errors = intake_structure.validate(local, layout)
    if local is not None:
        local_fields = local.get("form_fields") or {}
        if _strictly_extends_evidenced_field(
            fields.get("content"), local_fields.get("content"), lines
        ):
            local = None
        else:
            for name, value in local_fields.items():
                if name in FIELD_NAMES and str(value or "").strip():
                    fields[name] = _prefer_evidenced_field(
                        fields.get(name), value, lines
                    )

    field_status = ingest.field_status(fields)
    reliable_identity_fields = {
        name: value
        for name, value in fields.items()
        if field_status.get(name) == "reliable"
    }
    redaction = privacy.redact(text, reliable_identity_fields)
    safe_layout = intake_structure._safe_layout(layout, redaction)
    safe_lines = model_evidence_lines(lines, safe_layout)
    safe_payload = json.dumps(safe_lines, ensure_ascii=False, separators=(",", ":"))
    input_hash = hashlib.sha256(safe_payload.encode("utf-8")).hexdigest()
    model_state = llm.status()
    model = str(model_state.get("model") or "")
    reasoning_effort = (
        os.getenv("INTAKE_GROUNDED_REASONING_EFFORT", "medium").strip() or "medium"
    )
    per_call_timeout = max(
        0.1, float(os.getenv("INTAKE_GROUNDED_MODEL_TIMEOUT", "180"))
    )
    total_timeout = max(
        0.1, float(os.getenv("INTAKE_GROUNDED_TOTAL_TIMEOUT", "180"))
    )
    deadline = time.monotonic() + total_timeout
    model_payload = None
    model_issue = ""
    call_count = 0

    def call_model(messages: list[dict[str, str]]) -> dict[str, Any]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("grounded intake model budget exhausted")
        return llm.chat(
            messages,
            temperature=0,
            max_tokens=None,
            response_format=None,
            timeout=min(per_call_timeout, remaining),
            retries=0,
            reasoning_effort=reasoning_effort,
        )

    cached_payload = None
    if conn is not None:
        cached = conn.execute(
            """SELECT response_json FROM structure_runs
               WHERE input_hash=? AND prompt_version=? AND model=?
                 AND status='VALID'
               ORDER BY created_at DESC,id DESC LIMIT 1""",
            (input_hash, PROMPT_VERSION, model),
        ).fetchone()
        if cached:
            try:
                cached_response = json.loads(cached["response_json"] or "{}")
                cached_payload = cached_response.get("model_payload")
            except (AttributeError, json.JSONDecodeError):
                cached_payload = None
    if isinstance(cached_payload, dict):
        model_payload = cached_payload
    elif not safe_lines:
        model_issue = "REDACTED_LINE_ALIGNMENT_FAILED"
    else:
        call_count = 1
        try:
            response = call_model(model_messages(safe_lines))
        except Exception as exc:
            model_issue = f"MODEL_ERROR:{type(exc).__name__}"
        else:
            if not response.get("live"):
                model_issue = str(response.get("error") or "MODEL_UNAVAILABLE")
            else:
                model_payload = llm.parse_json_object(
                    str(response.get("text") or "")
                )
                if not isinstance(model_payload, dict):
                    model_payload = None
                    model_issue = "MODEL_JSON_NOT_FOUND"

    candidate = assemble_draft(
        fields=fields,
        field_status=field_status,
        lines=lines,
        local_structure=local,
        form_region_fields=form_region_fields,
        model_payload=model_payload,
        model_issue=model_issue,
        redaction_mapping=redaction.mapping,
    )
    validation_errors = list(candidate.get("unified_errors") or [])
    if model_payload is not None and validation_errors and call_count == 1:
        call_count = 2
        repair_issue = ""
        try:
            repair_response = call_model(
                repair_messages(safe_lines, model_payload, validation_errors)
            )
        except Exception as exc:
            repair_issue = f"MODEL_REPAIR_ERROR:{type(exc).__name__}"
        else:
            if not repair_response.get("live"):
                repair_issue = str(
                    repair_response.get("error") or "MODEL_REPAIR_UNAVAILABLE"
                )
            else:
                repaired_payload = llm.parse_json_object(
                    str(repair_response.get("text") or "")
                )
                if isinstance(repaired_payload, dict):
                    model_payload = repaired_payload
                    model_issue = ""
                else:
                    repair_issue = "MODEL_REPAIR_JSON_NOT_FOUND"
        if repair_issue:
            model_issue = repair_issue
        candidate = assemble_draft(
            fields=fields,
            field_status=field_status,
            lines=lines,
            local_structure=local,
            form_region_fields=form_region_fields,
            model_payload=model_payload,
            model_issue=model_issue,
            redaction_mapping=redaction.mapping,
        )
    accepted_model_items = [
        item for item in candidate.get("request_items") or []
        if item.get("producer") == "model"
        and item.get("assessment") != "rejected"
    ]
    errors = list(
        dict.fromkeys(
            (local_errors if model_payload is None else [])
            + list(candidate.get("unified_errors") or [])
            + ([model_issue] if model_issue else [])
        )
    )
    if (
        accepted_model_items
        and (candidate.get("reply_narrative") or {}).get("application_statement")
        and (candidate.get("classification") or {}).get("label")
        and not candidate.get("unified_errors")
    ):
        status = "VALID"
    elif accepted_model_items:
        status = "INVALID"
    elif model_issue:
        status = "MODEL_ERROR"
    else:
        status = "INVALID"

    draft = _canonical_draft(candidate, local)
    projected_structure = draft.get("request_structure")
    run_id = str(uuid.uuid4())
    if conn is not None:
        _persist_run(
            conn,
            run_id=run_id,
            input_hash=input_hash,
            model=model,
            reasoning_effort=reasoning_effort,
            status=status,
            structure=projected_structure,
            candidate=candidate,
            model_payload=model_payload,
            errors=errors,
            case_id=case_id,
        )
    return Proposal(
        run_id=run_id,
        status=status,
        structure=projected_structure,
        draft=draft,
        errors=tuple(errors),
        model=model,
        call_count=call_count,
    )
