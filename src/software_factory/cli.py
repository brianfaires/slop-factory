from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from software_factory.config import FactoryConfig
from software_factory.storage import Storage
from software_factory.workflow import Factory


def _jsonable(value: BaseModel | list[Any]) -> Any:
    if isinstance(value, list):
        return [item.model_dump(mode="json") for item in value]
    return value.model_dump(mode="json")


def _emit(value: BaseModel | list[Any] | str, as_json: bool) -> None:
    if isinstance(value, str):
        print(json.dumps(value, indent=2) if as_json else value)
        return
    if as_json:
        print(json.dumps(_jsonable(value), indent=2))
    elif isinstance(value, list):
        for item in value:
            print(item.model_dump_json())
    else:
        print(value.model_dump_json(indent=2))


def _time(raw: str | None) -> datetime | None:
    return datetime.fromisoformat(raw) if raw else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="software-factory")
    parser.add_argument("--config", type=Path, help="TOML configuration file")
    parser.add_argument("--state-dir", type=Path, help="durable state root (overrides config)")
    commands = parser.add_subparsers(dest="command", required=True)

    submit = commands.add_parser("submit", help="submit an informal software request")
    submit.add_argument("request")
    submit.add_argument(
        "--profile", choices=("express", "standard", "rigorous"), default="standard"
    )
    submit.add_argument("--now", help="inject an ISO-8601 clock value")
    submit.add_argument("--json", action="store_true")

    for name in ("inspect", "questions", "artifacts"):
        command = commands.add_parser(name)
        command.add_argument("run_id")
        command.add_argument("--json", action="store_true")

    show = commands.add_parser("show", help="verify and print the latest artifact of a kind")
    show.add_argument("run_id")
    show.add_argument("kind")
    show.add_argument("--json", action="store_true")

    answer = commands.add_parser("answer")
    answer.add_argument("run_id")
    answer.add_argument("question_id")
    answer.add_argument("answer")
    answer.add_argument("--now")
    answer.add_argument("--json", action="store_true")

    for name in ("run", "resume"):
        command = commands.add_parser(name)
        command.add_argument("run_id")
        command.add_argument("--now")
        command.add_argument("--json", action="store_true")

    retry = commands.add_parser("retry")
    retry.add_argument("run_id")
    retry.add_argument("stage")
    retry.add_argument("--now")
    retry.add_argument("--json", action="store_true")
    cancel = commands.add_parser("cancel")
    cancel.add_argument("run_id")
    cancel.add_argument("--now")
    cancel.add_argument("--json", action="store_true")
    return parser


def run_cli(args: argparse.Namespace) -> int:
    if args.config:
        config = FactoryConfig.from_toml(args.config, state_dir=args.state_dir)
    else:
        config = FactoryConfig(state_dir=args.state_dir or Path(".software-factory"))
    factory = Factory(Storage(config.database_path), config=config)
    command = str(args.command)
    if command == "submit":
        _emit(factory.submit(args.request, profile=args.profile, now=_time(args.now)), args.json)
    elif command == "inspect":
        _emit(factory.inspect(args.run_id), args.json)
    elif command == "questions":
        _emit(factory.questions(args.run_id), args.json)
    elif command == "artifacts":
        _emit(factory.artifacts(args.run_id), args.json)
    elif command == "show":
        _emit(factory.read_artifact(args.run_id, args.kind), args.json)
    elif command == "answer":
        _emit(
            factory.answer(args.run_id, args.question_id, args.answer, now=_time(args.now)),
            args.json,
        )
    elif command in {"run", "resume"}:
        _emit(factory.execute(args.run_id, now=_time(args.now)), args.json)
    elif command == "retry":
        _emit(factory.retry(args.run_id, args.stage, now=_time(args.now)), args.json)
    elif command == "cancel":
        _emit(factory.cancel(args.run_id, now=_time(args.now)), args.json)
    else:
        raise AssertionError(f"unhandled command: {command}")
    return 0


def main() -> int:
    parser = build_parser()
    try:
        return run_cli(parser.parse_args())
    except (KeyError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
