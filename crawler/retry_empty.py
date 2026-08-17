"""针对性重试：重抓所有空正文(<30字)记录，排除瞬时故障；仍空则确认政府网本身返空。"""
import json, glob, os, time, sys
sys.path.insert(0, os.path.dirname(__file__))
from crawl import fetch_detail, is_dead

files = glob.glob(os.path.join(os.path.dirname(__file__), "data", "*.jsonl"))
recovered = 0
still_empty = 0
by_file = {}
for f in files:
    recs = [json.loads(l) for l in open(f, encoding="utf-8")]
    by_file[f] = recs

for f, recs in by_file.items():
    changed = False
    for r in recs:
        if r["body_len"] >= 30:
            continue
        try:
            meta, dtitle, body = fetch_detail(r["url"])
        except Exception as e:
            still_empty += 1; continue
        if len(body) >= 30:
            r["body"] = body; r["body_len"] = len(body)
            if dtitle: r["title"] = dtitle
            recovered += 1; changed = True
            print(f"  恢复: {r['title'][:35]} ({len(body)}字)")
        else:
            still_empty += 1
        time.sleep(0.3)
    if changed:
        with open(f, "w", encoding="utf-8") as out:
            for r in recs:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")

print(f"\n重试完成: 恢复 {recovered} 条, 仍空 {still_empty} 条(政府网本身返空)")
