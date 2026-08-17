from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import access, db, document_versions


router = APIRouter(prefix="/api/cases/{case_id}/documents", tags=["documents"])


class VersionIn(BaseModel):
    version: int


class EditIn(VersionIn):
    body_html: str
    document_number: str | None = None


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, document_versions.DocumentNotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, document_versions.DocumentConflict):
        return HTTPException(409, str(exc))
    return HTTPException(400, str(exc))


@router.get("", dependencies=[Depends(access.require_any_list_view())])
def list_documents(case_id: str, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return document_versions.list_versions(conn, case_id)
    finally:
        conn.close()


@router.post("/draft", dependencies=[Depends(access.require_perm("list.todo", "办理"))])
def create_draft(case_id: str, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return document_versions.create_draft(
            conn,
            case_id,
            access._actor(request),
            access.current_ctx(request),
        )
    except document_versions.DocumentVersionError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.get("/{version_id}", dependencies=[Depends(access.require_any_list_view())])
def get_document(case_id: str, version_id: str, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return document_versions.get_version(conn, case_id, version_id)
    except document_versions.DocumentVersionError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.put("/{version_id}", dependencies=[Depends(access.require_perm("list.todo", "办理"))])
def edit_document(case_id: str, version_id: str, body: EditIn, request: Request):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return document_versions.save_edit(
            conn, case_id, version_id, body.version, body.body_html,
            access._actor(request), body.document_number,
        )
    except document_versions.DocumentVersionError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/{version_id}/finalize",
    dependencies=[Depends(access.require_perm("list.todo", "办理"))],
)
def finalize_document(
    case_id: str, version_id: str, body: VersionIn, request: Request
):
    conn = db.get_conn()
    access._require_case_scope(conn, case_id, request)
    try:
        return document_versions.finalize(
            conn,
            case_id,
            version_id,
            body.version,
            access._actor(request),
            access.current_ctx(request),
        )
    except document_versions.DocumentVersionError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()
