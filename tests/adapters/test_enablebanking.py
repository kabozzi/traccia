"""Client Enable Banking con HTTP finto e chiave RSA generata al volo (nessuna rete)."""
import base64
import io
import json
import urllib.error

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from budget.adapters.bank.enablebanking import EnableBankingClient, parse_tx
from budget.core.banking.models import BankError, ConsentError, RateLimitError


@pytest.fixture
def keyfile(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    p = tmp_path / "app.pem"
    p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    p.chmod(0o600)
    return p, key.public_key()


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_jwt_is_valid_rs256(keyfile):
    p, pub = keyfile
    c = EnableBankingClient("app-finta-id", p)
    tok = c.jwt(now=1_800_000_000)
    h, pl, sig = tok.split(".")
    assert json.loads(b64d(h)) == {"typ": "JWT", "alg": "RS256", "kid": "app-finta-id"}
    claims = json.loads(b64d(pl))
    assert claims["iss"] == "enablebanking.com" and claims["aud"] == "api.enablebanking.com"
    assert claims["exp"] - claims["iat"] == 3600
    pub.verify(b64d(sig), f"{h}.{pl}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_rejects_world_readable_key(keyfile):
    p, _ = keyfile
    p.chmod(0o644)
    with pytest.raises(ValueError, match="permessi"):
        EnableBankingClient("x", p)


def test_transactions_request_and_parse(keyfile):
    seen = {}

    def opener(req, timeout):
        seen["url"], seen["auth"] = req.full_url, req.headers["Authorization"]
        return Resp(json.dumps({"transactions": [{
            "entry_reference": "R1", "transaction_amount": {"currency": "EUR", "amount": "12.50"},
            "credit_debit_indicator": "DBIT", "status": "BOOK", "booking_date": "2026-11-20",
            "value_date": "2026-11-20", "remittance_information": ["PAGAMENTO POS", "BAR FINTO"],
            "creditor": {"name": "Bar Finto"}, "bank_transaction_code": {"description": "Pagamento carta"}}],
            "continuation_key": "K2"}).encode())
    c = EnableBankingClient("app", keyfile[0], opener=opener)
    from datetime import date
    page = c.transactions("uid-1", date(2026, 9, 1), date(2026, 11, 27), strategy="longest")
    assert "date_from=2026-09-01" in seen["url"] and "strategy=longest" in seen["url"] and "continuation_key" not in seen["url"]
    assert seen["auth"].startswith("Bearer ")
    t = page.transactions[0]
    assert (t.amount_cents, t.status, t.counterparty, page.continuation_key) == (-1250, "booked", "Bar Finto", "K2")
    assert t.description == "PAGAMENTO POS BAR FINTO"


def test_credit_and_pending():
    t = parse_tx({"transaction_id": "T", "transaction_amount": {"amount": "100.00", "currency": "EUR"},
                  "credit_debit_indicator": "CRDT", "status": "PDNG", "booking_date": "2026-11-01",
                  "debtor": {"name": "Ditta Finta"}})
    assert t.amount_cents == 10000 and t.status == "pending" and t.counterparty == "Ditta Finta"
    assert t.mcc is None


def test_merchant_category_code_kept():
    t = parse_tx({"transaction_amount": {"amount": "-12.50", "currency": "EUR"}, "credit_debit_indicator": "DBIT",
                  "booking_date": "2026-11-01", "merchant_category_code": "5411"})
    assert t.mcc == "5411"


@pytest.mark.parametrize("status,body,exc", [
    (403, {"code": "EXPIRED_SESSION", "message": "Session expired"}, ConsentError),
    (429, {"message": "Too many requests"}, RateLimitError),
    (500, {"message": "boom"}, BankError),
    (403, {"message": "Application is not active"}, BankError),
])
def test_error_mapping(keyfile, status, body, exc):
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))
    c = EnableBankingClient("app", keyfile[0], opener=opener)
    with pytest.raises(exc) as ei:
        c.balances("uid")
    if "not active" in json.dumps(body):
        assert not isinstance(ei.value, ConsentError)
