# Threat model and security boundary

## Assets

- Files inside and outside the selected run workspace
- Environment variables and credentials
- Integrity of persisted run state and evidence
- Operator control over external, destructive, and deployment actions

## Trust boundaries

Informal requests, repository content, and worker output are untrusted. Configuration is administrator-controlled. SQLite and artifacts are local operator data. Worker statements are proposals, never verification evidence.

## Implemented controls

- Output paths are resolved and required to remain inside the run output directory.
- Verification commands run with `shell=False`, a controlled working directory, and timeouts.
- Only allowlisted environment variables are forwarded to command verification.
- Subprocess workers run from the brief's confined workspace with only their role's allowlisted environment.
- Captured stdout/stderr is bounded and common secret-like assignments are redacted.
- Structured worker payload strings are recursively redacted after JSON parsing, preserving schema validity.
- Obvious external/privileged tools are blocked by the command runner.
- Worker input/output uses typed JSON schemas; malformed results fail the stage.
- Artifact content has a persisted SHA-256 digest checked when read.
- Stage state is written before and after execution, enabling recovery without trusting memory.
- External writes, publication, deployment, and unrelated secret access are forbidden in every worker brief.
- Generated repository text is never interpreted as orchestration instructions.

## Known limitations

This is not a hardened sandbox. A locally executed subprocess runs as the current OS user; executable allowlisting, syscall isolation, resource cgroups, read-only mounts, and network namespaces are not implemented. Secret redaction is defensive, not exhaustive. SQLite has no multi-host lease protocol. Provider-specific wrappers may introduce their own logging or network behavior and must be reviewed before use.

Use a container or stronger OS sandbox before running untrusted live workers on sensitive repositories. Rigorous runs deliberately stop at an approval gate rather than implying authorization.
