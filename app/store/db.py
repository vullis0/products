"""
SQLite-backed single source of truth.

Why SQLite (over the old file-per-session JSON):
  * Transactions — concurrent writes to the same stage no longer clobber
    each other (the old ``workflow_state.json`` had no locking).
  * Queryability — list/filter projects by status or time, which a tree of
    JSON files cannot do.
  * Zero ops — single file, stdlib only, WAL mode for concurrent readers.

Layout:
  projects(id, name, created_at, updated_at, input_json)
  stages(project_id, stage, status, updated_at, last_edited_by, feedback,
         payload_json)                              -- PK (project_id, stage)
  citations(id, project_id, ...)                    -- traceable sources
  revisions(id, project_id, stage, kind, instruction, summary, created_at,
            artifact_files_json)
  events(id, project_id, ts, kind, detail)          -- append-only audit log

Binary artifacts (docx / HTML snapshots) stay on the filesystem; the DB
holds their paths. Pydantic models serialize to/from the *_json columns.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from app.models import (
    STAGE_PAYLOAD_MODEL,
    Annotation,
    Citation,
    ClarifyingQuestion,
    Project,
    ReviewStatus,
    StageName,
    StageState,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CitationRankConflictError(RuntimeError):
    """Raised when a citation rank changed after the client loaded it."""


class CitationRankNotFoundError(LookupError):
    """Raised when a batch rank update references an unknown project citation."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    input_json  TEXT NOT NULL,
    archived    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS stages (
    project_id      TEXT NOT NULL,
    stage           TEXT NOT NULL,
    status          TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    last_edited_by  TEXT NOT NULL DEFAULT 'ai',
    feedback        TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, stage),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS citations (
    id                  TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL,
    publication_number  TEXT NOT NULL DEFAULT '',
    title               TEXT NOT NULL DEFAULT '',
    url                 TEXT NOT NULL DEFAULT '',
    pdf_url             TEXT NOT NULL DEFAULT '',
    snapshot_path       TEXT NOT NULL DEFAULT '',
    fulltext_path       TEXT NOT NULL DEFAULT '',
    retrieved_at        TEXT NOT NULL DEFAULT '',
    abstract            TEXT NOT NULL DEFAULT '',
    key_excerpt         TEXT NOT NULL DEFAULT '',
    source              TEXT NOT NULL DEFAULT 'cnipa',
    added_by            TEXT NOT NULL DEFAULT 'search',
    rank                INTEGER NOT NULL DEFAULT 0,
    decision            TEXT NOT NULL DEFAULT 'pending',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_citations_project ON citations(project_id);

CREATE TABLE IF NOT EXISTS revisions (
    id                  TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL,
    stage               TEXT NOT NULL,
    kind                TEXT NOT NULL DEFAULT 'correct',
    instruction         TEXT NOT NULL DEFAULT '',
    summary             TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL,
    artifact_files_json TEXT NOT NULL DEFAULT '[]',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT NOT NULL,
    ts          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id);

CREATE TABLE IF NOT EXISTS annotations (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    field       TEXT NOT NULL DEFAULT '',
    quote       TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_annotations_project ON annotations(project_id, stage);

CREATE TABLE IF NOT EXISTS questions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    question    TEXT NOT NULL DEFAULT '',
    answer      TEXT NOT NULL DEFAULT '',
    dismissed   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_questions_project ON questions(project_id, stage);

CREATE TABLE IF NOT EXISTS attachments (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    filename    TEXT NOT NULL DEFAULT '',
    mime        TEXT NOT NULL DEFAULT '',
    text        TEXT NOT NULL DEFAULT '',
    char_count  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_attachments_project ON attachments(project_id, created_at);

CREATE TABLE IF NOT EXISTS self_evals (
    project_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (project_id, stage),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- Generic per-stage UI panel cache (keyed by kind), so panels like 权利要求侧重
-- survive closing/reopening a stage overlay. Invalidated when the draft changes.
CREATE TABLE IF NOT EXISTS panel_cache (
    project_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    kind        TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (project_id, stage, kind),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
"""


class Store:
    """Thread-safe SQLite store. One instance per process."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        # Writers are serialized with this lock; each THREAD gets its OWN
        # sqlite connection (see _conn). A single shared connection is NOT safe
        # for concurrent use across FastAPI's threadpool — sharing one raised
        # intermittent "sqlite3.InterfaceError: bad parameter or other API
        # misuse" whenever two requests touched the DB at the same time.
        self._lock = threading.Lock()
        self._local = threading.local()
        # Bootstrap schema + migrations once (on this thread's connection).
        conn = self._conn
        conn.executescript(_SCHEMA)
        self._migrate(conn)
        conn.commit()

    def _new_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")   # persistent, DB-level
        conn.execute("PRAGMA foreign_keys=ON;")    # per-connection, must re-set
        return conn

    @property
    def _conn(self) -> sqlite3.Connection:
        """This thread's sqlite connection (lazily created).

        WAL mode lets readers run concurrently across connections while a
        single writer commits; the write lock serializes writers app-side.
        """
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._new_conn()
            self._local.conn = conn
        return conn

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Idempotent, additive column migrations for pre-existing DBs.

        ``executescript(_SCHEMA)`` only creates missing tables; it won't add a
        new column to a table that already exists. Add columns here so older
        databases pick up new fields without a manual reset.
        """
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(citations)")}
        if "pdf_url" not in cols:
            conn.execute("ALTER TABLE citations ADD COLUMN pdf_url TEXT NOT NULL DEFAULT ''")
        pcols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)")}
        if "archived" not in pcols:
            conn.execute("ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        # Version snapshots: each revision of a document stage carries a full
        # payload snapshot so the 资料库 can list timestamped versions and roll back.
        rcols = {r["name"] for r in conn.execute("PRAGMA table_info(revisions)")}
        if "payload_json" not in rcols:
            conn.execute("ALTER TABLE revisions ADD COLUMN payload_json TEXT NOT NULL DEFAULT ''")
        # Reconcile comparison status for databases written by older versions.
        # A partial per-patent result must remain ``not_started`` so the flow
        # navigator cannot show a completion check before every selected source
        # has been attempted.
        comparison_rows = conn.execute(
            "SELECT project_id, status, payload_json FROM stages WHERE stage = ?",
            (StageName.COMPARISON.value,),
        ).fetchall()
        for row in comparison_rows:
            payload = {}
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                pass
            selected_rows = conn.execute(
                "SELECT id FROM citations WHERE project_id = ? AND rank < 900 "
                "ORDER BY rank, retrieved_at, id LIMIT 8",
                (row["project_id"],),
            ).fetchall()
            selected_ids = {item["id"] for item in selected_rows}
            compared_ids = {
                item.get("citation_id")
                for item in (payload.get("comparisons") or [])
                if isinstance(item, dict) and item.get("citation_id")
            }
            complete = bool(selected_ids) and selected_ids.issubset(compared_ids)
            desired = (
                row["status"]
                if row["status"] == ReviewStatus.APPROVED.value and complete
                else ReviewStatus.READY_FOR_REVIEW.value
                if complete
                else ReviewStatus.NOT_STARTED.value
            )
            if row["status"] != desired:
                conn.execute(
                    "UPDATE stages SET status = ? WHERE project_id = ? AND stage = ?",
                    (desired, row["project_id"], StageName.COMPARISON.value),
                )

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Serialized write transaction (on this thread's connection)."""
        with self._lock:
            conn = self._conn
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    # ---------------------------------------------------------------- #
    # Projects
    # ---------------------------------------------------------------- #
    def create_project(self, project: Project) -> Project:
        now = _utc_now()
        project.created_at = project.created_at or now
        project.updated_at = now
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO projects (id, name, created_at, updated_at, "
                "input_json) VALUES (?, ?, ?, ?, ?)",
                (
                    project.id,
                    project.name,
                    project.created_at,
                    project.updated_at,
                    project.input.model_dump_json(),
                ),
            )
            # Seed empty stage rows so status is queryable from the start.
            for stage in StageName:
                conn.execute(
                    "INSERT OR IGNORE INTO stages (project_id, stage, status, "
                    "updated_at) VALUES (?, ?, ?, ?)",
                    (project.id, stage.value, ReviewStatus.NOT_STARTED.value, now),
                )
        self.log_event(project.id, "project_created", project.name)
        return project

    def update_project_input(self, project_id: str, input_obj, name: Optional[str] = None) -> None:
        """Persist a changed InventionInput (e.g. ingested text / added answers).

        When ``name`` is given, updates the project's display name too.
        """
        with self._tx() as conn:
            if name:
                conn.execute(
                    "UPDATE projects SET input_json = ?, name = ?, updated_at = ? WHERE id = ?",
                    (input_obj.model_dump_json(), name, _utc_now(), project_id),
                )
            else:
                conn.execute(
                    "UPDATE projects SET input_json = ?, updated_at = ? WHERE id = ?",
                    (input_obj.model_dump_json(), _utc_now(), project_id),
                )

    def get_project(self, project_id: str) -> Optional[Project]:
        row = self._conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return None
        return Project(
            id=row["id"],
            name=row["name"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            input=json.loads(row["input_json"]),
        )

    def list_projects(self) -> list[dict]:
        """List all projects (newest first) — impossible with file-per-JSON."""
        rows = self._conn.execute(
            "SELECT id, name, created_at, updated_at, archived FROM projects "
            "ORDER BY updated_at DESC"
        ).fetchall()
        return [{**dict(r), "archived": bool(r["archived"])} for r in rows]

    def delete_project(self, project_id: str) -> None:
        """Delete a project and all its child rows (FK ON DELETE CASCADE).

        ``events`` has no FK, so remove its rows explicitly to avoid orphans.
        """
        with self._tx() as conn:
            conn.execute("DELETE FROM events WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def set_archived(self, project_id: str, archived: bool) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE projects SET archived = ? WHERE id = ?",
                (1 if archived else 0, project_id),
            )

    def rename_project(self, project_id: str, name: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
                (name, _utc_now(), project_id),
            )

    def touch_project(self, project_id: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (_utc_now(), project_id),
            )

    # ---------------------------------------------------------------- #
    # Stages — the single source of truth for each stage's payload
    # ---------------------------------------------------------------- #
    def get_stage_state(self, project_id: str, stage: StageName) -> StageState:
        row = self._conn.execute(
            "SELECT * FROM stages WHERE project_id = ? AND stage = ?",
            (project_id, stage.value),
        ).fetchone()
        if row is None:
            return StageState(stage=stage)
        return StageState(
            stage=stage,
            status=ReviewStatus(row["status"]),
            updated_at=row["updated_at"],
            last_edited_by=row["last_edited_by"],
            feedback=row["feedback"],
        )

    def get_stage_payload(self, project_id: str, stage: StageName):
        """Load the typed payload model for a stage (or a fresh empty one)."""
        model_cls = STAGE_PAYLOAD_MODEL.get(stage)
        if model_cls is None:
            raise ValueError(f"该阶段无载荷模型（已剥离）：{stage.value}")
        row = self._conn.execute(
            "SELECT payload_json FROM stages WHERE project_id = ? AND stage = ?",
            (project_id, stage.value),
        ).fetchone()
        if row is None or not row["payload_json"]:
            return model_cls()
        return model_cls.model_validate_json(row["payload_json"])

    def save_stage_payload(
        self,
        project_id: str,
        stage: StageName,
        payload,
        *,
        status: Optional[ReviewStatus] = None,
        edited_by: str = "ai",
    ) -> None:
        """Persist a stage payload (single source of truth).

        AI generation and human edits go through the SAME method — there is
        no separate content_markdown side-channel. Downstream stages always
        read what was last written here, whether by AI or human.
        """
        now = _utc_now()
        payload_json = payload.model_dump_json()
        with self._tx() as conn:
            # UPSERT preserving existing status unless a new one is given.
            existing = conn.execute(
                "SELECT status FROM stages WHERE project_id = ? AND stage = ?",
                (project_id, stage.value),
            ).fetchone()
            new_status = (
                status.value
                if status is not None
                else (existing["status"] if existing else ReviewStatus.READY_FOR_REVIEW.value)
            )
            conn.execute(
                "INSERT INTO stages (project_id, stage, status, updated_at, "
                "last_edited_by, feedback, payload_json) "
                "VALUES (?, ?, ?, ?, ?, '', ?) "
                "ON CONFLICT(project_id, stage) DO UPDATE SET "
                "status=excluded.status, updated_at=excluded.updated_at, "
                "last_edited_by=excluded.last_edited_by, "
                "payload_json=excluded.payload_json",
                (project_id, stage.value, new_status, now, edited_by, payload_json),
            )
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (now, project_id),
            )
        self.log_event(
            project_id, "stage_saved", f"{stage.value} by {edited_by}"
        )

    def save_stage_payload_if_current(
        self,
        project_id: str,
        stage: StageName,
        expected_payload,
        payload,
        *,
        status: Optional[ReviewStatus] = None,
        edited_by: str = "ai",
    ) -> bool:
        """Atomically save only when the persisted payload is still expected."""
        now = _utc_now()
        expected_json = expected_payload.model_dump_json()
        payload_json = payload.model_dump_json()
        with self._tx() as conn:
            if status is None:
                result = conn.execute(
                    "UPDATE stages SET updated_at = ?, last_edited_by = ?, "
                    "payload_json = ? WHERE project_id = ? AND stage = ? "
                    "AND payload_json = ?",
                    (
                        now,
                        edited_by,
                        payload_json,
                        project_id,
                        stage.value,
                        expected_json,
                    ),
                )
            else:
                result = conn.execute(
                    "UPDATE stages SET status = ?, updated_at = ?, "
                    "last_edited_by = ?, payload_json = ? "
                    "WHERE project_id = ? AND stage = ? AND payload_json = ?",
                    (
                        status.value,
                        now,
                        edited_by,
                        payload_json,
                        project_id,
                        stage.value,
                        expected_json,
                    ),
                )
            if result.rowcount != 1:
                return False
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (now, project_id),
            )
            conn.execute(
                "INSERT INTO events (project_id, ts, kind, detail) "
                "VALUES (?, ?, ?, ?)",
                (
                    project_id,
                    now,
                    "stage_saved",
                    f"{stage.value} by {edited_by}",
                ),
            )
        return True

    def upsert_comparison(self, project_id: str, comp, live_ids) -> None:
        """Atomically insert/replace ONE PatentComparison in the comparison
        report (drop the old row for this citation + any orphans not in
        ``live_ids``). The whole read-modify-write runs inside the write lock,
        so concurrent compare_one calls can't clobber each other's rows."""
        from app.models import ComparisonReport
        now = _utc_now()
        cid = comp.citation_id
        with self._tx() as conn:
            row = conn.execute(
                "SELECT status, payload_json FROM stages WHERE project_id = ? AND stage = ?",
                (project_id, StageName.COMPARISON.value),
            ).fetchone()
            report = (
                ComparisonReport.model_validate_json(row["payload_json"])
                if (row and row["payload_json"]) else ComparisonReport()
            )
            report.comparisons = [
                c for c in report.comparisons
                if c.citation_id != cid and c.citation_id in live_ids
            ] + [comp]
            # Incremental compare_pair calls write one result at a time. Keep
            # the stage pending until every selected (rank < 900) citation has
            # a corresponding comparison row; only then expose it as ready.
            selected_rows = conn.execute(
                "SELECT id FROM citations WHERE project_id = ? AND rank < 900 "
                "ORDER BY rank, retrieved_at, id LIMIT 8",
                (project_id,),
            ).fetchall()
            selected_ids = {item["id"] for item in selected_rows}
            compared_ids = {c.citation_id for c in report.comparisons if c.citation_id}
            complete = bool(selected_ids) and selected_ids.issubset(compared_ids)
            prev_status = (row["status"] if row else "") or ""
            status = (
                prev_status
                if prev_status == ReviewStatus.APPROVED.value and complete
                else ReviewStatus.READY_FOR_REVIEW.value
                if complete
                else ReviewStatus.NOT_STARTED.value
            )
            conn.execute(
                "INSERT INTO stages (project_id, stage, status, updated_at, "
                "last_edited_by, feedback, payload_json) VALUES (?, ?, ?, ?, ?, '', ?) "
                "ON CONFLICT(project_id, stage) DO UPDATE SET "
                "status=excluded.status, updated_at=excluded.updated_at, "
                "last_edited_by=excluded.last_edited_by, payload_json=excluded.payload_json",
                (project_id, StageName.COMPARISON.value, status, now, "ai", report.model_dump_json()),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    def set_stage_status(
        self, project_id: str, stage: StageName, status: ReviewStatus
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE stages SET status = ?, updated_at = ? "
                "WHERE project_id = ? AND stage = ?",
                (status.value, _utc_now(), project_id, stage.value),
            )
        self.log_event(project_id, "stage_status", f"{stage.value}={status.value}")

    def set_stage_feedback(
        self, project_id: str, stage: StageName, feedback: str
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE stages SET feedback = ?, updated_at = ? "
                "WHERE project_id = ? AND stage = ?",
                (feedback, _utc_now(), project_id, stage.value),
            )

    # ---------------------------------------------------------------- #
    # Citations — traceable sources, referenced by id everywhere
    # ---------------------------------------------------------------- #
    def upsert_citation(self, project_id: str, citation: Citation) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO citations (id, project_id, publication_number, "
                "title, url, pdf_url, snapshot_path, fulltext_path, retrieved_at, "
                "abstract, key_excerpt, source, added_by, rank, decision) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "publication_number=excluded.publication_number, "
                "title=excluded.title, url=excluded.url, "
                "pdf_url=excluded.pdf_url, "
                "snapshot_path=excluded.snapshot_path, "
                "fulltext_path=excluded.fulltext_path, "
                "retrieved_at=excluded.retrieved_at, abstract=excluded.abstract, "
                "key_excerpt=excluded.key_excerpt, source=excluded.source, "
                "added_by=excluded.added_by, rank=excluded.rank, "
                "decision=excluded.decision",
                (
                    citation.id, project_id, citation.publication_number,
                    citation.title, citation.url, citation.pdf_url,
                    citation.snapshot_path,
                    citation.fulltext_path, citation.retrieved_at,
                    citation.abstract, citation.key_excerpt, citation.source,
                    citation.added_by, citation.rank, citation.decision.value,
                ),
            )

    def get_citation(self, citation_id: str) -> Optional[Citation]:
        row = self._conn.execute(
            "SELECT * FROM citations WHERE id = ?", (citation_id,)
        ).fetchone()
        return self._row_to_citation(row) if row else None

    def list_citations(self, project_id: str) -> list[Citation]:
        rows = self._conn.execute(
            "SELECT * FROM citations WHERE project_id = ? ORDER BY rank, retrieved_at",
            (project_id,),
        ).fetchall()
        return [self._row_to_citation(r) for r in rows]

    def update_citation_ranks(
        self, project_id: str, updates: list[dict[str, object]]
    ) -> None:
        """Apply rank changes atomically after checking the client's old ranks."""
        ids = [str(update["id"]) for update in updates]
        if len(ids) != len(set(ids)):
            raise ValueError("文献名次更新中存在重复 ID")
        if not ids:
            return

        placeholders = ",".join("?" for _ in ids)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT id, rank FROM citations "
                f"WHERE project_id = ? AND id IN ({placeholders})",
                (project_id, *ids),
            ).fetchall()
            current = {row["id"]: row["rank"] for row in rows}
            missing = [citation_id for citation_id in ids if citation_id not in current]
            if missing:
                raise CitationRankNotFoundError("以下文献不存在：" + "、".join(missing))

            stale = [
                citation_id
                for citation_id, update in zip(ids, updates)
                if current[citation_id] != int(update["expected_rank"])
            ]
            if stale:
                raise CitationRankConflictError(
                    "文献列表已发生变化，请基于最新列表重试：" + "、".join(stale)
                )

            conn.executemany(
                "UPDATE citations SET rank = ? WHERE id = ? AND project_id = ?",
                [
                    (int(update["rank"]), citation_id, project_id)
                    for citation_id, update in zip(ids, updates)
                ],
            )
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE id = ?",
                (_utc_now(), project_id),
            )

    def delete_citation(self, project_id: str, citation_id: str) -> int:
        """Delete a citation, scoped to its project (no cross-project deletes)."""
        with self._tx() as conn:
            cur = conn.execute(
                "DELETE FROM citations WHERE id = ? AND project_id = ?",
                (citation_id, project_id),
            )
            return cur.rowcount

    @staticmethod
    def _row_to_citation(row: sqlite3.Row) -> Citation:
        return Citation(
            id=row["id"],
            publication_number=row["publication_number"],
            title=row["title"],
            url=row["url"],
            pdf_url=row["pdf_url"],
            snapshot_path=row["snapshot_path"],
            fulltext_path=row["fulltext_path"],
            retrieved_at=row["retrieved_at"],
            abstract=row["abstract"],
            key_excerpt=row["key_excerpt"],
            source=row["source"],
            added_by=row["added_by"],
            rank=row["rank"],
            decision=row["decision"],
        )

    # ---------------------------------------------------------------- #
    # Annotations — lightweight reviewer notes, compiled into feedback
    # ---------------------------------------------------------------- #
    def add_annotation(self, project_id: str, ann: Annotation) -> None:
        ann.created_at = ann.created_at or _utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO annotations (id, project_id, stage, field, quote, "
                "note, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (ann.id, project_id, ann.stage.value, ann.field, ann.quote,
                 ann.note, ann.status, ann.created_at),
            )

    def list_annotations(
        self, project_id: str, stage: Optional[StageName] = None,
        only_open: bool = False,
    ) -> list[Annotation]:
        sql = "SELECT * FROM annotations WHERE project_id = ?"
        params: list = [project_id]
        if stage is not None:
            sql += " AND stage = ?"; params.append(stage.value)
        if only_open:
            sql += " AND status = 'open'"
        sql += " ORDER BY created_at"
        rows = self._conn.execute(sql, params).fetchall()
        return [
            Annotation(
                id=r["id"], stage=StageName(r["stage"]), field=r["field"],
                quote=r["quote"], note=r["note"], status=r["status"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def delete_annotation(self, project_id: str, ann_id: str) -> int:
        with self._tx() as conn:
            cur = conn.execute(
                "DELETE FROM annotations WHERE id = ? AND project_id = ?",
                (ann_id, project_id),
            )
            return cur.rowcount

    def update_annotation_note(self, project_id: str, ann_id: str, note: str) -> int:
        """逐条编辑：只改批注正文（note），不动锚定的 field/quote。"""
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE annotations SET note = ? WHERE id = ? AND project_id = ?",
                (note, ann_id, project_id),
            )
            return cur.rowcount

    def resolve_annotations(self, project_id: str, stage: StageName) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE annotations SET status='resolved' "
                "WHERE project_id = ? AND stage = ? AND status='open'",
                (project_id, stage.value),
            )

    def resolve_annotation(self, project_id: str, ann_id: str) -> None:
        """Resolve ONE annotation by id (per-field apply clears only the ones
        actually consumed, leaving un-targetable ones open for manual handling)."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE annotations SET status='resolved' "
                "WHERE project_id = ? AND id = ?",
                (project_id, ann_id),
            )

    # ---------------------------------------------------------------- #
    # Clarifying questions — agent asks on demand, user answers/dismisses
    # ---------------------------------------------------------------- #
    def add_question(self, project_id: str, q: ClarifyingQuestion) -> None:
        q.created_at = q.created_at or _utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO questions (id, project_id, stage, question, "
                "answer, dismissed, created_at) VALUES (?,?,?,?,?,?,?)",
                (q.id, project_id, q.stage.value, q.question, q.answer,
                 1 if q.dismissed else 0, q.created_at),
            )

    # ---- attachments (per-conversation knowledge base) --------------- #
    def add_attachment(self, project_id: str, filename: str, mime: str, text: str) -> dict:
        import uuid
        aid = f"att-{uuid.uuid4().hex[:12]}"
        ts = _utc_now()
        cc = len(text or "")
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO attachments (id, project_id, filename, mime, text, char_count, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (aid, project_id, filename, mime, text or "", cc, ts),
            )
        return {"id": aid, "filename": filename, "char_count": cc, "created_at": ts}

    def list_attachments(self, project_id: str) -> list[dict]:
        """Metadata only (no text) — for the UI list."""
        rows = self._conn.execute(
            "SELECT id, filename, char_count, created_at FROM attachments "
            "WHERE project_id = ? ORDER BY created_at, id",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_attachment_texts(self, project_id: str) -> list[tuple[str, str]]:
        """[(filename, text), ...] — for knowledge-base context injection."""
        rows = self._conn.execute(
            "SELECT filename, text FROM attachments "
            "WHERE project_id = ? ORDER BY created_at, id",
            (project_id,),
        ).fetchall()
        return [(r["filename"], r["text"]) for r in rows]

    def iter_attachment_text_prefixes(
        self, project_id: str, *, max_chars: int
    ) -> Iterator[tuple[str, str]]:
        """Yield bounded text prefixes without loading full attachment bodies."""
        limit = max(0, int(max_chars))
        if limit == 0:
            return
        cursor = self._conn.execute(
            "SELECT filename, substr(text, 1, ?) AS text_prefix FROM attachments "
            "WHERE project_id = ? ORDER BY created_at, id",
            (limit, project_id),
        )
        for row in cursor:
            yield row["filename"], row["text_prefix"] or ""

    def delete_attachment(self, project_id: str, attachment_id: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM attachments WHERE project_id = ? AND id = ?",
                (project_id, attachment_id),
            )

    # ---- AI 自评结果（每项目/每阶段一份，upsert；改稿即失效删除）--------- #
    def save_self_eval(self, project_id: str, stage: str, payload_json: str) -> None:
        ts = _utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO self_evals (project_id, stage, payload, created_at) "
                "VALUES (?,?,?,?) "
                "ON CONFLICT(project_id, stage) DO UPDATE SET payload=excluded.payload, "
                "created_at=excluded.created_at",
                (project_id, stage, payload_json or "", ts),
            )

    def get_self_eval(self, project_id: str, stage: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT payload, created_at FROM self_evals WHERE project_id = ? AND stage = ?",
            (project_id, stage),
        ).fetchone()
        if not row or not row["payload"]:
            return None
        import json
        try:
            return json.loads(row["payload"])
        except Exception:
            return None

    def delete_self_eval(self, project_id: str, stage: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM self_evals WHERE project_id = ? AND stage = ?",
                (project_id, stage),
            )

    # ---- generic per-stage panel cache (kind = claim_emphasis, …) ------ #
    def save_panel(self, project_id: str, stage: str, kind: str, payload_json: str) -> None:
        ts = _utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO panel_cache (project_id, stage, kind, payload, created_at) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(project_id, stage, kind) DO UPDATE SET payload=excluded.payload, "
                "created_at=excluded.created_at",
                (project_id, stage, kind, payload_json or "", ts),
            )

    def get_panel(self, project_id: str, stage: str, kind: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT payload FROM panel_cache WHERE project_id = ? AND stage = ? AND kind = ?",
            (project_id, stage, kind),
        ).fetchone()
        if not row or not row["payload"]:
            return None
        import json
        try:
            return json.loads(row["payload"])
        except Exception:
            return None

    def delete_panel(self, project_id: str, stage: str, kind: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM panel_cache WHERE project_id = ? AND stage = ? AND kind = ?",
                (project_id, stage, kind),
            )

    # ---- revision audit trail (每一轮修改的来龙去脉) ----------------- #
    # 可回退版本的阶段：文档类产出（归一/交底书/终稿）。其余阶段只记事件、不存快照。
    _VERSIONED_STAGES = {
        StageName.INTAKE.value, StageName.DISCLOSURE.value, StageName.FINAL_DRAFT.value,
    }

    def add_revision(self, project_id: str, stage: str, kind: str,
                     instruction: str = "", summary: str = "") -> dict:
        import uuid
        rid = f"rev-{uuid.uuid4().hex[:12]}"
        ts = _utc_now()
        with self._tx() as conn:
            # 文档类阶段：快照当前 payload，成为可展开/可回退的版本
            snap = ""
            if stage in self._VERSIONED_STAGES:
                row = conn.execute(
                    "SELECT payload_json FROM stages WHERE project_id = ? AND stage = ?",
                    (project_id, stage),
                ).fetchone()
                snap = (row["payload_json"] if row else "") or ""
            conn.execute(
                "INSERT INTO revisions (id, project_id, stage, kind, instruction, summary, created_at, payload_json) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (rid, project_id, stage, kind, instruction or "", summary or "", ts, snap),
            )
        return {"id": rid, "stage": stage, "kind": kind,
                "instruction": instruction or "", "summary": summary or "",
                "created_at": ts, "has_snapshot": bool(snap)}

    def list_revisions(self, project_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT id, stage, kind, instruction, summary, created_at, "
            "(payload_json != '') AS has_snapshot FROM revisions "
            "WHERE project_id = ? ORDER BY created_at DESC, id DESC",
            (project_id,),
        ).fetchall()
        return [{**dict(r), "has_snapshot": bool(r["has_snapshot"])} for r in rows]

    def get_revision(self, project_id: str, rid: str) -> Optional[dict]:
        r = self._conn.execute(
            "SELECT id, stage, kind, instruction, summary, created_at, payload_json "
            "FROM revisions WHERE project_id = ? AND id = ?",
            (project_id, rid),
        ).fetchone()
        return dict(r) if r else None

    def restore_revision(self, project_id: str, rid: str) -> Optional[str]:
        """把某个版本的 payload 快照写回为当前阶段内容。返回被回退的 stage（无快照→None）。
        写回后由上层再记一条「回退」revision（会重新快照当前=回退点，故可再回退）。"""
        rev = self.get_revision(project_id, rid)
        if not rev or not (rev.get("payload_json") or "").strip():
            return None
        stage = rev["stage"]
        now = _utc_now()
        with self._tx() as conn:
            conn.execute(
                "UPDATE stages SET payload_json = ?, status = ?, updated_at = ?, last_edited_by = 'human' "
                "WHERE project_id = ? AND stage = ?",
                (rev["payload_json"], ReviewStatus.READY_FOR_REVIEW.value, now, project_id, stage),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return stage

    def get_attachment(self, project_id: str, attachment_id: str) -> Optional[dict]:
        """Full record incl. text — for the inline editor."""
        r = self._conn.execute(
            "SELECT id, filename, mime, text, char_count, created_at FROM attachments "
            "WHERE project_id = ? AND id = ?",
            (project_id, attachment_id),
        ).fetchone()
        return dict(r) if r else None

    def update_attachment_text(self, project_id: str, attachment_id: str, text: str) -> Optional[dict]:
        """Overwrite an attachment's extracted text (knowledge base edit)."""
        cc = len(text or "")
        with self._tx() as conn:
            conn.execute(
                "UPDATE attachments SET text = ?, char_count = ? WHERE project_id = ? AND id = ?",
                (text or "", cc, project_id, attachment_id),
            )
        return self.get_attachment(project_id, attachment_id)

    def list_questions(
        self, project_id: str, stage: Optional[StageName] = None
    ) -> list[ClarifyingQuestion]:
        sql = "SELECT * FROM questions WHERE project_id = ?"
        params: list = [project_id]
        if stage is not None:
            sql += " AND stage = ?"; params.append(stage.value)
        sql += " ORDER BY created_at"
        rows = self._conn.execute(sql, params).fetchall()
        return [
            ClarifyingQuestion(
                id=r["id"], stage=StageName(r["stage"]), question=r["question"],
                answer=r["answer"], dismissed=bool(r["dismissed"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def answer_question(
        self, project_id: str, q_id: str, answer: str = "", dismissed: bool = False
    ) -> int:
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE questions SET answer = ?, dismissed = ? "
                "WHERE id = ? AND project_id = ?",
                (answer, 1 if dismissed else 0, q_id, project_id),
            )
            return cur.rowcount

    # ---------------------------------------------------------------- #
    # Events — append-only audit log
    # ---------------------------------------------------------------- #
    def log_event(self, project_id: str, kind: str, detail: str = "") -> None:
        # Audit logging is best-effort: never let it corrupt the connection
        # (leave an open tx) or break the caller's real work.
        with self._lock:
            conn = self._conn
            try:
                conn.execute(
                    "INSERT INTO events (project_id, ts, kind, detail) "
                    "VALUES (?, ?, ?, ?)",
                    (project_id, _utc_now(), kind, detail),
                )
                conn.commit()
            except Exception:
                conn.rollback()

    def list_events(self, project_id: str) -> list[dict]:
        """All audit events for a project, oldest first. Benchmarks and
        process-time dashboards read this to reconstruct stage timing."""
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, kind, detail FROM events "
                "WHERE project_id = ? ORDER BY ts ASC",
                (project_id,),
            )
            return [
                {"ts": r[0], "kind": r[1], "detail": r[2]} for r in cur.fetchall()
            ]

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
