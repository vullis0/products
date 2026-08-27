"""
Citation traceability utilities — the enforcement layer for provenance.

The draft body carries ``[[cite:<id>]]`` markers. These functions:
  * expand markers for internal/audit views when needed,
  * validate that formal renderers can remove markers from filing prose,
  * build a "References" list from a draft's ``references`` field,
  * validate that a draft only cites citations that actually exist
    (the LLM is contractually forbidden from inventing sources),
  * render the citation prompt block injected into the final-draft stage.

Because every Citation carries a local ``snapshot_path`` and ``retrieved_at``,
provenance survives link rot: even if the CNIPA url dies, the reviewer can
open the saved HTML snapshot captured at retrieval time.
"""

from __future__ import annotations

import re
from typing import Iterable

from app.models import Citation

CITE_RE = re.compile(r"\[\[cite:([A-Za-z0-9_\-]+)\]\]")


def find_cited_ids(text: str) -> list[str]:
    """Return citation ids referenced by [[cite:id]] markers, in order."""
    seen: list[str] = []
    for m in CITE_RE.finditer(text or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def validate_draft_citations(
    body_texts: Iterable[str],
    reference_ids: Iterable[str],
    known: dict[str, Citation],
) -> list[str]:
    """Return a list of provenance violations (empty = clean).

    Enforces the data contract: every [[cite:id]] in the body and every id
    in ``references`` must resolve to a real Citation. This is what stops the
    old failure mode where the final draft "described" sources the system had
    no record of.
    """
    problems: list[str] = []
    known_ids = set(known)

    body_ids: set[str] = set()
    for t in body_texts:
        body_ids.update(find_cited_ids(t))

    for cid in body_ids:
        if cid not in known_ids:
            problems.append(f"正文引用了不存在的来源 [[cite:{cid}]]")

    for cid in reference_ids:
        if cid not in known_ids:
            problems.append(f"references 列出了不存在的来源 {cid}")

    # Body cites something not declared in references (weak, but flag it).
    declared = set(reference_ids)
    for cid in body_ids:
        if cid in known_ids and cid not in declared:
            problems.append(f"正文引用 {cid} 但未列入 references")

    return problems


def neutralize_unknown_cites(text: str, known: dict[str, Citation]) -> str:
    """Replace any [[cite:id]] whose id is NOT a real Citation with a visible
    review flag, so a fabricated provenance can never render as a real cite
    chip. Real markers are left untouched. Anti-fabrication defense-in-depth:
    the generator is told to only cite the given list, but if it slips, the
    fake reference is surfaced for human check rather than shown as legit."""
    def repl(m: "re.Match") -> str:
        cid = m.group(1)
        return m.group(0) if cid in known else "［待核对：引用来源不存在，请人工核对］"
    return CITE_RE.sub(repl, text or "")


def _label(cit: Citation) -> str:
    """Short inline label: publication number (or title fallback)."""
    return cit.publication_number or cit.title or cit.id


def expand_markers_markdown(text: str, known: dict[str, Citation]) -> str:
    """Replace [[cite:id]] with a markdown link to the source url.

    Falls back to the snapshot path when the live url is missing.
    """
    def repl(m: re.Match) -> str:
        cid = m.group(1)
        cit = known.get(cid)
        if cit is None:
            return f"[未知来源:{cid}]"
        target = cit.url or cit.snapshot_path or ""
        label = _label(cit)
        return f"[{label}]({target})" if target else label

    return CITE_RE.sub(repl, text or "")


def strip_markers(text: str, known: dict[str, Citation]) -> str:
    """Replace [[cite:id]] with plain publication number (for docx body)."""
    def repl(m: re.Match) -> str:
        cid = m.group(1)
        cit = known.get(cid)
        return _label(cit) if cit else f"[未知来源:{cid}]"

    return CITE_RE.sub(repl, text or "")


def build_reference_entries(
    reference_ids: Iterable[str], known: dict[str, Citation]
) -> list[dict]:
    """Build structured "References" entries for rendering.

    Each entry keeps url + snapshot + retrieval time so the rendered list is
    fully traceable and link-rot resistant.
    """
    entries: list[dict] = []
    for i, cid in enumerate(reference_ids, start=1):
        cit = known.get(cid)
        if cit is None:
            entries.append({"index": i, "label": f"[未知来源:{cid}]"})
            continue
        entries.append(
            {
                "index": i,
                "id": cit.id,
                "label": _label(cit),
                "title": cit.title,
                "publication_number": cit.publication_number,
                "url": cit.url,
                "snapshot_path": cit.snapshot_path,
                "retrieved_at": cit.retrieved_at,
            }
        )
    return entries


def render_references_markdown(
    reference_ids: Iterable[str], known: dict[str, Citation]
) -> str:
    """Render a markdown "对比文献 / References" section."""
    entries = build_reference_entries(reference_ids, known)
    if not entries:
        return ""
    lines = ["## 对比文献（可溯源）", ""]
    for e in entries:
        parts = [f"{e['index']}. **{e['label']}**"]
        if e.get("title"):
            parts.append(e["title"])
        lines.append(" — ".join(parts))
        if e.get("url"):
            lines.append(f"   - 原文: {e['url']}")
        if e.get("snapshot_path"):
            lines.append(f"   - 本地快照: {e['snapshot_path']}")
        if e.get("retrieved_at"):
            lines.append(f"   - 检索时间: {e['retrieved_at']}")
    return "\n".join(lines)


def build_citation_prompt_block(citations: list[Citation]) -> str:
    """The block injected into the final-draft prompt.

    Lists the ONLY sources the LLM is allowed to cite, by id. This is how we
    make provenance a contract instead of relying on the model's memory.
    """
    if not citations:
        return (
            "可用对比文献：无。请勿在正文中虚构任何在先专利来源，"
            "背景技术只描述公知常识。"
        )
    lines = [
        "可用对比文献清单（你只能引用下列来源，用 [[cite:<id>]] 标记，"
        "禁止虚构公开号或来源）：",
        "",
    ]
    for c in citations:
        lines.append(
            f"- id={c.id} | 公开号={c.publication_number or '未知'} | "
            f"标题={c.title or '未知'}"
        )
        if c.abstract:
            lines.append(f"    摘要: {c.abstract[:200]}")
    lines.append(
        "\n引用规则：凡引用在先专利处，必须写成 [[cite:<id>]]，"
        "并把用到的 id 汇总进 references 字段。不得引用清单外的任何来源。"
    )
    return "\n".join(lines)
