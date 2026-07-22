from __future__ import annotations

import tomllib
from copy import deepcopy
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, Field


class RoleConfig(BaseModel):
    backend: str = "fake"
    model: str
    timeout_seconds: int = 120
    retry_budget: int = 1
    context_budget: int = 16_000
    cost_class: str = "standard"
    environment_allowlist: tuple[str, ...] = ("PATH", "HOME", "LANG")
    filesystem_scope: str = "run-workspace"
    concurrency: int = 1
    output_format: str = "json"
    command: list[str] = Field(default_factory=list)


class ProfileConfig(BaseModel):
    stages: list[str]
    explanation: str


def _profiles() -> dict[str, ProfileConfig]:
    return {
        "express": ProfileConfig(
            stages=[
                "intake",
                "risk_analysis",
                "clarification",
                "acceptance",
                "implementation",
                "verification",
                "smoke",
                "delivery",
            ],
            explanation="Tiny, local, reversible work with focused gates.",
        ),
        "standard": ProfileConfig(
            stages=[
                "intake",
                "risk_analysis",
                "clarification",
                "specification",
                "acceptance",
                "planning",
                "decomposition",
                "implementation",
                "verification",
                "spec_review",
                "quality_review",
                "smoke",
                "delivery",
            ],
            explanation="Ordinary feature work with independent reviews.",
        ),
        "rigorous": ProfileConfig(
            stages=[
                "intake",
                "risk_analysis",
                "clarification",
                "specification",
                "acceptance",
                "threat_model",
                "planning",
                "decomposition",
                "approval_gate",
                "implementation",
                "verification",
                "spec_review",
                "quality_review",
                "smoke",
                "delivery",
            ],
            explanation="Sensitive or consequential work with threat modeling and approval.",
        ),
    }


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


class FactoryConfig(BaseModel):
    state_dir: Path
    clarification_timeout_seconds: int = 300
    command_timeout_seconds: int = 30
    max_output_chars: int = 20_000
    roles: dict[str, RoleConfig] = Field(
        default_factory=lambda: {
            "planner": RoleConfig(model="fable-5", cost_class="strong"),
            "orchestrator": RoleConfig(model="fable-5", cost_class="strong"),
            "implementer": RoleConfig(model="deterministic-local", cost_class="cheap"),
            "verifier": RoleConfig(model="deterministic-local", cost_class="cheap"),
            "spec_reviewer": RoleConfig(model="gpt-5.6-sol", cost_class="strong"),
            "quality_reviewer": RoleConfig(model="gpt-5.6-sol", cost_class="strong"),
            "final_reviewer": RoleConfig(model="gpt-5.6-sol", cost_class="strong"),
        }
    )
    profiles: dict[str, ProfileConfig] = Field(default_factory=_profiles)

    @classmethod
    def from_toml(cls, path: Path, *, state_dir: Path | None = None) -> Self:
        defaults = cls(state_dir=state_dir or Path(".software-factory")).model_dump(mode="python")
        configured = tomllib.loads(path.read_text())
        if state_dir is not None:
            configured["state_dir"] = state_dir
        return cls.model_validate(_merge(defaults, configured))

    @property
    def database_path(self) -> Path:
        return self.state_dir / "factory.db"
