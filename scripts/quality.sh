#!/usr/bin/env bash
set -euo pipefail
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
uv build
uv run software-factory --help >/dev/null
