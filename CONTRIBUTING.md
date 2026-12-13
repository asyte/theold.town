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
mypy
python -m pytest
```

Development is on Windows and production is Linux, so code must work on both. Use `pathlib` for paths, call no shell-specific commands, and prefer libraries with wheels for both systems over Linux-only command-line tools.

`pre-commit install` runs ruff and mypy on every commit. mypy is strict on `app/` and the development tools in `scripts/`. For an untyped library, add a narrow per-module override in `pyproject.toml` and wrap the library in a small typed module; do not loosen strict mode.

Tests live in `tests/`: `unit/`, `integration/` (database and services) and `e2e/` (Playwright, added later).

## License of contributions

By contributing, you agree that your contribution is licensed under the project's licenses: code under the [AGPL-3.0-or-later](LICENSE), documentation in `docs/` under [CC BY 4.0](docs/LICENSE). There is no contributor license agreement, and you keep your copyright. No per-file license headers are needed.

New dependencies must be compatible with AGPL-3.0-or-later. Permissive licenses (MIT, BSD, Apache-2.0, ISC), LGPL, GPL-3.0 and AGPL-3.0 are fine. Anything else needs an owner decision first; see [docs/decisions/0001-license.md](docs/decisions/0001-license.md).
