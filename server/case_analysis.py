"""办件级 AI 研判任务。

对外只暴露快速启动和启动恢复；模型调用、逐项状态与整件状态在后台统一推进。
数据库条件更新是防重复的最终边界，前端禁用按钮仅用于交互反馈。
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from . import advise, assist_query, case_context, db, pre_letters


ACTIVE_STATES = ("pending", "running")
_ANALYSIS_SEM = threading.Semaphore(int(os.getenv("CASE_ANALYSIS_CONCURRENCY", "2")))


def _item_concurrency() -> int:
    """读取单件事项并发数；容器环境变量在进程重启后生效。"""
    try:
        configured = int(os.getenv("CASE_ANALYSIS_ITEM_CONCURRENCY", "2"))
    except (TypeError, ValueError):
        configured = 2
    return max(1, min(8, configured))


def settings() -> dict[str, int]:
    """返回可观测的判研运行参数，便于部署后确认容器配置。"""
    return {"item_concurrency": _item_concurrency(), "item_concurrency_max": 8}


class CaseNotFound(LookupError):
    pass


class AlreadyRunning(RuntimeError):
    def __init__(self, state: str):
        super().__init__("AI 研判正在进行中")
        self.state = state


def autostart_enabled() -> bool:
    return os.getenv("CASE_ANALYSIS_AUTOSTART", "1").strip() != "0"


def _org_context(conn, case_id: str) -> dict | None:
    row = conn.execute(
        "SELECT o.code AS org_code, o.name AS org_name, o.duty AS duty "
        "FROM cases c LEFT JOIN orgs o ON o.id=c.org_id WHERE c.id=?",
        (case_id,),
    ).fetchone()
    if not row or not (row["org_code"] or row["org_name"]):
        return None
    return {
        "org_code": row["org_code"] or "",
        "org_name": row["org_name"] or "",
        "duty": row["duty"] or "",
    }


def _retrieval_query(item) -> str:
    resolved = item["text_resolved"] or item["text"] or ""
    try:
        keywords = json.loads(item["keywords"] or "[]")
    except (TypeError, json.JSONDecodeError):
        keywords = []
    if not isinstance(keywords, list):
        keywords = []
    terms = [resolved] + [str(value).strip() for value in keywords if str(value).strip()]
    return " ".join(dict.fromkeys(value for value in terms if value))


def _spawn(case_id: str, actor: str) -> None:
    threading.Thread(
        target=_run,
        args=(case_id, actor),
        daemon=True,
        name=f"case-analysis-{case_id}",
    ).start()


def _mark_error(case_id: str, error: Exception | str) -> None:
    message = str(error).strip() or "AI 研判失败"
    conn = db.get_conn()
    try:
        conn.execute(
            "UPDATE cases SET ai_state='error',ai_done=0,ai_error=?,"
            "ai_finished_at=datetime('now','localtime'),updated_at=datetime('now','localtime') "
            "WHERE id=? AND ai_state IN ('pending','running')",
            (message[:500], case_id),
        )
        conn.commit()
    finally:
        conn.close()


def _prepare_items_for_new_run(conn, case_id: str) -> int:
    """清空可撤销的人工研判状态；已发函或已有回执的业务事实继续保留。"""
    reset = conn.execute(
        """UPDATE case_items
           SET type='',open_type='',qingxing_code='',reason='',law='',source='',
               adopted='[]',hits='[]',attach='[]',confirmed=0,
               pre_letter=NULL,pre_letter_ok=NULL,pre_letter_sent=0,pre_letter_reply=NULL,
               retrieval_state='pending',advise_result=NULL
           WHERE case_id=?
             AND COALESCE(pre_letter_sent,0)=0
             AND TRIM(COALESCE(pre_letter_reply,''))=''""",
        (case_id,),
    ).rowcount
    conn.execute(
        """UPDATE case_items SET retrieval_state='done'
           WHERE case_id=?
             AND (COALESCE(pre_letter_sent,0)=1
                  OR TRIM(COALESCE(pre_letter_reply,''))<>'')""",
        (case_id,),
    )
    return reset


def start(
    case_id: str,
    actor: str = "系统",
    org_id: int | None = None,
    *,
    material_owner: str | None = None,
) -> dict:
    """原子认领一次整件研判并立即返回；模型调用在守护线程中执行。"""
    owner_marker = "*" if material_owner is None else material_owner
    conn = db.get_conn()
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        claimed = conn.execute(
            """UPDATE cases
               SET ai_state='pending',ai_done=0,ai_error='',ai_org_id=COALESCE(?,org_id),
                   ai_material_owner=?,
                   ai_run_no=COALESCE(ai_run_no,0)+1,
                   ai_started_at=NULL,ai_finished_at=NULL,
                   updated_at=datetime('now','localtime')
               WHERE id=? AND COALESCE(ai_state,'') NOT IN ('pending','running')""",
            (org_id, owner_marker, case_id),
        ).rowcount
        if claimed != 1:
            row = conn.execute("SELECT ai_state FROM cases WHERE id=?", (case_id,)).fetchone()
            if not row:
                raise CaseNotFound(case_id)
            raise AlreadyRunning(row["ai_state"] or "running")
        reset_items = _prepare_items_for_new_run(conn, case_id)
        row = conn.execute(
            "SELECT ai_run_no FROM cases WHERE id=?", (case_id,)
        ).fetchone()
        conn.commit()
        db.audit(
            conn,
            case_id,
            actor or "系统",
            "启动AI研判",
            f"第 {row['ai_run_no']} 次；重置 {reset_items} 项可撤销人工状态",
        )
        run_no = int(row["ai_run_no"] or 0)
    finally:
        conn.close()

    try:
        _spawn(case_id, actor or "系统")
    except Exception as exc:
        _mark_error(case_id, exc)
        raise
    return {"ok": True, "state": "pending", "run_no": run_no}


def resume_incomplete() -> int:
    """服务重启后恢复被进程中断的活动任务，不把恢复算作一次重新研判。"""
    if not autostart_enabled():
        return 0
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id FROM cases WHERE ai_state IN ('pending','running') ORDER BY created_at"
        ).fetchall()
        case_ids = [row["id"] for row in rows]
        for case_id in case_ids:
            conn.execute(
                "UPDATE cases SET ai_state='pending',ai_started_at=NULL,ai_finished_at=NULL "
                "WHERE id=?",
                (case_id,),
            )
            conn.execute(
                "UPDATE case_items SET retrieval_state='pending' "
                "WHERE case_id=? AND retrieval_state IN ('pending','searching')",
                (case_id,),
            )
        conn.commit()
    finally:
        conn.close()
    for case_id in case_ids:
        _spawn(case_id, "系统恢复")
    return len(case_ids)


def _summary(result: dict) -> dict:
    summary = {
        "doc": result.get("doc", ""),
        "openType": result.get("openType", ""),
        "qingxing": result.get("qingxing", ""),
        "qingxingCodes": result.get("qingxingCodes", []),
        "lawRefs": result.get("lawRefs", []),
        "templateVerdict": result.get("templateVerdict"),
        "defaultAdopted": result.get("defaultAdopted", []),
        "suggest": result.get("suggest", ""),
        "confidence": result.get("confidence", 0),
        "llm_live": bool(result.get("llm_live")),
        "decisionStatus": result.get("decisionStatus", "ready"),
        "requiredActions": result.get("requiredActions", []),
        "nonpublicAssessments": result.get("nonpublicAssessments", []),
        "requestNonpublicScreen": result.get("requestNonpublicScreen", {}),
        "thirdPartyAssessment": result.get("thirdPartyAssessment", {}),
    }
    if isinstance(result.get("dutyAssessment"), dict):
        summary.update({
            "dutyAssessment": result["dutyAssessment"],
            "dutyPromptVersion": result.get("dutyPromptVersion", ""),
            "dutyOrgId": result.get("dutyOrgId"),
        })
    if result.get("assistApplied") is True:
        summary.update({
            "assistAssessment": result.get("assistAssessment"),
            "assistPromptVersion": result.get("assistPromptVersion", ""),
            "assistApplied": True,
            "assistSource": result.get("assistSource", ""),
        })
    return summary


def _precompute_duty_assessments(conn, case_id: str) -> None:
    """整件一次性计算各诉求职责归属；失败只落待核实，不影响公开性研判。"""
    case = conn.execute(
        "SELECT COALESCE(ai_org_id,org_id) AS duty_org_id FROM cases WHERE id=?",
        (case_id,),
    ).fetchone()
    rows = conn.execute(
        "SELECT no,text,text_resolved,type,advise_result FROM case_items "
        "WHERE case_id=? ORDER BY no",
        (case_id,),
    ).fetchall()
    candidates = []
    for row in rows:
        try:
            saved = json.loads(row["advise_result"] or "{}")
        except (TypeError, json.JSONDecodeError):
            saved = {}
        if (row["type"] or "").strip() == "协助查询函" and saved.get("assistApplied") is True:
            continue
        candidates.append({
            "item_no": int(row["no"]),
            "request": row["text_resolved"] or row["text"] or "",
            "requested_object": "",
            "agency_hint": "",
            "location": "",
            "search_tags": [],
        })
    if not candidates:
        return
    org_id = case["duty_org_id"] if case else None
    try:
        if org_id is None:
            raise assist_query.AssistQueryError("当前研判无法确定账号机构")
        duty_result = assist_query.assess_with_org(conn, candidates, int(org_id))
    except Exception as exc:
        print(f"[case-analysis] {case_id} 职责归属待核实: {exc}", flush=True)
        duty_result = assist_query.unavailable_assessment(candidates, str(exc))
    by_no = {int(item["item_no"]): item for item in duty_result.get("items") or []}
    for row in rows:
        assessment = by_no.get(int(row["no"]))
        if assessment is None:
            continue
        try:
            saved = json.loads(row["advise_result"] or "{}")
        except (TypeError, json.JSONDecodeError):
            saved = {}
        saved = assist_query.attach_duty_assessment(saved, assessment, org_id=org_id)
        conn.execute(
            "UPDATE case_items SET advise_result=? WHERE case_id=? AND no=?",
            (json.dumps(saved, ensure_ascii=False), case_id, row["no"]),
        )
    conn.commit()


def progress(items) -> dict:
    """把逐项数据库状态归一为前端轮询所需的稳定进度结构。"""
    counts = {"pending": 0, "running": 0, "done": 0, "error": 0}
    for item in items:
        state = item["retrieval_state"] if hasattr(item, "keys") else item.get("retrieval_state")
        state = state or "pending"
        key = "running" if state == "searching" else state
        if key not in counts:
            key = "pending"
        counts[key] += 1
    counts["total"] = sum(counts.values())
    counts["completed"] = counts["done"] + counts["error"]
    return {
        "total": counts["total"],
        "pending": counts["pending"],
        "running": counts["running"],
        "done": counts["done"],
        "error": counts["error"],
        "completed": counts["completed"],
    }


def _run_item(
    case_id: str,
    no: int,
    org: dict | None,
    shared_owner: str | None = None,
) -> None:
    """研判一个申请事项；每个任务使用可真正关闭的独立 SQLite 连接。"""
    conn = db._raw_conn()
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        claimed = conn.execute(
            "UPDATE case_items SET retrieval_state='searching' WHERE case_id=? AND no=? "
            "AND retrieval_state IN ('pending','error','')",
            (case_id, no),
        ).rowcount
        conn.commit()
        if claimed != 1:
            return
        item = conn.execute(
            "SELECT no,text,text_resolved,keywords,type,adopted,pre_letter,advise_result "
            "FROM case_items WHERE case_id=? AND no=?",
            (case_id, no),
        ).fetchone()
        if not item:
            raise LookupError("申请事项不存在")
        if (item["type"] or "").strip() == "协助查询函" and item["pre_letter"] == "assist":
            conn.execute(
                "UPDATE case_items SET retrieval_state='done' "
                "WHERE case_id=? AND no=? AND retrieval_state='searching'",
                (case_id, no),
            )
            conn.commit()
            return
        text = item["text_resolved"] or item["text"] or ""
        try:
            prior_advice = json.loads(item["advise_result"] or "{}")
        except (TypeError, json.JSONDecodeError):
            prior_advice = {}
        duty_assessment = prior_advice.get("dutyAssessment")
        result = advise.advise_item(
            conn,
            text,
            item["type"] or "",
            retrieval_query=_retrieval_query(item),
            org=org,
            duty_assessment=duty_assessment,
            request_context=case_context.item_judgement_context(conn, case_id, no),
            shared_owner=shared_owner,
        )
        if isinstance(duty_assessment, dict):
            result = assist_query.attach_duty_assessment(
                result,
                duty_assessment,
                org_id=prior_advice.get("dutyOrgId"),
            )
        item_summary = _summary(result)
        try:
            existing_adopted = json.loads(item["adopted"] or "[]")
        except (TypeError, json.JSONDecodeError):
            existing_adopted = []
        adopted = advise.preserve_adopted_keys(
            result.get("hits") or [], existing_adopted
        )
        adopted.extend(
            key for key in (result.get("defaultAdopted") or []) if key not in adopted
        )
        conn.execute(
            "UPDATE case_items SET hits=?,adopted=?,advise_result=?,retrieval_state='done' "
            "WHERE case_id=? AND no=? AND retrieval_state='searching'",
            (
                json.dumps(result.get("hits", []), ensure_ascii=False),
                json.dumps(adopted, ensure_ascii=False),
                json.dumps(item_summary, ensure_ascii=False),
                case_id,
                no,
            ),
        )
        # 清除旧版本 AI 自动生成、尚未人工处理的协助函建议；人工选择或已发函状态不受影响。
        pre_letters.clear_unconfirmed_assist_suggestion(conn, case_id, no)
        conn.commit()
        try:
            db.log_verdict(
                conn,
                case_id=case_id,
                item_no=no,
                stage="advise",
                actor="泰小助",
                content=item["text"] or "",
                doc_type=result.get("doc", ""),
                open_type=result.get("openType", ""),
                qingxing=result.get("qingxingCodes", []),
                reason=result.get("qingxing", ""),
                law="、".join(result.get("lawRefs", []) or []),
                confidence=result.get("confidence"),
                llm_live=result.get("llm_live"),
            )
        except Exception:
            pass
    except Exception:
        try:
            conn.rollback()
            conn.execute(
                "UPDATE case_items SET retrieval_state='error' "
                "WHERE case_id=? AND no=? AND retrieval_state='searching'",
                (case_id, no),
            )
            conn.commit()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _run_items(case_id: str, shared_owner: str | None = None) -> dict:
    """有界并发逐项研判；单项状态条件是防误启动重复执行的最终边界。"""
    conn = db.get_conn()
    errors: list[str] = []
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        org = _org_context(conn, case_id)
        # 职责事实要先进入公开性研判，才能依法区分 WF1 与 WF2。
        _precompute_duty_assessments(conn, case_id)
        rows = conn.execute(
            "SELECT no,text,text_resolved FROM case_items "
            "WHERE case_id=? AND retrieval_state IN ('pending','error','') ORDER BY no",
            (case_id,),
        ).fetchall()
        item_nos = [int(item["no"]) for item in rows]
        if item_nos:
            workers = min(_item_concurrency(), len(item_nos))
            with ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix=f"case-item-{case_id}",
            ) as executor:
                futures = {
                    executor.submit(_run_item, case_id, no, org, shared_owner): no
                    for no in item_nos
                }
                for future in as_completed(futures):
                    no = futures[future]
                    try:
                        future.result()
                    except Exception as exc:
                        errors.append(f"第 {no} 项：{exc}")

        saved = conn.execute(
            "SELECT no,advise_result,hits,retrieval_state FROM case_items "
            "WHERE case_id=? ORDER BY no",
            (case_id,),
        ).fetchall()
        if errors or any(row["retrieval_state"] != "done" for row in saved):
            raise RuntimeError("；".join(errors) or "存在未完成的申请事项")
        items = []
        for row in saved:
            item_summary = json.loads(row["advise_result"] or "{}")
            items.append(
                {
                    "no": row["no"],
                    "advise": item_summary,
                    "hits": json.loads(row["hits"] or "[]"),
                }
            )
        return {
            "mode": "items",
            "items": items,
            "groups": [],
            "suggest": f"已完成 {len(items)} 个申请事项的逐项研判",
            "llm_live": bool(items) and all(it["advise"].get("llm_live") for it in items),
        }
    finally:
        conn.close()


def _run_case(case_id: str, shared_owner: str | None = None) -> dict:
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise CaseNotFound(case_id)
        case = db.row_to_case(row)
        result = advise.advise(
            conn,
            case,
            org=_org_context(conn, case_id),
            shared_owner=shared_owner,
        )
        if result.get("decisionStatus") == "error":
            raise RuntimeError(result.get("suggest") or "AI研判失败")
        try:
            db.log_verdict(
                conn,
                case_id=case_id,
                item_no=None,
                stage="advise",
                actor="泰小助",
                content=case.get("content", ""),
                doc_type=result.get("doc", ""),
                open_type=result.get("openType", ""),
                qingxing=result.get("qingxingCodes", []),
                reason=result.get("qingxing", ""),
                law="、".join(result.get("lawRefs", []) or []),
                confidence=result.get("confidence"),
                llm_live=result.get("llm_live"),
            )
        except Exception:
            pass
        return result
    finally:
        conn.close()


def _run(case_id: str, actor: str = "系统") -> bool:
    """后台工作入口；只有 pending 状态能认领为 running。"""
    conn = db.get_conn()
    try:
        claimed = conn.execute(
            "UPDATE cases SET ai_state='running',ai_started_at=datetime('now','localtime'),"
            "updated_at=datetime('now','localtime') WHERE id=? AND ai_state='pending'",
            (case_id,),
        ).rowcount
        conn.commit()
        if claimed != 1:
            return False
        has_items = bool(
            conn.execute("SELECT 1 FROM case_items WHERE case_id=? LIMIT 1", (case_id,)).fetchone()
        )
        owner_row = conn.execute(
            "SELECT ai_material_owner FROM cases WHERE id=?", (case_id,)
        ).fetchone()
        owner_marker = owner_row["ai_material_owner"] if owner_row else None
        shared_owner = None if owner_marker in (None, "*") else owner_marker
    finally:
        conn.close()

    try:
        with _ANALYSIS_SEM:
            result = (
                _run_items(case_id, shared_owner)
                if has_items
                else _run_case(case_id, shared_owner)
            )
        conn = db.get_conn()
        try:
            conn.execute(
                "UPDATE cases SET ai_state='done',ai_done=1,ai_error='',advise_result=?,"
                "ai_finished_at=datetime('now','localtime'),updated_at=datetime('now','localtime') "
                "WHERE id=? AND ai_state='running'",
                (json.dumps(result, ensure_ascii=False), case_id),
            )
            conn.commit()
            db.audit(conn, case_id, actor or "系统", "完成AI研判", "后台研判已完成")
        finally:
            conn.close()
        return True
    except Exception as exc:
        _mark_error(case_id, exc)
        conn = db.get_conn()
        try:
            db.audit(conn, case_id, actor or "系统", "AI研判失败", str(exc)[:500])
        finally:
            conn.close()
        print(f"[case-analysis] {case_id} 失败: {exc}", flush=True)
        return False
