"""Install the pinned `pmtiles` tool into the virtual environment.

    python scripts/install-pmtiles.py [--dest FOLDER] [--force]

See scripts/pmtilesinstall.py.
"""

import sys

import pmtilesinstall

if __name__ == "__main__":
    sys.exit(pmtilesinstall.main())
