import json
import subprocess
import sys
from pathlib import Path


def cli(state: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "software_factory", "--state-dir", str(state), *args],
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_submit_inspect_answer_resume_and_artifacts(tmp_path: Path) -> None:
    state = tmp_path / "state"
    submitted = cli(
        state,
        "submit",
        "Build a word-count CLI",
        "--profile",
        "standard",
        "--now",
        "2026-01-01T00:00:00+00:00",
        "--json",
    )
    assert submitted.returncode == 0, submitted.stderr
    submitted_data = json.loads(submitted.stdout)
    run_id = submitted_data["id"]
    assert submitted_data["created_at"] == "2026-01-01T00:00:00Z"
    waiting = cli(state, "run", run_id, "--now", "2026-01-01T00:00:00+00:00", "--json")
    assert json.loads(waiting.stdout)["status"] == "waiting"
    questions = cli(state, "questions", run_id, "--json")
    question_id = json.loads(questions.stdout)[0]["id"]
    answered = cli(
        state,
        "answer",
        run_id,
        question_id,
        "Treat punctuation as word boundaries.",
        "--now",
        "2026-01-01T00:01:00+00:00",
        "--json",
    )
    assert answered.returncode == 0
    completed = cli(state, "resume", run_id, "--json")
    assert json.loads(completed.stdout)["status"] == "completed"
    inspected = cli(state, "inspect", run_id, "--json")
    assert json.loads(inspected.stdout)["current_stage"] == "delivery"
    artifacts = cli(state, "artifacts", run_id, "--json")
    assert "delivery_report" in {item["kind"] for item in json.loads(artifacts.stdout)}


def test_cli_rejects_unknown_profile(tmp_path: Path) -> None:
    result = cli(tmp_path, "submit", "Do a thing", "--profile", "reckless")
    assert result.returncode != 0
    assert "invalid choice" in result.stderr


def test_cli_can_cancel_a_run(tmp_path: Path) -> None:
    state = tmp_path / "state"
    submitted = cli(state, "submit", "Build a word-count CLI", "--json")
    run_id = json.loads(submitted.stdout)["id"]
    cancelled = cli(state, "cancel", run_id, "--json")
    assert cancelled.returncode == 0
    assert json.loads(cancelled.stdout)["status"] == "cancelled"
