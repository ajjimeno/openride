import pytest

from openride import places
from openride.accounts import passwords


@pytest.fixture(autouse=True)
def offline_places(monkeypatch):
    """No test asks OpenStreetMap where a route is; tests that need an answer patch _request."""
    def refuse(lat, lon):
        raise OSError("offline in tests")
    monkeypatch.setattr(places, "_request", refuse)
    monkeypatch.setattr(places, "MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(places, "_failed_at", 0.0)


@pytest.fixture(autouse=True)
def offline_breach_check(monkeypatch):
    """No test sends anything to the breached-password service."""
    def refuse(prefix):
        raise OSError("offline in tests")
    monkeypatch.setattr(passwords, "_pwned_range", refuse)
