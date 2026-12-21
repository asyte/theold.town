B061: A long municipality option pushes the activity log beyond a phone screen
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/139
Found: 2026-12-19, M1.020

Occurrences:
- 2026-12-19, M1.020. Record activity for a municipality with a 100-character name. Open Activity log in a 320 CSS pixel viewport, leaving the filter set to All.

Error Lines:
- Chromium measured a 1,087 px document width and a 1,071 px municipality selector.

Evidence before the fix:
- `app/admin/activity.py:174-195` includes every visible municipality with activity in the filter options.
- `app/templates/admin/activity.html:14-20` places the selectors in the wrapping flex container styled by `app/static/css/admin.css:329-335`.

Known:
- The check rendered the actual template and CSS with a synthetic 100-character name. The field’s intrinsic width defeats wrapping. B030 constrained the navigation switcher, which is separate from this filter.

Unknown:
- Whether other native select implementations produce the same dimensions.

Outcome:
- Filter fields can shrink below the width of their longest option. Each select stays within its field.
- A Chromium test records activity with 100-character municipality and actor names. It checks for horizontal scrolling at 320 and 375 CSS pixels with All and Anyone selected and again with both long names selected.
