"""Drop the development and test databases and create them again, empty.

    python scripts/dev-db-reset.py [--yes]

Everything in both databases is lost. The role is kept. See scripts/devdb.py.
"""

import sys

import devdb


async def main() -> None:
    parser = devdb.argument_parser("Drop the development and test databases and create them again.")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args()
    target = devdb.load_target()
    names = " and ".join(target.databases)
    if not args.yes:
        answer = input(f"Delete everything in {names} on {target.host}:{target.port}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing changed.")
            return
    connect = devdb.admin_connector(target, args.admin_user, None)
    await devdb.drop(target, connect)
    await devdb.setup(target, connect)
    print("Done. The databases are empty; `alembic upgrade head` (or dev-start.py) adds tables.")


if __name__ == "__main__":
    sys.exit(devdb.run(main))
