"""
Public patent URL helpers.

AnySearch returns internal Patsnap analytics URLs (analytics.patsnap.com/…)
that require a login — useless for provenance. But the publication number is
reliable, and Google Patents exposes a public, clickable page for any
publication number (CN/US/EP/…). We derive that public URL so every citation
links somewhere the reviewer can actually open.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any


def normalize_pub(pub: str) -> str:
    """Uppercase, strip spaces/punctuation from a publication number."""
    return re.sub(r"[^A-Z0-9]", "", (pub or "").upper())


def public_patent_url(pub: str, lang: str = "zh") -> str:
    """Public, in-browser-openable URL for a publication number.

    - **CN 专利 → 国家知识产权局公布公告站** ``http://epub.cnipa.gov.cn/patent/CN…``：
      官方一手源、**国内可直接访问**（Google Patents 在国内常打不开）。
    - 其他（US/EP/WO/…）→ Google Patents（国知局站不覆盖境外专利）。
    Returns "" when no usable publication number is available.
    """
    n = normalize_pub(pub)
    if not n:
        return ""
    if n.startswith("CN"):
        return f"http://epub.cnipa.gov.cn/patent/{n}"
    return f"https://patents.google.com/patent/{n}/{lang}"


def candidate_fulltext_urls(pub: str) -> list[str]:
    """URLs to try (in order) when fetching a patent's full text.

    Google Patents indexes most published patents; the language segment can
    matter, so try zh then en. Very new applications may not be indexed at
    all — the caller degrades to the abstract when every candidate fails.
    """
    n = normalize_pub(pub)
    if not n:
        return []
    return [
        f"https://patents.google.com/patent/{n}/zh",
        f"https://patents.google.com/patent/{n}/en",
    ]


def lens_patent_url(pub: str) -> str:
    """Public Lens record URL used for original-language CN bibliography."""
    n = normalize_pub(pub)
    m = re.fullmatch(r"([A-Z]{2})(\d+)([A-Z]\d?)?", n)
    if not m:
        return ""
    country, number, kind = m.groups()
    return f"https://www.lens.org/lens/patent/{country}_{number}_{kind or 'A'}"


def _first_language_text(value: Any, language: str = "zh") -> str:
    if not isinstance(value, dict):
        return ""
    candidates = value.get(language)
    if not isinstance(candidates, list):
        return ""
    for item in candidates:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            text = item["text"].strip()
            if text:
                return text
    return ""


def parse_lens_patent_record(payload: dict) -> dict[str, str]:
    """Extract original Chinese title/abstract from Lens' public record JSON."""
    try:
        document = payload["frontPageModel"]["patentViewModel"]["document"]
    except (KeyError, TypeError):
        return {"title": "", "abstract": ""}
    return {
        "title": _first_language_text(document.get("title"), "zh"),
        "abstract": _first_language_text(document.get("abstract"), "zh"),
    }


class _GooglePatentHTMLParser(HTMLParser):
    """Small structured parser for Google Patents' stable itemprop sections."""

    _SECTIONS = {"abstract", "description", "claims"}
    _BREAK_TAGS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "claim-text"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.active = ""
        self.section_depth = 0
        self.parts: dict[str, list[str]] = {name: [] for name in self._SECTIONS}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "meta" and values.get("name", "").lower() == "dc.title":
            self.title = html.unescape(values.get("content", "")).strip()
        if tag.lower() == "section":
            if self.active:
                self.section_depth += 1
            else:
                itemprop = values.get("itemprop", "").lower()
                if itemprop in self._SECTIONS:
                    self.active = itemprop
                    self.section_depth = 1
        if self.active and tag.lower() in self._BREAK_TAGS:
            self.parts[self.active].append("\n")

    def handle_endtag(self, tag: str) -> None:
        if not self.active:
            return
        if tag.lower() in self._BREAK_TAGS:
            self.parts[self.active].append("\n")
        if tag.lower() == "section":
            self.section_depth -= 1
            if self.section_depth <= 0:
                self.active = ""
                self.section_depth = 0

    def handle_data(self, data: str) -> None:
        if self.active and data:
            self.parts[self.active].append(data)


def _clean_html_text(parts: list[str]) -> str:
    text = html.unescape("".join(parts)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def parse_google_patent_html(source: str) -> dict[str, str]:
    """Turn a Google Patents detail HTML page into Chinese bibliography/body."""
    parser = _GooglePatentHTMLParser()
    try:
        parser.feed(source or "")
    except Exception:
        return {"title": "", "abstract": "", "fulltext": ""}
    abstract = _clean_html_text(parser.parts["abstract"])
    description = _clean_html_text(parser.parts["description"])
    claims = _clean_html_text(parser.parts["claims"])
    sections = []
    if abstract:
        sections.append(f"## 摘要\n{abstract}")
    if description:
        sections.append(f"## 说明书\n{description}")
    if claims:
        sections.append(f"## 权利要求书\n{claims}")
    return {
        "title": re.sub(r"\s+", " ", parser.title).strip(),
        "abstract": abstract,
        "fulltext": "\n\n".join(sections).strip(),
    }


def parse_google_patent_markdown(source: str) -> dict[str, str]:
    """Extract bibliography/body from AnySearch's Google Patents Markdown."""
    text = source or ""
    title = ""
    first = re.search(
        r"(?m)^#\s+(.+?)\s+-\s+Google Patents(?=\s|[^A-Za-z]|$)",
        text,
    )
    if first:
        title = re.sub(r"^[A-Z]{2}\d+[A-Z]\d?\s+-\s+", "", first.group(1)).strip()
    abstract = ""
    abstract_match = re.search(
        r"(?ims)^#{1,3}\s*Abstract\s*$\s*(.*?)(?=^#{1,3}\s*(?:Description|Claims)\b)",
        text,
    )
    if abstract_match:
        abstract = re.sub(r"\s+", " ", abstract_match.group(1)).strip()
    return {
        "title": title,
        "abstract": abstract,
        "fulltext": clean_patent_fulltext(text),
    }


# Google Patents serves the official publication PDF from this bucket; for a CN
# patent it is the clean, Chinese-language original — far better to show the
# reviewer than machine-translated extracted text.
_PDF_RE = re.compile(
    r"https?://patentimages\.storage\.googleapis\.com/[^\s()\"'<>]+?\.pdf",
    re.IGNORECASE,
)


def extract_pdf_url(markdown_or_text: str) -> str:
    """Pull the official publication PDF link out of extracted page text.

    The Google Patents page (fetched as Markdown via AnySearch extract) carries
    a ``[Download PDF](https://patentimages.storage.googleapis.com/…/CNxxxx.pdf)``
    link. Return the first such URL, or "" if none is present.
    """
    if not markdown_or_text:
        return ""
    m = _PDF_RE.search(markdown_or_text)
    return m.group(0) if m else ""


# The extracted Markdown wraps the real patent body in noise: it leads with
# navigation + an ``## Info`` metadata dump (dozens of publication-number
# variants, classifications, landscapes) and trails with family/citation tables
# and legal events. The readable content is the ``## Abstract`` → ``## Description``
# → ``## Claims`` span. These markers bound it.
_ABSTRACT_RE = re.compile(r"(?im)^#{1,3}\s*(?:abstract\b|摘要\s*$)")
# 有无「实质正文」的判据：Google Patents 页至少要有 Abstract/Description/Claims 之一。
# 外观设计专利（公开号末尾 S）与未公开全文的专利只会返回一堆样板（号码/链接），
# 没有这些小节 —— 那不是全文，别拿去比对（否则模型只能凭标题脑补 = 幻觉）。
_BODY_SECTION_RE = re.compile(
    r"(?im)^#{1,3}\s*(?:abstract|description|claims)\b|"
    r"^#{1,3}\s*(?:摘要|说明书|权利要求书)\s*$"
)
_TRAILER_MARKERS = (
    "## Priority Applications",
    "## Applications Claiming Priority",
    "## Publications",
    "# Family",
    "## Family Applications",
    "## Families Citing",
    "## Country Status",
    "## Cited By",
    "## Citations",
    "## Patent Citations",
    "## Non-Patent Citations",
    "## Similar Documents",
    "## Legal Events",
)


def has_patent_substance(text: str) -> bool:
    """True if ``text`` carries real patent body (Abstract/Description/Claims),
    not just Google-Patents boilerplate. Use to reject design patents (号 末尾 S)
    and unindexed patents whose page has no readable content."""
    if not text or not _BODY_SECTION_RE.search(text):
        return False
    return len(clean_patent_fulltext(text)) >= 200


def clean_patent_fulltext(text: str) -> str:
    """Trim Google-Patents extract noise down to the readable patent body.

    Keeps ``## Abstract`` + ``## Description`` + ``## Claims``; drops the leading
    Info/Links/Images/Classifications/Landscapes metadata and the trailing
    family/citation/legal-events tables. Idempotent — re-cleaning already-clean
    text is a no-op. Returns ``""`` when the page has NO body section at all
    (pure boilerplate — e.g. a design patent), so callers don't mistake metadata
    for full text and fabricate a comparison against it.
    """
    if not text:
        return text
    if not _BODY_SECTION_RE.search(text):
        return ""                       # 纯样板页（无 Abstract/Description/Claims）→ 视为无全文
    m = _ABSTRACT_RE.search(text)
    body = text[m.start():] if m else text
    cut = len(body)
    for marker in _TRAILER_MARKERS:
        i = body.find(marker)
        if i != -1:
            cut = min(cut, i)
    cleaned = body[:cut].strip()
    return cleaned or text.strip()
