"""机构名录同步：爬取泰顺县政府门户三栏目 → upsert 进 orgs 表（source='crawl'）。
- 供后端定时线程（每日）与手动接口复用；
- upsert 按门户原名或概况页 URL 匹配，只增改不删；人工修改的展示名称不覆盖；
- 全程 try/except，失败不影响主业务。
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime

from . import db
from .portal_urls import absolute_portal_url

# crawler 目录（爬取脚本在产品根的 crawler/ 下，非 server 包内）
_CRAWLER = os.path.join(os.path.dirname(__file__), "..", "crawler")

# 机构类型：保留政府门户三栏目原始分类（工作部门/直属机构/乡镇），
# 供账号归属按「一级类型 → 二级机构」分组、机构名录按类分栏。
TYPE_MAP = {"工作部门": "工作部门", "直属机构": "直属机构", "乡镇": "乡镇"}

# 同步状态（供 /api/org-directory/sync-status 查询）
_STATE = {"running": False, "last_at": None, "last_ok": None, "last_count": 0, "last_msg": ""}
_LOCK = threading.Lock()


def sync_status() -> dict:
    return dict(_STATE)


def _upsert(conn, orgs: list[dict]) -> int:
    gov = conn.execute("SELECT id FROM orgs WHERE name='泰顺县人民政府'").fetchone()
    gov_id = gov["id"] if gov else None
    ins = upd = 0
    for i, o in enumerate(orgs):
        name = o.get("name", "").strip()
        if not name:
            continue
        typ = TYPE_MAP.get(o.get("type"), "工作部门")
        source_url = absolute_portal_url(o.get("gaikuang_url"))
        row = None
        if source_url:
            row = conn.execute(
                """SELECT id,name,name_customized FROM orgs
                   WHERE source='crawl' AND gaikuang_url=? LIMIT 1""",
                (source_url,),
            ).fetchone()
        if not row:
            row = conn.execute(
                """SELECT id,name,name_customized FROM orgs
                   WHERE source='crawl' AND source_name=? LIMIT 1""",
                (name,),
            ).fetchone()
        if not row:
            row = conn.execute(
                """SELECT id,name,name_customized FROM orgs
                   WHERE source='crawl' AND name=? LIMIT 1""",
                (name,),
            ).fetchone()
        if row:
            display_name = row["name"] if row["name_customized"] else name
            conn.execute(
                """UPDATE orgs SET name=?,source_name=?,type=?,short=?,duty=?,phone=?,
                     address=?,gaikuang_url=? WHERE id=?""",
                (display_name, name, typ, o.get("short", ""), o.get("duty", ""),
                 o.get("phone", ""), o.get("address", ""), source_url, row["id"]),
            )
            conn.execute(
                "UPDATE users SET org=? WHERE org_id=?", (display_name, row["id"])
            )
            upd += 1
        else:
            conn.execute(
                """INSERT INTO orgs(
                     name,source_name,name_customized,parent_id,type,code,sort,short,duty,
                     phone,address,gaikuang_url,source
                   ) VALUES(?,?,0,?,?,?,?,?,?,?,?,?,'crawl')""",
                (name, name, gov_id, typ, "", 100 + i, o.get("short", ""),
                 o.get("duty", ""), o.get("phone", ""), o.get("address", ""), source_url),
            )
            ins += 1
    # 新同步到的机构可承接旧版仅按名称保存的文号绑定。
    db.backfill_wenhao_org_ids(conn)
    conn.commit()
    return ins + upd


def run_sync() -> dict:
    """执行一次同步（爬取+入库）。返回结果 dict。并发保护：同时只跑一个。"""
    with _LOCK:
        if _STATE["running"]:
            return {"ok": False, "msg": "同步进行中，请稍候"}
        _STATE["running"] = True
    try:
        if _CRAWLER not in sys.path:
            sys.path.insert(0, _CRAWLER)
        import crawl_orgs  # 延迟导入：避免后端启动就加载爬取依赖
        orgs = crawl_orgs.crawl_all(verbose=False)
        if not orgs:
            raise RuntimeError("未爬取到任何机构（政府网结构可能变化或网络不可达）")
        conn = db.get_conn()
        n = _upsert(conn, orgs)
        db.audit(conn, "", "系统", "机构同步", f"同步 {len(orgs)} 个机构，写入 {n} 条")
        conn.close()
        _STATE.update(last_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      last_ok=True, last_count=len(orgs), last_msg=f"同步成功，{len(orgs)} 个机构")
        return {"ok": True, "count": len(orgs), "written": n}
    except Exception as e:
        _STATE.update(last_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      last_ok=False, last_msg=f"同步失败：{type(e).__name__}: {e}")
        return {"ok": False, "msg": str(e)}
    finally:
        _STATE["running"] = False


def start_scheduler(interval_hours: float = 24.0):
    """后台守护线程：每 interval_hours 跑一次同步。首次延迟 5 分钟（避开启动预热高峰）。
    机构数据变化极慢，默认每日一次；失败自动等下个周期重试，不打断主业务。"""
    def _loop():
        time.sleep(300)  # 启动后 5 分钟再首跑
        while True:
            try:
                r = run_sync()
                print(f"[org_sync] 定时同步：{r}", flush=True)
            except Exception as e:
                print(f"[org_sync] 定时同步异常: {e}", flush=True)
            time.sleep(interval_hours * 3600)

    t = threading.Thread(target=_loop, daemon=True, name="org-sync")
    t.start()
    print(f"[org_sync] 定时同步已启动（每 {interval_hours} 小时）", flush=True)
