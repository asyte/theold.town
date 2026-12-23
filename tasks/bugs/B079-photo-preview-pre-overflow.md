B079: Indented text makes a draft photo preview scroll sideways on a phone
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/195
Found: 2026-12-22, M1.035

Occurrences:
- 2026-12-22, M1.035. At 320 CSS pixels in Chromium, entered a line beginning with four spaces followed by three repetitions of “Old station and depot records from Pontiac, Illinois. ”. Compared Live preview with the saved draft preview.

Error Lines:
- The editor stayed 320 px wide. The draft preview reached 1,441 px. Its `pre` element had 288 px available and a scroll width of 1,425 px.

Evidence:
- `app/markdown.py:8-18` keeps Markdown preformatted blocks.
- `app/templates/admin/photo_preview.html:6` includes `app/templates/public/photo.html:7`, which inserts the rendered text directly in the article.
- `app/static/css/admin.css:704-707` gives `pre` elements inside `#rendered-text` wrapping in the editor. The preview article falls outside that selector.

Known:
- Ordinary text with spaces is enough. The draft preview used computed `white-space: pre`. No long unbroken word was needed.

Unknown:
- Whether the eventual public template will share the preview styles.

Next Steps:
- Give the article’s Markdown the same wrapping behavior as the editor while preserving indentation. Check both pages at 320 px with an indented line and a long unbroken word.
