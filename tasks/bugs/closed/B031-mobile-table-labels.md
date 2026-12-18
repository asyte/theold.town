B031: Mobile layouts hide the meaning of session and activity values
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/69
Found: 2026-12-16, M1.021

Occurrences:
- 2026-12-16, M1.021. Open Account with a session whose sign-in and last-active times differ. Compare the table at 800 and 375 CSS pixels. Also inspect an activity entry with both a before and an after value.

Error Lines:
- At 375 px Chromium exposed “3 hours ago” and “10 minutes ago” without “Signed in” or “Last active”. The labels were present at 800 px.

Evidence before the fix:
- `app/static/css/admin.css:322-334,423-437` hides the header rows and stacks cells below 40rem.
- `app/templates/admin/account.html:63-77` and `app/templates/admin/activity_entry.html:27-36` rely on those headers to label the values.

Known:
- The account labels disappeared from both the visible page and the browser accessibility snapshot. The same responsive rule hides Before and After on the activity comparison table.

Outcome:
- The session table, activity log, activity comparison and municipality list now show translated labels with stacked values. The original column headers stay available to screen readers, which ignore the repeated visual labels. The photo list keeps its sort links.
- A Chromium regression test checks all four tables at 375 and 800 CSS pixels, including a session signed in three hours ago and active ten minutes ago, and a change to a municipality's name.
