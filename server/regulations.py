"""Load and validate the checked-in regulation dataset."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import storage

if TYPE_CHECKING:
    from .rag import RetrievalQuery


REGULATION_NAME = "中华人民共和国政府信息公开条例"
EFFECTIVE_VERSION = "2019-05-15"
EXPECTED_SOURCE_SHA256 = (
    "f05dc7ff7b82e155b466b0afe7d266b1a953afdddeb64a07be14bba04ffd2c96"
)
EXPECTED_STRUCTURE_SHA256 = (
    "278366503bd9c13d5f2b6edc2c09221572274ceb145f564bb397155e5d4de2fc"
)
EXPECTED_CONTENT_SHA256 = (
    "b1ff6b3ca610c24331617cae42f9671263c16ae837986d268619b9cad2b2c04b"
)
EXPECTED_CLAUSE_IDS = (
    "REG-1-P1",
    "REG-2-P1",
    "REG-3-P1",
    "REG-3-P2",
    "REG-3-P3",
    "REG-3-P4",
    "REG-4-P1",
    "REG-4-P2",
    "REG-4-1",
    "REG-4-2",
    "REG-4-3",
    "REG-4-4",
    "REG-4-5",
    "REG-5-P1",
    "REG-6-P1",
    "REG-6-P2",
    "REG-7-P1",
    "REG-8-P1",
    "REG-9-P1",
    "REG-10-P1",
    "REG-10-P2",
    "REG-10-P3",
    "REG-11-P1",
    "REG-11-P2",
    "REG-12-P1",
    "REG-12-P2",
    "REG-12-P3",
    "REG-13-P1",
    "REG-13-P2",
    "REG-14-P1",
    "REG-15-P1",
    "REG-16-P1",
    "REG-16-P2",
    "REG-17-P1",
    "REG-17-P2",
    "REG-17-P3",
    "REG-18-P1",
    "REG-19-P1",
    "REG-20-P1",
    "REG-20-1",
    "REG-20-2",
    "REG-20-3",
    "REG-20-4",
    "REG-20-5",
    "REG-20-6",
    "REG-20-7",
    "REG-20-8",
    "REG-20-9",
    "REG-20-10",
    "REG-20-11",
    "REG-20-12",
    "REG-20-13",
    "REG-20-14",
    "REG-20-15",
    "REG-21-P1",
    "REG-22-P1",
    "REG-23-P1",
    "REG-24-P1",
    "REG-25-P1",
    "REG-25-P2",
    "REG-25-P3",
    "REG-26-P1",
    "REG-27-P1",
    "REG-28-P1",
    "REG-29-P1",
    "REG-29-P2",
    "REG-29-1",
    "REG-29-2",
    "REG-29-3",
    "REG-30-P1",
    "REG-31-P1",
    "REG-31-1",
    "REG-31-2",
    "REG-31-3",
    "REG-32-P1",
    "REG-33-P1",
    "REG-33-P2",
    "REG-33-P3",
    "REG-34-P1",
    "REG-35-P1",
    "REG-36-P1",
    "REG-36-1",
    "REG-36-2",
    "REG-36-3",
    "REG-36-4",
    "REG-36-5",
    "REG-36-6",
    "REG-36-7",
    "REG-37-P1",
    "REG-38-P1",
    "REG-39-P1",
    "REG-39-P2",
    "REG-40-P1",
    "REG-41-P1",
    "REG-42-P1",
    "REG-42-P2",
    "REG-43-P1",
    "REG-44-P1",
    "REG-44-P2",
    "REG-45-P1",
    "REG-46-P1",
    "REG-47-P1",
    "REG-47-P2",
    "REG-48-P1",
    "REG-49-P1",
    "REG-49-P2",
    "REG-50-P1",
    "REG-50-1",
    "REG-50-2",
    "REG-50-3",
    "REG-50-4",
    "REG-50-5",
    "REG-50-P7",
    "REG-51-P1",
    "REG-52-P1",
    "REG-53-P1",
    "REG-53-1",
    "REG-53-2",
    "REG-53-3",
    "REG-54-P1",
    "REG-55-P1",
    "REG-55-P2",
    "REG-56-P1",
)

DATASET_PATH = (
    Path(__file__).resolve().parent
    / "data"
    / "regulations"
    / "gov_info_disclosure_2019.json"
)
SOURCE_DOCX_PATH = DATASET_PATH.with_name(
    "中华人民共和国政府信息公开条例_20190403.docx"
)
MANAGED_SOURCE_REF = "regulations/gov_info_disclosure_2019.docx"

# These three rows were inserted by the removed demo seed. The cleanup below is
# further constrained to metadata-only rows so a real uploaded document is kept.
LEGACY_DEMO_REGULATION_NAMES = (
    "中华人民共和国行政诉讼法",
    "中华人民共和国行政复议法",
    "中华人民共和国档案法",
)

RULE_VERSION = "regulation-2019-v1"
DECISION_RULE_SPECS = (
    ("WAITING_FACTS", [], [], []),
    (
        "ALREADY_PUBLISHED",
        [{"code": "EXACT_ACTIVE_PUBLICATION_FOUND", "value": "YES"}],
        ["REG-36-1"],
        ["公开类答复函"],
    ),
    (
        "PROVIDE_INFORMATION",
        [
            {"code": "AGENCY_MADE_OR_HOLDS", "value": "YES"},
            {"code": "INFORMATION_EXISTS", "value": "YES"},
        ],
        ["REG-36-2"],
        ["公开类答复函"],
    ),
    (
        "DENY_DISCLOSURE",
        [{"code": "CONTAINS_NON_PUBLIC_PART", "value": "YES"}],
        ["REG-36-3"],
        ["非公开类答复函"],
    ),
    (
        "NOT_EXIST",
        [
            {"code": "INTERNAL_SEARCH_COMPLETED", "value": "YES"},
            {"code": "INFORMATION_EXISTS", "value": "NO"},
        ],
        ["REG-36-4"],
        ["无法提供答复函"],
    ),
    (
        "NOT_RESPONSIBLE",
        [{"code": "AGENCY_RESPONSIBLE", "value": "NO"}],
        ["REG-36-5"],
        ["无法提供答复函"],
    ),
    (
        "SPECIAL_ACCESS",
        [{"code": "SPECIAL_ACCESS_PATH_CONFIRMED", "value": "YES"}],
        ["REG-36-7"],
        ["无法提供答复函"],
    ),
    (
        "PARTIAL_DISCLOSURE",
        [
            {"code": "CONTAINS_NON_PUBLIC_PART", "value": "YES"},
            {"code": "CAN_SEPARATE", "value": "YES"},
        ],
        ["REG-37-P1"],
        ["公开类答复函"],
    ),
    (
        "REQUIRES_PROCESSING",
        [{"code": "REQUIRES_NEW_PROCESSING", "value": "YES"}],
        ["REG-38-P1"],
        ["无法提供答复函"],
    ),
)

_DATASET_FIELDS = {
    "regulation_name",
    "effective_version",
    "source_filename",
    "source_sha256",
    "generated_at",
    "clauses",
}
_CLAUSE_FIELDS = {
    "clause_id",
    "regulation_name",
    "article_no",
    "paragraph_no",
    "item_no",
    "text",
    "status",
}


def stable_clause_id(article_no: int, paragraph_no: int, item_no: int | None) -> str:
    if item_no is not None:
        return f"REG-{article_no}-{item_no}"
    return f"REG-{article_no}-P{paragraph_no}"


def _canonical_sha256(records: list[list[Any]]) -> str:
    payload = json.dumps(
        records,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def clause_structure_sha256(clauses: list[dict[str, Any]]) -> str:
    records = [
        [
            clause["clause_id"],
            clause["article_no"],
            clause["paragraph_no"],
            clause["item_no"],
        ]
        for clause in clauses
    ]
    return _canonical_sha256(records)


def clause_content_sha256(clauses: list[dict[str, Any]]) -> str:
    records = [
        [
            clause["clause_id"],
            clause["article_no"],
            clause["paragraph_no"],
            clause["item_no"],
            " ".join(clause["text"].split()),
        ]
        for clause in clauses
    ]
    return _canonical_sha256(records)


def _require_exact_fields(
    value: dict[str, Any], expected: set[str], label: str
) -> None:
    if set(value) != expected:
        missing = sorted(expected - set(value))
        unexpected = sorted(set(value) - expected)
        raise ValueError(
            f"{label} fields are invalid; missing={missing}, unexpected={unexpected}"
        )


def validate_dataset(dataset: dict[str, Any]) -> None:
    if not isinstance(dataset, dict):
        raise ValueError("dataset must be an object")
    _require_exact_fields(dataset, _DATASET_FIELDS, "dataset")

    if dataset["regulation_name"] != REGULATION_NAME:
        raise ValueError("dataset contains a non-whitelisted regulation")
    if dataset["effective_version"] != EFFECTIVE_VERSION:
        raise ValueError("dataset has an unexpected effective version")
    if (
        not isinstance(dataset["source_filename"], str)
        or not dataset["source_filename"].strip()
    ):
        raise ValueError("dataset source filename is empty or invalid")
    if dataset["source_filename"] != SOURCE_DOCX_PATH.name:
        raise ValueError("dataset source filename does not match the bundled source")
    if dataset["source_sha256"] != EXPECTED_SOURCE_SHA256:
        raise ValueError("dataset source SHA-256 does not match the verified source")
    if not isinstance(dataset["generated_at"], str) or not dataset[
        "generated_at"
    ].strip():
        raise ValueError("dataset generation timestamp is empty or invalid")

    clauses = dataset["clauses"]
    if not isinstance(clauses, list) or not clauses:
        raise ValueError("dataset clauses are empty or invalid")

    clause_ids: list[str] = []
    article_numbers: set[int] = set()
    for index, clause in enumerate(clauses):
        if not isinstance(clause, dict):
            raise ValueError(f"clause at index {index} must be an object")
        _require_exact_fields(clause, _CLAUSE_FIELDS, f"clause at index {index}")

        clause_id = clause["clause_id"]
        article_no = clause["article_no"]
        paragraph_no = clause["paragraph_no"]
        item_no = clause["item_no"]

        if not isinstance(clause_id, str) or not clause_id:
            raise ValueError(f"clause at index {index} has an invalid ID")
        if clause["regulation_name"] != REGULATION_NAME:
            raise ValueError("clause contains a non-whitelisted regulation")
        if type(article_no) is not int or not 1 <= article_no <= 56:
            raise ValueError(f"clause {clause_id} has an invalid article number")
        if type(paragraph_no) is not int or paragraph_no < 1:
            raise ValueError(f"clause {clause_id} has an invalid paragraph number")
        if item_no is not None and (type(item_no) is not int or item_no < 1):
            raise ValueError(f"clause {clause_id} has an invalid item number")
        if not isinstance(clause["text"], str) or not clause["text"].strip():
            raise ValueError(f"clause {clause_id} has empty text")
        if clause["status"] != "ACTIVE":
            raise ValueError(f"clause {clause_id} is not active")

        expected_id = stable_clause_id(article_no, paragraph_no, item_no)
        if clause_id != expected_id:
            raise ValueError(f"clause {clause_id} has an invalid stable ID")
        clause_ids.append(clause_id)
        article_numbers.add(article_no)

    if len(clause_ids) != len(set(clause_ids)):
        raise ValueError("dataset contains duplicate clause IDs")
    if article_numbers != set(range(1, 57)):
        raise ValueError("dataset must contain articles 1 through 56 exactly")
    if tuple(clause_ids) != EXPECTED_CLAUSE_IDS:
        raise ValueError("dataset clause structure does not match the verified source")
    if clause_structure_sha256(clauses) != EXPECTED_STRUCTURE_SHA256:
        raise ValueError("dataset clause structure does not match the verified source")
    if clause_content_sha256(clauses) != EXPECTED_CONTENT_SHA256:
        raise ValueError("dataset clause content does not match the verified source")


def load_dataset(path: Path | str = DATASET_PATH) -> dict[str, Any]:
    dataset = json.loads(Path(path).read_text(encoding="utf-8"))
    validate_dataset(dataset)
    return dataset


def load_source_bytes(path: Path | str = SOURCE_DOCX_PATH) -> bytes:
    source_path = Path(path)
    try:
        payload = source_path.read_bytes()
    except FileNotFoundError as exc:
        raise RuntimeError(f"bundled regulation source is missing: {source_path}") from exc
    if hashlib.sha256(payload).hexdigest() != EXPECTED_SOURCE_SHA256:
        raise ValueError("bundled regulation source SHA-256 does not match the verified source")
    return payload


def _sync_managed_source() -> int:
    payload = load_source_bytes()
    try:
        current = storage.read_bytes(MANAGED_SOURCE_REF)
    except FileNotFoundError:
        current = None
    if current != payload:
        storage.write_bytes(MANAGED_SOURCE_REF, payload)
    return len(payload)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _chinese_number(number: int) -> str:
    digits = "零一二三四五六七八九"
    if number < 10:
        return digits[number]
    tens, units = divmod(number, 10)
    prefix = "十" if tens == 1 else digits[tens] + "十"
    return prefix + (digits[units] if units else "")


def clause_label(clause: dict[str, Any]) -> str:
    label = f"第{_chinese_number(clause['article_no'])}条"
    if clause["item_no"] is not None:
        label += f"第（{_chinese_number(clause['item_no'])}）项"
    elif clause["paragraph_no"] > 1:
        label += f"第{_chinese_number(clause['paragraph_no'])}款"
    return label


def _sync_clauses(conn, dataset: dict[str, Any]) -> int:
    desired = {clause["clause_id"]: clause for clause in dataset["clauses"]}
    existing = {
        row["clause_id"]: dict(row)
        for row in conn.execute("SELECT * FROM regulation_clauses").fetchall()
    }
    changed = 0
    for clause_id, clause in desired.items():
        values = (
            clause_id,
            REGULATION_NAME,
            clause["article_no"],
            clause["paragraph_no"],
            clause["item_no"],
            clause["text"],
            EFFECTIVE_VERSION,
            dataset["source_sha256"],
            "ACTIVE",
        )
        current = existing.get(clause_id)
        comparable = tuple(current.get(key) for key in (
            "clause_id", "regulation_name", "article_no", "paragraph_no", "item_no",
            "text", "effective_version", "source_hash", "status",
        )) if current else None
        if comparable == values:
            continue
        conn.execute(
            """INSERT INTO regulation_clauses(
                 clause_id,regulation_name,article_no,paragraph_no,item_no,text,
                 effective_version,source_hash,status
               ) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(clause_id) DO UPDATE SET
                 regulation_name=excluded.regulation_name,
                 article_no=excluded.article_no,
                 paragraph_no=excluded.paragraph_no,
                 item_no=excluded.item_no,
                 text=excluded.text,
                 effective_version=excluded.effective_version,
                 source_hash=excluded.source_hash,
                 status=excluded.status""",
            values,
        )
        changed += 1

    obsolete = [
        clause_id for clause_id, row in existing.items()
        if clause_id not in desired and row.get("status") != "RETIRED"
    ]
    for clause_id in obsolete:
        conn.execute(
            "UPDATE regulation_clauses SET status='RETIRED' WHERE clause_id=?",
            (clause_id,),
        )
    return changed + len(obsolete)


def _sync_decision_rules(conn) -> int:
    desired = {
        outcome: (
            _json(required_facts),
            _json(clause_ids),
            _json(document_types),
            RULE_VERSION,
            1,
        )
        for outcome, required_facts, clause_ids, document_types in DECISION_RULE_SPECS
    }
    existing = {
        row["outcome_code"]: tuple(row[key] for key in (
            "required_facts_json", "clause_ids_json", "allowed_document_types_json",
            "rule_version", "enabled",
        ))
        for row in conn.execute("SELECT * FROM decision_rules").fetchall()
    }
    changed = 0
    for outcome, values in desired.items():
        if existing.get(outcome) == values:
            continue
        conn.execute(
            """INSERT INTO decision_rules(
                 outcome_code,required_facts_json,clause_ids_json,
                 allowed_document_types_json,rule_version,enabled
               ) VALUES(?,?,?,?,?,?)
               ON CONFLICT(outcome_code) DO UPDATE SET
                 required_facts_json=excluded.required_facts_json,
                 clause_ids_json=excluded.clause_ids_json,
                 allowed_document_types_json=excluded.allowed_document_types_json,
                 rule_version=excluded.rule_version,
                 enabled=excluded.enabled""",
            (outcome, *values),
        )
        changed += 1
    obsolete = sorted(set(existing) - set(desired))
    for outcome in obsolete:
        conn.execute("DELETE FROM decision_rules WHERE outcome_code=?", (outcome,))
    return changed + len(obsolete)


def _sync_law_chunks(conn, dataset: dict[str, Any]) -> int:
    desired = {clause["clause_id"]: clause for clause in dataset["clauses"]}
    rows = [dict(row) for row in conn.execute("SELECT * FROM law_chunks").fetchall()]
    existing = {row["clause_id"]: row for row in rows if row.get("clause_id")}
    stale_ids = [
        row["id"] for row in rows
        if row.get("clause_id") not in desired or row.get("law") != REGULATION_NAME
    ]
    changed = 0
    for row_id in stale_ids:
        conn.execute(
            "DELETE FROM chunk_vectors WHERE source='law' AND ref_id=?", (row_id,)
        )
        conn.execute("DELETE FROM law_chunks WHERE id=?", (row_id,))
        changed += 1

    for clause_id, clause in desired.items():
        values = (
            clause_id,
            REGULATION_NAME,
            clause_label(clause),
            clause["article_no"],
            clause["paragraph_no"],
            clause["item_no"],
            clause_id,
            clause["text"],
        )
        current = existing.get(clause_id)
        comparable = tuple(current.get(key) for key in (
            "clause_id", "law", "article", "article_no", "paragraph_no", "item_no",
            "keywords", "text",
        )) if current and current["id"] not in stale_ids else None
        if comparable == values:
            continue
        if current and current["id"] not in stale_ids:
            conn.execute(
                """UPDATE law_chunks SET law=?,article=?,article_no=?,paragraph_no=?,
                     item_no=?,keywords=?,text=? WHERE clause_id=?""",
                (*values[1:], clause_id),
            )
            conn.execute(
                "DELETE FROM chunk_vectors WHERE source='law' AND ref_id=?",
                (current["id"],),
            )
        else:
            conn.execute(
                """INSERT INTO law_chunks(
                     clause_id,law,article,article_no,paragraph_no,item_no,keywords,text
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                values,
            )
        changed += 1

    orphaned = conn.execute(
        """DELETE FROM chunk_vectors WHERE source='law'
           AND ref_id NOT IN (SELECT id FROM law_chunks)"""
    ).rowcount
    return changed + max(0, orphaned)


def _remove_legacy_demo_catalog_items(conn) -> int:
    placeholders = ",".join("?" * len(LEGACY_DEMO_REGULATION_NAMES))
    rows = conn.execute(
        f"""SELECT id FROM kb_items
            WHERE kind='law' AND name IN ({placeholders})
              AND COALESCE(original_name,'')=''
              AND COALESCE(orig_file,'')=''
              AND file_size IS NULL
              AND uploaded_at IS NULL
              AND COALESCE(content_hash,'')=''""",
        LEGACY_DEMO_REGULATION_NAMES,
    ).fetchall()
    item_ids = [row["id"] for row in rows]
    if not item_ids:
        return 0

    item_placeholders = ",".join("?" * len(item_ids))
    chunk_rows = conn.execute(
        f"SELECT id FROM kb_chunks WHERE kb_id IN ({item_placeholders})",
        item_ids,
    ).fetchall()
    chunk_ids = [row["id"] for row in chunk_rows]
    if chunk_ids:
        from . import rag

        rag.delete_vectors(conn, "kb", chunk_ids)
        conn.execute(
            f"DELETE FROM kb_chunks WHERE id IN ({','.join('?' * len(chunk_ids))})",
            chunk_ids,
        )
    conn.execute(
        f"DELETE FROM kb_items WHERE id IN ({item_placeholders})", item_ids
    )
    return len(item_ids)


def _ensure_catalog_item(
    conn, dataset: dict[str, Any], source_size: int
) -> int:
    """Expose the bundled verified regulation as the canonical catalog item."""
    desired = (
        "国务院令第711号",
        "公开办理",
        "现行有效",
        "",
        dataset["effective_version"],
        dataset["source_sha256"],
        dataset["source_filename"],
        source_size,
        len(dataset["clauses"]),
        MANAGED_SOURCE_REF,
    )
    row = conn.execute(
        "SELECT * FROM kb_items WHERE kind='law' AND name=? ORDER BY id LIMIT 1",
        (REGULATION_NAME,),
    ).fetchone()
    if row is None:
        conn.execute(
            """INSERT INTO kb_items(
                 kind,name,meta,category,status,url,published_at,content_hash,
                 original_name,file_size,chunk_count,orig_file
               ) VALUES('law',?,?,?,?,?,?,?,?,?,?,?)""",
            (REGULATION_NAME, *desired),
        )
        return 1

    current = tuple(
        row[key]
        for key in (
            "meta",
            "category",
            "status",
            "url",
            "published_at",
            "content_hash",
            "original_name",
            "file_size",
            "chunk_count",
            "orig_file",
        )
    )
    if current == desired:
        return 0
    conn.execute(
        """UPDATE kb_items SET
             meta=?,category=?,status=?,url=?,published_at=?,content_hash=?,
             original_name=?,file_size=?,chunk_count=?,orig_file=?
           WHERE id=?""",
        (*desired, row["id"]),
    )
    return 1


def sync(conn) -> int:
    """Synchronize the verified regulation into main and vector stores atomically."""
    from . import db

    dataset = load_dataset()
    source_size = _sync_managed_source()
    db.attach_vectors(conn)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        changed = _sync_clauses(conn, dataset)
        changed += _sync_decision_rules(conn)
        changed += _sync_law_chunks(conn, dataset)
        changed += _remove_legacy_demo_catalog_items(conn)
        changed += _ensure_catalog_item(conn, dataset, source_size)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    if changed:
        from . import rag
        rag.clear_cache("law")
    return changed


def retrieve(
    conn, query: str | RetrievalQuery, k: int = 3
) -> list[dict[str, Any]]:
    """Retrieve only verified clauses from the trusted regulation index."""
    from . import rag

    return rag.retrieve(conn, query, k=k)
