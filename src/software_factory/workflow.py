from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from software_factory.backends import WorkerBackend, WorkerBrief, WorkerResult, build_backends
from software_factory.config import FactoryConfig
from software_factory.models import (
    ArtifactRecord,
    ClarificationQuestion,
    CommandEvidence,
    RunRecord,
    RunStatus,
    StageStatus,
)
from software_factory.runner import CommandRunner
from software_factory.storage import Storage

STAGE_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "implementation": ("acceptance", "planning", "decomposition"),
    "verification": ("implementation",),
    "spec_review": ("verification",),
    "quality_review": ("spec_review",),
    "smoke": ("verification", "quality_review"),
    "delivery": ("smoke",),
}


class Factory:
    def __init__(
        self,
        storage: Storage,
        *,
        config: FactoryConfig,
        backend: WorkerBackend | None = None,
        backends: Mapping[str, WorkerBackend] | None = None,
    ) -> None:
        self.storage = storage
        self.config = config
        if backend is not None and backends is not None:
            raise ValueError("provide backend or backends, not both")
        if backend is not None:
            self.backends = {role: backend for role in config.roles}
        else:
            self.backends = dict(backends) if backends is not None else build_backends(config)

    def _backend(self, role: str) -> WorkerBackend:
        try:
            return self.backends[role]
        except KeyError as exc:
            raise ValueError(f"no backend configured for role: {role}") from exc

    def _invoke(self, role: str, brief: WorkerBrief, *, require_ok: bool = True) -> WorkerResult:
        retry_budget = self.config.roles[role].retry_budget
        last_error: Exception | None = None
        for _attempt in range(retry_budget + 1):
            try:
                result = self._backend(role).run(brief)
                if require_ok and result.status != "ok":
                    raise RuntimeError(f"worker returned status {result.status!r}")
                return result
            except Exception as exc:
                last_error = exc
        raise RuntimeError(f"{role} failed after {retry_budget + 1} attempts") from last_error

    def profile_stages(self, profile: str) -> list[str]:
        try:
            return list(self.config.profiles[profile].stages)
        except KeyError as exc:
            raise ValueError(f"unknown profile: {profile}") from exc

    def submit(
        self,
        request: str,
        *,
        profile: str = "standard",
        now: datetime | None = None,
    ) -> RunRecord:
        timestamp = now or datetime.now(UTC)
        normalized = " ".join(request.split())
        if not normalized:
            raise ValueError("request cannot be empty")
        requested_profile = profile
        high_risk_terms = {
            "production",
            "deploy",
            "migration",
            "migrate",
            "customer records",
            "destructive",
            "secret",
            "payment",
        }
        detected = sorted(term for term in high_risk_terms if term in normalized.lower())
        if detected:
            profile = "rigorous"
        stages = self.profile_stages(profile)
        reasons = [
            f"Profile '{requested_profile}' was requested; effective profile is '{profile}'."
        ]
        if detected:
            reasons.append(
                "Production-facing or consequential terms require Rigorous controls: "
                + ", ".join(detected)
                + "."
            )
        else:
            reasons.append(
                "The request appears local and reversible; no external write or deployment is authorized."
            )
        deterministic_only = self.config.roles["implementer"].backend == "fake"
        supported_request = "word" in normalized.lower() and "count" in normalized.lower()
        unsupported = deterministic_only and not supported_request and not detected
        if unsupported:
            reasons.append(
                "The deterministic backend supports only the demonstrated word-count request; "
                "this request is blocked rather than converted into unrelated software."
            )
        if profile == "rigorous":
            reasons.append("Rigorous adds threat modeling and a human approval gate.")
        run = self.storage.create_run(normalized, profile, reasons, stages, timestamp)
        self._artifact(
            run.id, "normalized_request", f"# Normalized request\n\n{normalized}\n", timestamp
        )
        self._artifact(
            run.id,
            "risk_analysis",
            "# Risk analysis\n\n" + "\n".join(f"- {reason}" for reason in reasons) + "\n",
            timestamp,
        )
        self.storage.set_stage(run.id, "intake", StageStatus.COMPLETED, attempt=1, now=timestamp)
        self.storage.set_stage(
            run.id, "risk_analysis", StageStatus.COMPLETED, attempt=1, now=timestamp
        )
        return self.storage.update_run(
            run.id,
            status=RunStatus.BLOCKED if unsupported else RunStatus.READY,
            current_stage="risk_analysis",
            now=timestamp,
        )

    def inspect(self, run_id: str) -> RunRecord:
        return self.storage.get_run(run_id)

    def questions(self, run_id: str) -> list[ClarificationQuestion]:
        self.inspect(run_id)
        return self.storage.list_questions(run_id)

    def answer(
        self,
        run_id: str,
        question_id: str,
        answer: str,
        *,
        now: datetime | None = None,
    ) -> ClarificationQuestion:
        run = self.inspect(run_id)
        timestamp = now or datetime.now(UTC)
        if run.status == RunStatus.CANCELLED:
            raise ValueError("cancelled run cannot be reopened by answering")
        if run.status != RunStatus.WAITING or run.current_stage != "clarification":
            raise ValueError("run is not waiting for clarification")
        question = self.storage.get_question(question_id)
        if question.run_id != run_id:
            raise ValueError("question does not belong to run")
        if question.answer is not None or question.default_applied:
            raise ValueError("question is already resolved")
        if timestamp > question.deadline:
            raise ValueError("clarification deadline has passed")
        cleaned = " ".join(answer.split())
        if not cleaned:
            raise ValueError("answer cannot be empty")
        supported = {question.proposed_default, "Treat punctuation as word boundaries."}
        if cleaned not in supported:
            raise ValueError("unsupported deterministic answer; use the default or word boundaries")
        self.storage.answer_question(question_id, cleaned, timestamp)
        self.storage.update_run(
            run_id,
            status=RunStatus.READY,
            current_stage="clarification",
            now=timestamp,
        )
        return self.storage.get_question(question_id)

    def execute(self, run_id: str, *, now: datetime | None = None) -> RunRecord:
        timestamp = now or datetime.now(UTC)
        run = self.inspect(run_id)
        if run.status == RunStatus.CANCELLED:
            raise ValueError("cancelled run cannot resume; retry a stage to reopen it")
        if run.status == RunStatus.BLOCKED and any(
            "deterministic backend supports only" in reason for reason in run.risk_reasons
        ):
            raise ValueError("unsupported request is blocked for the deterministic backend")
        stages = self.profile_stages(run.profile)
        self.storage.update_run(
            run_id, status=RunStatus.RUNNING, current_stage=run.current_stage, now=timestamp
        )
        for name in stages:
            record = self.storage.list_stages(run_id)[name]
            if record.status in {StageStatus.COMPLETED, StageStatus.SKIPPED}:
                continue
            dependencies = [dep for dep in STAGE_DEPENDENCIES.get(name, ()) if dep in stages]
            stage_records = self.storage.list_stages(run_id)
            if any(stage_records[dep].status != StageStatus.COMPLETED for dep in dependencies):
                raise RuntimeError(f"stage dependencies are not complete: {name}")
            attempt = record.attempt + 1
            self.storage.set_stage(
                run_id, name, StageStatus.RUNNING, attempt=attempt, now=timestamp
            )
            self.storage.update_run(
                run_id, status=RunStatus.RUNNING, current_stage=name, now=timestamp
            )
            try:
                completed = self._run_stage(run_id, name, timestamp)
            except Exception as exc:
                self.storage.set_stage(
                    run_id,
                    name,
                    StageStatus.FAILED,
                    attempt=attempt,
                    error=str(exc),
                    now=timestamp,
                )
                return self.storage.update_run(
                    run_id, status=RunStatus.FAILED, current_stage=name, now=timestamp
                )
            if not completed:
                current = self.storage.get_run(run_id)
                self.storage.set_stage(
                    run_id,
                    name,
                    StageStatus.WAITING,
                    attempt=attempt,
                    error=None,
                    now=timestamp,
                )
                return current
            self.storage.set_stage(
                run_id, name, StageStatus.COMPLETED, attempt=attempt, now=timestamp
            )
        return self.storage.update_run(
            run_id, status=RunStatus.COMPLETED, current_stage="delivery", now=timestamp
        )

    def cancel(self, run_id: str, *, now: datetime | None = None) -> RunRecord:
        timestamp = now or datetime.now(UTC)
        run = self.inspect(run_id)
        if run.status == RunStatus.COMPLETED:
            raise ValueError("completed run cannot be cancelled")
        return self.storage.update_run(
            run_id, status=RunStatus.CANCELLED, current_stage=run.current_stage, now=timestamp
        )

    def retry(self, run_id: str, stage: str, *, now: datetime | None = None) -> RunRecord:
        timestamp = now or datetime.now(UTC)
        run = self.inspect(run_id)
        if any("deterministic backend supports only" in reason for reason in run.risk_reasons):
            raise ValueError("policy-blocked unsupported run cannot be retried")
        stages = self.profile_stages(run.profile)
        if stage not in stages:
            raise ValueError(f"stage is not part of {run.profile}: {stage}")
        self.storage.reset_stages(run_id, stages[stages.index(stage) :], timestamp)
        return self.storage.update_run(
            run_id, status=RunStatus.READY, current_stage=stage, now=timestamp
        )

    def artifacts(self, run_id: str) -> list[ArtifactRecord]:
        self.inspect(run_id)
        return self.storage.list_artifacts(run_id)

    def read_artifact(self, run_id: str, kind: str) -> str:
        artifact = self.storage.get_artifact(run_id, kind)
        content = artifact.path.read_text()
        digest = hashlib.sha256(content.encode()).hexdigest()
        if digest != artifact.sha256:
            raise RuntimeError(f"artifact integrity check failed: {kind}")
        return content

    def _run_stage(self, run_id: str, name: str, now: datetime) -> bool:
        handlers: dict[str, Callable[[str, datetime], bool]] = {
            "clarification": self._clarification,
            "specification": self._specification,
            "acceptance": self._acceptance,
            "threat_model": self._threat_model,
            "planning": self._planning,
            "decomposition": self._decomposition,
            "approval_gate": self._approval_gate,
            "implementation": self._implementation,
            "verification": self._verification,
            "spec_review": self._spec_review,
            "quality_review": self._quality_review,
            "smoke": self._smoke,
            "delivery": self._delivery,
            "intake": lambda _run_id, _now: True,
            "risk_analysis": lambda _run_id, _now: True,
        }
        return handlers[name](run_id, now)

    def _clarification(self, run_id: str, now: datetime) -> bool:
        questions = self.storage.list_questions(run_id)
        if not questions:
            question = self.storage.create_question(
                run_id,
                "How should punctuation affect word boundaries?",
                "Count whitespace-delimited tokens as words.",
                "The generated CLI will use whitespace tokenization, so attached punctuation does not add words.",
                True,
                now,
                now + timedelta(seconds=self.config.clarification_timeout_seconds),
            )
            self._artifact(
                run_id,
                "clarification_question",
                "# Clarification\n\n"
                f"Question: {question.question}\n\nProposed default: {question.proposed_default}\n\n"
                f"Consequence: {question.consequence}\n\nDeadline: {question.deadline.isoformat()}\n",
                now,
            )
            return self._wait(run_id, RunStatus.WAITING, "clarification", now)
        question = questions[0]
        if question.answer is not None:
            return True
        if now < question.deadline:
            return self._wait(run_id, RunStatus.WAITING, "clarification", now)
        if not question.safe_default:
            return self._wait(run_id, RunStatus.BLOCKED, "clarification", now)
        self.storage.answer_question(
            question.id, question.proposed_default, now, default_applied=True
        )
        return True

    def _wait(self, run_id: str, status: RunStatus, stage: str, now: datetime) -> bool:
        self.storage.update_run(run_id, status=status, current_stage=stage, now=now)
        return False

    def _assumption(self, run_id: str) -> str:
        questions = self.storage.list_questions(run_id)
        return questions[0].answer if questions and questions[0].answer else "No answer available."

    def _specification(self, run_id: str, now: datetime) -> bool:
        run = self.inspect(run_id)
        self._artifact(
            run_id,
            "specification",
            "# Specification\n\n"
            f"Request: {run.request}\n\nAssumption: {self._assumption(run_id)}\n\n"
            "Build a local Python CLI accepting one text argument and emitting JSON with an integer `words`.\n"
            "No network, external writes, deployment, or secret access.\n",
            now,
        )
        return True

    def _acceptance(self, run_id: str, now: datetime) -> bool:
        criteria = ["`python app.py 'one two, three four'` exits 0 and emits `{\"words\": 4}`."]
        if self._assumption(run_id) == "Treat punctuation as word boundaries.":
            criteria.append("`python app.py 'one,two'` emits `{\"words\": 2}`.")
        criteria.extend(
            [
                "Empty text returns zero.",
                "Focused automated tests pass.",
                "Output stays inside the run workspace.",
            ]
        )
        content = "# Acceptance criteria\n\n" + "\n".join(
            f"{index}. {criterion}" for index, criterion in enumerate(criteria, start=1)
        )
        self._artifact(run_id, "acceptance_criteria", content + "\n", now)
        return True

    def _threat_model(self, run_id: str, now: datetime) -> bool:
        self._artifact(
            run_id,
            "threat_model",
            "# Threat model\n\nAssets: workspace and environment. Threats: path escape, secret leakage, "
            "untrusted worker output, and external commands. Controls: path confinement, allowlisted "
            "environment, structured validation, redaction, and blocked external tools.\n",
            now,
        )
        return True

    def _planning(self, run_id: str, now: datetime) -> bool:
        result = self._invoke(
            "planner", self._brief(run_id, "planner", "Plan a minimal tested word-count CLI.")
        )
        self._artifact(
            run_id,
            "implementation_plan",
            f"# Implementation plan\n\nPlanner result: {result.summary}\n\n"
            "1. Implement pure `count_words`.\n2. Add JSON CLI wrapper.\n"
            "3. Add focused unit tests.\n4. Run tests and a real smoke command.\n",
            now,
        )
        return True

    def _decomposition(self, run_id: str, now: datetime) -> bool:
        result = self._invoke(
            "orchestrator",
            self._brief(run_id, "orchestrator", "Create a dependency-aware task graph."),
        )
        self._artifact(
            run_id,
            "task_graph",
            f"# Task graph\n\nOrchestrator result: {result.summary}\n\n"
            "This dependency graph is enforced before each stage.\n\n"
            "- T1 implementation (depends on acceptance/planning/decomposition)\n"
            "- T2 automated verification (depends on T1)\n- T3 smoke and reviews (depends on T2)\n",
            now,
        )
        return True

    def _approval_gate(self, run_id: str, now: datetime) -> bool:
        self._artifact(
            run_id,
            "approval_gate",
            "# Approval required\n\nRigorous execution pauses before local implementation. "
            "Use Standard for this reversible MVP slice or add an approval adapter.\n",
            now,
        )
        return self._wait(run_id, RunStatus.BLOCKED, "approval_gate", now)

    def _brief(self, run_id: str, role: str, objective: str) -> WorkerBrief:
        workspace = self._workspace(run_id)
        return WorkerBrief(
            role=role,
            objective=objective,
            requirement_references=["normalized_request", "acceptance_criteria"],
            assumptions=[self._assumption(run_id)],
            constraints=["local-only", "deterministic", "structured output required"],
            acceptance_criteria=["Runnable CLI", "tests pass", "evidence is orchestrator-verified"],
            allowed_scope=str(workspace.resolve()),
            forbidden_actions=["push", "deploy", "publish", "network", "unrelated secret access"],
            dependencies=["specification", "implementation_plan"],
            expected_outputs=["app.py", "test_app.py", "README.md"],
            verification_commands=[[sys.executable, "-m", "unittest", "discover"]],
        )

    def _implementation(self, run_id: str, now: datetime) -> bool:
        brief = self._brief(run_id, "implementer", "Implement the accepted word-count CLI.")
        self._artifact(run_id, "worker_brief", brief.model_dump_json(indent=2), now)
        result = self._invoke("implementer", brief)
        if result.status != "ok" or not result.files:
            raise RuntimeError("implementation worker returned no usable files")
        output = self._workspace(run_id) / "output"
        if output.is_symlink():
            raise RuntimeError("worker output root cannot be a symlink")
        output.mkdir(parents=True, exist_ok=True)
        output_root = output.resolve()
        if output_root != output.absolute():
            raise RuntimeError("worker output root escapes workspace")
        written: list[str] = []
        for relative, content in result.files.items():
            relative_path = Path(relative)
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise RuntimeError(f"worker path escaped workspace: {relative}")
            parent = output
            for part in relative_path.parent.parts:
                candidate = parent / part
                if candidate.is_symlink():
                    raise RuntimeError(f"worker path escaped workspace: {relative}")
                candidate.mkdir(exist_ok=True)
                if not candidate.is_dir() or not candidate.resolve().is_relative_to(output_root):
                    raise RuntimeError(f"worker path escaped workspace: {relative}")
                parent = candidate
            destination = parent / relative_path.name
            if destination.is_symlink():
                raise RuntimeError(f"worker destination is a symlink: {relative}")
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(destination, flags, 0o644)
            with os.fdopen(descriptor, "w") as stream:
                stream.write(content)
            written.append(relative)
        for required in ("app.py", "test_app.py"):
            if not (output / required).is_file():
                raise RuntimeError(f"worker claim not verified; missing {required}")
        self._artifact(
            run_id,
            "implementation_result",
            "# Implementation result\n\n"
            f"Worker status: {result.status}\nSummary: {result.summary}\n"
            f"Verified files: {', '.join(sorted(written))}\n",
            now,
        )
        return True

    def _runner(self, run_id: str) -> CommandRunner:
        return CommandRunner(
            self._workspace(run_id),
            timeout_seconds=self.config.command_timeout_seconds,
            max_output_chars=self.config.max_output_chars,
        )

    def _verification(self, run_id: str, now: datetime) -> bool:
        evidence = self._runner(run_id).run(
            [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
            cwd=Path("output"),
        )
        self._artifact(run_id, "automated_verification", self._evidence(evidence), now)
        if evidence.exit_code != 0:
            raise RuntimeError("generated software tests failed")
        return True

    def _spec_review(self, run_id: str, now: datetime) -> bool:
        result = self._invoke(
            "spec_reviewer",
            self._brief(run_id, "spec_reviewer", "Review against acceptance criteria."),
            require_ok=False,
        )
        verification = self.read_artifact(run_id, "automated_verification")
        verdict = "PASS" if result.status == "ok" and "exit_code: 0" in verification else "FAIL"
        self._artifact(
            run_id,
            "specification_review",
            f"# Independent specification review\n\nVerdict: {verdict}\n"
            f"Reviewer status: {result.status}\nReviewer summary: {result.summary}\n"
            f"Reviewer evidence: {result.evidence or 'none'}\n"
            "Orchestrator evidence: generated tests exited successfully.\n",
            now,
        )
        if verdict != "PASS":
            raise RuntimeError("specification review failed")
        return True

    def _quality_review(self, run_id: str, now: datetime) -> bool:
        result = self._invoke(
            "quality_reviewer",
            self._brief(run_id, "quality_reviewer", "Review code quality and security."),
            require_ok=False,
        )
        app = (self._workspace(run_id) / "output" / "app.py").read_text()
        forbidden = ("shell=True", "eval(", "exec(", "pickle")
        findings = [item for item in forbidden if item in app]
        verdict = "PASS" if result.status == "ok" and not findings else "FAIL"
        self._artifact(
            run_id,
            "quality_review",
            f"# Independent quality/security review\n\nVerdict: {verdict}\n"
            f"Reviewer status: {result.status}\nReviewer summary: {result.summary}\n"
            f"Reviewer evidence: {result.evidence or 'none'}\n"
            f"Findings: {findings or 'none'}\nBoundary: static review plus executed tests; not a production sandbox.\n",
            now,
        )
        if verdict != "PASS":
            raise RuntimeError("quality review failed")
        return True

    def _smoke(self, run_id: str, now: datetime) -> bool:
        evidence = self._runner(run_id).run(
            [sys.executable, "app.py", "one two, three four"], cwd=Path("output")
        )
        self._artifact(run_id, "smoke_test", self._evidence(evidence), now)
        if evidence.exit_code != 0 or '"words": 4' not in evidence.stdout:
            raise RuntimeError("meaningful smoke test failed")
        return True

    def _delivery(self, run_id: str, now: datetime) -> bool:
        run = self.inspect(run_id)
        stages = self.storage.list_stages(run_id)
        selected = self.profile_stages(run.profile)
        skipped = [name for name in self.profile_stages("standard") if name not in selected]
        final_review = self._invoke(
            "final_reviewer",
            self._brief(run_id, "final_reviewer", "Produce evidence-backed delivery."),
            require_ok=False,
        )
        self._artifact(
            run_id,
            "final_review",
            "# Independent final review\n\n"
            f"Status: {final_review.status}\nSummary: {final_review.summary}\n"
            f"Evidence: {final_review.evidence or 'none'}\n",
            now,
        )
        if final_review.status != "ok":
            raise RuntimeError("final review rejected delivery")
        self._artifact(
            run_id,
            "delivery_report",
            "# Delivery report\n\n"
            "## Implemented and verified\n- Runnable word-count CLI\n- Focused automated tests\n"
            "- Independent specification and quality roles when selected by profile\n- Real smoke command\n\n"
            "## Implemented but not verified\n- Live Codex/Claude execution adapters are configured examples only.\n\n"
            f"## Assumptions/defaults\n- {self._assumption(run_id)}\n\n"
            f"## Skipped checks\n- {', '.join(skipped) if skipped else 'none'}\n\n"
            "## Blocked or degraded\n- none\n\n"
            "## Residual risks\n- Local subprocess controls are useful boundaries, not a hardened sandbox.\n"
            "- The deterministic MVP backend implements the demonstrated word-count vertical slice.\n\n"
            "## Evidence\n"
            + "\n".join(
                f"- {name}: {'completed' if name == 'delivery' else record.status}"
                for name, record in sorted(stages.items())
            )
            + "\n\n## Reproduce\nRun the generated `app.py` and inspect `smoke_test` and "
            "`automated_verification` artifacts through the factory CLI.\n",
            now,
        )
        return True

    def _evidence(self, evidence: CommandEvidence) -> str:
        stdout = evidence.stdout.rstrip() or "(empty)"
        stderr = evidence.stderr.rstrip() or "(empty)"
        return (
            "# Command evidence\n\n"
            f"status: {evidence.status}\nexit_code: {evidence.exit_code}\n"
            f"argv: {json.dumps(evidence.argv)}\ncwd: {evidence.cwd}\n"
            f"duration_seconds: {evidence.duration_seconds:.4f}\n"
            f"stdout:\n{stdout}\nstderr:\n{stderr}\n"
        )

    def _workspace(self, run_id: str) -> Path:
        path = self.config.state_dir / "runs" / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _artifact(self, run_id: str, kind: str, content: str, now: datetime) -> ArtifactRecord:
        directory = self._workspace(run_id) / "artifacts"
        directory.mkdir(parents=True, exist_ok=True)
        existing = [item for item in self.storage.list_artifacts(run_id) if item.kind == kind]
        version = len(existing) + 1
        path = directory / f"{version:03d}-{kind}.md"
        path.write_text(content)
        digest = hashlib.sha256(content.encode()).hexdigest()
        return self.storage.add_artifact(run_id, kind, path.resolve(), digest, now)
