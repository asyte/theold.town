B060: Map drawing buttons are visible when the drawing tools cannot run
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/138
Found: 2026-12-19, M1.026

Occurrences:
- 2026-12-19, M1.026. Configure overview tiles, disable JavaScript and open Map settings. Inspect the Draw an area and Change an area controls.

Error Lines:
- Both buttons were visible and enabled but did nothing. Chromium reported a 96 px tall toolbar with computed `display: flex` at a 320 px viewport.

Evidence before the fix:
- `app/templates/admin/municipality_map.html:60-66` marks the toolbar as hidden until initialization.
- `app/static/css/admin.css:528-533` unconditionally assigns a flex layout. `app/static/js/map-settings.js:249-251` attempts to reveal the controls only after setup.

Known:
- Chromium showed the controls while their parent still had `hidden`. The same CSS applies when initialization fails before the drawing handlers are ready. The manual GeoJSON field remains available.

Outcome:
- The toolbar uses flex layout only after the drawing tools remove the `hidden` attribute. Until then it takes up no space and its buttons stay hidden.
- Chromium tests at 320 px check that the toolbar stays hidden and the GeoJSON field remains editable with JavaScript disabled or when Terra Draw fails to load. The working map test checks the flex layout after setup and draws and saves an area.
