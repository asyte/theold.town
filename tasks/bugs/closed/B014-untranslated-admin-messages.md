B014: Version deletion and session device descriptions bypass translation
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/52
Found: 2026-12-16, M1.008

Occurrences:
- 2026-12-16, M1.008. Extract the catalog, then compare the version-deletion message and a session device description with the extracted messages.

Error Lines:
- `Version deleted.` is missing from `messages.pot`. Device descriptions such as `Firefox on Windows` and `Unknown browser on unknown system` are assembled in English.

Evidence before the fix:
- `app/admin/photo_versions.py:132` calls `gettext(request)` inline with the deletion text. The extractor misses it.
- `app/auth/useragent.py:38-45` builds the English phrase. `app/admin/account.py:124` displays it verbatim in the device list.

Known:
- The checked-in template passes `extract --check`, but the extractor returned no entry for the deletion message. A complete catalog cannot translate all the interface text in these two flows.

Outcome:
- The version deletion confirmation uses an extractable gettext call. The regenerated template includes it, the device format with named placeholders, and the unknown browser and system labels.
- The account page translates stored summaries when rendering the session list. Existing sessions work without a migration, and browser and operating system names stay unchanged.
- Two PostgreSQL integration tests failed before the fix and passed afterwards. They check the confirmation after the redirect and the same signed-in devices in English and a pseudo-locale.
