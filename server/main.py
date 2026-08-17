"""泰顺依申请公开辅助办理系统 · 后端 API（第一步骨架）。
- 办件/文书/知识库/Copilot 全部走真实 SQLite + LLM；
- 保留『AI 只建议、经办人复核担责』的责任边界。"""
import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, File, Request, Response, Depends, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import db, llm, rag, documents, advise, assist_query, assist_letters, third_party_letters, ingest, embedding, vector_store, reranker, docview, letter, auth, docscan, workday, regulations, legal, access, intake_structure, request_items, document_exports, document_versions, composite_documents, case_analysis, case_context, pre_letters, public_information, public_info_sync, shared_materials, runtime, storage
from .routes import document_versions as document_version_routes, evidence, historical_cases as historical_case_routes, intake_structure as intake_structure_routes, structure, public_info, internal_storage

app = FastAPI(title="泰顺依申请公开辅助办理系统")
app.include_router(structure.router)
app.include_router(intake_structure_routes.router)
app.include_router(evidence.router)
app.include_router(public_info.router)
app.include_router(document_version_routes.router)
app.include_router(internal_storage.router)
app.include_router(historical_case_routes.router)
WEB = Path(
    os.getenv("YSGK_WEB_ROOT") or Path(__file__).resolve().parent.parent / "web"
).expanduser().resolve()


# ---------------- 鉴权拦截（默认开启；本地演示可显式关闭） ----------------
# 默认对除 登录/健康检查/静态资源 外的 /api/* 强制校 token；仅本地 demo 可显式置 AUTH_ENFORCE=0 关闭。
_OPEN_PATHS = {"/api/auth/login", "/api/health"}
_auth_enforced = access.auth_enforced


@app.middleware("http")
async def _auth_gate(request: Request, call_next):
    if _auth_enforced():
        path = request.url.path
        if path.startswith("/api/") and path not in _OPEN_PATHS:
            conn = db.get_conn()
            s = auth.get_session(conn, auth.token_from_request(request))
            conn.close()
            if not s:
                return JSONResponse({"detail": "未登录或会话已过期"}, status_code=401)
    return await call_next(request)


@app.middleware("http")
async def _intake_timing(request: Request, call_next):
    """坐实收件识别请求的生命周期：对 /api/intake/* 记录开始/完成/耗时ms/客户端断连。
    下次再遇『前端显示 OCR 暂不可用』时，日志能直接证明是『后端完成用了X ms、响应回传时客户端已断』，
    用证据取代对『反代 vs 网络』的推测。轻量：只覆盖 intake 前缀，不污染其它访问日志。"""
    path = request.url.path
    if not path.startswith("/api/intake/"):
        return await call_next(request)
    import time as _t
    t0 = _t.monotonic()
    try:
        resp = await call_next(request)
    except Exception as e:
        ms = int((_t.monotonic() - t0) * 1000)
        gone = ""
        try:
            gone = " · 客户端已断连" if await request.is_disconnected() else ""
        except Exception:
            pass
        print(f"[req] {path} 异常中断 {ms}ms{gone}: {type(e).__name__}: {e}")
        raise
    ms = int((_t.monotonic() - t0) * 1000)
    gone = ""
    try:
        gone = " · 客户端已断连(响应可能未送达)" if await request.is_disconnected() else ""
    except Exception:
        pass
    print(f"[req] {path} 完成 {ms}ms status={resp.status_code}{gone}")
    return resp



def _default_password(conn) -> str:
    """默认初始密码：优先 settings.default_password（配置驱动），缺省兜底 Ts@123456。去代码写死。"""
    r = conn.execute("SELECT value FROM settings WHERE key='default_password'").fetchone()
    v = (r["value"] if r else "") or ""
    return v.strip() or "Ts@123456"


def _next_case_id(conn, received_at: datetime) -> str:
    """生成 YYYYMMDDHHMMSS-四位全局流水号；调用方须持有写事务。"""
    max_seq = 0
    for row in conn.execute("SELECT id FROM cases").fetchall():
        existing = row["id"] or ""
        parts = existing.split("-")
        is_current = (
            len(existing) == 19 and existing[:14].isdigit()
            and existing[14] == "-" and existing[15:].isdigit()
        )
        is_legacy = (
            len(parts) == 4 and len(parts[0]) == 6 and parts[0].isdigit()
            and len(parts[1]) == 4 and parts[1].isdigit()
            and len(parts[2]) == 4 and parts[2].isdigit()
            and len(parts[3]) == 4 and parts[3].isdigit()
        )
        if is_current or is_legacy:
            max_seq = max(max_seq, int(parts[-1]))
    if max_seq >= 9999:
        raise HTTPException(409, "受理编号流水已达 9999，请联系系统管理员")
    return f"{received_at.strftime('%Y%m%d%H%M%S')}-{max_seq + 1:04d}"


def _case_org_context(conn, case_id: str) -> dict | None:
    """读取案件受理机构，供件级、逐项和后台预检索使用同一机构判断。"""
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


current_ctx = access.current_ctx
_operator = access._operator
_actor = access._actor
_data_scope = access._data_scope
_scope_sql = access._scope_sql
_apply_scope = access._apply_scope
_case_in_scope = access._case_in_scope
_require_case_scope = access._require_case_scope


def _assist_request_item(item_no: int, text: str) -> dict:
    return {
        "item_no": item_no,
        "request": text,
        "requested_object": "",
        "agency_hint": "",
        "location": "",
        "search_tags": [],
    }


def _assess_for_current_account(conn, request: Request, items: list[dict]) -> dict:
    """职责研判只使用服务端会话账号，客户端不能指定账号或机构。"""
    ctx = current_ctx(request)
    username = (ctx or {}).get("username")
    if not username:
        return assist_query.unavailable_assessment(items, "当前会话无法确定登录账号")
    try:
        return assist_query.assess_with_account(conn, items, username)
    except Exception as exc:
        print(f"[assist-query] 账号 {username} 职责研判待核实: {exc}", flush=True)
        return assist_query.unavailable_assessment(items, str(exc))


def _current_account_org_id(conn, request: Request) -> int | None:
    ctx = current_ctx(request)
    username = (ctx or {}).get("username")
    if not username:
        return None
    row = conn.execute("SELECT org_id FROM users WHERE username=?", (username,)).fetchone()
    return int(row["org_id"]) if row and row["org_id"] is not None else None


def _attach_org_names(conn, cases: list) -> list:
    """给案件 dict 批量补『受理机构名』org_name（按 org_id join orgs，数据驱动，去前端写死映射）。
    一次性 IN 查询避免 N+1；无 org_id 的件 org_name 为空串。"""
    ids = {c.get("org_id") for c in cases if c.get("org_id")}
    m = {}
    if ids:
        q = ",".join("?" * len(ids))
        m = {r["id"]: r["name"] for r in
             conn.execute(f"SELECT id,name FROM orgs WHERE id IN ({q})", tuple(ids))}
    for c in cases:
        c["org_name"] = m.get(c.get("org_id"), "")
    return cases


def _assist_letter_rows(conn, case_id: str, *, include_body: bool = False) -> list[dict]:
    columns = (
        "id,title,status,editor,metadata_json,created_at,updated_at"
        + (",body" if include_body else "")
    )
    rows = conn.execute(
        f"SELECT {columns} FROM documents "
        "WHERE case_id=? AND doc_type='协助查询函' "
        "AND COALESCE(status,'')<>'已合并' ORDER BY id",
        (case_id,),
    ).fetchall()
    return [
        assist_letters.stored_view(row, include_body=include_body)
        for row in rows
    ]


def _third_party_letter_row(
    conn, case_id: str, *, include_body: bool = False
) -> dict | None:
    columns = (
        "id,title,status,editor,metadata_json,created_at,updated_at"
        + (",body" if include_body else "")
    )
    row = conn.execute(
        f"SELECT {columns} FROM documents "
        "WHERE case_id=? AND doc_type='征求第三方意见函' "
        "ORDER BY id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    return (
        third_party_letters.stored_view(row, include_body=include_body)
        if row else None
    )


def _attach_assist_letter_summaries(conn, cases: list[dict]) -> list[dict]:
    case_map = {str(case.get("id")): case for case in cases if case.get("id")}
    for case in case_map.values():
        case["assist_letters"] = []
        case["assist_letter_count"] = 0
    if not case_map:
        return cases
    placeholders = ",".join("?" for _ in case_map)
    rows = conn.execute(
        "SELECT id,case_id,title,status,editor,metadata_json,created_at,updated_at "
        f"FROM documents WHERE doc_type='协助查询函' AND case_id IN ({placeholders}) "
        "AND COALESCE(status,'')<>'已合并' "
        "ORDER BY id",
        tuple(case_map),
    ).fetchall()
    for row in rows:
        case = case_map.get(str(row["case_id"]))
        if case is not None:
            case["assist_letters"].append(assist_letters.stored_view(row))
    for case in case_map.values():
        case["assist_letter_count"] = len(case["assist_letters"])
    return cases


def _attach_third_party_letter_summaries(conn, cases: list[dict]) -> list[dict]:
    case_map = {str(case.get("id")): case for case in cases if case.get("id")}
    for case in case_map.values():
        case["third_party_letter"] = None
        case["has_third_party_letter"] = False
    if not case_map:
        return cases
    placeholders = ",".join("?" for _ in case_map)
    rows = conn.execute(
        "SELECT id,case_id,title,status,editor,metadata_json,created_at,updated_at "
        f"FROM documents WHERE doc_type='征求第三方意见函' "
        f"AND case_id IN ({placeholders}) ORDER BY id DESC",
        tuple(case_map),
    ).fetchall()
    for row in rows:
        case = case_map.get(str(row["case_id"]))
        if case is None or case["third_party_letter"] is not None:
            continue
        case["third_party_letter"] = third_party_letters.stored_view(row)
        case["has_third_party_letter"] = True
    return cases


def _attach_response_document_summaries(conn, cases: list[dict]) -> list[dict]:
    """批量标记办件是否已有答复函草稿/定稿，供列表和详情展示查看入口。"""
    case_map = {str(case.get("id")): case for case in cases if case.get("id")}
    for case in case_map.values():
        case["has_response_document"] = False
        case["response_document"] = None
    if not case_map:
        return cases

    placeholders = ",".join("?" for _ in case_map)
    version_rows = conn.execute(
        """SELECT h.case_id,v.id,v.title,v.kind,v.version,h.updated_at
           FROM document_heads h
           JOIN document_versions v ON v.id=h.current_version_id
           WHERE h.case_id IN ({})""".format(placeholders),
        tuple(case_map),
    ).fetchall()
    for row in version_rows:
        case = case_map.get(str(row["case_id"]))
        if case is None:
            continue
        case["has_response_document"] = True
        case["response_document"] = {
            "id": row["id"],
            "title": row["title"] or "答复函",
            "status": "定稿" if row["kind"] == "FINAL" else "草稿",
            "version": row["version"],
            "updated_at": row["updated_at"] or "",
        }

    legacy_rows = conn.execute(
        """SELECT id,case_id,title,status,updated_at,created_at
           FROM documents
           WHERE case_id IN ({})
             AND (doc_type LIKE '%答复函%' OR title='答复函')
           ORDER BY id DESC""".format(placeholders),
        tuple(case_map),
    ).fetchall()
    for row in legacy_rows:
        case = case_map.get(str(row["case_id"]))
        if case is None or case["has_response_document"]:
            continue
        case["has_response_document"] = True
        case["response_document"] = {
            "id": row["id"],
            "title": row["title"] or "答复函",
            "status": row["status"] or "草稿",
            "version": None,
            "updated_at": row["updated_at"] or row["created_at"] or "",
        }
    return cases


# ---------------- 依申请公开 · per-tab 权限点（单元E）----------------
# 依申请公开列表对外展示 todo/suspend/done 三种业务状态。数据范围(dp)沿用父 'list' 单键。
# list_cases 按 tab 校对应子点『查看』；tab 内的写/办理操作校对应子点『办理』。
# 机构数据范围(G0b) 在权限校验之后仍由 _apply_scope(读 dp['list']) 叠加，绝不绕过。
_TAB_MENU = {
    "todo": "list.todo", "suspend": "list.suspend",
    "done": "list.done",
    # 疑似补正/不予受理为收件工作台菜单，沿用其自身权限点（列表复用同一端点）
    "supplement": "supplement", "reject": "reject",
}


_has_perm = access._has_perm
require_perm = access.require_perm
require_any_list_view = access.require_any_list_view


@app.on_event("startup")
def _startup():
    policy = runtime.current()
    if policy.owns_schema:
        db.init_db()
    else:
        db.verify_ready()
    # 硬预热：启动时【阻塞】加载向量模型，加载不成功直接抛错拒绝启动。
    # 语义（按产品要求）——对外提供服务时向量检索必须已就绪：
    #   · 不在用户首次请求时才加载（消除冷启动延迟/空响应）
    #   · 不静默降级关键词检索（避免"以为在用向量、实则没有"的隐性不一致）
    # 加载失败则 uvicorn lifespan 启动失败、进程退出，由 daemon 按 app.toml 重启重试。
    # SKIP_EMBEDDING_WARMUP=1 可跳过向量预热（用于无向量服务的测试环境）
    skip_embedding_warmup = os.getenv("SKIP_EMBEDDING_WARMUP", "0").strip().lower() in {"1", "true", "yes"}
    if not skip_embedding_warmup:
        model = embedding._load(block=True)
        if model is None:
            raise RuntimeError(
                "向量模型预热失败，拒绝启动。请检查 Embedding provider、地址和模型配置。"
            )
        vector_store.ensure_ready()
        print(f"[startup] 向量模型预热完成，服务就绪: {embedding._MODEL_ID}")
        # 模型已就绪，同步补建法条向量索引（幂等：已建则为 no-op）
        if policy.owns_background_jobs:
            conn = db.get_conn()
            n = rag.index_law(conn)
            conn.close()
            if n:
                print(f"[startup] 法条向量索引已补建 {n} 条")
    else:
        print("[startup] 跳过向量模型预热（SKIP_EMBEDDING_WARMUP=1）")

    # OCR 引擎后台预热：OCR 是软依赖（不可用则降级人工录入），故用 daemon 线程预热，
    # 既不阻塞启动、也不成为硬依赖，但让第一个上传申请表的用户也能秒出识别结果。
    import threading

    def _warm_ocr():
        try:
            from . import ocr
            ocr._load()
        except Exception as e:
            print(f"[startup] OCR 预热跳过: {e}")

    threading.Thread(target=_warm_ocr, daemon=True, name="ocr-warm").start()

    # 向量矩阵内存缓存预热：kb 上万向量首次查询要从 SQLite 读+JSON解析(~30s)，
    # 后台线程提前建好缓存，避免第一个研判/检索请求卡顿。之后查询走热缓存(~百ms)。
    def _warm_vec():
        if vector_store.is_milvus():
            print("[startup] Milvus 模式无需预热本地向量矩阵")
            return
        try:
            c = db.get_conn()
            db.attach_vectors(c)
            rag._get_vectors(c, "law")
            ids, _ = rag._get_vectors(c, "kb")
            c.close()
            print(f"[startup] 向量缓存预热完成: kb {len(ids)} 条")
        except Exception as e:
            print(f"[startup] 向量缓存预热跳过: {e}")

    threading.Thread(target=_warm_vec, daemon=True, name="vec-warm").start()

    # 办件级 AI 研判自愈：服务重启后恢复 pending/running 任务，避免状态永久卡住。
    def _resume_case_analysis():
        try:
            resumed = case_analysis.resume_incomplete()
            if resumed:
                print(f"[startup] 恢复 {resumed} 件中断的 AI 研判", flush=True)
        except Exception as e:
            print(f"[startup] AI 研判恢复跳过: {e}", flush=True)

    if policy.owns_background_jobs:
        threading.Thread(target=_resume_case_analysis, daemon=True, name="case-analysis-resume").start()

    # 机构名录定时同步：后台线程每日爬取政府门户 → upsert orgs 表（可 env ORG_SYNC_HOURS 调）
    if policy.owns_background_jobs:
        try:
            from . import org_sync
            org_sync.start_scheduler(interval_hours=float(os.getenv("ORG_SYNC_HOURS", "24")))
        except Exception as e:
            print(f"[startup] 机构同步调度启动跳过: {e}", flush=True)

    # 公开信息源增量同步：人工按钮与每日调度共用同一互斥任务。
    if policy.owns_background_jobs:
        try:
            from . import public_info_sync
            public_info_sync.start_scheduler(
                interval_hours=float(os.getenv("PUBLIC_INFO_SYNC_HOURS", "24"))
            )
        except Exception as e:
            print(f"[startup] 公开信息同步调度启动跳过: {e}", flush=True)


# ---------------- 基础 ----------------
@app.get("/api/health")
@app.head("/api/health")
def health():
    payload = {
        "runtime": runtime.status(),
        "database": db.backend_name(),
        "analysis": case_analysis.settings(),
    }
    try:
        db.verify_ready()
    except Exception as exc:
        print(f"[health] 数据库不可用: {type(exc).__name__}: {exc}", flush=True)
        return JSONResponse({"ok": False, **payload}, status_code=503)
    return {"ok": True, **payload}


@app.get("/api/llm/status")
def llm_status():
    return llm.status()


@app.get("/api/rag/status")
def rag_status():
    """向量检索能力与索引覆盖情况。"""
    conn = db.get_conn()
    db.attach_vectors(conn)
    marker = vector_store.index_marker()
    law_total = conn.execute("SELECT COUNT(*) c FROM law_chunks").fetchone()["c"]
    law_vec = conn.execute(
        "SELECT COUNT(*) c FROM chunk_vectors WHERE source='law' AND model=?",
        (marker,),
    ).fetchone()["c"]
    kb_total = conn.execute("SELECT COUNT(*) c FROM kb_chunks").fetchone()["c"]
    kb_vec = conn.execute(
        "SELECT COUNT(*) c FROM chunk_vectors WHERE source='kb' AND model=?",
        (marker,),
    ).fetchone()["c"]
    conn.close()
    return {
        "vector_available": embedding.available(),
        "model": embedding._MODEL_ID if embedding.available() else None,
        "dimension": embedding.DIM if embedding.available() else None,
        "mode": vector_store.provider() if embedding.available() else "keyword",
        "vector_store": vector_store.status(),
        "reranker": reranker.status(),
        "law": {"total": law_total, "indexed": law_vec},
        "kb": {"total": kb_total, "indexed": kb_vec},
    }


# ---------------- 办件总览 ----------------
@app.get("/api/overview", dependencies=[Depends(require_any_list_view())])
def overview(request: Request):
    ctx = current_ctx(request)
    conn = db.get_conn()
    where, params = _apply_scope("", [], ctx)
    sql = "SELECT * FROM cases" + (f" WHERE {where}" if where else "")
    rows = [db.row_to_case(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()

    # 临期/超期按工作日历实时算：剩余工作日 = 今天→截止（负=已超期）。
    _today_ov = datetime.now().date()

    def _wd_left(c):
        try:
            return workday.workdays_between(_today_ov, c["due_date"])
        except Exception:
            return None

    active = [c for c in rows if c["status"] != "已办结"]
    _open = [(c, _wd_left(c)) for c in active]
    soon = [c for c, l in _open if l is not None and 0 <= l <= 3]   # 临期：剩余≤3工作日
    over = [c for c, l in _open if l is not None and l < 0]         # 已超期
    warn_rows = [c for c, l in sorted(_open, key=lambda x: (x[1] is None, x[1] if x[1] is not None else 99999))
                 if l is not None and l <= 3]                       # 预警(临期+超期)，按剩余工作日升序
    return {
        "new_month": len(active),
        "processing": len([c for c in rows if c["status"] == "办理中"]),
        "soon": len(soon),
        "over": len(over),
        "warn": warn_rows,
    }


@app.get("/api/workday/due")
def workday_due(recv: str, workdays: int = 20):
    """按工作日历算法定截止日：自收件次日起 N 个工作日（默认20，《条例》第33条），
    剔周末+法定节假日、含调休上班日。供收件页「收件时间↔截止时间」联动。
    返回 {recv, due, workdays, covered}；covered=False 表示该年节假日表未维护（仅剔周末）。"""
    if not 1 <= workdays <= 60:
        raise HTTPException(400, "工作日数量应在 1 至 60 之间")
    try:
        rd = workday._to_date(recv)
    except Exception:
        raise HTTPException(400, "收件日期格式应为 YYYY-MM-DD")
    due = workday.add_workdays(rd, workdays)
    return {"recv": rd.isoformat(), "due": due.isoformat(),
            "workdays": workdays, "covered": workday.covered_year(due)}


# ---------------- 办件列表/详情 ----------------
# 列表检索：业务类型（内容关键词映射，与前端 itemCategory 同口径）+ kw（申请主体/电话/内容）。
# 过滤在 G0b 数据范围之上叠加，绝不绕过机构隔离。
_CATEGORY_KW = {
    "信访举报": ["举报", "投诉"],
    "生态环境": ["排污", "环境", "企业"],
    "征地补偿": ["征地", "补偿", "道路"],
    "宅基地": ["宅基地"],
    "土地出让": ["土地", "出让"],
    "工程建设": ["工程", "招投标", "立项"],
}


def _filter_sql(kw: str, category: str, alias: str = ""):
    """列表检索 where 片段：kw 匹配 申请主体/电话/内容 LIKE；category 按内容关键词。"""
    p = f"{alias}." if alias else ""
    frags, params = [], []
    kw = (kw or "").strip()
    if kw:
        like = f"%{kw}%"
        frags.append(f"({p}applicant LIKE ? OR {p}phone LIKE ? OR {p}content LIKE ?)")
        params += [like, like, like]
    category = (category or "").strip()
    if category:
        kws = _CATEGORY_KW.get(category)
        if kws:
            frags.append("(" + " OR ".join([f"{p}content LIKE ?"] * len(kws)) + ")")
            params += [f"%{k}%" for k in kws]
        elif category == "其他":   # 其他 = 不命中任一已知类别关键词
            allkw = [k for v in _CATEGORY_KW.values() for k in v]
            frags.append("(" + " AND ".join([f"{p}content NOT LIKE ?"] * len(allkw)) + ")")
            params += [f"%{k}%" for k in allkw]
    return " AND ".join(frags), params


def _and_filter(where, params, kw, category, alias=""):
    frag, fp = _filter_sql(kw, category, alias)
    if frag:
        return f"({where}) AND {frag}", params + fp
    return where, params


def _case_tab_query(tab: str, ctx: dict, kw: str = "", category: str = ""):
    """统一生成办件页签的数据范围和筛选条件，供列表与数量统计共用。"""
    if tab == "suspend":
        where, params = _apply_scope(
            "c.status!='已办结' AND i.pre_letter_sent=1 "
            "AND (i.pre_letter_reply IS NULL OR i.pre_letter_reply='')", [], ctx, alias="c"
        )
        where, params = _and_filter(where, params, kw, category, alias="c")
        return "cases c JOIN case_items i ON i.case_id=c.id", "c", where, params, True

    base = {
        "done": "status='已办结'",
        "supplement": "route='疑似补正' AND status!='已办结'",
        "reject": "route='不予受理' AND status!='已办结'",
    }.get(
        tab,
        "status!='已办结' AND route NOT IN ('疑似补正','不予受理') "
        "AND id NOT IN (SELECT case_id FROM case_items WHERE pre_letter_sent=1 "
        "AND (pre_letter_reply IS NULL OR pre_letter_reply=''))",
    )
    where, params = _apply_scope(base, [], ctx)
    where, params = _and_filter(where, params, kw, category)
    return "cases", "", where, params, False


_CASE_LIST_COLUMNS = (
    "id",
    "applicant",
    "applicant_type",
    "phone",
    "content",
    "handler",
    "recv_date",
    "due_date",
    "due_left",
    "status",
    "doc",
    "open_type",
    "ai_state",
    "ai_done",
    "ai_error",
    "ai_run_no",
    "ai_started_at",
    "ai_finished_at",
    "biz_type",
    "biz_type_pending",
    "composite",
    "route",
    "divert_reason",
    "org_id",
    "created_at",
    "updated_at",
)


def _today_date():
    """列表期限计算使用服务器本地日期；独立函数便于固定日期做回归测试。"""
    return datetime.now().date()


def _live_due_left(case: dict, today=None) -> int | None:
    """未办结件按工作日历实时计算剩余天数，过去的非工作日截止日也明确标记超期。"""
    if case.get("status") == "已办结" or not case.get("due_date"):
        return None
    current = today or _today_date()
    try:
        due = workday._to_date(case["due_date"])
        remaining = workday.workdays_between(current, due)
    except (TypeError, ValueError):
        return None
    if due < current and remaining >= 0:
        return -1
    return remaining


@app.get("/api/cases")
def list_cases(tab: str = "todo", kw: str = "", category: str = "", request: Request = None):
    """办件列表：按 tab 校对应子权限点『查看』(单元E) + G0b 机构数据范围过滤 + 检索条件(kw/category)。"""
    ctx = current_ctx(request)
    if ctx is None:
        raise HTTPException(401, "未登录或会话已过期")
    # per-tab 功能权限：该 tab 无『查看』→403（前端网关也会隐藏该 tab，此为后端兜底）
    tab_menu = _TAB_MENU.get(tab)
    if tab_menu is None:
        raise HTTPException(400, "不支持的办件列表类型")
    if not _has_perm(ctx, tab_menu, "查看"):
        raise HTTPException(403, f"功能权限不足：{tab_menu} 需『查看』")
    conn = db.get_conn()
    source, alias, where, params, distinct = _case_tab_query(tab, ctx, kw, category)
    prefix = f"{alias}." if alias else ""
    columns = ",".join(f"{prefix}{column}" for column in _CASE_LIST_COLUMNS)
    case_id_ref = f"{alias}.id" if alias else "cases.id"
    columns += (
        ",COALESCE((SELECT a.actor FROM audit_log a "
        f"WHERE a.case_id={case_id_ref} AND a.action='智能收件登记' "
        "ORDER BY a.id LIMIT 1), '') AS creator"
    )
    rows = conn.execute(
        f"SELECT {'DISTINCT ' if distinct else ''}{columns} FROM {source} "
        f"WHERE {where} ORDER BY {prefix}created_at DESC NULLS LAST, {prefix}id DESC",
        params,
    ).fetchall()
    out = [db.row_to_case_summary(r) for r in rows]
    today = _today_date()
    for case in out:
        case["due_left"] = _live_due_left(case, today)
    _attach_org_names(conn, out)   # 受理机构名（前端科室列数据驱动，去 HANDLER_DEPT 写死）
    _attach_assist_letter_summaries(conn, out)
    _attach_third_party_letter_summaries(conn, out)
    _attach_response_document_summaries(conn, out)
    conn.close()
    return out


@app.get("/api/cases/counts", dependencies=[Depends(require_any_list_view())])
def case_tab_counts(kw: str = "", category: str = "", request: Request = None):
    """返回当前账号可见页签的办件数，与列表共用数据范围及检索条件。"""
    ctx = current_ctx(request)
    conn = db.get_conn()
    try:
        counts = {}
        for tab in ("todo", "suspend", "done"):
            if not _has_perm(ctx, _TAB_MENU[tab], "查看"):
                continue
            source, alias, where, params, distinct = _case_tab_query(
                tab, ctx, kw, category
            )
            prefix = f"{alias}." if alias else ""
            target = f"DISTINCT {prefix}id" if distinct else "*"
            row = conn.execute(
                f"SELECT COUNT({target}) AS count FROM {source} WHERE {where}", params
            ).fetchone()
            counts[tab] = int(row["count"] or 0)
        return counts
    finally:
        conn.close()


@app.get("/api/cases/{case_id}", dependencies=[Depends(require_any_list_view())])
def get_case(case_id: str, request: Request):
    ctx = current_ctx(request)
    conn = db.get_conn()
    r = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "件不存在")
    case = db.row_to_case(r)
    # 数据范围越权：他机构/非本人件对当前上下文不可见 → 404（不暴露存在性）
    if not _case_in_scope(case, ctx):
        conn.close()
        raise HTTPException(404, "件不存在")
    _attach_org_names(conn, [case])   # 受理机构名（数据驱动）
    case["assist_letters"] = _assist_letter_rows(conn, case_id, include_body=True)
    case["assist_letter_count"] = len(case["assist_letters"])
    case["third_party_letter"] = _third_party_letter_row(
        conn, case_id, include_body=True
    )
    case["has_third_party_letter"] = bool(case["third_party_letter"])
    _attach_response_document_summaries(conn, [case])
    # 单项、多项统一附带诉求，前端据此进入同一套逐项研判办理台。
    items = conn.execute(
        "SELECT * FROM case_items WHERE case_id=? ORDER BY no", (case_id,)
    ).fetchall()
    case["itemized"] = bool(items)
    if items:
        case_items = [db.row_to_item(it) for it in items]
        for item in case_items:
            item["hits"] = shared_materials.visible_hits(
                conn, item.get("hits") or [], ctx
            )
            visible_shared_titles = {
                str(hit.get("t") or "").strip()
                for hit in item["hits"]
                if isinstance(hit, dict) and hit.get("src") == "资料共享库"
            }
            item["adopted"] = [
                key for key in (item.get("adopted") or [])
                if not isinstance(key, str)
                or not key.startswith("资料共享库|")
                or key.partition("|")[2] in visible_shared_titles
            ]
            item["attach"] = [
                name for name in (item.get("attach") or [])
                if name in visible_shared_titles
            ]
            verdict = legal.template_verdict(
                item.get("type") or "",
                item.get("open_type") or "",
                code=item.get("qingxing_code") or "",
                reason=item.get("reason") or "",
                law=item.get("law") or "",
            )
            if not verdict:
                continue
            item["hits"], _ = legal.pin_template_laws(conn, item.get("hits") or [], verdict)
        case["items"] = case_items
        case["ai_progress"] = case_analysis.progress(items)
    conn.close()
    return case


@app.get(
    "/api/cases/{case_id}/response-document",
    dependencies=[Depends(require_any_list_view())],
)
def get_response_document(case_id: str, request: Request):
    """返回当前答复函草稿或定稿，供列表和详情只读查看。"""
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)
    try:
        current = document_versions.current_document(conn, case_id)
        if current:
            result = {
                **current,
                "status": "定稿" if current["kind"] == "FINAL" else "草稿",
                "body": current["body_html"],
            }
            return _with_current_response_number(conn, case, request, result)
        row = conn.execute(
            """SELECT id,case_id,doc_type,open_type,title,body,attach,adopted,
                      status,editor,created_at,updated_at
               FROM documents
               WHERE case_id=? AND (doc_type LIKE '%答复函%' OR title='答复函')
               ORDER BY id DESC LIMIT 1""",
            (case_id,),
        ).fetchone()
        if not row or not (row["body"] or "").strip():
            raise HTTPException(404, "该办件暂无答复函")
        result = dict(row)
        for key in ("attach", "adopted"):
            try:
                result[key] = json.loads(result.get(key) or "[]")
            except (TypeError, json.JSONDecodeError):
                result[key] = []
        return _with_current_response_number(conn, case, request, result)
    finally:
        conn.close()


class AssistLetterUpdateIn(BaseModel):
    title: str = ""
    body: str = ""


@app.get(
    "/api/cases/{case_id}/assist-letters",
    dependencies=[Depends(require_any_list_view())],
)
def list_case_assist_letters(case_id: str, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    letters = _assist_letter_rows(conn, case_id, include_body=True)
    conn.close()
    return {"count": len(letters), "letters": letters}


@app.get(
    "/api/cases/{case_id}/assist-letters/download-all",
    dependencies=[Depends(require_any_list_view())],
)
def download_all_case_assist_letters(case_id: str, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        letters = _assist_letter_rows(conn, case_id, include_body=True)
        try:
            payload = document_exports.build_assist_word_package(letters)
        except document_exports.InvalidFinalDocument as exc:
            raise HTTPException(404, str(exc)) from exc
        document_ids = ",".join(str(letter["document_id"]) for letter in letters)
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载全部协助查询函",
            f"文书记录 {document_ids}",
        )
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/zip",
        headers=_download_headers("协助查询函.zip"),
    )


@app.get(
    "/api/cases/{case_id}/external-letters/download-all",
    dependencies=[Depends(require_any_list_view())],
)
def download_all_case_external_letters(case_id: str, request: Request):
    """下载一个受理下的全部协助查询函和征求第三方意见函。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        assist = _assist_letter_rows(conn, case_id, include_body=True)
        third_party = _third_party_letter_row(conn, case_id, include_body=True)
        if not assist and not third_party:
            raise HTTPException(404, "本受理没有可下载的外部函件")
        try:
            payload = document_exports.build_external_letter_package(
                assist,
                third_party,
            )
        except document_exports.InvalidFinalDocument as exc:
            raise HTTPException(409, str(exc)) from exc
        document_ids = [str(letter["document_id"]) for letter in assist]
        if third_party:
            document_ids.append(str(third_party["document_id"]))
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载受理全部外部函件",
            f"文书记录 {','.join(document_ids)}",
        )
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/zip",
        headers=_download_headers(f"全部函件-{case_id}.zip"),
    )


@app.get(
    "/api/cases/{case_id}/assist-letters/{document_id}/download",
    dependencies=[Depends(require_any_list_view())],
)
def download_case_assist_letter(
    case_id: str,
    document_id: int,
    request: Request,
):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        row = conn.execute(
            """SELECT id,title,body,status,editor,metadata_json,created_at,updated_at
               FROM documents
               WHERE id=? AND case_id=? AND doc_type='协助查询函'
                 AND COALESCE(status,'')<>'已合并'""",
            (document_id, case_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "协助查询函不存在")
        letter = assist_letters.stored_view(row, include_body=True)
        try:
            payload = document_exports.build_assist_word_document(letter)
        except document_exports.InvalidFinalDocument as exc:
            raise HTTPException(409, str(exc)) from exc
        filename = document_exports.assist_letter_word_filename(letter)
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载协助查询函",
            f"文书记录 {document_id}",
        )
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers=_download_headers(filename),
    )


@app.put("/api/cases/{case_id}/assist-letters/{document_id}")
def update_case_assist_letter(
    case_id: str,
    document_id: int,
    body: AssistLetterUpdateIn,
    request: Request,
):
    ctx = current_ctx(request)
    if not any(
        _has_perm(ctx, menu, "办理") for menu in ("list.todo", "list.suspend")
    ):
        raise HTTPException(403, "功能权限不足：协助查询函修改需『办理』")
    title = body.title.strip()
    body_html = body.body.strip()
    if not title:
        raise HTTPException(400, "函件标题不能为空")
    if len(title) > 200:
        raise HTTPException(400, "函件标题不能超过 200 字")
    if not body_html:
        raise HTTPException(400, "函件正文不能为空")
    if len(body_html) > 200_000:
        raise HTTPException(400, "函件正文过长")
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    row = conn.execute(
        "SELECT id FROM documents WHERE id=? AND case_id=? AND doc_type='协助查询函'",
        (document_id, case_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "协助查询函不存在")
    op = _operator(request)
    conn.execute(
        "UPDATE documents SET title=?,body=?,editor=?,"
        "updated_at=datetime('now','localtime') WHERE id=?",
        (title, body_html, op, document_id),
    )
    db.audit(conn, case_id, op, "修改协助查询函", f"文书记录 {document_id}；{title}")
    saved = conn.execute(
        "SELECT id,title,body,status,editor,metadata_json,created_at,updated_at "
        "FROM documents WHERE id=?",
        (document_id,),
    ).fetchone()
    conn.close()
    return assist_letters.stored_view(saved, include_body=True)


class ThirdPartyLetterUpdateIn(BaseModel):
    body: str = ""


@app.get(
    "/api/cases/{case_id}/third-party-letter/draft",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def get_case_third_party_letter_draft(case_id: str, request: Request):
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)
    pre_letters.backfill(conn, case_id)
    items = conn.execute(
        "SELECT * FROM case_items WHERE case_id=? ORDER BY no", (case_id,)
    ).fetchall()
    kinds = {
        row["pre_letter"] for row in items
        if row["pre_letter"] in {"thirdparty", "assist"}
        and row["pre_letter_ok"] != 0
        and not (row["pre_letter_reply"] or "").strip()
    }
    if "thirdparty" not in kinds:
        conn.close()
        raise HTTPException(409, "本件没有待生成的征求第三方意见函")
    if "assist" in kinds:
        conn.close()
        raise HTTPException(
            409,
            "征求第三方意见函与协助查询函不能在同一办件中同时生成，请先调整研判结论",
        )
    org = _case_document_org(conn, case, request)
    try:
        draft = third_party_letters.compose_draft(
            case,
            [db.row_to_item(row) for row in items],
            org=org,
            document_no=documents.notice_document_number(org, conn),
        )
    except third_party_letters.ThirdPartyLetterError as exc:
        conn.close()
        raise HTTPException(400, str(exc)) from exc
    conn.close()
    return draft


@app.get(
    "/api/cases/{case_id}/third-party-letter",
    dependencies=[Depends(require_any_list_view())],
)
def get_case_third_party_letter(case_id: str, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    letter = _third_party_letter_row(conn, case_id, include_body=True)
    conn.close()
    if not letter:
        raise HTTPException(404, "该办件暂无征求第三方意见函")
    return letter


@app.put("/api/cases/{case_id}/third-party-letter/{document_id}")
def update_case_third_party_letter(
    case_id: str,
    document_id: int,
    body: ThirdPartyLetterUpdateIn,
    request: Request,
):
    ctx = current_ctx(request)
    if not any(
        _has_perm(ctx, menu, "办理") for menu in ("list.todo", "list.suspend")
    ):
        raise HTTPException(403, "功能权限不足：征求第三方意见函修改需『办理』")
    body_html = body.body.strip()
    if not body_html:
        raise HTTPException(400, "函件正文不能为空")
    if len(body_html) > 200_000:
        raise HTTPException(400, "函件正文过长")
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    row = conn.execute(
        "SELECT id FROM documents WHERE id=? AND case_id=? "
        "AND doc_type='征求第三方意见函'",
        (document_id, case_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "征求第三方意见函不存在")
    op = _operator(request)
    conn.execute(
        "UPDATE documents SET body=?,editor=?,updated_at=datetime('now','localtime') "
        "WHERE id=?",
        (body_html, op, document_id),
    )
    db.audit(conn, case_id, op, "修改征求第三方意见函", f"文书记录 {document_id}")
    saved = conn.execute(
        "SELECT id,title,body,status,editor,metadata_json,created_at,updated_at "
        "FROM documents WHERE id=?",
        (document_id,),
    ).fetchone()
    conn.close()
    return third_party_letters.stored_view(saved, include_body=True)


@app.get(
    "/api/cases/{case_id}/third-party-letter/{document_id}/download",
    dependencies=[Depends(require_any_list_view())],
)
def download_case_third_party_letter(
    case_id: str,
    document_id: int,
    request: Request,
):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        row = conn.execute(
            "SELECT id,title,body,status,editor,metadata_json,created_at,updated_at "
            "FROM documents WHERE id=? AND case_id=? "
            "AND doc_type='征求第三方意见函'",
            (document_id, case_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "征求第三方意见函不存在")
        letter = third_party_letters.stored_view(row, include_body=True)
        try:
            payload = document_exports.build_third_party_word_document(letter)
        except document_exports.InvalidFinalDocument as exc:
            raise HTTPException(409, str(exc)) from exc
        filename = document_exports.third_party_letter_word_filename(letter)
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载征求第三方意见函",
            f"文书记录 {document_id}",
        )
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers=_download_headers(filename),
    )


@app.get("/api/cases/{case_id}/original", dependencies=[Depends(require_any_list_view())])
def get_case_original(case_id: str, request: Request, preview: bool = False):
    """返回该件用户上传的申请原件；Word 可请求安全的 HTML 预览。
    无原件（老数据/接口建件）→ 404，前端回退电子重构版。数据范围越权同样 404。"""
    ctx = current_ctx(request)
    conn = db.get_conn()
    r = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "件不存在")
    case = db.row_to_case(r)
    if not _case_in_scope(case, ctx):
        conn.close()
        raise HTTPException(404, "件不存在")
    rel = (case.get("orig_file") or "").strip()
    conn.close()
    if not rel:
        raise HTTPException(404, "无上传原件")
    try:
        fp = storage.materialize(rel)
    except (OSError, storage.StorageError):
        raise HTTPException(503, "工作站原件存储暂不可用")
    if not fp.is_file():
        raise HTTPException(404, "原件不存在")
    ext = fp.suffix.lower()
    if preview and ext in {".doc", ".docx"}:
        rendered = docview.render_path(fp, fp.name)
        if rendered.get("format") != "html":
            raise HTTPException(422, "Word 原件暂时无法预览")
        return HTMLResponse(
            docview.html_document(rendered.get("html") or "", fp.name),
            headers={"Content-Disposition": f'inline; filename="{fp.stem}.html"'},
        )
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".bmp": "image/bmp", ".tif": "image/tiff",
            ".tiff": "image/tiff", ".pdf": "application/pdf",
            ".doc": "application/msword",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(ext, "application/octet-stream")
    return FileResponse(str(fp), media_type=mime)



class ItemVerdictIn(BaseModel):
    type: str = ""          # 答复类型：公开类答复函/非公开类答复函/无法提供答复函
    open_type: str = ""     # 公开交付形式（公开类时）
    qingxing_code: str = "" # 可选；为空时由后台 AI 在所选类型内补判 GK/BK/WF 具体情形
    reason: str = ""        # 非公开/无法提供的法定情形
    law: str = ""           # 引用法条
    adopted: list = []      # 采纳依据 key


class PublicInformationSelectionIn(BaseModel):
    source_chunk_id: int | None = None


def _item_retrieval_query(item) -> str:
    resolved = item["text_resolved"] or item["text"] or ""
    try:
        keywords = json.loads(item["keywords"] or "[]")
    except (TypeError, json.JSONDecodeError):
        keywords = []
    if not isinstance(keywords, list):
        keywords = []
    terms = [resolved] + [str(value).strip() for value in keywords if str(value).strip()]
    return " ".join(dict.fromkeys(value for value in terms if value))


def _item_advise_summary(result: dict) -> dict:
    """持久化逐项研判的稳定字段；检索证据单独存放在 case_items.hits。"""
    summary = {
        "doc": result.get("doc", ""),
        "openType": result.get("openType", ""),
        "qingxing": result.get("qingxing", ""),
        "suggest": result.get("suggest", ""),
        "qingxingCodes": result.get("qingxingCodes", []),
        "lawRefs": result.get("lawRefs", []),
        "templateVerdict": result.get("templateVerdict"),
        "defaultAdopted": result.get("defaultAdopted", []),
        "confidence": result.get("confidence", 0),
        "llm_live": bool(result.get("llm_live")),
        "decisionStatus": result.get("decisionStatus", "ready"),
        "requiredActions": result.get("requiredActions", []),
        "nonpublicAssessments": result.get("nonpublicAssessments", []),
        "requestNonpublicScreen": result.get("requestNonpublicScreen", {}),
        "thirdPartyAssessment": result.get("thirdPartyAssessment", {}),
    }
    if result.get("assistApplied") is True:
        summary.update({
            "assistAssessment": result.get("assistAssessment"),
            "assistPromptVersion": result.get("assistPromptVersion", ""),
            "assistApplied": True,
            "assistSource": result.get("assistSource", ""),
        })
    if isinstance(result.get("dutyAssessment"), dict):
        summary.update({
            "dutyAssessment": result["dutyAssessment"],
            "dutyPromptVersion": result.get("dutyPromptVersion", ""),
            "dutyOrgId": result.get("dutyOrgId"),
        })
    if isinstance(result.get("operatorOverride"), dict):
        summary["operatorOverride"] = result["operatorOverride"]
    return summary


def _effective_item_verdict(item) -> tuple[str, str]:
    """Return the persisted verdict, falling back to the current AI candidate."""
    doc_type = (item["type"] or "").strip()
    open_type = (item["open_type"] or "").strip()
    if doc_type:
        return doc_type, open_type
    try:
        advice = json.loads(item["advise_result"] or "{}")
    except (TypeError, json.JSONDecodeError):
        advice = {}
    if not isinstance(advice, dict):
        advice = {}
    return (str(advice.get("doc") or "").strip(),
            str(advice.get("openType") or "").strip())


def _track_operator_override(
    prior_advice: dict,
    next_advice: dict,
    doc_type: str,
    open_type: str,
) -> dict:
    """Keep the latest manual verdict linked to the original AI candidate."""
    prior = prior_advice if isinstance(prior_advice, dict) else {}
    updated = dict(next_advice) if isinstance(next_advice, dict) else {}
    existing = prior.get("operatorOverride")
    existing = existing if isinstance(existing, dict) else {}
    has_existing = bool(str(existing.get("fromDoc") or "").strip())
    from_doc = str(
        existing.get("fromDoc") if has_existing else prior.get("doc") or ""
    ).strip()
    from_open_type = str(
        existing.get("fromOpenType") if has_existing else prior.get("openType") or ""
    ).strip()
    to_doc = str(doc_type or "").strip()
    to_open_type = str(open_type or "").strip()
    if not from_doc or (from_doc, from_open_type) == (to_doc, to_open_type):
        updated.pop("operatorOverride", None)
        return updated
    updated["operatorOverride"] = {
        "fromDoc": from_doc,
        "fromOpenType": from_open_type,
        "toDoc": to_doc,
        "toOpenType": to_open_type,
    }
    return updated


def _required_content_evidence_source(doc_type: str, open_type: str) -> str:
    if doc_type != "公开类答复函":
        return ""
    if open_type == "予以公开":
        return "资料共享库"
    if open_type == "已主动公开":
        return "公开网站库"
    return ""


def _content_evidence_restriction_message(doc_type: str, open_type: str) -> str:
    required = _required_content_evidence_source(doc_type, open_type)
    if required == "资料共享库":
        return "予以公开只能采纳共享资料库"
    if required == "公开网站库":
        return "可以公开（已主动公开）只能采纳政府公开网站"
    return ""


def _missing_content_evidence_message(doc_type: str, open_type: str) -> str:
    required = _required_content_evidence_source(doc_type, open_type)
    if required == "资料共享库":
        return (
            "确认结论前，请至少采纳一条共享资料库信息；"
            "如当前候选均不符合，可点击「选择随函材料」补充依据"
        )
    if required == "公开网站库":
        return (
            "确认结论前，请至少采纳一条政府公开网站信息；"
            "如当前候选均不符合，可点击「检索公开信息」补充依据"
        )
    return ""


def _filter_adopted_for_verdict(keys: list, doc_type: str, open_type: str) -> list[str]:
    required = _required_content_evidence_source(doc_type, open_type)
    normalized = list(dict.fromkeys(
        key.strip() for key in keys if isinstance(key, str) and key.strip()
    ))
    if not required:
        return normalized
    allowed_sources = {required, "法律法规库"}
    return [key for key in normalized if key.partition("|")[0] in allowed_sources]


def _require_item_content_evidence_source(conn, case_id: str, no: int, source: str):
    item = conn.execute(
        "SELECT type,open_type,advise_result FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        raise HTTPException(404, "申请事项不存在")
    doc_type, open_type = _effective_item_verdict(item)
    required = _required_content_evidence_source(doc_type, open_type)
    if required and source != required:
        raise HTTPException(
            400, _content_evidence_restriction_message(doc_type, open_type)
        )
    return item


def _shared_material_json(row, *, already_bound: bool = False) -> dict:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "name": row["name"],
        "department": row["meta"] or "",
        "category": row["category"] or "",
        "original_name": row["original_name"] or "",
        "file_size": int(row["file_size"] or 0),
        "uploaded_at": row["uploaded_at"] or "",
        "content_hash": row["content_hash"] or "",
        "uploaded_by": row["uploaded_by"] or "",
        "project_id": row["shared_project_id"] if "shared_project_id" in keys else None,
        "project_name": row["project_name"] or "" if "project_name" in keys else "",
        "tags": shared_materials.parse_tags(row["tags"] if "tags" in keys else "[]"),
        "already_bound": already_bound,
    }


def _shared_material_tags(value: str) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "资料标签格式无效") from exc
    if not isinstance(parsed, list):
        raise HTTPException(400, "资料标签格式无效")
    try:
        return shared_materials.normalize_tags(parsed)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get(
    "/api/cases/{case_id}/items/{no}/public-information",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def search_item_public_information(
    case_id: str,
    no: int,
    request: Request,
    kw: str = "",
    tag: list[str] = Query(default=[]),
):
    """Search all locally indexed public-site title/body chunks for manual evidence selection."""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    item = conn.execute(
        "SELECT hits,adopted FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "申请事项不存在")
    try:
        hits = json.loads(item["hits"] or "[]")
    except (TypeError, json.JSONDecodeError):
        hits = []
    try:
        adopted = json.loads(item["adopted"] or "[]")
    except (TypeError, json.JSONDecodeError):
        adopted = []
    result = public_information.search(
        conn,
        tag or kw,
        item_hits=hits if isinstance(hits, list) else [],
        adopted=adopted if isinstance(adopted, list) else [],
    )
    conn.close()
    return result


@app.get(
    "/api/cases/{case_id}/items/{no}/public-information/sync-status",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def item_public_information_sync_status(case_id: str, no: int, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    exists = conn.execute(
        "SELECT 1 FROM case_items WHERE case_id=? AND no=?", (case_id, no)
    ).fetchone()
    conn.close()
    if not exists:
        raise HTTPException(404, "申请事项不存在")
    return public_info_sync.status()


@app.post(
    "/api/cases/{case_id}/items/{no}/public-information/sync",
    status_code=202,
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def sync_item_public_information(case_id: str, no: int, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    exists = conn.execute(
        "SELECT 1 FROM case_items WHERE case_id=? AND no=?", (case_id, no)
    ).fetchone()
    conn.close()
    if not exists:
        raise HTTPException(404, "申请事项不存在")
    try:
        return public_info_sync.start_sync("MANUAL", access._operator(request))
    except public_info_sync.AlreadyRunning as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post(
    "/api/cases/{case_id}/items/{no}/public-information/{kb_id}",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def bind_item_public_information(
    case_id: str,
    no: int,
    kb_id: int,
    body: PublicInformationSelectionIn,
    request: Request,
):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        _require_item_content_evidence_source(
            conn, case_id, no, "公开网站库"
        )
    except HTTPException:
        conn.close()
        raise
    try:
        bound = public_information.bind_to_item(
            conn, case_id, no, kb_id, body.source_chunk_id
        )
    except LookupError as exc:
        conn.close()
        raise HTTPException(404, str(exc))
    conn.commit()
    db.audit(
        conn,
        case_id,
        _operator(request),
        "手动选择政府公开信息",
        f"第{no}项；公开信息：{bound['hit']['t']}",
    )
    conn.close()
    return {"ok": True, "kb_id": kb_id, "name": bound["hit"]["t"], **bound}


@app.get(
    "/api/cases/{case_id}/items/{no}/shared-materials",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def list_item_shared_materials(case_id: str, no: int, request: Request, kw: str = ""):
    """供经办人从其可见共享资料中选择真实随函材料。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    scope_sql, scope_params = access.shared_material_scope_sql(current_ctx(request), "k")
    scope_clause = f" AND {scope_sql} " if scope_sql else ""
    item = conn.execute(
        "SELECT hits,adopted FROM case_items WHERE case_id=? AND no=?", (case_id, no)
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "申请事项不存在")
    try:
        hits = json.loads(item["hits"] or "[]")
    except (TypeError, json.JSONDecodeError):
        hits = []
    try:
        parsed_adopted = json.loads(item["adopted"] or "[]")
    except (TypeError, json.JSONDecodeError):
        parsed_adopted = []
    adopted = {value for value in parsed_adopted if isinstance(value, str)}
    bound_ids = {
        hit.get("kb_id") for hit in hits
        if isinstance(hit, dict) and hit.get("src") == "资料共享库"
        and f"资料共享库|{hit.get('t', '')}" in adopted
    }
    keyword = (kw or "").strip()
    sql = (
        "SELECT k.*,p.name AS project_name FROM kb_items k "
        "LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id "
        "WHERE k.kind='share' AND COALESCE(k.orig_file,'')!=''"
        + scope_clause
    )
    if keyword:
        like = f"%{keyword}%"
        rows = conn.execute(
            sql
            + "AND (k.name LIKE ? OR k.meta LIKE ? OR k.original_name LIKE ? "
            + "OR k.tags LIKE ? OR p.name LIKE ?) "
            + "ORDER BY k.uploaded_at DESC,k.id DESC LIMIT 100",
            (*scope_params, like, like, like, like, like),
        ).fetchall()
    else:
        rows = conn.execute(
            sql + "ORDER BY k.uploaded_at DESC,k.id DESC LIMIT 100",
            scope_params,
        ).fetchall()
    result = [
        _shared_material_json(row, already_bound=row["id"] in bound_ids)
        for row in rows if shared_materials.has_original(row)
    ]
    conn.close()
    return result


def _item_shared_material_row(conn, case_id: str, no: int, kb_id: int, request: Request):
    _require_case_scope(conn, case_id, request)
    if not conn.execute(
        "SELECT 1 FROM case_items WHERE case_id=? AND no=?", (case_id, no)
    ).fetchone():
        conn.close()
        raise HTTPException(404, "申请事项不存在")
    row = conn.execute(
        "SELECT * FROM kb_items WHERE id=? AND kind='share'", (kb_id,)
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "共享资料不存在")
    if not access.shared_material_in_scope(row, current_ctx(request)):
        conn.close()
        raise HTTPException(404, "共享资料不存在")
    return row


@app.get(
    "/api/cases/{case_id}/items/{no}/shared-materials/{kb_id}/content",
    dependencies=[Depends(require_any_list_view())],
)
def get_item_shared_material_content(case_id: str, no: int, kb_id: int, request: Request):
    conn = db.get_conn()
    row = _item_shared_material_row(conn, case_id, no, kb_id, request)
    orig_file = row["orig_file"] or ""
    if orig_file:
        rendered = docview.render(orig_file, row["name"])
        if rendered.get("format") not in (None, "missing"):
            conn.close()
            return {"id": row["id"], "name": row["name"], **rendered}
    db.attach_vectors(conn)
    chunks = conn.execute(
        "SELECT text FROM kb_chunks WHERE kb_id=? ORDER BY seq", (kb_id,)
    ).fetchall()
    conn.close()
    return {
        "id": row["id"],
        "name": row["name"],
        "format": "text",
        "text": "\n".join(chunk["text"] for chunk in chunks),
        "fallback": True,
    }


@app.get(
    "/api/cases/{case_id}/items/{no}/shared-materials/{kb_id}/file",
    dependencies=[Depends(require_any_list_view())],
)
def get_item_shared_material_file(case_id: str, no: int, kb_id: int, request: Request):
    conn = db.get_conn()
    row = _item_shared_material_row(conn, case_id, no, kb_id, request)
    if not shared_materials.has_original(row):
        conn.close()
        raise HTTPException(404, "原文件不存在")
    path = shared_materials.original_path(row)
    original_name = (row["original_name"] or "").strip()
    download_name = (row["name"] or "资料").strip()
    suffix = Path(original_name or row["orig_file"]).suffix
    if suffix and not download_name.lower().endswith(suffix.lower()):
        download_name += suffix
    conn.close()
    return FileResponse(str(path), filename=download_name)


@app.post(
    "/api/cases/{case_id}/items/{no}/shared-materials/upload",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def upload_item_shared_material(
    case_id: str,
    no: int,
    request: Request,
    file: UploadFile = File(...),
    name: str = "",
    department: str = "",
    project_id: int | None = None,
    tags: str = "[]",
):
    """上传至共享资料库，并把该真实文件绑定为当前申请事项的随函材料。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    db.attach_vectors(conn)
    try:
        _require_item_content_evidence_source(
            conn, case_id, no, "资料共享库"
        )
    except HTTPException:
        conn.close()
        raise
    filename = file.filename or ""
    data = file.file.read()
    material_tags = _shared_material_tags(tags)
    ctx = current_ctx(request) or {}
    material_department = (department or "").strip() or ctx.get("org_name") or ctx.get("org") or "本机关"
    stored = None
    try:
        with shared_materials.upload_guard():
            stored = shared_materials.store(
                conn,
                data,
                filename,
                name=(name or "").strip() or filename,
                department=material_department,
                uploaded_by=ctx.get("username") or "",
                claim_unowned=access.shared_material_owner(ctx) is None,
                project_id=project_id,
                tags=material_tags,
            )
            bound = shared_materials.bind_to_item(conn, case_id, no, stored["row"])
            conn.commit()
    except ingest.IngestError as exc:
        conn.rollback()
        if stored:
            shared_materials.cleanup_created(stored)
        conn.close()
        raise HTTPException(400, str(exc))
    except Exception:
        conn.rollback()
        if stored:
            shared_materials.cleanup_created(stored)
        conn.close()
        raise

    vectors = shared_materials.index_after_commit(conn, stored)
    stored_row = conn.execute(
        """SELECT k.*,p.name AS project_name FROM kb_items k
           LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
           WHERE k.id=?""",
        (stored["row"]["id"],),
    ).fetchone()
    db.audit(
        conn,
        case_id,
        _operator(request),
        "上传并绑定随函材料",
        f"第{no}项；资料：{stored_row['name']}；"
        f"{'复用共享资料' if stored['deduplicated'] else '新增共享资料'}",
    )
    payload = {
        "ok": True,
        "kb_id": stored_row["id"],
        "name": stored_row["name"],
        "created": stored["created"],
        "deduplicated": stored["deduplicated"],
        "chunks": stored["chunks"],
        "vectors": vectors,
        "project_id": stored_row["shared_project_id"],
        "project_name": stored_row["project_name"] or "",
        "tags": shared_materials.parse_tags(stored_row["tags"]),
        **bound,
    }
    conn.close()
    return payload


@app.post(
    "/api/cases/{case_id}/items/{no}/shared-materials/{kb_id}",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def bind_item_shared_material(case_id: str, no: int, kb_id: int, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    try:
        _require_item_content_evidence_source(
            conn, case_id, no, "资料共享库"
        )
    except HTTPException:
        conn.close()
        raise
    row = conn.execute(
        "SELECT * FROM kb_items WHERE id=? AND kind='share'", (kb_id,)
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "共享资料不存在")
    if not access.shared_material_in_scope(row, current_ctx(request)):
        conn.close()
        raise HTTPException(404, "共享资料不存在")
    if not shared_materials.has_original(row):
        conn.close()
        raise HTTPException(409, "该共享资料没有可用原文件，请重新上传")
    try:
        bound = shared_materials.bind_to_item(conn, case_id, no, row)
    except LookupError as exc:
        conn.close()
        raise HTTPException(404, str(exc))
    conn.commit()
    db.audit(
        conn,
        case_id,
        _operator(request),
        "绑定随函材料",
        f"第{no}项；资料：{row['name']}",
    )
    conn.close()
    return {"ok": True, "kb_id": kb_id, "name": row["name"], **bound}


@app.post("/api/cases/{case_id}/items/{no}/advise", dependencies=[Depends(require_perm("list.todo", "办理"))])
def advise_case_item(case_id: str, no: int, request: Request):
    """重新研判单个诉求，更新 AI 建议与证据，但不覆盖人工结论。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    case_state = conn.execute(
        "SELECT status,ai_state FROM cases WHERE id=?", (case_id,)
    ).fetchone()
    if (case_state["status"] or "") == "已办结":
        conn.close()
        raise HTTPException(409, "当前办件状态不允许重新研判")
    if (case_state["ai_state"] or "") in case_analysis.ACTIVE_STATES:
        conn.close()
        raise HTTPException(409, "该办件正在进行 AI 研判，请等待完成后再试")
    it = conn.execute(
        "SELECT text,text_resolved,keywords,type,adopted,pre_letter,"
        "pre_letter_sent,pre_letter_reply,confirmed "
        "FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not it:
        conn.close()
        raise HTTPException(404, "分项不存在")
    if it["confirmed"]:
        conn.close()
        raise HTTPException(409, "该诉求已复核，请先取消确认后再重新研判")
    if it["pre_letter_sent"] or (it["pre_letter_reply"] or "").strip():
        conn.close()
        raise HTTPException(409, "该诉求已进入外部反馈流程，不能重新研判")
    if (it["type"] or "").strip() == "协助查询函":
        conn.close()
        raise HTTPException(409, "该诉求已由经办人设为协助查询函；如需重新研判，请先改判为其他类型")
    claimed = conn.execute(
        "UPDATE case_items SET retrieval_state='searching' WHERE case_id=? AND no=? "
        "AND COALESCE(retrieval_state,'') NOT IN ('pending','searching')",
        (case_id, no),
    ).rowcount
    conn.commit()
    if claimed != 1:
        conn.close()
        raise HTTPException(409, "该申请事项正在进行 AI 研判")
    org = _case_org_context(conn, case_id)
    resolved = it["text_resolved"] or it["text"] or ""
    duty_result = _assess_for_current_account(
        conn, request, [_assist_request_item(no, resolved)]
    )
    duty_assessment = (duty_result.get("items") or [])[0]
    try:
        res = advise.advise_item(
            conn,
            resolved,
            it["type"] or "",
            retrieval_query=_item_retrieval_query(it),
            org=org,
            duty_assessment=duty_assessment,
            request_context=case_context.item_judgement_context(conn, case_id, no),
            shared_owner=access.shared_material_owner(current_ctx(request)),
        )
    except Exception:
        conn.execute(
            "UPDATE case_items SET retrieval_state='error' WHERE case_id=? AND no=?",
            (case_id, no),
        )
        conn.commit()
        conn.close()
        raise
    res = assist_query.attach_duty_assessment(
        res,
        duty_assessment,
        org_id=(duty_result.get("current_agency") or {}).get("directory_org_id")
        or _current_account_org_id(conn, request),
    )
    _summary = _item_advise_summary(res)
    try:
        saved_adopted = json.loads(it["adopted"] or "[]")
    except (TypeError, json.JSONDecodeError):
        saved_adopted = []
    saved_adopted = advise.preserve_adopted_keys(res.get("hits", []), saved_adopted)
    saved_adopted.extend(
        key for key in res.get("defaultAdopted", []) if key not in saved_adopted
    )
    conn.execute("UPDATE case_items SET hits=?, adopted=?, advise_result=?, retrieval_state='done' WHERE case_id=? AND no=?",
                 (json.dumps(res["hits"], ensure_ascii=False),
                  json.dumps(saved_adopted, ensure_ascii=False),
                  json.dumps(_summary, ensure_ascii=False), case_id, no))
    saved_pre_letter = pre_letters.clear_unconfirmed_assist_suggestion(conn, case_id, no)
    conn.commit()
    # 记录 AI 初判供过程审计和准确率评估；该记录不参与后续 AI 研判。
    try:
        db.log_verdict(conn, case_id=case_id, item_no=no, stage="advise", actor="泰小助",
                       content=it["text"] or "", doc_type=res.get("doc", ""),
                       open_type=res.get("openType", ""), qingxing=res.get("qingxingCodes", []),
                       reason=res.get("qingxing", ""), law="、".join(res.get("lawRefs", []) or []),
                       confidence=res.get("confidence"), llm_live=res.get("llm_live"))
    except Exception as _e:
        print(f"[verdict_log] 初判回流跳过: {_e}")
    db.audit(conn, case_id, _operator(request), "重新研判单项", f"第{no}项")
    conn.close()
    return {"ok": True, "no": no, "hits": res["hits"], "adopted": saved_adopted,
            "pre_letter": saved_pre_letter,
            "advise": _summary}


@app.post("/api/cases/{case_id}/items/{no}/assist-query", dependencies=[Depends(require_perm("list.todo", "办理"))])
def apply_item_assist_query(case_id: str, no: int, request: Request):
    """经办人在修改结论中选择协助查询函，并应用已预计算的职责归属。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    case_state = conn.execute(
        "SELECT ai_state FROM cases WHERE id=?", (case_id,)
    ).fetchone()
    if case_state and (case_state["ai_state"] or "") in case_analysis.ACTIVE_STATES:
        conn.close()
        raise HTTPException(409, "该办件正在进行 AI 研判，请等待完成后再设置协助查询")
    item = conn.execute(
        "SELECT text,text_resolved,hits,adopted,advise_result,pre_letter_sent,pre_letter_reply "
        "FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "分项不存在")
    if item["pre_letter_sent"] or (item["pre_letter_reply"] or "").strip():
        conn.close()
        raise HTTPException(409, "该诉求已有外部函件处理记录，不能直接改判")

    try:
        prior_advise = json.loads(item["advise_result"] or "{}")
    except (TypeError, json.JSONDecodeError):
        prior_advise = {}
    if not isinstance(prior_advise, dict):
        prior_advise = {}
    text = item["text_resolved"] or item["text"] or ""
    current_org_id = _current_account_org_id(conn, request)
    assessment = prior_advise.get("dutyAssessment")
    precomputed = (
        isinstance(assessment, dict)
        and prior_advise.get("dutyPromptVersion") == assist_query.PROMPT_VERSION
        and prior_advise.get("dutyOrgId") == current_org_id
    )
    if not precomputed:
        duty_result = _assess_for_current_account(
            conn, request, [_assist_request_item(no, text)]
        )
        assessment = (duty_result.get("items") or [])[0]
        current_org_id = (
            (duty_result.get("current_agency") or {}).get("directory_org_id")
            or current_org_id
        )
        prior_advise = assist_query.attach_duty_assessment(
            prior_advise, assessment, org_id=current_org_id
        )
    try:
        hits = json.loads(item["hits"] or "[]")
    except (TypeError, json.JSONDecodeError):
        hits = []
    prior_advise["hits"] = hits
    result = assist_query.apply_operator_selection(prior_advise, assessment)
    selected_targets = assist_query.selected_target_agencies(result)
    result_hits = result.get("hits") or []
    adopted = []
    saved_summary = _track_operator_override(
        prior_advise,
        _item_advise_summary(result),
        "协助查询函",
        "",
    )
    assist_law = next(
        (doc.get("law") for doc in legal.DOC_TYPES if doc.get("code") == "协助查询函"),
        "",
    )
    conn.execute(
        "UPDATE case_items SET type='协助查询函',open_type='',qingxing_code='',"
        "reason='需要其他机构协助查询',law=?,hits=?,adopted=?,attach='[]',advise_result=?,"
        "pre_letter='assist',pre_letter_ok=1,pre_letter_sent=0,pre_letter_reply=NULL,confirmed=0 "
        "WHERE case_id=? AND no=?",
        (
            assist_law,
            json.dumps(result_hits, ensure_ascii=False),
            json.dumps(adopted, ensure_ascii=False),
            json.dumps(saved_summary, ensure_ascii=False),
            case_id,
            no,
        ),
    )
    conn.commit()
    target_names = [
        target.get("agency_name")
        for target in selected_targets
        if target.get("agency_name")
    ]
    try:
        db.log_verdict(
            conn,
            case_id=case_id,
            item_no=no,
            stage="correct",
            actor=_actor(request),
            content=item["text"] or "",
            doc_type="协助查询函",
            open_type="",
            qingxing=[],
            reason="需要其他机构协助查询",
            law=assist_law,
            changed=1,
        )
        db.audit(
            conn,
            case_id,
            _operator(request),
            "设为协助查询函",
            f"第{no}项；职责归属={'预计算' if precomputed else '现场补算'}；"
            f"推荐机构：{'、'.join(target_names) or '待人工确认'}",
        )
    except Exception as exc:
        print(f"[assist-query] 人工改判回流跳过: {exc}", flush=True)
    conn.close()
    return {
        "ok": True,
        "type": "协助查询函",
        "open_type": "",
        "qingxing_code": "",
        "reason": "需要其他机构协助查询",
        "law": assist_law,
        "hits": result_hits,
        "adopted": adopted,
        "attach": [],
        "pre_letter": "assist",
        "pre_letter_ok": 1,
        "pre_letter_sent": 0,
        "pre_letter_reply": None,
        "confirmed": False,
        "recommended_agencies": selected_targets,
        "advise": saved_summary,
    }


class AssistTargetChoiceIn(BaseModel):
    organization_id: int | None = None
    agency_name: str = ""


class AssistTargetsIn(BaseModel):
    organization_ids: list[int] = []
    targets: list[AssistTargetChoiceIn] = []


@app.put(
    "/api/cases/{case_id}/items/{no}/assist-targets",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def update_item_assist_targets(
    case_id: str, no: int, body: AssistTargetsIn, request: Request
):
    """保存经办人确认的协助查询单位，并回写该分项的职责研判结果。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    item = conn.execute(
        "SELECT i.type,i.pre_letter,i.pre_letter_sent,i.pre_letter_reply,"
        "i.advise_result,c.org_id AS case_org_id "
        "FROM case_items i JOIN cases c ON c.id=i.case_id "
        "WHERE i.case_id=? AND i.no=?",
        (case_id, no),
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "分项不存在")
    if item["type"] != "协助查询函" or pre_letters.normalize(
        item["pre_letter"], item["type"]
    ) != "assist":
        conn.close()
        raise HTTPException(409, "该分项当前不是协助查询函")
    if item["pre_letter_sent"] or (item["pre_letter_reply"] or "").strip():
        conn.close()
        raise HTTPException(409, "协助查询函已发出，不能再修改协助单位")

    raw_choices = (
        [choice.model_dump() for choice in body.targets]
        if body.targets
        else [{"organization_id": value, "agency_name": ""} for value in body.organization_ids]
    )
    choices = []
    seen_choices = set()
    for raw in raw_choices:
        org_id = raw.get("organization_id")
        agency_name = str(raw.get("agency_name") or "").strip()
        if org_id is not None:
            key = ("id", int(org_id))
            choice = {"organization_id": int(org_id), "agency_name": ""}
        else:
            if not agency_name:
                continue
            if len(agency_name) > 100:
                conn.close()
                raise HTTPException(400, "协助单位名称不能超过100个字符")
            key = ("name", "".join(agency_name.split()).casefold())
            choice = {"organization_id": None, "agency_name": agency_name}
        if key in seen_choices:
            continue
        seen_choices.add(key)
        choices.append(choice)
    if not choices:
        conn.close()
        raise HTTPException(400, "请至少选择一个协助单位")
    if len(choices) > 5:
        conn.close()
        raise HTTPException(400, "单个申请事项最多选择五个协助单位")
    organization_ids = [
        choice["organization_id"]
        for choice in choices
        if choice["organization_id"] is not None
    ]
    current_org_id = _current_account_org_id(conn, request) or item["case_org_id"]
    if current_org_id is not None and int(current_org_id) in organization_ids:
        conn.close()
        raise HTTPException(400, "不能将当前受理机关选为协助单位")

    rows = []
    if organization_ids:
        placeholders = ",".join("?" for _ in organization_ids)
        rows = conn.execute(
            f"SELECT id,name FROM orgs WHERE id IN ({placeholders})",
            organization_ids,
        ).fetchall()
    org_by_id = {int(row["id"]): row["name"] for row in rows}
    missing = [org_id for org_id in organization_ids if org_id not in org_by_id]
    if missing:
        conn.close()
        raise HTTPException(400, "所选协助单位不存在或已被删除")
    current_org_name = ""
    if current_org_id is not None:
        current_org = conn.execute(
            "SELECT name FROM orgs WHERE id=?", (current_org_id,)
        ).fetchone()
        current_org_name = str(current_org["name"] or "").strip() if current_org else ""
    custom_names = [
        choice["agency_name"] for choice in choices if choice["organization_id"] is None
    ]
    if current_org_name and any(
        "".join(name.split()).casefold() == "".join(current_org_name.split()).casefold()
        for name in custom_names
    ):
        conn.close()
        raise HTTPException(400, "不能将当前受理机关选为协助单位")

    try:
        prior_advise = json.loads(item["advise_result"] or "{}")
    except (TypeError, json.JSONDecodeError):
        prior_advise = {}
    if not isinstance(prior_advise, dict):
        prior_advise = {}
    old_targets = assist_query.selected_target_agencies(prior_advise)
    old_by_id = {
        int(target["directory_org_id"]): target
        for target in old_targets
        if target.get("directory_org_id") is not None
    }
    old_by_name = {
        "".join(str(target.get("agency_name") or "").split()).casefold(): target
        for target in old_targets
        if str(target.get("agency_name") or "").strip()
    }
    targets = []
    for choice in choices:
        org_id = choice["organization_id"]
        agency_name = org_by_id[org_id] if org_id is not None else choice["agency_name"]
        old_target = (
            old_by_id.get(org_id)
            if org_id is not None
            else old_by_name.get("".join(agency_name.split()).casefold())
        ) or {}
        targets.append({
            "directory_org_id": org_id,
            "agency_name": agency_name,
            "duty_evidence": list(old_target.get("duty_evidence") or [])[:4],
        })
    deduplicated_targets = []
    target_index_by_name = {}
    for target in targets:
        name_key = "".join(target["agency_name"].split()).casefold()
        existing_index = target_index_by_name.get(name_key)
        if existing_index is None:
            target_index_by_name[name_key] = len(deduplicated_targets)
            deduplicated_targets.append(target)
        elif (
            deduplicated_targets[existing_index]["directory_org_id"] is None
            and target["directory_org_id"] is not None
        ):
            deduplicated_targets[existing_index] = target
    targets = deduplicated_targets
    assessment = dict(
        prior_advise.get("assistAssessment")
        or prior_advise.get("dutyAssessment")
        or {}
    )
    assessment.update({
        "item_no": no,
        "decision": "ASSIST_REQUIRED",
        "target_agencies": targets,
        "reason": f"经办人确认由{'、'.join(target['agency_name'] for target in targets)}协助查询。",
        "review_reasons": [],
        "needs_assistance": True,
    })
    result = assist_query.apply_operator_selection(prior_advise, assessment)
    saved_summary = _item_advise_summary(result)
    conn.execute(
        "UPDATE case_items SET advise_result=?,confirmed=0 WHERE case_id=? AND no=?",
        (json.dumps(saved_summary, ensure_ascii=False), case_id, no),
    )
    conn.commit()
    names = [target["agency_name"] for target in targets]
    db.audit(
        conn,
        case_id,
        _operator(request),
        "修改协助查询单位",
        f"第{no}项；协助单位：{'、'.join(names)}",
    )
    conn.close()
    return {
        "ok": True,
        "recommended_agencies": targets,
        "advise": saved_summary,
        "confirmed": False,
    }


@app.post("/api/cases/{case_id}/items/{no}/verdict", dependencies=[Depends(require_perm("list.todo", "办理"))])
def set_item_verdict(case_id: str, no: int, body: ItemVerdictIn, request: Request):
    """经办人对某一分项改判定性（纠偏）。仅存结论，不改 confirmed 状态。
    同时记录人工终判用于过程审计和准确率评估，不参与后续 AI 研判。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    it = conn.execute(
        "SELECT id,text,text_resolved,type,open_type,qingxing_code,hits,adopted,advise_result,"
        "pre_letter,pre_letter_ok,pre_letter_sent,pre_letter_reply "
        "FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not it:
        conn.close()
        raise HTTPException(404, "分项不存在")
    doc_type = body.type.strip()
    open_type = body.open_type.strip()
    selected_pre_letter = pre_letters.from_document_type(doc_type)
    if doc_type == "可以查阅答复函" or open_type == "可以查阅":
        conn.close()
        raise HTTPException(400, "可以查阅不再作为单独研判结论，请选择已主动公开或予以公开")
    if doc_type == "公开类答复函" and open_type == "部分公开":
        doc_type = "部分公开答复函"
    final_reply_types = {
        "公开类答复函", "部分公开答复函",
        "非公开类答复函", "无法提供答复函",
    }
    try:
        hits = json.loads(it["hits"] or "[]")
    except (TypeError, json.JSONDecodeError):
        hits = []
    try:
        prior_advise = json.loads(it["advise_result"] or "{}")
    except (TypeError, json.JSONDecodeError):
        prior_advise = {}
    if not isinstance(prior_advise, dict):
        prior_advise = {}
    prior_doc_type, prior_open_type = _effective_item_verdict(it)
    evidence_only_update = (
        not (it["type"] or "").strip()
        and not (it["open_type"] or "").strip()
        and not doc_type
        and not open_type
    )
    current_pre_letter = pre_letters.normalize(it["pre_letter"], it["type"])
    pending_sent_assist = (
        current_pre_letter == "assist"
        and bool(it["pre_letter_sent"])
        and not (it["pre_letter_reply"] or "").strip()
    )
    if pending_sent_assist and not evidence_only_update and doc_type != "协助查询函":
        conn.close()
        raise HTTPException(
            409,
            "协助查询函已发出且尚未收到回复，不能直接改判为其他结论",
        )
    verdict_type_changed = not evidence_only_update and (
        prior_doc_type != doc_type or prior_open_type != open_type
    )
    adoption_doc_type = prior_doc_type if evidence_only_update else doc_type
    adoption_open_type = prior_open_type if evidence_only_update else open_type
    condition_analysis = None
    if body.qingxing_code.strip():
        verdict = legal.template_verdict(
            doc_type,
            open_type,
            code=body.qingxing_code,
            reason=body.reason,
            law=body.law,
        )
    elif doc_type == "无法提供答复函":
        verdict = legal.template_verdict(doc_type, open_type, code="WF1")
        condition_analysis = {
            "decision_status": "ready",
            "required_actions": [],
            "supporting_facts": [],
            "missing_facts": [],
            "confidence": None,
            "reason": "无法提供默认优先选择“申请的信息不存在”；经办人可在适用条例中改选其他情形。",
            "llm_live": False,
            "source": "default_priority",
        }
    elif doc_type in final_reply_types:
        prior_codes = []
        if (it["type"] or "").strip() == doc_type and (it["open_type"] or "").strip() == open_type:
            prior_codes.append((it["qingxing_code"] or "").strip())
        prior = prior_advise
        if prior.get("doc") == doc_type and (prior.get("openType") or "") == open_type:
            template = prior.get("templateVerdict") or {}
            prior_codes.extend([template.get("code") or "", *(prior.get("qingxingCodes") or [])])
        condition_analysis = advise.choose_template_condition(
            it["text_resolved"] or it["text"] or "",
            hits,
            doc_type,
            open_type,
            prior_codes=[code for code in prior_codes if code],
            conn=conn,
        )
        verdict = condition_analysis.get("verdict") if condition_analysis else None
    else:
        verdict = None
    if doc_type in final_reply_types and not verdict:
        conn.close()
        raise HTTPException(409, "后台 AI 暂未能给出该类型的具体情形，请稍后重试或先运行 AI 研判")
    old_required = {
        f"{hit.get('src', '')}|{hit.get('t', '')}"
        for hit in hits if hit.get("template_required")
    }
    next_qingxing_code = verdict["code"] if verdict else ""
    selection_changed = (
        (it["type"] or "").strip() != doc_type
        or (it["open_type"] or "").strip() != open_type
        or (it["qingxing_code"] or "").strip() != next_qingxing_code
    )
    if doc_type:
        hits, required_adopted = legal.pin_template_laws(conn, hits, verdict)
    else:
        required_adopted = list(old_required)
    valid_keys = {
        f"{hit.get('src', '')}|{hit.get('t', '')}"
        for hit in hits if hit.get("src") and hit.get("t")
    }
    replace_condition_selection = (
        selection_changed
        and verdict
        and verdict.get("category") in legal.SELECTABLE_CONDITION_CATEGORIES
    )
    template_condition_keys = {
        f"{hit.get('src', '')}|{hit.get('t', '')}"
        for hit in hits if hit.get("template_selectable")
    }
    submitted_adopted = [] if verdict_type_changed else body.adopted
    adopted = [
        key for key in _filter_adopted_for_verdict(
            submitted_adopted, adoption_doc_type, adoption_open_type
        )
        if key in valid_keys
        and (not replace_condition_selection or key not in template_condition_keys)
    ]
    if doc_type and selection_changed:
        adopted.extend(key for key in required_adopted if key not in adopted)
    qingxing_code = next_qingxing_code
    reason = verdict["name"] if verdict else body.reason.strip()
    law = verdict["law"] if verdict else body.law.strip()
    next_advise = prior_advise
    if verdict:
        saved_analysis = prior_advise.get("conditionAnalysis")
        prior_template = prior_advise.get("templateVerdict") or {}
        prior_advice_codes = {
            str(code or "").strip()
            for code in [
                prior_template.get("code"),
                *(prior_advise.get("qingxingCodes") or []),
            ]
            if str(code or "").strip()
        }
        confirms_prior_candidate = (
            prior_advise.get("doc") == doc_type
            and (prior_advise.get("openType") or "") == open_type
            and qingxing_code in prior_advice_codes
        )
        if condition_analysis:
            analysis = condition_analysis
        elif isinstance(saved_analysis, dict) and (
            not selection_changed or confirms_prior_candidate
        ):
            analysis = saved_analysis
        elif confirms_prior_candidate and str(prior_advise.get("suggest") or "").strip():
            analysis = {
                "decision_status": prior_advise.get("decisionStatus") or "ready",
                "required_actions": list(prior_advise.get("requiredActions") or []),
                "supporting_facts": [],
                "missing_facts": [],
                "confidence": prior_advise.get("confidence"),
                "reason": str(prior_advise.get("suggest") or "").strip(),
                "llm_live": bool(prior_advise.get("llm_live")),
                "source": "prior_advice",
            }
        else:
            analysis = {
                "decision_status": "ready",
                "required_actions": [],
                "supporting_facts": [],
                "missing_facts": [],
                "confidence": None,
                "reason": "经办人已明确选择官方模板具体情形。",
                "llm_live": False,
                "source": "operator",
            }
        decision_status = analysis.get("decision_status") or "ready"
        required_actions = list(analysis.get("required_actions") or [])
        analysis_reason = str(analysis.get("reason") or "").strip()
        suggest_parts = [analysis_reason] if analysis_reason else []
        if required_actions:
            suggest_parts.append("待核实：" + "；".join(required_actions))
        next_advise = dict(prior_advise)
        next_advise.update({
            "doc": doc_type,
            "openType": open_type,
            "qingxing": (
                f"候选情形：{verdict['name']}（事实待核实）"
                if decision_status == "needs_facts"
                else f"命中模板情形：{verdict['name']}"
            ),
            "qingxingCodes": [qingxing_code],
            "lawRefs": [
                hit["t"] for hit in hits if hit.get("template_required")
            ],
            "templateVerdict": verdict,
            "decisionStatus": decision_status,
            "requiredActions": required_actions,
            "confidence": analysis.get("confidence"),
            "suggest": "。".join(suggest_parts),
            "llm_live": bool(analysis.get("llm_live")),
            "conditionAnalysis": analysis,
        })
    keep_assist_history = (
        pre_letters.normalize(it["pre_letter"], it["type"]) == "assist"
        and bool(it["pre_letter_sent"] or (it["pre_letter_reply"] or "").strip())
    )
    if (
        doc_type != "协助查询函"
        and isinstance(next_advise, dict)
        and not keep_assist_history
    ):
        next_advise = dict(next_advise)
        next_advise.pop("assistAssessment", None)
        next_advise.pop("assistPromptVersion", None)
        next_advise.pop("assistSource", None)
        next_advise["assistApplied"] = False
    if not evidence_only_update:
        next_advise = _track_operator_override(
            prior_advise,
            next_advise,
            doc_type,
            open_type,
        )
    attachments = list(dict.fromkeys(
        (hit.get("t") or "").strip()
        for hit in hits
        if hit.get("src") == "资料共享库"
        and f"资料共享库|{hit.get('t', '')}" in adopted
        and (hit.get("t") or "").strip()
    ))
    persisted_pre_letter = selected_pre_letter or current_pre_letter
    pre_letter_ok = it["pre_letter_ok"]
    pre_letter_sent = it["pre_letter_sent"]
    pre_letter_reply = it["pre_letter_reply"]
    if selected_pre_letter and selected_pre_letter != current_pre_letter:
        pre_letter_ok = 1 if selected_pre_letter == "thirdparty" else None
        pre_letter_sent = 0
        pre_letter_reply = None
    elif (
        selected_pre_letter == "thirdparty"
        and not pre_letter_sent
        and not pre_letter_reply
    ):
        pre_letter_ok = 1
    elif (
        not selected_pre_letter
        and current_pre_letter
        and not pre_letter_sent
        and not pre_letter_reply
        and (
            pre_letters.from_document_type(it["type"]) == current_pre_letter
            or pre_letter_ok in (None, 0)
        )
    ):
        persisted_pre_letter = None
        pre_letter_ok = None
    conn.execute(
        "UPDATE case_items SET type=?,open_type=?,qingxing_code=?,reason=?,law=?,hits=?,adopted=?,attach=?,advise_result=?,"
        "pre_letter=?,pre_letter_ok=?,pre_letter_sent=?,pre_letter_reply=? "
        "WHERE case_id=? AND no=?",
        (doc_type, open_type, qingxing_code, reason, law,
         json.dumps(hits, ensure_ascii=False), json.dumps(adopted, ensure_ascii=False),
         json.dumps(attachments, ensure_ascii=False),
         json.dumps(next_advise, ensure_ascii=False),
         persisted_pre_letter, pre_letter_ok, pre_letter_sent, pre_letter_reply,
         case_id, no))
    conn.commit()
    # 记录人工终判及是否相对 AI 初判发生改判；失败不阻断业务。
    try:
        last = conn.execute(
            "SELECT doc_type, open_type FROM verdict_log WHERE case_id=? AND item_no=? AND stage='advise' "
            "ORDER BY id DESC LIMIT 1", (case_id, no)).fetchone()
        changed = 1 if (last and (last["doc_type"] != doc_type or
                                  (last["open_type"] or "") != open_type)) else 0
        db.log_verdict(conn, case_id=case_id, item_no=no, stage="correct", actor=_actor(request),
                       content=it["text"] or "", doc_type=doc_type, open_type=open_type,
                       qingxing=[qingxing_code] if qingxing_code else [],
                       reason=reason, law=law, changed=changed)
    except Exception as _e:
        print(f"[verdict_log] 终判回流跳过: {_e}")
    conn.close()
    return {
        "ok": True,
        "type": doc_type,
        "open_type": open_type,
        "qingxing_code": qingxing_code,
        "reason": reason,
        "law": law,
        "hits": hits,
        "adopted": adopted,
        "attach": attachments,
        "pre_letter": persisted_pre_letter,
        "pre_letter_ok": pre_letter_ok,
        "template_verdict": verdict,
        "condition_analysis": condition_analysis,
        "advise": next_advise,
    }


class ItemConfirmIn(BaseModel):
    confirmed: bool = True
    editor: str = ""


class ItemReplySegmentIn(BaseModel):
    scope: str = ""
    qingxing_code: str = ""
    response_text: str = ""
    adopted: list[str] = []


class ItemReplyContentIn(BaseModel):
    explanation: str = ""
    segments: list[ItemReplySegmentIn] = []


@app.put(
    "/api/cases/{case_id}/items/{no}/reply-content",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def save_item_reply_content(
    case_id: str, no: int, body: ItemReplyContentIn, request: Request
):
    """保存逐项答复的事实说明，以及同一申请事项内的多个答复分段。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    item = conn.execute(
        "SELECT id,adopted FROM case_items WHERE case_id=? AND no=?", (case_id, no)
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "申请事项不存在")
    explanation = body.explanation.strip()
    if len(explanation) > 4000:
        conn.close()
        raise HTTPException(400, "答复事实与处理说明不能超过4000字")
    if len(body.segments) > 12:
        conn.close()
        raise HTTPException(400, "单个申请事项最多支持12个答复分段")
    try:
        item_adopted = set(json.loads(item["adopted"] or "[]"))
    except (TypeError, json.JSONDecodeError):
        item_adopted = set()
    segments = []
    for index, segment in enumerate(body.segments, 1):
        option = legal.verdict_option(segment.qingxing_code)
        if not option:
            conn.close()
            raise HTTPException(400, f"第{index}个答复分段未选择有效的官方模板情形")
        scope = segment.scope.strip()
        response_text = segment.response_text.strip()
        if not response_text:
            conn.close()
            raise HTTPException(400, f"第{index}个答复分段尚未填写事实与处理说明")
        if len(scope) > 500 or len(response_text) > 4000:
            conn.close()
            raise HTTPException(400, f"第{index}个答复分段内容过长")
        adopted = list(dict.fromkeys(
            key.strip() for key in segment.adopted if key.strip() in item_adopted
        ))
        segments.append({
            "scope": scope,
            "qingxing_code": option["code"],
            "response_text": response_text,
            "adopted": adopted,
        })
    conn.execute(
        "UPDATE case_items SET reply_explanation=?,reply_segments=?,confirmed=0 "
        "WHERE case_id=? AND no=?",
        (explanation, json.dumps(segments, ensure_ascii=False), case_id, no),
    )
    conn.commit()
    db.audit(
        conn,
        case_id,
        _operator(request),
        "编辑逐项答复内容",
        f"第{no}项；答复分段{len(segments)}个",
    )
    conn.close()
    return {"ok": True, "reply_explanation": explanation, "reply_segments": segments}


@app.post("/api/cases/{case_id}/items/{no}/confirm", dependencies=[Depends(require_perm("list.todo", "办理"))])
def confirm_item(case_id: str, no: int, body: ItemConfirmIn, request: Request):
    """逐项复核确认 / 取消确认。"""
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    it = conn.execute(
        "SELECT id,type,open_type,adopted,advise_result FROM case_items "
        "WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not it:
        conn.close()
        raise HTTPException(404, "分项不存在")
    if body.confirmed and not (it["type"] or "").strip():
        conn.close()
        raise HTTPException(400, "请先确认该分项的答复类型")
    if body.confirmed:
        if (
            (it["type"] or "").strip() == "协助查询函"
            and assist_query.operator_selection_applied(it["advise_result"])
            and not assist_query.selected_target_agencies(it["advise_result"])
        ):
            conn.close()
            raise HTTPException(400, "请先选择协助查询单位")
        try:
            adopted = json.loads(it["adopted"] or "[]")
        except (TypeError, json.JSONDecodeError):
            adopted = []
        allowed = _filter_adopted_for_verdict(
            adopted if isinstance(adopted, list) else [],
            (it["type"] or "").strip(),
            (it["open_type"] or "").strip(),
        )
        if allowed != adopted:
            message = _content_evidence_restriction_message(
                (it["type"] or "").strip(), (it["open_type"] or "").strip()
            )
            conn.close()
            raise HTTPException(400, message or "采纳依据与当前研判类型不匹配")
        required_source = _required_content_evidence_source(
            (it["type"] or "").strip(), (it["open_type"] or "").strip()
        )
        if required_source and not any(
            key.partition("|")[0] == required_source for key in allowed
        ):
            message = _missing_content_evidence_message(
                (it["type"] or "").strip(), (it["open_type"] or "").strip()
            )
            conn.close()
            raise HTTPException(400, message)
    conn.execute("UPDATE case_items SET confirmed=? WHERE case_id=? AND no=?",
                 (1 if body.confirmed else 0, case_id, no))
    conn.commit()
    db.audit(conn, case_id, op,
             "分项复核确认" if body.confirmed else "分项取消确认", f"第{no}项")
    conn.close()
    return {"ok": True}


# ---------------- 复合件逐项前置文书（征求第三方意见函 / 协助查询函）----------------
PRE_LETTER_META = {
    "thirdparty": {"name": "征求第三方意见函", "law": "《政府信息公开条例》第三十二条",
                   "ai": "涉及第三方个人信息、商业秘密等，公开前须先征求第三方意见"},
    "assist": {"name": "协助查询函", "law": "《政府信息公开条例》第三十六条",
               "ai": "所涉信息可能由其他行政机关制作或保存，需发函协助查询"},
}


class PreLetterJudgeIn(BaseModel):
    ok: bool | None = None   # True=需出具前置函，False=不涉及，None=重置为待判
    editor: str = ""


@app.post("/api/cases/{case_id}/items/{no}/pre-letter/judge", dependencies=[Depends(require_perm("list.todo", "办理"))])
def pre_letter_judge(case_id: str, no: int, body: PreLetterJudgeIn, request: Request):
    """前置文书人工判定：需出具(1) / 不涉及(0) / 重置待判(NULL)。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    pre_letters.backfill(conn, case_id)
    it = conn.execute("SELECT pre_letter FROM case_items WHERE case_id=? AND no=?", (case_id, no)).fetchone()
    if not it:
        conn.close()
        raise HTTPException(404, "分项不存在")
    if it["pre_letter"] == "thirdparty":
        conn.close()
        raise HTTPException(
            409,
            "第三方征求意见流程由研判结论直接确定，无需另行确认涉及或不涉及",
        )
    val = None if body.ok is None else (1 if body.ok else 0)
    conn.execute("UPDATE case_items SET pre_letter_ok=? WHERE case_id=? AND no=?",
                 (val, case_id, no))
    conn.commit()
    conn.close()
    return {"ok": True}


class PreLetterEditorIn(BaseModel):
    editor: str = ""


@app.post("/api/cases/{case_id}/items/{no}/pre-letter/send", dependencies=[Depends(require_perm("list.todo", "办理"))])
def pre_letter_send(case_id: str, no: int, body: PreLetterEditorIn, request: Request):
    """发出前置函：该分项转「已发函·待回复」，整件挂起（待外部反馈）。"""
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    pre_letters.backfill(conn, case_id)
    it = conn.execute(
        "SELECT pre_letter,advise_result FROM case_items WHERE case_id=? AND no=?",
        (case_id, no),
    ).fetchone()
    if not it or not it["pre_letter"]:
        conn.close()
        raise HTTPException(400, "该分项无前置文书")
    if it["pre_letter"] == "assist":
        conn.close()
        raise HTTPException(409, "协助查询函请在整件底部统一生成并挂起")
    if it["pre_letter"] == "thirdparty":
        conn.close()
        raise HTTPException(409, "征求第三方意见函请在整件底部统一编辑、生成并挂起")
    conn.execute("UPDATE case_items SET pre_letter_ok=1, pre_letter_sent=1 WHERE case_id=? AND no=?",
                 (case_id, no))
    conn.commit()
    name = PRE_LETTER_META.get(it["pre_letter"], {}).get("name", "前置文书")
    db.audit(conn, case_id, op, "发出前置函", f"第{no}项《{name}》已发出，件转待外部反馈")
    conn.close()
    return {"ok": True, "name": name}


class ExternalFeedbackIn(BaseModel):
    third_party_name: str = ""
    third_party_type: str = ""
    third_party_body: str = ""


@app.post("/api/cases/{case_id}/external-feedback", dependencies=[Depends(require_perm("list.todo", "办理"))])
def transfer_to_external_feedback(
    case_id: str,
    body: ExternalFeedbackIn,
    request: Request,
):
    """将整件中已确认需要的第三方意见函/协助查询函一次性发出并转待外部反馈。"""
    op = _operator(request)
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)
    pre_letters.backfill(conn, case_id)
    item_state = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(confirmed), 0) AS confirmed "
        "FROM case_items WHERE case_id=?",
        (case_id,),
    ).fetchone()

    pending = conn.execute(
        """SELECT * FROM case_items
           WHERE case_id=? AND pre_letter IN ('thirdparty','assist')
             AND COALESCE(pre_letter_ok,1)=1
             AND (pre_letter_reply IS NULL OR pre_letter_reply='')
           ORDER BY no""",
        (case_id,),
    ).fetchall()
    if not pending:
        conn.close()
        raise HTTPException(409, "本件没有待发出或待回复的外部函件")
    workflow_types = {
        row["pre_letter"]
        for row in conn.execute(
            "SELECT pre_letter FROM case_items WHERE case_id=? "
            "AND pre_letter IN ('thirdparty','assist') "
            "AND COALESCE(pre_letter_ok,1)=1",
            (case_id,),
        ).fetchall()
    }
    workflow_types.update(
        "thirdparty" if row["doc_type"] == "征求第三方意见函" else "assist"
        for row in conn.execute(
            "SELECT DISTINCT doc_type FROM documents WHERE case_id=? "
            "AND doc_type IN ('征求第三方意见函','协助查询函') "
            "AND COALESCE(status,'')<>'已合并'",
            (case_id,),
        ).fetchall()
    )
    if workflow_types == {"thirdparty", "assist"}:
        conn.close()
        raise HTTPException(
            409,
            "征求第三方意见函与协助查询函不能在同一办件中同时生成，请先调整研判结论",
        )
    all_items_confirmed = bool(
        item_state["total"] and item_state["confirmed"] == item_state["total"]
    )
    if not all_items_confirmed:
        pending = [row for row in pending if row["pre_letter"] == "assist"]
        if not pending:
            conn.close()
            raise HTTPException(400, "请先完成全部诉求复核确认")
    missing_assist_targets = [
        row["no"] for row in pending
        if row["pre_letter"] == "assist"
        and assist_query.operator_selection_applied(row["advise_result"])
        and not assist_query.selected_target_agencies(row["advise_result"])
    ]
    if missing_assist_targets:
        conn.close()
        raise HTTPException(
            400,
            f"第{'、'.join(str(no) for no in missing_assist_targets)}项尚未选择协助查询单位",
        )

    newly_sent = [row for row in pending if not row["pre_letter_sent"]]
    all_item_rows = conn.execute(
        "SELECT * FROM case_items WHERE case_id=? ORDER BY no", (case_id,)
    ).fetchall()
    existing_letters = _assist_letter_rows(conn, case_id, include_body=True)
    pending_assist_nos = {
        row["no"] for row in pending if row["pre_letter"] == "assist"
    }
    active_letters_by_recipient: dict[tuple[str, ...], list[dict]] = {}
    for letter in existing_letters:
        if not pending_assist_nos.intersection(letter.get("item_nos") or []):
            continue
        active_letters_by_recipient.setdefault(
            assist_letters.recipient_key(letter), []
        ).append(letter)
    has_new_assist = any(
        row["pre_letter"] == "assist" for row in newly_sent
    )
    has_duplicate_assist_letters = any(
        len(group) > 1 for group in active_letters_by_recipient.values()
    )
    assist_items = [
        db.row_to_item(row) for row in pending if row["pre_letter"] == "assist"
    ] if has_new_assist or has_duplicate_assist_letters else []
    org = _case_document_org(conn, case, request)
    actor = {**(current_ctx(request) or {}), "name": op}
    generated_third_party = None
    if any(row["pre_letter"] == "thirdparty" for row in newly_sent):
        try:
            finalized_body = third_party_letters.finalize_draft(
                body.third_party_body,
                recipient_name=body.third_party_name,
                recipient_type=body.third_party_type,
            )
        except third_party_letters.ThirdPartyLetterError as exc:
            conn.close()
            raise HTTPException(400, str(exc)) from exc
        generated_third_party = {
            "title": "征求第三方意见函",
            "body": finalized_body,
            "recipient_name": body.third_party_name.strip(),
            "recipient_type": body.third_party_type.strip(),
            "item_nos": [int(row["no"]) for row in all_item_rows],
            "document_no": documents.notice_document_number(org, conn),
        }
    try:
        letters = assist_letters.compose(case, assist_items, org=org, actor=actor)
    except assist_letters.AssistLetterError as exc:
        conn.close()
        raise HTTPException(400, str(exc)) from exc

    saved_letters = []
    saved_third_party = None
    merged_document_ids = []
    try:
        if generated_third_party:
            metadata_json = json.dumps(
                third_party_letters.storage_metadata(generated_third_party),
                ensure_ascii=False,
            )
            existing_third_party = _third_party_letter_row(
                conn, case_id, include_body=True
            )
            if existing_third_party:
                third_party_document_id = existing_third_party["document_id"]
                conn.execute(
                    "UPDATE documents SET title=?,body=?,status='已发',editor=?,"
                    "metadata_json=?,updated_at=datetime('now','localtime') WHERE id=?",
                    (
                        generated_third_party["title"],
                        generated_third_party["body"],
                        op,
                        metadata_json,
                        third_party_document_id,
                    ),
                )
            else:
                cursor = conn.execute(
                    """INSERT INTO documents(
                         case_id,doc_type,title,body,attach,adopted,status,editor,metadata_json
                       ) VALUES(?,?,?,?,?,?, '已发', ?,?)""",
                    (
                        case_id,
                        "征求第三方意见函",
                        generated_third_party["title"],
                        generated_third_party["body"],
                        "[]",
                        "[]",
                        op,
                        metadata_json,
                    ),
                )
                third_party_document_id = cursor.lastrowid
            saved = conn.execute(
                "SELECT id,title,body,status,editor,metadata_json,created_at,updated_at "
                "FROM documents WHERE id=?",
                (third_party_document_id,),
            ).fetchone()
            saved_third_party = third_party_letters.stored_view(
                saved, include_body=True
            )
        for generated in letters:
            metadata_json = json.dumps(
                assist_letters.storage_metadata(generated), ensure_ascii=False
            )
            generated_item_nos = set(generated.get("item_nos") or [])
            matching_existing = [
                letter for letter in existing_letters
                if assist_letters.recipient_key(letter)
                == assist_letters.recipient_key(generated)
                and generated_item_nos.intersection(letter.get("item_nos") or [])
            ]
            existing = matching_existing[0] if matching_existing else None
            if existing:
                document_id = existing["document_id"]
                conn.execute(
                    """UPDATE documents
                       SET body=?,status='已发',editor=?,metadata_json=?,
                           updated_at=datetime('now','localtime')
                       WHERE id=?""",
                    (generated["body"], op, metadata_json, document_id),
                )
                duplicate_ids = [
                    letter["document_id"] for letter in matching_existing[1:]
                ]
                if duplicate_ids:
                    placeholders = ",".join("?" for _ in duplicate_ids)
                    conn.execute(
                        f"UPDATE documents SET status='已合并',editor=?,"
                        f"updated_at=datetime('now','localtime') "
                        f"WHERE id IN ({placeholders})",
                        (op, *duplicate_ids),
                    )
                    merged_document_ids.extend(duplicate_ids)
            else:
                cursor = conn.execute(
                    """INSERT INTO documents(
                         case_id,doc_type,title,body,attach,adopted,status,editor,metadata_json
                       ) VALUES(?,?,?,?,?,?, '已发', ?,?)""",
                    (
                        case_id,
                        "协助查询函",
                        generated["title"],
                        generated["body"],
                        "[]",
                        "[]",
                        op,
                        metadata_json,
                    ),
                )
                document_id = cursor.lastrowid
            saved = conn.execute(
                "SELECT id,title,body,status,editor,metadata_json,created_at,updated_at "
                "FROM documents WHERE id=?",
                (document_id,),
            ).fetchone()
            saved_letters.append(
                assist_letters.stored_view(saved, include_body=True)
            )
        if newly_sent:
            placeholders = ",".join("?" for _ in newly_sent)
            conn.execute(
                f"UPDATE case_items SET pre_letter_ok=1, pre_letter_sent=1 "
                f"WHERE case_id=? AND no IN ({placeholders})",
                (case_id, *(row["no"] for row in newly_sent)),
            )
    except Exception:
        conn.rollback()
        conn.close()
        raise
    item_nos = [row["no"] for row in pending]
    names = sorted({PRE_LETTER_META[row["pre_letter"]]["name"] for row in pending})
    db.audit(
        conn,
        case_id,
        op,
        "转待外部反馈",
        f"第{'、'.join(str(no) for no in item_nos)}项外部函件已发出或等待回复"
        + (
            f"；重复协助查询函记录 {','.join(str(value) for value in merged_document_ids)} 已合并"
            if merged_document_ids else ""
        ),
    )
    conn.close()
    return {
        "ok": True,
        "count": len(newly_sent),
        "pending_count": len(pending),
        "item_nos": item_nos,
        "names": names,
        "assist_letter_count": len(saved_letters),
        "assist_letters": saved_letters,
        "third_party_letter": saved_third_party,
        "next": "suspend",
    }


class PreLetterReplyIn(BaseModel):
    result: str
    date: str = ""
    file: str = ""
    editor: str = ""


@app.post("/api/cases/{case_id}/items/{no}/pre-letter/reply", dependencies=[Depends(require_perm("list.todo", "办理"))])
def pre_letter_reply(case_id: str, no: int, body: PreLetterReplyIn, request: Request):
    """登记外部回执：该分项解挂。整件全部回执后解除待外部反馈。"""
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    it = conn.execute("SELECT pre_letter FROM case_items WHERE case_id=? AND no=?", (case_id, no)).fetchone()
    if not it:
        conn.close()
        raise HTTPException(404, "分项不存在")
    reply = json.dumps({"result": body.result, "date": body.date, "file": body.file}, ensure_ascii=False)
    # 外部反馈可能改变公开结论；登记后撤销该诉求的旧确认，强制经办人重新核对。
    conn.execute(
        "UPDATE case_items SET pre_letter_reply=?, confirmed=0 WHERE case_id=? AND no=?",
        (reply, case_id, no),
    )
    conn.commit()
    db.audit(conn, case_id, op, "登记外部反馈", f"第{no}项回执：{body.result}；该项待重新复核确认")
    conn.close()
    return {"ok": True}


@app.post("/api/cases/{case_id}/items/{no}/pre-letter/reopen", dependencies=[Depends(require_perm("list.todo", "办理"))])
def pre_letter_reopen(case_id: str, no: int, body: PreLetterEditorIn, request: Request):
    """撤销已登记回执，重新登记。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    conn.execute(
        "UPDATE case_items SET pre_letter_reply=NULL, confirmed=0 WHERE case_id=? AND no=?",
        (case_id, no),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


def _case_document_org(conn, case: dict, request: Request) -> dict:
    """文书落款以办件所属受理机关为准，缺少历史关联时才回退操作人机构。"""
    row = None
    if case.get("org_id"):
        row = conn.execute(
            """SELECT o.id AS org_id,o.name AS org_name,o.short AS org_short,o.code AS org_code,
                      o.document_name,o.contact_department,o.review_org,o.litigation_court,
                      o.phone AS org_phone,o.address AS org_address,
                      o.parent_id AS org_parent_id,p.name AS org_parent_name
               FROM orgs o LEFT JOIN orgs p ON p.id=o.parent_id WHERE o.id=?""",
            (case["org_id"],),
        ).fetchone()
    if row:
        return dict(row)
    return current_ctx(request) or {}


def _with_current_response_number(
    conn, case: dict, request: Request, document: dict
) -> dict:
    org = _case_document_org(conn, case, request)
    number = documents.current_response_document_number(
        conn, case["id"], org
    )
    return documents.with_response_document_number(document, number)


class CompositeFinalizeIn(BaseModel):
    editor: str = ""


@app.post("/api/cases/{case_id}/composite/finalize", dependencies=[Depends(require_perm("list.todo", "办理"))])
def composite_finalize(case_id: str, body: CompositeFinalizeIn, request: Request):
    """旧版逐项办件全部诉求确认后，确定性合成逐项答复函。
    直接生成待办结文书；上级复核不再作为系统流程门控。"""
    op = _operator(request)
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)
    if int(case.get("workflow_version") or 1) >= 2:
        conn.close()
        raise HTTPException(410, "新版办件必须使用版本化文书接口")
    rows = conn.execute(
        "SELECT * FROM case_items WHERE case_id=? ORDER BY no", (case_id,)
    ).fetchall()
    if not rows:
        conn.close()
        raise HTTPException(400, "该办件没有可办理的申请诉求")
    items = [db.row_to_item(it) for it in rows]
    public_information.enrich_item_public_sources(conn, items)
    if not items or not all(it["confirmed"] for it in items):
        conn.close()
        raise HTTPException(400, "尚有分项未复核确认")
    if any(not (it.get("type") or "").strip() for it in items):
        conn.close()
        raise HTTPException(400, "存在未确认答复类型的分项")

    org = _case_document_org(conn, case, request)
    now = datetime.now()
    try:
        document_number = documents.assign_response_document_number(
            conn, case_id, org
        )
        doc_payload = composite_documents.compose(
            case,
            items,
            org=org,
            document_number=document_number,
            issue_date=f"{now.year}年{now.month}月{now.day}日",
        )
    except composite_documents.InvalidCompositeDocument as exc:
        conn.rollback()
        conn.close()
        raise HTTPException(409, str(exc)) from exc
    except Exception:
        conn.rollback()
        conn.close()
        raise
    doc_type = doc_payload["doc_type"]
    body_text = doc_payload["body"]
    attachments = doc_payload["attach"]
    adopted = doc_payload["adopted"]
    conn.execute(
        "INSERT INTO documents(case_id,doc_type,open_type,title,body,attach,adopted,status,editor) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            case_id, doc_type, doc_payload["open_type"], "答复函", body_text,
            json.dumps(attachments, ensure_ascii=False), json.dumps(adopted, ensure_ascii=False),
            "待办结", op,
        ))
    conn.execute(
        "UPDATE cases SET doc=?, confirmed_type=?, ai_done=1, "
        "updated_at=datetime('now','localtime') WHERE id=?",
        (doc_type, doc_type, case_id))
    conn.commit()
    db.audit(conn, case_id, op, "生成答复函",
             f"{len(items)} 项诉求全部确认，合成{doc_type}")
    conn.close()
    return {"ok": True, "next": "doc", **doc_payload}


# ---------------- 分流件人工复核（疑似补正 / 疑似不予受理）----------------
class DivertReviewIn(BaseModel):
    kind: str            # supplement | reject
    action: str          # pass（转办理）| confirm（确需，出文书）
    editor: str = ""


@app.post("/api/cases/{case_id}/divert-review", dependencies=[Depends(require_perm("list.todo", "办理"))])
def divert_review(case_id: str, body: DivertReviewIn, request: Request):
    """分流件人工复核：
    - pass：复核认为不成立 → route 转『受理』回办理列表（status=待认领）。
    - confirm：复核认为成立 → 出具对应文书；补正件留原列表待补正到达，不予受理件直接办结。"""
    op = _operator(request)
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)

    if body.action == "pass":
        conn.execute(
            "UPDATE cases SET route='受理', status='待认领', divert_reason=NULL, "
            "updated_at=datetime('now','localtime') WHERE id=?", (case_id,))
        conn.commit()
        db.audit(conn, case_id, op, "分流复核·转办理",
                 f"{'补正' if body.kind == 'supplement' else '不予受理'}复核不成立，转入依申请公开办理")
        conn.close()
        return {"ok": True, "next": "todo"}

    # confirm：出具文书
    doc_type = "补正通知" if body.kind == "supplement" else "不予受理告知书"
    letter_body = letter.fill(doc_type, case) or f"《{doc_type}》正文（模板占位，可在文书生成中完善）。"
    conn.execute(
        "INSERT INTO documents(case_id,doc_type,title,body,status,editor) VALUES(?,?,?,?, '已发', ?)",
        (case_id, doc_type, doc_type, letter_body, op))
    if body.kind == "reject":
        # 不予受理即终结办理
        conn.execute(
            "UPDATE cases SET status='已办结', doc=?, updated_at=datetime('now','localtime') WHERE id=?",
            (doc_type, case_id))
    else:
        # 补正通知已发，件留补正列表待补正到达
        conn.execute("UPDATE cases SET doc=? WHERE id=?", (doc_type, case_id))
    conn.commit()
    db.audit(conn, case_id, op, "出具" + doc_type,
             "分流复核成立，出具" + doc_type)
    conn.close()
    return {"ok": True, "next": "doc", "doc_type": doc_type, "body": letter_body}


class ClaimIn(BaseModel):
    handler: str = ""


@app.post("/api/cases/{case_id}/claim", dependencies=[Depends(require_perm("list.todo", "办理"))])
def claim_case(case_id: str, body: ClaimIn, request: Request):
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    conn.execute("UPDATE cases SET handler=?, status='办理中', updated_at=datetime('now','localtime') WHERE id=?",
                 (op, case_id))
    conn.commit()
    db.audit(conn, case_id, op, "认领", f"认领并进入办理中")
    conn.close()
    return {"ok": True}


# ---------------- AI 检索 / 研判 ----------------
@app.post("/api/cases/{case_id}/advise", dependencies=[Depends(require_perm("list.todo", "办理"))])
def run_advise(case_id: str, request: Request):
    """兼容旧客户端：改为启动后台研判任务，不再让 HTTP 请求等待模型返回。"""
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    conn.close()
    ctx = current_ctx(request)
    try:
        return case_analysis.start(
            case_id,
            _operator(request),
            org_id=(ctx or {}).get("org_id"),
            material_owner=access.shared_material_owner(ctx),
        )
    except case_analysis.AlreadyRunning as exc:
        raise HTTPException(409, str(exc)) from exc
    except case_analysis.CaseNotFound as exc:
        raise HTTPException(404, "件不存在") from exc


@app.post("/api/cases/{case_id}/analysis", dependencies=[Depends(require_perm("list.todo", "办理"))])
def start_case_analysis(case_id: str, request: Request):
    """启动或重新启动办件级 AI 研判；活动任务由数据库原子状态拒绝重复启动。"""
    return run_advise(case_id, request)


@app.get("/api/verdict-log", dependencies=[Depends(require_perm("sys-role", "查看"))])
def verdict_log(limit: int = 200):
    """AI 初判与人工终判的过程审计和准确率统计；记录不参与 AI 研判。"""
    conn = db.get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM verdict_log ORDER BY id DESC LIMIT ?", (max(1, min(2000, limit)),))]
    stat = conn.execute(
        "SELECT COUNT(*) total, "
        "SUM(CASE WHEN stage='advise' THEN 1 ELSE 0 END) advise_n, "
        "SUM(CASE WHEN stage='correct' THEN 1 ELSE 0 END) correct_n, "
        "SUM(CASE WHEN stage='correct' AND changed=1 THEN 1 ELSE 0 END) changed_n, "
        "SUM(CASE WHEN stage='advise' AND llm_live=0 THEN 1 ELSE 0 END) rule_fallback_n "
        "FROM verdict_log").fetchone()
    conn.close()
    for r in rows:
        r["qingxing"] = json.loads(r.get("qingxing") or "[]")
    s = dict(stat)
    # 人工纠偏率：correct 样本中被改判的占比（模型当前准确度的侧写）
    s["correct_rate"] = round(1 - (s["changed_n"] or 0) / s["correct_n"], 3) if s.get("correct_n") else None
    return {"stats": s, "records": rows}


# ---------------- 文书生成 ----------------
class GenIn(BaseModel):
    case_id: str
    doc_type: str
    open_type: str = ""
    attach: list[str] = []
    qingxing: list[str] = []  # 不予公开/部分公开情形 code 列表
    adopted: list[dict] = []  # 经办人采纳的研判依据 [{src,title,url}]


def _download_headers(filename: str) -> dict[str, str]:
    from urllib.parse import quote

    return {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }


def _downloadable_final_document(conn, case_id: str, request: Request) -> dict:
    _, case = _require_case_scope(conn, case_id, request)
    if case.get("status") != "已办结":
        raise HTTPException(409, "办件尚未办结，不能下载定稿文书")
    try:
        document = document_exports.load_final_document(conn, case_id)
        return _with_current_response_number(conn, case, request, document)
    except document_exports.FinalDocumentNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get(
    "/api/cases/{case_id}/document/download",
    dependencies=[Depends(require_perm("list.done", "查看"))],
)
def download_document(case_id: str, request: Request):
    """下载当前用户数据范围内办件的最新定稿答复函。"""
    conn = db.get_conn()
    try:
        document = _downloadable_final_document(conn, case_id, request)
        payload = document_exports.build_word_document(document)
        db.audit(conn, case_id, _operator(request), "下载定稿答复函", f"文书记录 {document['id']}")
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers=_download_headers("答复函.docx"),
    )


@app.get(
    "/api/cases/{case_id}/package/download",
    dependencies=[Depends(require_perm("list.done", "查看"))],
)
def download_package(case_id: str, request: Request):
    """下载当前用户数据范围内办件的定稿答复函、附件与公开链接清单。"""
    conn = db.get_conn()
    try:
        document = _downloadable_final_document(conn, case_id, request)
        try:
            limit = int(os.getenv("DOCUMENT_PACKAGE_MAX_BYTES", str(100 * 1024 * 1024)))
        except ValueError:
            limit = 100 * 1024 * 1024
        try:
            payload, file_count, link_count = document_exports.build_package(
                conn,
                document,
                data_root=db.DB_PATH.parent,
                max_uncompressed_bytes=max(1, limit),
                shared_owner=access.shared_material_owner(current_ctx(request)),
            )
        except document_exports.PackageTooLarge as exc:
            raise HTTPException(413, str(exc)) from exc
        except (document_exports.InvalidFinalDocument, document_exports.AttachmentResolutionError) as exc:
            raise HTTPException(409, str(exc)) from exc
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载办结材料包",
            f"文书记录 {document['id']}，本地附件 {file_count}，公开链接 {link_count}",
        )
    finally:
        conn.close()
    return Response(
        content=payload,
        media_type="application/zip",
        headers=_download_headers("办结材料.zip"),
    )


@app.get(
    "/api/cases/{case_id}/attachments/{attachment_number}/download",
    dependencies=[Depends(require_perm("list.done", "查看"))],
)
def download_attachment(
    case_id: str,
    attachment_number: int,
    request: Request,
):
    """Download one attachment from the final reply without building a ZIP."""
    import mimetypes

    conn = db.get_conn()
    try:
        document = _downloadable_final_document(conn, case_id, request)
        try:
            filename, payload = document_exports.resolve_attachment_file(
                conn,
                document,
                attachment_number,
                data_root=db.DB_PATH.parent,
                shared_owner=access.shared_material_owner(current_ctx(request)),
            )
        except document_exports.AttachmentNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except (
            document_exports.InvalidFinalDocument,
            document_exports.AttachmentResolutionError,
        ) as exc:
            raise HTTPException(409, str(exc)) from exc
        db.audit(
            conn,
            case_id,
            _operator(request),
            "下载随函附件",
            f"文书记录 {document['id']}，附件 {attachment_number}：{filename}",
        )
    finally:
        conn.close()
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Response(
        content=payload,
        media_type=media_type,
        headers=_download_headers(filename),
    )


@app.post("/api/documents/generate", dependencies=[Depends(require_perm("list.todo", "办理"))])
def gen_doc(body: GenIn, request: Request):
    ctx = current_ctx(request)   # 办理机关信息按会话上下文注入文书（去写死机构名）
    conn = db.get_conn()
    r, case = _require_case_scope(conn, body.case_id, request)
    qingxing = list(body.qingxing or [])
    if body.doc_type == "可以查阅答复函" or body.open_type == "可以查阅":
        conn.close()
        raise HTTPException(400, "可以查阅不再作为单独研判结论，请选择已主动公开或予以公开")
    condition_analysis = None
    final_reply_types = {
        "公开类答复函", "部分公开答复函",
        "非公开类答复函", "无法提供答复函",
    }
    if body.doc_type in final_reply_types:
        if qingxing:
            verdict = legal.template_verdict(
                body.doc_type, body.open_type, code=qingxing[0]
            )
            if not verdict:
                conn.close()
                raise HTTPException(400, "具体情形与所选研判类型不匹配")
        else:
            prior = case.get("advise_result") or {}
            prior_codes = []
            if prior.get("doc") == body.doc_type and (prior.get("openType") or "") == body.open_type:
                template = prior.get("templateVerdict") or {}
                prior_codes.extend([template.get("code") or "", *(prior.get("qingxingCodes") or [])])
            hits = [
                item
                for group in (prior.get("groups") or [])
                for item in (group.get("items") or [])
            ]
            condition_analysis = advise.choose_template_condition(
                case.get("content") or "",
                hits,
                body.doc_type,
                body.open_type,
                prior_codes=[code for code in prior_codes if code],
                conn=conn,
            )
            verdict = condition_analysis.get("verdict") if condition_analysis else None
            if not verdict:
                conn.close()
                raise HTTPException(409, "后台 AI 暂未能给出该类型的具体情形，请稍后重试")
            qingxing = [verdict["code"]]
    conn.close()
    adopted_shared = list(dict.fromkeys(
        (item.get("title") or "").strip()
        for item in (body.adopted or [])
        if (item.get("src") or "").strip() == "资料共享库"
        and (item.get("title") or "").strip()
    ))
    attach = list(dict.fromkeys([
        name for name in (body.attach or []) if name in adopted_shared
    ] + adopted_shared))
    # 已主动公开答复函的『获取链接』：优先用经办人采纳的公开网站库项的真实政府网地址；
    # 未采纳则回退用研判检索命中的首条公开网站库地址。
    gov_link = ""
    for a in (body.adopted or []):
        if (a.get("src") == "公开网站库") and (a.get("url") or "").strip():
            gov_link = a["url"].strip()
            break
    if not gov_link and body.doc_type == "公开类答复函" and body.open_type != "予以公开":
        c3 = db.get_conn()
        for g in advise._kb_hits(
            c3,
            case["content"],
            shared_owner=access.shared_material_owner(ctx),
        ):
            if g["src"] == "公开网站库":
                for it in g["items"]:
                    if (it.get("url") or "").strip():
                        gov_link = it["url"].strip()
                        break
            if gov_link:
                break
        c3.close()
    document_org = ctx
    document_number = None
    if body.doc_type in final_reply_types:
        number_conn = db.get_conn()
        try:
            _, number_case = _require_case_scope(number_conn, body.case_id, request)
            document_org = _case_document_org(number_conn, number_case, request)
            document_number = documents.assign_response_document_number(
                number_conn, body.case_id, document_org
            )
            number_conn.commit()
        finally:
            number_conn.close()
    result = documents.build(
        body.doc_type,
        case,
        body.open_type,
        attach,
        qingxing,
        link=gov_link,
        org=document_org,
        document_number=document_number,
    )
    # 经办人采纳的法律依据（法律法规库）：动态引用进正文（采纳几条引几条）
    adopted_laws = []
    for a in (body.adopted or []):
        if (a.get("src") or "").strip() == "法律法规库":
            t = (a.get("title") or "").strip()
            if t and t not in adopted_laws:
                adopted_laws.append(t)
    # 最终答复段由官方模板确定性生成。AI 只负责推荐具体情形，不能改写固定正文或法条。
    result["llm_body"] = False
    # 接通「采纳依据」：材料类采纳 → 随答复送达的材料附件（前端移出文稿单独展示）。
    result.setdefault("attach", [])
    for a in (body.adopted or []):
        src = (a.get("src") or "").strip()
        title = (a.get("title") or "").strip()
        if not title:
            continue
        if src == "资料共享库" and title not in result["attach"]:
            result["attach"].append(title)
    result["adopted"] = body.adopted
    result["adopted_laws"] = adopted_laws  # 已在前面算好（动态引用进正文）
    result["condition_analysis"] = condition_analysis
    # 文号登记状态：当前登录机构是否已在『文号管理』绑定文号；未绑定则前端提示联系管理员新建/确认使用通用文号
    result["wenhao_bound"] = documents.wenhao_bound(document_org)
    result["org_name"] = (document_org or {}).get("org_name", "")
    # 已主动公开答复函且检索到真实政府网链接 → 回传给前端，在「出函前确认」中展示可点链接并逐项核验真实性
    if body.doc_type == "公开类答复函" and body.open_type != "予以公开" and gov_link:
        result["link"] = gov_link
    return result


# ---------------- 法律枚举选项（前端下拉：文书类型 / 不予公开情形） ----------------
@app.get("/api/legal/options")
def legal_options():
    return {"doc_types": legal.doc_type_options(),
            "qingxing": legal.qingxing_options(),
            "verdicts": legal.verdict_options(include_intake=True),
            "reply_verdicts": legal.verdict_options(include_inactive=True),
            "intake_classes": legal.INTAKE_CLASSES}


# ---------------- 收件受理判类（真实 LLM 三分类，替代前端 mock） ----------------
class ClassifyIn(BaseModel):
    content: str = ""
    purpose: str = ""
    applicant: str = ""


@app.post("/api/intake/classify", dependencies=[Depends(require_perm("intake", "查看"))])
def intake_classify(body: ClassifyIn):
    """收件环节 AI 判类：依申请公开件/咨询/信访投诉举报 三分类 + 概率 + 依据。
    返回 {topLabel, confidence, items:[{label,prob}], reason, method}。method=llm|rule。"""
    if not (body.content or "").strip():
        raise HTTPException(400, "缺少申请内容，无法判类")
    return advise.classify_intake(body.dict())


# ---------------- 确认办结 ----------------
class FinishIn(BaseModel):
    doc_type: str = "公开类答复函"
    open_type: str = ""
    attach: list[str] = []
    editor: str = ""
    body: str = ""
    adopted: list[dict] = []  # 采纳依据，归档留痕


@app.post(
    "/api/cases/{case_id}/response-document/draft",
    dependencies=[Depends(require_perm("list.todo", "办理"))],
)
def save_response_document_draft(case_id: str, body: FinishIn, request: Request):
    """保存旧流程答复函草稿；新版逐项办件使用不可变版本化文书接口。"""
    op = _operator(request)
    conn = db.get_conn()
    _, case = _require_case_scope(conn, case_id, request)
    itemized = bool(conn.execute(
        "SELECT 1 FROM case_items WHERE case_id=? LIMIT 1", (case_id,)
    ).fetchone())
    if int(case.get("workflow_version") or 1) >= 2 and itemized:
        conn.close()
        raise HTTPException(409, "新版逐项办件请使用版本化文书保存接口")
    if not (body.body or "").strip():
        conn.close()
        raise HTTPException(400, "答复函正文不能为空")
    attach_json = json.dumps(body.attach, ensure_ascii=False)
    adopted_json = json.dumps(body.adopted, ensure_ascii=False)
    title = "答复函" if "答复函" in body.doc_type else body.doc_type
    cursor = conn.execute(
        """INSERT INTO documents(
             case_id,doc_type,open_type,title,body,attach,adopted,status,editor
           ) VALUES(?,?,?,?,?,?,?,'草稿',?)""",
        (
            case_id, body.doc_type, body.open_type, title, body.body,
            attach_json, adopted_json, op,
        ),
    )
    conn.execute(
        """UPDATE cases SET doc=?,open_type=?,updated_at=datetime('now','localtime')
           WHERE id=?""",
        (body.doc_type, body.open_type, case_id),
    )
    conn.commit()
    db.audit(conn, case_id, op, "保存答复函草稿", f"文书记录 {cursor.lastrowid}")
    conn.close()
    return {"ok": True, "id": cursor.lastrowid, "status": "草稿"}


@app.post("/api/cases/{case_id}/finish", dependencies=[Depends(require_perm("list.todo", "办理"))])
def finish_case(case_id: str, body: FinishIn, request: Request):
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    attach_json = json.dumps(body.attach, ensure_ascii=False)
    adopted_json = json.dumps(body.adopted, ensure_ascii=False)
    document_title = "答复函" if body.doc_type == "部分公开答复函" else body.doc_type
    conn.execute(
        "UPDATE cases SET status='已办结', doc=?, open_type=?, attach=?, ai_done=1, "
        "updated_at=datetime('now','localtime') WHERE id=?",
        (body.doc_type, body.open_type, attach_json, case_id))
    conn.execute(
        "INSERT INTO documents(case_id,doc_type,open_type,title,body,attach,adopted,status,editor) "
        "VALUES(?,?,?,?,?,?,?, '定稿', ?)",
        (case_id, body.doc_type, body.open_type, document_title, body.body, attach_json, adopted_json, op))
    conn.commit()
    db.audit(conn, case_id, op, "确认办结",
             f"定稿{body.doc_type} {body.open_type} 附件{len(body.attach)}份 采纳依据{len(body.adopted)}条")
    conn.close()
    return {"ok": True}


@app.get("/api/cases/{case_id}/audit", dependencies=[Depends(require_any_list_view())])
def get_audit(case_id: str, request: Request):
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    rows = conn.execute("SELECT actor,action,detail,ts FROM audit_log WHERE case_id=? ORDER BY id DESC",
                        (case_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------- 账号管理 ----------------
@app.get("/api/users", dependencies=[Depends(require_perm("sys-acct", "查看"))])
def list_users():
    conn = db.get_conn()
    rows = conn.execute("SELECT username,name,org,role,title,phone,status FROM users").fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/users/{username}/toggle", dependencies=[Depends(require_perm("sys-acct", "办理"))])
def toggle_user(username: str):
    conn = db.get_conn()
    r = conn.execute("SELECT status FROM users WHERE username=?", (username,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "用户不存在")
    new = "停用" if r["status"] == "启用" else "启用"
    conn.execute("UPDATE users SET status=? WHERE username=?", (new, username))
    conn.commit()
    conn.close()
    return {"ok": True, "status": new}


class UserCreateIn(BaseModel):
    username: str
    name: str
    org: str = ""
    role: str = "经办人员"
    title: str = ""
    phone: str = ""
    password: str = ""   # 空=用配置默认密码（settings.default_password），非代码写死


@app.post("/api/users", dependencies=[Depends(require_perm("sys-acct", "办理"))])
def create_user(body: UserCreateIn, request: Request):
    """新建账号：写库 + pbkdf2 密码入库（此前账号管理页只前端 push、不落库，故建的号登不进）。
    密码可自定义，留空则用配置默认密码（settings.default_password）。"""
    import re
    if not re.match(r"^[a-z0-9_]{3,20}$", body.username):
        raise HTTPException(400, "账号需 3-20 位小写字母/数字/下划线")
    conn = db.get_conn()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (body.username,)).fetchone():
        conn.close()
        raise HTTPException(409, f"账号「{body.username}」已存在")
    org_row = conn.execute("SELECT id FROM orgs WHERE name=?", (body.org,)).fetchone()
    org_id = org_row["id"] if org_row else None
    h, s = auth.hash_password(body.password or _default_password(conn))
    conn.execute(
        "INSERT INTO users(username,name,org,role,phone,status,org_id,title,pwd_hash,pwd_salt) "
        "VALUES(?,?,?,?,?, '启用', ?,?,?,?)",
        (body.username, body.name, body.org, body.role, body.phone, org_id, body.title, h, s))
    conn.commit()
    db.audit(conn, "", _actor(request), "新建账号", f"{body.username}·{body.role}·{body.org}")
    conn.close()
    return {"ok": True, "username": body.username}


class UserUpdateIn(BaseModel):
    name: str | None = None
    org: str | None = None
    role: str | None = None
    title: str | None = None
    phone: str | None = None


@app.put("/api/users/{username}", dependencies=[Depends(require_perm("sys-acct", "办理"))])
def update_user(username: str, body: UserUpdateIn, request: Request):
    """编辑账号：改 name/org/role/phone/title（username 主键不可改）。改 org 同步 org_id。"""
    conn = db.get_conn()
    if not conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        conn.close()
        raise HTTPException(404, "用户不存在")
    sets, params = [], []
    for col, val in (("name", body.name), ("role", body.role),
                     ("title", body.title), ("phone", body.phone)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(val)
    if body.org is not None:
        org_row = conn.execute("SELECT id FROM orgs WHERE name=?", (body.org,)).fetchone()
        sets.append("org=?"); params.append(body.org)
        sets.append("org_id=?"); params.append(org_row["id"] if org_row else None)
    if not sets:
        conn.close()
        return {"ok": True}   # 无变更
    params.append(username)
    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE username=?", params)
    conn.commit()
    db.audit(conn, "", _actor(request), "编辑账号", f"{username}·{body.role or ''}·{body.org or ''}")
    conn.close()
    return {"ok": True}


class ResetPwdIn(BaseModel):
    password: str = ""   # 空=用配置默认密码


@app.delete("/api/users/{username}", dependencies=[Depends(require_perm("sys-acct", "办理"))])
def delete_user(username: str, request: Request):
    """删除账号（防呆）：不能删自己；不能删最后一个启用中的系统管理员（否则无人可管）。
    连带清该用户登录会话，删除后即时下线。"""
    ctx = current_ctx(request)
    me = ctx.get("username") if ctx else None
    if username == me:
        raise HTTPException(400, "不能删除当前登录的自己")
    conn = db.get_conn()
    u = conn.execute("SELECT role,status FROM users WHERE username=?", (username,)).fetchone()
    if not u:
        conn.close()
        raise HTTPException(404, "用户不存在")
    if (u["role"] == "系统管理员") and ((u["status"] or "启用") == "启用"):
        left = conn.execute(
            "SELECT COUNT(*) c FROM users WHERE role='系统管理员' "
            "AND COALESCE(NULLIF(status,''),'启用')='启用' AND username!=?", (username,)).fetchone()["c"]
        if left == 0:
            conn.close()
            raise HTTPException(400, "不能删除最后一个启用中的系统管理员")
    conn.execute("DELETE FROM users WHERE username=?", (username,))
    conn.execute("DELETE FROM sessions WHERE username=?", (username,))   # 连带下线
    conn.commit()
    db.audit(conn, "", _actor(request), "删除账号", username)
    conn.close()
    return {"ok": True}


@app.post("/api/users/{username}/reset-pwd", dependencies=[Depends(require_perm("sys-acct", "办理"))])
def reset_user_pwd(username: str, request: Request, body: ResetPwdIn = ResetPwdIn()):
    """重置密码：可自定义，留空则回配置默认密码（settings.default_password，非代码写死）。"""
    conn = db.get_conn()
    if not conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        conn.close()
        raise HTTPException(404, "用户不存在")
    h, s = auth.hash_password(body.password or _default_password(conn))
    conn.execute("UPDATE users SET pwd_hash=?, pwd_salt=? WHERE username=?", (h, s, username))
    conn.commit()
    db.audit(conn, "", _actor(request), "重置密码", username + ("·自定义" if body.password else "·默认"))
    conn.close()
    return {"ok": True}


# ---------------- 登录鉴权 ----------------
class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response):
    conn = db.get_conn()
    r = conn.execute("SELECT * FROM users WHERE username=?", (body.username,)).fetchone()
    if not r or not auth.verify_password(body.password, r["pwd_salt"], r["pwd_hash"]):
        conn.close()
        raise HTTPException(401, "用户名或密码错误")
    if (r["status"] or "启用") != "启用":
        conn.close()
        raise HTTPException(403, "账号已停用，请联系管理员")
    user = {"username": r["username"], "name": r["name"], "role": r["role"],
            "org": r["org"], "title": r["title"]}
    token, _ = auth.create_session(conn, user, ua=request.headers.get("user-agent", ""))
    db.audit(conn, "", r["username"], "登录", f"{r['role']}·{r['org']}")
    conn.close()
    response.set_cookie("ts_session", token, httponly=True, samesite="lax", max_age=12 * 3600)
    return {"token": token, "user": user}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    tok = auth.token_from_request(request)
    conn = db.get_conn()
    auth.delete_session(conn, tok)
    conn.close()
    response.delete_cookie("ts_session")
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request):
    """当前上下文（会话用户，或 demo 默认操作人）+ 功能/数据权限，供前端 perms 网关。
    - 有会话 → 该登录用户 + 其角色 perms；
    - 无会话 + AUTH_ENFORCE 关(demo) → 默认操作人(系统管理员) + 全 perms → 前端零回归；
    - 无会话 + AUTH_ENFORCE 开 → {user:null, perms:null}（前端据此要求登录）。"""
    ctx = current_ctx(request)
    if not ctx:
        return {"user": None, "perms": None}
    return {
        "user": {
            "username": ctx["username"], "name": ctx["name"], "role": ctx["role"],
            "org": ctx["org"], "title": ctx.get("title", ""), "status": "启用",
        },
        "perms": ctx.get("perms") or {"fn": {}, "dp": {}},
    }


# ---------------- 个人信息（本人自助：查看资料 / 改电话 / 改密码，不需系统管理权限） ----------------
class SelfProfileIn(BaseModel):
    phone: str | None = None


class ChangePwdIn(BaseModel):
    old_password: str = ""
    new_password: str = ""


@app.get("/api/auth/profile")
def auth_profile(request: Request):
    """本人资料：账号/姓名/机构/角色/职务/电话（个人信息弹窗展示，非管理接口，仅取本人）。"""
    ctx = current_ctx(request)
    if not ctx:
        raise HTTPException(401, "未登录或会话已过期")
    conn = db.get_conn()
    r = conn.execute(
        "SELECT username,name,org,role,phone,title,status FROM users WHERE username=?",
        (ctx["username"],)).fetchone()
    conn.close()
    if not r:
        raise HTTPException(404, "用户不存在")
    return {**dict(r), "org_name": ctx.get("org_name", r["org"]), "org_short": ctx.get("org_short", "")}


@app.put("/api/auth/profile")
def auth_update_profile(body: SelfProfileIn, request: Request):
    """本人改电话（个人信息弹窗）。仅限本人，不涉及机构/角色（那些属管理操作）。"""
    ctx = current_ctx(request)
    if not ctx:
        raise HTTPException(401, "未登录或会话已过期")
    conn = db.get_conn()
    if body.phone is not None:
        conn.execute("UPDATE users SET phone=? WHERE username=?", ((body.phone or "").strip(), ctx["username"]))
        conn.commit()
        db.audit(conn, "", ctx["username"], "修改个人资料", "电话")
    conn.close()
    return {"ok": True}


@app.post("/api/auth/change-password")
def auth_change_password(body: ChangePwdIn, request: Request):
    """本人自助改密：须验当前密码，新密码≥6 位。区别于管理员重置（reset-pwd 需 sys-acct 权限）。"""
    ctx = current_ctx(request)
    if not ctx:
        raise HTTPException(401, "未登录或会话已过期")
    if not body.new_password or len(body.new_password) < 6:
        raise HTTPException(400, "新密码至少 6 位")
    conn = db.get_conn()
    r = conn.execute("SELECT pwd_salt,pwd_hash FROM users WHERE username=?", (ctx["username"],)).fetchone()
    if not r or not auth.verify_password(body.old_password, r["pwd_salt"], r["pwd_hash"]):
        conn.close()
        raise HTTPException(400, "当前密码不正确")
    h, s = auth.hash_password(body.new_password)
    conn.execute("UPDATE users SET pwd_hash=?,pwd_salt=? WHERE username=?", (h, s, ctx["username"]))
    conn.commit()
    db.audit(conn, "", ctx["username"], "修改密码", "本人自助")
    conn.close()
    return {"ok": True}


@app.get("/api/orgs")
def list_orgs():
    """组织架构树：按 parent_id 组装成嵌套结构（供账号归属下拉）。"""
    conn = db.get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT id,name,parent_id,type,code,sort FROM orgs ORDER BY sort,id")]
    conn.close()
    by_id = {o["id"]: {**o, "children": []} for o in rows}
    roots = []
    for o in by_id.values():
        p = o["parent_id"]
        (by_id[p]["children"] if p in by_id else roots).append(o)
    return roots


@app.get("/api/org-directory")
def org_directory():
    """机构名录（组织机构管理列表）：机构名称/职责/联系电话/办公地址。
    含从政府门户爬取的机构（source='crawl'），职责为概况页全文（列表展示摘要，详情看全文）。"""
    conn = db.get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT id,name,source_name,name_customized,short,type,phone,address,duty,gaikuang_url,source,sort,"
        "document_name,contact_department,review_org,litigation_court "
        "FROM orgs WHERE source='crawl' ORDER BY sort,id")]
    conn.close()
    return rows


class OrgNameIn(BaseModel):
    name: str


@app.put(
    "/api/org-directory/{org_id}/name",
    dependencies=[Depends(require_perm("sys-org", "办理"))],
)
def update_org_name(org_id: int, body: OrgNameIn, request: Request):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "机构名称不能为空")
    if len(name) > 100:
        raise HTTPException(400, "机构名称不能超过100字")
    conn = db.get_conn()
    row = conn.execute(
        "SELECT id,name,source_name,source FROM orgs WHERE id=?", (org_id,)
    ).fetchone()
    if not row or row["source"] != "crawl":
        conn.close()
        raise HTTPException(404, "机构不存在")
    duplicate = conn.execute(
        "SELECT 1 FROM orgs WHERE id!=? AND TRIM(COALESCE(name,''))=? LIMIT 1",
        (org_id, name),
    ).fetchone()
    if duplicate:
        conn.close()
        raise HTTPException(409, "机构名称已存在")
    conn.execute(
        "UPDATE orgs SET name=?,name_customized=1 WHERE id=?", (name, org_id)
    )
    conn.execute("UPDATE users SET org=? WHERE org_id=?", (name, org_id))
    conn.commit()
    db.audit(conn, "", _operator(request), "修改机构名称", f"{row['name']} -> {name}")
    conn.close()
    return {
        "ok": True,
        "id": org_id,
        "name": name,
        "source_name": row["source_name"] or row["name"] or "",
        "name_customized": True,
    }


class OrgDocumentProfileIn(BaseModel):
    document_name: str = ""
    contact_department: str = ""
    review_org: str = ""
    litigation_court: str = ""


@app.put(
    "/api/org-directory/{org_id}/document-profile",
    dependencies=[Depends(require_perm("sys-org", "办理"))],
)
def update_org_document_profile(org_id: int, body: OrgDocumentProfileIn, request: Request):
    values = {
        "document_name": body.document_name.strip(),
        "contact_department": body.contact_department.strip(),
        "review_org": body.review_org.strip(),
        "litigation_court": body.litigation_court.strip(),
    }
    if any(len(value) > 120 for value in values.values()):
        raise HTTPException(400, "机构文书配置字段不能超过120字")
    conn = db.get_conn()
    row = conn.execute("SELECT id,name FROM orgs WHERE id=?", (org_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "机构不存在")
    conn.execute(
        "UPDATE orgs SET document_name=?,contact_department=?,review_org=?,litigation_court=? "
        "WHERE id=?",
        (*values.values(), org_id),
    )
    conn.commit()
    db.audit(conn, "", _operator(request), "修改机构文书配置", row["name"] or str(org_id))
    conn.close()
    return {"ok": True, **values}


@app.post("/api/org-directory/sync", dependencies=[Depends(require_perm("sys-org", "办理"))])
def org_directory_sync():
    """手动触发机构名录同步（爬取政府门户 + 入库）。较慢（约1分钟），前端应 loading。"""
    from . import org_sync
    return org_sync.run_sync()


@app.get("/api/org-directory/sync-status")
def org_directory_sync_status():
    """同步状态：是否进行中 / 上次时间 / 成败 / 机构数。"""
    from . import org_sync
    return org_sync.sync_status()


# ---------------- 风险扫描（按「风险规则配置」表实时驱动，可后台增改停） ----------------
@app.get("/api/risks", dependencies=[Depends(require_perm("risk", "查看"))])
def risks(request: Request):
    ctx = current_ctx(request)
    conn = db.get_conn()
    where, params = _apply_scope("status!='已办结'", [], ctx)
    rows = [db.row_to_case(r) for r in conn.execute(
        f"SELECT * FROM cases WHERE {where}", params).fetchall()]
    scanned_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    rules = [dict(r) for r in conn.execute(
        "SELECT * FROM risk_rules WHERE enabled=1 ORDER BY sort,id").fetchall()]
    conn.close()
    # 关键词命中型规则按命中字段分组；计算型规则（时限等）逻辑内置、按其启用与否触发
    content_rules = [r for r in rules if not r["computed"] and r["scope_field"] == "content"]
    appl_rules = [r for r in rules if not r["computed"] and r["scope_field"] == "applicant"]
    time_on = any(r["computed"] and "时限" in (r["name"] or "") for r in rules)

    def _kws(r):
        return [k.strip() for k in (r["keywords"] or "").split(",") if k.strip()]

    items = []
    for c in rows:
        # 正文关键词（每案最多报一条，保留原语义）
        for r in content_rules:
            if any(k in (c["content"] or "") for k in _kws(r)):
                items.append(dict(id=c["id"], applicant=c["applicant"], cat=r["rtype"],
                                  level=r["level"], rule=r["trigger_desc"], suggest=r["action"]))
                break
        # 申请人关键词
        for r in appl_rules:
            if any(k in (c["applicant"] or "") for k in _kws(r)):
                items.append(dict(id=c["id"], applicant=c["applicant"], cat=r["rtype"],
                                  level=r["level"], rule=r["trigger_desc"], suggest=r["action"]))
                break
        # 计算型：答复时限（受「答复时限预警」规则启用控制）
        dl = c.get("due_left")
        if time_on and dl is not None and dl < 0:
            items.append(dict(id=c["id"], applicant=c["applicant"], cat="法律", level="高",
                              rule="距法定到期已超期，仍未答复", suggest="立即办理并答复，防止构成行政不作为、被复议诉讼"))
        elif time_on and dl is not None and 0 <= dl <= 3:
            items.append(dict(id=c["id"], applicant=c["applicant"], cat="法律", level="中",
                              rule="距法定到期 ≤3 个工作日", suggest="优先办理并置顶待办，避免超期"))
        if c.get("doc") == "补正通知":
            items.append(dict(id=c["id"], applicant=c["applicant"], cat="法律", level="中",
                              rule="已发《补正通知》，补正期限临近，未见补正材料", suggest="跟进补正进度，逾期未补按放弃处理并留痕"))
    order = {"高": 0, "中": 1, "低": 2}
    items.sort(key=lambda x: order.get(x["level"], 3))
    return {"items": items,
            "high": sum(1 for i in items if i["level"] == "高"),
            "mid": sum(1 for i in items if i["level"] == "中"),
            "scanned": scanned_docs + len(rows)}


# ---------------- 文书风险识别（spec §18.9）：对已起草文书正文做要素体检 ----------------
class DocScanItem(BaseModel):
    name: str = ""          # 文书名/文件名，仅用于回显
    doc_type: str = ""      # 文书类型（可选，预留按类型调整规则）
    text: str               # 文书正文


class DocScanIn(BaseModel):
    docs: list[DocScanItem]


@app.post("/api/documents/scan", dependencies=[Depends(require_perm("doc-risk", "查看"))])
def documents_scan(body: DocScanIn):
    """批量文书体检：对每份已起草文书正文做『救济告知/法条引用/落款/保密/风险规则』要素检查。
    与 /api/risks（扫案件）并列、互不干扰；只做机检提示，法律定性仍由经办人复核担责。"""
    conn = db.get_conn()
    rules = [dict(r) for r in conn.execute(
        "SELECT * FROM risk_rules WHERE enabled=1 AND computed=0 AND scope_field='content' "
        "ORDER BY sort,id").fetchall()]
    conn.close()
    reports = []
    for d in body.docs:
        rep = docscan.summarize(d.text, d.doc_type, rules)
        reports.append({"name": d.name, "doc_type": d.doc_type, **rep})
    return {"reports": reports,
            "scanned": len(reports),
            "high": sum(r["high"] for r in reports),
            "mid": sum(r["mid"] for r in reports),
            "low": sum(r["low"] for r in reports)}


# ==================== 系统管理：设置 / 模型 / 角色 / 风险规则 / 文号 ====================

# ---------------- 研判确认配置（settings 键值） ----------------
_BOOL_KEYS = ("manual_review",)


@app.get("/api/settings", dependencies=[Depends(require_perm("sys-flow", "查看"))])
def get_settings():
    conn = db.get_conn()
    rows = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM settings")}
    conn.close()
    return {k: (rows.get(k, "1") == "1") for k in _BOOL_KEYS}


@app.post("/api/settings", dependencies=[Depends(require_perm("sys-flow", "办理"))])
def save_settings(body: dict, request: Request):
    conn = db.get_conn()
    for k in _BOOL_KEYS:
        if k in body:
            v = "1" if (body[k] in (True, 1, "1", "true")) else "0"
            conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    conn.commit()
    db.audit(conn, "", _actor(request), "研判确认配置", str({k: body[k] for k in _BOOL_KEYS if k in body}))
    conn.close()
    return get_settings()


# ---------------- 模型管理 ----------------
_MODEL_FIELDS = ("name", "base", "use", "deploy", "addr", "model_id",
                 "api_key", "temperature", "timeout")


def _model_public(r: dict) -> dict:
    d = dict(r)
    d["enabled"] = bool(d.get("enabled"))
    d["has_key"] = bool((d.get("api_key") or "").strip())
    d.pop("api_key", None)   # 密钥不回传
    d.pop("max_tokens", None)  # 遗留字段不再参与模型调用或配置
    return d


@app.get("/api/models", dependencies=[Depends(require_perm("sys-model", "查看"))])
def list_models():
    conn = db.get_conn()
    rows = [_model_public(dict(r)) for r in conn.execute("SELECT * FROM models ORDER BY sort,id")]
    conn.close()
    return rows


@app.post("/api/models", dependencies=[Depends(require_perm("sys-model", "办理"))])
def create_model(body: dict, request: Request):
    conn = db.get_conn()
    vals = [body.get(f, "") for f in _MODEL_FIELDS]
    sort = conn.execute("SELECT COALESCE(MAX(sort),-1)+1 FROM models").fetchone()[0]
    cur = conn.execute(
        f"INSERT INTO models({','.join(_MODEL_FIELDS)},enabled,sort) "
        f"VALUES({','.join(['?']*len(_MODEL_FIELDS))},0,?)", (*vals, sort))
    conn.commit()
    db.audit(conn, "", _actor(request), "新增模型对接", body.get("name", ""))
    conn.close()
    return {"ok": True, "id": cur.lastrowid}


@app.put("/api/models/{mid}", dependencies=[Depends(require_perm("sys-model", "办理"))])
def update_model(mid: int, body: dict, request: Request):
    conn = db.get_conn()
    if not conn.execute("SELECT 1 FROM models WHERE id=?", (mid,)).fetchone():
        conn.close()
        raise HTTPException(404, "模型不存在")
    sets, args = [], []
    for f in _MODEL_FIELDS:
        if f in body:
            # 密钥留空表示不修改
            if f == "api_key" and not str(body[f]).strip():
                continue
            sets.append(f"{f}=?")
            args.append(body[f])
    if sets:
        conn.execute(f"UPDATE models SET {','.join(sets)} WHERE id=?", (*args, mid))
        conn.commit()
    db.audit(conn, "", _actor(request), "编辑模型配置", body.get("name", str(mid)))
    conn.close()
    return {"ok": True}


@app.post("/api/models/{mid}/enable", dependencies=[Depends(require_perm("sys-model", "办理"))])
def enable_model(mid: int, request: Request):
    conn = db.get_conn()
    r = conn.execute("SELECT name FROM models WHERE id=?", (mid,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "模型不存在")
    conn.execute("UPDATE models SET enabled=0")          # 互斥：先全部禁用
    conn.execute("UPDATE models SET enabled=1 WHERE id=?", (mid,))
    conn.commit()
    db.audit(conn, "", _actor(request), "启用模型", r["name"])
    conn.close()
    return {"ok": True}


@app.post("/api/models/{mid}/test", dependencies=[Depends(require_perm("sys-model", "办理"))])
def test_model(mid: int):
    """真实探测模型接口连通性（内网私有化地址通常不可达，返回结构化结果供前端提示）。"""
    import time
    import httpx
    conn = db.get_conn()
    r = conn.execute("SELECT name,addr,api_key FROM models WHERE id=?", (mid,)).fetchone()
    conn.close()
    if not r:
        raise HTTPException(404, "模型不存在")
    addr = (r["addr"] or "").strip().rstrip("/")
    if not addr:
        return {"ok": False, "msg": "未配置接口地址"}
    url = addr + "/models" if addr.endswith("/v1") else addr
    headers = {"Authorization": f"Bearer {r['api_key']}"} if (r["api_key"] or "").strip() else {}
    t0 = time.time()
    try:
        resp = httpx.get(url, headers=headers, timeout=3.0)
        ms = int((time.time() - t0) * 1000)
        ok = resp.status_code < 500
        return {"ok": ok, "latency_ms": ms,
                "msg": f"连接正常 · HTTP {resp.status_code} · {ms} ms" if ok
                       else f"服务异常 · HTTP {resp.status_code}"}
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        return {"ok": False, "latency_ms": ms, "msg": f"连接失败：{type(e).__name__}（{ms} ms，请检查内网地址/密钥）"}


# ---------------- 角色权限 ----------------
@app.get("/api/roles", dependencies=[Depends(require_perm("sys-role", "查看"))])
def list_roles():
    conn = db.get_conn()
    counts = {r["role"]: r["n"] for r in conn.execute(
        "SELECT role, COUNT(*) n FROM users GROUP BY role")}
    rows = []
    for r in conn.execute("SELECT * FROM roles ORDER BY sort,id"):
        d = dict(r)
        d["perms"] = json.loads(d["perms"]) if d.get("perms") else {}
        d["reserved"] = bool(d.get("reserved"))
        d["userCount"] = counts.get(d["name"], 0)
        rows.append(d)
    conn.close()
    return rows


@app.post("/api/roles", dependencies=[Depends(require_perm("sys-role", "办理"))])
def create_role(body: dict, request: Request):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "角色名称不能为空")
    conn = db.get_conn()
    if conn.execute("SELECT 1 FROM roles WHERE name=?", (name,)).fetchone():
        conn.close()
        raise HTTPException(409, "角色名称已存在")
    sort = conn.execute("SELECT COALESCE(MAX(sort),-1)+1 FROM roles").fetchone()[0]
    perms = json.dumps(body.get("perms") or {}, ensure_ascii=False)
    cur = conn.execute(
        "INSERT INTO roles(name,descr,scope,perms,reserved,sort) VALUES(?,?,?,?,0,?)",
        (name, body.get("descr", ""), body.get("scope", "本科室"), perms, sort))
    conn.commit()
    db.audit(conn, "", _actor(request), "新增角色", name)
    conn.close()
    return {"ok": True, "id": cur.lastrowid}


@app.put("/api/roles/{rid}", dependencies=[Depends(require_perm("sys-role", "办理"))])
def update_role(rid: int, body: dict, request: Request):
    conn = db.get_conn()
    r = conn.execute("SELECT reserved,name FROM roles WHERE id=?", (rid,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "角色不存在")
    sets, args = [], []
    for f in ("name", "descr", "scope"):
        if f in body:
            sets.append(f"{f}=?")
            args.append(body[f])
    if "perms" in body:
        sets.append("perms=?")
        args.append(json.dumps(body["perms"], ensure_ascii=False))
    if sets:
        conn.execute(f"UPDATE roles SET {','.join(sets)} WHERE id=?", (*args, rid))
        conn.commit()
    db.audit(conn, "", _actor(request), "编辑角色权限", r["name"])
    conn.close()
    return {"ok": True}


@app.delete("/api/roles/{rid}", dependencies=[Depends(require_perm("sys-role", "办理"))])
def delete_role(rid: int, request: Request):
    """删除角色。管理员角色不可删；至少保留一个角色。"""
    conn = db.get_conn()
    r = conn.execute("SELECT name FROM roles WHERE id=?", (rid,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "角色不存在")
    name = r["name"]
    if "管理员" in name:
        conn.close()
        raise HTTPException(400, "管理员角色不可删除")
    total = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
    if total <= 1:
        conn.close()
        raise HTTPException(400, "至少保留一个角色")
    conn.execute("DELETE FROM roles WHERE id=?", (rid,))
    conn.commit()
    db.audit(conn, "", _actor(request), "删除角色", name)
    conn.close()
    return {"ok": True}


# ---------------- 风险规则配置 ----------------
_RULE_FIELDS = ("name", "rtype", "trigger_desc", "keywords", "scope_field", "level", "action", "computed")


def _rule_public(r: dict) -> dict:
    d = dict(r)
    d["computed"] = bool(d.get("computed"))
    d["enabled"] = bool(d.get("enabled"))
    return d


@app.get("/api/risk-rules", dependencies=[Depends(require_perm("sys-risk", "查看"))])
def list_risk_rules():
    conn = db.get_conn()
    rows = [_rule_public(dict(r)) for r in conn.execute("SELECT * FROM risk_rules ORDER BY sort,id")]
    conn.close()
    return rows


@app.post("/api/risk-rules", dependencies=[Depends(require_perm("sys-risk", "办理"))])
def create_risk_rule(body: dict, request: Request):
    conn = db.get_conn()
    vals = [body.get(f, "") for f in _RULE_FIELDS]
    sort = conn.execute("SELECT COALESCE(MAX(sort),-1)+1 FROM risk_rules").fetchone()[0]
    cur = conn.execute(
        f"INSERT INTO risk_rules({','.join(_RULE_FIELDS)},enabled,sort) "
        f"VALUES({','.join(['?']*len(_RULE_FIELDS))},1,?)", (*vals, sort))
    conn.commit()
    db.audit(conn, "", _actor(request), "新增风险规则", body.get("name", ""))
    conn.close()
    return {"ok": True, "id": cur.lastrowid}


@app.put("/api/risk-rules/{rid}", dependencies=[Depends(require_perm("sys-risk", "办理"))])
def update_risk_rule(rid: int, body: dict, request: Request):
    conn = db.get_conn()
    if not conn.execute("SELECT 1 FROM risk_rules WHERE id=?", (rid,)).fetchone():
        conn.close()
        raise HTTPException(404, "规则不存在")
    sets, args = [], []
    for f in _RULE_FIELDS:
        if f in body:
            sets.append(f"{f}=?")
            args.append(body[f])
    if sets:
        conn.execute(f"UPDATE risk_rules SET {','.join(sets)} WHERE id=?", (*args, rid))
        conn.commit()
    db.audit(conn, "", _actor(request), "编辑风险规则", body.get("name", str(rid)))
    conn.close()
    return {"ok": True}


@app.post("/api/risk-rules/{rid}/toggle", dependencies=[Depends(require_perm("sys-risk", "办理"))])
def toggle_risk_rule(rid: int, request: Request):
    conn = db.get_conn()
    r = conn.execute("SELECT name,enabled FROM risk_rules WHERE id=?", (rid,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "规则不存在")
    new = 0 if r["enabled"] else 1
    conn.execute("UPDATE risk_rules SET enabled=? WHERE id=?", (new, rid))
    conn.commit()
    db.audit(conn, "", _actor(request), "启停风险规则", f"{r['name']}→{'启用' if new else '停用'}")
    conn.close()
    return {"ok": True, "enabled": bool(new)}


# ---------------- 文号管理 ----------------
def _wenhao_org_values(conn, body: dict) -> tuple[int | None, str, str]:
    raw_org_id = body.get("org_id")
    if raw_org_id not in (None, ""):
        try:
            org_id = int(raw_org_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "机构 ID 无效")
        row = conn.execute(
            "SELECT id,name,short FROM orgs WHERE id=?", (org_id,)
        ).fetchone()
        if not row:
            raise HTTPException(400, "所选机构不存在，请重新选择")
        return row["id"], (row["name"] or "").strip(), (row["short"] or "").strip()
    return (
        None,
        (body.get("org") or "").strip(),
        (body.get("alias") or "").strip(),
    )


@app.get("/api/wenhao", dependencies=[Depends(require_perm("sys-wenhao", "查看"))])
def list_wenhao(q: str = ""):
    conn = db.get_conn()
    rows = [
        dict(r)
        for r in conn.execute(
            """SELECT w.id,w.no,w.org_id,
                      COALESCE(NULLIF(o.name,''),w.org) AS org,
                      COALESCE(NULLIF(o.short,''),w.alias) AS alias
               FROM wenhao w LEFT JOIN orgs o ON o.id=w.org_id ORDER BY w.id"""
        )
    ]
    conn.close()
    q = (q or "").strip()
    if q:
        rows = [w for w in rows if q in (w["no"] or "") or q in (w["org"] or "") or q in (w["alias"] or "")]
    return rows


@app.post("/api/wenhao", dependencies=[Depends(require_perm("sys-wenhao", "办理"))])
def create_wenhao(body: dict, request: Request):
    no = (body.get("no") or "").strip()
    if not no:
        raise HTTPException(400, "文号不能为空")
    conn = db.get_conn()
    org_id, org, alias = _wenhao_org_values(conn, body)
    # 一个机构只允许一个文号
    if org_id is not None or org:
        dup = conn.execute(
            "SELECT id FROM wenhao WHERE (? IS NOT NULL AND org_id=?) OR org=?",
            (org_id, org_id, org),
        ).fetchone()
        if dup:
            conn.close()
            raise HTTPException(409, f"该机构已存在文号（id={dup['id']}）")
    cur = conn.execute(
        "INSERT INTO wenhao(no,org_id,org,alias) VALUES(?,?,?,?)",
        (no, org_id, org, alias),
    )
    conn.commit()
    db.audit(conn, "", _actor(request), "新增文号", no)
    conn.close()
    return {"ok": True, "id": cur.lastrowid}


@app.put("/api/wenhao/{wid}", dependencies=[Depends(require_perm("sys-wenhao", "办理"))])
def update_wenhao(wid: int, body: dict, request: Request):
    conn = db.get_conn()
    current = conn.execute("SELECT * FROM wenhao WHERE id=?", (wid,)).fetchone()
    if not current:
        conn.close()
        raise HTTPException(404, "文号不存在")
    values = dict(current)
    if "org_id" in body or "org" in body or "alias" in body:
        org_id, org, alias = _wenhao_org_values(conn, body)
        values.update(org_id=org_id, org=org, alias=alias)
    if "no" in body:
        values["no"] = (body.get("no") or "").strip()
        if not values["no"]:
            conn.close()
            raise HTTPException(400, "文号不能为空")
    conn.execute(
        "UPDATE wenhao SET no=?,org_id=?,org=?,alias=? WHERE id=?",
        (values["no"], values["org_id"], values["org"], values["alias"], wid),
    )
    conn.commit()
    db.audit(conn, "", _actor(request), "编辑文号", body.get("no", str(wid)))
    conn.close()
    return {"ok": True}


@app.delete("/api/wenhao/{wid}", dependencies=[Depends(require_perm("sys-wenhao", "办理"))])
def delete_wenhao(wid: int, request: Request):
    conn = db.get_conn()
    r = conn.execute("SELECT no FROM wenhao WHERE id=?", (wid,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "文号不存在")
    conn.execute("DELETE FROM wenhao WHERE id=?", (wid,))
    conn.commit()
    db.audit(conn, "", _actor(request), "删除文号", r["no"])
    conn.close()
    return {"ok": True}


# ---------------- 智能收件建件 ----------------
class CreateCaseIn(BaseModel):
    applicant: str
    content: str
    idcard: str = ""
    phone: str = ""
    purpose: str = ""
    application_statement: str | None = None
    supplemental_purpose: str | None = None
    reply_way: str = "电子邮件"
    get_way: str = "电子数据"
    applicant_type: str = "个人"
    channel: str = "网上申请"
    keywords: list[str] = []
    work_unit: str = ""
    id_type: str = ""
    email: str = ""
    postcode: str = ""
    address: str = ""
    apply_date: str = ""
    biz_type: str = ""          # 受理业务类型（AI研判+人工确认）
    biz_type_pending: int = 0   # 1=登记员经验不足未准确判定，待经办人复判
    biz_type_confidence: int = 0  # 前端 AI 判类把握度（登记员点过判类时带上；后端据此定 pending）
    recv_date: str = ""         # 收件时间（登记员人工录入，必填）
    due_date: str = ""          # 截止时间（登记员人工录入，必填）
    orig_file: str = ""         # 上传申请原件引用（intake_ocr 返回的 orig_ref），供查看原件返回真件
    items: list[dict] = []      # 申请明细拆分（§18.2）：[{text,keywords[]}]；>1 条即落复合件，空则后端按 content 兜底拆
    case_context: dict = {}     # 无完整结构时，承接已证据回绑的案件上下文
    structure: dict | None = None  # v2 脱敏安全结构提议；后端重验后生成稳定 UUID
    structure_run_id: str = ""    # 收件提议运行 ID，建件后绑定审计链


class SplitIn(BaseModel):
    content: str = ""
    purpose: str = ""     # 兼容旧客户端；本地结构兜底不再据此推断项目语义


@app.post("/api/intake/split", dependencies=[Depends(require_perm("intake", "查看"))])
def intake_split(body: SplitIn):
    """按显式边界重拆申请事项，不推断项目或改写申请人原文。"""
    items = ingest.split_items(body.content or "", fast=True)
    return {"items": items, "legacy_adapter": True}


def _submission_structure(value: dict | None) -> dict | None:
    """Remove draft-only evidence metadata before strict structure validation."""
    if not isinstance(value, dict):
        return value
    prepared = json.loads(json.dumps(value, ensure_ascii=False))
    context = prepared.get("case_context")
    if isinstance(context, dict):
        for entity in context.get("entities") or []:
            if isinstance(entity, dict):
                entity.pop("evidence_refs", None)
    return prepared


def _validated_item_context_refs(
    items: list[dict], case_context_value: dict | None
) -> list[list[str]]:
    """Validate model-produced references when no full request structure is available."""
    entities = (
        case_context_value.get("entities") or []
        if isinstance(case_context_value, dict)
        else []
    )
    entity_ids = {
        str(entity.get("context_id") or "").strip()
        for entity in entities
        if isinstance(entity, dict) and str(entity.get("context_id") or "").strip()
    }
    output = []
    for index, item in enumerate(items, 1):
        raw_refs = item.get("context_refs") or []
        if not isinstance(raw_refs, list):
            raise ValueError(f"第 {index} 条申请事项的上下文引用必须是数组")
        refs = list(dict.fromkeys(
            str(value).strip() for value in raw_refs if str(value).strip()
        ))
        unknown = [value for value in refs if value not in entity_ids]
        if unknown:
            raise ValueError(
                f"第 {index} 条申请事项引用了不存在的案件上下文："
                + "、".join(unknown)
            )
        output.append(refs)
    return output


@app.post("/api/cases", dependencies=[Depends(require_perm("intake", "办理"))])
def create_case(body: CreateCaseIn, request: Request):
    ctx = current_ctx(request)                       # 登记人会话上下文
    op = (ctx.get("name") or ctx.get("username")) if ctx else "系统"
    org_id = ctx.get("org_id") if ctx else None      # 受理机构=登记人机构（去硬编码，非写死机构id）
    conn = db.get_conn()
    submitted_structure = _submission_structure(body.structure)
    prepared_structure = None
    if submitted_structure is not None:
        try:
            prepared_structure = request_items.normalize_structure(
                intake_structure.to_request_groups(submitted_structure)
            )
        except (ValueError, TypeError) as exc:
            conn.close()
            raise HTTPException(400, f"申请结构无效：{exc}") from exc
    # 收件/截止时间：登记员人工录入（精确到时分秒，YYYY-MM-DD HH:MM:SS，也兼容仅日期）。
    # 原样保留其字符串（含时分秒）入库；due_left 按日期部分算剩余自然日。缺失才回退默认。
    _now = datetime.now()
    _today = _now.date()

    def _parse_dt(s):
        s = (s or "").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        return None

    _rdt = _parse_dt(body.recv_date)
    _ddt = _parse_dt(body.due_date)
    if _rdt is None:
        conn.close()
        raise HTTPException(400, "收件时间格式无效，请使用 YYYY-MM-DD HH:MM:SS")
    if _ddt is None:
        conn.close()
        raise HTTPException(400, "截止时间格式无效，请使用 YYYY-MM-DD HH:MM:SS")
    recv_str = body.recv_date.strip()
    recv_date_only = _rdt.date()
    # 法定答复时限：自收件次日起 20 个工作日（《条例》第33条），剔周末+法定节假日。
    _limit = workday.add_workdays(recv_date_only, 20)   # 法定截止上限
    if _ddt < _rdt:
        conn.close()
        raise HTTPException(400, "截止时间不得早于收件时间")
    if _ddt.date() > _limit:
        conn.close()
        raise HTTPException(400, f"截止时间不得晚于法定期限 {_limit.isoformat()}")
    due_str, due_date_only = body.due_date.strip(), _ddt.date()
    due_left = workday.workdays_between(_today, due_date_only)         # 剩余工作日（负=已超期）
    # 申请明细由统一收件模型产生；缺失时仅保留整段原文，不在建件阶段推断语义边界。
    detail = intake_structure.legacy_items(submitted_structure) if submitted_structure else []
    if not detail:
        detail = [it for it in (body.items or [])
              if str((it or {}).get("text", "") or (it or {}).get("text_resolved", "")).strip()]
    if not detail:
        original_content = str(body.content or "").strip()
        detail = ([{
            "text": original_content,
            "text_resolved": original_content,
            "keywords": list(body.keywords or []),
        }] if original_content else [])
    try:
        fallback_context_refs = (
            _validated_item_context_refs(detail, body.case_context)
            if prepared_structure is None else []
        )
    except ValueError as exc:
        conn.close()
        raise HTTPException(400, f"申请结构无效：{exc}") from exc
    composite = 1 if len(detail) > 1 else 0
    content = body.content or "；".join(str(it.get("text", "")).strip() for it in detail)
    # 判类由同一次收件模型调用产生；缺失或低置信度时明确留待人工判定。
    # 建件阶段不再用关键词规则冒充语义识别结果，也不会产生额外模型调用。
    INTAKE_CONF_MIN = 70
    biz_type = (body.biz_type or "").strip()
    biz_conf = int(body.biz_type_confidence or 0)
    biz_pending = 0 if (biz_type and biz_conf >= INTAKE_CONF_MIN) else 1
    context_json = json.dumps(
        body.case_context or (submitted_structure or {}).get("case_context") or {},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # 受理编号与对外答复文号分离。写锁覆盖“取全局最大流水+建件”，避免并发登记取到相同流水。
    conn.execute("BEGIN IMMEDIATE")
    cid = _next_case_id(conn, _rdt)
    conn.execute(
        """INSERT INTO cases(id,applicant,applicant_type,idcard,phone,purpose,application_statement,
           supplemental_purpose,context_json,reply_way,get_way,
           channel,handler,recv_date,due_date,due_left,status,doc,open_type,ai_state,ai_done,attach,content,keywords,
           work_unit,id_type,email,postcode,address,apply_date,biz_type,biz_type_pending,org_id,composite,orig_file)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            cid, body.applicant, body.applicant_type, body.idcard, body.phone,
            body.purpose,
            body.application_statement if body.application_statement is not None else content,
            body.supplemental_purpose if body.supplemental_purpose is not None else body.purpose,
            context_json, body.reply_way, body.get_way, body.channel,
            "", recv_str, due_str, due_left, "待认领", "", "", "", 0, "[]",
            content, json.dumps(body.keywords, ensure_ascii=False), body.work_unit,
            body.id_type, body.email, body.postcode, body.address, body.apply_date,
            biz_type, biz_pending, org_id, composite, body.orig_file,
        ),
    )
    if body.orig_file:
        conn.execute(
            """UPDATE case_documents SET case_id=?
               WHERE case_id IS NULL AND file_ref=?""",
            (cid, body.orig_file),
        )
    if body.structure_run_id:
        linked = conn.execute(
            """UPDATE structure_runs SET case_id=?
               WHERE id=? AND case_id IS NULL""",
            (cid, body.structure_run_id),
        ).rowcount
        if linked != 1:
            conn.rollback()
            conn.close()
            raise HTTPException(400, "结构提议运行不存在或已绑定其他案件")
    # 单项和多项都落诉求明细，统一进入逐项研判办理台；composite 只保留事项数量语义。
    for idx, it in enumerate(detail, 1):
        kws = it.get("keywords") or []
        if not isinstance(kws, list):
            kws = []
        _text = str(it.get("text", "") or it.get("text_resolved", "")).strip()
        _resolved = str(it.get("text_resolved", "")).strip()
        conn.execute(
            "INSERT INTO case_items(case_id,no,text,keywords,text_resolved) VALUES(?,?,?,?,?)",
            (cid, idx, _text,
             json.dumps([str(k).strip() for k in kws if str(k).strip()], ensure_ascii=False),
             _resolved if _resolved != _text else None))
    conn.commit()
    request_items.backfill(conn, cid)
    if prepared_structure is not None:
        request_items.save_structure(conn, cid, 1, prepared_structure, _actor(request))
    elif any(fallback_context_refs):
        stored_items = conn.execute(
            """SELECT ri.id
                 FROM request_items ri
                 JOIN request_groups rg
                   ON rg.id=ri.group_id AND rg.case_id=ri.case_id
                WHERE ri.case_id=? AND ri.is_current=1 AND rg.is_current=1
                ORDER BY rg.source_order,ri.item_order""",
            (cid,),
        ).fetchall()
        if len(stored_items) != len(fallback_context_refs):
            conn.close()
            raise HTTPException(500, "申请事项上下文引用落库失败：事项数量不一致")
        for row, refs in zip(stored_items, fallback_context_refs):
            conn.execute(
                "UPDATE request_items SET context_refs_json=? WHERE id=?",
                (json.dumps(refs, ensure_ascii=False), row["id"]),
            )
        conn.commit()
    _biz = biz_type or "未判定"
    _mark = "（把握不足·待经办人复判）" if biz_pending else "（AI判定已采纳）"
    _cmp = f"，拆为复合件 {len(detail)} 项" if composite else ""
    db.audit(conn, cid, op, "智能收件登记",
             f"OCR识别+人工校对+AI判类={_biz}{_mark}{_cmp}，归入经办池")
    conn.close()
    # 收件完成后立即排入办件级 AI 研判；快速返回，不阻塞登记请求。
    if case_analysis.autostart_enabled():
        try:
            case_analysis.start(
                cid,
                "系统自动",
                material_owner=access.shared_material_owner(current_ctx(request)),
            )
        except Exception as exc:
            print(f"[case-analysis] {cid} 自动启动失败: {exc}", flush=True)
    return {"ok": True, "id": cid, "composite": bool(composite), "items": len(detail)}


# ---------------- 过程性文书留痕（延期/补正/第三方/不予受理等，不办结） ----------------
class InterimIn(BaseModel):
    doc_type: str
    editor: str = ""
    body: str = ""


@app.post("/api/cases/{case_id}/interim-doc", dependencies=[Depends(require_perm("list.todo", "办理"))])
def interim_doc(case_id: str, body: InterimIn, request: Request):
    op = _operator(request)
    conn = db.get_conn()
    _require_case_scope(conn, case_id, request)
    conn.execute("UPDATE cases SET doc=?, updated_at=datetime('now','localtime') WHERE id=?",
                 (body.doc_type, case_id))
    conn.execute(
        "INSERT INTO documents(case_id,doc_type,title,body,status,editor) VALUES(?,?,?,?, '已发', ?)",
        (case_id, body.doc_type, body.doc_type, body.body, op))
    conn.commit()
    db.audit(conn, case_id, op, "出具" + body.doc_type, "过程性文书已定稿留痕（不办结）")
    conn.close()
    return {"ok": True}


# ---------------- 知识库 ----------------
@app.get("/api/kb", dependencies=[Depends(require_perm("kb-share", "查看"))])
def kb(request: Request, kind: str = ""):
    conn = db.get_conn()
    scope_sql, scope_params = access.shared_material_scope_sql(
        current_ctx(request), "k"
    )
    if kind == "share":
        scope_clause = f" AND {scope_sql}" if scope_sql else ""
        rows = conn.execute(
            """SELECT k.*,p.name AS project_name FROM kb_items k
               LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
               WHERE k.kind='share'""" + scope_clause
            + " ORDER BY COALESCE(k.uploaded_at,k.crawled_at,k.published_at) DESC,k.id DESC",
            scope_params,
        ).fetchall()
        result = [_shared_material_json(row) for row in rows]
        conn.close()
        return result
    if kind:
        rows = conn.execute(
            "SELECT * FROM kb_items WHERE kind=? "
            "ORDER BY COALESCE(uploaded_at,crawled_at,published_at) DESC,id DESC",
            (kind,),
        ).fetchall()
    else:
        mixed_scope_sql, mixed_scope_params = access.shared_material_scope_sql(
            current_ctx(request), "kb_items"
        )
        mixed_clause = (
            f" WHERE kind!='share' OR {mixed_scope_sql}" if mixed_scope_sql else ""
        )
        rows = conn.execute(
            "SELECT * FROM kb_items" + mixed_clause + " ORDER BY id DESC",
            mixed_scope_params,
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


class SharedMaterialProjectIn(BaseModel):
    name: str


class SharedMaterialUpdateIn(BaseModel):
    project_id: int | None = None
    tags: list[str] = Field(default_factory=list)


def _shared_project_name(value: str) -> str:
    name = (value or "").strip()
    if not name:
        raise HTTPException(400, "请输入项目名称")
    if len(name) > 80:
        raise HTTPException(400, "项目名称不能超过80个字")
    if any(ch in name for ch in '\\/:*?"<>|') or any(ord(ch) < 32 for ch in name):
        raise HTTPException(400, '项目名称不能包含 \\ / : * ? " < > | 等字符')
    if name.startswith(".") or name.endswith("."):
        raise HTTPException(400, "项目名称不能以句点开头或结尾")
    return name


def _shared_project_json(row, username: str) -> dict:
    payload = dict(row)
    payload["material_count"] = int(payload.get("material_count") or 0)
    payload["editable"] = (payload.get("created_by") or "") == username
    return payload


def _refresh_shared_material_metadata_index(conn, kb_ids: list[int]) -> None:
    try:
        shared_materials.reindex_after_metadata_change(conn, kb_ids)
    except Exception as exc:
        print(f"[shared-materials] 检索元数据索引刷新失败: {exc}", flush=True)
        raise HTTPException(
            503,
            "资料信息已保存，但判研检索索引刷新失败，请重试保存",
        ) from exc


@app.get(
    "/api/kb/share-projects",
    dependencies=[Depends(require_perm("kb-share", "查看"))],
)
def list_shared_material_projects(request: Request):
    ctx = current_ctx(request) or {}
    username = str(ctx.get("username") or "").strip()
    owner = access.shared_material_owner(ctx)
    where = " WHERE p.created_by=?" if owner is not None else ""
    params = [owner] if owner is not None else []
    conn = db.get_conn()
    rows = conn.execute(
        """SELECT p.id,p.name,p.created_by,p.created_at,p.updated_at,
                  COUNT(k.id) AS material_count
           FROM shared_material_projects p
           LEFT JOIN kb_items k ON k.shared_project_id=p.id AND k.kind='share'"""
        + where
        + " GROUP BY p.id,p.name,p.created_by,p.created_at,p.updated_at "
          "ORDER BY p.updated_at DESC,p.id DESC",
        params,
    ).fetchall()
    conn.close()
    return [_shared_project_json(row, username) for row in rows]


@app.post(
    "/api/kb/share-projects",
    dependencies=[Depends(require_perm("kb-share", "办理"))],
)
def create_shared_material_project(body: SharedMaterialProjectIn, request: Request):
    name = _shared_project_name(body.name)
    username = str((current_ctx(request) or {}).get("username") or "").strip()
    if not username:
        raise HTTPException(401, "当前会话无法确定登录账号")
    conn = db.get_conn()
    if conn.execute(
        "SELECT 1 FROM shared_material_projects "
        "WHERE created_by=? AND LOWER(name)=LOWER(?)",
        (username, name),
    ).fetchone():
        conn.close()
        raise HTTPException(409, "项目名称已存在")
    try:
        project_id = conn.execute(
            "INSERT INTO shared_material_projects(name,created_by) VALUES(?,?)",
            (name, username),
        ).lastrowid
        conn.commit()
    except db.IntegrityError as exc:
        conn.rollback()
        conn.close()
        raise HTTPException(409, "项目名称已存在") from exc
    row = conn.execute(
        "SELECT *,0 AS material_count FROM shared_material_projects WHERE id=?",
        (project_id,),
    ).fetchone()
    conn.close()
    return _shared_project_json(row, username)


@app.put(
    "/api/kb/share-projects/{project_id}",
    dependencies=[Depends(require_perm("kb-share", "办理"))],
)
def update_shared_material_project(
    project_id: int, body: SharedMaterialProjectIn, request: Request
):
    name = _shared_project_name(body.name)
    username = str((current_ctx(request) or {}).get("username") or "").strip()
    conn = db.get_conn()
    project = conn.execute(
        "SELECT * FROM shared_material_projects WHERE id=? AND created_by=?",
        (project_id, username),
    ).fetchone()
    if not project:
        conn.close()
        raise HTTPException(404, "共享资料项目不存在")
    if conn.execute(
        "SELECT 1 FROM shared_material_projects "
        "WHERE created_by=? AND LOWER(name)=LOWER(?) AND id<>?",
        (username, name, project_id),
    ).fetchone():
        conn.close()
        raise HTTPException(409, "项目名称已存在")
    affected_ids = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM kb_items WHERE kind='share' AND shared_project_id=?",
            (project_id,),
        ).fetchall()
    ]
    try:
        conn.execute(
            "UPDATE shared_material_projects "
            "SET name=?,updated_at=datetime('now','localtime') WHERE id=?",
            (name, project_id),
        )
        conn.commit()
    except db.IntegrityError as exc:
        conn.rollback()
        conn.close()
        raise HTTPException(409, "项目名称已存在") from exc
    try:
        _refresh_shared_material_metadata_index(conn, affected_ids)
    except HTTPException:
        conn.close()
        raise
    row = conn.execute(
        """SELECT p.id,p.name,p.created_by,p.created_at,p.updated_at,
                  COUNT(k.id) AS material_count
           FROM shared_material_projects p
           LEFT JOIN kb_items k ON k.shared_project_id=p.id AND k.kind='share'
           WHERE p.id=?
           GROUP BY p.id,p.name,p.created_by,p.created_at,p.updated_at""",
        (project_id,),
    ).fetchone()
    conn.close()
    return _shared_project_json(row, username)


@app.delete(
    "/api/kb/share-projects/{project_id}",
    dependencies=[Depends(require_perm("kb-share", "办理"))],
)
def delete_shared_material_project(project_id: int, request: Request):
    username = str((current_ctx(request) or {}).get("username") or "").strip()
    conn = db.get_conn()
    project = conn.execute(
        "SELECT * FROM shared_material_projects WHERE id=? AND created_by=?",
        (project_id, username),
    ).fetchone()
    if not project:
        conn.close()
        raise HTTPException(404, "共享资料项目不存在")
    affected_ids = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM kb_items WHERE kind='share' AND shared_project_id=?",
            (project_id,),
        ).fetchall()
    ]
    moved = len(affected_ids)
    conn.execute(
        "UPDATE kb_items SET shared_project_id=NULL "
        "WHERE kind='share' AND shared_project_id=?",
        (project_id,),
    )
    conn.execute("DELETE FROM shared_material_projects WHERE id=?", (project_id,))
    conn.commit()
    try:
        _refresh_shared_material_metadata_index(conn, affected_ids)
    except HTTPException:
        conn.close()
        raise
    conn.close()
    return {"ok": True, "unassigned_materials": int(moved or 0)}


@app.patch(
    "/api/kb/{item_id}",
    dependencies=[Depends(require_perm("kb-share", "办理"))],
)
def update_shared_material(
    item_id: int, body: SharedMaterialUpdateIn, request: Request
):
    conn = db.get_conn()
    row = conn.execute(
        "SELECT * FROM kb_items WHERE id=? AND kind='share'", (item_id,)
    ).fetchone()
    if not row or not access.shared_material_in_scope(row, current_ctx(request)):
        conn.close()
        raise HTTPException(404, "共享资料不存在")
    try:
        shared_materials.require_project(
            conn, body.project_id, (row["uploaded_by"] or "").strip()
        )
        tags = shared_materials.normalize_tags(body.tags)
    except ingest.IngestError as exc:
        conn.close()
        raise HTTPException(400, str(exc)) from exc
    conn.execute(
        "UPDATE kb_items SET shared_project_id=?,tags=? WHERE id=?",
        (body.project_id, json.dumps(tags, ensure_ascii=False), item_id),
    )
    conn.commit()
    try:
        _refresh_shared_material_metadata_index(conn, [item_id])
    except HTTPException:
        conn.close()
        raise
    saved = conn.execute(
        """SELECT k.*,p.name AS project_name FROM kb_items k
           LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
           WHERE k.id=?""",
        (item_id,),
    ).fetchone()
    conn.close()
    return _shared_material_json(saved)


@app.delete("/api/kb/{item_id}", dependencies=[Depends(require_perm("kb-share", "办理"))])
def kb_delete(item_id: int, request: Request):
    """删除一条知识库条目，并连带清理其切片与向量索引（真实删除，落库持久）。
    - law/share/kb：上传资料的切片按 kb_id 关联 → 连带删 kb_chunks + source='kb' 向量
    - web：纯链接无切片 → 仅删条目"""
    conn = db.get_conn()
    db.attach_vectors(conn)   # 连带删上传资料的 kb_chunks/chunk_vectors（在 vec 库）
    r = conn.execute(
        "SELECT id,kind,name,orig_file,uploaded_by FROM kb_items WHERE id=?",
        (item_id,),
    ).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "条目不存在")
    if r["kind"] == "share" and not access.shared_material_in_scope(
        r, current_ctx(request)
    ):
        conn.close()
        raise HTTPException(404, "条目不存在")
    kind = r["kind"]
    ids = []
    if kind != "web":
        ids = [x["id"] for x in conn.execute(
            "SELECT id FROM kb_chunks WHERE kb_id=?", (item_id,)).fetchall()]
        if ids:
            rag.delete_vectors(conn, "kb", ids)
            conn.execute("DELETE FROM kb_chunks WHERE kb_id=?", (item_id,))
    conn.execute("DELETE FROM kb_items WHERE id=?", (item_id,))
    conn.commit()
    # 连带删除保存的原文件
    orig = r["orig_file"] if "orig_file" in r.keys() else None
    if orig:
        try:
            docview.delete_original(orig)
        except Exception as e:
            print(f"[kb_delete] 原文件清理失败: {e}")
    conn.close()
    return {"ok": True, "removed_chunks": len(ids) if kind != "web" else 0}


@app.get("/api/kb/{item_id}/content", dependencies=[Depends(require_perm("kb-share", "查看"))])
def kb_content(item_id: int, request: Request):
    """查看全文：优先渲染上传的原文件（doc/docx→HTML / pdf→内嵌 / txt→文本）。
    原文件不存在（旧数据未保存原件）时，回退按切片拼接，并提示重新上传。
    返回 {id,name,format,html?/text?/file_url?,fallback?}。"""
    conn = db.get_conn()
    item = conn.execute(
        "SELECT id,name,kind,orig_file,uploaded_by FROM kb_items WHERE id=?", (item_id,)
    ).fetchone()
    if not item:
        conn.close()
        raise HTTPException(404, "条目不存在")
    if item["kind"] == "share" and not access.shared_material_in_scope(
        item, current_ctx(request)
    ):
        conn.close()
        raise HTTPException(404, "条目不存在")
    orig = item["orig_file"] if "orig_file" in item.keys() else None
    if orig:
        rendered = docview.render(orig, item["name"])
        if rendered.get("format") not in (None, "missing"):
            conn.close()
            out = {"id": item["id"], "name": item["name"], **rendered}
            if rendered["format"] in {"pdf", "image"}:
                out["file_url"] = f"/api/kb/{item_id}/file"
            return out
    # 回退：无原件 → 拼切片（并标记 fallback，前端可提示“重新上传以查看原件”）
    db.attach_vectors(conn)
    rows = conn.execute(
        "SELECT text FROM kb_chunks WHERE kb_id=? ORDER BY seq", (item_id,)).fetchall()
    conn.close()
    return {"id": item["id"], "name": item["name"], "format": "text",
            "text": "\n".join(r["text"] for r in rows), "fallback": True}


@app.get("/api/kb/{item_id}/file", dependencies=[Depends(require_perm("kb-share", "查看"))])
def kb_file(item_id: int, request: Request):
    """返回知识库条目的原上传文件（供 PDF 内嵌 / 下载）。"""
    conn = db.get_conn()
    item = conn.execute(
        "SELECT name,kind,original_name,orig_file,uploaded_by FROM kb_items WHERE id=?",
        (item_id,),
    ).fetchone()
    if not item or not (item["orig_file"] if "orig_file" in item.keys() else None):
        conn.close()
        raise HTTPException(404, "原文件不存在")
    if item["kind"] == "share" and not access.shared_material_in_scope(
        item, current_ctx(request)
    ):
        conn.close()
        raise HTTPException(404, "原文件不存在")
    path = (
        shared_materials.original_path(item)
        if item["kind"] == "share"
        else docview.abs_path(item["orig_file"])
    )
    conn.close()
    if not path.exists():
        raise HTTPException(404, "原文件已丢失")
    original_name = (item["original_name"] or "").strip()
    download_name = (item["name"] or "资料").strip()
    suffix = Path(original_name or item["orig_file"]).suffix
    if suffix and not download_name.lower().endswith(suffix.lower()):
        download_name += suffix
    return FileResponse(str(path), filename=download_name)


@app.post("/api/kb/probe-name", dependencies=[Depends(require_perm("kb-share", "办理"))])
def kb_probe_name(file: UploadFile = File(...)):
    """选中法规文件后，从其正文内容识别法规正式名称，供前端预填核对（不入库）。
    返回 {ok, name}。同步 def：文件解析/OCR 是阻塞重活，走线程池，不阻塞事件循环。"""
    filename = file.filename or ""
    if not ingest.is_allowed(filename):
        raise HTTPException(400, f"不支持的文件类型：{ingest.ext_of(filename) or '(无扩展名)'}")
    data = file.file.read()
    if not data:
        raise HTTPException(400, "空文件")
    name = ingest.extract_law_name(data, filename)
    return {"ok": True, "name": name}


@app.post("/api/kb/upload", dependencies=[Depends(require_perm("kb-share", "办理"))])
def kb_upload(
    request: Request,
    file: UploadFile = File(...),
    kind: str = "share",
    name: str = "",
    department: str = "",
    project_id: int | None = None,
    tags: str = "[]",
):
    """上传真实文档（PDF/Word/Excel/txt/md）→ 解析→切片→入库。
    name：前端核对后的展示名称（法规类=从内容识别的法规全称）；缺省回退文件名。
    返回 {filename, name, kind, category, chunks, text_len, kb_id}。
    同步 def：解析/切片/向量化是阻塞重活，走线程池，不阻塞事件循环（否则大文档入库期间卡死探活）。"""
    filename = file.filename or ""
    if kind not in {"share", "law"}:
        raise HTTPException(400, "上传类型仅支持资料共享库或法律法规库")
    if not ingest.is_allowed(filename):
        raise HTTPException(400, f"不支持的文件类型：{ingest.ext_of(filename) or '(无扩展名)'}")
    data = file.file.read()
    display_name = (name or "").strip() or filename
    if kind == "share":
        material_tags = _shared_material_tags(tags)
        ctx = current_ctx(request) or {}
        material_department = (
            (department or "").strip()
            or ctx.get("dept")
            or ctx.get("org_name")
            or ctx.get("org")
            or "本机关"
        )
        conn = db.get_conn()
        db.attach_vectors(conn)
        stored = None
        try:
            with shared_materials.upload_guard():
                stored = shared_materials.store(
                    conn,
                    data,
                    filename,
                    name=display_name,
                    department=material_department,
                    uploaded_by=ctx.get("username") or "",
                    claim_unowned=access.shared_material_owner(ctx) is None,
                    project_id=project_id,
                    tags=material_tags,
                )
                conn.commit()
        except ingest.IngestError as exc:
            conn.rollback()
            if stored:
                shared_materials.cleanup_created(stored)
            conn.close()
            raise HTTPException(400, str(exc))
        except Exception:
            conn.rollback()
            if stored:
                shared_materials.cleanup_created(stored)
            conn.close()
            raise
        vectors = shared_materials.index_after_commit(conn, stored)
        row = conn.execute(
            """SELECT k.*,p.name AS project_name FROM kb_items k
               LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
               WHERE k.id=?""",
            (stored["row"]["id"],),
        ).fetchone()
        conn.close()
        return {
            "ok": True,
            "filename": filename,
            "name": row["name"],
            "kind": "share",
            "category": row["category"],
            "chunks": stored["chunks"],
            "vectors": vectors,
            "text_len": stored["text_len"],
            "kb_id": row["id"],
            "created": stored["created"],
            "deduplicated": stored["deduplicated"],
            "renamed": row["name"] != display_name,
            "project_id": row["shared_project_id"],
            "project_name": row["project_name"] or "",
            "tags": shared_materials.parse_tags(row["tags"]),
        }
    try:
        result = ingest.parse_and_chunk(
            data,
            filename,
            kind=kind,
            display_name=display_name,
            department=department,
        )
    except ingest.IngestError as e:
        raise HTTPException(400, str(e))

    conn = db.get_conn()
    db.attach_vectors(conn)   # 写 kb_chunks / 向量化落到 vec 库
    if kind == "law":
        # 法规名称不可重复
        dup = conn.execute("SELECT id FROM kb_items WHERE kind='law' AND name=?",
                           (display_name,)).fetchone()
        if dup:
            conn.close()
            raise HTTPException(409, f"法规名称已存在：{display_name}")
    cur = conn.execute(
        """INSERT INTO kb_items(
               kind,name,meta,category,status,url,original_name,file_size,uploaded_at,chunk_count
           ) VALUES(?,?,?,?,?,?,?,?,datetime('now','localtime'),?)""",
        (kind, display_name, department.strip() or "用户上传", result["category"], "已入库", "",
         filename, len(data), len(result["chunks"])))
    kb_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO kb_chunks(kb_id,name,kind,seq,text) VALUES(?,?,?,?,?)",
        [(kb_id, display_name, c["kind"], c["seq"], c["text"]) for c in result["chunks"]])
    conn.commit()
    chunk_ids = [row["id"] for row in conn.execute(
        "SELECT id FROM kb_chunks WHERE kb_id=? ORDER BY seq", (kb_id,)
    ).fetchall()]

    # 真实向量化：embedding 可用则把新切片写入向量索引，否则自动降级（no-op）
    try:
        vec_n = rag.index_kb_ids(conn, chunk_ids)
        conn.execute("UPDATE kb_items SET vector_count=? WHERE id=?", (vec_n, kb_id))
        conn.commit()
    except Exception as e:
        print(f"[kb_upload] 向量化跳过: {e}")
        vec_n = 0

    # 保存上传原文件（查看全文时渲染原件，不用切片数据）
    try:
        rel = docview.save_original(kb_id, data, filename)
        conn.execute("UPDATE kb_items SET orig_file=? WHERE id=?", (rel, kb_id))
        conn.commit()
    except Exception as e:
        print(f"[kb_upload] 原文件保存失败(不影响入库): {e}")
    conn.close()

    return {
        "ok": True,
        "filename": result["filename"],
        "name": display_name,
        "kind": result["kind"],
        "category": result["category"],
        "chunks": len(result["chunks"]),
        "vectors": vec_n,
        "text_len": result["text_len"],
        "kb_id": kb_id,
    }


# ---------------- 收件 OCR：申请表照片/扫描件 → 识别文本 + 预抽字段 ----------------
@app.post("/api/intake/ocr", dependencies=[Depends(require_perm("intake", "查看"))])
def intake_ocr(file: UploadFile = File(...)):
    """上传申请表图片、PDF、DOC 或 DOCX，并返回原文及可追溯版面。
    OCR 不可用时返回 available=False，前端可降级人工录入。
    同步 def（非 async）：OCR 是阻塞重活，交给 FastAPI 线程池执行，
    绝不阻塞事件循环——否则识别期间 health 探活无响应，daemon 误判不健康而重启，请求被杀。"""
    from . import ocr
    filename = file.filename or ""
    ext = ingest.ext_of(filename)
    data = file.file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > ingest.MAX_FILE_BYTES:
        raise HTTPException(400, "文件过大（>20MB）")

    corrections = []
    engine = "rapidocr"
    extract_method = "none"
    word_preview_data = None
    try:
        if ext in {".doc", ".docx"}:
            word_data = data
            converter = ""
            if ext == ".doc":
                word_data, converter = ingest.convert_legacy_doc(data)
            word_preview_data = word_data
            word_filename = f"{Path(filename).stem}.docx"
            text = ingest.extract_text(word_data, word_filename)
            if text.strip():
                ocr_layout = ocr.text_to_layout(text)
                engine = f"{converter}+python-docx" if converter else "python-docx"
                extract_method = "word_legacy" if ext == ".doc" else "word"
            else:
                images = ingest.docx_images(word_data)
                if not images:
                    raise HTTPException(400, "Word 文档中未提取到可识别文字或图片")
                if not ocr.available():
                    return {"ok": False, "available": False, "engine": "rapidocr",
                            "text": "", "fields": {}, "message": "OCR 引擎未就绪，请人工录入或稍后重试"}
                ocr_layout = ocr.combine_layouts(
                    [ocr.image_to_layout(image) for image in images]
                )
                text = ocr_layout["text"]
                engine = "rapidocr"
                extract_method = (
                    "word_legacy_image_ocr" if ext == ".doc" else "word_image_ocr"
                )
        elif ext == ".pdf":
            pdf_text_layout = ocr.pdf_text_to_layout(data)
            pages = pdf_text_layout.get("pages") or []
            if pages and all(str(page.get("text") or "").strip() for page in pages):
                ocr_layout = pdf_text_layout
                text = ocr_layout["text"]
                engine = "pdfium-text"
                extract_method = "pdf_text"
            else:
                if not ocr.available():
                    return {"ok": False, "available": False, "engine": "rapidocr",
                            "text": "", "fields": {}, "message": "OCR 引擎未就绪，请人工录入或稍后重试"}
                ocr_layout = ocr.pdf_to_layout(data)
                text = ocr_layout["text"]
                extract_method = "pdf_image_ocr"
        elif ext in ocr.IMAGE_EXT:
            if not ocr.available():
                return {"ok": False, "available": False, "engine": "rapidocr",
                        "text": "", "fields": {}, "message": "OCR 引擎未就绪，请人工录入或稍后重试"}
            ocr_layout = ocr.image_to_layout(data)
            text = ocr_layout["text"]
        else:
            raise HTTPException(
                400, f"收件仅支持图片、PDF、DOC 或 DOCX，收到 {ext or '未知类型'}"
            )
    except HTTPException:
        raise
    except ingest.IngestError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"原件识别失败：{e}")

    # 本县地名确定性纠错：mobile 识别模型对复杂字（如「戬州村」的戬）易误判为形近字/漏识别，
    # 据本县地名词典把「晋州村」等校正回「戬州村」。透明返回 corrections 供前端提示、可人工改回。
    if engine == "rapidocr":
        from . import placecorrect
        _pc = placecorrect.correct_layout(ocr_layout, conn=db.get_conn())
        text = _pc["text"]
        ocr_layout = _pc["layout"]
        corrections = _pc["corrections"]
        if corrections:
            print(f"[intake] 本县区划校正 {len(corrections)} 处: "
                  + "，".join(f"{c['before']}→{c['after']}" for c in corrections))

    # 诊断留痕：原件落盘 + OCR/Word 原文落盘，便于倒查“为什么某字段没识别到”。
    # 落在 data/intake_debug/<时间>_<文件名>.{jpg,txt}，仅用于排障与原件存档。
    try:
        import time as _t
        dbg = "intake_debug"
        stamp = _t.strftime("%Y%m%d-%H%M%S")
        safe = "".join(c for c in (filename or "upload") if c.isalnum() or c in "._-")[:40]
        storage.write_bytes(f"{dbg}/{stamp}_{safe}{ext or '.bin'}", data)
        storage.write_text(f"{dbg}/{stamp}_{safe}.ocr.txt", text or "")
        print(f"[intake] OCR 原文 {len(text)} 字，已存 {dbg}/{stamp}_{safe}.*")
        print(f"[intake] OCR 原文预览: {(text or '')[:500]!r}")
    except Exception as _e:
        print(f"[intake] 诊断落盘跳过: {_e}")

    # 正式保存上传原件：存 data/intake_files/<uuid><ext>，返回 orig_ref。
    # 建件（POST /api/cases）时前端把 orig_ref 回传，落到 case.orig_file，供“查看申请原件”返回真件。
    # 与 debug 落盘分离：debug 用于排障、可清理；此处是与案件关联的权威原件。
    orig_ref = ""
    try:
        import uuid as _uuid
        fname = f"{_uuid.uuid4().hex}{ext or '.bin'}"
        orig_ref = f"intake_files/{fname}"     # 相对 data/ 的路径
        storage.write_bytes(orig_ref, data)
    except Exception as _e:
        print(f"[intake] 原件保存跳过: {_e}")

    preview = {
        "format": {".pdf": "pdf", ".doc": "unavailable", ".docx": "unavailable"}.get(ext, "image")
    }
    if ext in {".doc", ".docx"} and word_preview_data is not None:
        preview = {
            "format": "html",
            "html": docview.html_document(
                docview.docx_bytes_to_html(word_preview_data), filename
            ),
        }

    # 识别接口只返回原文和版面；业务字段、事项结构、案件上下文和
    # 检索标签统一由 /api/intake/structure/propose 生成。
    return {
        "ok": True,
        "available": True,
        "engine": engine,
        "extract_method": extract_method,
        "text": text,
        "ocr_layout": ocr_layout,
        "text_len": len(text),
        "fields": {},
        "field_status": {},
        "keywords": [],
        "items": [],
        "corrections": corrections,
        "orig_ref": orig_ref,
        "preview": preview,
    }
# ---------------- Copilot 泰小助 ----------------
class ChatIn(BaseModel):
    message: str


@app.post("/api/copilot/chat")
def copilot(body: ChatIn):
    conn = db.get_conn()
    chunks = regulations.retrieve(conn, body.message, k=3)
    conn.close()
    ctx = rag.as_context(chunks)
    res = llm.chat([
        {"role": "system", "content":
            "你是泰顺县政府依申请公开办理 AI 助手『泰小助』。依据下列法条简洁作答（可用简短分点），"
            "涉及不予公开等高风险定性时提醒『须经办人复核担责』。不得编造法条。\n\n可参考法条：\n" + ctx},
        {"role": "user", "content": body.message},
    ])
    return {"reply": res["text"], "live": res["live"],
            "cites": [{"law": c["law"], "article": c["article"]} for c in chunks]}


# ---------------- 静态前端 ----------------
@app.get("/")
def index():
    # index.html 必须 no-cache：它引用带 hash 的资源(index-xxxx.js/css)，发版即换 hash。
    # 若 index.html 被浏览器启发式缓存(此前无 Cache-Control 头)，用户会一直加载旧 index→旧资源，
    # 看不到更新、须手动强刷。no-cache 让浏览器每次校验，自动拿最新入口→自动加载新资源，无需强刷。
    return FileResponse(WEB / "index.html",
                        headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


app.mount("/", StaticFiles(directory=WEB), name="web")
