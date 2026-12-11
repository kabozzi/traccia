"""Strato applicativo: collega nucleo e adattatori (usato da CLI, web e job)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, time, timedelta, timezone

from budget.config import Settings
from budget.core import backup as bk
from budget.core.cash.ingest import process_inbox_item
from budget.core.db.connection import transaction
from budget.core.jobs import Job
from budget.core.notify import notify
from budget.core.ports import InboxSource, Message, Notifier

log = logging.getLogger("budget.services")


def dashboard_url(settings: Settings, path: str = "/") -> str:
    base = settings.get("BUDGET_PUBLIC_URL") or f"http://{settings.web_host}:{settings.web_port}"
    return base.rstrip("/") + path


def process_cash_inbox(conn: sqlite3.Connection, inbox: InboxSource, notifiers: list[Notifier],
                       settings: Settings, dry_run: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now().astimezone()
    stats = {"imported": 0, "duplicate": 0, "errors": 0, "review": 0, "lines": []}
    for item in inbox.pending():
        with transaction(conn, dry_run=dry_run):
            out = process_inbox_item(conn, item.name, item.data, inbox.name, now)
        if out.ok and out.result:
            key = "duplicate" if out.result.status == "duplicate" else "imported"
            stats[key] += 1
            stats["review"] += out.result.needs_review
            stats["lines"].append(f"✓ {item.name}: {out.result.summary or out.result.status}")
            if not dry_run:
                inbox.mark_done(item)
        else:
            stats["errors"] += 1
            stats["lines"].append(f"✗ {item.name}: {out.error}")
            if not dry_run:
                inbox.mark_error(item, out.error or "errore")
                notify(conn, notifiers, Message(
                    kind="inbox_error", title="Spesa in contanti non importata",
                    body=f"{item.name}: {out.error}. Il file è in Budget/inbox/errors.",
                    minimal="Una spesa in contanti non è stata importata: controlla la dashboard.",
                    link=dashboard_url(settings, "/contanti"), dedup_key=f"inbox_error:{item.name}"))
    if (stats["imported"] and not dry_run
            and settings.section("cash").get("notify_on_import", False)):
        notify(conn, notifiers, Message(
            kind="inbox_ok", title=f"Contanti: {stats['imported']} voci registrate",
            body="\n".join(stats["lines"][-10:]), minimal="Nuove spese in contanti registrate.",
            link=dashboard_url(settings, "/contanti")))
    return stats


def run_backup(conn: sqlite3.Connection, settings: Settings, dry_run: bool = False) -> str:
    cfg = settings.section("backup")
    passphrase = settings.get("BUDGET_BACKUP_PASSPHRASE") if cfg.get("encrypt", True) else None
    if cfg.get("encrypt", True) and not passphrase:
        log.warning("backup NON cifrato: BUDGET_BACKUP_PASSPHRASE non impostata")
    if dry_run:
        removed = bk.rotate(settings.backups_dir, cfg.get("keep_daily", 7), cfg.get("keep_weekly", 4),
                            cfg.get("keep_monthly", 12), dry_run=True)
        return f"[dry-run] creerei un backup{' cifrato' if passphrase else ''}; ne eliminerei {len(removed)}"
    path = bk.create_backup(conn, settings.backups_dir, passphrase)
    bk.verify_backup(path, passphrase)
    removed = bk.rotate(settings.backups_dir, cfg.get("keep_daily", 7), cfg.get("keep_weekly", 4),
                        cfg.get("keep_monthly", 12))
    return f"backup {path.name} ({'cifrato' if passphrase else 'NON cifrato'}), rimossi {len(removed)} vecchi"


def build_jobs(conn: sqlite3.Connection, settings: Settings) -> list[Job]:
    from budget.adapters.factory import build_inbox, build_notifiers

    jobs: list[Job] = []
    interval = int(settings.section("jobs").get("interval_minutes", 5))
    inbox = build_inbox(settings)
    if inbox is not None:
        def _inbox(dry: bool) -> str:
            s = process_cash_inbox(conn, inbox, build_notifiers(settings), settings, dry_run=dry)
            return f"inbox: {s['imported']} importate, {s['duplicate']} doppie, {s['errors']} errori"
        jobs.append(Job("cash_inbox", _inbox, every=timedelta(minutes=max(1, interval - 1))))
    def _notify_test(dry: bool) -> str:
        row = conn.execute("SELECT value FROM app_state WHERE key='pending_test_notification'").fetchone()
        if not row:
            return "nessuna prova richiesta"
        from budget.core.notify import notify
        conn.execute("DELETE FROM app_state WHERE key='pending_test_notification'")
        res = notify(None, build_notifiers(settings), Message(
            kind="test", title="Budget: prova da launchd",
            body="Notifica inviata dal job pianificato: il permesso di Automazione funziona.",
            minimal="Budget: prova da launchd", link=dashboard_url(settings, "/")), dry_run=dry)
        return ", ".join(f"{c} {st}" for c, st in res)
    jobs.append(Job("notify_test", _notify_test, every=timedelta(0)))

    hh, mm = map(int, str(settings.section("jobs").get("backup_at", "03:00")).split(":"))
    jobs.append(Job("backup", lambda dry: run_backup(conn, settings, dry), daily_at=time(hh, mm)))
    jobs.extend(bank_jobs(conn, settings))
    from budget.core.categorize.pipeline import run_job as _categorize
    jobs.append(Job("categorize", lambda dry: _categorize(conn, settings, dry, build_notifiers(settings),
                                                           dashboard_url(settings, "/impostazioni/ai")),
                    every=timedelta(minutes=60)))
    jobs.extend(planning_jobs(conn, settings))
    jobs.extend(security_jobs_list(conn, settings))
    return jobs


def security_jobs_list(conn: sqlite3.Connection, settings: Settings) -> list[Job]:
    from budget.adapters.factory import build_notifiers
    from budget import security_jobs as sj

    return [
        Job("monitor", lambda dry: sj.run_monitor(conn, settings, build_notifiers(settings), dry), every=timedelta(minutes=14)),
        Job("dependency_audit", lambda dry: sj.run_dependency_audit(conn, build_notifiers(settings), dry),
            every=timedelta(days=7)),
        Job("geo_update", lambda dry: sj.run_geo_update(conn, settings, dry), daily_at=time(4, 30)),
    ]


# ------------------------------------------------------------------ banca (fase 3)

def bank_settings(settings: Settings) -> dict:
    cfg = {"aspsp_name": "Banca Monte dei Paschi di Siena", "country": "IT", "sync_at": "06:00,18:00",
           "consent_check_at": "09:00", "history_from": "", "daily_quota": 4}
    cfg.update(settings.section("bank"))
    return cfg


def bank_quota(settings: Settings) -> int:
    """Richieste per conto al giorno ([bank] daily_quota, predefinito 4: limite PSD2 senza l'utente presente)."""
    try:
        return max(1, int(bank_settings(settings)["daily_quota"]))
    except (TypeError, ValueError):
        return 4


def bank_quota_view(conn: sqlite3.Connection, settings: Settings) -> dict[int, dict]:
    """Per conto collegato (account_id): richieste nelle ultime 24 ore, quota, prossima liberazione, ultimo blocco."""
    from budget.core.banking import quota as q

    limit = bank_quota(settings)
    out = {}
    for r in conn.execute("SELECT account_id, provider_account_uid FROM bank_connection_accounts"):
        i = q.info(conn, r["provider_account_uid"], limit)
        out[r["account_id"]] = {
            "used": i.used, "quota": i.quota, "exhausted": i.exhausted,
            "free_at": i.free_at.astimezone().strftime("%d/%m %H:%M") if i.free_at else None,
            "last_limit": i.last_limit_at.astimezone().strftime("%d/%m %H:%M") if i.last_limit_at else None,
            "used_at_last_limit": i.used_at_last_limit,
        }
    return out


def sync_times(settings: Settings) -> tuple[time, ...]:
    """Orari della sincronizzazione bancaria da config: [bank] sync_at = "06:00,18:00"."""
    raw = bank_settings(settings)["sync_at"]
    items = raw if isinstance(raw, list) else str(raw).split(",")
    out = []
    for it in items:
        h, m = map(int, str(it).strip().split(":"))
        out.append(time(h, m))
    return tuple(sorted(out)) or (time(6, 0), time(18, 0))


def bank_status_line(conn: sqlite3.Connection, settings: Settings, account_id: int | None) -> dict | None:
    """Ultima sincronizzazione del conto scelto (ora locale), prossimo orario, eventuale errore recente."""
    from budget.core.jobs import next_slot

    q = ("SELECT k.* FROM bank_connections k JOIN bank_connection_accounts b ON b.connection_id=k.id"
         " WHERE k.mode='account' AND b.enabled=1" + (" AND b.account_id=?" if account_id else "") + " ORDER BY k.id LIMIT 1")
    row = conn.execute(q, (account_id,) if account_id else ()).fetchone()
    if not row:
        return None
    def local(ts):
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone() if ts else None
    last_ok = local(row["last_success_sync_at"])
    run = conn.execute("SELECT * FROM sync_runs WHERE connection_id=? ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    err = None
    if run and run["status"] == "error":
        when = local(run["started_at"])
        if not last_ok or (when and when > last_ok):
            text = run["error"] or ""
            err = {"at": when, "reason": "limite giornaliero di letture della banca raggiunto" if "429" in text
                   else ("consenso da rinnovare" if row["status"] != "active" else "errore della banca")}
    nxt = next_slot(sync_times(settings), datetime.now())
    return {"last_ok": last_ok, "next": nxt, "error": err, "status": row["status"]}


def bank_start_auth(conn: sqlite3.Connection, settings: Settings, purpose: str, aspsp_name: str | None = None) -> str:
    """Genera il link di autorizzazione della banca (collegamento o rinnovo). aspsp_name: altra banca/servizio."""
    from budget.adapters.factory import build_bank_client
    from budget.core.banking.service import BankingError, begin_auth, consent_validity_days, find_aspsp

    cfg = bank_settings(settings)
    client = build_bank_client(settings)
    wanted = aspsp_name or cfg["aspsp_name"]
    aspsp = find_aspsp(client.list_aspsps(cfg["country"]), wanted)
    if not aspsp:
        raise BankingError(f"banca «{wanted}» non trovata in Enable Banking")
    redirect = settings.get("BUDGET_EB_REDIRECT_URL")
    if not redirect:
        raise BankingError("BUDGET_EB_REDIRECT_URL mancante in .env")
    with transaction(conn):
        return begin_auth(conn, client, aspsp_name=aspsp["name"], country=cfg["country"], purpose=purpose,
                          redirect_url=redirect, validity_days=consent_validity_days(aspsp))


def bank_complete_auth(conn: sqlite3.Connection, settings: Settings, callback: str):
    from budget.adapters.factory import build_bank_client, build_session_store
    from budget.core.banking.service import complete_auth

    with transaction(conn):
        return complete_auth(conn, build_bank_client(settings), build_session_store(settings), callback)


def run_bank_sync(conn: sqlite3.Connection, settings: Settings, notifiers: list[Notifier],
                  dry_run: bool = False, kind: str = "daily", psu: dict | None = None) -> str:
    from budget.adapters.factory import bank_configured, build_bank_client, build_session_store
    from budget.core.banking.models import ConsentError, RateLimitError
    from budget.core.banking.service import HistoryPendingError, sync_connection

    if not bank_configured(settings):
        return "banca non configurata"
    rows = conn.execute("SELECT * FROM bank_connections").fetchall()
    if not rows:
        return "nessun conto collegato"
    if dry_run:
        return f"[dry-run] sincronizzerei {len(rows)} collegamenti (nessuna chiamata alla banca)"
    lock = _bank_lock(settings)
    if lock is None:   # doppio clic, o giro automatico in corso: una sola sincronizzazione alla volta
        return "sincronizzazione già in corso: attendi qualche secondo e ricarica la pagina"
    try:
        return _bank_sync_locked(conn, settings, notifiers, rows, kind, psu)
    finally:
        lock.close()


def _bank_lock(settings: Settings):
    import fcntl

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    fh = open(settings.data_dir / "bank_sync.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def _bank_sync_locked(conn, settings, notifiers, rows, kind, psu=None) -> str:
    from budget.adapters.factory import build_bank_client, build_session_store
    from budget.core.banking.models import ConsentError, RateLimitError
    from budget.core.banking.service import HistoryPendingError, sync_connection
    from budget.core.banking import quota as q

    limit = bank_quota(settings)
    manual = kind == "manual"
    client = build_bank_client(settings, conn, "manual" if manual else "auto", psu if manual else None)
    present = manual and bool(psu)   # utente presente: la banca non applica il limite giornaliero
    store = build_session_store(settings)
    q.prune(conn)
    out = []
    for row in rows:
        if row["status"] != "active":
            out.append(f"{row['aspsp_name']}: non attivo ({row['status']})")
            continue
        uids = [r[0] for r in conn.execute("SELECT provider_account_uid FROM bank_connection_accounts"
                                           " WHERE connection_id=? AND enabled=1", (row["id"],))]
        if manual and not present:   # su richiesta, senza dati dell'utente: rispetta la stima della quota
            full = [q.free_at(conn, u, limit) for u in uids if q.used(conn, u) >= limit]
            if full:
                when = max(full).astimezone()
                day = "" if when.date() == datetime.now().astimezone().date() else " di domani"
                out.append(f"{row['aspsp_name']}: quota della banca probabilmente esaurita "
                           f"({limit} richieste nelle ultime 24 ore): riprova dopo le {when:%H:%M}{day}")
                continue
        try:
            if row["mode"] == "enrich":
                from budget.core.banking.service import sync_enrichment
                e = sync_enrichment(conn, client, store, row["id"])
                out.append(f"{row['aspsp_name']}: {e.stored} pagamenti letti, {e.matched} addebiti rinominati,"
                           f" {e.unmatched} senza addebito corrispondente")
                continue
            # la lettura dei saldi è la meno importante: saltata se farebbe superare la quota
            r = sync_connection(conn, client, store, row["id"], kind=kind,
                                balances_ok=None if present else (lambda u: q.used(conn, u) < limit))
            out.append(f"{row['aspsp_name']}: {r.counts.new} nuovi, {r.counts.duplicate} già presenti, "
                       f"{r.counts.linked} collegati a import da file"
                       + ("".join(f" ({m})" for m in sorted(set(r.messages)))))
        except HistoryPendingError as exc:
            out.append(f"{row['aspsp_name']}: {exc}")
        except RateLimitError as exc:
            out.append(f"{row['aspsp_name']}: limite di richieste, riprovo più tardi ({exc})")
        except ConsentError:
            notify(conn, notifiers, Message(
                kind="consent_revoked", title=f"{row['aspsp_name']}: accesso ai movimenti interrotto",
                body="La banca ha rifiutato l'accesso (consenso scaduto o revocato). Rinnova dal link.",
                minimal="Budget: serve rinnovare l'accesso alla banca.",
                link=dashboard_url(settings, "/banca/rinnova"),
                dedup_key=f"consent_revoked:{row['id']}:{datetime.now():%Y-%m-%d}"))
            out.append(f"{row['aspsp_name']}: consenso non valido, avviso inviato")
    if hasattr(client, "flush"):
        client.flush()
    return "; ".join(out)


def run_consent_check(conn: sqlite3.Connection, settings: Settings, notifiers: list[Notifier],
                      dry_run: bool = False) -> str:
    from budget.core.banking.service import consent_messages

    with transaction(conn, dry_run=dry_run):
        msgs = consent_messages(conn, datetime.now().astimezone(), dashboard_url(settings, "/banca/rinnova"))
    for m in msgs:
        notify(conn, notifiers, m, dry_run=dry_run)
    gaps = conn.execute("SELECT COUNT(*) FROM coverage_gaps WHERE resolved_at IS NULL").fetchone()[0]
    return f"{len(msgs)} avvisi sul consenso, {gaps} periodi scoperti da coprire con l'export"


def bank_jobs(conn: sqlite3.Connection, settings: Settings) -> list[Job]:
    from budget.adapters.factory import bank_configured, build_notifiers

    if not bank_configured(settings):
        return []
    cfg = bank_settings(settings)
    hc, mc = map(int, cfg["consent_check_at"].split(":"))
    return [
        Job("bank_sync", lambda dry: run_bank_sync(conn, settings, build_notifiers(settings), dry),
            times=sync_times(settings)),
        Job("consent_check", lambda dry: run_consent_check(conn, settings, build_notifiers(settings), dry),
            daily_at=time(hc, mc)),
    ]


# ------------------------------------------------------------------ fase 5: budget, ricorrenze, riepiloghi

def run_planning_daily(conn: sqlite3.Connection, settings: Settings, notifiers: list[Notifier],
                       dry_run: bool = False) -> str:
    from budget.core.planning import recurring as rec
    from budget.core.planning.budgets import budget_messages

    with transaction(conn, dry_run=dry_run):
        stats = rec.refresh(conn)
    month = datetime.now().strftime("%Y-%m")
    msgs = budget_messages(conn, month, dashboard_url(settings, "/budget"))
    for m in msgs:
        notify(conn, notifiers, m, dry_run=dry_run)
    return f"ricorrenze: {stats['new']} nuove, {stats['updated']} aggiornate; avvisi budget: {len(msgs)}"


def run_summary(conn: sqlite3.Connection, settings: Settings, kind: str, dry_run: bool = False) -> str:
    from budget.adapters.factory import build_notifiers
    from budget.core.reports.summary import build_summary

    # nessun vincolo sul giorno: la chiave di deduplica (settimana/mese precedente) fa partire il
    # riepilogo alla prima esecuzione utile, anche se il Mac era spento il lunedì o il giorno 1
    today = datetime.now().date()
    msg, html = build_summary(conn, kind, today, dashboard_url(settings, "/"))
    sent = []
    for n in build_notifiers(settings, "summaries"):
        if dry_run:
            sent.append(f"{n.name}: dry-run")
            continue
        try:
            if getattr(n, "name", "") == "email":
                if conn.execute("SELECT 1 FROM notifications WHERE channel='email' AND dedup_key=? AND status='sent'",
                                (msg.dedup_key,)).fetchone():
                    sent.append("email: già inviato")
                    continue
                n.send(msg, html=html)
                conn.execute("INSERT OR REPLACE INTO notifications(channel, kind, dedup_key, title, sent_at, status)"
                             " VALUES ('email', ?, ?, ?, datetime('now'), 'sent')", (msg.kind, msg.dedup_key, msg.title))
                sent.append("email: inviato")
            else:
                sent.extend(f"{c}: {s}" for c, s in notify(conn, [n], msg))
        except Exception as exc:  # pragma: no cover - dipende dalla rete
            sent.append(f"{n.name}: errore {exc}")
    return f"{msg.title} → " + ", ".join(sent)


def planning_jobs(conn: sqlite3.Connection, settings: Settings) -> list[Job]:
    from budget.adapters.factory import build_notifiers

    return [
        Job("planning_daily", lambda dry: run_planning_daily(conn, settings, build_notifiers(settings), dry),
            daily_at=time(8, 0)),
        Job("summary_weekly", lambda dry: run_summary(conn, settings, "weekly", dry), daily_at=time(8, 30)),
        Job("summary_monthly", lambda dry: run_summary(conn, settings, "monthly", dry), daily_at=time(8, 45)),
    ]
