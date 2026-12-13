# Contributing

Work is planned as tasks in [tasks/](tasks/README.md). Each task is about one pull request.

## Branches

Name a branch after its task: `m1.003-configuration`, which is the task ID in lowercase followed by a short slug. For a bug, use `bug/short-description`.

## Commits

Start the commit subject with the task ID:

```
M1.003: Load settings from .env with pydantic-settings
```

Keep each commit focused. When a task is done, set its `Status:` line to `Closed` in the same pull request.

## Checks and tests

With `.venv` activated (see [README.md](README.md#run-locally)):

```sh
ruff check
ruff format --check
mypy app
python -m pytest
```

Development is on Windows and production is Linux, so code must work on both. Use `pathlib` for paths, call no shell-specific commands, and prefer libraries with wheels for both systems over Linux-only command-line tools.

`pre-commit install` runs ruff and mypy on every commit. mypy is strict on `app/`. For an untyped library, add a narrow per-module override in `pyproject.toml` and wrap the library in a small typed module; do not loosen strict mode.

Tests live in `tests/`: `unit/`, `integration/` (database and services) and `e2e/` (Playwright, added later).
