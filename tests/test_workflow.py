import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from software_factory.backends import DeterministicBackend, WorkerBrief, WorkerResult
from software_factory.models import RunStatus, StageStatus
from software_factory.workflow import Factory

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_submit_persists_normalized_request_and_explainable_profile(factory: Factory) -> None:
    run = factory.submit("  Build a small word-count CLI.  ", profile="standard", now=NOW)
    persisted = factory.inspect(run.id)
    assert persisted.request == "Build a small word-count CLI."
    assert persisted.profile == "standard"
    assert persisted.risk_reasons
    assert persisted.status == RunStatus.READY


def test_clarification_waits_then_applies_safe_default_after_injected_time(
    factory: Factory,
) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    first = factory.execute(run.id, now=NOW)
    assert first.status == RunStatus.WAITING
    question = factory.questions(run.id)[0]
    assert question.proposed_default == "Count whitespace-delimited tokens as words."
    assert question.deadline == NOW + timedelta(seconds=60)
    assert question.answer is None
    completed = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert completed.status == RunStatus.COMPLETED
    answered = factory.questions(run.id)[0]
    assert answered.answer == answered.proposed_default
    assert answered.default_applied is True


def test_answer_before_deadline_is_used_in_specification(factory: Factory) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    question = factory.questions(run.id)[0]
    factory.answer(
        run.id,
        question.id,
        "Treat punctuation as word boundaries.",
        now=NOW + timedelta(seconds=10),
    )
    result = factory.execute(run.id, now=NOW + timedelta(seconds=11))
    assert result.status == RunStatus.COMPLETED
    assert "Treat punctuation as word boundaries." in factory.read_artifact(run.id, "specification")
    generated = factory.config.state_dir / "runs" / run.id / "output" / "app.py"
    behavior = subprocess.run(  # noqa: S603
        [sys.executable, str(generated), "one,two"], text=True, capture_output=True, check=False
    )
    assert behavior.stdout.strip() == '{"words": 2}'
    assert "`python app.py 'one,two'`" in factory.read_artifact(run.id, "acceptance_criteria")


def test_complete_standard_run_has_all_required_evidence_and_runnable_output(
    factory: Factory,
) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    result = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    names = {artifact.kind for artifact in factory.artifacts(run.id)}
    assert result.status == RunStatus.COMPLETED
    assert {
        "normalized_request",
        "risk_analysis",
        "specification",
        "acceptance_criteria",
        "implementation_plan",
        "task_graph",
        "worker_brief",
        "implementation_result",
        "automated_verification",
        "specification_review",
        "quality_review",
        "smoke_test",
        "delivery_report",
    } <= names
    smoke = factory.read_artifact(run.id, "smoke_test")
    assert '"words": 4' in smoke
    assert "exit_code: 0" in smoke
    assert not smoke.endswith("\n\n")
    assert not factory.read_artifact(run.id, "automated_verification").endswith("\n\n")
    assert "- delivery: completed" in factory.read_artifact(run.id, "delivery_report")


def test_interrupted_running_stage_is_resumed_without_repeating_completed_stages(
    factory: Factory,
) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    question = factory.questions(run.id)[0]
    factory.answer(run.id, question.id, question.proposed_default, now=NOW)
    factory.storage.set_stage(run.id, "specification", StageStatus.RUNNING, attempt=1)
    result = factory.execute(run.id, now=NOW)
    stages = factory.storage.list_stages(run.id)
    assert result.status == RunStatus.COMPLETED
    assert stages["specification"].status == StageStatus.COMPLETED
    assert stages["specification"].attempt == 2
    assert stages["intake"].attempt == 1


def test_retry_resets_selected_failed_stage_and_downstream(factory: Factory) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.storage.set_stage(run.id, "verification", StageStatus.FAILED, attempt=1)
    factory.retry(run.id, "verification")
    stages = factory.storage.list_stages(run.id)
    assert stages["verification"].status == StageStatus.PENDING
    assert stages["intake"].status == StageStatus.COMPLETED


def test_profiles_select_expected_quality_gates(factory: Factory) -> None:
    assert "spec_review" not in factory.profile_stages("express")
    assert {"spec_review", "quality_review"} <= set(factory.profile_stages("standard"))
    assert {"threat_model", "approval_gate"} <= set(factory.profile_stages("rigorous"))


def test_high_risk_request_is_promoted_and_blocks_at_approval(factory: Factory) -> None:
    run = factory.submit(
        "Migrate production customer records and deploy immediately",
        profile="standard",
        now=NOW,
    )
    assert run.profile == "rigorous"
    assert any("production-facing" in reason.casefold() for reason in run.risk_reasons)
    factory.execute(run.id, now=NOW)
    blocked = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert blocked.status == RunStatus.BLOCKED
    assert blocked.current_stage == "approval_gate"


class FlakyBackend:
    def __init__(self) -> None:
        self.planner_attempts = 0
        self.delegate = DeterministicBackend()

    def run(self, brief: WorkerBrief) -> WorkerResult:
        if brief.role == "planner":
            self.planner_attempts += 1
            if self.planner_attempts == 1:
                raise RuntimeError("transient planner failure")
        return self.delegate.run(brief)


def test_configured_worker_retry_budget_is_bounded(factory: Factory) -> None:
    flaky = FlakyBackend()
    factory.backends = {role: flaky for role in factory.config.roles}
    factory.config.roles["planner"].retry_budget = 1
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    question = factory.questions(run.id)[0]
    factory.answer(run.id, question.id, question.proposed_default, now=NOW)

    completed = factory.execute(run.id, now=NOW)

    assert completed.status == RunStatus.COMPLETED
    assert flaky.planner_attempts == 2


def test_cancelled_run_is_durable_and_cannot_resume(factory: Factory) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    cancelled = factory.cancel(run.id, now=NOW)
    assert cancelled.status == RunStatus.CANCELLED
    with pytest.raises(ValueError, match="cancelled"):
        factory.execute(run.id, now=NOW)


def test_cancelled_run_cannot_be_reopened_by_answering(factory: Factory) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    question = factory.questions(run.id)[0]
    factory.cancel(run.id, now=NOW)
    with pytest.raises(ValueError, match="cancelled"):
        factory.answer(run.id, question.id, question.proposed_default, now=NOW)
    assert factory.inspect(run.id).status == RunStatus.CANCELLED


def test_late_answer_cannot_override_clarification_default(factory: Factory) -> None:
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    question = factory.questions(run.id)[0]
    with pytest.raises(ValueError, match="deadline"):
        factory.answer(
            run.id,
            question.id,
            "Treat punctuation as word boundaries.",
            now=NOW + timedelta(seconds=301),
        )
    assert factory.inspect(run.id).status == RunStatus.WAITING


def test_unsupported_deterministic_request_blocks_honestly(factory: Factory) -> None:
    run = factory.submit("Build a tic-tac-toe game", now=NOW)
    assert run.status == RunStatus.BLOCKED
    assert any("deterministic backend supports only" in reason for reason in run.risk_reasons)
    with pytest.raises(ValueError, match="unsupported"):
        factory.execute(run.id, now=NOW)
    with pytest.raises(ValueError, match="policy-blocked"):
        factory.retry(run.id, "acceptance", now=NOW)
    assert factory.inspect(run.id).status == RunStatus.BLOCKED
    factory.cancel(run.id, now=NOW)
    with pytest.raises(ValueError, match="policy-blocked"):
        factory.retry(run.id, "acceptance", now=NOW)
    assert factory.inspect(run.id).status == RunStatus.CANCELLED


class RoleAwareBackend:
    def __init__(self, rejected_role: str | None = None) -> None:
        self.rejected_role = rejected_role
        self.delegate = DeterministicBackend()

    def run(self, brief: WorkerBrief) -> WorkerResult:
        if brief.role == self.rejected_role:
            return WorkerResult(
                status="fail",
                summary="REJECTED BY INDEPENDENT REVIEW",
                evidence=["missing requirement R1"],
            )
        if brief.role == "planner":
            return WorkerResult(status="ok", summary="CUSTOM PLAN FROM CONFIGURED PLANNER")
        return self.delegate.run(brief)


class SymlinkBackend:
    def __init__(self, outside: Path) -> None:
        self.outside = outside
        self.delegate = DeterministicBackend()

    def run(self, brief: WorkerBrief) -> WorkerResult:
        if brief.role == "implementer":
            self.outside.mkdir()
            (Path(brief.allowed_scope) / "output").symlink_to(
                self.outside, target_is_directory=True
            )
        return self.delegate.run(brief)


class NestedSymlinkBackend:
    def __init__(self, outside: Path) -> None:
        self.outside = outside
        self.delegate = DeterministicBackend()

    def run(self, brief: WorkerBrief) -> WorkerResult:
        result = self.delegate.run(brief)
        if brief.role == "implementer":
            output = Path(brief.allowed_scope) / "output"
            output.mkdir()
            self.outside.mkdir()
            (output / "linked").symlink_to(self.outside, target_is_directory=True)
            result.files["linked/new-directory/pwn.py"] = "outside = True\n"
        return result


def test_planner_result_drives_persisted_plan(factory: Factory) -> None:
    backend = RoleAwareBackend()
    factory.backends = {role: backend for role in factory.config.roles}
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert "CUSTOM PLAN FROM CONFIGURED PLANNER" in factory.read_artifact(
        run.id, "implementation_plan"
    )


def test_reviewer_rejection_is_persisted_and_fails_stage(factory: Factory) -> None:
    backend = RoleAwareBackend(rejected_role="spec_reviewer")
    factory.backends = {role: backend for role in factory.config.roles}
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    failed = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert failed.status == RunStatus.FAILED
    assert failed.current_stage == "spec_review"
    review = factory.read_artifact(run.id, "specification_review")
    assert "REJECTED BY INDEPENDENT REVIEW" in review
    assert "missing requirement R1" in review


def test_implementation_rejects_symlinked_output_root(factory: Factory, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    backend = SymlinkBackend(outside)
    factory.backends = {role: backend for role in factory.config.roles}
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    failed = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert failed.status == RunStatus.FAILED
    assert failed.current_stage == "implementation"
    assert not (outside / "app.py").exists()


def test_implementation_does_not_create_directories_through_nested_symlink(
    factory: Factory, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    backend = NestedSymlinkBackend(outside)
    factory.backends = {role: backend for role in factory.config.roles}
    run = factory.submit("Build a word-count CLI", now=NOW)
    factory.execute(run.id, now=NOW)
    failed = factory.execute(run.id, now=NOW + timedelta(seconds=61))
    assert failed.status == RunStatus.FAILED
    assert failed.current_stage == "implementation"
    assert not (outside / "new-directory").exists()
