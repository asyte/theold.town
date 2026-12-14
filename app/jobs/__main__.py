"""Queue background jobs from the command line.

    python -m app.jobs list                     the jobs the worker knows
    python -m app.jobs ping [MESSAGE]           queue the sample job; the worker logs it
    python -m app.jobs enqueue NAME [ARG ...]   queue a job by name

Arguments to `enqueue` are read as JSON when they parse (`42`, `"text"`,
`[1, 2]`), otherwise taken as text.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from app.jobs import celery_app, enqueue
from app.jobs.builtin import ping


def _argument(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _job_names() -> list[str]:
    celery_app.loader.import_default_modules()
    return sorted(name for name in celery_app.tasks if not name.startswith("celery."))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the jobs the worker knows")
    ping_parser = commands.add_parser("ping", help="queue the sample job")
    ping_parser.add_argument("message", nargs="?", default="pong")
    enqueue_parser = commands.add_parser("enqueue", help="queue a job by name")
    enqueue_parser.add_argument("name")
    enqueue_parser.add_argument("args", nargs="*", type=_argument)
    options = parser.parse_args(argv)

    if options.command == "list":
        print("\n".join(_job_names()))
        return 0
    if options.command == "ping":
        enqueue(ping, options.message)
        print(f"Queued app.jobs.ping({options.message!r}); the worker logs it.")
        return 0
    if options.name not in _job_names():
        print(f"No job named {options.name!r}; see `python -m app.jobs list`.", file=sys.stderr)
        return 2
    enqueue(celery_app.tasks[options.name], *options.args)
    print(f"Queued {options.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
