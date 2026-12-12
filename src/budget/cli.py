"""Riga di comando: `budget <comando>`. Le operazioni che scrivono accettano --dry-run."""
from __future__ import annotations

import argparse
import getpass
import logging
import secrets
import sys
from pathlib import Path

from budget.config import ConfigError, Settings, load_settings, set_env_values
from budget.core.db import migrate as mig
from budget.core.db.connection import connect, transaction
from budget.core.money import format_eur

log = logging.getLogger("budget.cli")


def open_db(settings: Settings, auto_migrate: bool = True):
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    if auto_migrate:
        mig.migrate(conn, backup_dir=settings.backups_dir)
    return conn


def _print_report(rep, dry_run: bool) -> None:
    prefix = "[DRY-RUN] " if dry_run else ""
    print(f"{prefix}Periodo: {rep.period_from} → {rep.period_to}")
    print(f"{prefix}Righe: {rep.rows_total} | nuove: {rep.rows_new} | già presenti: {rep.rows_duplicate}"
          f" | errori: {rep.rows_error}")
    print(f"{prefix}Trasferimenti (prelievi): {rep.transfers} | da rivedere: {rep.to_review}")
    if rep.balance_booked_cents is not None:
        print(f"{prefix}Saldo contabile dal file: {format_eur(rep.balance_booked_cents)}")
    if rep.already_imported_file:
        print(f"{prefix}Nota: questo file era già stato importato.")
    for w in rep.warnings:
        print(f"{prefix}Attenzione: {w}")
    for e in rep.errors[:20]:
        print(f"{prefix}Errore: {e}")
    if dry_run:
        print("Nessuna modifica salvata (dry-run).")


# ------------------------------------------------------------------ comandi

def cmd_init(s: Settings, a) -> int:
    s.ensure_dirs()
    conn = connect(s.db_path)
    todo = mig.migrate(conn, backup_dir=s.backups_dir, dry_run=a.dry_run)
    print(("[DRY-RUN] Migrazioni da applicare: " if a.dry_run else "Migrazioni applicate: ")
          + (", ".join(f"{m.version:04d}_{m.name}" for m in todo) or "nessuna"))
    print(f"Versione schema: {mig.current_version(conn)} | DB: {s.db_path}")
    if s.secrets_dir.exists():
        s.secrets_dir.chmod(0o700)
        for f in s.secrets_dir.iterdir():
            f.chmod(0o600)
    return 0


def cmd_import(s: Settings, a) -> int:
    from budget.core.importing.mps_file import ParseError, parse_file
    from budget.core.importing.service import ImportError_, import_statement, sha256_bytes

    path = Path(a.file).expanduser()
    data = path.read_bytes()
    try:
        st = parse_file(data=data, filename=path.name)
    except ParseError as exc:
        print(f"Impossibile leggere il file: {exc}", file=sys.stderr)
        return 2
    conn = open_db(s)
    try:
        with transaction(conn, dry_run=a.dry_run):
            rep = import_statement(conn, st, a.account or s.bank_account_name, path.name, sha256_bytes(data))
    except ImportError_ as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    _print_report(rep, a.dry_run)
    log.info("import %s: nuove=%s duplicate=%s dry_run=%s", path.name, rep.rows_new, rep.rows_duplicate, a.dry_run)
    return 0


def cmd_accounts(s: Settings, a) -> int:
    from budget.core.accounts import balances, total

    conn = open_db(s)
    bals = balances(conn)
    for b in bals:
        extra = f"  (banca {format_eur(b.bank_balance_cents)} al {b.bank_balance_as_of})" if b.bank_balance_cents is not None else ""
        if b.available_cents is not None:
            extra += f"  disponibile {format_eur(b.available_cents)}"
        print(f"{b.name:<12} {b.iban_masked or '':<16} {format_eur(b.balance_cents):>14}{extra}")
    print(f"{'Totale':<29} {format_eur(total(bals)):>14}")
    return 0


def cmd_rules_apply(s: Settings, a) -> int:
    from budget.core.transactions import reapply_rules

    conn = open_db(s)
    with transaction(conn, dry_run=a.dry_run):
        changes = reapply_rules(conn)
    print(("[DRY-RUN] " if a.dry_run else "") + f"Movimenti ricategorizzati: {len(changes)}")
    return 0


def cmd_giroconti(s: Settings, a) -> int:
    """Giroconti tra conti bancari propri: elenca le coppie uscita/entrata e (senza --dry-run) le collega."""
    from budget.core.own_transfers import apply_pairs, find_pairs

    conn = open_db(s)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM accounts")}
    pairs = find_pairs(conn, include_manual=a.anche_manuali)
    p = "[DRY-RUN] " if a.dry_run else ""
    for x in pairs:      # solo data, importo e conti: mai descrizioni o nomi
        print(f"{p}{x.out_date}  {format_eur(x.amount_cents)}  {names[x.out_account_id]} → {names[x.in_account_id]}"
              f"  (movimenti {x.out_id} e {x.in_id}{', con scelta manuale' if x.manual else ''})")
    with transaction(conn, dry_run=a.dry_run):
        n = apply_pairs(conn, pairs)
    print(f"{p}Giroconti tra i tuoi conti collegati: {n}")
    return 0


def cmd_accessi(s: Settings, a) -> int:
    """Chiavi dell'API in sola lettura (/api/ro/v1): crea, elenca, revoca. Come la pagina Sicurezza › Accessi."""
    from datetime import datetime

    from budget.core import readonly_keys as rk

    conn = open_db(s)
    day = lambda t: datetime.fromtimestamp(t).strftime("%d/%m/%Y %H:%M") if t else "mai"
    if a.accessi_cmd == "crea":
        try:
            with transaction(conn):
                kid, token = rk.create_key(conn, a.nome, a.livello, a.giorni)
        except rk.KeyError_ as exc:
            print(exc)
            return 1
        print(f"Chiave {kid} «{' '.join(a.nome.split())}» (livello {a.livello}, scade tra {a.giorni} giorni).")
        print("Mostrata SOLO ora; sul server resta solo la sua impronta:\n")
        print(f"    {token}\n")
        print("Si usa nell'intestazione  Authorization: Bearer <chiave>  verso /api/ro/v1 (solo GET).")
        return 0
    if a.accessi_cmd == "revoca":
        with transaction(conn):
            ok = rk.revoke_key(conn, a.id)
        print("Chiave revocata." if ok else "Chiave non trovata o già revocata.")
        return 0 if ok else 1
    keys = rk.list_keys(conn)
    if not keys:
        print("Nessuna chiave.")
    for k in keys:      # mai la chiave: solo le ultime 4 lettere per riconoscerla
        print(f"{k['id']:>3}  {k['name']:<20} {k['level']:<12} {k['state']:<9} scade {day(k['expires_at'])}"
              f"  ultimo utilizzo {day(k['last_used_at'])}  richieste {k['requests']}  estero {'sì' if k['allow_abroad'] else 'no'}  (…{k['hint']})")
    return 0


def cmd_categorize(s: Settings, a) -> int:
    from budget.core.categorize.pipeline import run_rules

    from budget.core.categorize import ai

    conn = open_db(s)
    p = "[DRY-RUN] " if a.dry_run else ""
    if a.ricollega:      # manutenzione delle proposte già salvate: NESSUNA chiamata all'AI
        with transaction(conn, dry_run=a.dry_run):
            gone = ai.purge_excluded(conn)
            rows = ai.relink_proposals(conn)
            names = {c["id"]: (c["pname"], c["name"]) for c in conn.execute(
                "SELECT c.id, c.name, p.name pname FROM categories c LEFT JOIN categories p ON p.id=c.parent_id")}
        print(f"{p}Proposte AI cancellate perché la chiave non va all'AI: {len(gone)}")
        for g in gone:
            if g["why"] == ai.PAYPAL_PRIVATE:        # mai il nome di una persona nei log
                print(f"{p}  cancellata: una proposta su un pagamento PayPal a un privato (nome non mostrato)")
                continue
            print(f"{p}  cancellata: {g['key']} ({ai.EXCLUSION_LABELS.get(g['why'], g['why'])})"
                  f" · era: {g['brand'] or '-'} → {g['raw'] or '-'}")
        print(f"{p}Proposte AI in attesa: {len(rows)}, ricollegate ora: {sum(r['linked_now'] for r in rows)},"
              f" ancora senza categoria: {sum(r['category_id'] is None for r in rows)}")
        for r in rows:
            pn, cn = names.get(r["category_id"], (None, None))
            cat = f"{pn} › {cn}" if r["category_id"] and pn else (cn if r["category_id"] else f"NESSUNA (risposta dell'AI: «{r['raw']}»)")
            print(f"{p}  {r['key']} | {r['brand'] or '-'} | {cat} | confidenza {r['confidence']:.2f}"
                  + (" | ricollegata ora" if r["linked_now"] else ""))
        print(f"{p}Nessuna chiamata all'AI." + (" Nessuna modifica salvata." if a.dry_run else ""))
        return 0
    with transaction(conn, dry_run=a.dry_run):
        r = run_rules(conn)
        if a.dettagli:
            names = {c["id"]: c["slug"] for c in conn.execute("SELECT id, slug FROM categories")}
    print(f"{p}Da rivedere prima: {r.review_before} movimenti ({r.review_keys_before} esercenti distinti)")
    print(f"{p}Chiavi esercente ricalcolate: {r.keys_changed}")
    print(f"{p}Regole imparate dalle tue scelte passate: {len(r.learned)}"
          f" (movimenti interessati: {sum(l.to_apply for l in r.learned)})")
    print(f"{p}Movimenti categorizzati dalle regole per esercente: {r.by_merchant_rules}")
    print(f"{p}Da rivedere dopo: {r.review_after} → risolti {r.resolved}")
    if a.dettagli:
        for l in sorted(r.learned, key=lambda x: -x.to_apply):
            print(f"{p}  {l.key:40} → {names.get(l.category_id)}  (scelta {l.choices} volte, applica a {l.to_apply})")
    cfg = ai.ai_settings(s)
    if a.senza_ai or not cfg["enabled"]:
        print(f"{p}AI: " + ("saltata (--senza-ai)" if a.senza_ai else "spenta in config.toml ([ai] enabled = false)"))
    elif not a.dry_run and not s.get("BUDGET_GEMINI_API_KEY"):
        print(f"{p}AI: manca BUDGET_GEMINI_API_KEY in .env")
    else:
        try:      # la prova a vuoto non crea il fornitore: nessuna chiamata, la chiave non serve
            res = ai.run_ai(conn, None if a.dry_run else ai.build_provider(s, cfg), cfg, dry_run=a.dry_run,
                            max_requests=a.max_richieste)
        except ai.AIError as exc:
            print(f"{p}AI non disponibile: {exc}. I movimenti restano da rivedere; si riprova al prossimo giro.")
        else:
            if a.dry_run:
                pl = res.plan
                print(f"[DRY-RUN] AI: {pl['chiavi_nuove']} esercenti nuovi → {pl['richieste_passaggio_1']} richieste senza ricerca;"
                      f" ricerca web {'attiva' if pl['ricerca_web'] else 'spenta'}; oggi usate {pl['uso_oggi']['calls']} richieste,"
                      f" {pl['uso_oggi']['searches']} ricerche. Nessuna chiamata fatta.")
                days = pl["giorni_stimati"]
                print(f"[DRY-RUN] AI: quegli esercenti coprono {pl['movimenti_coperti']} movimenti da rivedere; {pl['esercenti_per_richiesta']}"
                      f" esercenti per richiesta; tetto di oggi {pl['tetto_richieste']} richieste"
                      f" ({'solo gratuito' if pl['solo_gratuito'] else 'non solo gratuito'}) → "
                      + (f"circa {days} {'giorno' if days == 1 else 'giorni'}" if days is not None else "mai (tetto a zero)")
                      + (f"; in questo giro al massimo {pl['max_richieste_giro']} richieste" if pl["max_richieste_giro"] is not None else "")
                      + (" · manca BUDGET_GEMINI_API_KEY in .env" if not s.get("BUDGET_GEMINI_API_KEY") else ""))
                if pl.get("escluse"):
                    print("[DRY-RUN] AI: non inviati perché esclusi: " + ", ".join(
                        f"{n} {ai.EXCLUSION_LABELS.get(w, w)}" for w, n in pl["escluse"].items()))
                for it in pl["esempio_dati_inviati"]:
                    print(f"[DRY-RUN]   esempio di dati inviati: {it}")
            else:
                print(f"AI: {res.saved} proposte salvate ({res.pass1_keys} esercenti senza ricerca, {res.pass2_keys} con ricerca),"
                      f" {res.calls} richieste, {res.searches} ricerche" + (f"; stop: {res.stopped}" if res.stopped else ""))
                for e in res.errors[:5]:
                    print(f"AI errore: {e}")
    if a.dry_run:
        print("[DRY-RUN] Nessuna modifica salvata.")
    return 0


def cmd_categories_sync(s: Settings, a) -> int:
    from budget.core.categorize.category_file import CategoryFileError, load, sync

    path = Path(a.file) if a.file else s.config_dir / "categorie.toml"
    try:
        entries = load(path)
    except CategoryFileError as exc:
        print(f"Errore in {path.name}: {exc}", file=sys.stderr)
        return 2
    conn = open_db(s)
    with transaction(conn, dry_run=a.dry_run):
        rep = sync(conn, entries)
    p = "[DRY-RUN] " if a.dry_run else ""
    print(f"{p}Categorie aggiunte: {len(rep.added)}" + (" — " + ", ".join(rep.added) if rep.added else ""))
    print(f"{p}Descrizioni per l'AI aggiornate: {len(rep.hints_updated)}")
    if rep.only_in_db:
        print(f"{p}Presenti solo nell'app (non cancellate): " + ", ".join(rep.only_in_db))
    return 0


def cmd_categories_export(s: Settings, a) -> int:
    from budget.core.categorize.category_file import export

    print(export(open_db(s)))
    return 0


def cmd_set_password(s: Settings, a) -> int:
    from budget.core.security import auth

    pw = getpass.getpass(f"Nuova password della dashboard (almeno {auth.MIN_PASSWORD_LEN} caratteri): ")
    try:
        auth.check_policy(pw)
    except auth.AuthError as exc:
        print(f"Password non valida: {exc}.", file=sys.stderr)
        return 2
    if pw != getpass.getpass("Ripeti la password: "):
        print("Le password non coincidono.", file=sys.stderr)
        return 2
    conn = open_db(s)
    with transaction(conn):
        auth.set_password(conn, pw)
        n = auth.revoke_all(conn)
    values = {}
    if not s.session_secret or a.rotate_secret:
        values["BUDGET_SESSION_SECRET"] = secrets.token_urlsafe(48)
    if values:
        set_env_values(s.env_file, values)
    print(f"Password salvata (solo come hash). Sessioni chiuse: {n}. Riavvia la dashboard se hai cambiato il segreto.")
    return 0


def cmd_security(s: Settings, a) -> int:
    """Comandi di emergenza da usare via SSH (es. se resti chiuso fuori)."""
    from budget.core.security import auth

    conn = open_db(s)
    with transaction(conn, dry_run=a.dry_run):
        if a.security_cmd == "geo-off":
            auth.set_state(conn, "geo_enabled", "0")
            msg = "blocco geografico disattivato"
        elif a.security_cmd == "unlock":
            n = conn.execute("DELETE FROM login_attempts WHERE ok=0 AND at >= strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day')").rowcount
            msg = f"sblocco: rimossi {n} tentativi falliti recenti"
        elif a.security_cmd == "logout-all":
            msg = f"chiuse {auth.revoke_all(conn)} sessioni"
        elif a.security_cmd == "reset-2fa":
            for k in ("totp_secret_enc", "totp_confirmed_at", "totp_last_counter", "totp_pending_enc"):
                auth.set_state(conn, k, None)
            conn.execute("DELETE FROM recovery_codes")
            n = auth.revoke_all(conn)
            msg = f"2FA azzerata (al prossimo accesso andrà riconfigurata), chiuse {n} sessioni"
        else:
            rows = auth.attempts_log(conn, 20)
            msg = "\n".join(f"{r['at']} {'OK ' if r['ok'] else 'KO '} {r['stage']:<8} {auth.approx_ip(r['ip'])} "
                             f"{r['country'] or '-'} {r['reason'] or ''}" for r in rows) or "nessun tentativo registrato"
    print(("[DRY-RUN] " if a.dry_run else "") + msg)
    return 0


def cmd_web(s: Settings, a) -> int:
    import uvicorn

    from budget.web.app import create_app

    if not s.session_secret:
        print("Prima imposta la password: budget set-password", file=sys.stderr)
        return 2
    open_db(s).close()
    kwargs = {}
    if s.tls_cert and s.tls_key:
        kwargs = {"ssl_certfile": str(s.tls_cert), "ssl_keyfile": str(s.tls_key)}
    elif s.web_host not in ("127.0.0.1", "localhost", "::1"):
        print("Rifiuto di ascoltare in rete senza HTTPS (BUDGET_TLS_CERT/KEY).", file=sys.stderr)
        return 2
    scheme = "https" if kwargs else "http"
    print(f"Dashboard su {scheme}://{s.web_host}:{s.web_port}")
    uvicorn.run(create_app(s), host=s.web_host, port=s.web_port, log_level="warning",
                access_log=False, workers=1, **kwargs)
    return 0


def cmd_export(s: Settings, a) -> int:
    from budget.core.reports.export import prepare_tx_rows, to_csv, to_xlsx
    from budget.core.reports.queries import TX_COLUMNS, list_transactions

    conn = open_db(s)
    rows = prepare_tx_rows(list_transactions(conn, month=a.month, limit=None))
    data = to_xlsx(TX_COLUMNS, rows, "Movimenti") if a.format == "xlsx" else to_csv(TX_COLUMNS, rows)
    out = Path(a.out).expanduser()
    out.write_bytes(data)
    out.chmod(0o600)
    print(f"Esportati {len(rows)} movimenti in {out}")
    return 0



# ------------------------------------------------------------------ fase 2

def cmd_notify_test(s: Settings, a) -> int:
    from budget.adapters.factory import ChannelConfigError, build_notifier, build_notifiers
    from budget.core.notify import notify
    from budget.core.ports import Message
    from budget.services import dashboard_url

    if a.via_launchd:
        from budget.adapters.factory import build_scheduler
        conn = open_db(s)
        conn.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES ('pending_test_notification', '1')")
        print(f"Richiesta inviata al job launchd: {build_scheduler(s).kickstart('runner')}")
        print("Se compare la richiesta «Python vuole controllare Messaggi», scegli Consenti.")
        print(f"Esito nel log: {s.logs_dir / 'budget.log'}")
        return 0
    try:
        notifiers = [build_notifier(s, a.channel)] if a.channel else build_notifiers(s, "alerts")
    except ChannelConfigError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    msg = Message(kind="test", title="Budget: notifica di prova",
                  body="Se leggi questo messaggio, il canale funziona. Il link qui sotto deve essere cliccabile.",
                  minimal="Budget: notifica di prova", link=dashboard_url(s, "/"))
    for ch, status in notify(None, notifiers, msg, dry_run=a.dry_run):
        print(f"{ch}: {status}")
    return 0


def _cash_entry(a, etype: str) -> dict:
    from datetime import datetime
    import uuid

    now = datetime.now().astimezone()
    return {"v": 1, "id": f"cli-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}", "type": etype,
            "text": a.text if etype != "reconcile" else None, "amount": a.amount if etype == "reconcile" else None,
            "category": getattr(a, "category", None), "occurred_at": now.isoformat(timespec="seconds"),
            "source": "cli"}


def cmd_cash_add(s: Settings, a) -> int:
    from datetime import datetime

    from budget.core.cash.ingest import CashEntryError, ingest_entry, parse_entry

    conn = open_db(s)
    now = datetime.now().astimezone()
    try:
        with transaction(conn, dry_run=a.dry_run):
            res = ingest_entry(conn, parse_entry(_cash_entry(a, "expense"), now), today=now.date())
    except CashEntryError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    print(("[DRY-RUN] " if a.dry_run else "") + f"{res.summary}" + (" (da rivedere)" if res.needs_review else ""))
    return 0


def cmd_cash_reconcile(s: Settings, a) -> int:
    from datetime import datetime

    from budget.core.cash.ingest import CashEntryError, ingest_entry, parse_entry

    conn = open_db(s)
    now = datetime.now().astimezone()
    try:
        with transaction(conn, dry_run=a.dry_run):
            res = ingest_entry(conn, parse_entry(_cash_entry(a, "reconcile"), now), today=now.date())
    except CashEntryError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    print(("[DRY-RUN] " if a.dry_run else "") + res.summary)
    return 0


def cmd_cash_inbox(s: Settings, a) -> int:
    from budget.adapters.factory import build_inbox, build_notifiers
    from budget.services import process_cash_inbox

    inbox = build_inbox(s)
    if inbox is None:
        print("Nessuna inbox a cartella configurata.")
        return 0
    conn = open_db(s)
    st = process_cash_inbox(conn, inbox, build_notifiers(s), s, dry_run=a.dry_run)
    for line in st["lines"]:
        print(("[DRY-RUN] " if a.dry_run else "") + line)
    print(f"Importate {st['imported']}, doppie {st['duplicate']}, errori {st['errors']}, da rivedere {st['review']}")
    return 0


def cmd_icloud_setup(s: Settings, a) -> int:
    from budget.adapters.factory import build_inbox

    inbox = build_inbox(s)
    if inbox is None or not hasattr(inbox, "ensure"):
        print("Inbox a cartella non configurata.")
        return 2
    if a.dry_run:
        print(f"[DRY-RUN] creerei {inbox.root} con processed/ ed errors/")
        return 0
    inbox.ensure()
    print(f"Cartella pronta: {inbox.root}\n(su iPhone: File › iCloud Drive › Budget › inbox)")
    return 0


def _runner_lock(s: Settings):
    import fcntl

    fh = open(s.data_dir / "runner.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def cmd_run_due(s: Settings, a) -> int:
    from budget.core.jobs import run_due
    from budget.services import build_jobs

    s.ensure_dirs()
    lock = _runner_lock(s)
    if lock is None:
        print("Un'altra esecuzione è in corso.")
        return 0
    try:
        conn = open_db(s)
        results = run_due(conn, build_jobs(conn, s), dry_run=a.dry_run, force=set(a.force or []))
        for name, summary in results:
            line = f"{name}: {summary}"
            print(("[DRY-RUN] " if a.dry_run else "") + line)
            log.info("job %s", line)
    finally:
        lock.close()
    return 0


def cmd_backup(s: Settings, a) -> int:
    from budget.core import backup as bk
    from budget.services import run_backup

    passphrase = s.get("BUDGET_BACKUP_PASSPHRASE")
    if a.backup_cmd == "set-passphrase":
        if passphrase and not a.force:
            print("Passphrase già impostata. Usa --force per cambiarla (i vecchi backup restano con la vecchia).")
            return 1
        pw = getpass.getpass("Passphrase per i backup (invio = generane una casuale): ")
        if not pw:
            pw = secrets.token_urlsafe(24)
            print("\nPassphrase generata (mostrata SOLO ora, salvala nel tuo gestore di password):\n")
            print(f"    {pw}\n")
        elif len(pw) < 12 or pw != getpass.getpass("Ripeti: "):
            print("Troppo corta (min 12) o diversa.", file=sys.stderr)
            return 2
        set_env_values(s.env_file, {"BUDGET_BACKUP_PASSPHRASE": pw})
        print(f"Salvata in {s.env_file} (permessi 600). I prossimi backup saranno cifrati.")
        return 0
    if a.backup_cmd == "create":
        print(run_backup(open_db(s), s, dry_run=a.dry_run))
    elif a.backup_cmd == "list":
        for b in bk.list_backups(s.backups_dir):
            print(f"{b.when:%Y-%m-%d %H:%M}  {'cifrato ' if b.encrypted else 'in chiaro'}  {b.path.name}")
    elif a.backup_cmd in ("verify", "restore"):
        path = Path(a.file).expanduser()
        if not path.is_absolute() and not path.exists():
            path = s.backups_dir / a.file
        try:
            if a.backup_cmd == "verify":
                info = bk.verify_backup(path, passphrase)
                print(f"OK: schema v{info['schema']}, {info['transactions']} movimenti")
            else:
                if not a.dry_run and not getattr(a, "yes", False):
                    print("Il ripristino sostituisce il database attuale (ne viene salvata una copia).")
                    if input("Scrivi RIPRISTINA per confermare: ").strip() != "RIPRISTINA":
                        print("Annullato.")
                        return 1
                info = bk.restore_backup(path, s.db_path, passphrase, s.backups_dir, dry_run=a.dry_run)
                print(("[DRY-RUN] verificato, non ripristinato: " if a.dry_run else "Ripristinato: ")
                      + f"schema v{info['schema']}, {info['transactions']} movimenti")
        except bk.BackupError as exc:
            print(f"Errore: {exc}", file=sys.stderr)
            return 2
    return 0


def cmd_launchd(s: Settings, a) -> int:
    from budget.adapters.factory import build_scheduler

    sch = build_scheduler(s)
    if a.launchd_cmd == "install":
        if not a.dry_run and (not s.web_password_hash or not s.session_secret):
            print("Prima imposta la password: budget set-password", file=sys.stderr)
            return 2
        if a.dry_run:
            for name, content in sch.render().items():
                print(f"--- {name}\n{content}")
        lines = sch.install(dry_run=a.dry_run)
    elif a.launchd_cmd == "uninstall":
        lines = sch.uninstall(dry_run=a.dry_run)
    elif a.launchd_cmd == "run-now":
        lines = [f"runner avviato: {sch.kickstart('runner')}"]
    else:
        lines = sch.status()
    print("\n".join(lines))
    return 0



# ------------------------------------------------------------------ fase 3: banca

def _bank_status_lines(conn) -> list[str]:
    from datetime import datetime as _dt

    from budget.core.banking.service import days_left

    rows = conn.execute("SELECT * FROM bank_connections").fetchall()
    if not rows:
        return ["Nessun conto collegato."]
    out = []
    now = _dt.now().astimezone()
    for r in rows:
        left = days_left(r["valid_until"], now)
        accs = ", ".join(x["name"] for x in conn.execute(
            "SELECT a.name FROM bank_connection_accounts b JOIN accounts a ON a.id=b.account_id WHERE b.connection_id=?",
            (r["id"],)))
        out.append(f"{r['aspsp_name']} [{r['status']}] conti: {accs or '-'}")
        out.append(f"  consenso fino al {(r['valid_until'] or '?')[:10]}" + (f" ({left} giorni)" if left is not None else ""))
        out.append(f"  storico: {r['history_status']} | ultima sincronizzazione: {(r['last_success_sync_at'] or 'mai')[:16]}"
                   f" | coperto fino al {r['last_synced_date'] or '-'}")
        if r["last_error"]:
            out.append(f"  ultimo errore: {r['last_error']}")
    for g in conn.execute("SELECT * FROM coverage_gaps WHERE resolved_at IS NULL"):
        out.append(f"Periodo da coprire con l'export Excel: {g['gap_from']} → {g['gap_to']}")
    return out


def cmd_bank(s: Settings, a) -> int:
    from datetime import date as _date

    from budget.adapters.factory import ChannelConfigError, build_bank_client, build_notifiers, build_session_store
    from budget.core.banking.models import BankError
    from budget.core.banking.service import BankingError, plan_history, run_history, skip_history
    from budget.services import bank_complete_auth, bank_settings, bank_start_auth, run_bank_sync

    conn = open_db(s)
    try:
        if a.bank_cmd == "status":
            print("\n".join(_bank_status_lines(conn)))
        elif a.bank_cmd == "check-app":
            app = build_bank_client(s).application()
            print(f"Applicazione: {app.get('name')} | ambiente {app.get('environment')} | attiva: {app.get('active')}")
        elif a.bank_cmd in ("link", "renew"):
            url = bank_start_auth(conn, s, "link" if a.bank_cmd == "link" else "renew")
            print("Apri questo indirizzo nel browser e completa l'accesso alla banca:\n")
            print(url + "\n")
            print("Alla fine il browser mostrerà una pagina di errore: è normale. Copia l'indirizzo completo")
            print("dalla barra e incollalo nella dashboard (pagina Banca) oppure: budget bank callback '<indirizzo>'")
        elif a.bank_cmd == "callback":
            res = bank_complete_auth(conn, s, a.url)
            print(f"Collegato: {', '.join(res.accounts)} | consenso fino al {(res.valid_until or '?')[:10]}")
            for m in res.messages:
                print("Attenzione: " + m)
            if res.history_ready:
                print("Ora scarica lo storico (una sola volta): budget bank history --dry-run, poi --confirm")
        elif a.bank_cmd == "history":
            row = conn.execute("SELECT id FROM bank_connections ORDER BY id LIMIT 1").fetchone()
            if not row:
                print("Nessun conto collegato.")
                return 2
            hf = a.date_from or bank_settings(s).get("history_from") or None
            plan = plan_history(conn, row["id"], _date.today(), _date.fromisoformat(hf) if hf else None)
            print(f"Storico per: {', '.join(plan.accounts)} | dal {plan.date_from or 'più vecchio disponibile'} al {plan.date_to}"
                  + (" | RIPRESA di uno scaricamento interrotto" if plan.resume else ""))
            if a.dry_run or not a.confirm:
                print("[DRY-RUN] Nessuna chiamata alla banca. Per scaricare davvero (una sola volta): --confirm")
                return 0
            r = run_history(conn, build_bank_client(s, conn, "history"), build_session_store(s), row["id"], _date.today(),
                            _date.fromisoformat(hf) if hf else None)
            print(f"Storico scaricato: {r.counts.new} nuovi, {r.counts.linked} collegati a import da file, "
                  f"{r.counts.duplicate} già presenti, {r.pages} pagine")
        elif a.bank_cmd == "skip-history":
            row = conn.execute("SELECT id FROM bank_connections ORDER BY id LIMIT 1").fetchone()
            if a.dry_run:
                print("[DRY-RUN] segnerei lo storico come saltato (non si potrà più scaricare con questo flusso)")
            elif row:
                with transaction(conn):
                    skip_history(conn, row["id"])
                print("Storico saltato: da ora la sincronizzazione copre gli ultimi 89 giorni.")
        elif a.bank_cmd == "sync":
            print(run_bank_sync(conn, s, build_notifiers(s), dry_run=a.dry_run, kind="manual"))
    except (BankingError, BankError, ChannelConfigError, ValueError) as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    return 0



# ------------------------------------------------------------------ fase 5: pianificazione

def cmd_plan(s: Settings, a) -> int:
    from budget.adapters.factory import build_notifiers
    from budget.core.planning import recurring as rec
    from budget.core.planning.forecast import month_end_forecast
    from budget.services import run_planning_daily, run_summary

    conn = open_db(s)
    if a.plan_cmd == "forecast":
        acc = None
        if a.account:
            row = conn.execute("SELECT id FROM accounts WHERE name=?", (a.account,)).fetchone()
            if not row:
                print(f"Conto «{a.account}» inesistente", file=sys.stderr)
                return 2
            acc = row["id"]
        f = month_end_forecast(conn, acc)
        print(f"Saldo oggi:                 {format_eur(f.balance_cents):>14}")
        print(f"Ricorrenze in arrivo:       {format_eur(f.recurring_in_cents + f.recurring_out_cents, signed=True):>14}")
        for o in f.items:
            print(f"   {o.due:%d/%m} {o.name[:40]:<40} {format_eur(o.amount_cents):>12}{'' if o.confirmed else ' (proposta)'}")
        print(f"Bollette da pagare:         {format_eur(f.bills_cents):>14}")
        print(f"Spese variabili stimate:    {format_eur(f.variable_cents):>14}  ({format_eur(f.daily_variable_cents)}/giorno × {f.days_left} giorni)")
        print(f"Previsione al {f.month_end:%d/%m/%Y}:     {format_eur(f.projected_cents):>14}")
    elif a.plan_cmd == "recurring":
        with transaction(conn, dry_run=a.dry_run):
            st = rec.refresh(conn)
            rows = conn.execute("SELECT * FROM recurring ORDER BY status, next_due").fetchall()
        print(("[DRY-RUN] " if a.dry_run else "") + f"{st['new']} nuove, {st['updated']} aggiornate")
        for r in rows:
            print(f"  [{r['status']}] {r['name'][:45]:<45} {rec.CADENCE_IT[r['cadence']]:<12} "
                  f"{format_eur(r['expected_amount_cents']):>12} prossima {r['next_due']}")
    elif a.plan_cmd == "check":
        print(run_planning_daily(conn, s, build_notifiers(s), dry_run=a.dry_run))
    elif a.plan_cmd == "summary":
        print(run_summary(conn, s, a.kind, dry_run=a.dry_run))
    return 0



# ------------------------------------------------------------------ fase 6: trasloco e API

def cmd_api_token(s: Settings, a) -> int:
    from budget.adapters.inbox.http_api import token_hash

    if s.get("BUDGET_CASH_API_TOKEN_HASH") and not a.force:
        print("Esiste già un codice. Usa --force per sostituirlo (quello vecchio smetterà di funzionare).")
        return 1
    token = secrets.token_urlsafe(32)
    set_env_values(s.env_file, {"BUDGET_CASH_API_TOKEN_HASH": token_hash(token)})
    print("Codice per il Comando Rapido (mostrato SOLO ora; sul server resta solo la sua impronta):\n")
    print(f"    {token}\n")
    print("Nel Comando Rapido: intestazione  Authorization: Bearer <codice>")
    print("Per attivare l'endpoint: [cash] http_endpoint = true in config.toml (e HTTPS).")
    return 0



def cmd_systemd(s: Settings, a) -> int:
    from budget.adapters.scheduler.systemd import SystemdScheduler

    python = Path(a.python) if a.python else Path(sys.executable)
    config_dir = Path(a.config_dir).expanduser() if a.config_dir else s.config_dir
    sch = SystemdScheduler(python, config_dir, int(s.section("jobs").get("interval_minutes", 5)))
    files = sch.write(Path(a.out).expanduser(), dry_run=a.dry_run)
    for f in files:
        print(("[DRY-RUN] " if a.dry_run else "Scritto ") + str(f))
    print("Non installati. Sulla VM: copia in ~/.config/systemd/user/ e vedi README (Migrazione su VM Linux).")
    return 0



def _bundle_passphrase(confirm: bool) -> str:
    import os
    env = os.environ.get("BUDGET_BUNDLE_PASSPHRASE")
    if env:
        return env
    pw = getpass.getpass("Passphrase del pacchetto di trasloco (min 12 caratteri): ")
    if confirm and pw != getpass.getpass("Ripeti: "):
        raise SystemExit("Le passphrase non coincidono.")
    return pw


def cmd_bundle(s: Settings, a) -> int:
    from budget.migration import BundleError, export_bundle, import_bundle

    try:
        if a.bundle_cmd == "export":
            res = export_bundle(s, Path(a.out), _bundle_passphrase(confirm=not a.dry_run), with_code=a.with_code,
                                dry_run=a.dry_run)
            print(("[DRY-RUN] creerei " if a.dry_run else "Creato ") + f"{res.path} (cifrato, permessi 600)")
            print(f"Schema v{res.schema}, {res.transactions} movimenti. Contenuto:")
            for f in res.files:
                print(f"  · {f}")
            if not a.dry_run:
                print("Conserva la passphrase: senza di essa il pacchetto non si apre. Il file contiene i tuoi segreti:")
                print("copialo sulla VM con scp e cancellalo dove non serve più.")
        else:
            from budget.config import default_data_dir
            cfg = Path(a.config_dir).expanduser() if a.config_dir else s.config_dir
            data = Path(a.data_dir).expanduser() if a.data_dir else default_data_dir()
            res = import_bundle(Path(a.file), _bundle_passphrase(confirm=False), cfg, data, dry_run=a.dry_run,
                                extract_code_to=Path(a.code_dir) if a.code_dir else None)
            m = res.manifest
            print(f"Pacchetto del {m['created_at']} da {m['platform']}, schema v{m['schema']}: integrità verificata.")
            for w in res.written:
                print(("[DRY-RUN] scriverei " if a.dry_run else "Scritto ") + w)
            for c in res.saved_copies:
                print(f"Copia di sicurezza: {c}")
            if res.hints:
                print("\nDa sistemare dopo il trasloco da macOS:")
                for h in res.hints:
                    print(f"  · {h}")
            if not a.dry_run:
                print("\nPoi: budget init (aggiorna lo schema se serve) e budget bank status.")
    except BundleError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="budget", description="Budget personale")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="crea/aggiorna il database (migrazioni)")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("import", help="importa un export MPS (.xlsx/.csv)")
    sp.add_argument("file")
    sp.add_argument("--account", help="nome del conto (predefinito da config)")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_import)

    sp = sub.add_parser("accounts", help="saldi per conto")
    sp.set_defaults(func=cmd_accounts)

    sp = sub.add_parser("rules", help="regole di categorizzazione")
    rs = sp.add_subparsers(dest="rules_cmd", required=True)
    ra = rs.add_parser("apply", help="riapplica le regole ai movimenti non scelti a mano")
    ra.add_argument("--dry-run", action="store_true")
    ra.set_defaults(func=cmd_rules_apply)

    sp = sub.add_parser("set-password", help="imposta la password della dashboard")
    sp.add_argument("--rotate-secret", action="store_true", help="rigenera anche il segreto di sessione")
    sp.set_defaults(func=cmd_set_password)

    sp = sub.add_parser("web", help="avvia la dashboard")
    sp.set_defaults(func=cmd_web)

    sp = sub.add_parser("export", help="esporta i movimenti")
    sp.add_argument("--format", choices=["csv", "xlsx"], default="xlsx")
    sp.add_argument("--month", help="AAAA-MM")
    sp.add_argument("--out", required=True)
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("notify", help="notifiche")
    ns = sp.add_subparsers(dest="notify_cmd", required=True)
    nt = ns.add_parser("test", help="invia una notifica di prova")
    nt.add_argument("--channel", choices=["imessage", "email", "console"])
    nt.add_argument("--dry-run", action="store_true")
    nt.add_argument("--via-launchd", action="store_true", help="invia la prova dal job launchd (permessi)")
    nt.set_defaults(func=cmd_notify_test)

    sp = sub.add_parser("cash", help="contanti")
    cs = sp.add_subparsers(dest="cash_cmd", required=True)
    ca = cs.add_parser("add", help='registra una spesa: budget cash add "12,50 caffè"')
    ca.add_argument("text")
    ca.add_argument("--category")
    ca.add_argument("--dry-run", action="store_true")
    ca.set_defaults(func=cmd_cash_add)
    cr = cs.add_parser("reconcile", help="quanto hai davvero nel portafoglio")
    cr.add_argument("amount")
    cr.add_argument("--dry-run", action="store_true")
    cr.set_defaults(func=cmd_cash_reconcile)
    ci = cs.add_parser("inbox", help="elabora subito la cartella inbox")
    ci.add_argument("--dry-run", action="store_true")
    ci.set_defaults(func=cmd_cash_inbox)

    sp = sub.add_parser("icloud-setup", help="crea la cartella iCloud Drive/Budget/inbox")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_icloud_setup)

    sp = sub.add_parser("categorie", help="categorie da categorie.toml")
    cs2 = sp.add_subparsers(dest="cat_cmd", required=True)
    c1 = cs2.add_parser("sync", help="aggiunge le categorie nuove del file e aggiorna le descrizioni (non cancella)")
    c1.add_argument("--dry-run", action="store_true")
    c1.add_argument("--file", help="percorso del file (predefinito: categorie.toml nella cartella di configurazione)")
    c1.set_defaults(func=cmd_categories_sync)
    c2 = cs2.add_parser("esporta", help="stampa le categorie del database in formato categorie.toml")
    c2.set_defaults(func=cmd_categories_export, dry_run=False)

    sp = sub.add_parser("categorizza", help="categorizza gli esercenti (chiavi, regole imparate, regole per esercente)")
    sp.add_argument("--dry-run", action="store_true", help="mostra cosa verrebbe categorizzato senza salvare nulla")
    sp.add_argument("--dettagli", action="store_true", help="elenca le regole imparate")
    sp.add_argument("--senza-ai", action="store_true", help="solo normalizzazione e regole")
    sp.add_argument("--ricollega", action="store_true",
                    help="solo manutenzione delle proposte AI già salvate (ricollega le categorie, cancella quelle "
                         "delle chiavi escluse): nessuna chiamata all'AI")
    sp.add_argument("--max-richieste", type=int, default=None, metavar="N",
                    help="al massimo N richieste all'AI in questo giro (sempre entro il tetto giornaliero)")
    sp.set_defaults(func=cmd_categorize)

    sp = sub.add_parser("giroconti", help="collega i giroconti tra i tuoi conti bancari (uscita da uno, entrata sull'altro)")
    sp.add_argument("--dry-run", action="store_true", help="mostra le coppie senza salvare nulla")
    sp.add_argument("--anche-manuali", action="store_true",
                    help="comprende anche i movimenti con una categoria scelta a mano (di norma non vengono toccati)")
    sp.set_defaults(func=cmd_giroconti)

    sp = sub.add_parser("accessi", help="chiavi dell'API in sola lettura per strumenti esterni (crea, elenca, revoca)")
    ac = sp.add_subparsers(dest="accessi_cmd", required=True)
    x = ac.add_parser("crea", help="crea una chiave (mostrata una sola volta)")
    x.add_argument("--nome", required=True, help="a chi la dai, es. Claude")
    x.add_argument("--livello", choices=["statistiche", "movimenti"], default="statistiche")
    x.add_argument("--giorni", type=int, choices=[30, 90, 365], default=90, help="scadenza")
    ac.add_parser("elenca", help="elenco delle chiavi con stato, scadenza e utilizzo")
    x = ac.add_parser("revoca", help="revoca una chiave (smette subito di funzionare)")
    x.add_argument("id", type=int)
    sp.set_defaults(func=cmd_accessi)

    sp = sub.add_parser("run-due", help="esegue i job scaduti (lanciato da launchd)")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--force", nargs="*", help="forza i job indicati (es. backup)")
    sp.set_defaults(func=cmd_run_due)

    sp = sub.add_parser("backup", help="backup del database")
    bs = sp.add_subparsers(dest="backup_cmd", required=True)
    b1 = bs.add_parser("create", help="crea un backup ora")
    b1.add_argument("--dry-run", action="store_true")
    b2 = bs.add_parser("list", help="elenca i backup")
    b3 = bs.add_parser("verify", help="verifica integrità di un backup")
    b3.add_argument("file")
    b4 = bs.add_parser("restore", help="ripristina un backup")
    b4.add_argument("file")
    b4.add_argument("--dry-run", action="store_true")
    b4.add_argument("--yes", action="store_true", help="non chiedere conferma")
    b5 = bs.add_parser("set-passphrase", help="imposta la passphrase di cifratura dei backup")
    b5.add_argument("--force", action="store_true")
    b5.set_defaults(dry_run=False)
    for b in (b1, b2, b3, b4, b5):
        b.set_defaults(func=cmd_backup)
    b2.set_defaults(dry_run=False)
    b3.set_defaults(dry_run=False)


    sp = sub.add_parser("bank", help="collegamento bancario (Enable Banking)")
    bks = sp.add_subparsers(dest="bank_cmd", required=True)
    for name, hlp in (("status", "stato del collegamento e del consenso"), ("check-app", "verifica l'applicazione"),
                      ("link", "primo collegamento: genera il link della banca"), ("renew", "rinnova il consenso")):
        x = bks.add_parser(name, help=hlp)
        x.set_defaults(func=cmd_bank, dry_run=False)
    x = bks.add_parser("callback", help="completa l'autorizzazione con l'indirizzo di ritorno")
    x.add_argument("url")
    x.set_defaults(func=cmd_bank, dry_run=False)
    x = bks.add_parser("history", help="scarica lo storico completo (UNA sola volta)")
    x.add_argument("--from", dest="date_from", help="AAAA-MM-GG (predefinito: tutto il disponibile)")
    x.add_argument("--dry-run", action="store_true")
    x.add_argument("--confirm", action="store_true", help="esegue davvero lo scaricamento unico")
    x.set_defaults(func=cmd_bank)
    x = bks.add_parser("skip-history", help="rinuncia allo storico e abilita la sincronizzazione")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_bank)
    x = bks.add_parser("sync", help="sincronizza ora")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_bank)


    sp = sub.add_parser("plan", help="budget, ricorrenze, previsione, riepiloghi")
    pls = sp.add_subparsers(dest="plan_cmd", required=True)
    x = pls.add_parser("forecast", help="previsione del saldo a fine mese")
    x.add_argument("--account", help="nome del conto (predefinito: tutti)")
    x.set_defaults(func=cmd_plan, dry_run=False)
    x = pls.add_parser("recurring", help="riconosce le ricorrenze")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_plan)
    x = pls.add_parser("check", help="ricorrenze + avvisi budget (come il job giornaliero)")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_plan)
    x = pls.add_parser("summary", help="invia un riepilogo")
    x.add_argument("kind", choices=["weekly", "monthly"])
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_plan)


    sp = sub.add_parser("api", help="endpoint HTTPS per le spese in contanti (fase 6)")
    aps = sp.add_subparsers(dest="api_cmd", required=True)
    x = aps.add_parser("new-token", help="genera il codice di accesso per il Comando Rapido")
    x.add_argument("--force", action="store_true")
    x.set_defaults(func=cmd_api_token, dry_run=False)


    sp = sub.add_parser("systemd", help="genera i file systemd per Linux (non li installa)")
    sp.add_argument("--out", default="deploy/systemd")
    sp.add_argument("--python", help="percorso di python sulla VM (es. /home/utente/budget/.venv/bin/python)")
    sp.add_argument("--config-dir", help="cartella del progetto sulla VM (es. /home/utente/budget)")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_systemd)


    sp = sub.add_parser("bundle", help="trasloco: esporta/importa DB, configurazione e segreti (cifrato)")
    bus = sp.add_subparsers(dest="bundle_cmd", required=True)
    x = bus.add_parser("export", help="crea il pacchetto cifrato")
    x.add_argument("--out", required=True)
    x.add_argument("--with-code", action="store_true", help="includi anche il codice (git archive)")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_bundle)
    x = bus.add_parser("import", help="ripristina un pacchetto (anche su Linux)")
    x.add_argument("file")
    x.add_argument("--config-dir", help="cartella del progetto di destinazione (predefinito: questa)")
    x.add_argument("--data-dir", help="cartella dati di destinazione (predefinito: quella standard del sistema)")
    x.add_argument("--code-dir", help="se il pacchetto contiene il codice, estrailo qui")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(func=cmd_bundle)


    sp = sub.add_parser("security", help="emergenza: sblocca, disattiva il blocco geografico, chiudi sessioni, azzera la 2FA")
    scs = sp.add_subparsers(dest="security_cmd", required=True)
    for name, hlp in (("log", "ultimi tentativi di accesso"), ("unlock", "rimuove il blocco per tentativi falliti"),
                      ("geo-off", "disattiva il blocco geografico"), ("logout-all", "chiude tutte le sessioni"),
                      ("reset-2fa", "azzera la 2FA (da riconfigurare al prossimo accesso)")):
        x = scs.add_parser(name, help=hlp)
        x.add_argument("--dry-run", action="store_true")
        x.set_defaults(func=cmd_security)

    sp = sub.add_parser("launchd", help="job pianificati su macOS")
    ls_ = sp.add_subparsers(dest="launchd_cmd", required=True)
    for name in ("install", "uninstall", "status", "run-now"):
        x = ls_.add_parser(name)
        x.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_launchd)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configurazione non valida: {exc}", file=sys.stderr)
        return 2
    from budget.logging_setup import setup_logging

    setup_logging(settings, console=False)
    return args.func(settings, args)


if __name__ == "__main__":
    sys.exit(main())
