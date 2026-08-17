from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import access, db, request_items, search_service


router = APIRouter(
    prefix="/api/cases/{case_id}/items/{item_id}", tags=["evidence"]
)


class QueryUpdate(BaseModel):
    version: int
    query: dict[str, Any] = Field(default_factory=dict)


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: int | None = None


def _item(conn, case_id: str, item_id: str, request: Request) -> dict[str, Any]:
    access._require_case_scope(conn, case_id, request)
    try:
        return request_items.current_item(conn, item_id, case_id)
    except request_items.CaseNotFound as exc:
        conn.close()
        raise HTTPException(404, "申请子项不存在") from exc


def _version(item: dict[str, Any], expected: int | None) -> int:
    expected = item["version"] if expected is None else expected
    if expected != item["version"]:
        raise HTTPException(
            409,
            {
                "message": "子项版本冲突",
                "expected_version": expected,
                "current_version": item["version"],
            },
        )
    return expected


def _transition_error(exc: Exception) -> HTTPException:
    if isinstance(exc, request_items.VersionConflict):
        return HTTPException(
            409,
            {
                "message": str(exc),
                "expected_version": exc.expected_version,
                "current_version": exc.current_version,
            },
        )
    return HTTPException(400, str(exc))


@router.put(
    "/search-query", dependencies=[Depends(access.require_perm("list.todo", "办理"))]
)
def save_query(case_id: str, item_id: str, body: QueryUpdate, request: Request):
    conn = db.get_conn()
    item = _item(conn, case_id, item_id, request)
    expected = _version(item, body.version)
    if item["state"] == "EXTRACTED":
        conn.close()
        raise HTTPException(400, "请先确认申请结构")
    actor = access._actor(request)
    try:
        query = search_service.save_query(conn, item_id, body.query, actor)
        if query.pop("changed"):
            search_service.invalidate_adoptions(conn, item_id, actor)
            item = request_items.transition_item_state(
                conn,
                item_id,
                expected,
                "STRUCTURE_CONFIRMED",
                actor,
                reason="检索意图已修改",
                scope="SEARCH",
                force=True,
            )
        return {"query": query, "item_version": item["version"], "item_state": item["state"]}
    except (request_items.RequestItemError, search_service.SearchError) as exc:
        raise _transition_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/search", dependencies=[Depends(access.require_perm("list.todo", "办理"))]
)
def run_search(case_id: str, item_id: str, body: VersionInput, request: Request):
    conn = db.get_conn()
    item = _item(conn, case_id, item_id, request)
    expected = _version(item, body.version)
    if item["state"] == "EXTRACTED":
        conn.close()
        raise HTTPException(400, "请先确认申请结构")
    actor = access._actor(request)
    try:
        result = search_service.run(
            conn,
            item_id,
            actor,
            shared_owner=access.shared_material_owner(access.current_ctx(request)),
        )
        search_service.invalidate_adoptions(conn, item_id, actor)
        item = request_items.transition_item_state(
            conn,
            item_id,
            expected,
            "SEARCHED",
            actor,
            reason="已生成新的检索批次",
            scope="SEARCH",
            force=True,
        )
        return {
            "run_id": result.run_id,
            "evidence": result.evidence,
            "query_version": result.query_version,
            "index_version": result.index_version,
            "item_version": item["version"],
            "item_state": item["state"],
        }
    except (request_items.RequestItemError, search_service.SearchError) as exc:
        raise _transition_error(exc) from exc
    finally:
        conn.close()


@router.get("/search-runs", dependencies=[Depends(access.require_any_list_view())])
def get_runs(case_id: str, item_id: str, request: Request):
    conn = db.get_conn()
    item = _item(conn, case_id, item_id, request)
    try:
        return {
            "query": search_service.get_query(conn, item_id),
            "runs": search_service.list_runs(
                conn,
                item_id,
                shared_owner=access.shared_material_owner(access.current_ctx(request)),
            ),
            "item_version": item["version"],
            "item_state": item["state"],
        }
    finally:
        conn.close()


def _adopt(
    conn,
    case_id: str,
    item_id: str,
    evidence_id: str,
    expected_version: int | None,
    request: Request,
    action: str,
):
    item = _item(conn, case_id, item_id, request)
    expected = _version(item, expected_version)
    try:
        search_service.get_snapshot(
            conn,
            item_id,
            evidence_id,
            shared_owner=access.shared_material_owner(access.current_ctx(request)),
        )
    except search_service.EvidenceNotFound as exc:
        raise HTTPException(404, "证据快照不存在") from exc
    if item["state"] not in ("SEARCHED", "EVIDENCE_REVIEWED"):
        raise HTTPException(400, "请先完成检索")
    actor = access._actor(request)
    try:
        if action == "ADOPT":
            evidence = search_service.adopt(conn, item_id, evidence_id, actor)
            reason = "证据采纳已修改"
        else:
            evidence = search_service.remove_adoption(conn, item_id, evidence_id, actor)
            reason = "证据采纳已取消"
        item = request_items.transition_item_state(
            conn,
            item_id,
            expected,
            "EVIDENCE_REVIEWED",
            actor,
            reason=reason,
            scope="EVIDENCE",
            force=True,
        )
        return {
            "evidence": evidence,
            "adopted": action == "ADOPT",
            "item_version": item["version"],
            "item_state": item["state"],
        }
    except search_service.EvidenceNotFound as exc:
        raise HTTPException(404, "证据快照不存在") from exc
    except (request_items.RequestItemError, search_service.SearchError) as exc:
        raise _transition_error(exc) from exc


@router.post(
    "/evidence/{evidence_id}/adopt",
    dependencies=[Depends(access.require_perm("list.todo", "办理"))],
)
def adopt_evidence(
    case_id: str,
    item_id: str,
    evidence_id: str,
    body: VersionInput,
    request: Request,
):
    conn = db.get_conn()
    try:
        return _adopt(
            conn, case_id, item_id, evidence_id, body.version, request, "ADOPT"
        )
    finally:
        conn.close()


@router.delete(
    "/evidence/{evidence_id}/adopt",
    dependencies=[Depends(access.require_perm("list.todo", "办理"))],
)
def remove_evidence(
    case_id: str,
    item_id: str,
    evidence_id: str,
    request: Request,
    version: int | None = None,
):
    conn = db.get_conn()
    try:
        return _adopt(conn, case_id, item_id, evidence_id, version, request, "REMOVE")
    finally:
        conn.close()
