B045: Password recovery can update a different account after an email change
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/123
Found: 2026-12-19, M1.019

Occurrences:
- 2026-12-19, M1.019. During a simulated recovery, the account associated with the original email changed while the operator was entering the new password.

Error Lines:
- The command reported success for the address. The second account received the update and the reset event. The first account was unchanged.

Evidence before the fix:
- `app/cli.py:174-181` carries only the email across the interactive prompt and resolves the address again when saving.
- `app/cli.py:182-195` applies the change and records the event for the second lookup without comparing account IDs.

Known:
- The first check used mock users. A second check ran the CLI against two synthetic accounts in a rolled-back PostgreSQL transaction and simulated address reassignment during the prompt. The command exited successfully, changed only the second account and recorded its ID on the reset event.

Unknown:
- How often account maintenance overlaps an interactive recovery.

Outcome:
- `theoldtown password reset` keeps the original account ID and stored email across the prompt. It locks the account by ID and verifies the stored email before saving the password and reset event together.
- If the account disappeared or its email changed, the command exits with status 1 and asks the operator to check `theoldtown user list` and start again. Updated docs/commands.md and docs/ops/admin-recovery.md.
- PostgreSQL integration tests simulate an email change, reassignment to another account and deletion during the prompt. They verify that the reset changes no passwords and records no event.
