# Contributing

Plan work in [BARD Tracker](https://bardtracker.com/o/21/theold-town) (project 603). Each milestone is an epic. Aim for one pull request per ticket. Use the [task template](docs/templates/task.md) or [bug template](docs/templates/bug.md) for new tickets. Put new bugs first in the backlog and link the GitHub issue.

Use the live ticket for scope, dependencies and status. Record added or changed commands in [docs/commands.md](docs/commands.md) and mention them in the ticket outcome.

## Branches

Name a branch after its task: `m1.003-configuration`, which is the task ID in lowercase followed by a short slug. For a bug, use `bug/short-description`.

## Commits

Start the commit subject with the task ID:

```
M1.003: Load settings from .env with pydantic-settings
```

Keep each commit focused. Use the ticket's project code (for example `M2.001` or `B084`) and link the BARD ticket in the pull request. Record the outcome and test results in BARD.

## Checks and tests

With `.venv` activated (see [README.md](README.md#run-locally)):

```sh
ruff check
ruff format --check
mypy
python -m pytest
```

Development is on Windows and production is Linux, so code must work on both. Use `pathlib` for paths, call no shell-specific commands, and prefer libraries with wheels for both systems over Linux-only command-line tools.

CI (`.github/workflows/ci.yml`) runs the same checks on Linux and Windows, plus the database tests, migration checks, translation checks and a coverage floor; see [docs/commands.md](docs/commands.md#continuous-integration).

`pre-commit install` runs ruff and mypy on every commit. mypy is strict on `app/` and the development tools in `scripts/`. For an untyped library, add a narrow per-module override in `pyproject.toml` and wrap the library in a small typed module; do not loosen strict mode.

Tests live in `tests/`: `unit/`, `integration/` (database and services) and `e2e/` (Playwright, added later).

## Translations

The interface is written in English and translated with gettext (Babel). Every string a visitor or representative sees must be marked for translation; a test renders each page in a pseudo-locale and fails on plain English text.

- Templates: `{{ _("Page not found") }}`, or `{% trans %}...{% endtrans %}` for text with variables or plurals. Use placeholders rather than joining pieces: `{{ _("Error %(code)s", code=status_code) }}`.
- Python, with a request: `_ = gettext(request)` (from `app.i18n`), then `_("...")`.
- Python, text defined before any request (a table of messages): `N_("...")` marks it for extraction; translate it with `gettext(request)` when it is shown.
- A comment starting `Translators:` just before a string (`{# Translators: ... #}` or `# Translators: ...`) is passed on to translators.

Files live in `app/i18n/`: `languages.toml` (the languages and whether each is complete), `messages.pot` (the template of every string) and `{locale}/LC_MESSAGES/messages.po` (one catalog per language; `fr_CA` for `fr-CA`).

After changing marked strings, extract them and commit the new template:

```sh
python -m app.i18n extract          # writes app/i18n/messages.pot (babel.cfg says from where)
python -m app.i18n extract --check  # in CI: fails if the template is out of date
```

Add a language, then update every catalog after each extraction:

```sh
pybabel init -i app/i18n/messages.pot -d app/i18n -l fr_CA   # once; add [fr-CA] to languages.toml with complete = false
pybabel update -i app/i18n/messages.pot -d app/i18n          # adds new strings, marks changed ones fuzzy
```

Translate the `.po` file with any PO editor (Poedit, Weblate, a text editor). There is no compile step: the app reads the `.po` files when it starts, so restart it to see changes. Fuzzy translations are never shown.

Check how complete each catalog is:

```sh
python -m app.i18n check
```

It exits non-zero if a language marked `complete = true` has a missing or fuzzy string. Only complete languages are offered to visitors (docs/design.md, Multilingual), so mark a language complete only when every string is translated and reviewed.

## License of contributions

By contributing, you agree that your contribution is licensed under the project's licenses: code under the [AGPL-3.0-or-later](LICENSE), documentation in `docs/` under [CC BY 4.0](docs/LICENSE). There is no contributor license agreement, and you keep your copyright. No per-file license headers are needed.

New dependencies must be compatible with AGPL-3.0-or-later. Permissive licenses (MIT, BSD, Apache-2.0, ISC), LGPL, GPL-3.0 and AGPL-3.0 are fine. Anything else needs an owner decision first; see [docs/decisions/0001-license.md](docs/decisions/0001-license.md).
