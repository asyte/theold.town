B080: Right-clicking a place suggestion opens it and click-only activation does nothing
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/178
Found: 2026-12-22, M1.037

Occurrences:
- 2026-12-22, M1.037. Typed `Pont` in Chromium with the Census fixtures and mocked outline service. Activated the first suggestion once with DOM click and once with the right mouse button.

Error Lines:
- The click-only action stayed at `/municipalities/new`. A right-click on Pontiac, Michigan opened `/municipalities/new?place=census%3A2665440`.

Evidence:
- `app/static/js/place-search.js:68-84` navigates on every mousedown, regardless of button. The option has no click handler.
- `app/static/js/place-search.js:117-145` handles keyboard selection separately and closes the list when the field loses focus.

Known:
- A secondary mouse button selects a place unintentionally. A click event without a preceding mouse press cannot select it. The existing keyboard path is separate.

Unknown:
- Which assistive input devices send a standalone click in supported browsers.

Next Steps:
- Prevent blur on primary mouse down and select on click. Preserve Enter keyboard handling. Test primary click, standalone click, secondary click and keyboard selection.
