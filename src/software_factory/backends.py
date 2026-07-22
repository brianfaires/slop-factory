from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from textwrap import dedent
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field, ValidationError

from software_factory.config import FactoryConfig
from software_factory.runner import redact


class WorkerBrief(BaseModel):
    role: str
    objective: str
    requirement_references: list[str]
    assumptions: list[str]
    constraints: list[str]
    acceptance_criteria: list[str]
    allowed_scope: str
    forbidden_actions: list[str]
    dependencies: list[str]
    expected_outputs: list[str]
    verification_commands: list[list[str]]
    completion_schema: str = "WorkerResult JSON"

    @classmethod
    def minimal(cls, role: str, objective: str, workspace: Path) -> WorkerBrief:
        return cls(
            role=role,
            objective=objective,
            requirement_references=["original request"],
            assumptions=[],
            constraints=["local-only"],
            acceptance_criteria=["Return valid structured output"],
            allowed_scope=str(workspace.resolve()),
            forbidden_actions=["push", "deploy", "publish", "read unrelated secrets"],
            dependencies=[],
            expected_outputs=["structured result"],
            verification_commands=[],
        )


class WorkerResult(BaseModel):
    status: str
    summary: str
    files: dict[str, str] = Field(default_factory=dict)
    commands: list[list[str]] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


def _redact_payload(value: object) -> object:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_payload(item) for key, item in value.items()}
    return value


@runtime_checkable
class WorkerBackend(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class Planner(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class TaskOrchestrator(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class ImplementationWorker(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class VerificationWorker(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class SpecificationReviewer(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


@runtime_checkable
class QualitySecurityReviewer(Protocol):
    def run(self, brief: WorkerBrief) -> WorkerResult: ...


class DeterministicBackend:
    """Reproducible local backend for the MVP vertical slice."""

    def run(self, brief: WorkerBrief) -> WorkerResult:
        if brief.role == "implementer":
            app = dedent(
                """\
                import argparse
                import json


                def count_words(text: str) -> int:
                    return len(text.split())


                def main() -> None:
                    parser = argparse.ArgumentParser(description="Count words in text")
                    parser.add_argument("text")
                    args = parser.parse_args()
                    print(json.dumps({"words": count_words(args.text)}))


                if __name__ == "__main__":
                    main()
                """
            )
            if "Treat punctuation as word boundaries." in brief.assumptions:
                app = app.replace("import json\n", "import json\nimport re\n").replace(
                    "return len(text.split())",
                    'return len(re.findall(r"[A-Za-z0-9\']+", text))',
                )
            tests = dedent(
                """\
                import unittest

                from app import count_words


                class WordCountTests(unittest.TestCase):
                    def test_counts_whitespace_delimited_words(self) -> None:
                        self.assertEqual(count_words("one two, three four"), 4)

                    def test_empty_text(self) -> None:
                        self.assertEqual(count_words(""), 0)


                if __name__ == "__main__":
                    unittest.main()
                """
            )
            if "Treat punctuation as word boundaries." in brief.assumptions:
                tests = tests.replace(
                    "    def test_empty_text(self) -> None:\n",
                    "    def test_punctuation_creates_boundaries(self) -> None:\n"
                    '        self.assertEqual(count_words("one,two"), 2)\n\n'
                    "    def test_empty_text(self) -> None:\n",
                )
            return WorkerResult(
                status="ok",
                summary="Created a runnable Python word-count CLI and focused tests.",
                files={
                    "app.py": app,
                    "test_app.py": tests,
                    "README.md": "Run: `python app.py 'some text'`\n",
                },
                commands=[["python", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]],
            )
        return WorkerResult(status="ok", summary=f"Deterministic {brief.role} completed.")


class SubprocessBackend:
    """Adapter for Codex, Claude, local-model wrappers, or arbitrary JSON workers."""

    def __init__(
        self,
        command: list[str],
        timeout_seconds: int = 120,
        environment_allowlist: tuple[str, ...] = ("PATH", "HOME", "LANG"),
        max_output_chars: int = 20_000,
    ) -> None:
        if not command:
            raise ValueError("backend command cannot be empty")
        self.command = command
        self.timeout_seconds = timeout_seconds
        self.environment_allowlist = environment_allowlist
        self.max_output_chars = max_output_chars

    def run(self, brief: WorkerBrief) -> WorkerResult:
        workspace = Path(brief.allowed_scope).resolve()
        if not workspace.is_dir():
            raise ValueError("worker workspace does not exist")
        environment = {
            key: os.environ[key] for key in self.environment_allowlist if key in os.environ
        }
        # The executable is administrator configuration; shell=False preserves argv boundaries.
        completed = subprocess.run(  # noqa: S603
            self.command,
            input=brief.model_dump_json(),
            text=True,
            capture_output=True,
            cwd=workspace,
            env=environment,
            timeout=self.timeout_seconds,
            check=False,
            shell=False,
        )
        if len(completed.stdout) + len(completed.stderr) > self.max_output_chars:
            raise ValueError("worker output limit exceeded")
        stderr = redact(completed.stderr)
        if completed.returncode != 0:
            raise RuntimeError(f"worker exited {completed.returncode}: {stderr[:1000]}")
        try:
            payload = json.loads(completed.stdout)
            return WorkerResult.model_validate(_redact_payload(payload))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise ValueError("worker did not return valid structured JSON") from exc


def build_backends(config: FactoryConfig) -> dict[str, WorkerBackend]:
    backends: dict[str, WorkerBackend] = {}
    for role, role_config in config.roles.items():
        if role_config.backend == "fake":
            backends[role] = DeterministicBackend()
        elif role_config.backend in {"subprocess", "codex", "claude", "local", "command"}:
            if not role_config.command:
                raise ValueError(f"role {role!r} requires a configured command")
            backends[role] = SubprocessBackend(
                command=role_config.command,
                timeout_seconds=role_config.timeout_seconds,
                environment_allowlist=role_config.environment_allowlist,
                max_output_chars=config.max_output_chars,
            )
        else:
            raise ValueError(f"unsupported backend for role {role!r}: {role_config.backend}")
    return backends
