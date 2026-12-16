B003: Admin photo detail overflows on narrow screens
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/38
Found: 2026-12-16, M1.034

Occurrences:
- 2026-12-16, M1.034. After publishing an 800 × 400 photo in Chromium, the admin detail page scrolled horizontally at a viewport width of 375 px.

Error Lines:
- `assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")` returned false.

Evidence:
- `tests/e2e/test_photo_publication_browser.py` opens the published photo on a narrow screen.
- `app/static/css/admin.css` removes the width limit for direct children of the main element. The selector takes precedence over `.photo-original`.

Known:
- The photo is a direct child of the main element and carries its stored width and height.

Unknown:
- Whether any other admin pages have the same problem.

Outcome:
- The photo rule now targets the image directly inside the main element. It keeps its aspect ratio and fits the available width. The Chromium test passed at 375 px with the overflow assertion in place.
