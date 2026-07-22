import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from software_factory.backends import (
    DeterministicBackend,
    SubprocessBackend,
    WorkerBrief,
    build_backends,
)
from software_factory.config import FactoryConfig, RoleConfig
from software_factory.runner import CommandRunner, UnsafeCommandError


def test_configurable_model_defaults_are_not_workflow_constants(tmp_path: Path) -> None:
    config = FactoryConfig(state_dir=tmp_path)
    assert config.roles["planner"].model == "fable-5"
    assert config.roles["final_reviewer"].model == "gpt-5.6-sol"
    assert config.roles["planner"].timeout_seconds > 0


def test_toml_configuration_overrides_models_timeouts_and_profile_stages(tmp_path: Path) -> None:
    path = tmp_path / "factory.toml"
    path.write_text(
        "clarification_timeout_seconds = 9\n"
        "[roles.planner]\nmodel = 'custom-planner'\ntimeout_seconds = 17\n"
        "[profiles.express]\nstages = ['intake', 'risk_analysis', 'acceptance', 'delivery']\n"
    )

    config = FactoryConfig.from_toml(path, state_dir=tmp_path / "state")

    assert config.clarification_timeout_seconds == 9
    assert config.roles["planner"].model == "custom-planner"
    assert config.roles["planner"].timeout_seconds == 17
    assert config.roles["final_reviewer"].model == "gpt-5.6-sol"
    assert config.profiles["express"].stages[-1] == "delivery"


def test_backend_selection_is_built_from_role_configuration(tmp_path: Path) -> None:
    config = FactoryConfig(state_dir=tmp_path)
    config.roles["planner"] = RoleConfig(
        backend="subprocess",
        model="local-test",
        command=[sys.executable, "worker.py"],
        timeout_seconds=7,
    )

    backends = build_backends(config)

    assert isinstance(backends["planner"], SubprocessBackend)
    assert backends["planner"].timeout_seconds == 7


def test_deterministic_backend_generates_ruff_clean_python(tmp_path: Path) -> None:
    result = DeterministicBackend().run(WorkerBrief.minimal("implementer", "Build it", tmp_path))
    for relative, content in result.files.items():
        (tmp_path / relative).write_text(content)

    ruff = shutil.which("ruff")
    assert ruff is not None
    formatted = subprocess.run(  # noqa: S603
        [ruff, "format", "--check", str(tmp_path)], text=True, capture_output=True, check=False
    )
    checked = subprocess.run(  # noqa: S603
        [ruff, "check", str(tmp_path)], text=True, capture_output=True, check=False
    )

    assert formatted.returncode == 0, formatted.stdout
    assert checked.returncode == 0, checked.stdout


def test_command_runner_confines_cwd_and_redacts_secret_like_output(tmp_path: Path) -> None:
    runner = CommandRunner(workspace=tmp_path, env_allowlist=("PATH",), max_output_chars=1000)
    result = runner.run([sys.executable, "-c", "print('token=supersecretvalue123')"], cwd=Path("."))
    assert result.exit_code == 0
    assert "supersecretvalue123" not in result.stdout
    assert "[REDACTED]" in result.stdout
    with pytest.raises(UnsafeCommandError):
        runner.run([sys.executable, "-V"], cwd=Path(".."))


def test_subprocess_backend_requires_valid_structured_result(tmp_path: Path) -> None:
    script = tmp_path / "worker.py"
    script.write_text(
        "import json,sys; json.load(sys.stdin); print(json.dumps({'status':'ok','summary':'done','files':{},'commands':[]}))"
    )
    backend = SubprocessBackend(command=[sys.executable, str(script)], timeout_seconds=5)
    result = backend.run(WorkerBrief.minimal("planner", "Plan it", tmp_path))
    assert result.status == "ok"
    assert result.summary == "done"


def test_subprocess_backend_rejects_invalid_worker_claims(tmp_path: Path) -> None:
    script = tmp_path / "worker.py"
    script.write_text("print('not json')")
    backend = SubprocessBackend(command=[sys.executable, str(script)], timeout_seconds=5)
    with pytest.raises(ValueError, match="structured JSON"):
        backend.run(WorkerBrief.minimal("planner", "Plan it", tmp_path))


def test_subprocess_backend_confines_cwd_environment_and_redacts_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACTORY_SYNTHETIC_SECRET", "do-not-leak-this")
    script = tmp_path / "worker.py"
    script.write_text(
        "import json,os,sys; json.load(sys.stdin); "
        "print(json.dumps({'status':'ok','summary':'cwd=' + os.getcwd() + "
        "' token=' + os.getenv('FACTORY_SYNTHETIC_SECRET','missing')}))"
    )
    backend = SubprocessBackend(
        command=[sys.executable, str(script)],
        timeout_seconds=5,
        environment_allowlist=(),
        max_output_chars=1000,
    )

    result = backend.run(WorkerBrief.minimal("planner", "Plan it", tmp_path))

    assert f"cwd={tmp_path.resolve()}" in result.summary
    assert "do-not-leak-this" not in result.summary
    assert "[REDACTED]" in result.summary


def test_subprocess_backend_rejects_oversized_output(tmp_path: Path) -> None:
    script = tmp_path / "worker.py"
    script.write_text("print('x' * 101)")
    backend = SubprocessBackend(
        command=[sys.executable, str(script)], timeout_seconds=5, max_output_chars=100
    )
    with pytest.raises(ValueError, match="output limit"):
        backend.run(WorkerBrief.minimal("planner", "Plan it", tmp_path))
