B079: Indented text makes a draft photo preview scroll sideways on a phone
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/195
Found: 2026-12-22, M1.035

Occurrences:
- 2026-12-22, M1.035. At 320 CSS pixels in Chromium, entered a line beginning with four spaces followed by three repetitions of “Old station and depot records from Pontiac, Illinois. ”. Compared Live preview with the saved draft preview.

Error Lines:
- The editor stayed 320 px wide. The draft preview reached 1,441 px. Its `pre` element had 288 px available and a scroll width of 1,425 px.

Evidence before the fix:
- `app/markdown.py:8-18` keeps Markdown preformatted blocks.
- `app/templates/admin/photo_preview.html:6` includes `app/templates/public/photo.html:7`, which inserts the rendered text directly in the article.
- `app/static/css/admin.css:704-707` gives `pre` elements inside `#rendered-text` wrapping in the editor. The preview article falls outside that selector.

Outcome:
- The admin stylesheet now uses `white-space: pre-wrap` for preformatted text in the saved draft article as well as the live preview. Lines wrap while keeping spaces and line breaks.
- The Chromium upload test checks both previews at 320 CSS pixels with an indented sentence and a long unbroken word. It verifies the rendered indentation and checks that neither the text block nor the page scrolls sideways.
