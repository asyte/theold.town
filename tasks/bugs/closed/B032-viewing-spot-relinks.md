B032: A saved unknown viewing spot can silently start following the camera
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/70
Found: 2026-12-16, M1.033

Occurrences:
- 2026-12-16, M1.033. On a draft leave the camera and viewing spot blank. Uncheck Same as camera, save, reopen placement, then add only the camera position.

Error Lines:
- Same as camera is checked again. Entering camera coordinates `42.638, -83.293` also fills the viewing spot.

Evidence before the fix:
- `app/admin/photo_placement.py:33-51,109-118` infers linkage from equality of the two positions, including when both are absent.
- `app/admin/photo_placement.py:77-79` and `app/static/js/photo-placement.js:14-34` copy the camera when the inferred flag is set.

Known:
- An isolated form round trip reproduced the reset. The help tells editors to uncheck this option to leave a spot unknown. The camera position alone does not establish a suitable public viewing spot.

Outcome:
- The placement editor saves Same as camera independently of the coordinates. New placements still start with the box checked.
- Existing placements keep their coordinates and start unchecked because the old data cannot distinguish an intentional link from two independent points. Editors can check the box to link them.
- Integration tests cover unknown, coincident and linked points across saves, including clearing a camera without JavaScript. Chromium checks that adding a camera after saving two cleared points leaves the viewing spot blank.
