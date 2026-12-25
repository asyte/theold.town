# BARD task template

Use this for a ticket in [theold.town](https://bardtracker.com/o/21/theold-town) (603).
Replace the placeholders. Keep status in BARD's state field.

| Field | Value |
| --- | --- |
| Title | `M{milestone}.{task_id:03d}: {task_title}` (for example `M1.5.009: Improve photo navigation`) |
| Type | Feature or Chore |
| Labels | Matching epic label, plus `deferred` if applicable |
| Initial state | `unstarted` in the backlog, `unscheduled` for deferred work |
| Estimate | 1, 2, 3 or 5 points. For a Chore, use the description line below instead. |

## Description

Keep the first line only for Chores. Repeat the link for each prerequisite or write `None`.

```markdown
**Estimate** {points} story points

**Needs** [{prerequisite_id}]({BARD_ticket_URL})

**Read First**
- {file or link} — {what to look for}

**Context**
- {Why this matters, prior decisions and any reason for deferral.}

**Do**
- {Specific changes and edge cases.}

**Not in scope**
- {Boundaries and links to related tickets.}

**Required tests**
- {Scenario, expected result and how to verify it.}

**Done when**
- {Observable acceptance criteria.}
```

## Outcome comment

At handoff, record what changed, checks and results, command documentation updates,
any remaining work and the PR link when available. Preserve the description above.
