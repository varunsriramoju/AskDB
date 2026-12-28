"""Unit tests for the sliding-window rate limiter."""

from app.rate_limit import RateLimiter


def test_allows_up_to_limit_then_blocks():
    limiter = RateLimiter(max_requests=10, window_seconds=60)
    for _ in range(10):
        allowed, retry_after = limiter.is_allowed("127.0.0.1")
        assert allowed is True
        assert retry_after == 0

    allowed, retry_after = limiter.is_allowed("127.0.0.1")
    assert allowed is False
    assert retry_after >= 1


def test_limits_are_per_client_key():
    limiter = RateLimiter(max_requests=2, window_seconds=60)
    assert limiter.is_allowed("10.0.0.1")[0] is True
    assert limiter.is_allowed("10.0.0.1")[0] is True
    assert limiter.is_allowed("10.0.0.1")[0] is False
    assert limiter.is_allowed("10.0.0.2")[0] is True
