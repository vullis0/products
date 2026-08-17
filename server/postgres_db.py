"""PostgreSQL adapter preserving the small sqlite-like interface used by server.db."""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

try:
    import psycopg
    from psycopg import errors
except ImportError as exc:  # pragma: no cover - exercised by startup validation
    raise RuntimeError(
        "PostgreSQL 模式需要安装 psycopg[binary]，请先安装项目依赖"
    ) from exc


IntegrityError = psycopg.IntegrityError
OperationalError = psycopg.OperationalError

_THREAD_LEASE = threading.local()
_CONNECTIONS: dict[int, "Connection"] = {}
_CONNECTIONS_LOCK = threading.RLock()
_NOW_SQL = "to_char(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')"
_SERIAL_KEYS = {
    "case_items": "id",
    "item_evidence_adoptions": "seq",
    "documents": "id",
    "kb_items": "id",
    "shared_material_projects": "id",
    "public_info_sources": "id",
    "public_info_documents": "id",
    "audit_log": "id",
    "verdict_log": "id",
    "orgs": "id",
    "models": "id",
    "roles": "id",
    "risk_rules": "id",
    "wenhao": "id",
    "place_names": "id",
    "law_chunks": "id",
    "kb_chunks": "id",
    "chunk_vectors": "id",
}


class CompatRow(Mapping[str, Any]):
    """A row that supports both sqlite Row access styles and ``dict(row)``."""

    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]):
        self._columns = tuple(columns)
        self._values = tuple(values)
        self._index = {name: index for index, name in enumerate(self._columns)}

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._index[key]]

    def __iter__(self) -> Iterator[str]:
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)

    def keys(self):
        return self._columns


def _row_factory(cursor):
    columns = tuple(column.name for column in (cursor.description or ()))

    def make_row(values):
        return CompatRow(columns, values)

    return make_row


def _database_url() -> str:
    value = os.getenv("YSGK_DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("PostgreSQL 模式必须配置 YSGK_DATABASE_URL")
    return value


def _pool_size() -> int:
    default = "4" if os.getenv("YSGK_RUNTIME_ROLE", "").strip() == "local-dev" else "8"
    raw = os.getenv("YSGK_DB_POOL_SIZE", "").strip() or default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError("YSGK_DB_POOL_SIZE 必须是正整数") from exc
    if value < 1:
        raise RuntimeError("YSGK_DB_POOL_SIZE 必须是正整数")
    return value


def _pool_timeout() -> float:
    raw = os.getenv("YSGK_DB_POOL_TIMEOUT", "10").strip() or "10"
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError("YSGK_DB_POOL_TIMEOUT 必须是正数") from exc
    if value <= 0:
        raise RuntimeError("YSGK_DB_POOL_TIMEOUT 必须是正数")
    return value


def _replace_qmarks(sql: str) -> str:
    """Translate DB-API qmark placeholders without touching quoted literals/comments."""
    result: list[str] = []
    percent_marker = "\x00YSGK_PERCENT\x00"
    replaced_placeholder = False
    index = 0
    state = "plain"
    while index < len(sql):
        char = sql[index]
        nxt = sql[index + 1] if index + 1 < len(sql) else ""
        if state == "plain":
            if char == "'":
                state = "single"
            elif char == '"':
                state = "double"
            elif char == "-" and nxt == "-":
                state = "line_comment"
            elif char == "/" and nxt == "*":
                state = "block_comment"
            elif char == "?":
                result.append("%s")
                replaced_placeholder = True
                index += 1
                continue
        elif state == "single":
            if char == "'" and nxt == "'":
                result.extend((char, nxt))
                index += 2
                continue
            if char == "'":
                state = "plain"
        elif state == "double":
            if char == '"' and nxt == '"':
                result.extend((char, nxt))
                index += 2
                continue
            if char == '"':
                state = "plain"
        elif state == "line_comment" and char == "\n":
            state = "plain"
        elif state == "block_comment" and char == "*" and nxt == "/":
            result.extend((char, nxt))
            index += 2
            state = "plain"
            continue
        result.append(percent_marker if char == "%" else char)
        index += 1
    rendered = "".join(result)
    return rendered.replace(percent_marker, "%%" if replaced_placeholder else "%")


def translate_sql(sql: str) -> str:
    translated = sql.strip()
    if translated.upper() == "BEGIN IMMEDIATE":
        return "BEGIN"
    translated = re.sub(
        r"datetime\(\s*'now'\s*,\s*'localtime'\s*\)",
        _NOW_SQL,
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"last_insert_rowid\(\)",
        "lastval()",
        translated,
        flags=re.IGNORECASE,
    )
    return _replace_qmarks(translated)


def _insert_returning(sql: str) -> tuple[str, str | None]:
    if re.search(r"\bRETURNING\b", sql, flags=re.IGNORECASE):
        return sql, None
    match = re.match(
        r"\s*INSERT\s+INTO\s+(?:\w+\.)?[\"']?([A-Za-z_][A-Za-z0-9_]*)",
        sql,
        flags=re.IGNORECASE,
    )
    if not match:
        return sql, None
    key = _SERIAL_KEYS.get(match.group(1).lower())
    if not key:
        return sql, None
    return f"{sql.rstrip().rstrip(';')} RETURNING {key}", key


class Cursor:
    def __init__(self, cursor, *, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)


class NoopCursor:
    lastrowid = None
    rowcount = -1

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())


class _Lease:
    __slots__ = ("raw", "references", "active", "generation")

    def __init__(self, raw, generation: int):
        self.raw = raw
        self.references = 1
        self.active = True
        self.generation = generation


def _raw_closed(raw) -> bool:
    return bool(getattr(raw, "closed", False))


def _close_raw(raw) -> None:
    try:
        raw.close()
    except Exception:
        pass


def _open_raw_connection():
    raw = psycopg.connect(
        _database_url(),
        row_factory=_row_factory,
        connect_timeout=int(os.getenv("YSGK_DB_CONNECT_TIMEOUT", "10")),
        application_name=os.getenv("YSGK_DB_APPLICATION_NAME", "ysgk"),
    )
    try:
        raw.execute("SET TIME ZONE 'Asia/Shanghai'")
        raw.commit()
    except Exception:
        _close_raw(raw)
        raise
    return raw


def _validate_raw_connection(raw) -> None:
    raw.rollback()
    raw.execute("SELECT 1")
    raw.rollback()


class _ConnectionPool:
    """Small bounded pool that preserves same-thread nested connection reuse."""

    def __init__(self):
        self._condition = threading.Condition(threading.RLock())
        self._idle: list[Any] = []
        self._leased: dict[int, _Lease] = {}
        self._open_count = 0
        self._generation = 0

    def borrow(self) -> _Lease:
        current = getattr(_THREAD_LEASE, "lease", None)
        if current is not None:
            with self._condition:
                if current.active and current.generation == self._generation:
                    current.references += 1
                    return current
            _THREAD_LEASE.lease = None

        deadline = time.monotonic() + _pool_timeout()
        while True:
            raw = None
            create = False
            with self._condition:
                while self._idle:
                    candidate = self._idle.pop()
                    if _raw_closed(candidate):
                        self._open_count -= 1
                        continue
                    raw = candidate
                    break

                generation = self._generation
                if raw is None and self._open_count < _pool_size():
                    self._open_count += 1
                    create = True
                elif raw is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OperationalError(
                            f"数据库连接池在 {_pool_timeout():g} 秒内没有可用连接"
                        )
                    self._condition.wait(remaining)
                    continue

            if create:
                try:
                    raw = _open_raw_connection()
                except Exception:
                    with self._condition:
                        if generation == self._generation:
                            self._open_count -= 1
                        self._condition.notify_all()
                    raise

            assert raw is not None
            try:
                _validate_raw_connection(raw)
            except Exception:
                _close_raw(raw)
                with self._condition:
                    if generation == self._generation:
                        self._open_count -= 1
                    self._condition.notify_all()
                if time.monotonic() >= deadline:
                    raise
                continue

            with self._condition:
                if generation != self._generation:
                    stale = True
                else:
                    stale = False
                    lease = _Lease(raw, generation)
                    self._leased[id(lease)] = lease
            if stale:
                _close_raw(raw)
                continue

            _THREAD_LEASE.lease = lease
            return lease

    def release(self, lease: _Lease) -> None:
        with self._condition:
            if not lease.active:
                return
            lease.references -= 1
            if lease.references > 0:
                return
            lease.active = False
            self._leased.pop(id(lease), None)

        if getattr(_THREAD_LEASE, "lease", None) is lease:
            _THREAD_LEASE.lease = None

        reusable = lease.generation == self._generation
        if reusable:
            try:
                lease.raw.rollback()
            except Exception:
                reusable = False
        reusable = reusable and not _raw_closed(lease.raw)

        with self._condition:
            if reusable and lease.generation == self._generation:
                self._idle.append(lease.raw)
                close_raw = False
            else:
                if lease.generation == self._generation:
                    self._open_count -= 1
                close_raw = True
            self._condition.notify_all()
        if close_raw:
            _close_raw(lease.raw)

    def discard(self, lease: _Lease) -> None:
        with self._condition:
            if not lease.active:
                return
            lease.active = False
            self._leased.pop(id(lease), None)
            if lease.generation == self._generation:
                self._open_count -= 1
            self._condition.notify_all()
        if getattr(_THREAD_LEASE, "lease", None) is lease:
            _THREAD_LEASE.lease = None
        _close_raw(lease.raw)

    def close_all(self) -> None:
        with self._condition:
            self._generation += 1
            raw_connections = self._idle + [lease.raw for lease in self._leased.values()]
            for lease in self._leased.values():
                lease.active = False
            self._idle = []
            self._leased = {}
            self._open_count = 0
            self._condition.notify_all()
        _THREAD_LEASE.lease = None
        seen: set[int] = set()
        for raw in raw_connections:
            if id(raw) not in seen:
                seen.add(id(raw))
                _close_raw(raw)


_CONNECTION_POOL = _ConnectionPool()


class Connection:
    def __init__(self, raw, *, pooled: bool, lease: _Lease | None = None):
        self._raw = raw
        self._pooled = pooled
        self._lease = lease
        self._released = False

    def _ensure_available(self) -> None:
        if self._released or (self._lease is not None and not self._lease.active):
            raise RuntimeError("数据库连接已经归还连接池")

    @property
    def in_transaction(self) -> bool:
        self._ensure_available()
        return self._raw.info.transaction_status != psycopg.pq.TransactionStatus.IDLE

    def execute(self, sql: str, params: Sequence[Any] | None = None):
        self._ensure_available()
        stripped = sql.lstrip()
        if stripped.upper().startswith("PRAGMA "):
            return NoopCursor()
        translated = translate_sql(sql)
        translated, returning_key = _insert_returning(translated)
        if params is None:
            cursor = self._raw.execute(translated)
        else:
            cursor = self._raw.execute(translated, tuple(params))
        lastrowid = None
        if returning_key:
            row = cursor.fetchone()
            if row is not None:
                lastrowid = row[returning_key]
        return Cursor(cursor, lastrowid=lastrowid)

    def executemany(self, sql: str, params_seq):
        self._ensure_available()
        cursor = self._raw.cursor()
        cursor.executemany(translate_sql(sql), params_seq)
        return Cursor(cursor)

    def executescript(self, script: str):
        self._ensure_available()
        for statement in _split_sql(script):
            self.execute(statement)

    def commit(self):
        self._ensure_available()
        self._raw.commit()

    def rollback(self):
        self._ensure_available()
        self._raw.rollback()

    def close(self):
        if self._released:
            return
        self._released = True
        if self._pooled:
            assert self._lease is not None
            _CONNECTION_POOL.release(self._lease)
        else:
            self._hard_close_raw()

    def _hard_close(self):
        if self._released:
            return
        self._released = True
        if self._pooled:
            assert self._lease is not None
            _CONNECTION_POOL.discard(self._lease)
            return
        self._hard_close_raw()

    def _hard_close_raw(self):
        try:
            self._raw.close()
        finally:
            with _CONNECTIONS_LOCK:
                _CONNECTIONS.pop(id(self), None)

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def get_conn() -> Connection:
    lease = _CONNECTION_POOL.borrow()
    return Connection(lease.raw, pooled=True, lease=lease)


def raw_conn() -> Connection:
    connection = Connection(_open_raw_connection(), pooled=False)
    with _CONNECTIONS_LOCK:
        _CONNECTIONS[id(connection)] = connection
    return connection


def close_all() -> None:
    _CONNECTION_POOL.close_all()
    with _CONNECTIONS_LOCK:
        connections = list(_CONNECTIONS.values())
    for conn in connections:
        try:
            conn._hard_close()
        except Exception:
            pass


def _split_sql(script: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    state = "plain"
    index = 0
    while index < len(script):
        char = script[index]
        nxt = script[index + 1] if index + 1 < len(script) else ""
        if state == "plain":
            if char == "'":
                state = "single"
            elif char == '"':
                state = "double"
            elif char == "-" and nxt == "-":
                state = "line_comment"
            elif char == "/" and nxt == "*":
                state = "block_comment"
            elif char == ";":
                statement = "".join(current).strip()
                if statement:
                    statements.append(statement)
                current = []
                index += 1
                continue
        elif state == "single":
            if char == "'" and nxt == "'":
                current.extend((char, nxt))
                index += 2
                continue
            if char == "'":
                state = "plain"
        elif state == "double":
            if char == '"' and nxt == '"':
                current.extend((char, nxt))
                index += 2
                continue
            if char == '"':
                state = "plain"
        elif state == "line_comment" and char == "\n":
            state = "plain"
        elif state == "block_comment" and char == "*" and nxt == "/":
            current.extend((char, nxt))
            index += 2
            state = "plain"
            continue
        current.append(char)
        index += 1
    statement = "".join(current).strip()
    if statement:
        statements.append(statement)
    return statements


def _postgres_schema(sqlite_schema: str) -> str:
    schema = re.sub(
        r"CREATE\s+TRIGGER\s+IF\s+NOT\s+EXISTS\s+\w+\s+BEFORE\s+(?:UPDATE|DELETE)\s+ON\s+\w+\s+BEGIN\s+SELECT\s+RAISE\(ABORT,\s*'[^']+'\);\s*END;",
        "",
        sqlite_schema,
        flags=re.IGNORECASE | re.DOTALL,
    )
    schema = re.sub(
        r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
        "BIGSERIAL PRIMARY KEY",
        schema,
        flags=re.IGNORECASE,
    )
    schema = re.sub(
        r"datetime\(\s*'now'\s*,\s*'localtime'\s*\)",
        _NOW_SQL,
        schema,
        flags=re.IGNORECASE,
    )
    return schema


def _ensure_immutable_trigger(conn: Connection, table: str, operation: str) -> None:
    trigger = f"trg_{table}_no_{operation.lower()}"
    exists = conn.execute(
        "SELECT 1 FROM pg_trigger WHERE tgname=? AND NOT tgisinternal",
        (trigger,),
    ).fetchone()
    if exists:
        return
    conn.execute(
        f"CREATE TRIGGER {trigger} BEFORE {operation} ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION ysgk_reject_immutable_change()"
    )


def initialize_schema(conn: Connection, schema: str, vector_schema: str) -> None:
    conn.executescript(_postgres_schema(schema))
    conn.executescript(_postgres_schema(vector_schema))
    conn.execute(
        """CREATE OR REPLACE FUNCTION ysgk_reject_immutable_change()
           RETURNS trigger AS $$
           BEGIN
             RAISE EXCEPTION 'immutable';
           END;
           $$ LANGUAGE plpgsql"""
    )
    for table in ("evidence_snapshots", "document_versions"):
        _ensure_immutable_trigger(conn, table, "UPDATE")
        _ensure_immutable_trigger(conn, table, "DELETE")
    conn.commit()


def table_columns(conn: Connection, table: str) -> set[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema=current_schema() AND table_name=?",
        (table,),
    ).fetchall()
    return {row["column_name"] for row in rows}


def copy_rows(
    conn: Connection,
    table: str,
    columns: Sequence[str],
    rows,
) -> int:
    """Stream rows through PostgreSQL COPY without creating an intermediate file."""
    identifiers = [table, *columns]
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) for value in identifiers):
        raise ValueError("COPY 表名或列名不合法")
    quoted_columns = ",".join(f'"{column}"' for column in columns)
    count = 0
    with conn._raw.cursor().copy(
        f'COPY "{table}" ({quoted_columns}) FROM STDIN'
    ) as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    return count


def reset_sequences(conn: Connection) -> None:
    for table, key in _SERIAL_KEYS.items():
        conn.execute(
            "SELECT setval(pg_get_serial_sequence(?, ?), "
            "GREATEST(COALESCE((SELECT MAX(" + key + ") FROM " + table + "), 0), 1), "
            "COALESCE((SELECT MAX(" + key + ") FROM " + table + "), 0) > 0)",
            (table, key),
        )
