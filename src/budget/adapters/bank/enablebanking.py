"""Client Enable Banking (PSD2, sola lettura). Portabile: usa solo la libreria standard + cryptography.

Autenticazione: JWT RS256 firmato con la chiave privata dell'applicazione (secrets/<APP_ID>.pem),
header kid = APP_ID, iss "enablebanking.com", aud "api.enablebanking.com".
Gli ID di sessione e i token non vengono mai scritti nei log.
"""
from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path

from budget.core.banking.models import (
    BankAccountRef, BankBalance, BankError, BankSession, BankTx, ConsentError, RateLimitError, TxPage,
)
from budget.core.masking import redact_text

log = logging.getLogger("budget.bank.eb")
API = "https://api.enablebanking.com"
CONSENT_CODES = ("EXPIRED_SESSION", "SESSION_EXPIRED", "REVOKED", "CLOSED_SESSION", "ACCESS_DENIED",
                 "CONSENT", "UNAUTHORIZED_ACCESS", "EXPIRED_AUTHORIZATION")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class EnableBankingClient:
    def __init__(self, app_id: str, key_path: Path, base_url: str = API, opener=None, timeout: int = 40,
                 psu_headers: dict | None = None) -> None:
        if not app_id:
            raise ValueError("BUDGET_EB_APP_ID mancante")
        key_path = Path(key_path)
        if not key_path.exists():
            raise ValueError(f"chiave privata non trovata: {key_path.name}")
        if key_path.stat().st_mode & 0o077:
            raise ValueError(f"permessi troppo aperti sulla chiave {key_path.name}: usa chmod 600")
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        self.app_id = app_id
        self._key = load_pem_private_key(key_path.read_bytes(), password=None)
        self.base = base_url.rstrip("/")
        self._open = opener or urllib.request.urlopen
        self.timeout = timeout
        self.psu_headers = psu_headers or {}

    # ------------------------------------------------------------------ JWT
    def jwt(self, now: int | None = None, ttl: int = 3600) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        iat = int(now or time.time())
        header = {"typ": "JWT", "alg": "RS256", "kid": self.app_id}
        payload = {"iss": "enablebanking.com", "aud": "api.enablebanking.com", "iat": iat, "exp": iat + ttl}
        signing_input = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}." \
                        f"{_b64url(json.dumps(payload, separators=(',', ':')).encode())}"
        sig = self._key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{signing_input}.{_b64url(sig)}"

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, query: dict | None = None, body: dict | None = None,
                 account_call: bool = False) -> dict:
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self.jwt()}", "Accept": "application/json",
                   "User-Agent": "budget-personale/0.1"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if account_call:
            headers.update(self.psu_headers)
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b""
            try:
                err = json.loads(raw)
            except ValueError:
                err = {"message": raw[:300].decode("utf-8", "replace")}
            code = str(err.get("code") or err.get("error") or "")
            msg = redact_text(f"HTTP {exc.code} {code} {err.get('message') or err.get('detail') or ''}".strip())
            log.warning("Enable Banking %s %s → %s", method, path.split("/")[1] if "/" in path else path, msg)
            if "not active" in msg.lower():
                raise BankError("applicazione Enable Banking non ancora attiva: completa «Activate by linking "
                                "accounts» nel Control Panel") from None
            if exc.code == 429:
                raise RateLimitError(msg) from None
            if exc.code in (401, 403) or any(c in code.upper() for c in CONSENT_CODES):
                if exc.code == 401 and not account_call:
                    raise BankError(f"autenticazione dell'applicazione rifiutata ({msg}): controlla APP_ID e chiave") from None
                raise ConsentError(msg) from None
            raise BankError(msg) from None
        except urllib.error.URLError as exc:
            raise BankError(f"rete non raggiungibile: {exc.reason}") from None

    # ------------------------------------------------------------------ API
    def application(self) -> dict:
        return self._request("GET", "/application")

    def list_aspsps(self, country: str) -> list[dict]:
        return self._request("GET", "/aspsps", {"country": country}).get("aspsps", [])

    def start_auth(self, aspsp_name: str, country: str, valid_until: str, redirect_url: str, state: str) -> str:
        body = {"access": {"valid_until": valid_until}, "aspsp": {"name": aspsp_name, "country": country},
                "state": state, "redirect_url": redirect_url, "psu_type": "personal", "language": "it"}
        res = self._request("POST", "/auth", body=body)
        if not res.get("url"):
            raise BankError("risposta /auth senza url")
        return res["url"]

    @staticmethod
    def _session(res: dict, session_id: str | None = None) -> BankSession:
        accounts = []
        for a in res.get("accounts", []) or []:
            if isinstance(a, str):
                accounts.append(BankAccountRef(uid=a))
                continue
            acc_id = a.get("account_id") or {}
            iban = acc_id.get("iban") if isinstance(acc_id, dict) else None
            other = (acc_id.get("other") or {}) if isinstance(acc_id, dict) else {}
            ident = str(other.get("identification") or a.get("masked_pan") or "")
            digits = "".join(ch for ch in ident if ch.isdigit())
            is_card = (str(a.get("cash_account_type") or "").upper() == "CARD"
                       or str(other.get("scheme_name") or "").upper() in ("CPAN", "MPAN", "BBAN_CARD") or (not iban and ident))
            accounts.append(BankAccountRef(uid=a.get("uid") or a.get("account_uid") or "", iban=iban,
                                           name=a.get("name") or a.get("product"), currency=a.get("currency"),
                                           masked_id=f"****{digits[-4:]}" if digits else None,
                                           kind="card" if is_card and not iban else "bank"))
        access = res.get("access") or {}
        return BankSession(session_id=session_id or res.get("session_id", ""),
                           valid_until=access.get("valid_until") or res.get("valid_until"),
                           status=res.get("status") or "AUTHORIZED", accounts=accounts)

    def create_session(self, code: str) -> BankSession:
        return self._session(self._request("POST", "/sessions", body={"code": code}))

    def get_session(self, session_id: str) -> BankSession:
        return self._session(self._request("GET", f"/sessions/{session_id}", account_call=True), session_id)

    def balances(self, account_uid: str) -> list[BankBalance]:
        res = self._request("GET", f"/accounts/{account_uid}/balances", account_call=True)
        out = []
        for b in res.get("balances", []):
            amt = b.get("balance_amount") or {}
            btype = (b.get("balance_type") or "").upper()
            label = (b.get("name") or "").lower()
            # MPS manda XPCD «Expected» (segue il contabile) e OTHR «authorised» (= disponibile:
            # contabile meno i pagamenti con carta in attesa)
            if btype in ("CLBD", "ITBD", "OPBD", "XPCD"):
                kind = "booked"
            elif btype in ("ITAV", "CLAV", "FWAV") or (btype == "OTHR" and "authori" in label):
                kind = "available"
            else:
                kind = "other"
            out.append(BankBalance(int((Decimal(str(amt.get("amount", "0"))) * 100).to_integral_value()),
                                   amt.get("currency", "EUR"), kind,
                                   date.fromisoformat(b["reference_date"][:10]) if b.get("reference_date") else None))
        return out

    def transactions(self, account_uid: str, date_from: date | None, date_to: date | None,
                     continuation_key: str | None = None, strategy: str | None = None) -> TxPage:
        q = {"date_from": date_from.isoformat() if date_from else None,
             "date_to": date_to.isoformat() if date_to else None,
             "continuation_key": continuation_key, "strategy": strategy}
        res = self._request("GET", f"/accounts/{account_uid}/transactions", q, account_call=True)
        return TxPage([parse_tx(t) for t in res.get("transactions", [])], res.get("continuation_key") or None)


def parse_tx(t: dict) -> BankTx:
    amt = t.get("transaction_amount") or {}
    value = Decimal(str(amt.get("amount", "0")))
    cents = int((abs(value) * 100).to_integral_value())
    debit = (t.get("credit_debit_indicator") or "").upper() == "DBIT" or value < 0
    remit = t.get("remittance_information") or []
    if isinstance(remit, str):
        remit = [remit]
    btc = t.get("bank_transaction_code") or {}
    party = (t.get("creditor") if debit else t.get("debtor")) or {}
    party_acc = (t.get("creditor_account") if debit else t.get("debtor_account")) or {}
    desc = " ".join(str(x) for x in remit if x) or t.get("note") or btc.get("description") or ""
    booking = t.get("booking_date") or t.get("value_date") or t.get("transaction_date")
    return BankTx(
        external_id=t.get("entry_reference") or t.get("transaction_id") or None,
        booking_date=date.fromisoformat(booking[:10]),
        value_date=date.fromisoformat(t["value_date"][:10]) if t.get("value_date") else None,
        amount_cents=-cents if debit else cents,
        currency=amt.get("currency", "EUR"),
        status="pending" if (t.get("status") or "").upper() in ("PDNG", "PENDING") else "booked",
        description=desc.strip(),
        bank_category=btc.get("description") or None,
        counterparty=(party.get("name") if isinstance(party, dict) else None) or None,
        counterparty_iban=party_acc.get("iban") if isinstance(party_acc, dict) else None,
        mcc=str(t["merchant_category_code"]).strip()[:4] if t.get("merchant_category_code") else None,
    )
