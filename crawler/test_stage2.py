"""验证 stage2：rag.retrieve_kb 语义检索质量 + 内存缓存速度 + advise._kb_hits 分组。"""
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from server import db, rag, advise

conn = db.get_conn()
print("kb向量:", conn.execute("SELECT COUNT(*) FROM chunk_vectors WHERE source='kb'").fetchone()[0])

scenarios = [
    "征地补偿的区片综合地价标准",
    "申请公开农村宅基地审批相关规定",
    "2026年义务教育阶段学校招生入学政策",
    "财政专项资金管理使用办法",
    "我想申请公开某企业的商业秘密和合同",  # 应低相关/少命中
]
for q in scenarios:
    t0 = time.time()
    hits = rag.retrieve_kb(conn, q, k=4)
    dt = (time.time() - t0) * 1000
    print(f"\n【{q}】  {len(hits)}条  {dt:.0f}ms")
    for h in hits:
        print(f"  {h['score']:.3f} [{h['kind']}/{h['category']}] {h['name'][:36]}")

# 缓存速度：第二次查询应显著更快
t0 = time.time(); rag.retrieve_kb(conn, "测试缓存", k=4); print(f"\n二次查询(热缓存): {(time.time()-t0)*1000:.0f}ms")

# advise._kb_hits 分组结构
print("\n=== advise._kb_hits 分组 ===")
groups = advise._kb_hits(conn, "申请公开征地补偿标准和安置方案")
for g in groups:
    print(f"  [{g['src']}] {len(g['items'])}条")
    for it in g["items"]:
        print(f"     rel{it['rel']} {it['t'][:34]}")
conn.close()
