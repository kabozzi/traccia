"""Giro di categorizzazione (comando `budget categorizza` e job pianificato).

Livelli 1-2 (sempre, senza rete): chiavi esercente ricalcolate, regole imparate dalle tue scelte
passate, regole per esercente applicate. Livello 3 (AI) solo se attivato in config.toml.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from budget.core.categorize import engine


@dataclass
class Summary:
    review_before: int = 0
    review_after: int = 0
    keys_changed: int = 0
    review_keys_before: int = 0          # chiavi distinte tra i movimenti da rivedere
    learned: list = field(default_factory=list)
    by_merchant_rules: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def resolved(self) -> int:
        return self.review_before - self.review_after


def _review_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1").fetchone()[0]


def run_rules(conn: sqlite3.Connection, full: bool = True) -> Summary:
    """Livelli 1 e 2. Da chiamare dentro una transazione (con dry_run per non salvare nulla).
    full=False (job pianificato): ricalcola solo le chiavi mancanti."""
    s = Summary(review_before=_review_count(conn))
    only_missing = "" if full else " AND merchant_key IS NULL AND op_kind IS NULL"
    for r in conn.execute("SELECT id, merchant_key, op_kind FROM transactions WHERE source != 'system'" + only_missing).fetchall():
        info = engine.refresh_key(conn, r["id"])
        s.keys_changed += (info.key != r["merchant_key"]) or (info.kind != r["op_kind"])
    s.review_keys_before = conn.execute("SELECT COUNT(DISTINCT merchant_key) FROM transactions"
                                        " WHERE needs_review=1 AND merchant_key IS NOT NULL").fetchone()[0]
    s.learned = engine.learn_from_history(conn, apply=True)
    for (key,) in conn.execute("SELECT merchant_key FROM merchant_rules WHERE status='confermata' AND category_id IS NOT NULL").fetchall():
        s.by_merchant_rules += engine.apply_merchant_rule(conn, key).applied
    s.review_after = _review_count(conn)
    return s


def run_job(conn: sqlite3.Connection, settings, dry_run: bool = False, notifiers: list | None = None,
            link: str | None = None) -> str:
    """Job pianificato: regole, poi AI se attivata. L'AI lavora fuori dalle transazioni lunghe
    (il sito resta libero) e, se non risponde, i movimenti restano da rivedere fino al giro dopo."""
    from budget.core.categorize import ai
    from budget.core.db.connection import transaction

    with transaction(conn, dry_run=dry_run):
        s = run_rules(conn, full=False)
    msg = f"regole: risolti {s.resolved}, da rivedere {s.review_after}"
    cfg = ai.ai_settings(settings)
    if not cfg["enabled"]:
        return msg + " · AI spenta"
    if not cfg.get("job_enabled", True):     # AI usabile a mano (budget categorizza), ma il job pianificato non la chiama
        return msg + " · AI: job pianificato in pausa ([ai] job_enabled = false)"
    if not settings.get("BUDGET_GEMINI_API_KEY"):
        return msg + " · AI: manca la chiave"
    from budget.core import ai_guard
    until = ai_guard.suspended_until(conn)
    try:
        if until and not dry_run:        # sospesa dopo un 429: nessuna chiamata fino al reset della quota
            return msg + f" · AI sospesa fino alle {ai_guard.local_str(until)} (ora italiana)"
        try:
            r = ai.run_ai(conn, ai.build_provider(settings, cfg), cfg, dry_run=dry_run)
        except ai.AIError as exc:
            return msg + f" · AI non disponibile ({str(exc)[:80]}): riprovo al prossimo giro"
    finally:
        if notifiers and not dry_run:    # avvisi 80% del tetto e 429: al massimo uno al giorno per tipo
            try:
                ai_guard.send_alerts(conn, notifiers, cfg, link=link)
            except Exception:            # un avviso non riuscito non deve far fallire il job
                import logging
                logging.getLogger("budget.ai").exception("avvisi AI non inviati")
    if dry_run:
        return msg + f" · AI (prova): {r.plan.get('chiavi_nuove', 0)} esercenti nuovi da inviare"
    return (msg + f" · AI: {r.saved} proposte ({r.pass1_keys} senza ricerca, {r.pass2_keys} con ricerca),"
            f" {r.calls} richieste, {r.searches} ricerche" + (f" · stop: {r.stopped}" if r.stopped else "")
            + (f" · errori: {len(r.errors)}" if r.errors else ""))
