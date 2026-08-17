"""Structured local retrieval with immutable evidence snapshots."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from . import rag


QUERY_FIELDS = (
    "exact_phrases", "document_names", "subjects", "agencies", "locations",
    "time_ranges", "document_numbers", "synonyms", "negative_terms", "query_variants",
)


class SearchError(ValueError):
    pass


class ItemNotFound(SearchError):
    pass


class EvidenceNotFound(SearchError):
    pass


class InvalidQuery(SearchError):
    pass


@dataclass(frozen=True)
class SearchResult:
    run_id: str
    evidence: list[dict[str, Any]]
    query_version: int
    index_version: str


def _item(conn, item_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM request_items WHERE id=? AND is_current=1", (item_id,)
    ).fetchone()
    if not row:
        raise ItemNotFound("申请子项不存在")
    return dict(row)


def _strings(value: Any) -> list[str]:
    values = value if isinstance(value, list) else ([value] if value else [])
    cleaned = []
    for item in values:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def normalize_query(query: dict[str, Any]) -> dict[str, list[str]]:
    if not isinstance(query, dict):
        raise InvalidQuery("检索意图必须是对象")
    return {field: _strings(query.get(field)) for field in QUERY_FIELDS}


def _query_row(conn, item_id: str):
    return conn.execute(
        "SELECT * FROM search_queries WHERE item_id=? AND is_current=1", (item_id,)
    ).fetchone()


def save_query(
    conn, item_id: str, query: dict[str, Any], actor: str
) -> dict[str, Any]:
    _item(conn, item_id)
    normalized = normalize_query(query)
    encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    current = _query_row(conn, item_id)
    if current and current["query_json"] == encoded:
        return {
            **normalized, "id": current["id"], "version": current["version"],
            "changed": False,
        }
    version = (current["version"] + 1) if current else 1
    if current:
        conn.execute("UPDATE search_queries SET is_current=0 WHERE id=?", (current["id"],))
    query_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO search_queries(
             id,item_id,query_json,version,is_current,updated_by
           ) VALUES(?,?,?,?,1,?)""",
        (query_id, item_id, encoded, version, actor),
    )
    conn.commit()
    return {**normalized, "id": query_id, "version": version, "changed": True}


def get_query(conn, item_id: str) -> dict[str, Any] | None:
    current = _query_row(conn, item_id)
    if not current:
        return None
    return {
        **json.loads(current["query_json"]),
        "id": current["id"],
        "version": current["version"],
    }


def _default_query(item: dict[str, Any]) -> dict[str, list[str]]:
    return normalize_query(
        {
            "exact_phrases": [item["normalized_request"] or item["raw_quote"]],
            "document_names": [],
            "subjects": [item["requested_object"]],
            "agencies": [item["agency_hint"]],
            "locations": [item["location_hint"]],
            "time_ranges": [item["time_range"]],
            "document_numbers": [item["document_number"]],
            "synonyms": [],
            "negative_terms": [],
            "query_variants": [item["raw_quote"]],
        }
    )


def _variants(query: dict[str, list[str]], item: dict[str, Any]) -> list[str]:
    values = []
    for field in (
        "document_numbers", "document_names", "exact_phrases", "query_variants",
        "subjects", "synonyms",
    ):
        values.extend(query[field])
    combined = " ".join(
        query["agencies"] + query["locations"] + query["time_ranges"] + query["subjects"]
    ).strip()
    if combined:
        values.append(combined)
    if not values:
        values.append(item["normalized_request"] or item["raw_quote"])
    return list(dict.fromkeys(value for value in values if value))


def _matches_filters(hit: dict[str, Any], query: dict[str, list[str]]) -> bool:
    haystack = " ".join(
        str(hit.get(field) or "")
        for field in ("name", "excerpt", "meta", "source_agency", "published_at", "category")
    )
    if any(term in haystack for term in query["negative_terms"]):
        return False
    for field in ("agencies", "locations", "time_ranges"):
        if query[field] and not any(value in haystack for value in query[field]):
            return False
    return True


def _fused_hits(
    conn,
    query: dict[str, list[str]],
    item: dict[str, Any],
    *,
    shared_owner: str | None = None,
) -> list[dict]:
    fused: dict[tuple[str, str, str], dict[str, Any]] = {}
    for variant in _variants(query, item):
        for rank, hit in enumerate(
            rag.retrieve_kb(conn, variant, k=20, shared_owner=shared_owner), 1
        ):
            if not _matches_filters(hit, query):
                continue
            key = (
                hit["source_document_id"], hit["source_chunk_id"], hit["content_hash"]
            )
            entry = fused.setdefault(key, {**hit, "fusion_score": 0.0})
            entry["fusion_score"] += 1.0 / (60 + rank)
            exact_values = query["document_numbers"] + query["document_names"] + query[
                "exact_phrases"
            ]
            if any(value and value in (hit.get("name") or "") for value in exact_values):
                entry["fusion_score"] += 1.0
    return sorted(
        fused.values(), key=lambda hit: (-hit["fusion_score"], hit["source_document_id"])
    )


def _snapshot(row) -> dict[str, Any]:
    result = dict(row)
    result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
    return result


def run(
    conn,
    item_id: str,
    actor: str,
    *,
    shared_owner: str | None = None,
) -> SearchResult:
    item = _item(conn, item_id)
    query = get_query(conn, item_id)
    if query is None:
        query = save_query(conn, item_id, _default_query(item), actor)
    normalized = {field: query[field] for field in QUERY_FIELDS}
    variants = _variants(normalized, item)
    index_version = rag.kb_index_version(conn)
    run_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO search_runs(
             id,item_id,query_id,query_version,actor,status,result_count,
             retrieval_model,index_version
           ) VALUES(?,?,?,?,?,'RUNNING',0,'hybrid-rrf-v1',?)""",
        (run_id, item_id, query["id"], query["version"], actor, index_version),
    )
    conn.commit()
    try:
        hits = _fused_hits(
            conn, normalized, item, shared_owner=shared_owner
        )
        evidence = []
        query_text = json.dumps(variants, ensure_ascii=False, separators=(",", ":"))
        for hit in hits:
            evidence_id = str(uuid.uuid4())
            metadata = {
                "kind": hit.get("kind") or "",
                "category": hit.get("category") or "",
                "meta": hit.get("meta") or "",
                "match_scope": hit.get("match_scope") or "",
                "project_name": hit.get("project_name") or "",
                "tags": hit.get("tags") or [],
            }
            conn.execute(
                """INSERT INTO evidence_snapshots(
                     evidence_id,search_run_id,item_id,source_kind,source_document_id,
                     source_chunk_id,title,excerpt,url,source_agency,published_at,
                     crawled_at,content_hash,query_text,retrieval_score,retrieval_model,
                     index_version,metadata_json
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    evidence_id, run_id, item_id, hit["source_kind"],
                    hit["source_document_id"], hit["source_chunk_id"], hit["name"],
                    hit["excerpt"], hit.get("url") or "", hit.get("source_agency") or "",
                    hit.get("published_at") or "", hit.get("crawled_at") or "",
                    hit["content_hash"], query_text, float(hit["fusion_score"]),
                    hit.get("retrieval_model") or "hybrid-rrf-v1",
                    hit.get("index_version") or index_version,
                    json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            evidence.append(
                _snapshot(
                    conn.execute(
                        "SELECT * FROM evidence_snapshots WHERE evidence_id=?",
                        (evidence_id,),
                    ).fetchone()
                )
            )
        conn.execute(
            """UPDATE search_runs SET status='COMPLETED',result_count=?,
                 completed_at=datetime('now','localtime') WHERE id=?""",
            (len(evidence), run_id),
        )
        conn.commit()
        return SearchResult(run_id, evidence, query["version"], index_version)
    except Exception as exc:
        conn.rollback()
        conn.execute(
            """UPDATE search_runs SET status='ERROR',error=?,
                 completed_at=datetime('now','localtime') WHERE id=?""",
            (str(exc), run_id),
        )
        conn.commit()
        raise


def _snapshot_in_scope(
    conn, snapshot: dict[str, Any], shared_owner: str | None
) -> bool:
    if shared_owner is None or snapshot.get("source_kind") != "SHARED_LIBRARY":
        return True
    try:
        kb_id = int(snapshot.get("source_document_id") or 0)
    except (TypeError, ValueError):
        return False
    return bool(conn.execute(
        "SELECT 1 FROM kb_items WHERE id=? AND kind='share' AND uploaded_by=?",
        (kb_id, shared_owner),
    ).fetchone())


def _owned_snapshot(
    conn,
    item_id: str,
    evidence_id: str,
    *,
    shared_owner: str | None = None,
) -> dict[str, Any]:
    row = conn.execute(
        """SELECT * FROM evidence_snapshots
           WHERE evidence_id=? AND item_id=?""",
        (evidence_id, item_id),
    ).fetchone()
    if not row:
        raise EvidenceNotFound("证据快照不存在")
    snapshot = _snapshot(row)
    if not _snapshot_in_scope(conn, snapshot, shared_owner):
        raise EvidenceNotFound("证据快照不存在")
    return snapshot


def get_snapshot(
    conn,
    item_id: str,
    evidence_id: str,
    *,
    shared_owner: str | None = None,
) -> dict[str, Any]:
    return _owned_snapshot(
        conn, item_id, evidence_id, shared_owner=shared_owner
    )


def _latest_action(conn, item_id: str, evidence_id: str) -> str | None:
    row = conn.execute(
        """SELECT action FROM item_evidence_adoptions
           WHERE item_id=? AND evidence_id=? ORDER BY seq DESC LIMIT 1""",
        (item_id, evidence_id),
    ).fetchone()
    return row["action"] if row else None


def _adoption_event(conn, item_id: str, evidence_id: str, action: str, actor: str) -> None:
    conn.execute(
        """INSERT INTO item_evidence_adoptions(id,item_id,evidence_id,action,actor)
           VALUES(?,?,?,?,?)""",
        (str(uuid.uuid4()), item_id, evidence_id, action, actor),
    )
    conn.commit()


def adopt(conn, item_id: str, evidence_id: str, actor: str) -> dict[str, Any]:
    _item(conn, item_id)
    snapshot = _owned_snapshot(conn, item_id, evidence_id)
    if _latest_action(conn, item_id, evidence_id) != "ADOPT":
        _adoption_event(conn, item_id, evidence_id, "ADOPT", actor)
    return snapshot


def remove_adoption(conn, item_id: str, evidence_id: str, actor: str) -> dict[str, Any]:
    _item(conn, item_id)
    snapshot = _owned_snapshot(conn, item_id, evidence_id)
    if _latest_action(conn, item_id, evidence_id) != "REMOVE":
        _adoption_event(conn, item_id, evidence_id, "REMOVE", actor)
    return snapshot


def current_adoptions(conn, item_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT es.* FROM evidence_snapshots es
           JOIN item_evidence_adoptions a ON a.evidence_id=es.evidence_id
           WHERE a.item_id=? AND a.action='ADOPT'
             AND a.seq=(SELECT MAX(latest.seq) FROM item_evidence_adoptions latest
                        WHERE latest.item_id=a.item_id
                          AND latest.evidence_id=a.evidence_id)
           ORDER BY a.seq""",
        (item_id,),
    ).fetchall()
    return [_snapshot(row) for row in rows]


def invalidate_adoptions(conn, item_id: str, actor: str) -> int:
    current = current_adoptions(conn, item_id)
    for snapshot in current:
        _adoption_event(conn, item_id, snapshot["evidence_id"], "REMOVE", actor)
    return len(current)


def list_runs(
    conn, item_id: str, *, shared_owner: str | None = None
) -> list[dict[str, Any]]:
    _item(conn, item_id)
    adopted = {row["evidence_id"] for row in current_adoptions(conn, item_id)}
    runs = []
    for row in conn.execute(
        "SELECT * FROM search_runs WHERE item_id=? ORDER BY created_at DESC,id DESC",
        (item_id,),
    ).fetchall():
        run = dict(row)
        run["evidence"] = []
        for evidence_row in conn.execute(
            """SELECT * FROM evidence_snapshots WHERE search_run_id=?
               ORDER BY retrieval_score DESC,evidence_id""",
            (row["id"],),
        ).fetchall():
            evidence = _snapshot(evidence_row)
            if not _snapshot_in_scope(conn, evidence, shared_owner):
                continue
            evidence["adopted"] = evidence["evidence_id"] in adopted
            run["evidence"].append(evidence)
        runs.append(run)
    return runs
