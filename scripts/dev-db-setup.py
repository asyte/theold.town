"""Create the development role and databases and enable PostGIS. Safe to run again.

    python scripts/dev-db-setup.py

See scripts/devdb.py for what it does and docs/dev-setup.md for when to run it.
"""

import sys

import devdb


async def main() -> None:
    args = devdb.argument_parser(
        "Create the development role and databases and enable PostGIS."
    ).parse_args()
    target = devdb.load_target()
    print(f"Setting up {', '.join(target.databases)} on {target.host}:{target.port}")
    await devdb.setup(target, devdb.admin_connector(target, args.admin_user, None))
    print("Done.")


if __name__ == "__main__":
    sys.exit(devdb.run(main))
