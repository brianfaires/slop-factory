{
  "role": "implementer",
  "objective": "Implement the accepted word-count CLI.",
  "requirement_references": [
    "normalized_request",
    "acceptance_criteria"
  ],
  "assumptions": [
    "Count whitespace-delimited tokens as words."
  ],
  "constraints": [
    "local-only",
    "deterministic",
    "structured output required"
  ],
  "acceptance_criteria": [
    "Runnable CLI",
    "tests pass",
    "evidence is orchestrator-verified"
  ],
  "allowed_scope": "/home/brian/software-factory/evidence/demo-state/runs/df81649c3075",
  "forbidden_actions": [
    "push",
    "deploy",
    "publish",
    "network",
    "unrelated secret access"
  ],
  "dependencies": [
    "specification",
    "implementation_plan"
  ],
  "expected_outputs": [
    "app.py",
    "test_app.py",
    "README.md"
  ],
  "verification_commands": [
    [
      "/home/brian/software-factory/.venv/bin/python3",
      "-m",
      "unittest",
      "discover"
    ]
  ],
  "completion_schema": "WorkerResult JSON"
}