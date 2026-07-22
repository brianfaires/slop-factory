from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from software_factory.models import (
    ArtifactRecord,
    ClarificationQuestion,
    RunRecord,
    RunStatus,
    StageRecord,
    StageStatus,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Storage:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL, profile TEXT NOT NULL,
                    risk_reasons TEXT NOT NULL, status TEXT NOT NULL, current_stage TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stages (
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    name TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
                    error TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (run_id, name)
                );
                CREATE TABLE IF NOT EXISTS questions (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    question TEXT NOT NULL, proposed_default TEXT NOT NULL, consequence TEXT NOT NULL,
                    safe_default INTEGER NOT NULL, created_at TEXT NOT NULL, deadline TEXT NOT NULL,
                    answer TEXT, answered_at TEXT, default_applied INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, version INTEGER NOT NULL, path TEXT NOT NULL,
                    sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(run_id, kind, version)
                );
                """
            )

    def create_run(
        self,
        request: str,
        profile: str,
        risk_reasons: list[str],
        stages: list[str],
        now: datetime,
    ) -> RunRecord:
        run_id = uuid4().hex[:12]
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    request,
                    profile,
                    json.dumps(risk_reasons),
                    RunStatus.READY,
                    "risk_analysis",
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
            db.executemany(
                "INSERT INTO stages VALUES (?, ?, ?, 0, NULL, ?)",
                [(run_id, stage, StageStatus.PENDING, now.isoformat()) for stage in stages],
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> RunRecord:
        with self._connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown run: {run_id}")
        return RunRecord(
            id=row["id"],
            request=row["request"],
            profile=row["profile"],
            risk_reasons=json.loads(row["risk_reasons"]),
            status=row["status"],
            current_stage=row["current_stage"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def update_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        current_stage: str | None,
        now: datetime,
    ) -> RunRecord:
        with self._connect() as db:
            db.execute(
                "UPDATE runs SET status = ?, current_stage = ?, updated_at = ? WHERE id = ?",
                (status, current_stage, now.isoformat(), run_id),
            )
        return self.get_run(run_id)

    def set_stage(
        self,
        run_id: str,
        name: str,
        status: StageStatus,
        *,
        attempt: int,
        error: str | None = None,
        now: datetime | None = None,
    ) -> None:
        timestamp = (now or utcnow()).isoformat()
        with self._connect() as db:
            db.execute(
                """INSERT INTO stages(run_id, name, status, attempt, error, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(run_id, name) DO UPDATE SET
                   status=excluded.status, attempt=excluded.attempt,
                   error=excluded.error, updated_at=excluded.updated_at""",
                (run_id, name, status, attempt, error, timestamp),
            )

    def list_stages(self, run_id: str) -> dict[str, StageRecord]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM stages WHERE run_id = ?", (run_id,)).fetchall()
        return {
            row["name"]: StageRecord(
                run_id=row["run_id"],
                name=row["name"],
                status=row["status"],
                attempt=row["attempt"],
                error=row["error"],
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        }

    def reset_stages(self, run_id: str, stage_names: list[str], now: datetime) -> None:
        with self._connect() as db:
            db.executemany(
                "UPDATE stages SET status = ?, error = NULL, updated_at = ? WHERE run_id = ? AND name = ?",
                [(StageStatus.PENDING, now.isoformat(), run_id, name) for name in stage_names],
            )

    def create_question(
        self,
        run_id: str,
        question: str,
        proposed_default: str,
        consequence: str,
        safe_default: bool,
        created_at: datetime,
        deadline: datetime,
    ) -> ClarificationQuestion:
        question_id = uuid4().hex[:12]
        with self._connect() as db:
            db.execute(
                "INSERT INTO questions VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0)",
                (
                    question_id,
                    run_id,
                    question,
                    proposed_default,
                    consequence,
                    int(safe_default),
                    created_at.isoformat(),
                    deadline.isoformat(),
                ),
            )
        return self.get_question(question_id)

    def get_question(self, question_id: str) -> ClarificationQuestion:
        with self._connect() as db:
            row = db.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown question: {question_id}")
        return self._question(row)

    def list_questions(self, run_id: str) -> list[ClarificationQuestion]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM questions WHERE run_id = ? ORDER BY created_at", (run_id,)
            ).fetchall()
        return [self._question(row) for row in rows]

    def _question(self, row: sqlite3.Row) -> ClarificationQuestion:
        return ClarificationQuestion(
            id=row["id"],
            run_id=row["run_id"],
            question=row["question"],
            proposed_default=row["proposed_default"],
            consequence=row["consequence"],
            safe_default=bool(row["safe_default"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            deadline=datetime.fromisoformat(row["deadline"]),
            answer=row["answer"],
            answered_at=datetime.fromisoformat(row["answered_at"]) if row["answered_at"] else None,
            default_applied=bool(row["default_applied"]),
        )

    def answer_question(
        self, question_id: str, answer: str, answered_at: datetime, *, default_applied: bool = False
    ) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE questions SET answer = ?, answered_at = ?, default_applied = ? WHERE id = ?",
                (answer, answered_at.isoformat(), int(default_applied), question_id),
            )

    def add_artifact(
        self, run_id: str, kind: str, path: Path, sha256: str, created_at: datetime
    ) -> ArtifactRecord:
        with self._connect() as db:
            row = db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS version FROM artifacts WHERE run_id = ? AND kind = ?",
                (run_id, kind),
            ).fetchone()
            version = int(row["version"])
            artifact_id = uuid4().hex[:12]
            db.execute(
                "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, run_id, kind, version, str(path), sha256, created_at.isoformat()),
            )
        return self.get_artifact(run_id, kind)

    def get_artifact(self, run_id: str, kind: str) -> ArtifactRecord:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM artifacts WHERE run_id = ? AND kind = ? ORDER BY version DESC LIMIT 1",
                (run_id, kind),
            ).fetchone()
        if row is None:
            raise KeyError(f"artifact not found: {kind}")
        return self._artifact(row)

    def list_artifacts(self, run_id: str) -> list[ArtifactRecord]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at, kind", (run_id,)
            ).fetchall()
        return [self._artifact(row) for row in rows]

    def _artifact(self, row: sqlite3.Row) -> ArtifactRecord:
        return ArtifactRecord(
            id=row["id"],
            run_id=row["run_id"],
            kind=row["kind"],
            version=row["version"],
            path=Path(row["path"]),
            sha256=row["sha256"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )
