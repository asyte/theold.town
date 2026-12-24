B076: A zoom change in an older tab can restore superseded tile areas
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/193
Found: 2026-12-22, M1.026

Occurrences:
- 2026-12-22, M1.026. Saved a polygon with a western edge at `-88.64`. Opened two tabs, extended the edge to `-88.65` in one, then changed only the zoom in the older tab.

Error Lines:
- After the zoom save, the western edge reverted to `-88.64` and the zoom was `13`. The test recorded three tile job requests in total, including the original setup.

Evidence before the fix:
- `app/templates/admin/municipality_map.html:55-105` submits the entire GeoJSON together with the default view.
- `app/admin/map_settings.py:299-307,376-400` compares the posted polygon to the latest saved geometry. A stale polygon counts as an intentional area edit, sets tiles pending and queues generation.

Impact before the fix:
- The area can shrink or expand without the user editing it. The existing worker checks handle an older job finishing late, but the old form is treated as a new edit. The test intercepted job requests before sending them.

Outcome:
- The form carries a revision of the municipality ID, default centre, zoom and tile areas. Saving checks it under the municipality row lock. Tile worker updates and profile edits leave it valid.
- A stale or missing revision returns HTTP 409, even if the proposed view still intersects the newer areas. The editor can copy the submitted values and open the latest settings to reapply changes. The rejected save leaves the map, activity log and tile queue untouched.
- A two-tab Chromium test reproduced the old success redirect. It now verifies that the western edge stays at `-88.65` through the conflict and a fresh zoom save, with only the two intended tile jobs. Integration tests cover stale area edits after view changes, missing revisions and corrections after validation errors.
