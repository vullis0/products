"""Deterministic identity redaction for model-bound intake text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


PATTERNS = {
    "IDCARD": re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\d)"),
    "PHONE": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "EMAIL": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
}

_CONTROLLED_FIELDS = {
    "applicant": "NAME",
    "name": "NAME",
    "address": "ADDRESS",
    "idcard": "IDCARD",
    "phone": "PHONE",
    "email": "EMAIL",
}


@dataclass(frozen=True)
class RedactionSpan:
    original_start: int
    original_end: int
    redacted_start: int
    redacted_end: int
    placeholder: str


@dataclass(frozen=True)
class RedactionResult:
    text: str
    mapping: dict[str, str]
    fields: dict[str, list[str]]
    spans: tuple[RedactionSpan, ...] = ()

    def to_redacted_offset(self, offset: int, end: bool = False) -> int:
        delta = 0
        for span in self.spans:
            if offset < span.original_start:
                break
            if offset <= span.original_end:
                if offset == span.original_start:
                    return span.redacted_start
                if offset == span.original_end or end:
                    return span.redacted_end
                return span.redacted_start
            delta += (span.redacted_end - span.redacted_start) - (
                span.original_end - span.original_start
            )
        return offset + delta


def _values(value: Any) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, (list, tuple, set)) else [value]
    return [str(item).strip() for item in values if str(item).strip()]


def redact(
    text: str, identity_fields: dict[str, Any] | None = None
) -> RedactionResult:
    source = str(text or "")
    candidates: dict[str, set[str]] = {kind: set() for kind in PATTERNS}
    for kind, pattern in PATTERNS.items():
        candidates[kind].update(match.group(0) for match in pattern.finditer(source))
    for field, value in (identity_fields or {}).items():
        kind = _CONTROLLED_FIELDS.get(str(field).lower())
        if not kind:
            continue
        candidates.setdefault(kind, set()).update(
            item for item in _values(value) if item in source
        )

    numbered: dict[str, dict[str, str]] = {}
    for kind, raw_values in candidates.items():
        ordered = sorted(raw_values, key=lambda value: (source.find(value), -len(value), value))
        numbered[kind] = {
            value: f"<{kind}_{index}>" for index, value in enumerate(ordered, 1)
        }

    replacements = [
        (raw, placeholder, kind)
        for kind, values in numbered.items()
        for raw, placeholder in values.items()
    ]
    occurrences = []
    for raw, placeholder, kind in replacements:
        occurrences.extend(
            (match.start(), match.end(), raw, placeholder, kind)
            for match in re.finditer(re.escape(raw), source)
        )
    occurrences.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    selected = []
    cursor = -1
    for occurrence in occurrences:
        if occurrence[0] < cursor:
            continue
        selected.append(occurrence)
        cursor = occurrence[1]

    pieces: list[str] = []
    mapping: dict[str, str] = {}
    fields: dict[str, list[str]] = {}
    spans: list[RedactionSpan] = []
    source_cursor = 0
    redacted_cursor = 0
    for start, end, raw, placeholder, kind in selected:
        prefix = source[source_cursor:start]
        pieces.append(prefix)
        redacted_cursor += len(prefix)
        replacement_start = redacted_cursor
        pieces.append(placeholder)
        redacted_cursor += len(placeholder)
        spans.append(
            RedactionSpan(
                original_start=start,
                original_end=end,
                redacted_start=replacement_start,
                redacted_end=redacted_cursor,
                placeholder=placeholder,
            )
        )
        mapping[placeholder] = raw
        if raw not in fields.setdefault(kind, []):
            fields[kind].append(raw)
        source_cursor = end
    pieces.append(source[source_cursor:])
    fields = {
        kind: sorted(values, key=source.find) for kind, values in sorted(fields.items())
    }
    return RedactionResult(
        text="".join(pieces), mapping=mapping, fields=fields, spans=tuple(spans)
    )


def restore(text: str, mapping: dict[str, str]) -> str:
    restored = str(text or "")
    for placeholder in sorted(mapping, key=len, reverse=True):
        restored = restored.replace(placeholder, mapping[placeholder])
    return restored
