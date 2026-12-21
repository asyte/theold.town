B062: Switching municipality during version replacement targets the original instead
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/140
Found: 2026-12-19, M1.036

Occurrences:
- 2026-12-19, M1.036. With two municipalities available, choose Replace version on a colorization and proceed to Choose replacement. Before selecting a file, use the municipality switcher.

Error Lines:
- The return URL is `/photos/{id}/replace` without the version ID. The next confirmation asks to replace the original.

Evidence before the fix:
- `app/admin/photos.py:295-303,318-335` defaults a GET without `version` to the original. The selected asset ID travels in the confirmation POST body.
- `app/templates/base.html:11-14` and `app/templates/admin/base.html:48` derive the switcher return path from the request URL when no explicit return URL is provided.

Known:
- In Chromium, the upload action included the colorized version ID but the switcher’s hidden return field omitted it. A further confirmation and upload are required. Switching by itself deletes nothing.

Outcome:
- The replacement form includes the selected image ID in the switcher’s return URL. Switching municipalities restarts confirmation for that same image, including when it is the original.
- An integration test submits the municipality switcher from the upload form and verifies the image ID in the returned confirmation for both an original and a colorization.
