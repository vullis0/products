"""把抓取的政府网已公开信息(crawler/data/*.jsonl)灌入 kb 向量库。
- 入 kb_items(kind='gov') + kb_chunks，再向量化 chunk_vectors(source='kb')。
- kind='gov' 与既有的 5 条 kind='web'(栏目链接)区分，不污染前端「公开网站」视图。
- 按 url 去重，可重复跑（断点续灌）。
用法：
  python crawler/ingest_kb.py --dry-run   # 只统计切片量,不写库
  python crawler/ingest_kb.py             # 入 items+chunks(不向量化)
  python crawler/ingest_kb.py --vectorize # 入库并向量化(慢,建议后台跑)
"""
import argparse, glob, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # 让 `from server import ...` 可用
from server import db, ingest, embedding  # noqa: E402

DATA = os.path.join(HERE, "data")
KIND = "gov"


def load_records():
    recs = []
    for f in sorted(glob.glob(os.path.join(DATA, "*.jsonl"))):
        for line in open(f, encoding="utf-8"):
            recs.append(json.loads(line))
    return recs


def make_text(r):
    """被检索文本 = 标题 + 正文（标题也进检索）。正文空时至少保留标题。"""
    title = r.get("title", "").strip()
    body = r.get("body", "").strip()
    return (title + "\n" + body).strip() if body else title


def dry_run():
    recs = load_records()
    total_chunks, empty_body = 0, 0
    for r in recs:
        if r.get("body_len", 0) < 30:
            empty_body += 1
        chunks = ingest.chunk_text(make_text(r)) or ([r["title"]] if r.get("title") else [])
        total_chunks += len(chunks)
    print(f"记录 {len(recs)} 条；空正文 {empty_body} 条")
    print(f"预计切片 {total_chunks} 片（chunk={ingest.CHUNK_SIZE}字/overlap={ingest.CHUNK_OVERLAP}）")
    print(f"向量维度 {embedding.DIM}，预计向量 {total_chunks} 条")


def ingest_items(vectorize=False):
    recs = load_records()
    conn = db.get_conn()
    db.attach_vectors(conn)
    done = set(r["url"] for r in conn.execute(
        "SELECT url FROM kb_items WHERE kind=? AND url!=''", (KIND,)).fetchall())
    print(f"已入库(跳过) {len(done)} 条；待入 {len(recs) - len(done)} 条")
    added, nchunks = 0, 0
    for i, r in enumerate(recs, 1):
        if r["url"] in done:
            continue
        chunks = ingest.chunk_text(make_text(r)) or ([r["title"]] if r.get("title") else [])
        if not chunks:
            continue
        meta = "·".join(x for x in [r.get("org", ""), r.get("doc_date", "")] if x)
        cur = conn.execute(
            "INSERT INTO kb_items(kind,name,meta,category,status,url) VALUES(?,?,?,?,?,?)",
            (KIND, r["title"][:200], meta, r.get("column", "政府网公开"), "已收录", r["url"]))
        kb_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)",
            [(kb_id, r["title"][:200], KIND, seq, c) for seq, c in enumerate(chunks)])
        added += 1
        nchunks += len(chunks)
        if added % 200 == 0:
            conn.commit()
            print(f"  已入 {added} 条 / {nchunks} 片", flush=True)
    conn.commit()
    print(f"入库完成：新增 {added} 条 / {nchunks} 片")
    if vectorize:
        vectorize_kb(conn)
    conn.close()


def vectorize_kb(conn, batch=256):
    """把未向量化的 kb_chunks 分批编码写入 chunk_vectors，带进度。"""
    if not embedding.available():
        print("向量模型不可用，跳过向量化"); return
    import json as _json
    rows = [dict(r) for r in conn.execute("""
        SELECT kc.id, kc.text FROM kb_chunks kc
        WHERE NOT EXISTS (SELECT 1 FROM chunk_vectors cv
                          WHERE cv.source='kb' AND cv.ref_id=kc.id)""").fetchall()]
    print(f"待向量化 {len(rows)} 片", flush=True)
    model = embedding._MODEL_ID
    t0 = time.time()
    for s in range(0, len(rows), batch):
        part = rows[s:s + batch]
        vecs = embedding.encode([r["text"] for r in part])
        if vecs is None:
            print("编码返回空，中止"); break
        conn.executemany(
            "INSERT OR REPLACE INTO chunk_vectors(source,ref_id,model,vec) VALUES('kb',?,?,?)",
            [(r["id"], model, _json.dumps(v)) for r, v in zip(part, vecs)])
        conn.commit()
        print(f"  向量化 {min(s+batch,len(rows))}/{len(rows)}  用时{int(time.time()-t0)}s", flush=True)
    print(f"向量化完成，用时 {int(time.time()-t0)}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--vectorize", action="store_true")
    args = ap.parse_args()
    if args.dry_run:
        dry_run()
    else:
        ingest_items(vectorize=args.vectorize)
