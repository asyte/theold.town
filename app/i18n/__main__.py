"""`python -m app.i18n extract [--check]` and `python -m app.i18n check`.

- `extract` writes `app/i18n/messages.pot` from the code and templates. With
  `--check` it writes nothing and exits 1 if the template is out of date.
- `check` reports how complete each catalog is, and exits 1 if a language marked
  complete in `languages.toml` has a missing or fuzzy string.
"""

import argparse
import sys
from pathlib import Path

from app.i18n.catalogs import Catalogs, Completeness, LanguageConfigError, completeness
from app.i18n.extract import TEMPLATE_PATH, update_template


def run_extract(*, check: bool) -> int:
    changed = update_template(check=check)
    if not changed:
        print(f"{TEMPLATE_PATH.name} is up to date.")
        return 0
    if check:
        print(
            f"{TEMPLATE_PATH.name} is out of date: run `python -m app.i18n extract` "
            "and commit the result.",
            file=sys.stderr,
        )
        return 1
    print(f"Wrote {TEMPLATE_PATH}. Now run `pybabel update` (see CONTRIBUTING.md).")
    return 0


def run_check(directory: Path | None = None) -> int:
    try:
        catalogs = Catalogs(directory) if directory else Catalogs()
    except (LanguageConfigError, OSError) as exc:
        print(f"Cannot read the catalogs: {exc}", file=sys.stderr)
        return 1
    if not catalogs.template_path.exists():
        print(f"{catalogs.template_path} is missing: run `python -m app.i18n extract`.")
        return 1

    results = [completeness(catalogs, language) for language in catalogs.languages.values()]
    failed = [result for result in results if result.language.complete and not result.ok]
    print(f"{'Language':<10} {'Translated':>16}  Status")
    for result in results:
        print(f"{result.language.code:<10} {_fraction(result):>16}  {_status(result)}")
    for result in failed:
        print(f"\n{result.language.code} is marked complete but is not:", file=sys.stderr)
        for text in result.missing:
            print(f"  missing: {text}", file=sys.stderr)
        for text in result.fuzzy:
            print(f"  fuzzy:   {text}", file=sys.stderr)
    return 1 if failed else 0


def _fraction(result: Completeness) -> str:
    return f"{result.translated}/{result.total} ({result.percent:.0f}%)"


def _status(result: Completeness) -> str:
    if result.language.is_source:
        return "source language"
    problems = []
    if result.missing:
        problems.append(f"{len(result.missing)} missing")
    if result.fuzzy:
        problems.append(f"{len(result.fuzzy)} fuzzy")
    detail = ", ".join(problems) or "all translated"
    if result.language.complete:
        return f"complete: {detail}" + ("" if result.ok else "  << FAIL")
    return f"in progress: {detail}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.i18n", description="Interface translation tools."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    extract = commands.add_parser("extract", help="update app/i18n/messages.pot")
    extract.add_argument(
        "--check", action="store_true", help="write nothing; exit 1 if out of date"
    )
    check = commands.add_parser("check", help="report each catalog's completeness")
    check.add_argument("--dir", type=Path, help=argparse.SUPPRESS)  # for tests
    args = parser.parse_args(argv)
    if args.command == "extract":
        return run_extract(check=args.check)
    return run_check(args.dir)


if __name__ == "__main__":
    sys.exit(main())
