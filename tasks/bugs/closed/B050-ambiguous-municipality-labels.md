B050: Photo upload and transfer controls cannot distinguish towns with the same name
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/128
Found: 2026-12-19, M1.021

Occurrences:
- 2026-12-19, M1.021. Create Pontiac in Illinois and Pontiac in Michigan with distinct subdomains. Open the municipality switcher, New photo or the destination selector for moving a draft.

Error Lines:
- All three controls display two options labeled `Pontiac`. Only the underlying UUID values differ.

Evidence before the fix:
- `app/models/municipality.py:288-293` permits repeated names and requires unique subdomains.
- `app/admin/shell.py:51-61` selects only IDs and names. `app/templates/admin/base.html:44-46`, `app/admin/photos.py:108` and `app/admin/photo_edit.py:110` use those names as labels.

Known:
- Rendered controls in Chromium confirmed the duplicate labels. Selecting the wrong destination when moving a draft also transfers its private documents. The activity filter builds similarly ambiguous options in `app/admin/activity.py:180-195`.

Outcome:
- The switcher, photo list heading, upload form, draft destination and activity filter use the same labels. Repeated names show the unique subdomain, as in `Pontiac (pontiac-il)` and `Pontiac (pontiac-mi)`. Choices still submit UUIDs.
- Only towns visible to the user count toward a repeated name. The activity filter further limits its options to towns with visible entries.
- A Chromium test switches towns, uploads a photo, moves the draft and filters the log by visible label. An integration test covers whitespace in displayed names and a representative who can see only one of two towns with the same name.
