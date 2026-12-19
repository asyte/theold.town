B041: Storage configuration accepts the same bucket for private and public files
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/79
Found: 2026-12-16, M1.012

Occurrences:
- 2026-12-16, M1.012. Construct S3 settings with identical example names for both bucket fields, then initialize the storage backend without contacting an external service.

Error Lines:
- Startup validation passed and the storage mapping contained only one distinct bucket.

Evidence before the fix:
- `app/config.py:185-195` checks whether the required S3 settings are present but never compares the bucket names.
- `app/storage/s3.py:50,65-66` routes both areas directly to the configured bucket values. M1.012 requires separate private and public buckets.

Known:
- Confirmed with synthetic settings and no network requests. This configuration cannot maintain the intended separation at the bucket level and can double-count namespace sizes. No real bucket or stored content was inspected.

Unknown:
- Whether any installation uses an identical name for both settings.

Outcome:
- With `STORAGE_BACKEND=s3`, settings reject identical bucket names at startup. The error names both `S3_PRIVATE_BUCKET` and `S3_PUBLIC_BUCKET`. `.env.example` documents the two-bucket requirement.
- Settings tests cover matching and distinct names, missing settings and local storage with unused S3 bucket names.
