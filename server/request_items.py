"""Versioned parent/child request structure for the evidence-first workflow."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from typing import Any, Iterator


BACKFILL_VERSION = "legacy-backfill-v1"


class RequestItemError(ValueError):
    pass


class InvalidStructure(RequestItemError):
    pass


class CaseNotFound(RequestItemError):
    pass


def display_request_text(
    raw_quote: Any,
    *,
    source_label: Any = "",
    group_raw_text: Any = "",
) -> str:
    """Remove a proven structural list label while preserving the source quote."""
    text = str(raw_quote or "").strip()
    label = str(source_label or "").strip()
    group_text = str(group_raw_text or "").strip()
    compact = lambda value: "".join(value.split())
    compact_text = compact(text)
    compact_label = compact(label)
    compact_group = compact(group_text)
    if (
        compact_label
        and text.startswith(label)
        and compact_text.startswith(compact_label)
        and compact_group.startswith(compact_text)
        and not compact_group.startswith(f"{compact_label}{compact_text}")
    ):
        return text[len(label):].lstrip()
    return text


class VersionConflict(RequestItemError):
    def __init__(self, expected_version: int, current_version: int):
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"结构版本冲突：期望 {expected_version}，当前 {current_version}"
        )


@contextmanager
def _write_transaction(conn) -> Iterator[None]:
    if conn.in_transaction:
        name = f"request_items_{uuid.uuid4().hex}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield
            conn.execute(f"RELEASE SAVEPOINT {name}")
        except Exception:
            conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
            conn.execute(f"RELEASE SAVEPOINT {name}")
            raise
        return

    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _new_id() -> str:
    return str(uuid.uuid4())


def _required_text(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise InvalidStructure(f"{label}不能为空")
    return text


def _optional_text(value: Any) -> str:
    return str(value or "").strip()


def _optional_int(value: Any, label: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise InvalidStructure(f"{label}必须是整数")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidStructure(f"{label}必须是整数") from exc


def _optional_float(value: Any, label: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise InvalidStructure(f"{label}必须是数字")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidStructure(f"{label}必须是数字") from exc


def _ambiguity_json(value: Any) -> str:
    if value is None or value == "":
        value = {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise InvalidStructure("歧义信息必须是有效 JSON") from exc
    if not isinstance(value, (dict, list)):
        raise InvalidStructure("歧义信息必须是对象或数组")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _string_list_json(value: Any, label: str) -> str:
    if value is None or value == "":
        value = []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise InvalidStructure(f"{label}必须是有效 JSON") from exc
    if not isinstance(value, list):
        raise InvalidStructure(f"{label}必须是数组")
    normalized = list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))


def _validate_span(page_no: int | None, start: int | None, end: int | None) -> None:
    if page_no is not None and page_no < 1:
        raise InvalidStructure("页码必须大于等于 1")
    if start is not None and start < 0:
        raise InvalidStructure("原文起始位置不能小于 0")
    if end is not None and end < 0:
        raise InvalidStructure("原文结束位置不能小于 0")
    if start is not None and end is not None and end < start:
        raise InvalidStructure("原文结束位置不能早于起始位置")


def _validate_orders(values: list[int]) -> None:
    if values != list(range(1, len(values) + 1)):
        raise InvalidStructure("顺序必须从 1 连续编号")


def _normalize_item(raw: dict[str, Any], fallback_order: int) -> dict[str, Any]:
    order = _optional_int(raw.get("item_order", fallback_order), "子项顺序")
    if order is None:
        order = fallback_order
    page_no = _optional_int(raw.get("page_no"), "子项页码")
    span_start = _optional_int(raw.get("span_start"), "子项原文起始位置")
    span_end = _optional_int(raw.get("span_end"), "子项原文结束位置")
    _validate_span(page_no, span_start, span_end)
    quote = _required_text(raw.get("raw_quote"), "申请子项原文")
    normalized = _optional_text(raw.get("normalized_request")) or quote
    item_id = _optional_text(raw.get("id")) or _new_id()
    return {
        "id": item_id,
        "item_order": order,
        "raw_quote": quote,
        "normalized_request": normalized,
        "requested_object": _optional_text(raw.get("requested_object")),
        "requested_form": _optional_text(raw.get("requested_form")),
        "time_range": _optional_text(raw.get("time_range")),
        "agency_hint": _optional_text(raw.get("agency_hint")),
        "location_hint": _optional_text(raw.get("location_hint")),
        "document_number": _optional_text(raw.get("document_number")),
        "page_no": page_no,
        "span_start": span_start,
        "span_end": span_end,
        "split_reason": _optional_text(raw.get("split_reason")),
        "split_confidence": _optional_float(
            raw.get("split_confidence"), "拆分置信度"
        ),
        "ambiguity_json": _ambiguity_json(raw.get("ambiguity_json")),
        "context_refs_json": _string_list_json(
            raw.get("context_refs", raw.get("context_refs_json")), "上下文引用"
        ),
    }


def _normalize_groups(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(groups, list) or not groups:
        raise InvalidStructure("申请结构至少一个父项")
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(groups, 1):
        if not isinstance(raw, dict):
            raise InvalidStructure("父项必须是对象")
        items = raw.get("items")
        if not isinstance(items, list) or not items:
            raise InvalidStructure("每个父项至少一个子项")
        order = _optional_int(raw.get("source_order", index), "父项顺序")
        if order is None:
            order = index
        page_no = _optional_int(raw.get("page_no"), "父项页码")
        span_start = _optional_int(raw.get("span_start"), "父项原文起始位置")
        span_end = _optional_int(raw.get("span_end"), "父项原文结束位置")
        _validate_span(page_no, span_start, span_end)
        raw_text = _required_text(raw.get("raw_text"), "申请父项原文")
        group = {
            "id": _optional_text(raw.get("id")) or _new_id(),
            "source_document_id": _optional_text(raw.get("source_document_id")) or None,
            "source_label": _optional_text(raw.get("source_label")) or f"申请事项{order}",
            "source_order": order,
            "raw_text": raw_text,
            "normalized_text": _optional_text(raw.get("normalized_text")) or raw_text,
            "page_no": page_no,
            "span_start": span_start,
            "span_end": span_end,
            "extract_version": _optional_text(raw.get("extract_version")),
            "items": [_normalize_item(item, n) for n, item in enumerate(items, 1)],
        }
        _validate_orders([item["item_order"] for item in group["items"]])
        if len({item["id"] for item in group["items"]}) != len(group["items"]):
            raise InvalidStructure("子项 ID 不能重复")
        normalized.append(group)
    _validate_orders([group["source_order"] for group in normalized])
    if len({group["id"] for group in normalized}) != len(normalized):
        raise InvalidStructure("父项 ID 不能重复")
    all_item_ids = [item["id"] for group in normalized for item in group["items"]]
    if len(set(all_item_ids)) != len(all_item_ids):
        raise InvalidStructure("子项 ID 不能跨父项重复")
    return normalized


def normalize_structure(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize an external structure before any case write occurs."""
    return _normalize_groups(groups)


def _insert_group(
    conn,
    case_id: str,
    group: dict[str, Any],
    version: int = 1,
    confirmed_by: str | None = None,
    confirmed_at: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO request_groups(
             id,case_id,source_document_id,source_label,source_order,raw_text,
             normalized_text,page_no,span_start,span_end,extract_version,
             confirmed_by,confirmed_at,version,is_current
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (
            group["id"], case_id, group["source_document_id"], group["source_label"],
            group["source_order"], group["raw_text"], group["normalized_text"],
            group["page_no"], group["span_start"], group["span_end"],
            group["extract_version"], confirmed_by, confirmed_at, version,
        ),
    )


def _insert_item(
    conn,
    case_id: str,
    group_id: str,
    item: dict[str, Any],
    version: int = 1,
    state: str = "EXTRACTED",
) -> None:
    conn.execute(
        """INSERT INTO request_items(
             id,case_id,group_id,item_order,raw_quote,normalized_request,
             requested_object,requested_form,time_range,agency_hint,location_hint,
             document_number,page_no,span_start,span_end,split_reason,
             split_confidence,ambiguity_json,context_refs_json,version,state,is_current
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (
            item["id"], case_id, group_id, item["item_order"], item["raw_quote"],
            item["normalized_request"], item["requested_object"],
            item["requested_form"], item["time_range"], item["agency_hint"],
            item["location_hint"], item["document_number"], item["page_no"],
            item["span_start"], item["span_end"], item["split_reason"],
            item["split_confidence"], item["ambiguity_json"],
            item["context_refs_json"], version, state,
        ),
    )


def _current_rows(conn, case_id: str) -> tuple[dict[str, dict], dict[str, dict]]:
    groups = {
        row["id"]: dict(row)
        for row in conn.execute(
            "SELECT * FROM request_groups WHERE case_id=? AND is_current=1",
            (case_id,),
        ).fetchall()
    }
    items = {
        row["id"]: dict(row)
        for row in conn.execute(
            "SELECT * FROM request_items WHERE case_id=? AND is_current=1",
            (case_id,),
        ).fetchall()
    }
    return groups, items


_GROUP_FIELDS = (
    "source_document_id", "source_label", "source_order", "raw_text",
    "normalized_text", "page_no", "span_start", "span_end", "extract_version",
)
_ITEM_FIELDS = (
    "item_order", "raw_quote", "normalized_request", "requested_object",
    "requested_form", "time_range", "agency_hint", "location_hint",
    "document_number", "page_no", "span_start", "span_end", "split_reason",
    "split_confidence", "ambiguity_json", "context_refs_json",
)


def _same(row: dict[str, Any], value: dict[str, Any], fields: tuple[str, ...]) -> bool:
    return all(row.get(field) == value.get(field) for field in fields)


def _next_version(conn, table: str, stable_id: str) -> int:
    row = conn.execute(
        f"SELECT COALESCE(MAX(version),0) FROM {table} WHERE id=?", (stable_id,)
    ).fetchone()
    return row[0] + 1


def _invalidate(
    conn,
    case_id: str,
    item_id: str | None,
    reason: str,
    source_version: int,
    actor: str,
    scope: str = "STRUCTURE",
) -> None:
    conn.execute(
        """INSERT INTO workflow_invalidations(
             id,case_id,item_id,scope,reason,source_version,actor
           ) VALUES(?,?,?,?,?,?,?)""",
        (_new_id(), case_id, item_id, scope, reason, source_version, actor),
    )


def backfill(conn, case_id: str | None = None) -> int:
    params: tuple[Any, ...] = ()
    where = ""
    if case_id is not None:
        where = "WHERE id=?"
        params = (case_id,)
    cases = conn.execute(
        f"SELECT id,content FROM cases {where} ORDER BY created_at,id", params
    ).fetchall()
    if case_id is not None and not cases:
        raise CaseNotFound(f"案件不存在：{case_id}")

    migrated = 0
    with _write_transaction(conn):
        for case in cases:
            exists = conn.execute(
                "SELECT 1 FROM request_groups WHERE case_id=? AND is_current=1 LIMIT 1",
                (case["id"],),
            ).fetchone()
            if exists:
                continue
            content = _required_text(case["content"], "申请内容")
            legacy = conn.execute(
                "SELECT no,text FROM case_items WHERE case_id=? ORDER BY no,id",
                (case["id"],),
            ).fetchall()
            raw_group = {
                "source_label": "历史申请" if legacy else "申请事项一",
                "source_order": 1,
                "raw_text": content,
                "normalized_text": content,
                "extract_version": BACKFILL_VERSION,
                "items": [
                    {"item_order": row["no"], "raw_quote": row["text"]}
                    for row in legacy
                ] if legacy else [{"item_order": 1, "raw_quote": content}],
            }
            group = _normalize_groups([raw_group])[0]
            _insert_group(conn, case["id"], group)
            for item in group["items"]:
                _insert_item(conn, case["id"], group["id"], item)
            conn.execute(
                "UPDATE cases SET workflow_migration_state='SHADOW_BACKFILLED' WHERE id=?",
                (case["id"],),
            )
            migrated += 1
    return migrated


def _row_group(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "source_document_id": row["source_document_id"],
        "source_label": row["source_label"],
        "source_order": row["source_order"],
        "raw_text": row["raw_text"],
        "normalized_text": row["normalized_text"],
        "page_no": row["page_no"],
        "span_start": row["span_start"],
        "span_end": row["span_end"],
        "extract_version": row["extract_version"],
        "confirmed_by": row["confirmed_by"],
        "confirmed_at": row["confirmed_at"],
        "version": row["version"],
        "items": [],
    }


def _row_item(row: dict[str, Any]) -> dict[str, Any]:
    result = {"id": row["id"]}
    for field in _ITEM_FIELDS:
        result[field] = row[field]
    result["ambiguity_json"] = json.loads(result["ambiguity_json"] or "{}")
    result["context_refs"] = json.loads(result.pop("context_refs_json") or "[]")
    result["version"] = row["version"]
    result["state"] = row["state"]
    return result


def get_structure(conn, case_id: str) -> dict[str, Any]:
    case = conn.execute(
        "SELECT id,workflow_version,workflow_migration_state FROM cases WHERE id=?",
        (case_id,),
    ).fetchone()
    if not case:
        raise CaseNotFound(f"案件不存在：{case_id}")
    group_rows, item_rows = _current_rows(conn, case_id)
    groups = [_row_group(row) for row in group_rows.values()]
    groups.sort(key=lambda group: group["source_order"])
    by_id = {group["id"]: group for group in groups}
    for row in item_rows.values():
        group = by_id.get(row["group_id"])
        if group is not None:
            group["items"].append(_row_item(row))
    for group in groups:
        group["items"].sort(key=lambda item: item["item_order"])
    confirmed = bool(groups) and all(
        group["confirmed_at"]
        and group["items"]
        and all(item["state"] != "EXTRACTED" for item in group["items"])
        for group in groups
    )
    return {
        "case_id": case["id"],
        "version": case["workflow_version"],
        "confirmed": confirmed,
        "migration_state": case["workflow_migration_state"],
        "groups": groups,
    }


def _assert_ids_belong_to_case(
    conn, case_id: str, table: str, ids: set[str], label: str
) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT DISTINCT id,case_id FROM {table} WHERE id IN ({placeholders})",
        tuple(ids),
    ).fetchall()
    foreign = [row["id"] for row in rows if row["case_id"] != case_id]
    if foreign:
        raise InvalidStructure(f"{label}不属于当前案件")


def save_structure(
    conn,
    case_id: str,
    expected_version: int,
    groups: list[dict[str, Any]],
    actor: str,
) -> dict[str, Any]:
    normalized = _normalize_groups(groups)
    actor = _required_text(actor, "操作人")
    with _write_transaction(conn):
        case = conn.execute(
            "SELECT workflow_version FROM cases WHERE id=?", (case_id,)
        ).fetchone()
        if not case:
            raise CaseNotFound(f"案件不存在：{case_id}")
        current_version = case["workflow_version"]
        if expected_version != current_version:
            raise VersionConflict(expected_version, current_version)

        current_groups, current_items = _current_rows(conn, case_id)
        payload_group_ids = {group["id"] for group in normalized}
        payload_item_ids = {
            item["id"] for group in normalized for item in group["items"]
        }
        _assert_ids_belong_to_case(
            conn, case_id, "request_groups", payload_group_ids, "父项"
        )
        _assert_ids_belong_to_case(
            conn, case_id, "request_items", payload_item_ids, "子项"
        )

        changed_groups = {
            group["id"]
            for group in normalized
            if group["id"] not in current_groups
            or not _same(current_groups[group["id"]], group, _GROUP_FIELDS)
        }
        removed_groups = set(current_groups) - payload_group_ids
        desired_items = {
            item["id"]: (group["id"], item)
            for group in normalized
            for item in group["items"]
        }
        changed_items = {
            item_id
            for item_id, (group_id, item) in desired_items.items()
            if item_id not in current_items
            or current_items[item_id]["group_id"] != group_id
            or not _same(current_items[item_id], item, _ITEM_FIELDS)
        }
        removed_items = set(current_items) - payload_item_ids
        groups_with_item_changes = {
            desired_items[item_id][0]
            for item_id in changed_items
            if item_id in desired_items
        }
        groups_with_item_changes.update(
            current_items[item_id]["group_id"]
            for item_id in changed_items | removed_items
            if item_id in current_items
        )
        changed_groups.update(
            group_id
            for group_id in groups_with_item_changes
            if group_id in current_groups
        )
        affected_by_group = {
            item_id
            for item_id, row in current_items.items()
            if row["group_id"] in changed_groups | removed_groups
        }
        changed = bool(changed_groups or removed_groups or changed_items or removed_items)
        if not changed:
            return get_structure(conn, case_id)

        groups_by_id = {group["id"]: group for group in normalized}
        for group_id in changed_groups | removed_groups:
            previous = current_groups.get(group_id)
            if previous:
                conn.execute(
                    "UPDATE request_groups SET is_current=0 WHERE id=? AND is_current=1",
                    (group_id,),
                )
        for group_id in changed_groups:
            if group_id in groups_by_id:
                _insert_group(
                    conn,
                    case_id,
                    groups_by_id[group_id],
                    _next_version(conn, "request_groups", group_id),
                )

        item_ids_to_replace = changed_items | removed_items | affected_by_group
        for item_id in item_ids_to_replace:
            previous = current_items.get(item_id)
            if previous:
                conn.execute(
                    "UPDATE request_items SET is_current=0 WHERE id=? AND is_current=1",
                    (item_id,),
                )
                reason = (
                    "申请父项结构已修改"
                    if previous["group_id"] in changed_groups | removed_groups
                    and item_id not in changed_items
                    else "申请子项结构已修改"
                )
                _invalidate(
                    conn, case_id, item_id, reason, previous["version"], actor
                )
        for item_id in item_ids_to_replace:
            desired = desired_items.get(item_id)
            if desired:
                group_id, item = desired
                _insert_item(
                    conn,
                    case_id,
                    group_id,
                    item,
                    _next_version(conn, "request_items", item_id),
                )

        conn.execute(
            """UPDATE cases SET workflow_version=workflow_version+1,
                 workflow_migration_state='SHADOW_EDITED',
                 updated_at=datetime('now','localtime') WHERE id=?""",
            (case_id,),
        )
    return get_structure(conn, case_id)


def confirm_structure(conn, case_id: str, actor: str) -> dict[str, Any]:
    actor = _required_text(actor, "操作人")
    with _write_transaction(conn):
        case = conn.execute(
            "SELECT workflow_version FROM cases WHERE id=?", (case_id,)
        ).fetchone()
        if not case:
            raise CaseNotFound(f"案件不存在：{case_id}")
        current_groups, current_items = _current_rows(conn, case_id)
        if not current_groups:
            raise InvalidStructure("申请结构至少一个父项")
        if not current_items:
            raise InvalidStructure("申请结构至少一个子项")

        groups = sorted(current_groups.values(), key=lambda row: row["source_order"])
        _validate_orders([row["source_order"] for row in groups])
        items_by_group: dict[str, list[dict[str, Any]]] = {
            group["id"]: [] for group in groups
        }
        for item in current_items.values():
            if item["group_id"] not in items_by_group:
                raise InvalidStructure("子项关联了无效父项")
            items_by_group[item["group_id"]].append(item)
        for group in groups:
            items = sorted(
                items_by_group[group["id"]], key=lambda row: row["item_order"]
            )
            if not items:
                raise InvalidStructure("每个父项至少一个子项")
            _validate_orders([row["item_order"] for row in items])

        already_confirmed = all(group["confirmed_at"] for group in groups) and all(
            item["state"] == "STRUCTURE_CONFIRMED"
            for item in current_items.values()
        )
        if already_confirmed:
            return get_structure(conn, case_id)
        invalid_states = sorted(
            {
                item["state"]
                for item in current_items.values()
                if item["state"] != "EXTRACTED"
            }
        )
        if invalid_states:
            raise InvalidStructure(
                "只有处于 EXTRACTED 状态的子项可以确认结构"
            )

        now = conn.execute("SELECT datetime('now','localtime')").fetchone()[0]
        conn.execute(
            "UPDATE request_groups SET is_current=0 WHERE case_id=? AND is_current=1",
            (case_id,),
        )
        for group in groups:
            _insert_group(
                conn,
                case_id,
                group,
                _next_version(conn, "request_groups", group["id"]),
                confirmed_by=actor,
                confirmed_at=now,
            )

        conn.execute(
            "UPDATE request_items SET is_current=0 WHERE case_id=? AND is_current=1",
            (case_id,),
        )
        for item in current_items.values():
            _insert_item(
                conn,
                case_id,
                item["group_id"],
                item,
                _next_version(conn, "request_items", item["id"]),
                state="STRUCTURE_CONFIRMED",
            )
        conn.execute(
            """UPDATE cases SET workflow_version=workflow_version+1,
                 workflow_migration_state='STRUCTURE_CONFIRMED',
                 updated_at=datetime('now','localtime') WHERE id=?""",
            (case_id,),
        )
    return get_structure(conn, case_id)


def current_item(conn, item_id: str, case_id: str | None = None) -> dict[str, Any]:
    sql = "SELECT * FROM request_items WHERE id=? AND is_current=1"
    params: tuple[Any, ...] = (item_id,)
    if case_id is not None:
        sql += " AND case_id=?"
        params = (item_id, case_id)
    row = conn.execute(sql, params).fetchone()
    if not row:
        raise CaseNotFound("申请子项不存在")
    return dict(row)


def transition_item_state(
    conn,
    item_id: str,
    expected_version: int,
    state: str,
    actor: str,
    *,
    reason: str = "",
    scope: str = "WORKFLOW",
    force: bool = False,
) -> dict[str, Any]:
    actor = _required_text(actor, "操作人")
    state = _required_text(state, "子项状态")
    with _write_transaction(conn):
        item = current_item(conn, item_id)
        if item["version"] != expected_version:
            raise VersionConflict(expected_version, item["version"])
        if item["state"] == state and not force:
            return item
        conn.execute(
            "UPDATE request_items SET is_current=0 WHERE id=? AND is_current=1",
            (item_id,),
        )
        _insert_item(
            conn,
            item["case_id"],
            item["group_id"],
            item,
            _next_version(conn, "request_items", item_id),
            state=state,
        )
        if reason:
            _invalidate(
                conn,
                item["case_id"],
                item_id,
                reason,
                item["version"],
                actor,
                scope=scope,
            )
        conn.execute(
            """UPDATE cases SET workflow_version=workflow_version+1,
                 updated_at=datetime('now','localtime') WHERE id=?""",
            (item["case_id"],),
        )
    return current_item(conn, item_id)
