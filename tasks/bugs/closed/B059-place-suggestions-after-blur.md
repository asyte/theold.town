B059: Late place suggestions can cover Search after focus leaves the field
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/137
Found: 2026-12-19, M1.037

Occurrences:
- 2026-12-19, M1.037. On New municipality with United States selected, type `Pont` and Tab to Search within 200 ms. Let the suggestions arrive.

Error Lines:
- The suggestion list reopened over the focused Search button. A hit test at its center returned the Pontiac suggestion.

Evidence before the fix:
- `app/static/js/place-search.js:95-108,114-117,141` schedules the lookup and displays the response after blur has only hidden the list.
- `app/static/css/admin.css:454-468` positions the suggestions over the following controls.

Known:
- Chromium reproduced this with the shipped form, styles and a simulated lookup response. A click intended to search can choose the wrong result. B024 covered changes to the query and country.

Outcome:
- Leaving Name cancels the 200 ms timer and aborts any pending request. A late response can no longer reopen the list over Search. Returning to Name and pressing Arrow Down still reopens completed results for an unchanged search.
- Chromium tests cover tabbing to Search before the timer fires, releasing a delayed response after Tab and clicking Search, and reopening completed suggestions with the keyboard.
