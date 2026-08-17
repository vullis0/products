"""共享材料入库、去重与申请事项绑定。

真实文件按 SHA-256 去重。名称只用于展示，不能作为文件身份，也不能覆盖已经被
其他办件引用的资料。
"""
from __future__ import annotations

import hashlib
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import access, db, docview, ingest, rag


_UPLOAD_LOCK = threading.RLock()
MAX_TAGS = 12
MAX_TAG_LENGTH = 24


@contextmanager
def upload_guard():
    """串行化进程内上传，避免两个请求同时创建相同哈希的资料。"""
    with _UPLOAD_LOCK:
        yield


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_tags(values: list[str] | None) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        value = str(raw or "").strip()
        if not value:
            continue
        if len(value) > MAX_TAG_LENGTH:
            raise ingest.IngestError(f"单个标签不能超过{MAX_TAG_LENGTH}个字")
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(value)
    if len(tags) > MAX_TAGS:
        raise ingest.IngestError(f"每份资料最多录入{MAX_TAGS}个标签")
    return tags


def parse_tags(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def require_project(conn, project_id: int | None, uploaded_by: str):
    if project_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM shared_material_projects WHERE id=? AND created_by=?",
        (project_id, uploaded_by),
    ).fetchone()
    if not row:
        raise ingest.IngestError("所选共享资料项目不存在或无权使用")
    return row


def _original_path(orig_file: str) -> Path:
    return docview.abs_path((orig_file or "").strip())


def has_original(row) -> bool:
    orig_file = (row["orig_file"] or "").strip()
    return bool(orig_file) and _original_path(orig_file).is_file()


def original_path(row) -> Path:
    return _original_path(row["orig_file"] or "")


def _existing_by_hash(
    conn, digest: str, uploaded_by: str, *, claim_unowned: bool = False
):
    """查找同内容原文件，并为没有哈希的历史共享资料按需补录哈希。"""
    rows = conn.execute(
        "SELECT * FROM kb_items WHERE kind='share' AND content_hash=? "
        "AND uploaded_by=? ORDER BY id",
        (digest, uploaded_by),
    ).fetchall()
    for row in rows:
        if (row["orig_file"] or "").strip() and _original_path(row["orig_file"]).is_file():
            return row

    if not claim_unowned:
        return None

    legacy = conn.execute(
        "SELECT * FROM kb_items WHERE kind='share' "
        "AND COALESCE(uploaded_by,'')='' AND COALESCE(orig_file,'')!='' ORDER BY id"
    ).fetchall()
    for row in legacy:
        path = _original_path(row["orig_file"])
        if not path.is_file():
            continue
        current = hashlib.sha256(path.read_bytes()).hexdigest()
        conn.execute("UPDATE kb_items SET content_hash=? WHERE id=?", (current, row["id"]))
        if current == digest:
            conn.execute(
                "UPDATE kb_items SET uploaded_by=? WHERE id=?",
                (uploaded_by, row["id"]),
            )
            return conn.execute("SELECT * FROM kb_items WHERE id=?", (row["id"],)).fetchone()
    return None


def _available_name(conn, requested: str) -> str:
    requested = requested.strip()
    if not conn.execute(
        "SELECT 1 FROM kb_items WHERE kind='share' AND name=? LIMIT 1", (requested,)
    ).fetchone():
        return requested
    path = Path(requested)
    suffix = path.suffix
    stem = requested[:-len(suffix)] if suffix else requested
    index = 2
    while True:
        candidate = f"{stem} ({index}){suffix}"
        if not conn.execute(
            "SELECT 1 FROM kb_items WHERE kind='share' AND name=? LIMIT 1", (candidate,)
        ).fetchone():
            return candidate
        index += 1


def store(
    conn,
    data: bytes,
    filename: str,
    *,
    name: str = "",
    department: str = "",
    uploaded_by: str,
    claim_unowned: bool = False,
    project_id: int | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """把真实文件写入共享资料库，但不提交事务、不创建向量。"""
    if not ingest.is_allowed(filename):
        raise ingest.IngestError(f"不支持的文件类型：{ingest.ext_of(filename) or '(无扩展名)'}")
    if not data:
        raise ingest.IngestError("空文件")
    if len(data) > ingest.MAX_FILE_BYTES:
        raise ingest.IngestError(f"文件过大（>{ingest.MAX_FILE_BYTES // (1024 * 1024)}MB）")

    digest = file_sha256(data)
    uploaded_by = (uploaded_by or "").strip()
    if not uploaded_by:
        raise ValueError("共享资料缺少上传账号")
    project = require_project(conn, project_id, uploaded_by)
    normalized_tags = normalize_tags(tags)
    existing = _existing_by_hash(
        conn, digest, uploaded_by, claim_unowned=claim_unowned
    )
    if existing:
        return {
            "row": existing,
            "created": False,
            "deduplicated": True,
            "chunks": int(existing["chunk_count"] or 0),
            "vectors": int(existing["vector_count"] or 0),
            "text_len": 0,
            "chunk_ids": [],
        }

    requested_name = (name or "").strip() or filename
    display_name = _available_name(conn, requested_name)
    result = ingest.parse_and_chunk(
        data,
        filename,
        kind="share",
        display_name=display_name,
        department=department,
    )
    cursor = conn.execute(
        """INSERT INTO kb_items(
               kind,name,meta,category,status,url,content_hash,original_name,file_size,
               uploaded_at,chunk_count,uploaded_by,shared_project_id,tags
           ) VALUES('share',?,?,?,?,?,?,?, ?,datetime('now','localtime'),?,?,?,?)""",
        (
            display_name,
            department.strip() or "用户上传",
            result["category"],
            "已入库",
            "",
            digest,
            filename,
            len(data),
            len(result["chunks"]),
            uploaded_by,
            project["id"] if project else None,
            json.dumps(normalized_tags, ensure_ascii=False),
        ),
    )
    kb_id = cursor.lastrowid
    conn.executemany(
        "INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)",
        [
            (kb_id, display_name, chunk["kind"], chunk["seq"], chunk["text"])
            for chunk in result["chunks"]
        ],
    )
    original = docview.save_original(kb_id, data, filename)
    conn.execute("UPDATE kb_items SET orig_file=? WHERE id=?", (original, kb_id))
    row = conn.execute("SELECT * FROM kb_items WHERE id=?", (kb_id,)).fetchone()
    chunk_ids = [
        item["id"] for item in conn.execute(
            "SELECT id FROM kb_chunks WHERE kb_id=? ORDER BY seq", (kb_id,)
        ).fetchall()
    ]
    return {
        "row": row,
        "created": True,
        "deduplicated": False,
        "chunks": len(result["chunks"]),
        "vectors": 0,
        "text_len": result["text_len"],
        "chunk_ids": chunk_ids,
    }


def cleanup_created(stored: dict[str, Any]) -> None:
    if not stored.get("created"):
        return
    row = stored.get("row")
    orig_file = row["orig_file"] if row is not None else ""
    if orig_file:
        docview.delete_original(orig_file)


def index_after_commit(conn, stored: dict[str, Any]) -> int:
    chunk_ids = stored.get("chunk_ids") or []
    if not chunk_ids:
        return int(stored.get("vectors") or 0)
    try:
        count = rag.index_kb_ids(conn, chunk_ids)
        conn.execute(
            "UPDATE kb_items SET vector_count=? WHERE id=?",
            (count, stored["row"]["id"]),
        )
        conn.commit()
        return count
    except Exception as exc:
        print(f"[shared-materials] 向量化跳过: {exc}", flush=True)
        return 0


def reindex_after_metadata_change(conn, kb_ids: list[int]) -> int:
    """Refresh shared-material vectors after project or tag metadata changes."""
    ids = list(dict.fromkeys(int(value) for value in kb_ids if value is not None))
    if not ids:
        return 0
    db.attach_vectors(conn)
    placeholders = ",".join("?" * len(ids))
    chunk_ids = [
        int(row["id"])
        for row in conn.execute(
            f"SELECT id FROM kb_chunks WHERE kb_id IN ({placeholders}) ORDER BY id",
            ids,
        ).fetchall()
    ]
    return rag.reindex_kb_ids(conn, chunk_ids)


def as_hit(row, *, manual_added: bool) -> dict[str, Any]:
    return {
        "src": "资料共享库",
        "t": row["name"],
        "kb_id": row["id"],
        "d": "经办人选定作为本申请事项的真实随函材料。",
        "from": row["meta"] or "共享资料库",
        "url": "",
        "operator_selected": True,
        "manual_added": bool(manual_added),
    }


def visible_hits(conn, hits: list, ctx: dict | None) -> list:
    """Remove shared-library hits whose source document is outside ``ctx``."""
    owner = access.shared_material_owner(ctx)
    if owner is None:
        return hits
    visible = []
    for hit in hits:
        if not isinstance(hit, dict) or hit.get("src") != "资料共享库":
            visible.append(hit)
            continue
        kb_id = hit.get("kb_id") or hit.get("source_document_id")
        try:
            kb_id = int(kb_id)
        except (TypeError, ValueError):
            kb_id = 0
        if kb_id and conn.execute(
            "SELECT 1 FROM kb_items WHERE id=? AND kind='share' AND uploaded_by=?",
            (kb_id, owner),
        ).fetchone():
            visible.append(hit)
    return visible


def bind_to_item(conn, case_id: str, no: int, row) -> dict[str, Any]:
    item = conn.execute(
        "SELECT hits,adopted,attach FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        raise LookupError("申请事项不存在")

    def load_list(value: str) -> list:
        try:
            parsed = json.loads(value or "[]")
        except (TypeError, json.JSONDecodeError):
            parsed = []
        return parsed if isinstance(parsed, list) else []

    hits = load_list(item["hits"])
    key = f"资料共享库|{row['name']}"
    matching_index = next(
        (
            index for index, hit in enumerate(hits)
            if isinstance(hit, dict)
            and (
                hit.get("kb_id") == row["id"]
                or f"{hit.get('src', '')}|{hit.get('t', '')}" == key
            )
        ),
        None,
    )
    if matching_index is None:
        hit = as_hit(row, manual_added=True)
        hits.append(hit)
    else:
        hit = dict(hits[matching_index])
        hit.update({
            "src": "资料共享库",
            "t": row["name"],
            "kb_id": row["id"],
            "from": hit.get("from") or row["meta"] or "共享资料库",
            "operator_selected": True,
        })
        hits = [
            value for index, value in enumerate(hits)
            if index == matching_index
            or not (
                isinstance(value, dict)
                and f"{value.get('src', '')}|{value.get('t', '')}" == key
            )
        ]
        hits[matching_index] = hit

    adopted = list(dict.fromkeys([*load_list(item["adopted"]), key]))
    valid_shared = {
        f"资料共享库|{value.get('t', '')}": (value.get("t") or "").strip()
        for value in hits
        if isinstance(value, dict)
        and value.get("src") == "资料共享库"
        and (value.get("t") or "").strip()
    }
    attachments = list(dict.fromkeys(
        valid_shared[value] for value in adopted if value in valid_shared
    ))
    conn.execute(
        "UPDATE case_items SET hits=?,adopted=?,attach=?,confirmed=0 WHERE case_id=? AND no=?",
        (
            json.dumps(hits, ensure_ascii=False),
            json.dumps(adopted, ensure_ascii=False),
            json.dumps(attachments, ensure_ascii=False),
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
