B024: US place suggestions reappear after changing countries
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/62
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. On New municipality, type `Pont` with United States selected and wait for suggestions. Change the country to France, refocus Name and press Arrow Down.

Error Lines:
- Chromium reopened the previous list with `Pontiac, Michigan (city)`. Enter can select it under the new country.

Evidence before the fix:
- `app/static/js/place-search.js:38-43,111-126` hides the menu but retains its results and reopens it without checking the current country.
- `app/static/js/place-search.js:84-101,135-137` allows a pending US search to populate the menu after the country changes.

Known:
- Reproduced in a local browser with the shipped script and a simulated place response. The form tells editors that autocomplete is for US places only.

Outcome:
- Changing the country or editing the name immediately clears the suggestions, keyboard selection and status message. It also cancels the timer and aborts any pending request. A late response can no longer replace newer results.
- Chromium tests cover completed and pending searches after both edits. Arrow Down still reopens an unchanged search after Escape, and Enter picks Inkster even when Pontiac arrives last.
