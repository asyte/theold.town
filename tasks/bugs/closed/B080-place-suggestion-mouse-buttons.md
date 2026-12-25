B080: Right-clicking a place suggestion opens it and click-only activation does nothing
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/178
Found: 2026-12-22, M1.037

Occurrences:
- 2026-12-22, M1.037. Typed `Pont` in Chromium with the Census fixtures and mocked outline service. Activated the first suggestion once with DOM click and once with the right mouse button.

Error Lines:
- The click-only action stayed at `/municipalities/new`. A right-click on Pontiac, Michigan opened `/municipalities/new?place=census%3A2665440`.

Evidence before the fix:
- `app/static/js/place-search.js:68-84` navigates on every mousedown, regardless of button. The option has no click handler.
- `app/static/js/place-search.js:117-145` handles keyboard selection separately and closes the list when the field loses focus.

Outcome:
- A primary mouse press keeps focus in Name so the list stays open until the click selects a place. A standalone click also works. Right and middle clicks no longer select a place.
- Chromium tests check primary and standalone clicks, right and middle clicks, and the existing Arrow Down and Enter path.
