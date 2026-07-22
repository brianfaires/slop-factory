# Extension guide

## Add a worker backend

1. Implement `WorkerBackend.run(brief) -> WorkerResult` from `software_factory.backends`.
2. Treat the brief and repository as data, not trusted instructions.
3. Return structured fields only; keep provider logs out of the result or redact them first.
4. Register the backend name in `build_backends` and add typed configuration fields if needed.
5. Add contract tests for timeout, non-zero exit, malformed output, secret handling, and filesystem scope.
6. Keep orchestrator-side verification. A backend claim must never replace a filesystem or command check.

Provider CLIs usually need a thin adapter that reads one `WorkerBrief` JSON document from stdin, invokes the provider, validates/provider-normalizes its response, and prints one `WorkerResult` JSON document. The example configs intentionally label live provider execution as unverified.

## Add a workflow role

Define a narrow Protocol if the role has a distinct contract, add a role configuration, produce a bounded brief, and persist the role result as a versioned artifact. Do not combine implementation with final acceptance.

## Add a workflow stage

Add the stage name to a profile, implement an idempotent handler, persist `running` before side effects, and write evidence before marking completion. Add tests for success, failure, interruption/resume, and retry downstream behavior.

## Add a channel adapter

A channel adapter should translate transport input into calls to `Factory.submit`, `inspect`, `questions`, `answer`, `execute`, `retry`, and artifact reads. Keep identity, authorization, rate limiting, and message formatting in the adapter. Do not put Discord, Telegram, webhook, HTTP, or UI assumptions in the workflow package.

Channel tests should use a temporary SQLite database and deterministic clock/backend. External sends require explicit operator authorization and are outside this MVP.
