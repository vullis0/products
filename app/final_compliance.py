"""Deterministic compliance checks for Chinese invention patent drafts."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Iterable, Mapping, Sequence

from pydantic import BaseModel, Field

from app.citations import CITE_RE
from app.models import FinalPatentDraft


class ComplianceSeverity(str, Enum):
    MUST_FIX = "must_fix"
    SUGGESTION = "suggestion"
    CONFIRMATION = "confirmation"


class FinalComplianceIssue(BaseModel):
    issue_key: str = ""
    code: str
    severity: ComplianceSeverity
    source: str = "PDF V0.1"
    field: str = ""
    list_index: int | None = None
    claim_number: int | None = None
    message: str
    evidence: str = ""
    fix_hint: str = ""
    can_waive: bool = False
    waived: bool = False
    waiver_reason: str = ""


class FinalComplianceReport(BaseModel):
    profile_version: str = "cn-invention-v0.1"
    draft_hash: str
    generated_at: str
    issues: list[FinalComplianceIssue]
    glossary: list[dict[str, object]] = Field(default_factory=list)
    blocking_count: int = 0
    suggestion_count: int = 0
    confirmation_count: int = 0


@dataclass(frozen=True)
class ComplianceContext:
    category: str = ""
    figure_count: int = 0
    known_citation_ids: frozenset[str] = frozenset()


# Rule presentation and waiver metadata live here so every future caller uses
# the same severity, fix guidance, and waiver policy.
RULE_METADATA: dict[str, dict[str, object]] = {
    "FD-TITLE-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "精简标题并保留发明主题。",
        "can_waive": False,
    },
    "FD-TITLE-002": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "删除宣传性、评价性或不明确的标题表述。",
        "can_waive": False,
    },
    "FD-FIELD-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "用一至两句明确所属或涉及的技术领域。",
        "can_waive": False,
    },
    "FD-FIELD-002": {
        "severity": ComplianceSeverity.SUGGESTION,
        "fix_hint": "改为客观的技术领域表述，效果放入有益效果。",
        "can_waive": True,
    },
    "FD-BACKGROUND-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "背景技术应客观描述现有技术，不以本发明自述。",
        "can_waive": False,
    },
    "FD-ABSTRACT-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "将摘要精简至三百字以内。",
        "can_waive": False,
    },
    "FD-ABSTRACT-002": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "删除商业宣传或评价性文字。",
        "can_waive": False,
    },
    "FD-ABSTRACT-003": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "将括号注释改写为直接、完整的技术表述。",
        "can_waive": False,
    },
    "FD-ABSTRACT-004": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "摘要不应重复或堆叠“其特征在于”。",
        "can_waive": False,
    },
    "FD-PLACEHOLDER-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "补全或核实内容后删除占位符。",
        "can_waive": False,
    },
    "FD-CITATION-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "仅保留已登记的引用标记和引用编号。",
        "can_waive": False,
    },
    "FD-CLAIM-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "按列表顺序从权利要求1连续编号，并删除正文编号前缀、统一句末标点。",
        "can_waive": False,
    },
    "FD-CLAIM-002": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "独立权利要求默认改为“一种……，其特征在于，……”的两分式。",
        "can_waive": True,
    },
    "FD-CLAIM-003": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "从属权利要求应采用法定句式并引用至少一项合法的在前权利要求。",
        "can_waive": False,
    },
    "FD-CLAIM-004": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "仅引用确实存在且编号小于当前项的权利要求，不使用无法安全展开的范围。",
        "can_waive": False,
    },
    "FD-CLAIM-005": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "多项从属引用应使用“或”逐项择一引用。",
        "can_waive": False,
    },
    "FD-CLAIM-006": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "至少撰写一项完整的独立权利要求。",
        "can_waive": False,
    },
    "FD-FIGURE-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "使附图说明和正文图号与真实附图一致。",
        "can_waive": False,
    },
    "FD-FIG-003": {
        "severity": ComplianceSeverity.CONFIRMATION,
        "fix_hint": "人工查看实际附图并确认图中文字是否需要中文化或解释。",
        "can_waive": False,
    },
    "FD-FIG-004": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "摘要附图序号应为空或位于真实附图编号范围内。",
        "can_waive": False,
    },
    "FD-FIG-005": {
        "severity": ComplianceSeverity.CONFIRMATION,
        "fix_hint": "确认是否采用默认的图1作为摘要附图。",
        "can_waive": False,
    },
    "FD-WORDING-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "改为可验证、有限定条件的客观技术表述。",
        "can_waive": False,
    },
    "FD-TERM-001": {
        "severity": ComplianceSeverity.MUST_FIX,
        "fix_hint": "使用术语锁中的规范术语，并保持全文逐字一致。",
        "can_waive": False,
    },
}


CHEMICAL_CATEGORY_TERMS = (
    "化学",
    "化工",
    "药物化学",
    "高分子",
)
TITLE_BANNED_TERMS = ("新型", "改进的", "及其应用")
PROHIBITED_PROMOTIONAL_TERMS = (
    "全球首创",
    "国内首创",
    "行业领先",
    "国际领先",
    "国内领先",
    "顶级",
    "完美",
    "史无前例",
    "最佳",
    "最优",
    "唯一",
    "革命性",
    "卓越",
    "商业价值",
    "市场前景",
    "高性价比",
)

BARE_PLACEHOLDER_RE = re.compile(
    r"(?<![A-Za-z])(?:TODO|TBD)(?![A-Za-z])",
    re.IGNORECASE,
)
PLACEHOLDER_DELIMITERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "［": ("］", ("待填写", "待核对")),
    "[": ("]", ("待填写", "待核对")),
    "【": ("】", ("待填写", "待核对")),
    "<": (">", ("待填写", "待核对")),
    "（": ("）", ("待补充",)),
    "(": (")", ("待补充",)),
}
FIGURE_PARENTHETICAL_RE = re.compile(r"(?:（图[1-9]\d*）|\(图[1-9]\d*\))")
CITATION_ID_MAX_LENGTH = 128
FIELD_DIRECTION_RE = re.compile(
    r"(?:涉及|属于)[^。！？!?]{0,40}(?:技术)?领域"
)
FIELD_EFFECT_RE = re.compile(
    r"(?:(?:提高|提升|降低|缩短|节省|改善|增强|优化)"
    r"[^。！？!?]{0,16}(?:效率|性能|精度|成本|时间|资源|能耗|效果|"
    r"可靠性|稳定性|准确性|安全性|质量)"
    r"|(?:保证|确保)[^。！？!?]{0,16}(?:完整性|一致性|安全性|稳定性|"
    r"可靠性|准确性|质量))"
)
FIGURE_NUMBER_RE = re.compile(r"图\s*(\d+)")
FIGURE_DESCRIPTION_START_RE = re.compile(r"^\s*图\s*(\d+)")
CHINESE_FIGURE_NUMBER_RE = re.compile(
    r"图\s*([零〇一二三四五六七八九十百千万两]+)"
)
CHINESE_FIGURE_DESCRIPTION_START_RE = re.compile(
    r"^\s*图\s*([零〇一二三四五六七八九十百千万两]+)"
)
LONG_ENGLISH_FIGURE_TEXT_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9_./:+()\- ]{15,}"
)
CLAIM_NUMBER_PREFIX_RE = re.compile(r"^\s*权利要求\s*\d+")
CLAIM_REFERENCE_RE = re.compile(
    r"权利要求\s*(\d+(?:\s*(?:或|和|、|至|-)\s*\d+)*)"
)
CLAIM_TWO_PART_MARKER = "，其特征在于，"
MAX_RULE_NUMBER_DIGITS = 9
MAX_RULE_NUMBER = 10**MAX_RULE_NUMBER_DIGITS - 1
CHINESE_FIGURE_EXPLICIT_LEFT_CONTEXTS = (
    "如",
    "参见",
    "详见",
    "见",
    "参照",
    "参考",
)
CHINESE_FIGURE_CONSTRUCTION_PRONE_LEFT_CONTEXTS = (
    "附",
    "本",
    "该",
    "上述",
    "下述",
)
CHINESE_FIGURE_OTHER_LEFT_CONTEXTS = (
    "在",
    "由",
    "从",
    "结合",
)
CHINESE_FIGURE_REFERENCE_LEFT_BOUNDARIES = frozenset(
    "，。、；：:;！？!?（）()【】[]《》<>“”‘’\"'"
)
CHINESE_FIGURE_ONE_LEXICAL_SUFFIXES = ("体化", "致性")
CHINESE_FIGURE_NUMERIC_LEXICAL_SUFFIXES = ("值化", "维", "进制")
CHINESE_FIGURE_CONTEXTUAL_FIXED_MORPHEME_SUFFIXES = ("并", "式", "共", "览")
CHINESE_FIGURE_MAX_WHITESPACE_LOOKBEHIND = 16

FORMAL_TEXT_FIELDS = (
    "title",
    "technical_field",
    "background_art",
    "invention_content",
    "beneficial_effects",
    "figure_descriptions",
    "embodiments",
    "claims",
    "abstract_text",
)


@dataclass(frozen=True)
class _TextSubject:
    field: str
    text: str
    list_index: int | None = None
    claim_number: int | None = None


@dataclass(frozen=True)
class _CitationCandidate:
    marker: str
    closed: bool


@dataclass(frozen=True)
class _PlaceholderCandidate:
    marker: str
    start: int
    end: int


def draft_hash(draft: FinalPatentDraft) -> str:
    raw = draft.model_dump_json(exclude_none=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_subject(subject: str) -> str:
    normalized = unicodedata.normalize("NFC", subject or "")
    return " ".join(normalized.split())


def _integer_key_component(value: int | None) -> str:
    if value is None:
        return ""
    if -MAX_RULE_NUMBER <= value <= MAX_RULE_NUMBER:
        return str(value)
    magnitude = abs(value)
    byte_length = max(1, (magnitude.bit_length() + 7) // 8)
    digest = hashlib.sha256(
        magnitude.to_bytes(byte_length, byteorder="big")
    ).hexdigest()
    sign = "negative" if value < 0 else "positive"
    return f"bigint:{sign}:{magnitude.bit_length()}:{digest}"


def _issue_key(
    code: str,
    field: str,
    list_index: int | None,
    claim_number: int | None,
    subject: str,
) -> str:
    raw = "|".join(
        (
            code,
            field,
            _integer_key_component(list_index),
            _integer_key_component(claim_number),
            _normalize_subject(subject),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _make_issue(
    code: str,
    subject: _TextSubject,
    message: str,
    evidence: str,
    occurrence: int | None = None,
) -> FinalComplianceIssue:
    metadata = RULE_METADATA[code]
    fingerprint = evidence if occurrence is None else f"{evidence}#{occurrence}"
    return FinalComplianceIssue(
        issue_key=_issue_key(
            code,
            subject.field,
            subject.list_index,
            subject.claim_number,
            fingerprint,
        ),
        code=code,
        severity=metadata["severity"],
        field=subject.field,
        list_index=subject.list_index,
        claim_number=subject.claim_number,
        message=message,
        evidence=_bounded_evidence(evidence),
        fix_hint=str(metadata["fix_hint"]),
        can_waive=bool(metadata["can_waive"]),
    )


def _iter_text_subjects(draft: FinalPatentDraft) -> Iterable[_TextSubject]:
    for field_name in FORMAL_TEXT_FIELDS:
        value = getattr(draft, field_name)
        if isinstance(value, str):
            yield _TextSubject(field=field_name, text=value)
            continue
        if not isinstance(value, list):
            continue
        for index, item in enumerate(value):
            if isinstance(item, str):
                yield _TextSubject(field=field_name, text=item, list_index=index)
            elif field_name == "claims":
                yield _TextSubject(
                    field=field_name,
                    text=item.text,
                    list_index=index,
                    claim_number=item.number,
                )


def _iter_parenthetical_segments(text: str) -> Iterable[str]:
    opening_index: int | None = None
    expected_closing = ""
    closing_chars = frozenset(("）", ")"))
    for index, char in enumerate(text or ""):
        if opening_index is None:
            if char == "（":
                opening_index = index
                expected_closing = "）"
            elif char == "(":
                opening_index = index
                expected_closing = ")"
            elif char in closing_chars:
                yield char
        elif char == expected_closing:
            yield text[opening_index : index + 1]
            opening_index = None
            expected_closing = ""
    if opening_index is not None:
        yield text[opening_index:]


def _iter_citation_candidates(text: str) -> Iterable[_CitationCandidate]:
    index = 0
    length = len(text or "")
    while index + 1 < length:
        if text[index : index + 2] != "[[":
            index += 1
            continue

        prefix = index + 2
        while prefix < length and text[prefix].isspace():
            prefix += 1
        if text[prefix : prefix + 4].casefold() != "cite":
            index += 1
            continue

        closing = prefix + 4
        while closing + 1 < length and text[closing : closing + 2] != "]]":
            closing += 1
        if closing + 1 < length:
            yield _CitationCandidate(marker=text[index : closing + 2], closed=True)
            index = closing + 2
        else:
            yield _CitationCandidate(marker=text[index:], closed=False)
            return


def _iter_placeholder_candidates(text: str) -> Iterable[_PlaceholderCandidate]:
    index = 0
    length = len(text or "")
    while index < length:
        delimiter = PLACEHOLDER_DELIMITERS.get(text[index])
        if delimiter is None:
            index += 1
            continue

        closing_char, keywords = delimiter
        prefix = index + 1
        while prefix < length and text[prefix].isspace():
            prefix += 1
        keyword = next(
            (item for item in keywords if text.startswith(item, prefix)),
            "",
        )
        if not keyword:
            index += 1
            continue

        closing = prefix + len(keyword)
        while closing < length and text[closing] != closing_char:
            closing += 1
        if closing < length:
            end = closing + 1
            yield _PlaceholderCandidate(
                marker=text[index:end],
                start=index,
                end=end,
            )
            index = end
        else:
            yield _PlaceholderCandidate(
                marker=text[index:],
                start=index,
                end=length,
            )
            return


def _bounded_evidence(text: str, limit: int = 160) -> str:
    if len(text) <= limit:
        return text
    suffix = f"…（共{len(text)}字）"
    return f"{text[: max(0, limit - len(suffix))]}{suffix}"


def _iter_term_occurrences(
    text: str,
    terms: Sequence[str],
) -> Iterable[tuple[str, int]]:
    for term in terms:
        start = 0
        occurrence = 0
        while True:
            found = text.find(term, start)
            if found < 0:
                break
            occurrence += 1
            yield term, occurrence
            start = found + len(term)


def _term_spans(text: str, term: str) -> tuple[tuple[int, int], ...]:
    spans: list[tuple[int, int]] = []
    start = 0
    while term:
        found = text.find(term, start)
        if found < 0:
            break
        spans.append((found, found + len(term)))
        start = found + len(term)
    return tuple(spans)


def iter_glossary_avoid_occurrences(
    text: str,
    canonical: str,
    avoided_terms: Sequence[str],
) -> Iterable[tuple[str, int]]:
    """Yield forbidden terms, excluding substrings inside a canonical phrase."""
    canonical_spans = _term_spans(text, canonical)
    for term in avoided_terms:
        occurrence = 0
        start = 0
        while term:
            found = text.find(term, start)
            if found < 0:
                break
            end = found + len(term)
            inside_canonical = term in canonical and any(
                found >= span_start and end <= span_end
                for span_start, span_end in canonical_spans
            )
            if not inside_canonical:
                occurrence += 1
                yield term, occurrence
            start = end


def replace_glossary_avoid_term(
    text: str,
    canonical: str,
    avoided_term: str,
) -> str:
    """Replace an avoided term without expanding its substring in a full term."""
    if not avoided_term or avoided_term == canonical:
        return text
    if avoided_term not in canonical:
        return text.replace(avoided_term, canonical)

    protected = _term_spans(text, canonical)
    pieces: list[str] = []
    cursor = 0
    start = 0
    while True:
        found = text.find(avoided_term, start)
        if found < 0:
            break
        end = found + len(avoided_term)
        if any(
            found >= span_start and end <= span_end
            for span_start, span_end in protected
        ):
            start = end
            continue
        pieces.extend((text[cursor:found], canonical))
        cursor = end
        start = end
    if not pieces:
        return text
    pieces.append(text[cursor:])
    return "".join(pieces)


def _sentence_count(text: str) -> int:
    return len([part for part in re.split(r"[。！？!?]+", text or "") if part.strip()])


def _is_chemical_category(category: str) -> bool:
    normalized = _normalize_subject(category)
    return any(term in normalized for term in CHEMICAL_CATEGORY_TERMS)


def _compact_length(text: str) -> int:
    return len(re.sub(r"\s", "", text or ""))


def _without_whitespace(text: str) -> str:
    return "".join((text or "").split())


def _parse_bounded_decimal(digits: str) -> int | None:
    token = digits.strip()
    if not token or len(token) > MAX_RULE_NUMBER_DIGITS:
        return None
    try:
        return int(token)
    except ValueError:
        return None


def _bounded_integer_label(value: int) -> str:
    if -MAX_RULE_NUMBER <= value <= MAX_RULE_NUMBER:
        return str(value)
    sign = "负" if value < 0 else ""
    return f"<{sign}超长整数，二进制位数={abs(value).bit_length()}>"


def _has_illegal_claim_terminator(text: str) -> bool:
    for index, char in enumerate(text):
        if char in "．！？!?｡":
            return True
        if char != ".":
            continue
        previous = text[index - 1] if index > 0 else ""
        following = text[index + 1] if index + 1 < len(text) else ""
        is_technical_dot = bool(
            previous
            and following
            and previous.isascii()
            and previous.isalnum()
            and following.isascii()
            and following.isalnum()
        )
        if not is_technical_dot:
            return True
    return False


def _skip_bounded_whitespace_left(text: str, end: int) -> int:
    limit = max(0, end - CHINESE_FIGURE_MAX_WHITESPACE_LOOKBEHIND)
    while end > limit and text[end - 1].isspace():
        end -= 1
    return end


def _matching_left_suffix_length(
    text: str,
    end: int,
    suffixes: Sequence[str],
) -> int:
    for suffix in suffixes:
        if text.endswith(suffix, 0, end):
            return len(suffix)
    return 0


def _iter_explicit_chinese_figure_numbers(
    text: str,
) -> Iterable[re.Match[str]]:
    for match in CHINESE_FIGURE_NUMBER_RE.finditer(text):
        match_start = match.start()
        left_end = _skip_bounded_whitespace_left(text, match_start)
        construction_context_length = _matching_left_suffix_length(
            text,
            left_end,
            CHINESE_FIGURE_CONSTRUCTION_PRONE_LEFT_CONTEXTS,
        )
        explicit_context_end = _skip_bounded_whitespace_left(
            text,
            left_end - construction_context_length,
        )
        has_explicit_context = text.endswith(
            CHINESE_FIGURE_EXPLICIT_LEFT_CONTEXTS,
            0,
            explicit_context_end,
        )
        has_construction_prone_context = bool(construction_context_length)
        has_left_context = (
            has_explicit_context
            or has_construction_prone_context
            or match_start == 0
            or text[match_start - 1].isspace()
            or text[match_start - 1] in CHINESE_FIGURE_REFERENCE_LEFT_BOUNDARIES
            or text.endswith(
                CHINESE_FIGURE_OTHER_LEFT_CONTEXTS,
                0,
                left_end,
            )
        )
        if not has_left_context:
            continue

        numeral_start, numeral_end = match.span(1)
        numeral_is_one = (
            numeral_end - numeral_start == 1 and text[numeral_start] == "一"
        )
        has_lexical_compound = (
            numeral_is_one
            and text.startswith(
                CHINESE_FIGURE_ONE_LEXICAL_SUFFIXES,
                numeral_end,
            )
        ) or text.startswith(
            CHINESE_FIGURE_NUMERIC_LEXICAL_SUFFIXES,
            numeral_end,
        )
        if has_lexical_compound:
            continue
        if (
            has_construction_prone_context
            and not has_explicit_context
            and numeral_is_one
            and text.startswith(
                CHINESE_FIGURE_CONTEXTUAL_FIXED_MORPHEME_SUFFIXES,
                numeral_end,
            )
        ):
            continue

        yield match


def _has_two_part_body(text: str) -> bool:
    core = text.rstrip("。")
    preamble, marker, limitation = core.partition(CLAIM_TWO_PART_MARKER)
    return bool(
        marker
        and preamble.strip("，。；：")
        and limitation.strip("，。；：")
    )


def _is_independent_two_part_claim(text: str) -> bool:
    compact = _without_whitespace(text)
    if not compact.startswith("一种"):
        return False
    preamble = compact.rstrip("。").partition(CLAIM_TWO_PART_MARKER)[0]
    return len(preamble) > len("一种") and _has_two_part_body(compact)


def _dependent_reference_expression(text: str) -> str | None:
    compact = _without_whitespace(text)
    if not compact.startswith("根据"):
        return None
    reference = CLAIM_REFERENCE_RE.match(compact, len("根据"))
    if reference is None:
        return None
    remainder = compact[reference.end() :]
    if not remainder.startswith("所述的"):
        return None
    body = remainder[len("所述的") :]
    if not _has_two_part_body(body):
        return None
    return reference.group(1)


def _reference_violation_code(
    expression: str,
    current_number: int,
    existing_numbers: frozenset[int],
) -> str | None:
    compact = _without_whitespace(expression)
    if "和" in compact or "、" in compact:
        return "FD-CLAIM-005"
    if "至" in compact or "-" in compact:
        return "FD-CLAIM-004"
    targets: list[int] = []
    for item in compact.split("或"):
        target = _parse_bounded_decimal(item)
        if target is None:
            return "FD-CLAIM-004"
        targets.append(target)
    if any(
        target not in existing_numbers or target >= current_number
        for target in targets
    ):
        return "FD-CLAIM-004"
    return None


def _append_unique(
    issues: list[FinalComplianceIssue],
    seen_keys: set[str],
    issue: FinalComplianceIssue,
) -> None:
    if issue.issue_key not in seen_keys:
        seen_keys.add(issue.issue_key)
        issues.append(issue)


def _validate_title(
    draft: FinalPatentDraft,
    context: ComplianceContext,
) -> Iterable[FinalComplianceIssue]:
    subject = _TextSubject(field="title", text=draft.title)
    limit = 40 if _is_chemical_category(context.category) else 25
    length = _compact_length(draft.title)
    if length > limit:
        yield _make_issue(
            "FD-TITLE-001",
            subject,
            f"标题共{length}字，超过{limit}字上限。",
            f"{length}>{limit}",
        )
    for term, occurrence in _iter_term_occurrences(draft.title, TITLE_BANNED_TERMS):
        yield _make_issue(
            "FD-TITLE-002",
            subject,
            f"标题含不规范表述：{term}。",
            term,
            occurrence,
        )


def _validate_field(draft: FinalPatentDraft) -> Iterable[FinalComplianceIssue]:
    subject = _TextSubject(field="technical_field", text=draft.technical_field)
    count = _sentence_count(draft.technical_field)
    if count < 1 or count > 2:
        yield _make_issue(
            "FD-FIELD-001",
            subject,
            "技术领域应由一至两句构成。",
            f"句数={count}",
        )
    sentences = [
        sentence.strip()
        for sentence in re.split(r"[。！？!?]+", draft.technical_field)
        if sentence.strip()
    ]
    effect_occurrence = 0
    for sentence in sentences:
        effect_match = FIELD_EFFECT_RE.search(sentence)
        if effect_match and not FIELD_DIRECTION_RE.search(sentence):
            effect_occurrence += 1
            yield _make_issue(
                "FD-FIELD-002",
                subject,
                "技术领域表述偏向技术效果。",
                effect_match.group(0),
                effect_occurrence,
            )


def _validate_background(draft: FinalPatentDraft) -> Iterable[FinalComplianceIssue]:
    for _, occurrence in _iter_term_occurrences(draft.background_art, ("本发明",)):
        yield _make_issue(
            "FD-BACKGROUND-001",
            _TextSubject(field="background_art", text=draft.background_art),
            "背景技术中不应使用“本发明”。",
            "本发明",
            occurrence,
        )


def _validate_abstract(draft: FinalPatentDraft) -> Iterable[FinalComplianceIssue]:
    subject = _TextSubject(field="abstract_text", text=draft.abstract_text)
    length = _compact_length(draft.abstract_text)
    if length > 300:
        yield _make_issue(
            "FD-ABSTRACT-001",
            subject,
            f"摘要共{length}字，超过300字上限。",
            f"{length}>300",
        )
    for term, occurrence in _iter_term_occurrences(
        draft.abstract_text,
        PROHIBITED_PROMOTIONAL_TERMS,
    ):
        yield _make_issue(
            "FD-ABSTRACT-002",
            subject,
            f"摘要含商业宣传表述：{term}。",
            term,
            occurrence,
        )
    for occurrence, parenthetical in enumerate(
        _iter_parenthetical_segments(draft.abstract_text),
        start=1,
    ):
        if not FIGURE_PARENTHETICAL_RE.fullmatch(parenthetical):
            yield _make_issue(
                "FD-ABSTRACT-003",
                subject,
                "摘要含括号注释。",
                parenthetical,
                occurrence,
            )
    characteristic_count = draft.abstract_text.count("其特征在于")
    for occurrence in range(2, characteristic_count + 1):
        yield _make_issue(
            "FD-ABSTRACT-004",
            subject,
            "摘要重复使用“其特征在于”。",
            "其特征在于",
            occurrence,
        )


def _validate_text_rules(
    subjects: Sequence[_TextSubject],
    context: ComplianceContext,
) -> Iterable[FinalComplianceIssue]:
    known_ids = context.known_citation_ids
    for subject in subjects:
        placeholder_candidates = tuple(
            _iter_placeholder_candidates(subject.text)
        )
        for occurrence, placeholder in enumerate(placeholder_candidates, start=1):
            evidence = _bounded_evidence(placeholder.marker)
            yield _make_issue(
                "FD-PLACEHOLDER-001",
                subject,
                "存在未处理的占位符。",
                evidence,
                occurrence,
            )

        candidate_index = 0
        bare_counts: dict[str, int] = {}
        for bare in BARE_PLACEHOLDER_RE.finditer(subject.text):
            while (
                candidate_index < len(placeholder_candidates)
                and placeholder_candidates[candidate_index].end <= bare.start()
            ):
                candidate_index += 1
            if (
                candidate_index < len(placeholder_candidates)
                and placeholder_candidates[candidate_index].start <= bare.start()
            ):
                continue
            evidence = bare.group(0)
            bare_counts[evidence] = bare_counts.get(evidence, 0) + 1
            yield _make_issue(
                "FD-PLACEHOLDER-001",
                subject,
                "存在未处理的占位符。",
                evidence,
                bare_counts[evidence],
            )

        if subject.field != "abstract_text":
            for term, occurrence in _iter_term_occurrences(
                subject.text,
                PROHIBITED_PROMOTIONAL_TERMS,
            ):
                yield _make_issue(
                    "FD-WORDING-001",
                    subject,
                    f"含绝对化或宣传用语：{term}。",
                    term,
                    occurrence,
                )

        candidate_counts: dict[str, int] = {}
        for candidate in _iter_citation_candidates(subject.text):
            marker = candidate.marker
            evidence = _bounded_evidence(marker)
            candidate_counts[evidence] = candidate_counts.get(evidence, 0) + 1
            strict_match = CITE_RE.fullmatch(marker) if candidate.closed else None
            strict_id = strict_match.group(1) if strict_match else ""
            is_overlong = bool(
                strict_match and len(strict_id) > CITATION_ID_MAX_LENGTH
            )
            if strict_match and not is_overlong:
                if strict_id in known_ids:
                    continue
                yield _make_issue(
                    "FD-CITATION-001",
                    subject,
                    f"引用标记未登记：{strict_id}。",
                    evidence,
                    candidate_counts[evidence],
                )
                continue
            yield _make_issue(
                "FD-CITATION-001",
                subject,
                f"引用标记格式不正确：{evidence}。",
                evidence,
                candidate_counts[evidence],
            )


def _validate_glossary(
    subjects: Sequence[_TextSubject],
    glossary: Sequence[Mapping[str, object]],
) -> Iterable[FinalComplianceIssue]:
    for raw in glossary:
        canonical = raw.get("canonical") if isinstance(raw, Mapping) else ""
        canonical = canonical.strip() if isinstance(canonical, str) else ""
        avoid = raw.get("avoid") if isinstance(raw, Mapping) else []
        if not canonical or not isinstance(avoid, Sequence) or isinstance(avoid, str):
            continue
        avoided_terms = tuple(
            value.strip()
            for value in avoid
            if isinstance(value, str)
            and value.strip()
            and value.strip() != canonical
        )
        if not avoided_terms:
            continue
        for subject in subjects:
            for term, occurrence in iter_glossary_avoid_occurrences(
                subject.text, canonical, avoided_terms
            ):
                yield _make_issue(
                    "FD-TERM-001",
                    subject,
                    f"术语“{term}”与术语锁不一致，应统一为“{canonical}”。",
                    f"{term}→{canonical}",
                    occurrence,
                )


def _validate_reference_ids(
    draft: FinalPatentDraft,
    context: ComplianceContext,
) -> Iterable[FinalComplianceIssue]:
    for index, citation_id in enumerate(draft.references):
        if citation_id not in context.known_citation_ids:
            yield _make_issue(
                "FD-CITATION-001",
                _TextSubject(
                    field="references",
                    text=citation_id,
                    list_index=index,
                ),
                f"引用编号未登记：{citation_id}。",
                citation_id,
            )


def _validate_claims(draft: FinalPatentDraft) -> Iterable[FinalComplianceIssue]:
    if not draft.claims:
        yield _make_issue(
            "FD-CLAIM-006",
            _TextSubject(field="claims", text=""),
            "权利要求书不能为空。",
            "权利要求数量=0",
        )
    existing_numbers = frozenset(claim.number for claim in draft.claims)
    for index, claim in enumerate(draft.claims):
        subject = _TextSubject(
            field="claims",
            text=claim.text,
            list_index=index,
            claim_number=claim.number,
        )
        expected_number = index + 1
        if claim.number != expected_number:
            actual_number = _bounded_integer_label(claim.number)
            yield _make_issue(
                "FD-CLAIM-001",
                subject,
                f"第{index + 1}个权项编号应为{expected_number}，实际编号无效或不连续。",
                f"期望编号={expected_number};实际编号={actual_number}",
            )

        prefix = CLAIM_NUMBER_PREFIX_RE.match(claim.text)
        if prefix is not None:
            yield _make_issue(
                "FD-CLAIM-001",
                subject,
                "权利要求正文不应重复包含权项编号前缀。",
                prefix.group(0),
            )

        stripped_text = claim.text.strip()
        period_count = stripped_text.count("。")
        if (
            period_count != 1
            or not stripped_text.endswith("。")
            or _has_illegal_claim_terminator(stripped_text)
        ):
            yield _make_issue(
                "FD-CLAIM-001",
                subject,
                "每项权利要求只能以一个中文句号结尾，正文不得含其他句终止标点。",
                _bounded_evidence(stripped_text),
            )

        for occurrence, reference in enumerate(
            CLAIM_REFERENCE_RE.finditer(claim.text),
            start=1,
        ):
            expression = reference.group(1)
            violation_code = _reference_violation_code(
                expression,
                claim.number,
                existing_numbers,
            )
            if violation_code is None:
                continue
            if violation_code == "FD-CLAIM-005":
                message = "多项从属引用必须使用“或”，不得使用“和”或顿号。"
            elif "至" in expression or "-" in expression:
                message = "权利要求引用范围无法安全展开，请逐项明确引用。"
            else:
                message = "引用目标不存在，或不是编号小于当前项的在前权利要求。"
            yield _make_issue(
                violation_code,
                subject,
                message,
                expression,
                occurrence,
            )

        if claim.is_independent:
            if not _is_independent_two_part_claim(claim.text):
                yield _make_issue(
                    "FD-CLAIM-002",
                    subject,
                    "独立权利要求未采用默认两分式。",
                    stripped_text,
                )
            continue

        dependent_expression = _dependent_reference_expression(claim.text)
        has_legal_prior_reference = bool(
            dependent_expression is not None
            and _reference_violation_code(
                dependent_expression,
                claim.number,
                existing_numbers,
            )
            is None
        )
        if not has_legal_prior_reference:
            yield _make_issue(
                "FD-CLAIM-003",
                subject,
                "从属权利要求缺少法定句式或合法的在前权利要求引用。",
                _bounded_evidence(stripped_text),
            )


def _validate_figures(
    draft: FinalPatentDraft,
    subjects: Sequence[_TextSubject],
    context: ComplianceContext,
) -> Iterable[FinalComplianceIssue]:
    figure_count = max(0, context.figure_count)
    abstract_figure_index = draft.abstract_figure_index
    abstract_figure_label = (
        ""
        if abstract_figure_index is None
        else _bounded_integer_label(abstract_figure_index)
    )
    selection_subject = _TextSubject(
        field="abstract_figure_index",
        text=abstract_figure_label,
    )

    if figure_count == 0:
        if abstract_figure_index is not None:
            yield _make_issue(
                "FD-FIG-004",
                selection_subject,
                "无真实附图时不得指定摘要附图。",
                f"摘要附图={abstract_figure_label};附图=0",
            )
        for index, description in enumerate(draft.figure_descriptions):
            if description.strip():
                yield _make_issue(
                    "FD-FIGURE-001",
                    _TextSubject(
                        field="figure_descriptions",
                        text=description,
                        list_index=index,
                    ),
                    "无真实附图，不应填写附图说明。",
                    description,
                )
        for subject in subjects:
            if subject.field == "figure_descriptions":
                continue
            for occurrence, match in enumerate(
                FIGURE_NUMBER_RE.finditer(subject.text),
                start=1,
            ):
                yield _make_issue(
                    "FD-FIGURE-001",
                    subject,
                    "无真实附图，正文不应出现图号。",
                    match.group(0),
                    occurrence,
            )
            for occurrence, match in enumerate(
                _iter_explicit_chinese_figure_numbers(subject.text),
                start=1,
            ):
                yield _make_issue(
                    "FD-FIGURE-001",
                    subject,
                    "无真实附图，正文不应出现中文图号。",
                    match.group(0),
                    occurrence,
                )
        return

    if abstract_figure_index is None:
        yield _make_issue(
            "FD-FIG-005",
            selection_subject,
            "已有真实附图但未指定摘要附图，将默认图1，需人工确认。",
            f"附图={figure_count};摘要附图=未指定",
        )
    elif not 1 <= abstract_figure_index <= figure_count:
        yield _make_issue(
            "FD-FIG-004",
            selection_subject,
            f"摘要附图序号超出1至{figure_count}的范围。",
            f"摘要附图={abstract_figure_label};附图={figure_count}",
        )

    nonempty_description_count = sum(
        bool(description.strip()) for description in draft.figure_descriptions
    )
    if (
        len(draft.figure_descriptions) != figure_count
        or nonempty_description_count != figure_count
    ):
        yield _make_issue(
            "FD-FIGURE-001",
            _TextSubject(
                field="figure_descriptions",
                text="\n".join(draft.figure_descriptions),
            ),
            f"现有{figure_count}幅附图，附图说明必须恰好有{figure_count}条。",
            (
                f"附图={figure_count};说明条数={len(draft.figure_descriptions)};"
                f"有效说明={nonempty_description_count}"
            ),
        )

    for index, description in enumerate(draft.figure_descriptions):
        subject = _TextSubject(
            field="figure_descriptions",
            text=description,
            list_index=index,
        )
        expected_number = index + 1
        start = FIGURE_DESCRIPTION_START_RE.match(description)
        start_number = (
            None if start is None else _parse_bounded_decimal(start.group(1))
        )
        chinese_start = CHINESE_FIGURE_DESCRIPTION_START_RE.match(description)
        if start_number != expected_number:
            if start is not None:
                actual_number = start.group(1)
            elif chinese_start is not None:
                actual_number = f"中文图号{chinese_start.group(1)}"
            else:
                actual_number = "缺失"
            yield _make_issue(
                "FD-FIGURE-001",
                subject,
                f"第{expected_number}条附图说明应以阿拉伯数字图{expected_number}开头。",
                f"期望图号={expected_number};实际图号={actual_number}",
            )

        for occurrence, match in enumerate(
            FIGURE_NUMBER_RE.finditer(description),
            start=1,
        ):
            number = _parse_bounded_decimal(match.group(1))
            if number is not None and 1 <= number <= figure_count:
                continue
            message = (
                "附图说明中的图号过长或格式不安全。"
                if number is None
                else f"附图说明引用图{number}，超出真实附图范围。"
            )
            yield _make_issue(
                "FD-FIGURE-001",
                subject,
                message,
                match.group(0),
                occurrence,
            )

        for occurrence, match in enumerate(
            _iter_explicit_chinese_figure_numbers(description),
            start=1,
        ):
            if chinese_start is not None and match.span() == chinese_start.span():
                continue
            yield _make_issue(
                "FD-FIGURE-001",
                subject,
                "附图说明应将中文图号改为阿拉伯数字图N。",
                match.group(0),
                occurrence,
            )

        for occurrence, match in enumerate(
            LONG_ENGLISH_FIGURE_TEXT_RE.finditer(description),
            start=1,
        ):
            evidence = match.group(0).strip()
            yield _make_issue(
                "FD-FIG-003",
                subject,
                "仅能根据附图说明推测存在较长英文图中文字，请人工检查实际附图。",
                evidence,
                occurrence,
            )

    for subject in subjects:
        if subject.field == "figure_descriptions":
            continue
        for occurrence, match in enumerate(
            FIGURE_NUMBER_RE.finditer(subject.text),
            start=1,
        ):
            number = _parse_bounded_decimal(match.group(1))
            if number is not None and 1 <= number <= figure_count:
                continue
            message = (
                "正文图号过长或格式不安全。"
                if number is None
                else f"正文引用图{number}，超出真实附图范围。"
            )
            yield _make_issue(
                "FD-FIGURE-001",
                subject,
                message,
                match.group(0),
                occurrence,
            )
        for occurrence, match in enumerate(
            _iter_explicit_chinese_figure_numbers(subject.text),
            start=1,
        ):
            yield _make_issue(
                "FD-FIGURE-001",
                subject,
                "正文应将中文图号改为阿拉伯数字图N。",
                match.group(0),
                occurrence,
            )


def _waiver_reason(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        reason = value.get("reason")
        if isinstance(reason, str):
            return reason.strip()
    return ""


def _apply_waivers(
    issues: Sequence[FinalComplianceIssue],
    waivers: Mapping[str, object] | None,
) -> list[FinalComplianceIssue]:
    if not waivers:
        return list(issues)
    merged: list[FinalComplianceIssue] = []
    for issue in issues:
        reason = _waiver_reason(waivers.get(issue.issue_key))
        if issue.can_waive and reason:
            issue = issue.model_copy(
                update={"waived": True, "waiver_reason": reason},
                deep=True,
            )
        merged.append(issue)
    return merged


def validate_final_draft(
    draft: FinalPatentDraft,
    context: ComplianceContext,
    waivers: Mapping[str, object] | None = None,
    semantic_issues: Sequence[FinalComplianceIssue | Mapping[str, object]] = (),
    glossary: Sequence[Mapping[str, object]] = (),
) -> FinalComplianceReport:
    """Return a compliance report without mutating ``draft`` or ``context``."""
    issues: list[FinalComplianceIssue] = []
    seen_keys: set[str] = set()
    subjects = tuple(_iter_text_subjects(draft))

    validators: Iterable[FinalComplianceIssue] = (
        *_validate_title(draft, context),
        *_validate_field(draft),
        *_validate_background(draft),
        *_validate_abstract(draft),
        *_validate_claims(draft),
        *_validate_text_rules(subjects, context),
        *_validate_glossary(subjects, glossary),
        *_validate_reference_ids(draft, context),
        *_validate_figures(draft, subjects, context),
    )
    for issue in validators:
        _append_unique(issues, seen_keys, issue)

    for raw_issue in semantic_issues:
        incoming = (
            raw_issue.model_copy(deep=True)
            if isinstance(raw_issue, FinalComplianceIssue)
            else FinalComplianceIssue.model_validate(raw_issue)
        )
        metadata = RULE_METADATA.get(incoming.code)
        can_waive = incoming.can_waive
        if metadata is not None:
            can_waive = can_waive and bool(metadata["can_waive"])
        issue_key = incoming.issue_key.strip()
        if not issue_key:
            issue_key = _issue_key(
                incoming.code,
                incoming.field,
                incoming.list_index,
                incoming.claim_number,
                incoming.evidence or incoming.message,
            )
        issue = incoming.model_copy(
            update={
                "issue_key": issue_key,
                "source": "语义复核",
                "can_waive": can_waive,
                "waived": False,
                "waiver_reason": "",
            },
            deep=True,
        )
        _append_unique(issues, seen_keys, issue)

    issues = _apply_waivers(issues, waivers)
    active = [issue for issue in issues if not issue.waived]
    return FinalComplianceReport(
        draft_hash=draft_hash(draft),
        generated_at=datetime.now(timezone.utc).isoformat(),
        issues=issues,
        blocking_count=sum(
            issue.severity == ComplianceSeverity.MUST_FIX for issue in active
        ),
        suggestion_count=sum(
            issue.severity == ComplianceSeverity.SUGGESTION for issue in active
        ),
        confirmation_count=sum(
            issue.severity == ComplianceSeverity.CONFIRMATION for issue in active
        ),
    )
