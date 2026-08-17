#!/usr/bin/env python3
"""判定基线评测 —— ADR 落地「不退步门禁」的锚点。
跑现状 advise.advise() 对金标准回归集(baseline_cases.json)，出分桶判对率。
隔离：临时库(YSGK_DB_PATH)，绝不碰 live data/app.db。真实模型需 env 配好 LLM key。

用法（从产品根 /workspace/products/taishun-ysgk 运行）：
  YSGK_DB_PATH=/tmp/ysgk_baseline.db .venv/bin/python -m server.eval.run_baseline
  可选 --limit N 只跑前 N 条冒烟。
结果写 server/eval/results/baseline_<ts>.json，并打印摘要。
"""
import os, sys, json, time

HERE = os.path.dirname(os.path.abspath(__file__))
CASES_FILE = os.path.join(HERE, "baseline_cases.json")
RESULTS_DIR = os.path.join(HERE, "results")


def score(pred: dict, case: dict) -> bool:
    """判对规则（见 baseline_cases.json._meta.scoring）。"""
    accept = case["accept_doc_types"]
    gold = case["gold"]
    disc = case.get("discretionary", False)
    if pred["doc"] not in accept:
        return False
    if disc:               # 自由裁量条：doc 落在可接受集合即算过，不苛求具体情形
        return True
    if gold.get("qingxing"):
        if not (set(pred.get("qingxingCodes") or []) & set(gold["qingxing"])):
            return False
    if gold.get("open_type"):
        if (pred.get("openType") or "") != gold["open_type"]:
            return False
    return True


def main():
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    from server import db, advise  # 延迟导入：需 YSGK_DB_PATH 已在 env
    print(f"[setup] 临时库 {os.environ.get('YSGK_DB_PATH', '(未设!)')}")
    db.init_db(force=True)         # 建库+种子（含知识库供 rag 检索）
    conn = db.get_conn()

    data = json.load(open(CASES_FILE, encoding="utf-8"))
    cases = data["cases"][:limit] if limit else data["cases"]
    print(f"[run] 金标准 {len(cases)} 条，逐条判定…（真实 LLM 每条约 15-20s）\n")

    rows, live_n = [], 0
    t0 = time.time()
    for i, c in enumerate(cases, 1):
        case = {"id": c["id"], "content": c["content"], "applicant": "评测",
                "recv_date": "2026-07-19", "channel": "网上申请", "org_id": None}
        # 按 org_scenario 设办理机关(县府办 code=泰 / 普通机构用非泰代字)，供『不属本机关』分流判定
        scen = c.get("org_scenario")
        org = ({"org_code": "泰", "org_name": "县政府办公室"} if scen == "县府办"
               else {"org_code": "泰住建", "org_name": "某工作部门"} if scen == "普通机构"
               else None)
        try:
            # composite 桶走真实诉求路径 advise_item(诉求模式)，其余走整件 advise(件级模式)
            if c["bucket"] == "composite":
                res = advise.advise_item(conn, c["content"], org=org)
            else:
                res = advise.advise(conn, case, org=org)
        except Exception as e:
            res = {"doc": f"[ERR:{type(e).__name__}]", "openType": "", "qingxingCodes": [],
                   "confidence": 0, "llm_live": False}
        ok = score(res, c)
        live_n += 1 if res.get("llm_live") else 0
        rows.append({"id": c["id"], "bucket": c["bucket"], "discretionary": c.get("discretionary", False),
                     "gold": c["gold"], "pred": {"doc": res["doc"], "openType": res.get("openType", ""),
                     "qingxingCodes": res.get("qingxingCodes", []), "confidence": res.get("confidence", 0),
                     "llm_live": res.get("llm_live", False)}, "correct": ok})
        print(f"  {'✓' if ok else '✗'} [{c['bucket']:<17}] {c['id']:<8} "
              f"gold={c['gold']['doc_type']}/{c['gold'].get('open_type','')}"
              f"{c['gold'].get('qingxing','')}  pred={res['doc']}/{res.get('openType','')}"
              f"{res.get('qingxingCodes',[])} conf={res.get('confidence',0)}")
    conn.close()

    # ---- 分桶汇总 ----
    buckets = {}
    for r in rows:
        b = buckets.setdefault(r["bucket"], {"n": 0, "pass": 0, "conf_sum": 0, "overconf": 0})
        b["n"] += 1
        b["pass"] += 1 if r["correct"] else 0
        b["conf_sum"] += r["pred"]["confidence"]
        if r["discretionary"] and r["pred"]["confidence"] >= 85:
            b["overconf"] += 1
    total = len(rows); passed = sum(1 for r in rows if r["correct"])

    print("\n" + "=" * 68)
    print(f"基线判对率：{passed}/{total} = {passed/total*100:.1f}%   "
          f"(真实LLM {live_n}/{total} 条，{'✅全live' if live_n==total else '⚠含降级'})")
    print(f"耗时 {time.time()-t0:.0f}s\n分桶：")
    print(f"  {'桶':<20}{'条数':>5}{'判对':>5}{'判对率':>8}{'均把握度':>9}")
    for b, s in buckets.items():
        extra = f"  过度自信×{s['overconf']}" if s["overconf"] else ""
        print(f"  {b:<20}{s['n']:>5}{s['pass']:>5}{s['pass']/s['n']*100:>7.0f}%"
              f"{s['conf_sum']/s['n']:>8.0f}{extra}")

    os.makedirs(RESULTS_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = os.path.join(RESULTS_DIR, f"baseline_{ts}.json")
    json.dump({"ts": ts, "total": total, "passed": passed, "rate": passed / total,
               "live_n": live_n, "buckets": buckets, "rows": rows},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n结果存 {out}")
    print("此判对率即『不退步门禁』基线：ADR 重构后须分桶 ≥ 此，方可切换。")


if __name__ == "__main__":
    main()
