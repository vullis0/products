"""One-call, redacted intake structure proposal and deterministic validation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from . import case_context, db, ingest, llm, privacy, request_items


STRUCTURE_PROMPT_VERSION = "structure-v18-unified"

SYSTEM_PROMPT = """你是政府信息公开申请材料结构化助手。

任务：根据本地 OCR 文字和版面证据，一次完成申请业务字段提取、文档角色识别、申请父子项拆分、案件上下文识别和检索意图提取。
你接收的是 OCR 文本 JSON，不依赖图片输入或视觉能力。ITEM_CANDIDATES 只提供已经由版面算法证明的事项边界，不包含可信的业务语义。
本阶段不判断是否受理、是否公开、信息是否存在，也不选择法律条款。

申请业务字段规则：
1. 完整提取 form_fields 中的申请人类型、姓名或单位名称、工作单位、证件、联系方式、地址、申请内容、用途、获取方式、答复方式和申请日期。
2. content 只填写申请人实质请求获取的政府信息，排除“所需信息的内容描述”等表格栏名、身份信息、用途和模板说明。
3. purpose 只填写申请人陈述的用途、理由或使用目的，不得把申请内容重复为用途。
4. 忠实保留原文，不润色、不补猜；原文没有相应信息时输出空字符串。
5. OCR 输入中的 <NAME_1>、<IDCARD_1>、<PHONE_1>、<EMAIL_1>、<ADDRESS_1> 等脱敏占位符必须作为字段值原样输出，不得尝试还原或猜测个人信息。
6. 从 purpose 和 content 中识别项目、案件、地块、文件或事项等案件上下文实体，不得依赖“因、关于、涉及”等固定触发词。canonical_name 和 source_text 必须逐字来自 source_field 对应原文。
7. raw_quote 和 normalized_request 都必须保留同一份申请事项原文，不得把项目名拼接或替换进诉求；通过 context_refs 引用上下文实体，并把实体名加入 search_intent.subjects。无法唯一指向时不填 context_refs，并标记 ambiguity。
8. aliases 只填写申请内容中实际出现且指向该实体的代称；没有则输出空数组。
9. 当输入包含 FORM_FIELD_CANDIDATE 和 ITEM_CANDIDATES 时，form_fields 只输出需要纠正或补充的字段，候选全部正确时输出空对象；items 必须逐一使用 ITEM_CANDIDATES 中的 item_id，只补充 JSON_SCHEMA 要求的语义字段，不重复原文和坐标。
10. search_tags 优先为每项生成 3-8 个有原文依据的互补短检索词，但一个精确标签已经完整表达信息对象时不得拆词凑数；至少一个标签必须逐字保留该项原文中完整的核心信息对象或证明事项，OCR 视觉换行处应连续还原，不得让概括词替代全部原文短语；项目实体通过 context_refs 关联，无需在每项重复输出项目名称。
11. narrative_segments 使用逐行 line_id 和逐字 quote，把申请相关叙述完整划分为 purpose_in_application_statement、request_lead_in、request、purpose_outside_application_statement。逻辑填写区域归属优先于修辞衔接；完整申请陈述保留前三类，用途汇总两类 purpose，答复函只在完整陈述外补充 outside。
12. classification 只判断依申请公开件、咨询、信访投诉举报三类，输出 label、0-100 的 confidence、nature 和 reason。不得据此判断公开结论或法条。

文档角色只允许：
APPLICATION、SUPPLEMENT、INTERNAL_PROCESS、ASSIST_REQUEST、ASSIST_REPLY、
THIRD_PARTY_REPLY、FINAL_REPLY、ATTACHMENT、UNKNOWN。

材料角色规则：
1. 综合标题、收件人、发件机关、正文目的、签章和页码连续性判断。
2. 文件名和目录名只能作为弱提示。
3. 跨页属于同一文书时使用相同 document_id。
4. 无法确认时输出 UNKNOWN 和 ambiguity，不得猜测。
5. 只有 APPLICATION 和确认属于申请人提交的 SUPPLEMENT 可以产生申请事项。

事项拆分规则：
1. 保留申请人的原始编号、顺序和原文为父项。
2. 显式编号是父项边界的重要证据，但不是唯一依据。
3. 无编号整段中存在多个独立信息对象时，也要识别。
4. 父项内部包含多个可能得到不同处理结果的材料时，拆成最小可答复子项。
5. 固定名称、固定组成或不可分割信息对象的内部枚举，不得机械拆分。
6. 不得把用途、理由、权利说明、身份信息、模板文字、附件编号、年份或文号本身当成申请事项。
7. 不得新增、删除或改变申请人的实质诉求。
8. 每个父项和子项必须引用页码及字符区间，并保留 raw_text/raw_quote。
9. 无法确定边界时保留原文并标记 ambiguity，交由工作人员确认。

检索意图规则：
1. 每个子项独立生成精确短语、文件名、主题、机关、地域、时间、文号、同义词、排除词和查询变体；在原文有依据时生成 3-8 个互补检索标签，避免只重复一个长句。
2. 标签只用于检索，不得包含是否公开、是否存在、不予公开等法律结论。
3. 不能从申请原文支持的字段留空，不得补猜。

输出必须符合给定 JSON Schema。只输出 JSON。"""

SEMANTIC_OVERLAY_PROMPT = """你是政府信息公开申请材料结构化助手。
根据脱敏 OCR 行、确定性字段候选和事项边界，一次完成字段纠正、文档角色、案件上下文、上下文引用、检索标签、申请叙事划分和收件三分类。
form_fields 只输出相对 FORM_FIELD_CANDIDATE 需要纠正或补充的字段，候选全部正确时输出空对象。不得改写申请事项原文。
案件上下文实体的 canonical_name 和 source_text 必须逐字来自对应字段；只要 content 或 purpose 出现可限定申请事项的具体项目、案件、地块、文件、事项或主体，就必须输出该实体，不能省略 case_context。项目等代称只通过 context_refs 关联。
每项输出 1-8 个有原文依据的精确检索标签，一个标签已完整表达信息对象时不得拆词凑数。至少一个标签必须逐字保留该项原文中完整的核心信息对象或证明事项，OCR 视觉换行处应连续还原，不得让概括词替代全部原文短语。上下文实体名无需放入 search_tags，系统会根据 context_refs 投影。
适用于某项的共享上下文必须写入该项 context_refs；适用于全部事项时逐项引用。即使没有适用上下文，也必须显式输出空数组，不能省略字段。
叙事划分必须使用 narrative_segments，片段 quote 必须逐字来自对应 line_id 的单行 OCR 文本，跨行使用多个 fragment，下一行不得重复上一行末尾已经引用的字符，同一物理文字不得重复引用。role 只允许：
1. purpose_in_application_statement：写在承载具体请求的同一逻辑填写区域内的背景、理由或使用目的；
2. request_lead_in：同一区域内仅用于提出申请或引出请求的程序性文字；
3. request：实质请求获取的信息对象；
4. purpose_outside_application_statement：写在另一独立逻辑区域的背景、理由或使用目的。
逻辑填写区域归属优先于“上述、如下、为此”等修辞衔接。完整申请陈述由前三类按原始顺序组成；用途由两类 purpose 组成；答复函在完整申请陈述外只补充 purpose_outside_application_statement。不得因背景具有用途含义就从申请陈述中删除。
classification 只判断收件类型，label 只允许依申请公开件、咨询、信访投诉举报，并输出 0-100 的 confidence、nature 和 reason。不得判断是否公开、信息是否存在或适用法条。
顶层只能包含 form_fields、case_context、items、narrative_segments、classification；不得输出 documents、groups、unassigned_spans 或 self_check。
items 必须完整覆盖 ITEM_CANDIDATES 的 item_id，不得增删。不得判断是否公开、信息是否存在或适用法律。
输出必须直接符合 JSON_SCHEMA，不得添加 fixed_output、repairs 等包装字段。只输出 JSON。"""

_ROLES = (
    "APPLICATION", "SUPPLEMENT", "INTERNAL_PROCESS", "ASSIST_REQUEST",
    "ASSIST_REPLY", "THIRD_PARTY_REPLY", "FINAL_REPLY", "ATTACHMENT", "UNKNOWN",
)
_LEGAL_CONCLUSIONS = ("不予公开", "信息不存在", "已主动公开", "可以公开", "予以公开")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceSpan(_StrictModel):
    document_id: str
    page: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    reason: str = ""


class DocumentRole(_StrictModel):
    document_id: str
    role: str
    page_numbers: list[int]
    confidence: float = Field(ge=0, le=1)
    ambiguity: list[str]


class SearchIntent(_StrictModel):
    exact_phrases: list[str]
    document_names: list[str]
    subjects: list[str]
    agencies: list[str]
    locations: list[str]
    time_ranges: list[str]
    document_numbers: list[str]
    synonyms: list[str]
    negative_terms: list[str]
    query_variants: list[str]


class ChildItem(_StrictModel):
    item_id: str
    source_span: SourceSpan
    raw_quote: str
    normalized_request: str
    requested_object: str
    requested_form: str
    time_range: str
    agency: str
    location: str
    document_number: str
    search_intent: SearchIntent
    split_reason: str
    confidence: float = Field(ge=0, le=1)
    ambiguity: list[str]
    context_refs: list[str] = Field(default_factory=list)


class RequestGroup(_StrictModel):
    group_id: str
    source_label: str
    source_span: SourceSpan
    raw_text: str
    items: list[ChildItem]


class SelfCheck(_StrictModel):
    coverage_complete: bool
    possible_missing_spans: list[Any]
    possible_duplicate_spans: list[Any]
    possible_over_split_items: list[Any]


class FormFields(_StrictModel):
    applicant_type: str = ""
    applicant: str = ""
    work_unit: str = ""
    id_type: str = ""
    idcard: str = ""
    phone: str = ""
    email: str = ""
    postcode: str = ""
    address: str = ""
    content: str = ""
    purpose: str = ""
    get_way: str = ""
    reply_way: str = ""
    apply_date: str = ""


class ContextEntity(_StrictModel):
    context_id: str
    type: str
    canonical_name: str
    aliases: list[str]
    source_field: str
    source_text: str
    confidence: float = Field(ge=0, le=1)
    ambiguity: list[str]


class CaseContext(_StrictModel):
    entities: list[ContextEntity]
    ambiguity: list[str]


NarrativeRole = Literal[
    "purpose_in_application_statement",
    "request_lead_in",
    "request",
    "purpose_outside_application_statement",
]
IntakeLabel = Literal["依申请公开件", "咨询", "信访投诉举报"]


class NarrativeFragment(_StrictModel):
    line_id: str
    quote: str


class NarrativeSegment(_StrictModel):
    role: NarrativeRole
    fragments: list[NarrativeFragment] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    ambiguity: list[str]


class ReplyNarrative(_StrictModel):
    application_statement: str = ""
    purpose: str = ""
    supplemental_purpose: str = ""
    request_content: str = ""


class IntakeClassification(_StrictModel):
    label: IntakeLabel
    confidence: int = Field(ge=0, le=100)
    nature: str
    reason: str

    @field_validator("confidence", mode="before")
    @classmethod
    def normalize_confidence_scale(cls, value: Any) -> int:
        numeric = float(value)
        if 0 < numeric <= 1:
            numeric *= 100
        return round(numeric)


class StructureOutput(_StrictModel):
    form_fields: FormFields
    case_context: CaseContext = Field(
        default_factory=lambda: CaseContext(entities=[], ambiguity=[])
    )
    documents: list[DocumentRole]
    groups: list[RequestGroup]
    unassigned_spans: list[SourceSpan]
    self_check: SelfCheck
    narrative_segments: list[NarrativeSegment] = Field(default_factory=list)
    reply_narrative: ReplyNarrative = Field(default_factory=ReplyNarrative)
    classification: IntakeClassification | None = None
    repairs: list[Any] = Field(default_factory=list)


class SemanticItem(_StrictModel):
    item_id: str
    search_tags: list[str] = Field(min_length=1, max_length=8)
    confidence: float = Field(ge=0, le=1)
    ambiguity: list[str]
    context_refs: list[str]

    @field_validator("search_tags")
    @classmethod
    def _nonempty_unique_tags(cls, values: list[str]) -> list[str]:
        tags = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
        if not tags:
            raise ValueError("at least one non-empty search tag is required")
        return tags


class SemanticOverlay(_StrictModel):
    form_fields: FormFields
    case_context: CaseContext
    items: list[SemanticItem]
    narrative_segments: list[NarrativeSegment] = Field(min_length=1)
    classification: IntakeClassification


@dataclass(frozen=True)
class ProposalResult:
    run_id: str
    status: str
    data: dict[str, Any] | None
    errors: tuple[str, ...]
    prompt_version: str
    model: str
    call_count: int

    def as_dict(self) -> dict[str, Any]:
        form_fields = FormFields.model_validate(
            (self.data or {}).get("form_fields") or {}
        ).model_dump(mode="json")
        structure_reliable = self.status == "VALID"
        for group in (self.data or {}).get("groups") or []:
            for item in group.get("items") or []:
                if item.get("ambiguity") or float(item.get("confidence", 0)) < 0.8:
                    structure_reliable = False
        content_status = "missing"
        if form_fields.get("content"):
            content_status = "reliable" if structure_reliable else "review"
        return {
            "run_id": self.run_id,
            "status": self.status,
            "structure": self.data,
            "form_fields": form_fields,
            "field_status": {
                "content": content_status,
                "purpose": "review" if form_fields.get("purpose") else "missing",
            },
            "errors": list(self.errors),
            "prompt_version": self.prompt_version,
            "model": self.model,
            "call_count": self.call_count,
        }


def _safe_layout(layout: dict[str, Any], redaction: privacy.RedactionResult) -> dict:
    safe_pages = []
    for page in layout.get("pages") or []:
        page_start = redaction.to_redacted_offset(int(page.get("start", 0)))
        page_end = redaction.to_redacted_offset(
            int(page.get("end", len(layout.get("text") or ""))), end=True
        )
        safe_lines = []
        for line in page.get("lines") or []:
            start = redaction.to_redacted_offset(int(line.get("start", 0)))
            end = redaction.to_redacted_offset(int(line.get("end", 0)), end=True)
            safe_line = {
                "text": redaction.text[start:end],
                "box": line.get("box") or [],
                "start": start,
                "end": end,
            }
            if "score" in line:
                safe_line["score"] = line["score"]
            safe_lines.append(safe_line)
        safe_pages.append(
            {
                "page_no": int(page.get("page_no", len(safe_pages) + 1)),
                "text": redaction.text[page_start:page_end],
                "start": page_start,
                "end": page_end,
                "lines": safe_lines,
            }
        )
    if not safe_pages and redaction.text:
        safe_pages = [
            {
                "page_no": 1,
                "text": redaction.text,
                "start": 0,
                "end": len(redaction.text),
                "lines": [],
            }
        ]
    return {"text": redaction.text, "pages": safe_pages}


def _span_errors(
    span: SourceSpan,
    text: str,
    documents: dict[str, DocumentRole],
    page_ranges: dict[int, tuple[int, int]],
    label: str,
) -> list[str]:
    errors = []
    if span.document_id not in documents:
        errors.append(f"{label}: UNKNOWN_DOCUMENT:{span.document_id}")
    elif span.page not in documents[span.document_id].page_numbers:
        errors.append(f"{label}: PAGE_NOT_IN_DOCUMENT:{span.page}")
    if span.start >= span.end or span.end > len(text):
        errors.append(f"{label}: INVALID_SPAN:{span.start}-{span.end}")
    page_range = page_ranges.get(span.page)
    if page_range and not (
        page_range[0] <= span.start < page_range[1]
        and page_range[0] < span.end <= page_range[1]
    ):
        errors.append(f"{label}: SPAN_OUTSIDE_PAGE:{span.page}")
    return errors


def _overlap_errors(intervals: list[tuple[int, int, str]], label: str) -> list[str]:
    errors = []
    ordered = sorted(intervals)
    for previous, current in zip(ordered, ordered[1:]):
        if current[0] < previous[1]:
            errors.append(f"{label}: OVERLAP:{previous[2]}:{current[2]}")
    return errors


def _coverage_errors(text: str, intervals: list[tuple[int, int, str]]) -> list[str]:
    ordered = sorted((start, end) for start, end, _ in intervals)
    merged: list[list[int]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    missing = []
    cursor = 0
    for start, end in merged:
        if any(not char.isspace() for char in text[cursor:start]):
            missing.append((cursor, start))
        cursor = max(cursor, end)
    if any(not char.isspace() for char in text[cursor:]):
        missing.append((cursor, len(text)))
    return [f"UNCOVERED_SPAN:{start}-{end}" for start, end in missing]


def _evidence_lines(safe_layout: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose stable IDs for model evidence without inferring document semantics."""
    lines = []
    for page_index, page in enumerate(safe_layout.get("pages") or [], 1):
        page_no = int(page.get("page_no", page_index))
        page_lines = page.get("lines") or []
        if not page_lines and str(page.get("text") or ""):
            page_lines = [{
                "text": str(page.get("text") or ""),
                "box": [],
                "start": int(page.get("start", 0)),
                "end": int(page.get("end", 0)),
            }]
        for line_no, line in enumerate(page_lines, 1):
            lines.append({
                "line_id": f"D1:P{page_no}:L{line_no:03d}",
                "page_no": page_no,
                "text": str(line.get("text") or ""),
                "box": line.get("box") or [],
            })
    return lines


def _reconcile_cross_line_quote(
    evidence_lines: list[dict[str, Any]],
    *,
    previous_line_id: str,
    previous_quote: str,
    line_id: str,
    quote: str,
) -> str:
    """Trim only a model-repeated prefix already bound to the previous OCR line."""
    positions = {
        str(line["line_id"]): index for index, line in enumerate(evidence_lines)
    }
    current_index = positions.get(line_id)
    previous_index = positions.get(previous_line_id)
    if (
        current_index is None
        or previous_index is None
        or current_index != previous_index + 1
        or not previous_quote
        or len(quote) < 2
    ):
        return quote
    source = str(evidence_lines[current_index].get("text") or "")
    if quote in source:
        return quote
    max_overlap = min(len(previous_quote), len(quote) - 1)
    for overlap in range(max_overlap, 0, -1):
        remainder = quote[overlap:]
        if (
            previous_quote.endswith(quote[:overlap])
            and remainder
            and source.count(remainder) == 1
        ):
            return remainder
    return quote


def _project_narrative(
    segments: list[NarrativeSegment], safe_layout: dict[str, Any]
) -> tuple[dict[str, str] | None, list[str]]:
    evidence_lines = _evidence_lines(safe_layout)
    line_text = {
        str(line["line_id"]): str(line["text"])
        for line in evidence_lines
    }
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    values: list[tuple[str, str]] = []
    previous_line_id = ""
    previous_quote = ""
    for segment_index, segment in enumerate(segments, 1):
        text_parts = []
        for fragment_index, fragment in enumerate(segment.fragments, 1):
            source = line_text.get(fragment.line_id)
            label = f"NARRATIVE:{segment_index}:{fragment_index}"
            if source is None:
                errors.append(f"{label}:UNKNOWN_LINE:{fragment.line_id}")
                continue
            fragment.quote = _reconcile_cross_line_quote(
                evidence_lines,
                previous_line_id=previous_line_id,
                previous_quote=previous_quote,
                line_id=fragment.line_id,
                quote=fragment.quote,
            )
            if not fragment.quote or fragment.quote not in source:
                errors.append(f"{label}:QUOTE_NOT_FOUND")
                continue
            key = (fragment.line_id, fragment.quote)
            if key in seen:
                errors.append(f"{label}:DUPLICATE_FRAGMENT")
                continue
            seen.add(key)
            text_parts.append(fragment.quote)
            previous_line_id = fragment.line_id
            previous_quote = fragment.quote
        values.append((segment.role, "".join(text_parts)))
    if errors:
        return None, errors

    def joined(roles: set[str], separator: str = "") -> str:
        return separator.join(
            text for role, text in values if role in roles and text
        ).strip()

    application_parts = []
    previous_role = ""
    for role, text in values:
        if role not in {
            "purpose_in_application_statement", "request_lead_in", "request"
        } or not text:
            continue
        if previous_role == role == "request" and application_parts:
            application_parts.append("\n")
        application_parts.append(text)
        previous_role = role

    projection = {
        "application_statement": "".join(application_parts).strip(),
        "purpose": joined({
            "purpose_in_application_statement", "purpose_outside_application_statement"
        }, "\n"),
        "supplemental_purpose": joined(
            {"purpose_outside_application_statement"}, "\n"
        ),
        "request_content": joined({"request"}, "\n"),
    }
    if not projection["request_content"]:
        errors.append("NARRATIVE:NO_REQUEST")
    if not projection["application_statement"]:
        errors.append("NARRATIVE:NO_APPLICATION_STATEMENT")
    return (projection, []) if not errors else (None, errors)


def _classification_errors(classification: IntakeClassification | None) -> list[str]:
    if classification is None:
        return ["CLASSIFICATION:MISSING"]
    return []


def classification_result(value: dict[str, Any] | IntakeClassification) -> dict[str, Any]:
    classification = (
        value if isinstance(value, IntakeClassification)
        else IntakeClassification.model_validate(value)
    )
    labels = ["依申请公开件", "咨询", "信访投诉举报"]
    confidence = classification.confidence
    remainder = 100 - confidence
    other_probs = [remainder // 2, remainder - remainder // 2]
    probabilities = {}
    other_index = 0
    for label in labels:
        if label == classification.label:
            probabilities[label] = confidence
        else:
            probabilities[label] = other_probs[other_index]
            other_index += 1
    return {
        "topLabel": classification.label,
        "confidence": confidence,
        "items": [
            {"label": label, "prob": probabilities[label]} for label in labels
        ],
        "nature": classification.nature,
        "reason": classification.reason,
        "method": "llm-unified",
    }


def validate(
    data: Any,
    safe_layout: dict[str, Any],
    *,
    require_unified_semantics: bool = False,
) -> tuple[dict | None, list[str]]:
    try:
        output = StructureOutput.model_validate(data)
    except ValidationError as exc:
        return None, [f"SCHEMA:{error['loc']}:{error['msg']}" for error in exc.errors()]

    text = safe_layout.get("text") or ""
    errors: list[str] = []
    if not text.strip():
        errors.append("EMPTY_INPUT")
    if require_unified_semantics:
        if not output.narrative_segments:
            errors.append("NARRATIVE:MISSING")
        errors.extend(_classification_errors(output.classification))
        projected, narrative_errors = _project_narrative(
            output.narrative_segments, safe_layout
        )
        errors.extend(narrative_errors)
        if projected is not None:
            output.reply_narrative = ReplyNarrative.model_validate(projected)
            output.form_fields.content = projected["request_content"]
            output.form_fields.purpose = projected["purpose"]
    documents = {document.document_id: document for document in output.documents}
    if len(documents) != len(output.documents):
        errors.append("DUPLICATE_DOCUMENT_ID")
    for document in output.documents:
        if document.role not in _ROLES:
            errors.append(f"INVALID_ROLE:{document.role}")
        if not document.page_numbers or len(set(document.page_numbers)) != len(
            document.page_numbers
        ):
            errors.append(f"INVALID_DOCUMENT_PAGES:{document.document_id}")
    page_ranges = {
        int(page["page_no"]): (int(page["start"]), int(page["end"]))
        for page in safe_layout.get("pages") or []
    }
    entity_ids = [entity.context_id for entity in output.case_context.entities]
    if len(set(entity_ids)) != len(entity_ids):
        errors.append("DUPLICATE_CONTEXT_ID")
    source_fields = {
        "content": output.form_fields.content,
        "purpose": output.form_fields.purpose,
    }
    for entity in output.case_context.entities:
        source_value = source_fields.get(entity.source_field)
        if source_value is None:
            errors.append(
                f"INVALID_CONTEXT_SOURCE_FIELD:{entity.context_id}:{entity.source_field}"
            )
            continue
        if not entity.source_text or entity.source_text not in source_value:
            errors.append(f"CONTEXT_SOURCE_MISMATCH:{entity.context_id}")
        elif entity.canonical_name not in entity.source_text:
            errors.append(f"CONTEXT_NAME_NOT_IN_SOURCE:{entity.context_id}")

    if not output.groups:
        errors.append("NO_GROUPS")
    group_ids = [group.group_id for group in output.groups]
    if len(set(group_ids)) != len(group_ids):
        errors.append("DUPLICATE_GROUP_ID")
    item_ids: list[str] = []
    group_intervals = []
    item_intervals = []
    coverage_intervals = []
    for group in output.groups:
        errors.extend(
            _span_errors(
                group.source_span, text, documents, page_ranges, f"GROUP:{group.group_id}"
            )
        )
        group_intervals.append(
            (group.source_span.start, group.source_span.end, group.group_id)
        )
        coverage_intervals.append(
            (group.source_span.start, group.source_span.end, group.group_id)
        )
        if group.source_span.end <= len(text) and group.raw_text != text[
            group.source_span.start : group.source_span.end
        ]:
            errors.append(f"GROUP_RAW_MISMATCH:{group.group_id}")
        document = documents.get(group.source_span.document_id)
        if document and document.role not in ("APPLICATION", "SUPPLEMENT"):
            errors.append(f"GROUP_FROM_NON_APPLICANT_DOCUMENT:{group.group_id}")
        if not group.items:
            errors.append(f"GROUP_WITHOUT_ITEMS:{group.group_id}")
        for item in group.items:
            item_ids.append(item.item_id)
            errors.extend(
                _span_errors(
                    item.source_span, text, documents, page_ranges, f"ITEM:{item.item_id}"
                )
            )
            item_intervals.append(
                (item.source_span.start, item.source_span.end, item.item_id)
            )
            if (
                item.source_span.document_id != group.source_span.document_id
                or item.source_span.start < group.source_span.start
                or item.source_span.end > group.source_span.end
            ):
                errors.append(f"ITEM_OUTSIDE_GROUP:{item.item_id}")
            if item.source_span.end <= len(text) and item.raw_quote != text[
                item.source_span.start : item.source_span.end
            ]:
                errors.append(f"ITEM_RAW_MISMATCH:{item.item_id}")
            if not item.raw_quote.strip() or not item.normalized_request.strip():
                errors.append(f"EMPTY_ITEM:{item.item_id}")
            for context_id in item.context_refs:
                if context_id not in entity_ids:
                    errors.append(
                        f"UNKNOWN_CONTEXT_REF:{item.item_id}:{context_id}"
                    )
            intent_values = [
                value
                for field in SearchIntent.model_fields
                for value in getattr(item.search_intent, field)
            ]
            if any(
                conclusion in value
                for value in intent_values
                for conclusion in _LEGAL_CONCLUSIONS
            ):
                errors.append(f"LEGAL_CONCLUSION_IN_SEARCH_INTENT:{item.item_id}")
    if len(set(item_ids)) != len(item_ids):
        errors.append("DUPLICATE_ITEM_ID")
    errors.extend(_overlap_errors(group_intervals, "GROUP"))
    errors.extend(_overlap_errors(item_intervals, "ITEM"))
    for index, span in enumerate(output.unassigned_spans):
        errors.extend(
            _span_errors(span, text, documents, page_ranges, f"UNASSIGNED:{index}")
        )
        coverage_intervals.append((span.start, span.end, f"UNASSIGNED:{index}"))
    errors.extend(_coverage_errors(text, coverage_intervals))
    if not output.self_check.coverage_complete:
        errors.append("SELF_CHECK_INCOMPLETE")
    return (output.model_dump(mode="json"), []) if not errors else (None, errors)


_LOCAL_MARKER = re.compile(
    r"(?:(?<=^)|(?<=[；;\n]))[ \t]*"
    r"(?P<label>(?:[0-9]{1,2}|[一二三四五六七八九十]{1,2})[、.．]"
    r"|[0-9]{1,2}(?=[\u4e00-\u9fff]))[ \t]*"
)
_LOCAL_FIELD_BOUNDARY = re.compile(
    r"(?m)^[ \t]*(?:所需信息的[ \t]*)?"
    r"(?:用途描述|用途|获取信息的方式|指定提供方式|获取方式|答复方式)[：:]?"
)
_LOCAL_FORM_LABELS = (
    "身份证", "证件号码", "联系电话", "电子邮箱", "邮政编码", "营业执照信息",
    "通信地址", "申请人信息", "申请人代理人签名", "申请时间", "申请日期",
)
_CN_ORDINALS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _marker_ordinal(label: str) -> int | None:
    value = label.rstrip("、.．")
    if value.isdigit():
        return int(value)
    if value in _CN_ORDINALS:
        return _CN_ORDINALS[value]
    if len(value) == 2 and value[0] == "十" and value[1] in _CN_ORDINALS:
        return 10 + _CN_ORDINALS[value[1]]
    return None


def _contains_form_noise(value: str) -> bool:
    return any(label in value for label in _LOCAL_FORM_LABELS)


_CONTENT_LABELS = ("内容描述", "申请内容", "所需信息内容")
_PURPOSE_LABELS = ("用途描述", "获取信息的用途", "申请用途", "使用用途")
_NEXT_SECTION_LABELS = (
    "获取信息的方式", "所需信息的指定提供方式", "指定提供方式", "答复方式",
)
_SECTION_NOISE = {
    "所需信息", "所需信息的", "内容描述", "用途描述", "申请内容",
    "所需信息情况", "获取信息的用途", "获取信息的方式", "指定提供方式", "答复方式",
}


def _rect(line: dict[str, Any]) -> tuple[float, float, float, float] | None:
    box = line.get("box") or []
    if len(box) < 2:
        return None
    try:
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
    except (TypeError, ValueError, IndexError):
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _compact_label(value: str) -> str:
    return re.sub(r"[\s：:]", "", value or "").strip()


def _boxed_lines(layout: dict[str, Any]) -> list[dict[str, Any]]:
    lines = []
    for page in layout.get("pages") or []:
        for raw in page.get("lines") or []:
            rect = _rect(raw)
            if rect is None:
                continue
            lines.append(
                {
                    **raw,
                    "page": int(page.get("page_no", 1)),
                    "rect": rect,
                    "label": _compact_label(str(raw.get("text") or "")),
                }
            )
    return lines


def _find_section_line(
    lines: list[dict[str, Any]], labels: tuple[str, ...], *, after_y: float = -1
) -> dict[str, Any] | None:
    matches = [
        line for line in lines
        if line["rect"][1] > after_y and line["label"] in labels
    ]
    return min(matches, key=lambda line: (line["rect"][1], line["rect"][0])) if matches else None


def _join_visual_lines(lines: list[dict[str, Any]]) -> str:
    ordered = sorted(lines, key=lambda line: (line["rect"][1], line["rect"][0]))
    return "\n".join(str(line.get("text") or "").strip() for line in ordered).strip()


def _source_span_for_lines(
    lines: list[dict[str, Any]], text: str
) -> tuple[int, int] | None:
    if not lines:
        return None
    starts = {int(line.get("start", -1)) for line in lines}
    start = min(starts)
    end = max(int(line.get("end", -1)) for line in lines)
    if start < 0 or end <= start:
        return None
    selected = {
        (int(line.get("start", -1)), int(line.get("end", -1))) for line in lines
    }
    for match in re.finditer(r"[^\s]+", text[start:end]):
        absolute_start = start + match.start()
        if not any(left <= absolute_start < right for left, right in selected):
            return None
    return start, end


def _layout_form_sections(layout: dict[str, Any]) -> dict[str, Any]:
    """Extract form values by semantic columns and coordinates, independent of OCR order."""
    text = str(layout.get("text") or "")
    lines = _boxed_lines(layout)
    content_label = _find_section_line(lines, _CONTENT_LABELS)
    if content_label is None:
        return {}
    purpose_label = _find_section_line(
        lines, _PURPOSE_LABELS, after_y=content_label["rect"][1]
    )
    if purpose_label is None:
        return {}

    next_section = None
    next_matches = [
        line for line in lines
        if line["rect"][1] > purpose_label["rect"][1]
        and any(line["label"].startswith(label) for label in _NEXT_SECTION_LABELS)
    ]
    if next_matches:
        next_section = min(next_matches, key=lambda line: line["rect"][1])

    purpose_prefixes = [
        line for line in lines
        if line["label"] == "所需信息的"
        and line["rect"][1] <= purpose_label["rect"][1]
        and line["rect"][1] > content_label["rect"][1]
    ]
    purpose_prefix = max(purpose_prefixes, key=lambda line: line["rect"][1]) \
        if purpose_prefixes else purpose_label

    right_heights = sorted(
        line["rect"][3] - line["rect"][1]
        for line in lines
        if line["rect"][0] > purpose_label["rect"][2]
        and line["rect"][1] < (next_section["rect"][1] if next_section else float("inf"))
    )
    median_height = right_heights[len(right_heights) // 2] if right_heights else (
        purpose_label["rect"][3] - purpose_label["rect"][1]
    )
    purpose_top = purpose_prefix["rect"][1] - max(8, median_height * 0.8)
    purpose_bottom = next_section["rect"][1] if next_section else (
        purpose_label["rect"][3] + median_height * 4
    )
    purpose_lines = [
        line for line in lines
        if line["rect"][0] > purpose_label["rect"][2] + 4
        and line["rect"][3] >= purpose_top
        and line["rect"][1] < purpose_bottom
        and line["label"] not in _SECTION_NOISE
        and not any(line["label"].startswith(label) for label in _NEXT_SECTION_LABELS)
    ]
    if not purpose_lines:
        return {}
    purpose_value_top = min(line["rect"][1] for line in purpose_lines)

    apply_labels = [
        line for line in lines
        if line["label"] in ("申请时间", "申请日期")
        and line["rect"][1] < content_label["rect"][1]
    ]
    content_top = max(line["rect"][3] for line in apply_labels) if apply_labels else -1
    content_lines = [
        line for line in lines
        if line["rect"][0] > content_label["rect"][2] + 4
        and (line["rect"][1] + line["rect"][3]) / 2 > content_top
        and line["rect"][1] < purpose_value_top
        and line["label"] not in _SECTION_NOISE
    ]
    content_span = _source_span_for_lines(content_lines, text)
    if not content_span:
        return {}
    content_start, content_end = content_span
    content = text[content_start:content_end].strip()
    if len(content) < 4 or _contains_form_noise(content):
        return {}
    return {
        "content": content,
        "content_start": content_start,
        "content_end": content_end,
        "content_page": int(content_lines[0]["page"]),
        "purpose": _join_visual_lines(purpose_lines),
        "purpose_start": min(int(line.get("start", 0)) for line in purpose_lines),
    }


def _text_form_sections(layout: dict[str, Any]) -> dict[str, Any]:
    """Locate one conservative content candidate when coordinates are inconclusive.

    This is intentionally label-driven rather than template-driven. It accepts a
    value only when the existing field extractor finds it once in the OCR text,
    so unrelated numbered instructions cannot take over as request boundaries.
    """
    text = str(layout.get("text") or "")
    fields = ingest.extract_fields(text)
    content = str(fields.get("content") or "").strip()
    if len(content) < 4 or text.count(content) != 1:
        return {}
    start = text.find(content)
    end = start + len(content)
    return {
        "content": content,
        "content_start": start,
        "content_end": end,
        "content_page": _page_for(layout, start),
        "purpose": str(fields.get("purpose") or "").strip(),
    }


def _single_layout_proposal(
    safe_layout: dict[str, Any], sections: dict[str, Any]
) -> dict[str, Any] | None:
    text = str(safe_layout.get("text") or "")
    quote = str(sections.get("content") or "").strip()
    start = int(sections.get("content_start", -1))
    end = int(sections.get("content_end", -1))
    if not quote or start < 0 or end <= start or text[start:end].strip() != quote:
        return None
    page_numbers = [int(page["page_no"]) for page in safe_layout.get("pages") or []] or [1]
    span = {
        "document_id": "D1",
        "page": int(sections.get("content_page", 1)),
        "start": start,
        "end": end,
    }
    unassigned = []
    if start > 0:
        unassigned.append({**span, "start": 0, "end": start, "reason": "申请内容栏之前的表单字段"})
    if end < len(text):
        unassigned.append({**span, "start": end, "end": len(text), "reason": "用途或其他表单字段"})
    return {
        "form_fields": {
            "content": quote,
            "purpose": str(sections.get("purpose") or "").strip(),
        },
        "case_context": {"entities": [], "ambiguity": []},
        "documents": [{
            "document_id": "D1",
            "role": "APPLICATION",
            "page_numbers": page_numbers,
            "confidence": 0.95,
            "ambiguity": [],
        }],
        "groups": [{
            "group_id": "G1",
            "source_label": "内容描述",
            "source_span": span,
            "raw_text": quote,
            "items": [{
                "item_id": "G1-I1",
                "source_span": span,
                "raw_quote": quote,
                "normalized_request": quote,
                "requested_object": "",
                "requested_form": "",
                "time_range": "",
                "agency": "",
                "location": "",
                "document_number": "",
                "search_intent": {
                    "exact_phrases": [], "document_names": [], "subjects": [],
                    "agencies": [], "locations": [], "time_ranges": [],
                    "document_numbers": [], "synonyms": [], "negative_terms": [],
                    "query_variants": [quote],
                },
                "split_reason": "表单内容栏中的单一申请事项",
                "confidence": 0.95,
                "ambiguity": [],
                "context_refs": [],
            }],
        }],
        "unassigned_spans": unassigned,
        "self_check": {
            "coverage_complete": True,
            "possible_missing_spans": [],
            "possible_duplicate_spans": [],
            "possible_over_split_items": [],
        },
    }


def _interleaved_label_start(
    layout: dict[str, Any], start: int, end: int
) -> int | None:
    offsets = []
    for page in layout.get("pages") or []:
        for line in page.get("lines") or []:
            line_start = int(line.get("start", -1))
            if start < line_start < end and _compact_label(
                str(line.get("text") or "")
            ) in _SECTION_NOISE:
                offsets.append(line_start)
    return min(offsets) if offsets else None


def _purpose_value_start(
    layout: dict[str, Any], after: int, before: int, purpose: str
) -> int | None:
    """Locate a purpose value emitted before its table label in OCR reading order."""
    compact_purpose = re.sub(r"\s+", "", purpose or "")
    if not compact_purpose:
        return None
    for page in layout.get("pages") or []:
        for line in page.get("lines") or []:
            start = int(line.get("start", 0))
            if start < after or start >= before:
                continue
            value = re.sub(r"\s+", "", str(line.get("text") or ""))
            for label in ("所需信息的", "用途描述", "获取信息的用途", "用途"):
                value = value.replace(label, "")
            if len(value) >= 4 and compact_purpose.startswith(value):
                return start
    return None


def _page_for(layout: dict[str, Any], offset: int) -> int:
    for page in layout.get("pages") or []:
        if int(page["start"]) <= offset < int(page["end"]):
            return int(page["page_no"])
    return 1


def _local_proposal(safe_layout: dict[str, Any]) -> dict[str, Any] | None:
    text = safe_layout.get("text") or ""
    sections = _layout_form_sections(safe_layout) or _text_form_sections(safe_layout)
    markers = list(_LOCAL_MARKER.finditer(text))
    if sections:
        content_start = int(sections.get("content_start", -1))
        content_end = int(sections.get("content_end", -1))
        content_markers = [
            marker for marker in markers
            if content_start <= marker.start() < content_end
        ]
        if len(content_markers) < 2:
            return _single_layout_proposal(safe_layout, sections)
        markers = content_markers
    if len(markers) < 2:
        return _single_layout_proposal(safe_layout, sections)
    boundary = _LOCAL_FIELD_BOUNDARY.search(text, markers[0].end())
    section_end = int(sections.get("content_end", len(text))) if sections else len(text)
    content_end = min(boundary.start(), section_end) if boundary else section_end
    markers = [marker for marker in markers if marker.start() < content_end]
    if len(markers) < 2:
        return None
    ordinals = [_marker_ordinal(marker.group("label")) for marker in markers]
    if ordinals != list(range(1, len(markers) + 1)):
        return None
    purpose = str(sections.get("purpose") or "").strip()
    if not purpose:
        purpose = (ingest.extract_fields(text).get("purpose") or "").strip()
    purpose_start = sections.get("purpose_start")
    if not isinstance(purpose_start, int) or not markers[-1].end() < purpose_start < content_end:
        purpose_start = _purpose_value_start(
            safe_layout, markers[-1].end(), content_end, purpose
        )
    if purpose_start is not None:
        content_end = purpose_start
    page_numbers = [int(page["page_no"]) for page in safe_layout.get("pages") or []] or [1]
    groups = []
    for index, marker in enumerate(markers, 1):
        group_start = marker.start()
        group_end = markers[index].start() if index < len(markers) else content_end
        item_start = marker.end()
        while item_start < group_end and text[item_start].isspace():
            item_start += 1
        item_end = group_end
        while item_end > item_start and text[item_end - 1].isspace():
            item_end -= 1
        noise_start = _interleaved_label_start(safe_layout, item_start, item_end)
        if noise_start is not None:
            item_end = noise_start
            while item_end > item_start and text[item_end - 1].isspace():
                item_end -= 1
        if item_start >= item_end:
            return None
        group_id = f"G{index}"
        quote = text[item_start:item_end]
        if len(quote) > 500 or _contains_form_noise(quote):
            return None
        groups.append(
            {
                "group_id": group_id,
                "source_label": marker.group("label"),
                "source_span": {
                    "document_id": "D1",
                    "page": _page_for(safe_layout, group_start),
                    "start": group_start,
                    "end": group_end,
                },
                "raw_text": text[group_start:group_end],
                "items": [
                    {
                        "item_id": f"{group_id}-I1",
                        "source_span": {
                            "document_id": "D1",
                            "page": _page_for(safe_layout, item_start),
                            "start": item_start,
                            "end": item_end,
                        },
                        "raw_quote": quote,
                        "normalized_request": quote,
                        "requested_object": "",
                        "requested_form": "",
                        "time_range": "",
                        "agency": "",
                        "location": "",
                        "document_number": "",
                        "search_intent": {
                            "exact_phrases": [],
                            "document_names": [],
                            "subjects": [],
                            "agencies": [],
                            "locations": [],
                            "time_ranges": [],
                            "document_numbers": [],
                            "synonyms": [],
                            "negative_terms": [],
                            "query_variants": [quote],
                        },
                        "split_reason": "原文显式连续编号",
                        "confidence": 1.0,
                        "ambiguity": [],
                        "context_refs": [],
                    }
                ],
            }
        )
    unassigned = []
    if markers[0].start() > 0:
        unassigned.append(
            {
                "document_id": "D1",
                "page": _page_for(safe_layout, 0),
                "start": 0,
                "end": markers[0].start(),
                "reason": "显式编号前的引导文字",
            }
        )
    if content_end < len(text):
        unassigned.append(
            {
                "document_id": "D1",
                "page": _page_for(safe_layout, content_end),
                "start": content_end,
                "end": len(text),
                "reason": "用途或其他表单字段",
            }
        )
    return {
        "form_fields": {
            "content": "\n".join(
                f"{group['source_label']}{group['items'][0]['raw_quote']}"
                for group in groups if group["items"][0]["raw_quote"].strip()
            ),
            "purpose": purpose,
        },
        "case_context": {"entities": [], "ambiguity": []},
        "documents": [
            {
                "document_id": "D1",
                "role": "APPLICATION",
                "page_numbers": page_numbers,
                "confidence": 1.0,
                "ambiguity": [],
            }
        ],
        "groups": groups,
        "unassigned_spans": unassigned,
        "self_check": {
            "coverage_complete": True,
            "possible_missing_spans": [],
            "possible_duplicate_spans": [],
            "possible_over_split_items": [],
        },
    }


def _persist(
    conn,
    *,
    run_id: str,
    case_id: str | None,
    input_hash: str,
    model: str,
    reasoning_effort: str,
    status: str,
    response: Any,
    errors: list[str],
    repair_of_id: str | None = None,
) -> None:
    def write() -> None:
        conn.execute(
            """INSERT INTO structure_runs(
                 id,case_id,input_hash,prompt_version,model,reasoning_effort,status,
                 response_json,validation_errors_json,repair_of_id
               ) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (
                run_id,
                case_id,
                input_hash,
                STRUCTURE_PROMPT_VERSION,
                model,
                reasoning_effort,
                status,
                json.dumps(response or {}, ensure_ascii=False, separators=(",", ":")),
                json.dumps(errors, ensure_ascii=False, separators=(",", ":")),
                repair_of_id,
            ),
        )

    db.write_with_retry(conn, write)


def _model_call(
    messages: list[dict[str, str]],
    reasoning_effort: str,
    *,
    timeout: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
) -> dict:
    configured_timeout = float(os.getenv("INTAKE_LLM_TIMEOUT", "180"))
    return llm.chat(
        messages,
        temperature=0,
        max_tokens=max_tokens,
        response_format=response_format or {"type": "json_object"},
        timeout=min(configured_timeout, timeout) if timeout is not None else configured_timeout,
        # The caller owns the end-to-end deadline. Retrying a timed-out request
        # here would multiply the configured intake budget.
        retries=0,
        reasoning_effort=reasoning_effort,
    )


def _model_candidate(local: dict[str, Any] | None) -> list[dict[str, str]]:
    """Return only the item IDs and quotes needed for semantic overlay."""
    if not local:
        return []
    return [
        {
            "item_id": str(item.get("item_id") or ""),
            "raw_quote": ingest.reflow_visual_lines(str(item.get("raw_quote") or "")),
        }
        for group in local.get("groups") or []
        for item in group.get("items") or []
    ]


def _model_ocr_input(
    safe_layout: dict[str, Any], local: dict[str, Any] | None
) -> dict[str, Any] | list[dict[str, Any]]:
    """Keep stable evidence IDs and coordinates for semantic role projection."""
    if local is None:
        result = json.loads(json.dumps(safe_layout, ensure_ascii=False))
        for page_index, page in enumerate(result.get("pages") or [], 1):
            page_no = int(page.get("page_no", page_index))
            if not page.get("lines") and str(page.get("text") or ""):
                page["lines"] = [{
                    "text": str(page.get("text") or ""),
                    "box": [],
                    "start": int(page.get("start", 0)),
                    "end": int(page.get("end", 0)),
                }]
            for line_no, line in enumerate(page.get("lines") or [], 1):
                line["line_id"] = f"D1:P{page_no}:L{line_no:03d}"
        return result
    pages: dict[int, list[dict[str, Any]]] = {}
    for line in _evidence_lines(safe_layout):
        pages.setdefault(int(line["page_no"]), []).append({
            "line_id": line["line_id"],
            "text": line["text"],
            "box": line["box"],
        })
    return [
        {"page_no": page_no, "lines": lines}
        for page_no, lines in pages.items()
    ]


def _compact_json_schema(value: Any) -> Any:
    """Remove presentation metadata that does not affect JSON validation."""
    if isinstance(value, dict):
        return {
            key: _compact_json_schema(item)
            for key, item in value.items()
            if key not in {"title", "default"}
        }
    if isinstance(value, list):
        return [_compact_json_schema(item) for item in value]
    return value


def _semantic_tags(item: dict[str, Any]) -> list[str]:
    tags = list(item.get("search_tags") or [])
    intent = item.get("search_intent") or {}
    if isinstance(intent, dict):
        for field in (
            "exact_phrases",
            "document_names",
            "document_numbers",
            "subjects",
            "agencies",
            "locations",
            "time_ranges",
        ):
            tags.extend(intent.get(field) or [])
    if not tags:
        tags.append(item.get("requested_object") or "")
    return list(
        dict.fromkeys(str(value).strip() for value in tags if str(value).strip())
    )[:8]


def _coerce_semantic_overlay(
    parsed: Any, local: dict[str, Any]
) -> dict[str, Any] | None:
    """Normalize model variants into the single semantic-overlay contract."""
    if not isinstance(parsed, dict):
        return None
    raw_fields = parsed.get("form_fields")
    field_patch = {
        name: str(value or "")
        for name, value in (raw_fields.items() if isinstance(raw_fields, dict) else [])
        if name in FormFields.model_fields
    }
    effective_fields = {**(local.get("form_fields") or {}), **field_patch}

    raw_context = parsed.get("case_context")
    raw_entities = (
        raw_context.get("entities") or []
        if isinstance(raw_context, dict)
        else []
    )
    entities = []
    for entity in raw_entities:
        if not isinstance(entity, dict):
            continue
        source_field = str(entity.get("source_field") or "")
        source_text = str(entity.get("source_text") or "")
        canonical_name = str(entity.get("canonical_name") or "")
        source_value = str(effective_fields.get(source_field) or "")
        if (
            source_field not in {"content", "purpose"}
            or not source_text
            or source_text not in source_value
            or not canonical_name
            or canonical_name not in source_text
        ):
            continue
        entities.append(entity)
    entity_ids = {
        str(entity.get("context_id") or "") for entity in entities
    }

    raw_items = parsed.get("items")
    if not isinstance(raw_items, list):
        raw_items = [
            item
            for group in parsed.get("groups") or []
            if isinstance(group, dict)
            for item in group.get("items") or []
            if isinstance(item, dict)
        ]
    items = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "item_id": str(item.get("item_id") or ""),
                "search_tags": _semantic_tags(item),
                "confidence": item.get("confidence", 0.8),
                "ambiguity": [str(value) for value in item.get("ambiguity") or []],
                "context_refs": [
                    str(value)
                    for value in item.get("context_refs") or []
                    if str(value) in entity_ids
                ],
            }
        )
    return {
        "form_fields": field_patch,
        "case_context": {
            "entities": entities,
            "ambiguity": [
                str(value)
                for value in (
                    raw_context.get("ambiguity") or []
                    if isinstance(raw_context, dict)
                    else []
                )
            ],
        },
        "items": items,
        "narrative_segments": parsed.get("narrative_segments") or [],
        "classification": parsed.get("classification"),
    }


def _merge_semantic_overlay(
    parsed: Any, local: dict[str, Any] | None
) -> tuple[dict[str, Any] | None, list[str]]:
    """Project a compact model response onto deterministic evidence spans."""
    if local is None:
        return parsed, []
    parsed = _coerce_semantic_overlay(parsed, local)
    try:
        overlay = SemanticOverlay.model_validate(parsed)
    except ValidationError as exc:
        return None, [
            f"OVERLAY_SCHEMA:{error['loc']}:{error['msg']}"
            for error in exc.errors()
        ]

    data = json.loads(json.dumps(local, ensure_ascii=False))
    field_patch = overlay.form_fields.model_dump(
        mode="json", include=overlay.form_fields.model_fields_set
    )
    data["form_fields"] = {
        **(data.get("form_fields") or {}),
        **field_patch,
    }
    data["case_context"] = overlay.case_context.model_dump(mode="json")
    data["narrative_segments"] = [
        segment.model_dump(mode="json") for segment in overlay.narrative_segments
    ]
    data["classification"] = overlay.classification.model_dump(mode="json")
    local_items = {
        item.get("item_id"): item
        for group in data.get("groups") or []
        for item in group.get("items") or []
    }
    overlay_items = {item.item_id: item for item in overlay.items}
    if set(local_items) != set(overlay_items):
        missing = sorted(set(local_items) - set(overlay_items))
        extra = sorted(set(overlay_items) - set(local_items))
        return None, [
            "OVERLAY_ITEM_IDS:MISSING=" + ",".join(missing)
            + ":EXTRA=" + ",".join(extra)
        ]
    for item_id, target in local_items.items():
        semantic = overlay_items[item_id]
        target["requested_object"] = semantic.search_tags[0]
        target["requested_form"] = ""
        target["time_range"] = ""
        target["agency"] = ""
        target["location"] = ""
        target["document_number"] = ""
        target["confidence"] = semantic.confidence
        target["ambiguity"] = semantic.ambiguity
        target["context_refs"] = semantic.context_refs
        semantic_tags = list(
            dict.fromkeys(
                tag
                for value in semantic.search_tags
                if (tag := ingest.reflow_visual_lines(value))
            )
        )
        target["search_intent"] = {
            "exact_phrases": [tag for tag in semantic_tags if tag][:8],
            "document_names": [],
            "subjects": [],
            "agencies": [],
            "locations": [],
            "time_ranges": [],
            "document_numbers": [],
            "synonyms": [],
            "negative_terms": [],
            "query_variants": [target.get("raw_quote") or ""],
        }
        target["normalized_request"] = target.get("raw_quote") or ""
    return data, []


def to_request_groups(data: dict[str, Any]) -> list[dict[str, Any]]:
    output = StructureOutput.model_validate(data)
    groups = []
    for order, group in enumerate(output.groups, 1):
        groups.append(
            {
                "source_document_id": group.source_span.document_id,
                "source_label": group.source_label or f"申请事项{order}",
                "source_order": order,
                "raw_text": group.raw_text,
                "normalized_text": group.raw_text,
                "page_no": group.source_span.page,
                "span_start": group.source_span.start,
                "span_end": group.source_span.end,
                "extract_version": STRUCTURE_PROMPT_VERSION,
                "items": [
                    {
                        "item_order": item_order,
                        "raw_quote": item.raw_quote,
                        "normalized_request": item.normalized_request,
                        "requested_object": item.requested_object,
                        "requested_form": item.requested_form,
                        "time_range": item.time_range,
                        "agency_hint": item.agency,
                        "location_hint": item.location,
                        "document_number": item.document_number,
                        "page_no": item.source_span.page,
                        "span_start": item.source_span.start,
                        "span_end": item.source_span.end,
                        "split_reason": item.split_reason,
                        "split_confidence": item.confidence,
                        "ambiguity_json": item.ambiguity,
                        "context_refs": item.context_refs,
                    }
                    for item_order, item in enumerate(group.items, 1)
                ],
            }
        )
    return groups


def legacy_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    output = StructureOutput.model_validate(data)
    items = []
    for group in output.groups:
        for item in group.items:
            display_text = request_items.display_request_text(
                item.raw_quote,
                source_label=group.source_label,
                group_raw_text=group.raw_text,
            )
            keywords = (
                item.search_intent.exact_phrases
                + item.search_intent.document_numbers
                + item.search_intent.document_names
                + item.search_intent.subjects
                + item.search_intent.agencies
                + item.search_intent.locations
                + item.search_intent.time_ranges
            )
            items.append(
                {
                    "text": display_text,
                    "text_resolved": item.normalized_request,
                    "keywords": list(dict.fromkeys(value for value in keywords if value))[:8],
                }
            )
    return items


def propose(
    layout: dict[str, Any],
    identity_fields: dict[str, Any] | None,
    *,
    conn=None,
    case_id: str | None = None,
) -> ProposalResult:
    source_text = str((layout or {}).get("text") or "")
    if not source_text.strip():
        raise ValueError("OCR 文本不能为空")
    redaction = privacy.redact(source_text, identity_fields or {})
    safe_layout = _safe_layout(layout or {}, redaction)
    safe_payload = json.dumps(safe_layout, ensure_ascii=False, separators=(",", ":"))
    input_hash = hashlib.sha256(safe_payload.encode("utf-8")).hexdigest()
    model = llm.status().get("model") or ""
    reasoning_effort = (
        os.getenv("INTAKE_LLM_REASONING_EFFORT", "medium").strip() or "medium"
    )
    total_timeout = max(
        0.1, float(os.getenv("INTAKE_LLM_TOTAL_TIMEOUT", "180"))
    )

    if conn is not None:
        cached = conn.execute(
            """SELECT id,status,response_json FROM structure_runs
               WHERE input_hash=? AND prompt_version=? AND model=?
                 AND status='VALID'
               ORDER BY created_at DESC,id DESC LIMIT 1""",
            (input_hash, STRUCTURE_PROMPT_VERSION, model),
        ).fetchone()
        if cached:
            cached_data = case_context.enrich_structure(json.loads(cached["response_json"]))
            run_id = str(uuid.uuid4())
            # The model output is cacheable, but a run is a one-case audit record.
            # Clone the cached output so repeated uploads can bind independently.
            _persist(
                conn,
                run_id=run_id,
                case_id=case_id,
                input_hash=input_hash,
                model=model,
                reasoning_effort=reasoning_effort,
                status=cached["status"],
                response=cached_data,
                errors=[],
            )
            return ProposalResult(
                run_id=run_id,
                status=cached["status"],
                data=cached_data,
                errors=(),
                prompt_version=STRUCTURE_PROMPT_VERSION,
                model=model,
                call_count=0,
            )

    # Local parsing provides evidenced boundaries to the semantic model. It is
    # never returned as a semantic result when the model fails.
    local = _local_proposal(safe_layout)
    schema_model = SemanticOverlay if local is not None else StructureOutput
    schema = _compact_json_schema(schema_model.model_json_schema())
    if local is not None:
        schema["$defs"]["FormFields"] = {
            "type": "object",
            "additionalProperties": {"type": "string"},
        }
        model_input = {
            "OCR_LINES": _model_ocr_input(safe_layout, local),
            "FORM_FIELD_CANDIDATE": local.get("form_fields") or {},
            "ITEM_CANDIDATES": _model_candidate(local),
        }
    else:
        schema["properties"].pop("reply_narrative", None)
        schema["properties"].pop("repairs", None)
        schema["properties"]["classification"] = {
            "$ref": "#/$defs/IntakeClassification"
        }
        required = list(schema.get("required") or [])
        for name in ("narrative_segments", "classification"):
            if name not in required:
                required.append(name)
        schema["required"] = required
        model_input = {"OCR_INPUT": _model_ocr_input(safe_layout, local)}
    user_content = json.dumps(
        {"JSON_SCHEMA": schema, **model_input},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    run_id = str(uuid.uuid4())
    try:
        semantic_response_format = (
            {
                "type": "json_schema",
                "json_schema": {
                    "name": "semantic_overlay",
                    "strict": True,
                    "schema": schema,
                },
            }
            if local is not None
            else None
        )
        first = _model_call(
            [
                {
                    "role": "system",
                    "content": (
                        SEMANTIC_OVERLAY_PROMPT if local is not None else SYSTEM_PROMPT
                    ),
                },
                {"role": "user", "content": user_content},
            ],
            reasoning_effort,
            timeout=total_timeout,
            max_tokens=None,
            response_format=semantic_response_format,
        )
    except Exception as exc:
        errors = [f"MODEL_ERROR:{type(exc).__name__}"]
        if conn is not None:
            _persist(
                conn,
                run_id=run_id,
                case_id=case_id,
                input_hash=input_hash,
                model=model,
                reasoning_effort=reasoning_effort,
                status="MODEL_ERROR",
                response={},
                errors=errors,
            )
        return ProposalResult(
            run_id, "MODEL_ERROR", None, tuple(errors),
            STRUCTURE_PROMPT_VERSION, model, 1
        )

    if not first.get("live"):
        errors = [str(first.get("error") or "MODEL_UNAVAILABLE")]
        if conn is not None:
            _persist(
                conn,
                run_id=run_id,
                case_id=case_id,
                input_hash=input_hash,
                model=model,
                reasoning_effort=reasoning_effort,
                status="MODEL_ERROR",
                response={},
                errors=errors,
            )
        return ProposalResult(
            run_id, "MODEL_ERROR", None, tuple(errors),
            STRUCTURE_PROMPT_VERSION, model, 0
        )

    first_output = llm.parse_json_object(first.get("text") or "")
    first_parsed, first_overlay_errors = _merge_semantic_overlay(first_output, local)
    first_parsed = case_context.enrich_structure(first_parsed)
    if first_overlay_errors:
        first_data, first_errors = None, first_overlay_errors
    else:
        first_data, first_errors = validate(
            first_parsed, safe_layout, require_unified_semantics=True
        )
    if first_data is not None:
        if conn is not None:
            _persist(
                conn,
                run_id=run_id,
                case_id=case_id,
                input_hash=input_hash,
                model=model,
                reasoning_effort=reasoning_effort,
                status="VALID",
                response=first_data,
                errors=[],
            )
        return ProposalResult(
            run_id, "VALID", first_data, (), STRUCTURE_PROMPT_VERSION, model, 1
        )

    if conn is not None:
        _persist(
            conn,
            run_id=run_id,
            case_id=case_id,
            input_hash=input_hash,
            model=model,
            reasoning_effort=reasoning_effort,
            status="INVALID",
            response=first_parsed or {"raw": first.get("text") or ""},
            errors=first_errors,
        )
    return ProposalResult(
        run_id,
        "INVALID",
        None,
        tuple(first_errors),
        STRUCTURE_PROMPT_VERSION,
        model,
        1,
    )
