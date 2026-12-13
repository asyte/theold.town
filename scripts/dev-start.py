"""Start the development processes listed in Procfile.dev. Ctrl+C stops them all.

    python scripts/dev-start.py [-f Procfile.dev] [-e .env]

See scripts/devrun.py for the Procfile format.
"""

import sys

import devrun

if __name__ == "__main__":
    sys.exit(devrun.main())
