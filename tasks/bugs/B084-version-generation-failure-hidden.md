B084: The admin photo page hides failed web copies of additional versions
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/181
Found: 2026-12-22, M1.031

Occurrences:
- 2026-12-22, M1.031. Published a test photo with a present-day version. Generated the original successfully, simulated a missing source during the second job, restored the source and opened the photo detail page.

Error Lines:
- The database showed `original=ready` and `present_day=failed`. The detail page returned 200 and displayed the version credit with no failure message, preparation status or alert. One reconciliation pass did not queue the failed version.

Evidence:
- `app/images/jobs.py:189-195` records a failure on the individual asset. Lines 204-220 select absent, pending or stale running assets for reconciliation.
- `app/admin/photos.py:183-188,207` passes the additional ImageAsset records to the template.
- `app/templates/admin/photo_detail.html:38-47,82-107` checks only the original for generation errors. Additional versions display their private thumbnails and review status.

Known:
- A usable private thumbnail can coexist with missing web copies. Celery can retry transient errors, but a persistent failure remains invisible here. The existing Regenerate web copies action applies to all eligible versions.

Unknown:
- Whether editors would benefit from a retry action for an individual version.

Next Steps:
- Show failures and pending generation next to each eligible published version. Distinguish versions awaiting review. Test a ready original with a failed second version and a successful retry.
