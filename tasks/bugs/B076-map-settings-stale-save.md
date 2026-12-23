B076: A zoom change in an older tab can restore superseded tile areas
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/193
Found: 2026-12-22, M1.026

Occurrences:
- 2026-12-22, M1.026. Saved a polygon with a western edge at `-88.64`. Opened two tabs, extended the edge to `-88.65` in one, then changed only the zoom in the older tab.

Error Lines:
- After the zoom save, the western edge reverted to `-88.64` and the zoom was `13`. The test recorded three tile job requests in total, including the original setup.

Evidence:
- `app/templates/admin/municipality_map.html:55-105` submits the entire GeoJSON together with the default view.
- `app/admin/map_settings.py:299-307,376-400` compares the posted polygon to the latest saved geometry. A stale polygon counts as an intentional area edit, sets tiles pending and queues generation.

Known:
- The area can shrink or expand without the user editing it. The existing worker checks handle an older job finishing late, but the old form is treated as a new edit. The test intercepted job requests before sending them.

Unknown:
- Whether a view-only edit should be merged if the newer areas still intersect it.

Next Steps:
- Check a revision for the view and areas before saving. Exclude worker status changes from the comparison. Test that a stale zoom save cannot reverse an area edit or schedule unnecessary regeneration.
