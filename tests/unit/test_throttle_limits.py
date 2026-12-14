"""How long a wait each number of failed sign-ins earns (app/auth/throttle.py)."""

from app.auth.throttle import EMAIL_LIMIT, IP_LIMIT, Limit


def test_waits_double_after_the_free_failures() -> None:
    limit = Limit(free=5, max_wait=900)
    assert [limit.wait_after(n) for n in range(8)] == [0, 0, 0, 0, 0, 2, 4, 8]


def test_waits_stop_at_the_cap() -> None:
    limit = Limit(free=5, max_wait=900)
    assert limit.wait_after(13) == 512
    assert limit.wait_after(14) == 900
    assert limit.wait_after(10**9) == 900  # no huge numbers worked out on the way


def test_the_limits_in_use() -> None:
    # Five tries for a mistyped password; more for an address several people share.
    assert EMAIL_LIMIT.wait_after(4) == 0
    assert EMAIL_LIMIT.wait_after(5) == 2
    assert IP_LIMIT.wait_after(19) == 0
    assert IP_LIMIT.wait_after(20) == 2
    # Never a lockout: the longest wait is a quarter of an hour.
    assert EMAIL_LIMIT.max_wait == IP_LIMIT.max_wait == 15 * 60
