from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from software_factory.models import CommandEvidence


class UnsafeCommandError(ValueError):
    pass


_SECRET = re.compile(r"(?i)(token|password|secret|api[_-]?key|authorization)(\s*[:=]\s*)([^\s]+)")


def redact(text: str) -> str:
    return _SECRET.sub(r"\1\2[REDACTED]", text)


class CommandRunner:
    def __init__(
        self,
        workspace: Path,
        env_allowlist: tuple[str, ...] = ("PATH", "HOME", "LANG"),
        timeout_seconds: int = 30,
        max_output_chars: int = 20_000,
    ) -> None:
        self.workspace = workspace.resolve()
        self.env_allowlist = env_allowlist
        self.timeout_seconds = timeout_seconds
        self.max_output_chars = max_output_chars

    def run(self, argv: list[str], cwd: Path = Path(".")) -> CommandEvidence:
        if not argv:
            raise UnsafeCommandError("empty command")
        absolute_cwd = (self.workspace / cwd).resolve()
        if not absolute_cwd.is_relative_to(self.workspace):
            raise UnsafeCommandError("command cwd escapes workspace")
        blocked = {"sudo", "ssh", "scp", "curl", "wget", "docker", "kubectl"}
        if Path(argv[0]).name in blocked:
            raise UnsafeCommandError(f"external or privileged command blocked: {argv[0]}")
        env = {key: os.environ[key] for key in self.env_allowlist if key in os.environ}
        started = time.monotonic()
        # argv is bounded by workspace policy and never interpreted by a shell.
        completed = subprocess.run(  # noqa: S603
            argv,
            cwd=absolute_cwd,
            env=env,
            text=True,
            capture_output=True,
            timeout=self.timeout_seconds,
            check=False,
            shell=False,
        )
        duration = time.monotonic() - started
        stdout = redact(completed.stdout[: self.max_output_chars])
        stderr = redact(completed.stderr[: self.max_output_chars])
        return CommandEvidence(
            argv=argv,
            cwd=str(absolute_cwd),
            exit_code=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration,
            status="passed" if completed.returncode == 0 else "failed",
        )
