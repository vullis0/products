"""规模探测：5个栏目各有多少条文件(一次大pageSize请求)。"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from crawl import COLUMNS, column_query, list_page

total = 0
for cid, name in COLUMNS.items():
    try:
        q = column_query(cid)
        items = list_page(q, 1, page_size=99999)
        print(f"  {name} (col{cid}): {len(items)} 条")
        total += len(items)
    except Exception as e:
        print(f"  {name} (col{cid}): 探测失败 {type(e).__name__}: {e}")
print(f"合计约 {total} 条")
