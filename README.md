# Software Factory

A CLI-first, local-first MVP for turning informal software requests into persisted, inspectable, evidence-backed runs. The current deterministic vertical slice builds and verifies a small Python word-count CLI; the orchestration core is framework-neutral and worker backends are configured by role.

## Requirements and setup

- Python 3.12
- [`uv`](https://docs.astral.sh/uv/)
- Git

From a fresh checkout:

```bash
uv sync --frozen --python 3.12
uv run software-factory --help
./scripts/quality.sh
```

No model credentials are needed for the deterministic backend or test suite.

## CLI workflow

```bash
STATE=.demo-state
uv run software-factory --state-dir "$STATE" submit \
  "Build a word-count CLI" --profile standard --json

# Replace RUN_ID with the submitted id.
uv run software-factory --state-dir "$STATE" run RUN_ID \
  --now 2026-01-01T00:00:00+00:00 --json
uv run software-factory --state-dir "$STATE" questions RUN_ID --json

# Either answer the question, or deterministically exercise the safe timeout default:
uv run software-factory --state-dir "$STATE" resume RUN_ID \
  --now 2026-01-01T00:05:01+00:00 --json

uv run software-factory --state-dir "$STATE" inspect RUN_ID --json
uv run software-factory --state-dir "$STATE" artifacts RUN_ID --json
uv run software-factory --state-dir "$STATE" show RUN_ID delivery_report
```

Other lifecycle commands:

```bash
uv run software-factory --state-dir "$STATE" answer RUN_ID QUESTION_ID "Treat punctuation as word boundaries."
uv run software-factory --state-dir "$STATE" retry RUN_ID verification
uv run software-factory --state-dir "$STATE" resume RUN_ID
uv run software-factory --state-dir "$STATE" cancel RUN_ID
```

`run` and `resume` are intentionally equivalent. Completed stages are skipped; interrupted `running` stages are attempted again and create versioned artifacts rather than overwriting prior evidence.

## What a Standard run does

1. Normalizes the request and records explainable risk classification.
2. Persists a clarification question, proposed default, consequence, deadline, and answer/default decision.
3. Writes a specification, acceptance criteria, plan, task graph, and bounded worker brief.
4. Uses a validated deterministic worker result to create the generated project inside the run workspace.
5. Independently runs the generated tests, specification review, quality/security review, and real CLI smoke test.
6. Writes a delivery report separating verified work, unverified integrations, assumptions, skipped checks, and residual risk.

Run state is in SQLite. Immutable/versioned artifacts and generated output live under `STATE/runs/RUN_ID/`.

## Profiles

- **Express:** focused gates for tiny, local, reversible work.
- **Standard:** default feature workflow with specification, planning, tests, two independent reviews, and smoke execution.
- **Rigorous:** adds threat modeling and pauses at a human approval gate before implementation.

Profile stage lists are TOML-configurable. Production, deployment, migration, customer-data, secret, payment, or destructive wording promotes a lighter request to Rigorous. Skipped Standard gates are recorded in the delivery report. Requests outside the deterministic word-count slice block honestly unless a non-fake implementation backend is configured.

## Configuration and backends

Use `--config PATH`; `--state-dir` overrides the configured state root. See `configs/` for deterministic, Codex CLI, Claude Code, local-model, and arbitrary-command examples.

Every role config includes backend, model, timeout, retry/context budget, cost class, environment allowlist, filesystem scope, concurrency, command, and output format. Subprocess workers receive a `WorkerBrief` JSON document on stdin and must emit exactly one valid `WorkerResult` JSON document on stdout. Their claims are not accepted as proof: the factory checks paths, files, command exit codes, and artifacts itself.

Worker retry budgets are bounded and enforced. Reviewer rejection is persisted and fails its stage. The configured planner and orchestrator summaries are retained in the plan and task graph; stage dependencies are enforced before execution.

Live Codex/Claude examples describe adapter boundaries only. They were not executed and may require a thin wrapper to normalize provider-specific output into `WorkerResult`.

## Quality suite

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
uv build
uv run software-factory --help
```

## Documentation

- [Architecture](docs/architecture.md)
- [Threat model and security boundary](docs/threat-model.md)
- [Adding workers and channel adapters](docs/extensions.md)
- [Example requests](examples/requests.md)

## Honest limitations

This is a complete MVP vertical slice, not a general-purpose code generator or production sandbox. The deterministic implementation backend targets the demonstrated word-count request. Worker role contracts, subprocess validation, configuration, persistence, retry semantics, and safety controls are real; provider-specific prompt/output wrappers, channel adapters, hardened isolation, cost accounting, and concurrent scheduling remain future work.
