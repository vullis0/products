"""清理失效/废止文档：标题带（失效）/（废止）前缀的，从 DB(kb_items+kb_chunks+vectors) 和源 JSONL 一并剔除。"""
import glob, json, os, re, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEAD_PREFIX = re.compile(r"^[（(]\s*(失效|废止|已废止|部分失效|全文失效)\s*[）)]")

# 1) 清 DB
conn = sqlite3.connect(os.path.join(os.path.dirname(HERE), "data", "app.db"))
rows = conn.execute("SELECT id,name FROM kb_items WHERE kind='gov'").fetchall()
dead_ids = [i for i, n in rows if DEAD_PREFIX.match((n or "").strip())]
print(f"DB 中失效/废止条目: {len(dead_ids)} 条")
removed_chunks = 0
for kid in dead_ids:
    cids = [x[0] for x in conn.execute("SELECT id FROM kb_chunks WHERE kb_id=?", (kid,)).fetchall()]
    if cids:
        qs = ",".join("?" * len(cids))
        conn.execute(f"DELETE FROM chunk_vectors WHERE source='kb' AND ref_id IN ({qs})", cids)
        conn.execute("DELETE FROM kb_chunks WHERE kb_id=?", (kid,))
        removed_chunks += len(cids)
    conn.execute("DELETE FROM kb_items WHERE id=?", (kid,))
conn.commit()
print(f"删除 kb_items {len(dead_ids)} 条 + kb_chunks {removed_chunks} 片")
print("剩余 gov 条目:", conn.execute("SELECT COUNT(*) FROM kb_items WHERE kind='gov'").fetchone()[0])
conn.close()

# 2) 清源 JSONL
total_removed = 0
for f in glob.glob(os.path.join(HERE, "data", "*.jsonl")):
    recs = [json.loads(l) for l in open(f, encoding="utf-8")]
    keep = [r for r in recs if not DEAD_PREFIX.match((r.get("title", "")).strip())]
    if len(keep) != len(recs):
        with open(f, "w", encoding="utf-8") as out:
            for r in keep:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
        total_removed += len(recs) - len(keep)
        print(f"  {os.path.basename(f)}: 剔除 {len(recs)-len(keep)} 条")
print(f"JSONL 共剔除 {total_removed} 条")
