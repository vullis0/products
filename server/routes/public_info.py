from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import access, public_info_sync


router = APIRouter(prefix="/api/public-info", tags=["public-info"])


class SourceIn(BaseModel):
    name: str
    org: str
    alias: str = ""
    url: str
    category: str = ""
    enabled: bool = True


def _ensure_idle() -> None:
    current = public_info_sync.status()
    if current["running"] or current["probe"]["running"]:
        raise HTTPException(409, "公开信息同步正在执行，暂不能修改信息源")


@router.get("/sources", dependencies=[Depends(access.require_perm("kb-web", "查看"))])
def sources():
    return public_info_sync.list_sources()


@router.post("/sources", dependencies=[Depends(access.require_perm("kb-web", "办理"))])
def create_source(body: SourceIn):
    _ensure_idle()
    try:
        created = public_info_sync.create_source(body.model_dump())
        public_info_sync.start_probe(source_ids=[created["id"]])
        return created
    except public_info_sync.InvalidSource as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/sources/{source_id}", dependencies=[Depends(access.require_perm("kb-web", "办理"))])
def update_source(source_id: int, body: SourceIn):
    _ensure_idle()
    try:
        updated = public_info_sync.update_source(source_id, body.model_dump())
        public_info_sync.start_probe(source_ids=[source_id])
        return updated
    except public_info_sync.SourceNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except public_info_sync.InvalidSource as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/sources/{source_id}", dependencies=[Depends(access.require_perm("kb-web", "办理"))])
def delete_source(source_id: int):
    _ensure_idle()
    try:
        public_info_sync.delete_source(source_id)
        return {"ok": True}
    except public_info_sync.SourceNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/sync-status", dependencies=[Depends(access.require_perm("kb-web", "查看"))])
def sync_status():
    return public_info_sync.status()


@router.post("/probe", status_code=202,
             dependencies=[Depends(access.require_perm("kb-web", "办理"))])
def start_probe():
    return public_info_sync.start_probe()


@router.post("/sync", status_code=202,
             dependencies=[Depends(access.require_perm("kb-web", "办理"))])
def start_sync(request: Request):
    try:
        return public_info_sync.start_sync("MANUAL", access._operator(request))
    except public_info_sync.AlreadyRunning as exc:
        raise HTTPException(409, str(exc)) from exc
    except public_info_sync.InvalidSource as exc:
        raise HTTPException(400, str(exc)) from exc
