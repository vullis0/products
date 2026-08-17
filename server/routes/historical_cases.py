from __future__ import annotations

import mimetypes
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import access, db, docview, historical_cases, storage


router = APIRouter(prefix="/api/historical-cases", tags=["historical-cases"])


class HistoricalCaseUpdate(BaseModel):
    original_case_no: str = ""
    applicant: str = ""
    received_date: str = ""
    request_content: str = ""
    reply_no: str = ""
    reply_date: str = ""
    reply_result: str = ""
    confirmed_fields: list[str] = Field(default_factory=list)


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, historical_cases.HistoricalCaseNotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, historical_cases.HistoricalCaseConflict):
        return HTTPException(409, str(exc))
    return HTTPException(400, str(exc))


def _document_row(conn, case_id: str, document_id: str, request: Request):
    historical_cases._case_row(conn, case_id, access.current_ctx(request))
    row = conn.execute(
        "SELECT * FROM historical_case_documents WHERE id=? AND historical_case_id=?",
        (document_id, case_id),
    ).fetchone()
    if not row:
        raise historical_cases.HistoricalCaseNotFound("材料不存在")
    return row


@router.get("", dependencies=[Depends(access.require_perm("kb-history", "查看"))])
def list_history(request: Request, keyword: str = Query(default="", max_length=100)):
    conn = db.get_conn()
    try:
        return historical_cases.list_cases(conn, access.current_ctx(request), keyword)
    finally:
        conn.close()


@router.post("", dependencies=[Depends(access.require_perm("kb-history", "办理"))])
def create_history(request: Request):
    conn = db.get_conn()
    try:
        result = historical_cases.create_draft(conn, access.current_ctx(request))
        db.audit(conn, result["id"], access._operator(request), "新建历史件草稿")
        return result
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.get("/{case_id}", dependencies=[Depends(access.require_perm("kb-history", "查看"))])
def get_history(case_id: str, request: Request):
    conn = db.get_conn()
    try:
        return historical_cases.get_case(conn, case_id, access.current_ctx(request))
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.put("/{case_id}", dependencies=[Depends(access.require_perm("kb-history", "办理"))])
def update_history(case_id: str, body: HistoricalCaseUpdate, request: Request):
    conn = db.get_conn()
    try:
        result = historical_cases.update_fields(
            conn,
            case_id,
            access.current_ctx(request),
            body.model_dump(),
            body.confirmed_fields,
        )
        db.audit(conn, case_id, access._operator(request), "核对历史件识别字段")
        return result
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.delete("/{case_id}", dependencies=[Depends(access.require_perm("kb-history", "办理"))])
def delete_history(case_id: str, request: Request):
    conn = db.get_conn()
    try:
        historical_cases.delete_case(conn, case_id, access.current_ctx(request))
        db.audit(conn, case_id, access._operator(request), "删除历史件草稿")
        return {"ok": True}
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/{case_id}/application-form",
    dependencies=[Depends(access.require_perm("kb-history", "办理"))],
)
def create_application_form(
    case_id: str,
    body: historical_cases.ManualApplicationForm,
    request: Request,
):
    conn = db.get_conn()
    try:
        result = historical_cases.store_manual_application(
            conn, case_id, access.current_ctx(request), body
        )
        db.audit(
            conn,
            case_id,
            access._operator(request),
            "手动填写历史件申请函",
            historical_cases.MANUAL_APPLICATION_FILENAME,
        )
        return result
    except (historical_cases.HistoricalCaseError, OSError, storage.StorageError) as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/{case_id}/documents",
    dependencies=[Depends(access.require_perm("kb-history", "办理"))],
)
def upload_document(
    case_id: str,
    request: Request,
    role: str = Query(...),
    file: UploadFile = File(...),
):
    conn = db.get_conn()
    try:
        result = historical_cases.store_document(
            conn,
            case_id,
            access.current_ctx(request),
            role,
            file.filename or "upload",
            file.content_type or "",
            file.file.read(),
        )
        db.audit(
            conn,
            case_id,
            access._operator(request),
            "上传历史件材料",
            f"{historical_cases.ROLE_LABELS.get(role, role)}：{file.filename or 'upload'}",
        )
        return result
    except (historical_cases.HistoricalCaseError, OSError, storage.StorageError) as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.delete(
    "/{case_id}/documents/{document_id}",
    dependencies=[Depends(access.require_perm("kb-history", "办理"))],
)
def delete_document(case_id: str, document_id: str, request: Request):
    conn = db.get_conn()
    try:
        result = historical_cases.delete_document(
            conn, case_id, document_id, access.current_ctx(request)
        )
        db.audit(conn, case_id, access._operator(request), "删除历史件材料", document_id)
        return result
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.get(
    "/{case_id}/documents/{document_id}/content",
    dependencies=[Depends(access.require_perm("kb-history", "查看"))],
)
def document_content(case_id: str, document_id: str, request: Request):
    conn = db.get_conn()
    try:
        row = _document_row(conn, case_id, document_id, request)
        rendered = docview.render_path(
            storage.materialize(row["file_ref"]), row["original_name"]
        )
        if rendered.get("format") == "html":
            rendered["html"] = docview.html_document(
                rendered.get("html") or "", row["original_name"]
            )
        return rendered
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, "原文件不存在") from exc
    finally:
        conn.close()


@router.get(
    "/{case_id}/documents/{document_id}/file",
    dependencies=[Depends(access.require_perm("kb-history", "查看"))],
)
def document_file(case_id: str, document_id: str, request: Request):
    conn = db.get_conn()
    try:
        row = _document_row(conn, case_id, document_id, request)
        path = storage.materialize(row["file_ref"])
        if not path.is_file():
            raise HTTPException(404, "原文件不存在")
        return FileResponse(
            path,
            media_type=(
                row["content_type"]
                or mimetypes.guess_type(row["original_name"])[0]
                or "application/octet-stream"
            ),
            filename=row["original_name"],
        )
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/{case_id}/recognize",
    dependencies=[Depends(access.require_perm("kb-history", "办理"))],
)
def recognize_history(case_id: str, request: Request):
    conn = db.get_conn()
    try:
        result = historical_cases.recognize(conn, case_id, access.current_ctx(request))
        db.audit(
            conn,
            case_id,
            access._operator(request),
            "识别历史件",
            result["recognition_status"],
        )
        return result
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.post(
    "/{case_id}/archive",
    dependencies=[Depends(access.require_perm("kb-history", "办理"))],
)
def archive_history(case_id: str, request: Request):
    conn = db.get_conn()
    try:
        result = historical_cases.archive(conn, case_id, access.current_ctx(request))
        db.audit(conn, case_id, access._operator(request), "归档历史件")
        return result
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()


@router.get(
    "/{case_id}/download",
    dependencies=[Depends(access.require_perm("kb-history", "查看"))],
)
def download_history(case_id: str, request: Request):
    conn = db.get_conn()
    try:
        filename, payload = historical_cases.archive_zip(
            conn, case_id, access.current_ctx(request)
        )
        db.audit(conn, case_id, access._operator(request), "下载完整历史件")
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            },
        )
    except historical_cases.HistoricalCaseError as exc:
        raise _http_error(exc) from exc
    finally:
        conn.close()
