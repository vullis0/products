"""验证已建 kb 向量的语义检索效果：给个申请场景，查最相关的已公开信息。"""
import os, sys, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from server import db, embedding

def search_kb(conn, query, k=5):
    qv = np.asarray(embedding.encode_one(query), dtype=np.float32)
    rows = conn.execute("SELECT ref_id, vec FROM chunk_vectors WHERE source='kb'").fetchall()
    if not rows: return []
    mat = np.asarray([json.loads(r["vec"]) for r in rows], dtype=np.float32)
    sims = mat @ qv
    order = np.argsort(-sims)[:k]
    out = []
    for i in order:
        rid = rows[i]["ref_id"]
        r = conn.execute("SELECT kc.name, ki.category, ki.meta, ki.url FROM kb_chunks kc JOIN kb_items ki ON kc.kb_id=ki.id WHERE kc.id=?", (rid,)).fetchone()
        if r: out.append((float(sims[i]), r["name"], r["category"], r["meta"]))
    return out

conn = db.get_conn()
print("kb向量数:", conn.execute("SELECT COUNT(*) FROM chunk_vectors WHERE source='kb'").fetchone()[0])
for q in ["征地补偿标准是多少", "农村宅基地审批", "教育局中小学招生政策", "财政专项资金管理办法"]:
    print(f"\n【申请场景】{q}")
    for sim, name, cat, meta in search_kb(conn, q, 4):
        print(f"  {sim:.3f} [{cat}] {name[:38]}  ({meta})")
conn.close()
