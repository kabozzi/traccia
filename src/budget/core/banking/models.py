"""Modello neutro dei dati bancari (indipendente dal fornitore) e interfaccia del client."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol


class BankError(RuntimeError):
    """Errore generico del fornitore (rete, 5xx, risposta inattesa)."""


class ConsentError(BankError):
    """Consenso scaduto, revocato o non valido: serve una nuova autorizzazione."""


class RateLimitError(BankError):
    """Troppe richieste (PSD2 limita gli accessi senza utente presente)."""


@dataclass
class BankAccountRef:
    uid: str                        # identificativo del conto presso il fornitore
    iban: str | None = None         # solo in memoria
    name: str | None = None
    currency: str | None = None
    masked_id: str | None = None    # es. "****0531" per le carte (niente IBAN)
    kind: str = "bank"              # bank | card


@dataclass
class BankSession:
    session_id: str                 # segreto: va in secrets/, mai nel DB o nei log
    valid_until: str | None
    status: str                     # AUTHORIZED, EXPIRED, REVOKED, ...
    accounts: list[BankAccountRef] = field(default_factory=list)


@dataclass
class BankTx:
    external_id: str | None
    booking_date: date
    value_date: date | None
    amount_cents: int               # con segno: negativo = uscita
    currency: str
    status: str                     # booked | pending
    description: str
    bank_category: str | None = None
    counterparty: str | None = None
    counterparty_iban: str | None = None
    mcc: str | None = None          # codice merceologico dell'esercente (pagamenti con carta), se la banca lo invia


@dataclass
class BankBalance:
    amount_cents: int
    currency: str
    balance_type: str               # booked | available | other
    reference_date: date | None


@dataclass
class TxPage:
    transactions: list[BankTx]
    continuation_key: str | None


class BankClient(Protocol):
    def list_aspsps(self, country: str) -> list[dict]: ...
    def start_auth(self, aspsp_name: str, country: str, valid_until: str, redirect_url: str,
                   state: str) -> str: ...
    def create_session(self, code: str) -> BankSession: ...
    def get_session(self, session_id: str) -> BankSession: ...
    def balances(self, account_uid: str) -> list[BankBalance]: ...
    def transactions(self, account_uid: str, date_from: date | None, date_to: date | None,
                     continuation_key: str | None = None, strategy: str | None = None) -> TxPage: ...
