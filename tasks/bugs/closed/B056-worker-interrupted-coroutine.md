B056: A timed-out job can resume on the worker loop after being marked failed
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/134
Found: 2026-12-19, M1.011

Occurrences:
- 2026-12-19, M1.011. Simulate a Celery soft timeout while the worker loop is waiting for I/O from job A. Run job B on the same loop after the interrupted call reports failure.

Error Lines:
- The worker loop retained one pending task. The observed order was `start A`, `A failed`, `start B`, `A still acts`, `finish B`.

Evidence before the fix:
- `app/jobs/asyncio_support.py:28-33,44-52` reuses a single loop and calls `run_until_complete` without cancelling the unfinished task after an external interruption.
- `app/jobs/runner.py:72,148-161,231-235` excludes soft timeouts from automatic retries and reuses that loop to record failures.

Known:
- The Windows simulation raised `SoftTimeLimitExceeded` from the event loop while the coroutine was suspended. The coroutine later completed work after its wrapper had failed. This concerns an interruption outside the coroutine itself.

Unknown:
- How often a Linux worker receives a soft timeout at this point. The check simulated the interruption without using a Linux signal.

Outcome:
- Job execution and failure reporting now keep the asyncio task handle. If the loop is interrupted, the worker cancels the unfinished task and waits for its cleanup before reusing the loop. Celery receives the original timeout even if cleanup raises an exception.
- The regression test interrupts the loop with a job waiting for simulated I/O. It checks that cleanup runs before the failure is recorded, the timeout is reported once without a retry, and the next job runs on the same loop without the first job resuming. It covers both successful and failed cleanup.
