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


def cmd_set_password(s: Settings, a) -> int:
    from argon2 import PasswordHasher

    pw = getpass.getpass("Nuova password della dashboard: ")
    if len(pw) < 10:
        print("Usa almeno 10 caratteri.", file=sys.stderr)
        return 2
    if pw != getpass.getpass("Ripeti la password: "):
        print("Le password non coincidono.", file=sys.stderr)
        return 2
    values = {"BUDGET_WEB_PASSWORD_HASH": PasswordHasher().hash(pw)}
    if not s.session_secret or a.rotate_secret:
        values["BUDGET_SESSION_SECRET"] = secrets.token_urlsafe(48)
    set_env_values(s.env_file, values)
    print(f"Password salvata (come hash) in {s.env_file}. Riavvia la dashboard se è in esecuzione.")
    return 0


def cmd_web(s: Settings, a) -> int:
    import uvicorn

    from budget.web.app import create_app

    if not s.web_password_hash or not s.session_secret:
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
