"""Manual search and selection of locally indexed government information."""

from __future__ import annotations

import json
import re
from typing import Any

from . import db, rag


PUBLIC_KINDS = {"gov", "web"}
SOURCE_NAME = "公开网站库"
MAX_SEARCH_KEYWORDS = 8


def _load_list(value: str) -> list:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        parsed = []
    return parsed if isinstance(parsed, list) else []


def _relevance(value: Any) -> int:
    try:
        score = float(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, round(score * 100 if score <= 1 else score)))


def _public_source_metadata(conn, kb_ids: list[int]) -> dict[int, dict]:
    ids = list(dict.fromkeys(int(value) for value in kb_ids if value))
    if not ids:
        return {}
    db.attach_vectors(conn)
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""SELECT ki.id AS kb_id,pis.id AS public_source_id,
                   pis.name AS public_source_name,
                   pid.navigation_path AS article_navigation_path,
                   pis.url AS column_url
              FROM kb_items ki
              LEFT JOIN public_info_documents pid
                ON pid.kb_id=ki.id AND pid.active=1
              LEFT JOIN public_info_sources pis
                ON pis.id=COALESCE(ki.source_id,pid.source_id)
             WHERE ki.id IN ({placeholders})
             ORDER BY pid.id DESC""",
        ids,
    ).fetchall()
    result = {}
    for row in rows:
        kb_id = int(row["kb_id"])
        if kb_id in result or row["public_source_id"] is None:
            continue
        source_name = (row["public_source_name"] or "").strip()
        result[kb_id] = {
            "public_source_id": row["public_source_id"],
            "public_source_name": source_name,
            "navigation_path": (row["article_navigation_path"] or "").strip(),
            "column_url": row["column_url"] or "",
        }
    return result


def enrich_item_public_sources(conn, items: list[dict]) -> list[dict]:
    """Attach current column metadata to public evidence without rewriting stored evidence JSON."""
    public_hits = [
        hit
        for item in items
        for hit in (item.get("hits") or [])
        if isinstance(hit, dict)
        and hit.get("src") == SOURCE_NAME
        and hit.get("kb_id")
    ]
    metadata = _public_source_metadata(conn, [hit["kb_id"] for hit in public_hits])
    for hit in public_hits:
        hit["navigation_path"] = ""
        source = metadata.get(int(hit["kb_id"]))
        if source:
            hit.update(source)
    return items


def _search_keywords(query: str | list[str]) -> list[str]:
    if isinstance(query, str):
        values = re.split(r"\s+", query.strip())
    else:
        values = [str(value or "").strip() for value in query]
    return list(dict.fromkeys(value for value in values if value))[:MAX_SEARCH_KEYWORDS]


def _literal_hits(conn, terms: list[str], limit: int) -> list[dict]:
    """Return exact tag matches aggregated across every chunk of a document."""
    if not terms:
        return []
    db.attach_vectors(conn)
    clauses = [
        f"({db.contains_sql('kc.name')} OR {db.contains_sql('kc.text')})"
        for _ in terms
    ]
    params = [value for term in terms for value in (term, term)]
    rows = conn.execute(
        "SELECT kc.id,kc.kb_id,kc.kind,kc.seq,kc.name,kc.text "
        "FROM kb_chunks kc JOIN kb_items ki ON ki.id=kc.kb_id "
        "WHERE kc.kind IN ('gov','web') AND ki.kind IN ('gov','web') AND "
        + "(" + " OR ".join(clauses) + ")"
        + " ORDER BY kc.id DESC LIMIT 1200",
        params,
    ).fetchall()

    documents: dict[int, dict] = {}
    for row in rows:
        name = row["name"] or ""
        text = row["text"] or ""
        matched = [term for term in terms if term in name or term in text]
        if not matched:
            continue
        title_matches = [term for term in terms if term in name]
        first_match = min(terms.index(term) for term in matched)
        chunk_rank = (
            len(matched),
            len(title_matches),
            -first_match,
            sum(len(term) for term in matched),
            -(int(row["seq"] or 0)),
        )
        document = documents.setdefault(
            int(row["kb_id"]),
            {
                "kind": row["kind"],
                "matched": set(),
                "title_matched": set(),
                "chunk_id": row["id"],
                "chunk_rank": chunk_rank,
            },
        )
        document["matched"].update(matched)
        document["title_matched"].update(title_matches)
        if chunk_rank > document["chunk_rank"]:
            document["chunk_id"] = row["id"]
            document["chunk_rank"] = chunk_rank

    ranked = []
    matched_by_id = {}
    for kb_id, document in documents.items():
        matched = [term for term in terms if term in document["matched"]]
        score = (
            len(matched) * 100
            + len(document["title_matched"]) * 20
            + sum(len(term) for term in matched) / 100
        )
        ranked.append((document["chunk_id"], kb_id, document["kind"], score))
        matched_by_id[kb_id] = matched
    ranked.sort(key=lambda value: (value[3], value[1]), reverse=True)
    hits = rag._dedup_docs(conn, ranked, limit, sim=False)
    for hit in hits:
        hit["matched_keywords"] = matched_by_id.get(int(hit["kb_id"]), [])
    return hits


def search(conn, query: str | list[str], *, item_hits: list, adopted: list, limit: int = 30) -> list[dict]:
    """Search public-site title/body chunks and mark evidence already selected by the operator."""
    keywords = _search_keywords(query)
    if not keywords:
        return []
    semantic_query = " ".join(keywords)

    adopted_keys = {value for value in adopted if isinstance(value, str)}
    selected_ids = {
        hit.get("kb_id")
        for hit in item_hits
        if isinstance(hit, dict)
        and hit.get("src") == SOURCE_NAME
        and f"{SOURCE_NAME}|{hit.get('t', '')}" in adopted_keys
    }
    candidates = []
    seen = set()
    for hit in [
        *_literal_hits(conn, keywords, limit),
        *rag.retrieve_kb(conn, semantic_query, k=limit, kinds=PUBLIC_KINDS),
    ]:
        if hit["kb_id"] in seen:
            continue
        seen.add(hit["kb_id"])
        candidates.append(hit)
        if len(candidates) >= limit:
            break

    results = []
    source_metadata = _public_source_metadata(
        conn, [hit["kb_id"] for hit in candidates]
    )
    for hit in candidates:
        source = hit.get("source_agency") or hit.get("meta") or hit.get("category") or "政府公开网站"
        result = {
            "id": hit["kb_id"],
            "source_chunk_id": hit.get("source_chunk_id"),
            "title": hit.get("name") or "未命名公开信息",
            "excerpt": (hit.get("excerpt") or "")[:1600],
            "source": source,
            "category": hit.get("category") or "",
            "published_at": hit.get("published_at") or "",
            "url": hit.get("url") or "",
            "match_scope": hit.get("match_scope") or "",
            "matched_keywords": hit.get("matched_keywords") or [],
            "relevance": _relevance(hit.get("score")),
            "already_selected": hit["kb_id"] in selected_ids,
        }
        result.update(source_metadata.get(int(hit["kb_id"]), {}))
        results.append(result)
    return results


def bind_to_item(conn, case_id: str, no: int, kb_id: int, source_chunk_id: int | None) -> dict:
    """Add a validated public-site result to an item and adopt it as operator-selected evidence."""
    item = conn.execute(
        "SELECT hits,adopted,attach FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        raise LookupError("申请事项不存在")

    row = conn.execute(
        "SELECT * FROM kb_items WHERE id=? AND kind IN ('gov','web')",
        (kb_id,),
    ).fetchone()
    if not row:
        raise LookupError("政府公开信息不存在")

    db.attach_vectors(conn)
    if source_chunk_id is not None:
        chunk = conn.execute(
            "SELECT id,seq,text FROM kb_chunks WHERE id=? AND kb_id=? AND kind IN ('gov','web')",
            (source_chunk_id, kb_id),
        ).fetchone()
    else:
        chunk = conn.execute(
            "SELECT id,seq,text FROM kb_chunks WHERE kb_id=? AND kind IN ('gov','web') ORDER BY seq,id LIMIT 1",
            (kb_id,),
        ).fetchone()
    if not chunk:
        raise LookupError("政府公开信息正文不存在")

    agency, legacy_published_at = rag._source_meta(row["meta"] or "")
    published_at = row["published_at"] or legacy_published_at
    source = agency or row["meta"] or row["category"] or "政府公开网站"
    source_label = f"{source}·{published_at}" if published_at and published_at not in source else source
    source_metadata = _public_source_metadata(conn, [row["id"]]).get(int(row["id"]), {})
    excerpt = chunk["text"] or ""
    title_only = excerpt.strip() == (row["name"] or "").strip()
    hit = {
        "src": SOURCE_NAME,
        "t": row["name"],
        "kb_id": row["id"],
        "d": f"{source_label}，经办人手动检索选定",
        "from": source_label,
        "url": row["url"] or "",
        "source_document_id": str(row["id"]),
        "source_chunk_id": str(chunk["id"]),
        "excerpt": excerpt[:1600],
        "match_scope": "title" if title_only else "body",
        "published_at": published_at,
        "crawled_at": row["crawled_at"] or "",
        "operator_selected": True,
        "manual_added": True,
    }
    hit.update(source_metadata)

    hits = _load_list(item["hits"])
    key = f"{SOURCE_NAME}|{row['name']}"
    matching_index = next(
        (
            index for index, value in enumerate(hits)
            if isinstance(value, dict)
            and (value.get("kb_id") == row["id"] or f"{value.get('src', '')}|{value.get('t', '')}" == key)
        ),
        None,
    )
    if matching_index is None:
        hits.append(hit)
    else:
        hit = {**hits[matching_index], **hit}
        hits[matching_index] = hit
        hits = [
            value for index, value in enumerate(hits)
            if index == matching_index
            or not (
                isinstance(value, dict)
                and f"{value.get('src', '')}|{value.get('t', '')}" == key
            )
        ]

    adopted = list(dict.fromkeys([*_load_list(item["adopted"]), key]))
    attachments = _load_list(item["attach"])
    conn.execute(
        "UPDATE case_items SET hits=?,adopted=?,confirmed=0 WHERE case_id=? AND no=?",
        (
            json.dumps(hits, ensure_ascii=False),
            json.dumps(adopted, ensure_ascii=False),
            case_id,
            no,
        ),
    )
    return {
        "hit": hit,
        "hits": hits,
        "adopted": adopted,
        "attach": attachments,
        "confirmed": False,
    }
