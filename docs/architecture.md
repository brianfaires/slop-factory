# Architecture

## Shape

The package separates orchestration from execution:

- `cli.py` is the current ingestion adapter. Future channels call the same `Factory` methods.
- `workflow.py` owns profile selection, stage transitions, retry behavior, artifact provenance, and orchestrator-side verification.
- `storage.py` persists runs, stage attempts, clarification decisions, and artifact metadata in SQLite.
- `backends.py` defines role contracts, validated briefs/results, a deterministic backend, and a subprocess adapter.
- `runner.py` executes verification commands with workspace confinement, timeouts, bounded/redacted output, an environment allowlist, and no shell.
- `config.py` loads role and profile policy from TOML with typed validation.

The core imports no Hermes Agent code.

## Durable state model

A run has a status and current stage. Every selected stage has `pending`, `running`, `waiting`, `failed`, `completed`, or `skipped` state plus an attempt count and error. Before work begins, a stage is persisted as `running`; success or failure is persisted afterward. A process interruption therefore leaves an inspectable `running` stage. Resume increments that stage's attempt while already-completed stages remain untouched.

Cancellation is durable and prevents resume until an explicit stage retry reopens the run. Configured worker retry budgets are bounded. The persisted task graph is backed by workflow dependency checks, so a stage cannot run before its selected upstream stages complete.

Artifacts are append-only by `(run, kind, version)`. SQLite stores each artifact's absolute path and SHA-256 digest; `show` verifies the digest before returning content. Retry resets the selected stage and its downstream stages but does not erase prior artifacts.

## Workflow profiles

Express, Standard, and Rigorous are stage lists in `FactoryConfig`. Standard is the default. Rigorous adds a threat-model artifact and a blocking approval stage. This MVP does not fake an approval mechanism: it stops and reports the gate.

## Worker boundary

Each delegation receives a bounded `WorkerBrief`: objective, requirement references, assumptions, constraints, acceptance criteria, repository scope, forbidden actions, dependencies, expected outputs, verification commands, and output schema.

`WorkerResult` is validated with Pydantic. The implementation worker cannot accept its own work. The orchestrator confines paths, checks expected files, runs tests itself, invokes separate review roles, and executes the final smoke command.

Planner/orchestrator summaries drive their persisted artifacts. Specification, quality, and final reviewer results are persisted; any reviewer rejection fails the corresponding stage rather than being rewritten as PASS.

Role-specific backends are created from configuration. `DeterministicBackend` makes orchestration reproducible without credentials. `SubprocessBackend` provides the real process boundary for Codex/Claude wrappers, local models, and arbitrary command workers.

## Provenance

The original normalized request flows into clarification, specification, acceptance criteria, plans, task graph, worker brief, generated files, command evidence, reviews, and the delivery report. Each is independently inspectable rather than hidden in a conversational context.
