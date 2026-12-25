# BARD bug template

Use the same title and sanitized report in GitHub and [theold.town](https://bardtracker.com/o/21/theold-town) (603).
Replace the placeholders. Keep status in each system's state field.

| Field | Value |
| --- | --- |
| Title | `B{bug_id:03d}: {bug_title}` |
| GitHub | Issue in `asyte/theold.town` with label `bug` |
| BARD | Bug with label `github`, state `unstarted`, at the **top of the backlog** |

## Description

Omit the issue URL line when opening the GitHub issue. Fill it in for BARD.
Repeat the occurrence entry for each separate observation.

```markdown
**Issue URL** {GitHub_issue_URL}

**Found** {date}, {related ticket ID and link if known}

**Occurrences**
- {Date, environment, steps to reproduce, expected result and actual result.}

**Error Lines**
- {Exact sanitized error or “No error shown”.}

**Evidence**
- {File and line, test, screenshot or other evidence and what it shows.}

**Known**
- {Confirmed facts and impact.}

**Unknown**
- {Open questions or unverified explanations.}

**Next Steps**
- {Investigation or fix and the regression test that would verify it.}
```
