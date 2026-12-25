B087: Thumbnail migration blocks later changes to the municipality table
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/217
Found: 2026-12-25, M1.027

Occurrences:
- 2026-12-25, M1.027. Upgrading an empty PostgreSQL test database through B083 fails when Alembic adds the new column to municipality in the same transaction as the private thumbnail backfill.

Error Lines:
- `asyncpg.exceptions.ObjectInUseError: cannot ALTER TABLE "municipality" because it is being used by active queries in this session`

Evidence before the fix:
- Migration `8f0a0c172b86` streams a join on image_asset, photograph, municipality and photo_move. Closing the SQLAlchemy streaming result leaves the PostgreSQL cursor open until the end of the transaction.

Known:
- The failure occurs even with no image assets. It prevents a fresh install from reaching B083. A database already upgraded past the thumbnail migration skips that query.

Unknown:
- Whether other drivers keep a cursor open after the stream ends.

Outcome:
- The thumbnail migration fetches 100 rows at a time from a named PostgreSQL cursor and explicitly closes it before Alembic continues. Existing databases that have applied this revision need no extra step.
- The migration tests now upgrade through the [B083](B083-tile-refresh-retry-downgrade.md) table change in one transaction, including on a fresh database.
