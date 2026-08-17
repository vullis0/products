"""RAG：法规/资料切片检索。

策略——**向量优先，关键词降级**：
- embedding 模型可用（torch 装成 + 模型加载成功）→ 走向量语义检索（余弦相似度）；
- 不可用 → 自动回退关键词字面打分。系统在任何环境都真实可用。

对外契约不变：retrieve(conn, query, k) / as_context(chunks)。
新增：index_law() / index_kb() 把切片向量化写入 chunk_vectors。
"""
import re
import json
import hashlib
from dataclasses import dataclass, field
from itertools import groupby
import os
import threading
import numpy as np

from . import embedding
from . import db
from . import regulations
from . import reranker
from . import vector_store


_INDEX_BATCH_SIZE = max(1, int(os.getenv("EMBEDDING_BATCH_SIZE", "256")))


@dataclass(slots=True)
class RetrievalQuery:
    """一次检索请求的文本和惰性向量，同一对象只编码一次。"""

    text: str
    _vector: list[float] | None = field(default=None, init=False, repr=False)
    _encoded: bool = field(default=False, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    def vector(self) -> list[float] | None:
        if self._encoded:
            return self._vector
        with self._lock:
            if self._encoded:
                return self._vector
            try:
                self._vector = embedding.encode_one(self.text)
                return self._vector
            finally:
                # 编码服务失败时也不在同一事项内连续请求三次；各检索源会走关键词降级。
                self._encoded = True


def prepare_query(query: str | RetrievalQuery) -> RetrievalQuery:
    """把字符串提升为请求级查询；已准备的查询保持对象和缓存不变。"""
    if isinstance(query, RetrievalQuery):
        return query
    return RetrievalQuery(str(query or ""))


# ---------------- 向量矩阵内存缓存 ----------------
# 每次查询都从 SQLite 读全部向量 + JSON 解析，在 kb 上万条时每查要数秒。
# 缓存 numpy 矩阵常驻内存，之后查询只做一次 matmul（毫秒级）。
# 用 (条数, 最大id) 作签名：新增/上传/删除导致签名变化时自动重建，保证不读到陈旧向量。
_VEC_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def clear_cache(source: str | None = None) -> None:
    """Invalidate one vector cache or every cached matrix."""
    with _CACHE_LOCK:
        if source is None:
            _VEC_CACHE.clear()
        else:
            _VEC_CACHE.pop(source, None)


def _vec_signature(conn, source: str):
    r = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id),0) FROM chunk_vectors WHERE source=? AND model=?",
        (source, embedding._MODEL_ID),
    ).fetchone()
    return (r[0], r[1])


def _get_vectors(conn, source: str):
    """返回 (ids, mat)：source 下全部向量的 ref_id 列表与归一化矩阵(N,DIM)。
    命中内存缓存直接返回；签名变化则重建。无向量返回 ([], None)。
    重建时的重活（JSON 解析上万向量，~30s）放在锁外并发进行，只有发布到缓存的瞬间持锁，
    避免预热/重建期间阻塞并发的研判/检索请求。"""
    sig = _vec_signature(conn, source)
    cached = _VEC_CACHE.get(source)
    if cached and cached["sig"] == sig:
        return cached["ids"], cached["mat"]
    rows = conn.execute(
        "SELECT ref_id, vec FROM chunk_vectors WHERE source=? AND model=? ORDER BY id",
        (source, embedding._MODEL_ID),
    ).fetchall()
    if not rows:
        with _CACHE_LOCK:
            _VEC_CACHE[source] = {"sig": sig, "ids": [], "mat": None}
        return [], None
    ids = [r["ref_id"] for r in rows]
    mat = np.asarray([json.loads(r["vec"]) for r in rows], dtype=np.float32)
    with _CACHE_LOCK:
        _VEC_CACHE[source] = {"sig": sig, "ids": ids, "mat": mat}
    return ids, mat


# ---------------- 关键词打分（降级路径 & 无向量时兜底） ----------------
# 中文无空格分词：用「单字集合交集」为主 + 「标注关键词整词子串命中」加权。
# 停用高频虚词，避免"的/可以/怎么"等把无关法条抬分。
_STOP = set("的了和与及或在被把对为之其所以可以能够如何怎么什么这那我你他还就都很")


def _chars(s: str) -> set:
    return set(re.findall(r"[一-龥A-Za-z0-9]", s or "")) - _STOP


def _score(query: str, chunk: dict) -> float:
    qc = _chars(query)
    if not qc:
        return 0.0
    text = ((chunk.get("name") or "") + " " + (chunk.get("text") or "")
            + " " + (chunk.get("article") or ""))
    kw = chunk.get("keywords") or ""
    # 单字交集：正文/关键词分别计，关键词命中权重更高
    text_hit = len(qc & _chars(text))
    kw_hit = len(qc & _chars(kw))
    # 整词子串命中：标注关键词（空格分隔）整词出现在 query 中，强信号
    phrase_hit = sum(1 for w in kw.split() if w and w in query)
    return text_hit * 0.5 + kw_hit * 1.0 + phrase_hit * 3.0


def _metadata_tags(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def _kb_retrieval_metadata(row: dict) -> list[str]:
    if (row.get("kind") or "") != "share":
        return []
    project_name = str(row.get("project_name") or "").strip()
    tags = _metadata_tags(row.get("tags"))
    return [value for value in [project_name, *tags] if value]


def _kb_index_text(row: dict) -> str:
    """Build searchable text while keeping user metadata distinct from evidence text."""
    parts = [str(row.get("name") or "").strip()]
    metadata = _kb_retrieval_metadata(row)
    if metadata:
        project_name = str(row.get("project_name") or "").strip()
        tags = _metadata_tags(row.get("tags"))
        if project_name:
            parts.append(f"资料项目：{project_name}")
        if tags:
            parts.append(f"资料标签：{'、'.join(tags)}")
    parts.append(str(row.get("text") or "").strip())
    return "\n".join(part for part in parts if part)


def _kb_index_rows(conn, chunk_ids: list[int] | None = None, *, missing_only: bool = False):
    params: list = []
    clauses = []
    if chunk_ids is not None:
        ids = list(dict.fromkeys(int(value) for value in chunk_ids))
        if not ids:
            return []
        clauses.append(f"kc.id IN ({','.join('?' * len(ids))})")
        params.extend(ids)
    if missing_only:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM chunk_vectors cv "
            "WHERE cv.source='kb' AND cv.ref_id=kc.id AND cv.model=?)"
        )
        params.append(vector_store.index_marker())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return [dict(row) for row in conn.execute(
        "SELECT kc.id,kc.name,kc.kind,kc.text,ki.tags,p.name AS project_name "
        "FROM kb_chunks kc "
        "JOIN kb_items ki ON ki.id=kc.kb_id "
        "LEFT JOIN shared_material_projects p ON p.id=ki.shared_project_id"
        + where,
        params,
    ).fetchall()]


def _keyword_retrieve(conn, query: str, k: int) -> list[dict]:
    rows = [dict(r) for r in conn.execute(
        """SELECT id,clause_id,law,article,article_no,paragraph_no,item_no,keywords,text
           FROM law_chunks WHERE law=? AND clause_id IS NOT NULL""",
        (regulations.REGULATION_NAME,),
    ).fetchall()]
    scored = [(c, _score(query, c)) for c in rows]
    scored = [(c, s) for c, s in scored if s > 0]
    scored.sort(key=lambda x: x[1], reverse=True)
    return [c for c, _ in scored[:k]]


# ---------------- 向量索引：把切片向量化写入 chunk_vectors ----------------
def _store_vectors(
    conn,
    source: str,
    ids: list[int],
    texts: list[str],
    kinds: list[str] | None = None,
) -> int:
    """把 texts 编码后按 (source, ref_id) 存入 chunk_vectors。返回写入条数。"""
    if not texts or not embedding.available():
        return 0
    kinds = kinds or [source] * len(ids)
    if not (len(ids) == len(texts) == len(kinds)):
        raise ValueError("vector ids, texts and kinds must have the same length")
    marker = vector_store.index_marker()
    store = vector_store.get()
    # Sort before grouping so an exact duplicate input is embedded once, then fan
    # the identical vector out to every original chunk id. This preserves every
    # indexed record and its retrieval semantics while avoiding duplicate compute.
    records = sorted(zip(ids, texts, kinds), key=lambda item: item[1])
    grouped_records = groupby(records, key=lambda item: item[1])
    pending_groups: list[tuple[str, list[tuple[int, str]]]] = []
    n = 0
    embedding_batches = 0

    def flush(groups: list[tuple[str, list[tuple[int, str]]]]) -> int | None:
        nonlocal embedding_batches
        vecs = embedding.encode([text for text, _members in groups])
        if vecs is None:
            return None
        expanded = [
            (rid, kind, vector)
            for (_text, members), vector in zip(groups, vecs)
            for rid, kind in members
        ]
        written_total = 0
        for start in range(0, len(expanded), _INDEX_BATCH_SIZE):
            batch = expanded[start : start + _INDEX_BATCH_SIZE]
            if store is not None:
                written = store.upsert(
                    source,
                    [
                        {
                            "ref_id": rid,
                            "kind": kind,
                            "model": embedding._MODEL_ID,
                            "vector": vector,
                        }
                        for rid, kind, vector in batch
                    ],
                )
                if written != len(batch):
                    raise RuntimeError(
                        f"Milvus upsert count mismatch: expected {len(batch)}, got {written}"
                    )
            for rid, _kind, vector in batch:
                conn.execute(
                    "INSERT INTO chunk_vectors(source,ref_id,model,vec) VALUES(?,?,?,?) "
                    "ON CONFLICT(source,ref_id,model) DO UPDATE SET vec=excluded.vec",
                    (source, rid, marker, "[]" if store is not None else json.dumps(vector)),
                )
            conn.commit()
            written_total += len(batch)
        embedding_batches += 1
        return written_total

    for text, group in grouped_records:
        pending_groups.append((text, [(rid, kind) for rid, _text, kind in group]))
        if len(pending_groups) < _INDEX_BATCH_SIZE:
            continue
        written = flush(pending_groups)
        pending_groups = []
        if written is None:
            break
        n += written
        if embedding_batches % 10 == 0:
            print(f"[rag] indexed {source}: {n}/{len(ids)}", flush=True)

    if pending_groups:
        written = flush(pending_groups)
        if written is not None:
            n += written
    if n:
        print(f"[rag] indexed {source}: {n}/{len(ids)}", flush=True)
    clear_cache(source)
    return n


def index_law(conn) -> int:
    """把 law_chunks 中尚未向量化的条目补齐向量。返回新增向量数。"""
    db.attach_vectors(conn)
    marker = vector_store.index_marker()
    rows = [dict(r) for r in conn.execute("""
        SELECT lc.id, lc.law, lc.article, lc.text FROM law_chunks lc
        WHERE NOT EXISTS (SELECT 1 FROM chunk_vectors cv
                          WHERE cv.source='law' AND cv.ref_id=lc.id AND cv.model=?)
          AND lc.law=? AND lc.clause_id IS NOT NULL
    """, (marker, regulations.REGULATION_NAME)).fetchall()]
    if not rows:
        _update_law_catalog_vector_count(conn, marker)
        return 0
    # 用「法规名+条款+正文」作为被检索文本，语义更完整
    texts = [f"{r['law']} {r['article']} {r['text']}" for r in rows]
    written = _store_vectors(
        conn, "law", [r["id"] for r in rows], texts, ["law"] * len(rows)
    )
    _update_law_catalog_vector_count(conn, marker)
    return written


def _update_law_catalog_vector_count(conn, marker: str) -> None:
    indexed = conn.execute(
        """SELECT COUNT(DISTINCT lc.id)
           FROM law_chunks lc
           JOIN chunk_vectors cv ON cv.source='law' AND cv.ref_id=lc.id
           WHERE lc.law=? AND lc.clause_id IS NOT NULL AND cv.model=?""",
        (regulations.REGULATION_NAME, marker),
    ).fetchone()[0]
    conn.execute(
        """UPDATE kb_items SET vector_count=?
           WHERE kind='law' AND name=?""",
        (indexed, regulations.REGULATION_NAME),
    )
    conn.commit()


def index_kb(conn) -> int:
    """把 kb_chunks 中尚未向量化的切片补齐向量。返回新增向量数。"""
    db.attach_vectors(conn)
    rows = _kb_index_rows(conn, missing_only=True)
    if not rows:
        return 0
    return _store_vectors(
        conn, "kb", [r["id"] for r in rows],
        [_kb_index_text(r) for r in rows],
        [r["kind"] or "kb" for r in rows],
    )


def index_kb_ids(conn, chunk_ids: list[int]) -> int:
    """只为指定知识库切片补建向量，供增量同步避免扫描或重算全库。"""
    ids = [int(x) for x in chunk_ids if x is not None]
    if not ids:
        return 0
    db.attach_vectors(conn)
    rows = _kb_index_rows(conn, ids, missing_only=True)
    return _store_vectors(
        conn, "kb", [r["id"] for r in rows],
        [_kb_index_text(r) for r in rows],
        [r["kind"] or "kb" for r in rows],
    )


def reindex_kb_ids(conn, chunk_ids: list[int]) -> int:
    """Re-embed existing KB chunks after searchable metadata changes."""
    ids = list(dict.fromkeys(int(value) for value in chunk_ids if value is not None))
    if not ids:
        return 0
    db.attach_vectors(conn)
    rows = _kb_index_rows(conn, ids)
    return _store_vectors(
        conn,
        "kb",
        [row["id"] for row in rows],
        [_kb_index_text(row) for row in rows],
        [row["kind"] or "kb" for row in rows],
    )


def index_all(conn) -> dict:
    """全量补齐向量索引，供启动/上传后调用。"""
    return {"law": index_law(conn), "kb": index_kb(conn)}


def delete_vectors(
    conn,
    source: str,
    ref_ids: list[int],
    *,
    strict: bool = False,
) -> int:
    """Delete vector data and its SQLite index markers."""
    ids = list(dict.fromkeys(int(value) for value in ref_ids))
    if not ids:
        return 0
    store = vector_store.get()
    if store is not None:
        try:
            store.delete(source, ids)
        except Exception as exc:
            if strict:
                raise
            print(f"[rag] Milvus delete failed; stale results will be filtered: {exc}")
    placeholders = ",".join("?" * len(ids))
    cursor = conn.execute(
        f"DELETE FROM chunk_vectors WHERE source=? AND ref_id IN ({placeholders})",
        [source, *ids],
    )
    clear_cache(source)
    return cursor.rowcount


# ---------------- 向量检索 ----------------
def _vector_retrieve(
    conn, query: RetrievalQuery, k: int
) -> list[dict] | None:
    """向量语义检索 law_chunks；无向量能力或无索引则返回 None（交给关键词兜底）。"""
    qv = query.vector()
    if qv is None:
        return None
    store = vector_store.get()
    if store is not None:
        hits = store.search(qv, "law", max(k * 8, 20), kinds={"law"})
        top_ids = [hit.ref_id for hit in hits]
    else:
        ids, mat = _get_vectors(conn, "law")
        if mat is None:
            return None
        q = np.asarray(qv, dtype=np.float32)
        sims = mat @ q
        order = np.argsort(-sims)[:k]
        top_ids = [ids[i] for i in order]
    if not top_ids:
        return []
    marker = vector_store.index_marker()
    # 取回法条明细，保持与关键词路径一致的字段
    ph = ",".join("?" * len(top_ids))
    detail = {r["id"]: dict(r) for r in conn.execute(
        f"""SELECT lc.id,lc.clause_id,lc.law,lc.article,lc.article_no,
                   lc.paragraph_no,lc.item_no,lc.keywords,lc.text
            FROM law_chunks lc
            WHERE lc.id IN ({ph}) AND lc.law=? AND lc.clause_id IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM chunk_vectors cv
                  WHERE cv.source='law' AND cv.ref_id=lc.id AND cv.model=?
              )""",
        [*top_ids, regulations.REGULATION_NAME, marker],
    )}
    candidates = [detail[i] for i in top_ids if i in detail]
    if reranker.available() and candidates:
        try:
            ranked = reranker.rerank(
                query.text,
                [f"{row['law']} {row['article']} {row['text']}" for row in candidates],
                top_n=k,
            )
            return [candidates[index] for index, _ in ranked[:k]]
        except Exception as exc:
            print(f"[rag] law rerank failed, keeping dense order: {exc}")
    return candidates[:k]


def retrieve(
    conn, query: str | RetrievalQuery, k: int = 3
) -> list[dict]:
    """Retrieve verified regulation clauses; never fall back to uploaded law files."""
    prepared = prepare_query(query)
    db.attach_vectors(conn)
    if embedding.available():
        try:
            index_law(conn)  # 确保法条已建索引（幂等，只补新增）
            hits = _vector_retrieve(conn, prepared, k)
            if hits:
                return hits
        except Exception as e:
            print(f"[rag] 向量检索异常，降级关键词: {e}")
    kw = _keyword_retrieve(conn, prepared.text, k)
    return kw


def as_context(chunks: list[dict]) -> str:
    if not chunks:
        return "（未检索到直接相关法条）"
    return "\n".join(f"【{c['law']} {c['article']}】{c['text']}" for c in chunks)


# ---------------- KB（已公开信息/共享资料）语义检索 ----------------
# 研判「该信息是否已主动公开」用：对 kb_chunks(source='kb') 做向量检索，
# 命中即为「政府网已公开过的相关信息」。低于阈值不返回，避免误判已公开。
KB_MIN_SIM = 0.42  # 余弦相似度阈值（bge-small-zh 经验值，可据实测调）


def _allowed_kb_chunk_ids(
    conn, kinds: set[str] | None, shared_owner: str | None
) -> set[int] | None:
    if not kinds and shared_owner is None:
        return None
    clauses = []
    params: list[str] = []
    if kinds:
        params.extend(sorted(kinds))
        clauses.append(f"kc.kind IN ({','.join('?' * len(kinds))})")
    if shared_owner is not None:
        clauses.append("(kc.kind!='share' OR ki.uploaded_by=?)")
        params.append(shared_owner)
    rows = conn.execute(
        "SELECT kc.id FROM kb_chunks kc JOIN kb_items ki ON ki.id=kc.kb_id WHERE "
        + " AND ".join(clauses),
        params,
    ).fetchall()
    return {int(row["id"]) for row in rows}


def _keyword_retrieve_kb(
    conn,
    query: str,
    k: int,
    kinds: set[str] | None = None,
    *,
    shared_owner: str | None = None,
) -> list[dict]:
    """向量不可用时的兜底：kb_chunks 关键词打分。返回按 kb_id 去重的文档级命中。"""
    params: list[str] = []
    clauses = []
    if kinds:
        params = sorted(kinds)
        clauses.append(f"kc.kind IN ({','.join('?' * len(params))})")
    if shared_owner is not None:
        clauses.append("(kc.kind!='share' OR ki.uploaded_by=?)")
        params.append(shared_owner)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = [dict(r) for r in conn.execute(
        "SELECT kc.id,kc.kb_id,kc.name,kc.kind,kc.text,ki.tags,"
        "p.name AS project_name FROM kb_chunks kc "
        "JOIN kb_items ki ON ki.id=kc.kb_id "
        "LEFT JOIN shared_material_projects p ON p.id=ki.shared_project_id" + where,
        params,
    ).fetchall()]
    for row in rows:
        row["keywords"] = " ".join(_kb_retrieval_metadata(row))
    scored = [(c, _score(query, c)) for c in rows]
    scored = [(c, s) for c, s in scored if s > 0]
    scored.sort(key=lambda x: x[1], reverse=True)
    return _dedup_docs(
        conn,
        [(c["id"], c["kb_id"], c["kind"], s) for c, s in scored],
        k,
        sim=False,
        query=query,
    )


def _dedup_docs(conn, ranked, k, sim=True, rerank_scores=None, query=""):
    """ranked: [(chunk_id, kb_id, kind, score)...] 已按分降序。按 kb_id 去重取前 k，
    并补齐 kb_items 元数据(category/url/meta)。"""
    seen, picked = set(), []
    for chunk_id, kb_id, kind, score in ranked:
        if kb_id in seen:
            continue
        seen.add(kb_id)
        picked.append((chunk_id, kb_id, kind, score))
        if len(picked) >= k:
            break
    if not picked:
        return []
    kb_ids = [p[1] for p in picked]
    ph = ",".join("?" * len(kb_ids))
    meta = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT ki.id,ki.name,ki.category,ki.meta,ki.url,ki.published_at,"
        f"ki.crawled_at,ki.content_hash,ki.tags,p.name AS project_name "
        f"FROM kb_items ki LEFT JOIN shared_material_projects p "
        f"ON p.id=ki.shared_project_id WHERE ki.id IN ({ph})", kb_ids)}
    chunk_ids = [p[0] for p in picked]
    chunk_ph = ",".join("?" * len(chunk_ids))
    chunks = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT id,kb_id,seq,text FROM kb_chunks WHERE id IN ({chunk_ph})", chunk_ids)}
    index_version = kb_index_version(conn)
    out = []
    for chunk_id, kb_id, kind, score in picked:
        m = meta.get(kb_id)
        chunk = chunks.get(chunk_id)
        if not m or not chunk:
            continue
        agency, legacy_published_at = _source_meta(m.get("meta") or "")
        published_at = m.get("published_at") or legacy_published_at
        excerpt = chunk.get("text") or ""
        project_name = str(m.get("project_name") or "").strip()
        tags = _metadata_tags(m.get("tags"))
        title_only = (
            (kind == "share" and int(chunk.get("seq") or 0) == 0)
            or excerpt.strip() == (m.get("name") or "").strip()
        )
        metadata_values = [value for value in [project_name, *tags] if value]
        metadata_only = bool(
            query
            and any(value.casefold() in query.casefold() for value in metadata_values)
            and not query.casefold() in f"{m.get('name') or ''}\n{excerpt}".casefold()
        )
        item = {
            "kb_id": kb_id, "name": m["name"], "kind": kind,
            "category": m.get("category") or "", "url": m.get("url") or "",
            "meta": m.get("meta") or "", "score": float(score),
            "project_name": project_name, "tags": tags,
            "source_kind": _source_kind(kind),
            "source_document_id": str(kb_id),
            "source_chunk_id": str(chunk_id),
            "excerpt": excerpt,
            "match_scope": "metadata" if metadata_only else ("title" if title_only else "body"),
            "source_agency": agency,
            "published_at": published_at,
            "crawled_at": m.get("crawled_at") or "",
            "content_hash": m.get("content_hash") or hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
            "retrieval_model": f"vector:{embedding._MODEL_ID}" if sim else "keyword-v1",
            "index_version": index_version,
        }
        if rerank_scores and chunk_id in rerank_scores:
            item["rerank_score"] = float(rerank_scores[chunk_id])
            item["rerank_model"] = reranker.status().get("model")
        out.append(item)
    return out


def _source_meta(meta: str) -> tuple[str, str]:
    match = re.match(r"^(.*?)[·・]\s*(\d{4}-\d{2}-\d{2})$", meta.strip())
    if match:
        return match.group(1).strip(), match.group(2)
    return meta.strip(), ""


def _source_kind(kind: str) -> str:
    return {
        "gov": "PUBLIC_SITE",
        "web": "PUBLIC_SITE_DIRECTORY",
        "share": "SHARED_LIBRARY",
        "law": "UPLOADED_LAW",
    }.get(kind, (kind or "UNKNOWN").upper())


def kb_index_version(conn) -> str:
    db.attach_vectors(conn)
    chunks = conn.execute(
        "SELECT COUNT(*),COALESCE(MAX(id),0) FROM kb_chunks"
    ).fetchone()
    vectors = conn.execute(
        "SELECT COUNT(*),COALESCE(MAX(id),0) FROM chunk_vectors WHERE source='kb'"
    ).fetchone()
    marker = vector_store.index_marker()
    marker_hash = hashlib.sha256(marker.encode("utf-8")).hexdigest()[:10]
    return f"kb-{chunks[0]}-{chunks[1]}-{vectors[0]}-{vectors[1]}-{marker_hash}"


def retrieve_kb(
    conn,
    query: str | RetrievalQuery,
    k: int = 6,
    min_sim: float = KB_MIN_SIM,
    kinds: set[str] | None = None,
    *,
    shared_owner: str | None = None,
) -> list[dict]:
    """检索与 query 最相关的已公开信息/共享资料（文档级，按 kb_id 去重）。
    向量优先 + 阈值过滤；向量不可用降级关键词。结果包含稳定文档/切片 ID、原始摘要和索引版本。"""
    prepared = prepare_query(query)
    db.attach_vectors(conn)
    if embedding.available():
        try:
            qv = prepared.vector()
            if qv is not None:
                store = vector_store.get()
                if store is not None:
                    search_limit = max(k * 12, 50)
                    if shared_owner is None or (kinds is not None and "share" not in kinds):
                        hits = store.search(qv, "kb", search_limit, kinds=kinds)
                    else:
                        nonshare_kinds = {
                            str(row["kind"])
                            for row in conn.execute(
                                "SELECT DISTINCT kind FROM kb_chunks WHERE kind!='share'"
                            ).fetchall()
                            if row["kind"] and (kinds is None or row["kind"] in kinds)
                        }
                        hits = (
                            store.search(qv, "kb", search_limit, kinds=nonshare_kinds)
                            if nonshare_kinds else []
                        )
                        shared_ids = sorted(_allowed_kb_chunk_ids(
                            conn, {"share"}, shared_owner
                        ) or [])
                        if kinds is None or "share" in kinds:
                            hits.extend(store.search(
                                qv,
                                "kb",
                                search_limit,
                                kinds={"share"},
                                ref_ids=shared_ids,
                            ))
                        hits = sorted(hits, key=lambda hit: hit.score, reverse=True)
                    top = [
                        (hit.ref_id, hit.score)
                        for hit in hits
                        if hit.score >= min_sim
                    ]
                    if not top:
                        return []
                    placeholders = ",".join("?" * len(top))
                    rows = {
                        row["id"]: dict(row)
                        for row in conn.execute(
                            f"SELECT kc.id,kc.kb_id,kc.kind,kc.name,kc.text,"
                            f"ki.tags,p.name AS project_name FROM kb_chunks kc "
                            f"JOIN kb_items ki ON ki.id=kc.kb_id "
                            f"LEFT JOIN shared_material_projects p ON p.id=ki.shared_project_id "
                            f"WHERE kc.id IN ({placeholders}) AND EXISTS ("
                            "SELECT 1 FROM chunk_vectors cv "
                            "WHERE cv.source='kb' AND cv.ref_id=kc.id "
                            "AND cv.model=? )",
                            [*[item[0] for item in top], vector_store.index_marker()],
                        ).fetchall()
                    }
                    ranked = [
                        (chunk_id, rows[chunk_id]["kb_id"], rows[chunk_id]["kind"], score)
                        for chunk_id, score in top
                        if chunk_id in rows
                    ]
                    rerank_scores = {}
                    if reranker.available() and ranked:
                        try:
                            pool_size = reranker.candidate_limit(k, len(ranked))
                            rerank_pool = ranked[:pool_size]
                            candidates = [rows[item[0]] for item in rerank_pool]
                            order = reranker.rerank(
                                prepared.text,
                                [_kb_index_text(row) for row in candidates],
                                top_n=len(candidates),
                            )
                            rerank_scores = {
                                rerank_pool[index][0]: score for index, score in order
                            }
                            ranked = [rerank_pool[index] for index, _ in order] + ranked[pool_size:]
                        except Exception as exc:
                            print(f"[rag] kb rerank failed, keeping dense order: {exc}")
                    return _dedup_docs(
                        conn, ranked, k, rerank_scores=rerank_scores, query=prepared.text
                    )
                ids, mat = _get_vectors(conn, "kb")
                if mat is not None:
                    sims = mat @ np.asarray(qv, dtype=np.float32)
                    allowed_ids = _allowed_kb_chunk_ids(
                        conn, kinds, shared_owner
                    )
                    eligible = np.arange(len(ids))
                    if allowed_ids is not None:
                        eligible = np.asarray(
                            [index for index, chunk_id in enumerate(ids) if chunk_id in allowed_ids],
                            dtype=np.int64,
                        )
                    order = (
                        eligible[np.argsort(-sims[eligible])[:max(k * 12, k)]]
                        if len(eligible) else np.asarray([], dtype=np.int64)
                    )
                    # ref_id 是 kb_chunks.id；批量取 kb_id/kind
                    top = [
                        (ids[i], float(sims[i])) for i in order
                        if sims[i] >= min_sim and (allowed_ids is None or ids[i] in allowed_ids)
                    ]
                    if top:
                        ph = ",".join("?" * len(top))
                        info = {r["id"]: r for r in conn.execute(
                            f"SELECT id,kb_id,kind FROM kb_chunks WHERE id IN ({ph})",
                            [t[0] for t in top])}
                        ranked = [(cid, info[cid]["kb_id"], info[cid]["kind"], s)
                                  for cid, s in top if cid in info]
                        return _dedup_docs(conn, ranked, k, query=prepared.text)
                    return []
        except Exception as e:
            print(f"[rag] kb 向量检索异常，降级关键词: {e}")
    return _keyword_retrieve_kb(
        conn, prepared.text, k, kinds=kinds, shared_owner=shared_owner
    )


def score_kb_documents(conn, query: str, kb_ids: list[int]) -> dict[int, float]:
    """Return each selected document's best chunk similarity for a second query.

    Entity-aware retrieval uses this to keep the specific project signal and the
    requested-document signal separate without another model or LLM call.
    """
    selected = list(dict.fromkeys(int(kb_id) for kb_id in kb_ids))
    if not query.strip() or not selected:
        return {}
    db.attach_vectors(conn)
    placeholders = ",".join("?" * len(selected))
    rows = [dict(row) for row in conn.execute(
        f"SELECT kc.id,kc.kb_id,kc.name,kc.kind,kc.text,ki.tags,"
        f"p.name AS project_name FROM kb_chunks kc "
        f"JOIN kb_items ki ON ki.id=kc.kb_id "
        f"LEFT JOIN shared_material_projects p ON p.id=ki.shared_project_id "
        f"WHERE kc.kb_id IN ({placeholders})",
        selected,
    ).fetchall()]
    if not rows:
        return {}

    if embedding.available():
        try:
            query_vector = embedding.encode_one(query)
            store = vector_store.get()
            if query_vector is not None and store is not None:
                chunk_ids = [int(row["id"]) for row in rows]
                marker = vector_store.index_marker()
                placeholders = ",".join("?" * len(chunk_ids))
                indexed_ids = {
                    int(row["ref_id"])
                    for row in conn.execute(
                        f"SELECT ref_id FROM chunk_vectors WHERE source='kb' "
                        f"AND ref_id IN ({placeholders}) AND model=?",
                        [*chunk_ids, marker],
                    ).fetchall()
                }
                chunk_to_kb = {
                    int(row["id"]): int(row["kb_id"])
                    for row in rows
                    if int(row["id"]) in indexed_ids
                }
                if not chunk_to_kb:
                    return {}
                hits = store.search(
                    query_vector,
                    "kb",
                    len(chunk_to_kb),
                    ref_ids=list(chunk_to_kb),
                )
                scores: dict[int, float] = {}
                for hit in hits:
                    kb_id = chunk_to_kb.get(hit.ref_id)
                    if kb_id is not None:
                        scores[kb_id] = max(scores.get(kb_id, -1.0), hit.score)
                return scores
            ids, matrix = _get_vectors(conn, "kb")
            if query_vector is not None and matrix is not None:
                similarities = matrix @ np.asarray(query_vector, dtype=np.float32)
                positions = {chunk_id: index for index, chunk_id in enumerate(ids)}
                scores: dict[int, float] = {}
                for row in rows:
                    position = positions.get(row["id"])
                    if position is None:
                        continue
                    kb_id = int(row["kb_id"])
                    scores[kb_id] = max(
                        scores.get(kb_id, -1.0), float(similarities[position])
                    )
                return scores
        except Exception as exc:
            print(f"[rag] 候选文档二次向量评分异常，降级关键词: {exc}")

    scores: dict[int, float] = {}
    for row in rows:
        row["keywords"] = " ".join(_kb_retrieval_metadata(row))
        kb_id = int(row["kb_id"])
        scores[kb_id] = max(scores.get(kb_id, 0.0), _score(query, row))
    return scores
