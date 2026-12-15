# Test data

- `basemap-pontiac.pmtiles`: a small basemap archive for the tile tests: Pontiac,
  Illinois (west -88.66, south 40.85, east -88.59, north 40.91) at zoom 0 to 12,
  cut on 2026-12-15 from the Protomaps daily build
  (`theoldtown basemap extract --bbox=-88.66,40.85,-88.59,40.91 --max-zoom 12`).
  Its low zoom levels cover the whole world. Map data © OpenStreetMap
  contributors, available under the Open Database License
  (https://www.openstreetmap.org/copyright).
- `gazetteer/`: rows from the 2025 US Census Gazetteer national files (places,
  county subdivisions, counties) for the place import and search tests: the
  Pontiacs, Springfields and a few names with accents or apostrophes, plus rows the
  import leaves out (a CCD, subdivisions that repeat a place). Public domain.
