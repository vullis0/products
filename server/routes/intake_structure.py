from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import (
    access,
    application_draft,
    db,
    grounded_intake,
    ingest,
    intake_structure,
    storage,
)


router = APIRouter(tags=["intake-structure"])


class IntakeProposalIn(BaseModel):
    ocr_text: str
    ocr_layout: dict[str, Any] = Field(default_factory=dict)
    fields: dict[str, Any] = Field(default_factory=dict)
    orig_ref: str = ""
    rebuild_from_fields: bool = False


_FIELD_LABELS = {
    "applicant_type": "申请人类型",
    "applicant": "申请人",
    "work_unit": "工作单位",
    "id_type": "证件类型",
    "idcard": "证件号码",
    "phone": "联系电话",
    "email": "电子邮箱",
    "postcode": "邮政编码",
    "address": "通信地址",
    "content": "申请内容",
    "purpose": "用途描述",
    "get_way": "获取方式",
    "reply_way": "答复方式",
    "apply_date": "申请日期",
}


def _current_fields_layout(fields: dict[str, Any]) -> dict[str, Any]:
    """Project the current editable form into model-readable evidence lines."""
    rows = []
    for name in application_draft.FIELD_NAMES:
        value = str(fields.get(name) or "").strip()
        if not value:
            continue
        if name == "content":
            # Keep the editable content on its own lines so existing generic
            # numbered-item parsing can see a leading "1、" boundary.
            rows.append(f"{_FIELD_LABELS[name]}：")
            rows.extend(value.splitlines())
        else:
            rows.append(f"{_FIELD_LABELS[name]}：{value}")
    text = "\n".join(rows)
    lines = []
    offset = 0
    for value in text.splitlines():
        end = offset + len(value)
        lines.append({"text": value, "start": offset, "end": end, "box": []})
        offset = end + 1
    return {
        "text": text,
        "pages": [{
            "page_no": 1,
            "text": text,
            "start": 0,
            "end": len(text),
            "lines": lines,
        }] if text else [],
    }


def _layout(text: str, layout: dict[str, Any] | None) -> dict[str, Any]:
    if layout and layout.get("text") == text:
        return layout
    return {
        "text": text,
        "pages": [
            {
                "page_no": 1,
                "text": text,
                "start": 0,
                "end": len(text),
                "lines": [],
            }
        ] if text else [],
    }


def _file_hash(orig_ref: str, text: str) -> str:
    if orig_ref:
        try:
            return hashlib.sha256(storage.read_bytes(orig_ref)).hexdigest()
        except (FileNotFoundError, OSError, storage.StorageError):
            pass
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _require_model_result(status: str) -> None:
    if status != "VALID":
        raise HTTPException(status_code=503, detail="AI 识别失败，请稍后重试")


def _combine_documents(rows) -> dict[str, Any]:
    full_text = ""
    pages = []
    next_page = 1
    for row in rows:
        text = row["ocr_text"] or ""
        try:
            layout = json.loads(row["ocr_layout_json"] or "{}")
        except json.JSONDecodeError:
            layout = {}
        layout = _layout(text, layout)
        if full_text:
            full_text += "\n"
        offset = len(full_text)
        for page in layout.get("pages") or []:
            page_copy = dict(page)
            page_copy["page_no"] = next_page
            page_copy["start"] = offset + int(page.get("start", 0))
            page_copy["end"] = offset + int(page.get("end", len(text)))
            page_copy["lines"] = [
                {
                    **line,
                    "start": offset + int(line.get("start", 0)),
                    "end": offset + int(line.get("end", 0)),
                }
                for line in page.get("lines") or []
            ]
            pages.append(page_copy)
            next_page += 1
        full_text += text
    return {"text": full_text, "pages": pages}


@router.post(
    "/api/intake/structure/propose",
    dependencies=[Depends(access.require_perm("intake", "查看"))],
)
def propose_intake(body: IntakeProposalIn):
    original_text = (body.ocr_text or "").strip()
    fields = {
        name: str(body.fields.get(name) or "").strip()
        for name in application_draft.FIELD_NAMES
    }
    if body.rebuild_from_fields:
        if not fields["content"]:
            raise HTTPException(400, "当前申请内容不能为空")
        layout = _current_fields_layout(fields)
    else:
        if not original_text:
            raise HTTPException(400, "OCR 文本不能为空")
        layout = _layout(original_text, body.ocr_layout)
    conn = db.get_conn()
    try:
        proposal = grounded_intake.propose(
            layout, fields, conn=conn, case_id=None
        )
        _require_model_result(proposal.status)
        result = proposal.as_dict()
        draft = result["draft"]
        document = (draft.get("documents") or [{}])[0]
        role = document.get("role") or "UNKNOWN"
        ambiguity = document.get("ambiguity") or []
        page_numbers = document.get("page_numbers") or []
        document_id = str(uuid.uuid4())

        def save_document() -> None:
            conn.execute(
                """INSERT INTO case_documents(
                     id,case_id,role,file_ref,sha256,page_start,page_end,ocr_text,
                     ocr_layout_json,role_confidence,role_ambiguity_json
                   ) VALUES(?,NULL,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO NOTHING""",
                (
                    document_id,
                    role if role in intake_structure._ROLES else "UNKNOWN",
                    body.orig_ref,
                    _file_hash(body.orig_ref, original_text),
                    min(page_numbers) if page_numbers else None,
                    max(page_numbers) if page_numbers else None,
                    original_text,
                    json.dumps(
                        _layout(original_text, body.ocr_layout),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    document.get("confidence"),
                    json.dumps(ambiguity, ensure_ascii=False, separators=(",", ":")),
                ),
            )

        # A rebuild is a new analysis run over user-confirmed fields, not a new
        # uploaded document. Keep the immutable OCR artifact recorded only once.
        if not body.rebuild_from_fields:
            db.write_with_retry(conn, save_document)
        return result
    except db.DatabaseBusy as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "DATABASE_BUSY_RETRYABLE",
                "message": "系统正在同步公开信息，请稍后重试保存识别结果",
            },
        ) from exc
    finally:
        conn.close()


@router.post(
    "/api/cases/{case_id}/structure/propose",
    dependencies=[Depends(access.require_perm("list.todo", "办理"))],
)
def propose_case(case_id: str, request: Request):
    conn = db.get_conn()
    _, case = access._require_case_scope(conn, case_id, request)
    try:
        rows = conn.execute(
            """SELECT * FROM case_documents WHERE case_id=?
               AND role IN ('APPLICATION','SUPPLEMENT') ORDER BY created_at,id""",
            (case_id,),
        ).fetchall()
        layout = _combine_documents(rows) if rows else _layout(case.get("content") or "", None)
        fields = {
            name: case.get(name) for name in application_draft.FIELD_NAMES
        }
        proposal = intake_structure.propose(
            layout, fields, conn=conn, case_id=case_id
        )
        _require_model_result(proposal.status)
        result = proposal.as_dict()
        safe_fields = {
            name: value for name, value in fields.items()
            if name not in application_draft.SENSITIVE_FIELDS
        }
        result["draft"] = application_draft.build(
            fields=safe_fields,
            field_status=ingest.field_status(safe_fields),
            structure=proposal.data,
            structure_status=proposal.status,
            errors=list(proposal.errors),
            present_fields=[
                name for name, value in fields.items() if str(value or "").strip()
            ],
        )
        return result
    finally:
        conn.close()
