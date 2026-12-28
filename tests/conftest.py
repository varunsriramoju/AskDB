"""Shared test configuration."""

import pytest

from app import main as app_main


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Keep API tests isolated from each other's rate-limit state."""
    app_main._rate_limiter.reset()
    yield
    app_main._rate_limiter.reset()
