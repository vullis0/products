"""公开信息源的增量同步边界。

页面、人工按钮和每日调度只依赖本模块；爬虫细节、任务互斥、增量水位、
知识库切片与向量更新都封装在这里。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse

from . import db, ingest, rag, seed


ACTIVE = "RUNNING"
PENDING = "PENDING"
QUEUED = "QUEUED"
SYNCING = "SYNCING"
SYNCED = "SYNCED"
SYNC_ERROR = "ERROR"
_ACTIONABLE_STATES = (PENDING, SYNC_ERROR)
_ROOT = Path(__file__).resolve().parent.parent
_CRAWLER_DIR = _ROOT / "crawler"
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_STARTED = False
_PROBE_LOCK = threading.Lock()
_PROBE_RUNNING = False


class AlreadyRunning(RuntimeError):
    pass


class SourceNotFound(LookupError):
    pass


class InvalidSource(ValueError):
    pass


def _crawler():
    path = str(_CRAWLER_DIR)
    if path not in sys.path:
        sys.path.insert(0, path)
    import crawl
    return crawl


def _column_id(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidSource("网址必须是有效的 http:// 或 https:// 地址")
    match = re.search(r"/col/col(\d+)/", parsed.path)
    if not match:
        raise InvalidSource("当前同步器支持政府门户栏目地址（路径需包含 /col/col栏目ID/）")
    return match.group(1)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _is_supported_article_url(url: str) -> bool:
    try:
        parsed = urlparse((url or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return (
        parsed.scheme in {"http", "https"}
        and (host == "ts.gov.cn" or host.endswith(".ts.gov.cn"))
        and "/art/" in parsed.path
    )


def _pending_count(conn, source_id: int | None = None) -> int:
    where = "active=1 AND sync_state IN ('PENDING','ERROR')"
    params: tuple = ()
    if source_id is not None:
        where += " AND source_id=?"
        params = (source_id,)
    return int(conn.execute(
        f"SELECT COUNT(*) FROM public_info_documents WHERE {where}", params
    ).fetchone()[0])


def _source_result(row) -> dict:
    result = dict(row)
    result["name"] = seed.public_info_website_name(result.get("name"), result.get("url"))
    result.pop("navigation_path", None)
    return result


def list_sources() -> list[dict]:
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT s.*,(SELECT COUNT(*) FROM public_info_documents d "
        "WHERE d.source_id=s.id AND d.active=1 "
        "AND d.sync_state IN ('PENDING','ERROR')) AS pending_count "
        "FROM public_info_sources s ORDER BY s.id"
    ).fetchall()
    conn.close()
    return [_source_result(row) for row in rows]


def create_source(data: dict) -> dict:
    url = (data.get("url") or "").strip()
    _column_id(url)
    name = (data.get("name") or "").strip()
    org = (data.get("org") or "").strip()
    if not name or not org:
        raise InvalidSource("网站名称和组织机构不能为空")
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO public_info_sources"
            "(name,org,alias,url,category,enabled,status) "
            "VALUES(?,?,?,?,?,?, '待同步')",
            (name, org, (data.get("alias") or "").strip(), url,
             (data.get("category") or "").strip(), 1 if data.get("enabled", True) else 0),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM public_info_sources WHERE id=?", (cur.lastrowid,)).fetchone()
        return _source_result(row)
    except db.IntegrityError as exc:
        raise InvalidSource("该网址已经存在") from exc
    finally:
        conn.close()


def update_source(source_id: int, data: dict) -> dict:
    url = (data.get("url") or "").strip()
    _column_id(url)
    name = (data.get("name") or "").strip()
    org = (data.get("org") or "").strip()
    if not name or not org:
        raise InvalidSource("网站名称和组织机构不能为空")
    enabled = 1 if data.get("enabled", True) else 0
    conn = db.get_conn()
    try:
        existing = conn.execute(
            "SELECT url,enabled,status FROM public_info_sources WHERE id=?", (source_id,)
        ).fetchone()
        if not existing:
            raise SourceNotFound("公开信息源不存在")
        collection_changed = existing["url"] != url or int(existing["enabled"]) != enabled
        status = "待同步" if collection_changed else existing["status"]
        conn.execute(
            "UPDATE public_info_sources SET name=?,navigation_path='',org=?,alias=?,url=?,category=?,enabled=?,"
            "status=?,updated_at=datetime('now','localtime') WHERE id=?",
            (name, org, (data.get("alias") or "").strip(), url,
             (data.get("category") or "").strip(), enabled, status, source_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM public_info_sources WHERE id=?", (source_id,)).fetchone()
        return _source_result(row)
    except db.IntegrityError as exc:
        raise InvalidSource("该网址已经存在") from exc
    finally:
        conn.close()


def delete_source(source_id: int) -> None:
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT 1 FROM public_info_sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            raise SourceNotFound("公开信息源不存在")
        # 停止后续发现，但保留已经进入证据库的政府公开文档及其向量。
        conn.execute("DELETE FROM public_info_documents WHERE source_id=?", (source_id,))
        conn.execute("DELETE FROM public_info_sources WHERE id=?", (source_id,))
        conn.commit()
    finally:
        conn.close()


def recover_interrupted() -> int:
    """Recover only documents selected by an interrupted job."""
    conn = db.get_conn()
    interrupted_ids = [row["id"] for row in conn.execute(
        "SELECT id FROM public_info_documents WHERE sync_state IN ('QUEUED','SYNCING')"
    ).fetchall()]
    count = conn.execute(
        "UPDATE public_info_sync_jobs SET status='ERROR',error='服务重启导致任务中断',"
        "message='同步中断',finished_at=datetime('now','localtime') WHERE status='RUNNING'"
    ).rowcount
    conn.execute(
        "UPDATE public_info_documents SET sync_state='PENDING',"
        "sync_error='服务重启导致任务中断',retry_at=NULL "
        "WHERE sync_state IN ('QUEUED','SYNCING')"
    )
    conn.execute(
        "UPDATE public_info_sources SET status='待同步',last_error='服务重启导致同步中断',"
        "updated_at=datetime('now','localtime') WHERE status='同步中'"
    )
    conn.execute(
        "UPDATE public_info_sources SET check_status='ERROR',check_error='服务重启导致更新探测中断' "
        "WHERE check_status='CHECKING'"
    )
    conn.commit()
    missing = []
    if interrupted_ids:
        db.attach_vectors(conn)
        placeholders = ",".join("?" * len(interrupted_ids))
        missing = [row["id"] for row in conn.execute(
            "SELECT kc.id FROM kb_chunks kc JOIN public_info_documents d ON d.kb_id=kc.kb_id "
            f"WHERE d.id IN ({placeholders}) AND d.active=1 AND NOT EXISTS ("
            "SELECT 1 FROM chunk_vectors cv WHERE cv.source='kb' AND cv.ref_id=kc.id)",
            interrupted_ids,
        ).fetchall()]
    repaired = _index_chunks(conn, missing)
    conn.close()
    if repaired:
        print(f"[public-info] 中断恢复补建向量 {repaired} 条", flush=True)
    return count


def status(interval_hours: float | None = None) -> dict:
    interval = float(interval_hours or os.getenv("PUBLIC_INFO_SYNC_HOURS", "24"))
    probe_interval = max(30, int(os.getenv("PUBLIC_INFO_PROBE_SECONDS", "120")))
    conn = db.get_conn()
    row = conn.execute(
        "SELECT * FROM public_info_sync_jobs ORDER BY started_at DESC,id DESC LIMIT 1"
    ).fetchone()
    last_run = conn.execute(
        "SELECT finished_at FROM public_info_sync_jobs "
        "WHERE status IN ('COMPLETED','ERROR') AND finished_at IS NOT NULL "
        "ORDER BY finished_at DESC,id DESC LIMIT 1"
    ).fetchone()
    probe_rows = conn.execute(
        "SELECT check_status,check_error,last_checked_at FROM public_info_sources "
        "WHERE enabled=1 ORDER BY id"
    ).fetchall()
    failure_total = int(conn.execute(
        "SELECT COUNT(*) FROM public_info_documents "
        "WHERE active=1 AND sync_state='ERROR'"
    ).fetchone()[0])
    failure_rows = conn.execute(
        "SELECT d.id,s.name AS source_name,d.list_title AS title,d.url,"
        "d.sync_error AS error,d.retry_at "
        "FROM public_info_documents d "
        "JOIN public_info_sources s ON s.id=d.source_id "
        "WHERE d.active=1 AND d.sync_state='ERROR' "
        "ORDER BY COALESCE(d.retry_at,d.last_checked_at,d.detected_at,'') DESC,d.id DESC LIMIT 100"
    ).fetchall()
    pending_count = _pending_count(conn)
    conn.close()
    job = dict(row) if row else None
    if job is not None:
        ignored_match = re.search(r"忽略\s+(\d+)", job.get("message") or "")
        job["ignored_count"] = int(ignored_match.group(1)) if ignored_match else 0
    next_run = ""
    if last_run and last_run["finished_at"]:
        try:
            next_run = (datetime.strptime(last_run["finished_at"], "%Y-%m-%d %H:%M:%S")
                        + timedelta(hours=interval)).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    checked_values = [row["last_checked_at"] for row in probe_rows if row["last_checked_at"]]
    probe_errors = [row["check_error"] for row in probe_rows if row["check_error"]]
    if _PROBE_RUNNING:
        probe_status = "CHECKING"
    elif probe_errors:
        probe_status = "ERROR"
    elif checked_values:
        probe_status = "OK"
    else:
        probe_status = "WAITING"
    return {
        "running": bool(job and job["status"] == ACTIVE),
        "job": job,
        "pending_count": pending_count,
        "failure_total": failure_total,
        "failures": [dict(item) for item in failure_rows],
        "probe": {
            "running": _PROBE_RUNNING,
            "status": probe_status,
            "error": "；".join(probe_errors)[:1000],
            "last_checked_at": max(checked_values) if checked_values else "",
            "interval_seconds": probe_interval,
        },
        "interval_hours": interval,
        "next_run_at": next_run,
    }


def _clean_listing_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _record_listing_page(conn, source: dict, listing: list[tuple[str, str, str]]) -> dict:
    """Record one remote list page without downloading any document body."""
    urls = list(dict.fromkeys(url for url, _, _ in listing if url))
    existing = {}
    if urls:
        placeholders = ",".join("?" * len(urls))
        existing = {
            row["url"]: dict(row)
            for row in conn.execute(
                f"SELECT * FROM public_info_documents WHERE url IN ({placeholders})", urls
            ).fetchall()
        }
    now = _now()
    new_count = 0
    changed_count = 0
    all_known = bool(listing)
    for url, raw_title, raw_date in listing:
        if not url:
            continue
        title = _clean_listing_text(raw_title)
        list_date = _clean_listing_text(raw_date)
        doc = existing.get(url)
        if doc is None:
            all_known = False
            conn.execute(
                "INSERT INTO public_info_documents"
                "(source_id,url,list_date,list_title,content_hash,navigation_path,active,"
                "sync_state,detected_at,last_checked_at,sync_error,retry_at,last_synced_at) "
                "VALUES(?,?,?,?,?,?,1,'PENDING',?,?, '',NULL,'')",
                (
                    source["id"], url, list_date, title, "",
                    "", now, now,
                ),
            )
            new_count += 1
            continue

        old_title = _clean_listing_text(doc.get("list_title"))
        old_date = _clean_listing_text(doc.get("list_date"))
        metadata_changed = bool(
            doc.get("active")
            and doc.get("sync_state") == SYNCED
            and (
                (old_title and title and old_title != title)
                or (old_date and list_date and old_date != list_date)
            )
        )
        if metadata_changed:
            conn.execute(
                "UPDATE public_info_documents SET list_title=?,list_date=?,sync_state='PENDING',"
                "detected_at=?,last_checked_at=?,last_seen_at=?,sync_error='',retry_at=NULL "
                "WHERE url=?",
                (title or old_title, list_date or old_date, now, now, now, url),
            )
            changed_count += 1
        else:
            conn.execute(
                "UPDATE public_info_documents SET list_title=?,list_date=?,"
                "last_checked_at=?,last_seen_at=? WHERE url=?",
                (title or old_title, list_date or old_date, now, now, url),
            )
    conn.commit()
    return {
        "listed": len(listing),
        "new": new_count,
        "changed": changed_count,
        "all_known": all_known,
    }


def _probe_source(conn, source: dict, *, full: bool = False) -> dict:
    """Discover list metadata; recent probes stop after consecutive known pages."""
    crawl = _crawler()
    col_id = _column_id(source["url"])
    query = crawl.column_query(col_id, source_url=source["url"])
    page_size = max(1, int(os.getenv("PUBLIC_INFO_PAGE_SIZE", "50")))
    max_recent_pages = max(2, int(os.getenv("PUBLIC_INFO_PROBE_MAX_PAGES", "20")))
    known_page_target = max(1, int(os.getenv("PUBLIC_INFO_PROBE_KNOWN_PAGES", "2")))
    list_sleep = max(0.0, float(os.getenv("PUBLIC_INFO_PROBE_LIST_SLEEP", "0.05")))
    totals = {"pages": 0, "listed": 0, "new": 0, "changed": 0, "truncated": False}
    consecutive_known = 0
    page = 1
    while True:
        conn.commit()
        listing = crawl.list_page(query, page, page_size)
        if not listing:
            break
        current = _record_listing_page(conn, source, listing)
        totals["pages"] += 1
        for key in ("listed", "new", "changed"):
            totals[key] += current[key]
        consecutive_known = consecutive_known + 1 if current["all_known"] else 0
        if len(listing) < page_size:
            break
        if not full and consecutive_known >= known_page_target:
            break
        if not full and page >= max_recent_pages:
            totals["truncated"] = True
            break
        page += 1
        if list_sleep:
            time.sleep(list_sleep)
    return totals


def probe_sources(*, full: bool = False, source_ids: list[int] | None = None) -> dict:
    """Check enabled sources and create pending document watermarks."""
    conn = db.get_conn()
    totals = {"sources": 0, "pages": 0, "listed": 0, "new": 0, "changed": 0, "failed": 0}
    try:
        params: list[int] = []
        source_filter = ""
        if source_ids is not None:
            selected = list(dict.fromkeys(int(value) for value in source_ids))
            if not selected:
                return totals
            source_filter = f" AND id IN ({','.join('?' * len(selected))})"
            params = selected
        sources = [dict(row) for row in conn.execute(
            "SELECT * FROM public_info_sources WHERE enabled=1"
            + source_filter + " ORDER BY id",
            params,
        ).fetchall()]
        for source in sources:
            totals["sources"] += 1
            conn.execute(
                "UPDATE public_info_sources SET check_status='CHECKING',check_error='' WHERE id=?",
                (source["id"],),
            )
            conn.commit()
            try:
                document_count = int(conn.execute(
                    "SELECT COUNT(*) FROM public_info_documents WHERE source_id=?",
                    (source["id"],),
                ).fetchone()[0])
                bootstrap = document_count == 0
                result = _probe_source(conn, source, full=full or bootstrap)
                for key in ("pages", "listed", "new", "changed"):
                    totals[key] += result[key]
                now = _now()
                reconcile_sql = ",last_reconciled_at=?" if full or bootstrap else ""
                values = [now]
                if full or bootstrap:
                    values.append(now)
                values.append(source["id"])
                conn.execute(
                    "UPDATE public_info_sources SET check_status='OK',check_error='',"
                    "last_checked_at=?,updated_at=datetime('now','localtime')"
                    + reconcile_sql + " WHERE id=?",
                    values,
                )
            except Exception as exc:
                conn.rollback()
                totals["failed"] += 1
                conn.execute(
                    "UPDATE public_info_sources SET check_status='ERROR',check_error=?,"
                    "updated_at=datetime('now','localtime') WHERE id=?",
                    (f"{type(exc).__name__}: {exc}"[:500], source["id"]),
                )
                print(
                    f"[public-info] 更新探测失败 {source['name']}: {type(exc).__name__}: {exc}",
                    flush=True,
                )
            conn.commit()
        totals["pending"] = _pending_count(conn)
        return totals
    finally:
        conn.close()


def start_probe(*, full: bool = False, source_ids: list[int] | None = None) -> dict:
    """Start one deduplicated background probe."""
    global _PROBE_RUNNING
    with _PROBE_LOCK:
        if _PROBE_RUNNING:
            return {"ok": True, "started": False, "running": True}
        _PROBE_RUNNING = True

    def _run():
        global _PROBE_RUNNING
        try:
            result = probe_sources(full=full, source_ids=source_ids)
            print(
                f"[public-info] {'历史巡检' if full else '更新探测'}完成："
                f"新增 {result['new']}，变化 {result['changed']}",
                flush=True,
            )
        finally:
            with _PROBE_LOCK:
                _PROBE_RUNNING = False

    threading.Thread(
        target=_run,
        daemon=True,
        name="public-info-reconcile" if full else "public-info-probe",
    ).start()
    return {"ok": True, "started": True, "running": True}


def _start_sync(
    trigger_type: str,
    actor: str,
    source_ids: list[int] | None = None,
    document_ids: list[int] | None = None,
) -> dict:
    """Atomically snapshot and queue the currently actionable documents."""
    job_id = uuid.uuid4().hex
    conn = db.get_conn()
    try:
        if conn.execute(
            "SELECT 1 FROM public_info_sync_jobs WHERE status='RUNNING' LIMIT 1"
        ).fetchone():
            raise AlreadyRunning("公开信息同步正在执行，请等待本次任务结束")
        clauses = ["d.active=1", "d.sync_state IN ('PENDING','ERROR')", "s.enabled=1"]
        params: list[int] = []
        if source_ids is not None:
            requested_sources = list(dict.fromkeys(int(value) for value in source_ids))
            if not requested_sources:
                return {"ok": True, "status": "UP_TO_DATE", "source_total": 0,
                        "document_total": 0}
            clauses.append(f"d.source_id IN ({','.join('?' * len(requested_sources))})")
            params.extend(requested_sources)
        if document_ids is not None:
            requested_documents = list(dict.fromkeys(int(value) for value in document_ids))
            if not requested_documents:
                return {"ok": True, "status": "UP_TO_DATE", "source_total": 0,
                        "document_total": 0}
            clauses.append(f"d.id IN ({','.join('?' * len(requested_documents))})")
            params.extend(requested_documents)
        if trigger_type not in {"MANUAL", "RECOVERY"}:
            clauses.append("(d.sync_state='PENDING' OR d.retry_at IS NULL OR d.retry_at<=?)")
            params.append(_now())
        rows = conn.execute(
            "SELECT d.id,d.source_id FROM public_info_documents d "
            "JOIN public_info_sources s ON s.id=d.source_id WHERE "
            + " AND ".join(clauses) + " ORDER BY d.detected_at,d.id",
            params,
        ).fetchall()
        selected_documents = [int(row["id"]) for row in rows]
        selected_sources = list(dict.fromkeys(int(row["source_id"]) for row in rows))
        source_total = len(selected_sources)
        document_total = len(selected_documents)
        if document_total == 0:
            return {"ok": True, "status": "UP_TO_DATE", "source_total": 0,
                    "document_total": 0}
        try:
            conn.execute(
                "INSERT INTO public_info_sync_jobs"
                "(id,trigger_type,actor,status,source_total,discovered_count,message) "
                "VALUES(?,?,?,'RUNNING',?,?,'等待同步')",
                (job_id, trigger_type, actor, source_total, document_total),
            )
            placeholders = ",".join("?" * document_total)
            conn.execute(
                f"UPDATE public_info_documents SET sync_state='QUEUED',sync_error='' "
                f"WHERE id IN ({placeholders})",
                selected_documents,
            )
            conn.commit()
        except db.IntegrityError as exc:
            conn.rollback()
            raise AlreadyRunning("公开信息同步正在执行，请等待本次任务结束") from exc
    finally:
        conn.close()
    _spawn(job_id, selected_documents)
    result = {
        "ok": True,
        "job_id": job_id,
        "status": ACTIVE,
        "source_total": source_total,
        "document_total": document_total,
        "source_ids": selected_sources,
    }
    return result


def start_sync(trigger_type: str = "MANUAL", actor: str = "系统") -> dict:
    """Sync one snapshot of all pending documents discovered so far."""
    return _start_sync(trigger_type, actor)


def resume_incomplete() -> dict | None:
    """Resume only documents that were queued by an interrupted process."""
    conn = db.get_conn()
    try:
        document_ids = [row["id"] for row in conn.execute(
            "SELECT id FROM public_info_documents WHERE sync_state='PENDING' "
            "AND sync_error='服务重启导致任务中断' ORDER BY id"
        ).fetchall()]
    finally:
        conn.close()
    if not document_ids:
        return None
    return _start_sync("RECOVERY", "系统恢复", document_ids=document_ids)


def _spawn(job_id: str, document_ids: list[int]) -> None:
    threading.Thread(
        target=_run_job,
        args=(job_id, document_ids),
        daemon=True,
        name=f"public-info-sync-{job_id[:8]}",
    ).start()


def _job_update(conn, job_id: str, **values) -> None:
    allowed = {
        "source_done", "discovered_count", "new_count", "updated_count",
        "unchanged_count", "failed_count", "vector_count", "current_source",
        "message", "error", "status", "finished_at",
    }
    values = {key: value for key, value in values.items() if key in allowed}
    if not values:
        return
    sets = ",".join(f"{key}=?" for key in values)
    conn.execute(f"UPDATE public_info_sync_jobs SET {sets} WHERE id=?", (*values.values(), job_id))
    conn.commit()


def _record_hash(record: dict) -> str:
    stable = {key: record.get(key, "") for key in (
        "title", "body", "index_no", "org", "doc_date", "doc_no", "topic", "validity",
        "navigation_path",
    )}
    raw = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _replace_kb(conn, source: dict, record: dict, content_hash: str,
                existing_doc) -> tuple[int, list[int], bool]:
    db.attach_vectors(conn)
    source_category = (source.get("category") or source["name"]).strip()
    kb_row = None
    if existing_doc and existing_doc["kb_id"]:
        kb_row = conn.execute("SELECT id FROM kb_items WHERE id=?", (existing_doc["kb_id"],)).fetchone()
    if not kb_row:
        kb_row = conn.execute(
            "SELECT id FROM kb_items WHERE kind='gov' AND url=? ORDER BY id LIMIT 1",
            (record["url"],),
        ).fetchone()

    created = not bool(kb_row)
    if kb_row:
        kb_id = kb_row["id"]
        old_ids = [row["id"] for row in conn.execute(
            "SELECT id FROM kb_chunks WHERE kb_id=?", (kb_id,)
        ).fetchall()]
        if old_ids:
            # 远端删除成功后再移除本地 marker；失败则保留旧切片，供下次同步重试。
            rag.delete_vectors(conn, "kb", old_ids, strict=True)
        conn.execute("DELETE FROM kb_chunks WHERE kb_id=?", (kb_id,))
        conn.execute(
            "UPDATE kb_items SET name=?,meta=?,category=?,status='已收录',url=?,source_id=?,"
            "published_at=?,crawled_at=?,content_hash=? WHERE id=?",
            (record["title"][:200], record["meta"], source_category, record["url"], source["id"],
             record["published_at"], _now(), content_hash, kb_id),
        )
    else:
        cur = conn.execute(
            "INSERT INTO kb_items(kind,name,meta,category,status,url,source_id,published_at,crawled_at,content_hash) "
            "VALUES('gov',?,?,?,'已收录',?,?,?,?,?)",
            (record["title"][:200], record["meta"], source_category, record["url"], source["id"],
             record["published_at"], _now(), content_hash),
        )
        kb_id = cur.lastrowid

    text = (record["title"] + "\n" + record["body"]).strip()
    chunks = ingest.chunk_text(text) or ([record["title"]] if record["title"] else [])
    chunk_ids = []
    for seq, chunk in enumerate(chunks):
        cur = conn.execute(
            "INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)",
            (kb_id, record["title"][:200], "gov", seq, chunk),
        )
        chunk_ids.append(cur.lastrowid)
    conn.execute(
        "INSERT INTO public_info_documents"
        "(source_id,url,kb_id,list_date,list_title,content_hash,navigation_path,active,sync_state,"
        "last_checked_at,sync_error,retry_at) "
        "VALUES(?,?,?,?,?,?,?,1,'SYNCING',?,'',NULL) ON CONFLICT(url) DO UPDATE SET "
        "source_id=excluded.source_id,kb_id=excluded.kb_id,list_date=excluded.list_date,"
        "list_title=excluded.list_title,"
        "content_hash=excluded.content_hash,navigation_path=excluded.navigation_path,"
        "active=1,sync_state='SYNCING',sync_error='',retry_at=NULL,"
        "last_checked_at=excluded.last_checked_at,last_seen_at=datetime('now','localtime'),"
        "last_synced_at=datetime('now','localtime')",
        (
            source["id"], record["url"], kb_id, record["list_date"],
            record.get("list_title") or record["title"],
            content_hash, record.get("navigation_path") or "", _now(),
        ),
    )
    conn.commit()
    return kb_id, chunk_ids, created


def _deactivate_kb(conn, kb_id: int | None) -> None:
    if not kb_id:
        return
    db.attach_vectors(conn)
    chunk_ids = [row["id"] for row in conn.execute(
        "SELECT id FROM kb_chunks WHERE kb_id=?", (kb_id,)
    ).fetchall()]
    if chunk_ids:
        rag.delete_vectors(conn, "kb", chunk_ids, strict=True)
    conn.execute("DELETE FROM kb_chunks WHERE kb_id=?", (kb_id,))
    conn.execute("UPDATE kb_items SET status='已失效',crawled_at=? WHERE id=?", (_now(), kb_id))
    rag.clear_cache("kb")


def _mark_unavailable_page(conn, source: dict, doc, url: str, list_title: str,
                           list_date: str, reason: str) -> None:
    """Persist a terminal source-side absence so it is not queued again."""
    kb_id = doc["kb_id"] if doc else None
    _deactivate_kb(conn, kb_id)
    now = _now()
    conn.execute(
        "INSERT INTO public_info_documents"
        "(source_id,url,kb_id,list_date,list_title,content_hash,navigation_path,active,sync_state,"
        "last_checked_at,sync_error,retry_at,last_seen_at,last_synced_at) "
        "VALUES(?,?,?,?,?,?,?,0,'SYNCED',?,'',NULL,?,?) ON CONFLICT(url) DO UPDATE SET "
        "source_id=excluded.source_id,kb_id=excluded.kb_id,list_date=excluded.list_date,"
        "list_title=excluded.list_title,content_hash=excluded.content_hash,"
        "navigation_path=excluded.navigation_path,active=0,sync_state='SYNCED',sync_error='',"
        "retry_at=NULL,last_checked_at=excluded.last_checked_at,last_seen_at=excluded.last_seen_at,"
        "last_synced_at=excluded.last_synced_at",
        (
            source["id"], url, kb_id, list_date or "", list_title or "",
            f"source-unavailable:{reason}",
            "", now, now, now,
        ),
    )


def _record_document_failure(conn, url: str, exc: Exception) -> None:
    conn.rollback()
    conn.execute(
        "UPDATE public_info_documents SET sync_state='ERROR',sync_error=?,retry_at=? WHERE url=?",
        (
            f"{type(exc).__name__}: {exc}"[:500],
            (datetime.now() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S"),
            url,
        ),
    )
    conn.commit()


def _missing_source_chunk_ids(conn, source_id: int) -> list[int]:
    marker = rag.vector_store.index_marker()
    return [row["id"] for row in conn.execute(
        "SELECT kc.id FROM kb_chunks kc JOIN public_info_documents d ON d.kb_id=kc.kb_id "
        "WHERE d.source_id=? AND d.active=1 AND NOT EXISTS ("
        "SELECT 1 FROM chunk_vectors cv WHERE cv.source='kb' AND cv.ref_id=kc.id "
        "AND cv.model=?)",
        (source_id, marker),
    ).fetchall()]


def _vector_batch_size() -> int:
    configured = os.getenv(
        "PUBLIC_INFO_VECTOR_BATCH_SIZE",
        os.getenv("EMBEDDING_BATCH_SIZE", "64"),
    )
    return max(1, int(configured))


def _index_chunks(conn, chunk_ids: list[int], batch_size: int | None = None) -> int:
    batch_size = batch_size or _vector_batch_size()
    total = 0
    for start in range(0, len(chunk_ids), batch_size):
        total += rag.index_kb_ids(conn, chunk_ids[start:start + batch_size])
    if chunk_ids:
        rag.clear_cache("kb")
    return total


def _sync_source(conn, source: dict, listing: list[tuple[str, str, str]], refresh_recent: int = 20,
                 detail_sleep: float = 0.15, progress=None) -> dict:
    crawl = _crawler()
    counts = {"discovered": len(listing), "new": 0, "updated": 0,
              "unchanged": 0, "ignored": 0, "failed": 0, "vectors": 0}
    vector_batch_size = _vector_batch_size()
    pending_chunk_ids: list[int] = []

    def flush_vectors(force: bool = False) -> None:
        ready_count = len(pending_chunk_ids)
        if not force:
            ready_count = ready_count // vector_batch_size * vector_batch_size
        if ready_count == 0:
            return
        ready = pending_chunk_ids[:ready_count]
        del pending_chunk_ids[:ready_count]
        counts["vectors"] += _index_chunks(
            conn, ready, batch_size=vector_batch_size
        )

    for index, (url, list_title, list_date) in enumerate(listing):
        doc = conn.execute(
            "SELECT * FROM public_info_documents WHERE url=?", (url,)
        ).fetchone()
        if doc and doc["sync_state"] in {PENDING, QUEUED, SYNCING, SYNC_ERROR}:
            conn.execute(
                "UPDATE public_info_documents SET sync_state='SYNCING',sync_error='' WHERE url=?",
                (url,),
            )
            conn.commit()
            doc = conn.execute(
                "SELECT * FROM public_info_documents WHERE url=?", (url,)
            ).fetchone()
        # 升级前已入库的历史文档没有增量水位。非近期页面直接认领现有 kb_id，
        # 避免部署后的首次任务把数千条旧资料重新下载、切片和向量化。
        if doc is None and index >= refresh_recent:
            legacy = conn.execute(
                "SELECT id,content_hash FROM kb_items WHERE kind='gov' AND url=? ORDER BY id LIMIT 1",
                (url,),
            ).fetchone()
            if legacy:
                conn.execute(
                    "INSERT INTO public_info_documents"
                    "(source_id,url,kb_id,list_date,list_title,content_hash,navigation_path,"
                    "active,sync_state,last_checked_at) "
                    "VALUES(?,?,?,?,?,?,?,1,'SYNCED',?)",
                    (source["id"], url, legacy["id"], list_date or "",
                     list_title or "", legacy["content_hash"] or f"legacy:{legacy['id']}",
                     "", _now()),
                )
                conn.execute(
                    "UPDATE kb_items SET source_id=?,published_at=COALESCE(published_at,?) WHERE id=?",
                    (source["id"], list_date or "", legacy["id"]),
                )
                counts["unchanged"] += 1
                if index % 100 == 0:
                    conn.commit()
                continue
        should_fetch = (
            doc is None
            or index < refresh_recent
            or (doc["list_date"] or "") != (list_date or "")
        )
        if not should_fetch:
            conn.execute(
                "UPDATE public_info_documents SET sync_state='SYNCED',sync_error='',retry_at=NULL,"
                "last_seen_at=datetime('now','localtime'),last_synced_at=datetime('now','localtime') "
                "WHERE url=?",
                (url,),
            )
            counts["unchanged"] += 1
            if index % 100 == 0:
                conn.commit()
            continue
        # Never carry a prior watermark batch into remote I/O. SQLite permits
        # only one writer, so even unrelated foreground saves would otherwise
        # wait for the crawler to return.
        conn.commit()
        if not _is_supported_article_url(url):
            try:
                _mark_unavailable_page(
                    conn, source, doc, url, list_title, list_date, "invalid-url"
                )
                conn.commit()
                counts["ignored"] += 1
                print(f"[public-info] 忽略非法详情链接 {url}", flush=True)
            except Exception as exc:
                _record_document_failure(conn, url, exc)
                counts["failed"] += 1
                print(
                    f"[public-info] 标记非法详情链接失败 {url}: {type(exc).__name__}: {exc}",
                    flush=True,
                )
            continue
        try:
            meta, detail_title, body = crawl.fetch_detail(url)
            title = (detail_title or list_title or "").strip()
            if not title:
                raise RuntimeError("详情页缺少标题")
            if crawl.is_dead(meta, title):
                dead_record = {
                    "title": title, "body": "", "index_no": meta.get("索引号", ""),
                    "org": meta.get("发布机构", ""), "doc_date": meta.get("成文日期", ""),
                    "doc_no": meta.get("发文字号", meta.get("文号", "")),
                    "topic": meta.get("主题分类", ""), "validity": meta.get("有效性", ""),
                    "navigation_path": meta.get("栏目路径", ""),
                }
                _deactivate_kb(conn, doc["kb_id"] if doc else None)
                conn.execute(
                    "INSERT INTO public_info_documents"
                    "(source_id,url,kb_id,list_date,list_title,content_hash,navigation_path,active,"
                    "sync_state,last_checked_at,sync_error,retry_at) "
                    "VALUES(?,?,?,?,?,?,?,0,'SYNCED',?,'',NULL) ON CONFLICT(url) DO UPDATE SET "
                    "source_id=excluded.source_id,list_date=excluded.list_date,list_title=excluded.list_title,"
                    "content_hash=excluded.content_hash,navigation_path=excluded.navigation_path,active=0,"
                    "sync_state='SYNCED',sync_error='',retry_at=NULL,last_checked_at=excluded.last_checked_at,"
                    "last_seen_at=datetime('now','localtime'),last_synced_at=datetime('now','localtime')",
                    (source["id"], url, doc["kb_id"] if doc else None,
                     list_date or "", list_title or title, _record_hash(dead_record),
                     dead_record["navigation_path"] or "", _now()),
                )
                conn.commit()
                counts["unchanged"] += 1
                continue
            published_at = (meta.get("成文日期") or list_date or "").strip()
            org = (meta.get("发布机构") or source.get("org") or "").strip()
            record = {
                "url": url, "title": title, "body": (body or "").strip(),
                "list_date": list_date or "", "list_title": list_title or title,
                "published_at": published_at,
                "meta": "·".join(value for value in (org, published_at) if value),
                "index_no": meta.get("索引号", ""), "org": org,
                "doc_date": published_at,
                "doc_no": meta.get("发文字号", meta.get("文号", "")),
                "topic": meta.get("主题分类", ""), "validity": meta.get("有效性", ""),
                "navigation_path": (meta.get("栏目路径") or "").strip(),
            }
            digest = _record_hash(record)
            if doc and doc["content_hash"] == digest and doc["active"]:
                conn.execute(
                    "UPDATE public_info_documents SET list_date=?,list_title=?,navigation_path=?,"
                    "sync_state='SYNCED',sync_error='',retry_at=NULL,"
                    "last_seen_at=datetime('now','localtime'),"
                    "last_synced_at=datetime('now','localtime') WHERE url=?",
                    (
                        list_date or "",
                        list_title or title,
                        record.get("navigation_path") or "",
                        url,
                    ),
                )
                conn.commit()
                counts["unchanged"] += 1
            else:
                _, chunk_ids, created = _replace_kb(conn, source, record, digest, doc)
                pending_chunk_ids.extend(chunk_ids)
                counts["new" if created else "updated"] += 1
        except HTTPError as exc:
            if exc.code in {404, 410}:
                conn.rollback()
                try:
                    _mark_unavailable_page(
                        conn, source, doc, url, list_title, list_date, f"http-{exc.code}"
                    )
                    conn.commit()
                    counts["ignored"] += 1
                    print(f"[public-info] 忽略已下线详情页 {url} (HTTP {exc.code})", flush=True)
                except Exception as mark_exc:
                    _record_document_failure(conn, url, mark_exc)
                    counts["failed"] += 1
                    print(
                        f"[public-info] 标记下线详情页失败 {url}: "
                        f"{type(mark_exc).__name__}: {mark_exc}",
                        flush=True,
                    )
            else:
                _record_document_failure(conn, url, exc)
                counts["failed"] += 1
                print(f"[public-info] 详情同步失败 {url}: {type(exc).__name__}: {exc}", flush=True)
        except Exception as exc:
            # A failed page may have already changed chunks or document state.
            # Roll it back before the next URL can commit a partial update.
            _record_document_failure(conn, url, exc)
            counts["failed"] += 1
            print(f"[public-info] 详情同步失败 {url}: {type(exc).__name__}: {exc}", flush=True)
        flush_vectors()
        if progress and (index + 1) % 20 == 0:
            progress(counts)
        if detail_sleep:
            time.sleep(detail_sleep)

    conn.commit()
    # 只索引本次新增或变化的切片；中断修复由 recover_interrupted 精确处理。
    pending_chunk_ids[:] = list(dict.fromkeys(pending_chunk_ids))
    flush_vectors(force=True)
    synced_urls = [url for url, _, _ in listing]
    if synced_urls:
        placeholders = ",".join("?" * len(synced_urls))
        conn.execute(
            f"UPDATE public_info_documents SET sync_state='SYNCED',sync_error='',retry_at=NULL,"
            f"last_synced_at=datetime('now','localtime') WHERE url IN ({placeholders}) "
            f"AND sync_state='SYNCING'",
            synced_urls,
        )
        conn.commit()
    return counts


def _run_job(job_id: str, document_ids: list[int]) -> None:
    conn = db.get_conn()
    db.attach_vectors(conn)
    totals = {"discovered": 0, "new": 0, "updated": 0,
              "unchanged": 0, "ignored": 0, "failed": 0, "vectors": 0}
    source_errors = []
    try:
        selected_documents = list(dict.fromkeys(int(value) for value in document_ids))
        if not selected_documents:
            raise RuntimeError("同步任务没有待处理文档")
        placeholders = ",".join("?" * len(selected_documents))
        documents = [dict(row) for row in conn.execute(
            "SELECT id,source_id,url,list_title,list_date FROM public_info_documents "
            f"WHERE id IN ({placeholders}) ORDER BY source_id,id",
            selected_documents,
        ).fetchall()]
        by_source: dict[int, list[dict]] = {}
        for document in documents:
            by_source.setdefault(int(document["source_id"]), []).append(document)
        source_ids = list(by_source)
        if not source_ids:
            raise RuntimeError("同步任务中的待处理文档已不存在")
        source_placeholders = ",".join("?" * len(source_ids))
        sources = [dict(row) for row in conn.execute(
            "SELECT * FROM public_info_sources WHERE enabled=1 "
            f"AND id IN ({source_placeholders}) ORDER BY id",
            source_ids,
        ).fetchall()]
        for source_index, source in enumerate(sources):
            source_documents = by_source.get(int(source["id"]), [])
            listing = [
                (document["url"], document["list_title"] or "", document["list_date"] or "")
                for document in source_documents
            ]
            _job_update(conn, job_id, current_source=source["name"],
                        message=f"正在同步「{source['name']}」的 {len(listing)} 条更新")
            conn.execute(
                "UPDATE public_info_sources SET status='同步中',last_started_at=?,last_error='',"
                "updated_at=datetime('now','localtime') WHERE id=?", (_now(), source["id"])
            )
            conn.commit()
            try:
                def _progress(current):
                    _job_update(
                        conn, job_id,
                        discovered_count=totals["discovered"] + current["discovered"],
                        new_count=totals["new"] + current["new"],
                        updated_count=totals["updated"] + current["updated"],
                        unchanged_count=totals["unchanged"] + current["unchanged"],
                        failed_count=totals["failed"] + current["failed"],
                        vector_count=totals["vectors"] + current["vectors"],
                        message=(f"正在同步「{source['name']}」 "
                                 f"{sum(current.get(k, 0) for k in ('new','updated','unchanged','ignored','failed'))}"
                                 f"/{current['discovered']}，忽略 {totals['ignored'] + current.get('ignored', 0)}"),
                    )

                result = _sync_source(
                    conn, source, listing,
                    refresh_recent=len(listing),
                    detail_sleep=float(os.getenv("PUBLIC_INFO_DETAIL_SLEEP", "0.15")),
                    progress=_progress,
                )
                for key in totals:
                    totals[key] += result.get(key, 0)
                now = _now()
                if result["failed"]:
                    conn.execute(
                        "UPDATE public_info_sources SET status='待同步',last_synced_at=?,"
                        "last_error=?,last_new_count=?,last_updated_count=?,"
                        "updated_at=datetime('now','localtime') WHERE id=?",
                        (now, f"{result['failed']} 个页面同步失败", result["new"],
                         result["updated"], source["id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE public_info_sources SET status='已收录',last_synced_at=?,last_success_at=?,"
                        "last_error='',last_new_count=?,last_updated_count=?,"
                        "updated_at=datetime('now','localtime') WHERE id=?",
                        (now, now, result["new"], result["updated"], source["id"]),
                    )
            except Exception as exc:
                message = f"{source['name']}: {type(exc).__name__}: {exc}"
                source_errors.append(message)
                failed_ids = [document["id"] for document in source_documents]
                totals["failed"] += len(failed_ids) or 1
                if failed_ids:
                    failed_placeholders = ",".join("?" * len(failed_ids))
                    retry_at = (datetime.now() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        f"UPDATE public_info_documents SET sync_state='ERROR',sync_error=?,retry_at=? "
                        f"WHERE id IN ({failed_placeholders}) AND sync_state IN ('QUEUED','SYNCING')",
                        [str(exc)[:500], retry_at, *failed_ids],
                    )
                conn.execute(
                    "UPDATE public_info_sources SET status='失败',last_synced_at=?,last_error=?,"
                    "updated_at=datetime('now','localtime') WHERE id=?",
                    (_now(), str(exc)[:500], source["id"]),
                )
            conn.commit()
            _job_update(
                conn, job_id, source_done=source_index + 1,
                discovered_count=totals["discovered"], new_count=totals["new"],
                updated_count=totals["updated"], unchanged_count=totals["unchanged"],
                failed_count=totals["failed"], vector_count=totals["vectors"],
            )

        final_status = "ERROR" if source_errors or totals["failed"] else "COMPLETED"
        message = (f"同步完成：新增 {totals['new']}，更新 {totals['updated']}，"
                   f"未变化 {totals['unchanged']}，忽略 {totals['ignored']}，失败 {totals['failed']}")
        _job_update(
            conn, job_id, status=final_status, current_source="", message=message,
            error="；".join(source_errors)[:2000], finished_at=_now(),
        )
    except Exception as exc:
        retry_at = (datetime.now() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
        if document_ids:
            placeholders = ",".join("?" * len(document_ids))
            conn.execute(
                f"UPDATE public_info_documents SET sync_state='ERROR',sync_error=?,retry_at=? "
                f"WHERE id IN ({placeholders}) AND sync_state IN ('QUEUED','SYNCING')",
                [str(exc)[:500], retry_at, *document_ids],
            )
            conn.commit()
        _job_update(
            conn, job_id, status="ERROR", current_source="", message="同步失败",
            error=f"{type(exc).__name__}: {exc}"[:2000], finished_at=_now(),
        )
        print(f"[public-info] 任务失败 {job_id}: {type(exc).__name__}: {exc}", flush=True)
    finally:
        conn.close()


def _due(interval_hours: float) -> bool:
    conn = db.get_conn()
    row = conn.execute(
        "SELECT finished_at FROM public_info_sync_jobs "
        "WHERE status IN ('COMPLETED','ERROR') AND finished_at IS NOT NULL "
        "ORDER BY finished_at DESC,id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    if not row or not row["finished_at"]:
        return True
    try:
        last = datetime.strptime(row["finished_at"], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return datetime.now() >= last + timedelta(hours=interval_hours)


def _start_due_sync() -> dict:
    """Resume interrupted work first, then consume the current pending snapshot."""
    resumed = resume_incomplete()
    if resumed is not None:
        return resumed
    return start_sync("SCHEDULED", "系统定时")


def _reconcile_due(interval_hours: float) -> bool:
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT last_reconciled_at FROM public_info_sources WHERE enabled=1"
    ).fetchall()
    conn.close()
    if not rows:
        return False
    threshold = datetime.now() - timedelta(hours=interval_hours)
    for row in rows:
        value = row["last_reconciled_at"]
        if not value:
            return True
        try:
            if datetime.strptime(value, "%Y-%m-%d %H:%M:%S") <= threshold:
                return True
        except ValueError:
            return True
    return False


def start_scheduler(interval_hours: float = 24.0) -> None:
    """Start fast discovery, pending ingestion, and low-frequency reconciliation."""
    global _SCHEDULER_STARTED
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True
    recovered = recover_interrupted()
    if recovered:
        print(f"[public-info] 已恢复 {recovered} 个中断任务", flush=True)

    def _startup_check():
        time.sleep(float(os.getenv("PUBLIC_INFO_RESUME_START_DELAY", "2")))
        try:
            result = resume_incomplete()
            if result:
                print(
                    f"[public-info] 启动自检续传 {result['document_total']} 条中断文档",
                    flush=True,
                )
        except AlreadyRunning:
            print("[public-info] 启动自检：已有同步任务运行中", flush=True)
        except Exception as exc:
            print(f"[public-info] 启动续传失败: {type(exc).__name__}: {exc}", flush=True)
        start_probe()

    threading.Thread(
        target=_startup_check,
        daemon=True,
        name="public-info-startup-check",
    ).start()

    def _loop():
        probe_interval = max(30, int(os.getenv("PUBLIC_INFO_PROBE_SECONDS", "120")))
        reconcile_hours = max(24.0, float(os.getenv("PUBLIC_INFO_RECONCILE_HOURS", "168")))
        time.sleep(probe_interval)
        while True:
            try:
                if _reconcile_due(reconcile_hours):
                    start_probe(full=True)
                else:
                    start_probe()
                if _due(interval_hours):
                    _start_due_sync()
            except AlreadyRunning:
                pass
            except Exception as exc:
                print(f"[public-info] 定时检查失败: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(probe_interval)

    threading.Thread(target=_loop, daemon=True, name="public-info-scheduler").start()
    print(
        f"[public-info] 更新探测调度已启动（探测每 "
        f"{max(30, int(os.getenv('PUBLIC_INFO_PROBE_SECONDS', '120')))} 秒，"
        f"增量同步每 {interval_hours:g} 小时）",
        flush=True,
    )
