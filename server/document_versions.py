"""Immutable response-document versions for v2 composite cases."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime
from typing import Any

from . import composite_documents, db, documents, public_information, request_items


class DocumentVersionError(Exception):
    pass


class DocumentNotFound(DocumentVersionError):
    pass


class DocumentConflict(DocumentVersionError):
    pass


class InvalidDocument(DocumentVersionError):
    pass


def _loads(value: str | None, fallback):
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback


def _as_document(row) -> dict[str, Any]:
    raw = dict(row)
    metadata = _loads(raw.pop("metadata_json", "{}"), {})
    raw["attach"] = _loads(raw.pop("attachments_json", "[]"), [])
    raw["adopted"] = _loads(raw.pop("adopted_json", "[]"), [])
    raw["metadata"] = metadata
    raw["body"] = raw["body_html"]
    for key in (
        "sub", "no", "risk", "warnings", "org_name", "issue_date",
        "item_count", "summary", "attach_map", "missing_public_link_item_nos",
    ):
        if key in metadata:
            raw[key] = metadata[key]
    return raw


def _case_bundle(conn, case_id: str) -> tuple[dict, list[dict], dict]:
    row = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        raise DocumentNotFound("办件不存在")
    case = db.row_to_case(row)
    items = [
        db.row_to_item(item)
        for item in conn.execute(
            "SELECT * FROM case_items WHERE case_id=? ORDER BY no", (case_id,)
        ).fetchall()
    ]
    structured_items = conn.execute(
        """SELECT ri.raw_quote,rg.source_label,rg.raw_text AS group_raw_text
             FROM request_items ri
             JOIN request_groups rg
               ON rg.id=ri.group_id AND rg.case_id=ri.case_id
              AND rg.is_current=1
            WHERE ri.case_id=? AND ri.is_current=1
            ORDER BY rg.source_order,ri.item_order""",
        (case_id,),
    ).fetchall()
    if len(structured_items) == len(items):
        for item, source in zip(items, structured_items):
            if "".join(str(item.get("text") or "").split()) == "".join(
                str(source["raw_quote"] or "").split()
            ):
                item["source_label"] = source["source_label"]
                item["source_group_text"] = source["group_raw_text"]
    if not items:
        raise InvalidDocument("该办件没有可生成文书的申请诉求")
    public_information.enrich_item_public_sources(conn, items)
    if not items or not all(item.get("confirmed") for item in items):
        raise InvalidDocument("尚有分项未复核确认")
    if any(not (item.get("type") or "").strip() for item in items):
        raise InvalidDocument("存在未确认答复类型的分项")
    pending_external = [
        int(item.get("no") or 0)
        for item in items
        if item.get("pre_letter") in {"thirdparty", "assist"}
        and item.get("pre_letter_ok") != 0
        and not item.get("pre_letter_reply")
    ]
    if pending_external:
        raise InvalidDocument(
            f"第{'、'.join(str(no) for no in pending_external)}项尚待外部反馈，不能生成答复函"
        )

    org = {}
    if case.get("org_id"):
        org_row = conn.execute(
            """SELECT o.id AS org_id,o.name AS org_name,o.short AS org_short,o.code AS org_code,
                      o.document_name,o.contact_department,o.review_org,o.litigation_court,
                      o.phone AS org_phone,o.address AS org_address,
                      o.parent_id AS org_parent_id,p.name AS org_parent_name
               FROM orgs o LEFT JOIN orgs p ON p.id=o.parent_id WHERE o.id=?""",
            (case["org_id"],),
        ).fetchone()
        if org_row:
            org = dict(org_row)
    return case, items, org


def _with_actor_document_profile(org: dict, actor_profile: dict | None) -> dict:
    """补入当前经办人的联系方式；同一机构时补齐其最新文书配置。"""
    actor_profile = actor_profile or {}
    merged = dict(org or {})
    if documents.same_organization(merged, actor_profile):
        for key in (
            "document_name", "contact_department", "review_org", "litigation_court",
            "org_phone", "org_address", "org_parent_name",
        ):
            if not str(merged.get(key) or "").strip() and str(actor_profile.get(key) or "").strip():
                merged[key] = actor_profile[key]
        if not str(merged.get("document_name") or "").strip():
            merged["document_name"] = actor_profile.get("org_name") or ""
    merged["actor_phone"] = (
        actor_profile.get("phone") or actor_profile.get("org_phone") or ""
    )
    return merged


def _source_hash(
    case: dict, items: list[dict], org: dict, document_number: str = ""
) -> str:
    payload = {
        "document_format_version": composite_documents.DOCUMENT_FORMAT_VERSION,
        "case": {
            key: case.get(key)
            for key in (
                "applicant", "applicant_type", "recv_date", "purpose", "content",
                "application_statement", "supplemental_purpose", "org_id",
            )
        },
        "items": [
            {
                key: item.get(key)
                for key in (
                    "no", "text", "type", "open_type", "qingxing_code",
                    "reason", "law", "adopted", "hits", "attach", "confirmed",
                    "reply_explanation", "reply_segments",
                    "pre_letter", "pre_letter_ok", "pre_letter_sent", "pre_letter_reply",
                )
            }
            for item in items
        ],
        "org": org,
        "document_number": document_number,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _edited_metadata(
    metadata_json: str,
    body_html: str,
    document_number: str | None = None,
) -> dict[str, Any]:
    metadata = _loads(metadata_json, {})
    if document_number is not None:
        metadata["no"] = document_number.strip()
    remaining = sorted({
        int(no)
        for no in re.findall(r'data-missing-public-link=["\'](\d+)["\']', body_html)
    })
    metadata["missing_public_link_item_nos"] = remaining
    warnings = [
        warning
        for warning in metadata.get("warnings", [])
        if not (
            "尚未采纳公开信息" in warning
            and not any(f"第{no}项" in warning for no in remaining)
        )
    ]
    metadata["warnings"] = warnings
    metadata["risk"] = "；".join(dict.fromkeys(warnings)) + ("。" if warnings else "")
    return metadata


def _current_row(conn, case_id: str):
    return conn.execute(
        """SELECT v.* FROM document_heads h
           JOIN document_versions v ON v.id=h.current_version_id
           WHERE h.case_id=?""",
        (case_id,),
    ).fetchone()


def current_document(conn, case_id: str) -> dict[str, Any] | None:
    row = _current_row(conn, case_id)
    return _as_document(row) if row else None


def _require_current(conn, case_id: str, version_id: str, version: int):
    row = _current_row(conn, case_id)
    if not row:
        raise DocumentNotFound("当前办件尚无文书草稿")
    if row["id"] != version_id or row["version"] != version:
        raise DocumentConflict(
            f"文书版本已变化，提交版本为 {version}，当前版本为 {row['version']}"
        )
    return row


def _append(
    conn,
    *,
    case_id: str,
    parent_version_id: str | None,
    kind: str,
    doc_type: str,
    open_type: str,
    title: str,
    body_html: str,
    attach: list,
    adopted: list,
    metadata: dict,
    editor: str,
):
    version = conn.execute(
        "SELECT COALESCE(MAX(version),0)+1 FROM document_versions WHERE case_id=?",
        (case_id,),
    ).fetchone()[0]
    version_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO document_versions(
             id,case_id,parent_version_id,kind,doc_type,open_type,title,body_html,
             attachments_json,adopted_json,metadata_json,editor,version
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            version_id, case_id, parent_version_id, kind, doc_type, open_type,
            title, body_html,
            json.dumps(attach, ensure_ascii=False, separators=(",", ":")),
            json.dumps(adopted, ensure_ascii=False, separators=(",", ":")),
            json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
            editor, version,
        ),
    )
    conn.execute(
        """INSERT INTO document_heads(case_id,current_version_id,updated_at)
           VALUES(?,?,datetime('now','localtime'))
           ON CONFLICT(case_id) DO UPDATE SET
             current_version_id=excluded.current_version_id,
             updated_at=excluded.updated_at""",
        (case_id, version_id),
    )
    return conn.execute(
        "SELECT * FROM document_versions WHERE id=?", (version_id,)
    ).fetchone()


def list_versions(conn, case_id: str) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM document_versions WHERE case_id=? ORDER BY version DESC",
        (case_id,),
    ).fetchall()
    head = conn.execute(
        "SELECT current_version_id FROM document_heads WHERE case_id=?", (case_id,)
    ).fetchone()
    return {
        "current_version_id": head["current_version_id"] if head else None,
        "items": [_as_document(row) for row in rows],
    }


def get_version(conn, case_id: str, version_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM document_versions WHERE id=? AND case_id=?",
        (version_id, case_id),
    ).fetchone()
    if not row:
        raise DocumentNotFound("文书版本不存在")
    return _as_document(row)


def create_draft(
    conn,
    case_id: str,
    actor: str,
    actor_profile: dict | None = None,
) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        case, items, org = _case_bundle(conn, case_id)
        org = _with_actor_document_profile(org, actor_profile)
        document_number = documents.assign_response_document_number(
            conn, case_id, org
        )
        source_hash = _source_hash(case, items, org, document_number)
        current = _current_row(conn, case_id)
        if current and current["kind"] != "FINAL":
            current_meta = _loads(current["metadata_json"], {})
            if current_meta.get("source_hash") == source_hash:
                conn.commit()
                return _as_document(current)

        now = datetime.now()
        payload = composite_documents.compose(
            case,
            items,
            org=org,
            document_number=document_number,
            issue_date=f"{now.year}年{now.month}月{now.day}日",
            allow_missing_public_links=True,
        )
        metadata = {
            key: value
            for key, value in payload.items()
            if key not in {"doc_type", "open_type", "title", "body", "attach", "adopted"}
        }
        metadata["source_hash"] = source_hash
        row = _append(
            conn,
            case_id=case_id,
            parent_version_id=current["id"] if current else None,
            kind="MODEL_DRAFT",
            doc_type=payload["doc_type"],
            open_type=payload["open_type"],
            title=payload["title"],
            body_html=payload["body"],
            attach=payload["attach"],
            adopted=payload["adopted"],
            metadata=metadata,
            editor=actor,
        )
        conn.commit()
        return _as_document(row)
    except composite_documents.InvalidCompositeDocument as exc:
        conn.rollback()
        raise InvalidDocument(str(exc)) from exc
    except Exception:
        conn.rollback()
        raise


def save_edit(
    conn,
    case_id: str,
    version_id: str,
    expected_version: int,
    body_html: str,
    actor: str,
    document_number: str | None = None,
) -> dict[str, Any]:
    if not body_html.strip():
        raise InvalidDocument("文书正文不能为空")
    if document_number is not None and len(document_number.strip()) > 100:
        raise InvalidDocument("答复文号不能超过100字")
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = _require_current(conn, case_id, version_id, expected_version)
        if current["kind"] == "FINAL":
            raise DocumentConflict("定稿版本不可修改")
        case = conn.execute("SELECT status FROM cases WHERE id=?", (case_id,)).fetchone()
        if not case:
            raise DocumentNotFound("办件不存在")
        if case["status"] == "已办结":
            raise DocumentConflict("办件已办结，定稿文书不可修改")
        row = _append(
            conn,
            case_id=case_id,
            parent_version_id=current["id"],
            kind="HUMAN_EDIT",
            doc_type=current["doc_type"],
            open_type=current["open_type"],
            title=current["title"],
            body_html=body_html,
            attach=_loads(current["attachments_json"], []),
            adopted=_loads(current["adopted_json"], []),
            metadata=_edited_metadata(
                current["metadata_json"], body_html, document_number
            ),
            editor=actor,
        )
        conn.commit()
        return _as_document(row)
    except Exception:
        conn.rollback()
        raise


def finalize(
    conn,
    case_id: str,
    version_id: str,
    expected_version: int,
    actor: str,
    actor_profile: dict | None = None,
) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = _require_current(conn, case_id, version_id, expected_version)
        if current["kind"] == "FINAL":
            raise DocumentConflict("当前文书已经定稿")
        bundle_case, bundle_items, bundle_org = _case_bundle(conn, case_id)
        bundle_org = _with_actor_document_profile(bundle_org, actor_profile)
        metadata = _loads(current["metadata_json"], {})
        if metadata.get("source_hash") != _source_hash(
            bundle_case,
            bundle_items,
            bundle_org,
            documents.current_response_document_number(
                conn, case_id, bundle_org
            ),
        ):
            raise DocumentConflict("逐项结论已变化，当前复核文书不能定稿")
        case = conn.execute("SELECT status FROM cases WHERE id=?", (case_id,)).fetchone()
        if not case:
            raise DocumentNotFound("办件不存在")
        row = _append(
            conn,
            case_id=case_id,
            parent_version_id=current["id"],
            kind="FINAL",
            doc_type=current["doc_type"],
            open_type=current["open_type"],
            title=current["title"],
            body_html=current["body_html"],
            attach=_loads(current["attachments_json"], []),
            adopted=_loads(current["adopted_json"], []),
            metadata=_loads(current["metadata_json"], {}),
            editor=actor,
        )
        conn.execute(
            """INSERT INTO documents(
                 case_id,doc_type,open_type,title,body,attach,adopted,status,editor
               ) VALUES(?,?,?,?,?,?,?,'定稿',?)""",
            (
                case_id, current["doc_type"], current["open_type"], current["title"],
                current["body_html"], current["attachments_json"],
                current["adopted_json"], actor,
            ),
        )
        conn.execute(
            """UPDATE cases SET status='已办结',doc=?,open_type=?,attach=?,ai_done=1,
                 updated_at=datetime('now','localtime') WHERE id=?""",
            (
                current["doc_type"], current["open_type"],
                current["attachments_json"], case_id,
            ),
        )
        conn.execute(
            "INSERT INTO audit_log(case_id,actor,action,detail) VALUES(?,?,?,?)",
            (case_id, actor, "版本化文书定稿", f"定稿版本 {_as_document(row)['version']}"),
        )
        conn.commit()
        return _as_document(row)
    except Exception:
        conn.rollback()
        raise
