import os
import tempfile

import pytest

from simbici import names, overture, places
from simbici.accounts import passwords

# Never keep the developer's computer awake (no caffeinate, no SetThreadExecutionState), in
# this process or in the servers the tests start; tests of keep_awake.py inject fakes.
os.environ["SIMBICI_KEEP_AWAKE"] = "off"

# Never touch the real data folder (~/.simbici, or the one from before the rename): a test that doesn't set
# its own home gets a throw-away one, and the old-name variables of the developer's shell don't
# leak in (tests/test_rename.py sets them on purpose).
for _k in [k for k in os.environ if k.startswith(names.LEGACY_ENV_PREFIX)]:
    del os.environ[_k]
os.environ["SIMBICI_HOME"] = tempfile.mkdtemp(prefix="simbici-tests-home-")


@pytest.fixture(autouse=True)
def offline_places(monkeypatch):
    """No test asks OpenStreetMap where a route is; tests that need an answer patch _request."""
    def refuse(lat, lon):
        raise OSError("offline in tests")
    monkeypatch.setattr(places, "_request", refuse)
    monkeypatch.setattr(places, "MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(places, "_failed_at", 0.0)


@pytest.fixture(autouse=True)
def offline_overture(monkeypatch):
    """No test downloads building heights from Overture Maps; tests that need them patch _range."""
    def refuse(*a, **k):
        raise OSError("offline in tests")
    monkeypatch.setattr(overture, "_range", refuse)
    monkeypatch.setattr(overture, "_get_json", refuse)
    monkeypatch.setattr(overture, "_failed", {})


@pytest.fixture(autouse=True)
def offline_breach_check(monkeypatch):
    """No test sends anything to the breached-password service."""
    def refuse(prefix):
        raise OSError("offline in tests")
    monkeypatch.setattr(passwords, "_pwned_range", refuse)


@pytest.fixture(scope="session")
def signing_key():
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def provider_keys(signing_key, monkeypatch):
    import base64
    from simbici.accounts.providers import Provider

    def encode(number):
        raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    numbers = signing_key.public_key().public_numbers()
    keys = [{"kid": "test", "kty": "RSA", "e": encode(numbers.e), "n": encode(numbers.n)}]

    async def local_keys(self):
        return keys

    monkeypatch.setattr(Provider, "_fetch_keys", local_keys)
    return keys
