"""Fetch MapLibre, the pmtiles protocol, the map's fonts and sprites, and build the
map style, all from pinned and checked sources.

    python scripts/vendor-map-assets.py

Needs Node.js (for the style). See scripts/mapvendor.py.
"""

import sys

import mapvendor

if __name__ == "__main__":
    sys.exit(mapvendor.main())
