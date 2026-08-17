"""Normalize model-produced case context without inferring business semantics.

Entity recognition and reference resolution belong to the structure model's
single response.  This module only keeps that response internally consistent
and projects referenced entity names into search tags.  It never rewrites the
applicant's request text or guesses an entity from wording patterns.
"""

from __future__ import annotations

import json
from typing import Any


def _normalize_entities(value: Any) -> list[dict[str, Any]]:
    raw_entities = value if isinstance(value, list) else []
    entities = []
    for raw in raw_entities:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("canonical_name") or "").strip()
        kind = str(raw.get("type") or "matter").strip()
        if not name:
            continue
        aliases = [
            str(item).strip()
            for item in raw.get("aliases") or []
            if str(item).strip()
        ]
        entities.append(
            {
                "context_id": str(raw.get("context_id") or f"CTX{len(entities) + 1}"),
                "type": kind,
                "canonical_name": name,
                "aliases": list(dict.fromkeys(aliases)),
                "source_field": str(raw.get("source_field") or "purpose"),
                "source_text": str(raw.get("source_text") or ""),
                "confidence": float(raw.get("confidence", 0.8)),
                "ambiguity": [str(item) for item in raw.get("ambiguity") or []],
            }
        )
    return entities


def _resolve_item(item: dict[str, Any], entities: list[dict[str, Any]]) -> None:
    raw = str(item.get("raw_quote") or "")
    refs = [str(value) for value in item.get("context_refs") or [] if str(value)]
    intent = item.setdefault("search_intent", {})
    item["normalized_request"] = raw
    item["context_refs"] = refs

    if refs:
        names = [
            entity["canonical_name"]
            for entity in entities
            if entity["context_id"] in refs
        ]
        subjects = [str(value) for value in intent.get("subjects") or [] if str(value)]
        intent["subjects"] = list(dict.fromkeys(names + subjects))
        variants = [str(value) for value in intent.get("query_variants") or [] if str(value)]
        item["search_intent"]["query_variants"] = list(
            dict.fromkeys([raw] + names + variants)
        )


def enrich_structure(data: Any) -> Any:
    """Return ``data`` enriched with context entities and resolved child requests."""
    if not isinstance(data, dict):
        return data
    context = data.get("case_context") if isinstance(data.get("case_context"), dict) else {}
    entities = _normalize_entities(context.get("entities"))
    data["case_context"] = {
        "entities": entities,
        "ambiguity": [str(item) for item in context.get("ambiguity") or []],
    }
    for group in data.get("groups") or []:
        if not isinstance(group, dict):
            continue
        for item in group.get("items") or []:
            if isinstance(item, dict):
                _resolve_item(item, entities)
    return data


def item_judgement_context(conn, case_id: str, item_no: int) -> dict[str, Any]:
    """Return only case-context entities explicitly referenced by one item."""
    if item_no < 1:
        return {"entities": [], "ambiguity": []}
    case = conn.execute(
        "SELECT context_json FROM cases WHERE id=?", (case_id,)
    ).fetchone()
    if not case:
        return {"entities": [], "ambiguity": []}
    try:
        context = json.loads(case["context_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        context = {}
    if not isinstance(context, dict):
        context = {}

    item = conn.execute(
        """SELECT ri.context_refs_json
             FROM request_items ri
             JOIN request_groups rg
               ON rg.id=ri.group_id AND rg.case_id=ri.case_id
            WHERE ri.case_id=? AND ri.is_current=1 AND rg.is_current=1
            ORDER BY rg.source_order,ri.item_order
            LIMIT 1 OFFSET ?""",
        (case_id, item_no - 1),
    ).fetchone()
    try:
        refs = json.loads((item["context_refs_json"] if item else "") or "[]")
    except (TypeError, json.JSONDecodeError):
        refs = []
    ref_ids = {
        str(value).strip() for value in refs if str(value).strip()
    } if isinstance(refs, list) else set()

    entities = []
    for raw in context.get("entities") or []:
        if not isinstance(raw, dict):
            continue
        context_id = str(raw.get("context_id") or "").strip()
        name = str(raw.get("canonical_name") or "").strip()
        if context_id not in ref_ids or not name:
            continue
        entities.append({
            "context_id": context_id,
            "type": str(raw.get("type") or "matter").strip(),
            "canonical_name": name,
            "aliases": list(dict.fromkeys(
                str(value).strip()
                for value in (raw.get("aliases") or [])
                if str(value).strip()
            )),
            "source_field": str(raw.get("source_field") or "").strip(),
            "source_text": str(raw.get("source_text") or "").strip(),
        })
    ambiguity = context.get("ambiguity") or []
    return {
        "entities": entities,
        "ambiguity": [
            str(value).strip() for value in ambiguity if str(value).strip()
        ] if isinstance(ambiguity, list) else [],
    }
