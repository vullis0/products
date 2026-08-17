#!/usr/bin/env python3
"""把 crawl_orgs.py 产出的机构名录 orgs_crawl.json 灌进 orgs 表（source='crawl'）。
- 与账号归属树的手工节点（source 为空）并存于同一张 orgs 表；
- 按 name upsert：已存在（同 source='crawl'）则更新职责/电话/地址，避免重复。
先跑 db 迁移补列（duty/phone/address/gaikuang_url/source），再 upsert。
"""
import sys, os, json, sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "orgs_crawl.json")
DB = os.path.join(HERE, "..", "data", "app.db")
sys.path.insert(0, os.path.join(HERE, ".."))

from server.portal_urls import absolute_portal_url

# type 归一：爬取的 工作部门/直属机构/乡镇 → orgs.type（与账号树 政府/机关/科室/乡镇 兼容）
TYPE_MAP = {"工作部门": "机关", "直属机构": "机关", "乡镇": "乡镇"}


def main():
    orgs = json.load(open(DATA, encoding="utf-8"))
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    # 确保列存在（复用后端迁移逻辑）
    ins = upd = 0
    # 顶级政府节点（挂到账号树的“泰顺县人民政府”下，无则挂 NULL）
    gov = conn.execute("SELECT id FROM orgs WHERE name='泰顺县人民政府'").fetchone()
    gov_id = gov["id"] if gov else None
    for i, o in enumerate(orgs):
        name = o["name"]
        typ = TYPE_MAP.get(o.get("type"), "机关")
        source_url = absolute_portal_url(o.get("gaikuang_url"))
        row = conn.execute("SELECT id FROM orgs WHERE name=? AND source='crawl'", (name,)).fetchone()
        if row:
            conn.execute(
                "UPDATE orgs SET type=?, duty=?, phone=?, address=?, gaikuang_url=? WHERE id=?",
                (typ, o.get("duty", ""), o.get("phone", ""), o.get("address", ""),
                 source_url, row["id"]))
            upd += 1
        else:
            conn.execute(
                "INSERT INTO orgs(name,parent_id,type,code,sort,duty,phone,address,gaikuang_url,source) "
                "VALUES(?,?,?,?,?,?,?,?,?, 'crawl')",
                (name, gov_id, typ, "", 100 + i, o.get("duty", ""), o.get("phone", ""),
                 o.get("address", ""), source_url))
            ins += 1
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM orgs WHERE source='crawl'").fetchone()[0]
    conn.close()
    print(f"✓ 机构名录入库：新增 {ins}，更新 {upd}，当前爬取机构共 {total} 个")


if __name__ == "__main__":
    main()
