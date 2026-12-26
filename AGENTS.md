# Instructions for coding agents

These rules apply to any AI coding agent working in this repository (Codex, Claude Code and others). Read them with:

- [CONTRIBUTING.md](CONTRIBUTING.md): branches, commit subjects, checks, translations, licensing of dependencies.
- [docs/commands.md](docs/commands.md): every command for running and working on the app.
- [docs/design.md](docs/design.md): what the app is meant to do. Do not pull a later phase's feature forward.
- [Project decisions](docs/decisions/README.md) records the owner's design and implementation choices.

Use [BARD Tracker → theold.town](https://bardtracker.com/o/21/theold-town) (project ID `603`) for scope, priority, dependencies, estimates and status. Milestones are epics. Each work item is a **ticket**. BARD's tasks are checklist items within a ticket.

Older tickets link to historical snapshots in Git. The original scope may now span several tickets. Follow the live ticket and keep work records in BARD. Use the templates below without creating local copies for individual tickets.

## Working with the owner

- **Ask for any missing approvals.** Committing, pushing, opening a pull request and merging into `master` each require the owner's approval. "Start M2.001" covers implementation, testing and tracker updates only.
- **`CPPM`** (case-insensitive) means "I authorize commit, push, PR and merge." When the owner gives this instruction, carry out the remaining steps in order for the current work without asking again. Wait for both required CI checks to pass before merging into `master`. Follow the usual reporting and BARD updates at each step. Approval does not carry over to other work. Mentioning or defining the shorthand grants no approval.
- **No AI attribution.** No `Co-Authored-By:` trailer for an AI in commits and no "Generated with ..." footer in pull request descriptions, even if your tool adds one by default. GitHub would list the agent as a contributor.

## QA run

When the owner says `qa run` to start a session (case-insensitive), process any findings in that message and keep listening across messages until the owner says `end qa run` or otherwise ends the session. Discussing the phrase alone does not start a run.

- **File as you go.** The owner authorizes BARD tickets in project 603 and public GitHub issues for bugs without per-item approval. Keep replies brief so dictation can continue. This is triage only. Leave ticket states alone after filing. Wait for a separate request before starting work, investigating causes, testing or changing code.
- **Analyze each finding.** Check the intended behavior against the design, decisions and live tickets. Separate independent changes, group related details and apply follow-up corrections to the same records. Search for duplicates before filing. Reuse existing records and add any new evidence.
- **Broken or regressed behavior** is a Bug. Read the [bug template](docs/templates/bug.md) and follow [Bugs](#bugs). Use the same sanitized title and report in GitHub and BARD, with the issue URL added to BARD. Distinguish what the owner observed from what you verified. Mark missing details and suspected causes as unknown.
- **Requested improvements** go in BARD only. Read the [task template](docs/templates/task.md) and follow [Planning in BARD](#planning-in-bard). File a Feature for user-facing changes or a Chore for internal work. Include concrete tests and observable acceptance criteria.
- **Verify and report.** Read back each creation or update and return the linked ticket code and any GitHub issue link. If ambiguity blocks filing, ask a short question and continue with the other findings. At the end, recap created and updated records with links and flag anything still pending.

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

## Working a BARD ticket

1. Use the BARD Tracker tools with `project_id=603`. For a project code, search `list_project_tickets` with a filter such as `name:"M2.001" includedone:true` or `name:"B084" includedone:true`. Match the exact title prefix. Use the returned numeric ticket ID with `get_project_ticket` and for updates. Keep the project code for branches and commit subjects.
2. Read the description, comments, checklist, blockers, epic and referenced files. Check that the preceding milestone's required work and the linked **Needs** tickets are accepted. When asked for the next ticket, follow backlog order among eligible `unstarted` tickets. IDs are stable, even when splits change the order. Leave `deferred` work `unscheduled` until the owner reopens it.
3. As soon as work on a task begins, set its BARD ticket to `started` and read it back to verify the change. Do this before investigating a bug, writing tests or implementing changes. Preserve unrelated fields and other people's edits. If blocked, report what is missing. If BARD is unavailable, identify the lookup or update that could not be verified and keep any pending update in the handoff.
4. **Post progress comments in BARD as you work.** After marking the ticket `started`, add a brief comment with your plan. Add a new comment when you confirm a cause, complete a significant change, get test results, or encounter or resolve a blocker. Record what you learned or changed and what comes next. Before pausing or handing off unfinished work, make sure the latest comment covers what remains. Read back each comment to verify it was saved.
5. Run the ticket's required tests and the applicable checks in CONTRIBUTING.md. Update [docs/commands.md](docs/commands.md) for any added or changed command. Add a final **Outcome** comment to the ticket with the changes, check results, command documentation and any outstanding work. Keep the original requirements intact.
6. When the **Done when** criteria and tests pass, report the ticket link, changes and check results to the owner. Stop and ask before committing unless the owner already authorized the commit, including via `CPPM`. Keep the ticket `started` through the local commit.
7. Update the corresponding BARD ticket after each successful GitHub action. The owner's approval rules above still apply to the GitHub actions. Verify each tracker update by reading it back.
   - After pushing the task branch to GitHub, set the ticket to `finished`.
   - After opening the pull request, link it on the ticket and set the ticket to `delivered`. Keep it `delivered` on further pushes to that pull request.
   - After GitHub confirms the pull request merged, set the ticket to `accepted`.

## Planning in BARD

- Read [the task template](docs/templates/task.md) when creating or splitting tickets. Check for duplicates and find the highest existing code across all pages and states, including accepted and deferred tickets. Increment the suffix within the milestone. Use the epic's existing label (`m1.5`, `m2`, etc.). Choose Feature for user-facing work and Chore for internal groundwork or research.
- Estimate implementation and testing together using 1, 2, 3 or 5 points. **8 means split.** Give each piece independently testable scope. Keep the original ticket as the completion step so downstream links remain valid. Link prerequisites in **Needs**, order them before dependents and carry over the epic, source links and any deferral.
- Set the estimate field for Features. Keep Chores as Chores and put `**Estimate** 3 story points` (adjust the number) at the top of the description. Report Chore points separately from BARD's total.

## Bugs

- Search GitHub issues and BARD, including closed or accepted records, by bug ID, issue URL and symptoms. Reuse an existing report. For a new bug, reserve the next unused `Bnnn` across both systems and read [the bug template](docs/templates/bug.md). Remove secrets and personal data from evidence.
- Open a GitHub issue with the `bug` label (`gh issue create`) if missing. Use its URL in the BARD Bug description and apply the `github` label. For imports, use open GitHub bugs and preserve their IDs and evidence. If only one side succeeds, report its link and fill in the missing side on retry.
- **Always put new bugs first.** Read the first `state:unstarted` ticket in project 603 immediately before creating the Bug. Set `state=unstarted` and `before_id` to that ticket's numeric ID, omitting `before_id` for an empty backlog. Verify first position and preserve the relative order of existing tickets.
