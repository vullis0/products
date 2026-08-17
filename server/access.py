"""Authentication, functional permissions, and case data-scope checks."""

from __future__ import annotations

import json
import os

from fastapi import HTTPException, Request

from . import auth, db


_SCOPE_MENU = "list"
_FN_RANK = {"无": 0, "查看": 1, "办理": 2}
_LIST_SUBS = ["list.todo", "list.suspend", "list.done"]


def auth_enforced() -> bool:
    return os.getenv("AUTH_ENFORCE", "1").strip() != "0"


def _ctx_perms(conn, role: str) -> dict:
    if not role:
        return {}
    row = conn.execute("SELECT perms FROM roles WHERE name=?", (role,)).fetchone()
    if not row or not row["perms"]:
        return {}
    try:
        return json.loads(row["perms"])
    except Exception:
        return {}


def _resolve_ctx(conn, username: str | None) -> dict | None:
    if not username:
        return None
    user = conn.execute(
        """SELECT username,name,role,org,org_id,title,phone,status FROM users
           WHERE username=?""",
        (username,),
    ).fetchone()
    if not user or (user["status"] or "启用") != "启用":
        return None
    org = (
        conn.execute(
            """SELECT id,name,short,phone,address,code,type,parent_id,
                      document_name,contact_department,review_org,litigation_court
               FROM orgs
               WHERE id=?""",
            (user["org_id"],),
        ).fetchone()
        if user["org_id"]
        else None
    )
    parent = (
        conn.execute(
            "SELECT id,name FROM orgs WHERE id=?", (org["parent_id"],)
        ).fetchone()
        if org and org["parent_id"]
        else None
    )
    return {
        "username": user["username"],
        "name": user["name"] or user["username"],
        "role": user["role"] or "",
        "org": user["org"] or "",
        "org_id": user["org_id"],
        "dept": user["org"] or "",
        "title": user["title"] or "",
        "phone": user["phone"] or "",
        "org_name": org["name"] if org else (user["org"] or ""),
        "org_short": org["short"] if org else "",
        "org_code": org["code"] if org else "",
        "org_phone": org["phone"] if org else "",
        "org_address": org["address"] if org else "",
        "org_parent_id": org["parent_id"] if org else None,
        "org_parent_name": parent["name"] if parent else "",
        "document_name": org["document_name"] if org else "",
        "contact_department": org["contact_department"] if org else "",
        "review_org": org["review_org"] if org else "",
        "litigation_court": org["litigation_court"] if org else "",
        "perms": _ctx_perms(conn, user["role"] or ""),
    }


def _default_operator_username(conn) -> str | None:
    row = conn.execute(
        "SELECT value FROM settings WHERE key='default_operator'"
    ).fetchone()
    if row and (row["value"] or "").strip():
        return row["value"].strip()
    admin = conn.execute(
        """SELECT username FROM users WHERE role='系统管理员'
           AND COALESCE(NULLIF(status,''),'启用')='启用'
           ORDER BY username LIMIT 1"""
    ).fetchone()
    return admin["username"] if admin else None


def current_ctx(request: Request) -> dict | None:
    conn = db.get_conn()
    try:
        session = auth.get_session(conn, auth.token_from_request(request))
        username = session["username"] if session else None
        if not username and not auth_enforced():
            username = _default_operator_username(conn)
        return _resolve_ctx(conn, username)
    finally:
        conn.close()


def _operator(request: Request) -> str:
    ctx = current_ctx(request)
    return (ctx.get("name") or ctx.get("username")) if ctx else "系统"


def _actor(request: Request) -> str:
    ctx = current_ctx(request)
    return ctx["username"] if ctx else "系统"


def _data_scope(ctx: dict | None) -> str:
    if not ctx:
        return "仅本人"
    scope = ((ctx.get("perms") or {}).get("dp") or {}).get(_SCOPE_MENU) or ""
    if scope in ("全部数据", "本机关", "仅本人"):
        return scope
    try:
        conn = db.get_conn()
        row = conn.execute(
            "SELECT value FROM settings WHERE key='default_data_scope'"
        ).fetchone()
        conn.close()
        if row and (row["value"] or "").strip() in ("全部数据", "本机关", "仅本人"):
            return row["value"].strip()
    except Exception:
        pass
    return "本机关"


def shared_material_owner(ctx: dict | None) -> str | None:
    """Return the uploader restriction for shared materials.

    ``None`` means the account has the configured county-wide view. Every other
    account is restricted to its stable username; organization membership does
    not widen this boundary.
    """
    scope = ((ctx or {}).get("perms") or {}).get("dp", {}).get("kb-share") or ""
    if scope == "全部数据":
        return None
    return str((ctx or {}).get("username") or "").strip()


def shared_material_scope_sql(
    ctx: dict | None, alias: str = ""
) -> tuple[str, list[str]]:
    """Build a SQL predicate for rows from ``kb_items`` of kind ``share``."""
    owner = shared_material_owner(ctx)
    if owner is None:
        return "", []
    prefix = f"{alias}." if alias else ""
    return f"{prefix}uploaded_by = ?", [owner]


def shared_material_in_scope(row, ctx: dict | None) -> bool:
    owner = shared_material_owner(ctx)
    if owner is None:
        return True
    try:
        uploaded_by = row["uploaded_by"]
    except (KeyError, IndexError):
        uploaded_by = None
    return bool(owner) and (uploaded_by or "") == owner


def _scope_sql(ctx: dict | None, alias: str = "") -> tuple[str, list]:
    prefix = f"{alias}." if alias else ""
    scope = _data_scope(ctx)
    if scope == "全部数据":
        return "", []
    if scope == "仅本人":
        who = (ctx.get("name") or ctx.get("username")) if ctx else ""
        return f"{prefix}handler = ?", [who]
    org_id = ctx.get("org_id") if ctx else None
    if org_id is None:
        who = (ctx.get("name") or ctx.get("username")) if ctx else ""
        return f"{prefix}handler = ?", [who]
    return f"{prefix}org_id = ?", [org_id]


def _apply_scope(
    where: str, params: list, ctx: dict | None, alias: str = ""
) -> tuple[str, list]:
    fragment, scope_params = _scope_sql(ctx, alias)
    if not fragment:
        return where, params
    where = f"({where}) AND {fragment}" if where.strip() else fragment
    return where, params + scope_params


def _case_in_scope(case: dict, ctx: dict | None) -> bool:
    scope = _data_scope(ctx)
    if scope == "全部数据":
        return True
    if scope == "仅本人":
        who = (ctx.get("name") or ctx.get("username")) if ctx else ""
        return bool(who) and case.get("handler") == who
    org_id = ctx.get("org_id") if ctx else None
    if org_id is None:
        who = (ctx.get("name") or ctx.get("username")) if ctx else ""
        return bool(who) and case.get("handler") == who
    return case.get("org_id") == org_id


def _require_case_scope(conn, case_id: str, request: Request) -> tuple:
    row = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "件不存在")
    case = db.row_to_case(row)
    if not _case_in_scope(case, current_ctx(request)):
        conn.close()
        raise HTTPException(404, "件不存在")
    return row, case


def _has_perm(ctx: dict | None, menu_key: str, need: str = "查看") -> bool:
    if ctx is None:
        return False
    level = ((ctx.get("perms") or {}).get("fn") or {}).get(menu_key)
    if level is None:
        level = "查看" if need != "办理" else "无"
    return _FN_RANK.get(level, 0) >= _FN_RANK.get(need, 1)


def require_perm(menu_key: str, need: str = "查看"):
    need_rank = _FN_RANK.get(need, 1)

    def _dependency(request: Request):
        ctx = current_ctx(request)
        if ctx is None:
            raise HTTPException(401, "未登录或会话已过期")
        level = ((ctx.get("perms") or {}).get("fn") or {}).get(menu_key)
        if level is None:
            level = "查看" if need != "办理" else "无"
        if _FN_RANK.get(level, 0) < need_rank:
            raise HTTPException(
                403,
                f"功能权限不足：{menu_key} 需『{need}』，当前『{level or '无'}』",
            )
        return ctx

    return _dependency


def require_any_list_view():
    def _dependency(request: Request):
        ctx = current_ctx(request)
        if ctx is None:
            raise HTTPException(401, "未登录或会话已过期")
        if any(_has_perm(ctx, menu, "查看") for menu in _LIST_SUBS):
            return ctx
        raise HTTPException(403, "功能权限不足：依申请公开 无任何 tab 查看权")

    return _dependency
