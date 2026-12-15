"""Finding a municipality by name and fetching its official outline (M1.037).

- `gazetteer`: loads the US Census lists of places and county subdivisions into the
  `place` table (`theoldtown places import`).
- `search`: the local, trigram search over that table. Nothing leaves the server
  while the admin types; the homepage reuses it (M5.013).
- `outlines`: fetches an outline once a place is picked: from the Census's TIGERweb
  by GEOID, else from OpenStreetMap's Nominatim, the only option outside the US.
  Only the admin's lookup sends anything, and only the place's ID or name.
- `boundary`: cleans an outline in PostGIS and turns it into the municipality's
  first tile area and default view.
"""
