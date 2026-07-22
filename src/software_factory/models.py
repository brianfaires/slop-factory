from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    READY = "ready"
    RUNNING = "running"
    WAITING = "waiting"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    FAILED = "failed"
    COMPLETED = "completed"


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    FAILED = "failed"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class RunRecord(BaseModel):
    id: str
    request: str
    profile: str
    risk_reasons: list[str]
    status: RunStatus
    current_stage: str | None = None
    created_at: datetime
    updated_at: datetime


class StageRecord(BaseModel):
    run_id: str
    name: str
    status: StageStatus
    attempt: int = 0
    error: str | None = None
    updated_at: datetime


class ClarificationQuestion(BaseModel):
    id: str
    run_id: str
    question: str
    proposed_default: str
    consequence: str
    safe_default: bool
    created_at: datetime
    deadline: datetime
    answer: str | None = None
    answered_at: datetime | None = None
    default_applied: bool = False


class ArtifactRecord(BaseModel):
    id: str
    run_id: str
    kind: str
    version: int
    path: Path
    sha256: str
    created_at: datetime


class CommandEvidence(BaseModel):
    argv: list[str]
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    status: str


class FileOutput(BaseModel):
    path: str
    content: str


class JsonArtifact(BaseModel):
    kind: str
    data: dict[str, Any] = Field(default_factory=dict)
