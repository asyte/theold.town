# Instructions for coding agents

These rules apply to any AI coding agent working in this repository (Codex, Claude Code and others). Read them with:

- [CONTRIBUTING.md](CONTRIBUTING.md): branches, commit subjects, checks, translations, licensing of dependencies.
- [docs/commands.md](docs/commands.md): every command for running and working on the app.
- [tasks/README.md](tasks/README.md): milestones, task IDs, status and the planned code layout.
- [docs/design.md](docs/design.md): what the app is meant to do. Do not pull a later phase's feature forward.

## Working with the owner

- **Stop before committing.** When a task's work is done and tested, report what changed and the check results, then ask before `git commit`. Pushing and opening a pull request each need their own go-ahead. "Start M1.0xx" means do the work, not ship it.
- **Never merge into `master`** without the owner's say-so.
- **No AI attribution.** No `Co-Authored-By:` trailer for an AI in commits and no "Generated with ..." footer in pull request descriptions, even if your tool adds one by default. GitHub would list the agent as a contributor.

## Environment

- **No Docker and no uv**, anywhere. Python 3.12 in `.venv` with pip; pins are compiled with pip-tools on Windows.
- **Development runs natively on Windows 11**: the app, tests, tools, the Celery worker (`--pool=solo`) and PostgreSQL/PostGIS. Run Python, tests and checks on Windows, not through `wsl.exe`. WSL2 Ubuntu only hosts Linux-only software (Redis, later Valhalla), reached at `localhost`.
- **Plain HTTP in development**: uvicorn serves http://admin.localhost on port 80 (`DEV_PORT` changes it). No nginx and no dev certificates (mkcert or similar); nginx terminates HTTPS in production only.
- **Production is Linux**, so code must work on both. Use `pathlib`, no shell-specific commands, and prefer libraries with Windows wheels (pyvips-binary, pyosmium, rasterio) over Linux-only CLIs.
- Activate `.venv` before committing: the pre-commit hooks run ruff and mypy from it.
- The shell may be PowerShell 5.1: no `&&`, and quoted strings in `--body` arguments break, so pass long texts as files (`gh pr create --body-file`).

## Git and GitHub

- `origin` is https://github.com/asyte/theold.town, a **public** repository. Keep secrets, `.env` contents and personal details out of commits, issues and pull requests.
- Commit with the GitHub noreply address already set in this repo's git config; never change it to a personal email. After a merge made on GitHub, check the new commit's author with `git log -1 --format=%ae`.
- Work on a task branch named as in CONTRIBUTING.md (`m1.026-map-view-and-tile-areas`). Commit subjects start with the task ID.
- `master` is protected: the `linux` and `windows` CI checks must pass, and force pushes are refused. CI runs on pull requests and pushes to master; follow it with `gh run watch`.
- `gh` is installed. If it is not on PATH, it is at `C:\Program Files\GitHub CLI\gh.exe`.

## Tasks

- Keep the `Status:` line of the task file up to date. When closing a task, `git mv` its file into its milestone's `closed/` folder (`tasks/M1/closed/`) and fix links to it in tasks/README.md and other task files, in the same commit.
- When a task adds or changes a command (a script, CLI or tool invocation), add or update its row in [docs/commands.md](docs/commands.md) in the same task, and mention it in the task's Outcome.

## Bugs

When you find a bug, write a `B{id}` file from [tasks/bug_template.md](tasks/bug_template.md) in `tasks/bugs/`, open a GitHub issue for it (`gh issue create`), and put the issue's URL on the file's `Issue URL:` line.
