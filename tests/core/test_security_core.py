from datetime import timedelta

import pytest

from budget.core.security import auth, totp

APP_SECRET = "segreto-finto-applicazione-0123456789"


def test_totp_rfc6238_vector():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # "12345678901234567890" (vettore di prova RFC 6238)
    assert totp.code_at(secret, 59 // 30) == "287082"
    assert totp.verify(secret, "287082", now=59) == 1
    assert totp.verify(secret, "287082", now=59, last_counter=1) is None   # niente riutilizzo
    assert totp.verify(secret, "000000", now=59) is None
    assert totp.verify(secret, "12a456", now=59) is None
    assert "otpauth://totp/" in totp.provisioning_uri(secret)


def test_password_policy(conn):
    with pytest.raises(auth.AuthError):
        auth.set_password(conn, "corta")
    with pytest.raises(auth.AuthError):
        auth.set_password(conn, "aaaaaaaaaaaaaaaaaaaa")
    with pytest.raises(auth.AuthError):
        auth.set_password(conn, "12345678")
    auth.set_password(conn, "Gatto-24")          # 8 caratteri vari: accettata
    auth.set_password(conn, "una frase lunga e robusta 2026")
    h = auth.get_state(conn, "password_hash")
    assert h.startswith("$argon2id$")
    assert auth.verify_password(conn, "una frase lunga e robusta 2026")
    assert not auth.verify_password(conn, "sbagliata")


def test_bootstrap_hash_copied_and_weak_flagged(conn):
    from argon2 import PasswordHasher
    h = PasswordHasher().hash("corta12")
    assert auth.verify_password(conn, "corta12", bootstrap_hash=h)
    assert auth.get_state(conn, "password_hash") == h and auth.password_is_weak(conn)


def test_totp_secret_encrypted_and_recovery_codes(conn):
    sec = auth.start_enrollment(conn, APP_SECRET)
    assert sec not in str(conn.execute("SELECT * FROM auth_state").fetchall())
    codes = auth.confirm_enrollment(conn, APP_SECRET, totp.code_at(sec, int(totp._now() // 30)))
    assert len(codes) == 10 and auth.totp_enabled(conn)
    assert not any(c in str(conn.execute("SELECT * FROM recovery_codes").fetchall()) for c in codes)   # solo impronte
    assert auth.use_recovery_code(conn, codes[0].lower().replace("-", " "))
    assert not auth.use_recovery_code(conn, codes[0])      # monouso
    assert auth.recovery_codes_left(conn) == 9


def test_throttle_backoff_and_lock(conn):
    ip = "203.0.113.5"
    assert auth.throttle(conn, ip).allowed
    auth.record_attempt(conn, ip, "password", False)
    t = auth.throttle(conn, ip)
    assert not t.allowed and not t.locked and t.wait_seconds >= 1
    for _ in range(4):
        auth.record_attempt(conn, ip, "password", False)
    t = auth.throttle(conn, ip)
    assert t.locked and t.wait_seconds > 14 * 60
    # blocco per account: anche un altro indirizzo è bloccato
    assert auth.throttle(conn, "198.51.100.9").locked
    # dopo 15 minuti si sblocca
    later = auth._now() + timedelta(minutes=16)
    assert auth.throttle(conn, ip, now=later).allowed


def test_sessions_lifecycle(conn):
    tok = auth.create_session(conn, "password_ok", "203.0.113.1", "Mozilla/5.0 (iPhone) CriOS/1", "IT")
    s = auth.get_session(conn, tok)
    assert s.stage == "password_ok" and (s.expires_at - auth._now()) <= timedelta(minutes=5)
    auth.activate_session(conn, tok, remember=True)
    s = auth.get_session(conn, tok)
    assert s.stage == "active" and (s.expires_at - auth._now()) > timedelta(days=29)
    assert conn.execute("SELECT COUNT(*) FROM auth_sessions WHERE token_hash=?", (tok,)).fetchone()[0] == 0  # solo impronta
    tok2 = auth.create_session(conn, "password_ok", "203.0.113.2", "x", None)
    auth.activate_session(conn, tok2, remember=False)
    assert (auth.get_session(conn, tok2).expires_at - auth._now()) <= timedelta(hours=12)
    assert auth.revoke_all(conn) == 2
    assert auth.get_session(conn, tok) is None and auth.get_session(conn, tok2) is None


def test_describe_and_approx():
    assert auth.describe_device("Mozilla/5.0 (iPhone; CPU iPhone OS) CriOS/120") == "Chrome su iPhone"
    assert auth.approx_ip("203.0.113.57") == "203.0.113.…"


def test_monitor_alerts_only_on_state_change(conn, monkeypatch):
    from budget import security_jobs as sj
    from budget.config import load_settings
    sent = []

    class N:
        name, sensitive_ok = "t", True

        def send(self, m):
            sent.append(m.title)
    s = load_settings(overrides={"BUDGET_PUBLIC_URL": "http://127.0.0.1:8766"})
    state = {"ok": True}
    monkeypatch.setattr(sj, "run_checks", lambda st: [("app", state["ok"], "x")])
    sj.run_monitor(conn, s, [N()])
    assert sent == []
    state["ok"] = False
    sj.run_monitor(conn, s, [N()]); sj.run_monitor(conn, s, [N()])
    assert sent == ["Budget: qualcosa non funziona"]
    state["ok"] = True
    sj.run_monitor(conn, s, [N()])
    assert sent[-1] == "Budget: tutto di nuovo funzionante" and len(sent) == 2
