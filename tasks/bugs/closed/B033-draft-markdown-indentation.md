B033: Saving a draft changes indentation shown in its Markdown preview
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/71
Found: 2026-12-16, M1.032

Occurrences:
- 2026-12-16, M1.032. Start the photo text with two lines, each indented by four spaces, such as `1901 Station Street` and `1902 Church Square`. Compare the live preview with the draft preview after saving.

Error Lines:
- The live preview renders a preformatted block. After save it renders a paragraph and the two lines run together.

Evidence before the fix:
- `app/static/js/photo-edit.js:24-33` and `app/admin/photo_edit.py:132-141` preview the raw text.
- `app/admin/photo_edit.py:283-286` strips all fields, including the leading spaces on the first Markdown line.

Known:
- Reproduced using the save function with a stub session and the real Markdown renderer. Removing leading spaces changes the parsed structure. The saved photograph no longer matches the editor’s preview.

Outcome:
- Saving a draft preserves Markdown indentation, trailing spaces and blank lines. Line endings are stored as LF. Whitespace-only text still clears the caption, and other metadata is still trimmed.
- Integration tests compare the live and saved previews for the same indented block. Chromium checks that the editor retains a leading blank line through a validation error and a save.
- The fix cannot recover spaces removed by earlier saves.
