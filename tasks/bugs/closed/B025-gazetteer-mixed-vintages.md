B025: Local place imports can choose older ZIP files over newer text files
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/63
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. In a disposable import folder put the 2024 national ZIPs and the 2025 national text files for places, counties and county subdivisions. Run `find_files` on the folder.

Error Lines:
- The selector chose the 2024 files for all three categories despite the complete newer set.

Evidence before the fix:
- `app/places/gazetteer.py:111-122` looks for text files only when no ZIP exists for that category.
- `app/cli.py:426-433` uses the selected files for `theoldtown places import --from FOLDER`.

Known:
- Reproduced with local filenames. Selection is independent per category, so a folder with only one older ZIP can also mix years in the same database refresh.

Outcome:
- Local imports choose the newest year with all three national files. A partial newer release is skipped. ZIPs take precedence over text files only within the same year and category.
- If no year is complete, the command names the three required files and stops before loading the database.
- Regression tests cover newer text files alongside older ZIPs, mixed formats, incomplete years and the command's error message. Updated the `--from` help, `docs/commands.md` and `docs/ops/places.md`.
