"""Deterministic paragraph shaping for Chinese patent specification prose.

The structured final draft stores major specification sections as strings.
Models sometimes return a whole section without blank lines, even when it
contains several independently numberable technical points.  This module only
inserts paragraph boundaries already implied by punctuation and point markers;
it never rewrites or invents technical content.
"""

from __future__ import annotations

import re


_STRONG_SENTENCE_START = re.compile(
    r"(?<=[。！？])(?=(?:"
    r"为(?:解决|实现|达到|克服)|"
    r"本发明(?:还|进一步|同时|另一方面|又)|"
    r"进一步地|更进一步地|优选地|较佳地|具体地|"
    r"作为(?:一种|优选|进一步|对上述|本发明)|"
    r"现有技术|然而|但是|因此|鉴于此|"
    r"实施例\s*\d*|在本实施例中|"
    r"步骤\s*S?\d+\s*[、，,:：]|S\d+\s*[、，,:：]|"
    r"[\u3400-\u9fffA-Za-z0-9]{1,24}(?:模块|单元|组件|机构)\s*[，,]"
    r"))"
)

_POINT_AFTER_DELIMITER = re.compile(
    r"(?<=[：；;])(?=(?:"
    r"步骤\s*S?\d+\s*[、，,:：]|"
    r"S\d+\s*[、，,:：]|"
    r"[（(]\s*\d+\s*[）)]|"
    r"[\u3400-\u9fffA-Za-z0-9]{1,24}(?:模块|单元|组件|机构)\s*[，,]"
    r"))"
)

def split_filing_paragraphs(text: str) -> list[str]:
    """Split prose into independently numberable paragraphs without rewriting it."""
    value = re.sub(r"[ \t]*\n[ \t]*", "", (text or "").strip())
    if not value:
        return []
    marked = _STRONG_SENTENCE_START.sub("\n\n", value)
    marked = _POINT_AFTER_DELIMITER.sub("\n\n", marked)
    output: list[str] = []
    for part in re.split(r"\n\s*\n", marked):
        part = part.strip()
        if part:
            output.append(part)
    return output


def _is_structured_block(block: str) -> bool:
    lines = block.splitlines()
    if "$$" in block:
        return True
    return any(
        "|" in lines[index]
        and bool(re.fullmatch(r"\s*\|?[\s:|-]+\|[\s:|-]*", lines[index + 1] or ""))
        for index in range(len(lines) - 1)
    )


def normalize_filing_text(text: str) -> str:
    """Return canonical double-newline-separated filing prose for persistence."""
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        return ""
    output: list[str] = []
    for block in re.split(r"\n[ \t]*\n+", value):
        block = block.strip()
        if not block:
            continue
        if _is_structured_block(block):
            output.append(block)
        else:
            output.extend(split_filing_paragraphs(block))
    return "\n\n".join(output)
