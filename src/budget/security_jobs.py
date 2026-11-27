"""Controlli automatici di sicurezza e funzionamento (girano sulla macchina con `budget run-due`).

- monitor (ogni 15 minuti): l'app risponde, Caddy è attivo, DuckDNS punta all'IP della macchina,
  il certificato HTTPS non sta per scadere. Avviso solo quando lo stato CAMBIA (guasto / ripristino).
- dipendenze (ogni settimana): pip-audit cerca vulnerabilità note nei pacchetti Python installati.
- database geografico (ogni mese, solo se il blocco geografico è attivo).
Limite noto: se l'intera macchina è spenta o irraggiungibile nessuno può avvisarti da qui.
"""
from __future__ import annotations

import json
import logging
import socket
import ssl
import sqlite3
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from budget.config import Settings
from budget.core.notify import notify
from budget.core.ports import Message

log = logging.getLogger("budget.security_jobs")
METADATA_IP = ("http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/"
               "access-configs/0/external-ip")


def _domain(settings: Settings) -> str | None:
    url = settings.get("BUDGET_PUBLIC_URL") or ""
    host = urlsplit(url).hostname
    return host if host and host not in ("127.0.0.1", "localhost") else None


def _get(url: str, headers: dict | None = None, timeout: int = 8) -> str:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "budget-monitor/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(2000).decode("utf-8", "replace")


def run_checks(settings: Settings) -> list[tuple[str, bool, str]]:
    checks: list[tuple[str, bool, str]] = []
    try:
        ok = _get(f"http://127.0.0.1:{settings.web_port}/healthz").strip() == "ok"
        checks.append(("app", ok, "risponde" if ok else "risposta inattesa"))
    except Exception as exc:
        checks.append(("app", False, f"non risponde ({type(exc).__name__})"))
    if sys.platform.startswith("linux"):
        r = subprocess.run(["systemctl", "is-active", "caddy"], capture_output=True, text=True)
        checks.append(("caddy", r.stdout.strip() == "active", r.stdout.strip() or "sconosciuto"))
    dom = _domain(settings)
    if dom:
        try:
            resolved = socket.gethostbyname(dom)
            try:
                mine = _get(METADATA_IP, {"Metadata-Flavor": "Google"}).strip()
            except Exception:
                mine = None
            ok = mine is None or resolved == mine
            checks.append(("duckdns", ok, f"{dom} → {resolved}" + ("" if ok else f" (la macchina è {mine})")))
        except Exception as exc:
            checks.append(("duckdns", False, f"{dom} non risolve ({type(exc).__name__})"))
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((dom, 443), timeout=8) as sock:
                with ctx.wrap_socket(sock, server_hostname=dom) as tls:
                    exp = datetime.strptime(tls.getpeercert()["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            days = (exp - datetime.now(timezone.utc)).days
            checks.append(("certificato", days >= 14, f"scade tra {days} giorni"))
        except Exception as exc:
            checks.append(("certificato", False, f"HTTPS non raggiungibile ({type(exc).__name__})"))
    return checks


def run_monitor(conn: sqlite3.Connection, settings: Settings, notifiers: list, dry_run: bool = False) -> str:
    checks = run_checks(settings)
    bad = [c for c in checks if not c[1]]
    state = "ko:" + ",".join(c[0] for c in bad) if bad else "ok"
    prev = conn.execute("SELECT value FROM app_state WHERE key='monitor_state'").fetchone()
    prev = prev["value"] if prev else "ok"
    if state != prev and not dry_run:
        conn.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES ('monitor_state', ?)", (state,))
        if bad:
            body = "Problemi rilevati: " + "; ".join(f"{c[0]}: {c[2]}" for c in bad)
            msg = Message("monitor", "Budget: qualcosa non funziona", body, minimal="Budget: problema di funzionamento.",
                          dedup_key=f"monitor:{state}:{datetime.now():%Y%m%d%H}")
        else:
            msg = Message("monitor", "Budget: tutto di nuovo funzionante", "Tutti i controlli sono di nuovo regolari.",
                          minimal="Budget: tornato tutto regolare.", dedup_key=f"monitor:ok:{datetime.now():%Y%m%d%H}")
        notify(conn, notifiers, msg)
    return "; ".join(f"{n} {'ok' if ok else 'KO'} ({d})" for n, ok, d in checks)


def run_dependency_audit(conn: sqlite3.Connection, notifiers: list, dry_run: bool = False) -> str:
    exe = Path(sys.executable).with_name("pip-audit")
    if not exe.exists():
        return "pip-audit non installato (pip install pip-audit)"
    r = subprocess.run([str(exe), "--format", "json", "--progress-spinner", "off"], capture_output=True, text=True,
                       timeout=600)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        return f"pip-audit non riuscito (codice {r.returncode})"
    deps = data.get("dependencies", data if isinstance(data, list) else [])
    vulns = [(d["name"], d["version"], v["id"], ",".join(v.get("fix_versions") or []) or "nessuna")
             for d in deps for v in d.get("vulns", [])]
    if vulns and not dry_run:
        lines = [f"{n} {ver}: {vid} (versione corretta: {fix})" for n, ver, vid, fix in vulns]
        notify(conn, notifiers, Message(
            "dependencies", f"Budget: {len(vulns)} vulnerabilità nelle dipendenze",
            "\n".join(lines) + "\n\nPer aggiornare: vedi README › Sicurezza › Aggiornamenti.",
            minimal="Budget: aggiornamenti di sicurezza disponibili.",
            dedup_key="deps:" + ",".join(sorted(v[2] for v in vulns))))
    return f"{len(deps)} pacchetti controllati, {len(vulns)} vulnerabilità"


def run_geo_update(conn: sqlite3.Connection, settings: Settings, dry_run: bool = False) -> str:
    from budget.adapters.geo.dbip import DbIpGeo
    from budget.core.security import auth

    enabled = auth.get_state(conn, "geo_enabled") == "1"
    path = settings.data_dir / "geo" / "dbip-country.sqlite3"
    fresh = path.exists() and (datetime.now().timestamp() - path.stat().st_mtime) < 32 * 86400
    if fresh:
        return "database geografico aggiornato"
    if not enabled and path.exists():
        return "blocco geografico spento: aggiornamento non necessario"
    if dry_run:
        return "[dry-run] scaricherei il database geografico"
    n = DbIpGeo(path).download()
    return f"database geografico scaricato ({n} intervalli)"
