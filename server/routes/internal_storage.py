from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse

from .. import runtime, storage


router = APIRouter(tags=["internal-storage"])


def _authorize(token: str) -> None:
    policy = runtime.current()
    expected = (os.getenv("YSGK_STORAGE_TOKEN") or "").strip()
    if policy.role != "workstation" or not expected:
        raise HTTPException(404, "Not Found")
    if not hmac.compare_digest(token or "", expected):
        raise HTTPException(403, "Forbidden")


def _path(ref: str):
    try:
        return storage.local_path(ref)
    except storage.StorageError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.head("/internal/storage/{ref:path}")
def storage_head(ref: str, x_ysgk_storage_token: str = Header(default="")):
    _authorize(x_ysgk_storage_token)
    path = _path(ref)
    if not path.is_file():
        raise HTTPException(404, "Not Found")
    return Response(headers={"Content-Length": str(path.stat().st_size)})


@router.get("/internal/storage/{ref:path}")
def storage_get(ref: str, x_ysgk_storage_token: str = Header(default="")):
    _authorize(x_ysgk_storage_token)
    path = _path(ref)
    if not path.is_file():
        raise HTTPException(404, "Not Found")
    return FileResponse(path)


@router.put("/internal/storage/{ref:path}")
async def storage_put(
    ref: str,
    request: Request,
    x_ysgk_storage_token: str = Header(default=""),
):
    _authorize(x_ysgk_storage_token)
    limit = int(os.getenv("YSGK_STORAGE_MAX_BYTES") or str(128 * 1024 * 1024))
    content_length = int(request.headers.get("content-length") or 0)
    if content_length > limit:
        raise HTTPException(413, "File too large")
    payload = await request.body()
    if len(payload) > limit:
        raise HTTPException(413, "File too large")
    try:
        storage.write_bytes(ref, payload)
    except (OSError, storage.StorageError) as exc:
        raise HTTPException(500, str(exc)) from exc
    return {"ok": True, "size": len(payload)}


@router.delete("/internal/storage/{ref:path}")
def storage_delete(ref: str, x_ysgk_storage_token: str = Header(default="")):
    _authorize(x_ysgk_storage_token)
    try:
        storage.delete(ref)
    except (OSError, storage.StorageError) as exc:
        raise HTTPException(500, str(exc)) from exc
    return {"ok": True}
