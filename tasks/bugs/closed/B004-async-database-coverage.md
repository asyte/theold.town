B004: Coverage misses code after asynchronous database calls
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/42
Found: 2026-12-16, M1.036

Occurrences:
- 2026-12-16, M1.036. All 1,175 tests passed on Linux and Windows, but the measured coverage was below 90%.

Error Lines:
- `FAIL Required test coverage of 90.0% not reached. Total coverage: 89.02%`

Evidence:
- [Linux coverage report](https://github.com/asyte/theold.town/actions/runs/49780423666) marked the reviewer and timestamp assignments in `app/admin/photo_versions.py` as missed.
- `tests/integration/test_photo_versions.py` verifies those values after posting the review.

Known:
- Async SQLAlchemy switches between greenlets. Tracking threads alone lost coverage after database calls. With thread and greenlet tracking, the seven existing version tests covered 88% of the routes module on Windows, up from 46% reported by the full suite.

Unknown:
- The extent of undercounting in earlier builds.

Outcome:
- Coverage tracks threads and greenlets together. All eight version integration tests passed with 99.10% branch-inclusive coverage of the routes module. The suite still measures all of `app/` with the same 90% floor.
