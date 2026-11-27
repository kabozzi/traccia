import pytest

_clock = {"offset": 0}


@pytest.fixture(autouse=True)
def _fake_totp_clock(monkeypatch):
    """Ogni codice 2FA nei test usa un intervallo di 30 s nuovo (i codici non sono riutilizzabili)."""
    import time as _time

    import budget.core.security.totp as t
    monkeypatch.setattr(t, "_now", lambda: _time.time() + _clock["offset"])
    yield
