from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import access, db, request_items


router = APIRouter(prefix="/api/cases/{case_id}/structure", tags=["structure"])


class StructureUpdate(BaseModel):
    version: int
    groups: list[dict[str, Any]]


def _service_error(exc: Exception) -> HTTPException:
    if isinstance(exc, request_items.VersionConflict):
        return HTTPException(
            409,
            {
                "message": str(exc),
                "expected_version": exc.expected_version,
                "current_version": exc.current_version,
            },
        )
    if isinstance(exc, request_items.CaseNotFound):
        return HTTPException(404, "件不存在")
    return HTTPException(400, str(exc))


@router.get("", dependencies=[Depends(access.require_any_list_view())])
def get_structure(case_id: str, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return request_items.get_structure(conn, case_id)
    finally:
        conn.close()


@router.put("", dependencies=[Depends(access.require_perm("list.todo", "办理"))])
def save_structure(case_id: str, body: StructureUpdate, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    actor = access._actor(request)
    try:
        return request_items.save_structure(
            conn, case_id, body.version, body.groups, actor
        )
    except request_items.RequestItemError as exc:
        raise _service_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/confirm", dependencies=[Depends(access.require_perm("list.todo", "办理"))]
)
def confirm_structure(case_id: str, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    actor = access._actor(request)
    try:
        return request_items.confirm_structure(conn, case_id, actor)
    except request_items.RequestItemError as exc:
        raise _service_error(exc) from exc
    finally:
        conn.close()
