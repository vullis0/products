"""One-way, non-destructive migration from the two SQLite files to PostgreSQL."""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
from pathlib import Path

from . import db, postgres_db


_VECTOR_TABLES = {"law_chunks", "kb_chunks", "chunk_vectors"}
_TABLE_ORDER = [
    "cases",
    "case_items",
    "request_groups",
    "request_items",
    "workflow_invalidations",
    "case_documents",
    "structure_runs",
    "search_queries",
    "search_runs",
    "evidence_snapshots",
    "item_evidence_adoptions",
    "documents",
    "document_versions",
    "document_heads",
    "users",
    "kb_items",
    "public_info_sources",
    "public_info_documents",
    "public_info_sync_jobs",
    "regulation_clauses",
    "decision_rules",
    "audit_log",
    "verdict_log",
    "orgs",
    "sessions",
    "settings",
    "meta",
    "models",
    "roles",
    "risk_rules",
    "wenhao",
    "response_document_counters",
    "response_document_numbers",
    "place_names",
    "law_chunks",
    "kb_chunks",
    "chunk_vectors",
]
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _open_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"SQLite 文件不存在: {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def _count(conn, table: str) -> int:
    return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def _assert_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"非法数据库标识符: {value!r}")
    return value


def _source_map(app: sqlite3.Connection, vectors: sqlite3.Connection) -> dict[str, sqlite3.Connection]:
    app_tables = _tables(app)
    vector_tables = _tables(vectors)
    result: dict[str, sqlite3.Connection] = {}
    for table in _TABLE_ORDER:
        if table in _VECTOR_TABLES and table in vector_tables:
            result[table] = vectors
        elif table in app_tables:
            result[table] = app
    return result


def migrate(
    app_path: Path,
    vector_path: Path,
    database_url: str,
    *,
    batch_size: int = 500,
    dry_run: bool = False,
) -> dict[str, int]:
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    os.environ["YSGK_DATABASE_URL"] = database_url
    app = _open_readonly(app_path)
    vectors = _open_readonly(vector_path)
    target = None
    try:
        sources = _source_map(app, vectors)
        source_counts = {table: _count(source, table) for table, source in sources.items()}
        if dry_run:
            return source_counts

        target = postgres_db.raw_conn()
        postgres_db.initialize_schema(target, db.SCHEMA, db.VEC_SCHEMA)
        for table in sources:
            existing = target.execute(f'SELECT COUNT(*) FROM "{_assert_identifier(table)}"').fetchone()[0]
            if existing:
                raise RuntimeError(
                    f"目标 PostgreSQL 不是空库：{table} 已有 {existing} 条；迁移已拒绝覆盖"
                )

        copied: dict[str, int] = {}
        for table in _TABLE_ORDER:
            source = sources.get(table)
            if source is None:
                continue
            source_columns = _columns(source, table)
            target_columns = postgres_db.table_columns(target, table)
            missing = [column for column in source_columns if column not in target_columns]
            if missing:
                raise RuntimeError(f"目标表 {table} 缺少源列: {', '.join(missing)}")
            if not source_columns:
                continue
            quoted_columns = ",".join(f'"{_assert_identifier(column)}"' for column in source_columns)
            cursor = source.execute(f'SELECT {quoted_columns} FROM "{table}"')

            def source_rows():
                while True:
                    batch = cursor.fetchmany(batch_size)
                    if not batch:
                        return
                    for row in batch:
                        yield tuple(row[column] for column in source_columns)

            count = postgres_db.copy_rows(
                target,
                table,
                source_columns,
                source_rows(),
            )
            copied[table] = count
            print(f"[migrate] {table}: {count}", flush=True)

        postgres_db.reset_sequences(target)
        for table, expected in source_counts.items():
            actual = target.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            if actual != expected:
                raise RuntimeError(
                    f"迁移校验失败 {table}: 源 {expected}，目标 {actual}"
                )
        target.commit()
        return copied
    except Exception:
        if target is not None:
            target.rollback()
        raise
    finally:
        app.close()
        vectors.close()
        if target is not None:
            target.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="将现有 SQLite 数据无覆盖迁移到空 PostgreSQL")
    parser.add_argument("--app-db", type=Path, required=True)
    parser.add_argument("--vector-db", type=Path, required=True)
    parser.add_argument(
        "--database-url",
        default=os.getenv("YSGK_DATABASE_URL", ""),
        help="目标 PostgreSQL DSN；默认读取 YSGK_DATABASE_URL",
    )
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.database_url and not args.dry_run:
        parser.error("必须通过 --database-url 或 YSGK_DATABASE_URL 指定目标库")
    counts = migrate(
        args.app_db,
        args.vector_db,
        args.database_url,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
    )
    print(f"[migrate] 完成，共处理 {sum(counts.values())} 行，{len(counts)} 张表")


if __name__ == "__main__":
    main()
