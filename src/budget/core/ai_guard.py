"""Guardiano unico per TUTTE le chiamate AI (categorizzazione oggi; OCR scontrini, riepiloghi… domani).

Ogni funzione che usa l'AI passa da `Guard.call(...)`, che PRIMA della chiamata controlla:
- che l'AI non sia sospesa (dopo un 429 resta ferma fino al reset della quota);
- il tetto giornaliero di richieste (e di ricerche web, se permesse);
- la pausa minima tra due richieste;
e DOPO registra l'esito in `ai_usage` (richieste, errori, 429, token) e in `ai_state` (ultimo errore, ultimo 429).

Modalità «solo gratuito» ([ai] free_only = true, predefinita): niente ricerca Google, tetto di richieste
ridotto, pausa tra le richieste e, al primo 429, sospensione fino al reset della quota di Gemini.
La quota gratuita di Gemini si azzera a mezzanotte ora del Pacifico (circa le 09:00 in Italia): per questo
il «giorno» dei contatori è quello del Pacifico, non quello italiano.
"""
from __future__ import annotations

import calendar
import logging
import math
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from budget.core.masking import redact_text

log = logging.getLogger("budget.ai")

try:
    from zoneinfo import ZoneInfo
    QUOTA_TZ = ZoneInfo("America/Los_Angeles")
    LOCAL_TZ = ZoneInfo("Europe/Rome")
except Exception:   # pragma: no cover - sistema senza fusi orari
    QUOTA_TZ = timezone(timedelta(hours=-8))
    LOCAL_TZ = timezone(timedelta(hours=1))

FREE_DEFAULTS = {"free_only": True, "free_daily_calls": 20, "free_min_interval_seconds": 15}
WARN_RATIO = 0.8
OVERLOAD_DEFAULTS = {"overload_pause_minutes": 60, "overload_max_pauses": 3}
KIND_QUOTA, KIND_OVERLOAD, KIND_OVERLOAD_STOP = "quota", "overload", "overload_stop"
ALERT_QUOTA, ALERT_429 = "quota80", "rate_limited"
REMINDER = ("La chiave deve essere di un progetto Google senza fatturazione: verifica in AI Studio che risulti "
            "Free tier. I limiti valgono per progetto, non per chiave.")


class AIError(RuntimeError):
    calls = 1          # richieste HTTP davvero partite prima dell'errore (i fornitori possono cambiarlo)


class AIRateLimited(AIError):
    """Il fornitore ha risposto 429 (quota o limite di richieste)."""


class AITransient(AIError):
    """Errore temporaneo del fornitore (HTTP 500/502/503/504 o rete): si può riprovare, ma sempre dal guardiano.
    `status`: codice HTTP (503 = fornitore sovraccarico), None per gli errori di rete."""

    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


class AIBlocked(AIError):
    """Il guardiano non ha fatto partire la chiamata. `why`: off | suspended | cap | searches | grounding."""
    calls = 0

    def __init__(self, why: str, text: str):
        super().__init__(text)
        self.why = why


# ------------------------------------------------------------------ tempo

def _utc(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return _utc(datetime.fromisoformat(s.replace("Z", "+00:00")))
    except ValueError:
        return None


def quota_day(now: datetime | None = None) -> str:
    """Il giorno (AAAA-MM-GG) secondo l'orologio della quota Gemini: ora del Pacifico."""
    return _utc(now).astimezone(QUOTA_TZ).date().isoformat()


def next_reset(now: datetime | None = None) -> datetime:
    """Prossima mezzanotte del Pacifico (in UTC): lì Gemini azzera la quota giornaliera."""
    local = _utc(now).astimezone(QUOTA_TZ)
    nxt = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tzinfo=QUOTA_TZ)
    return nxt.astimezone(timezone.utc)


def local_str(dt: datetime | str | None) -> str | None:
    """Data e ora italiana leggibile (GG/MM/AAAA HH:MM)."""
    d = _parse(dt) if isinstance(dt, str) else dt
    return _utc(d).astimezone(LOCAL_TZ).strftime("%d/%m/%Y %H:%M") if d else None


# ------------------------------------------------------------------ limiti effettivi

def limits(cfg: dict) -> dict:
    """Limiti davvero applicati. Se `free_only` manca vale come attivo (scelta prudente)."""
    daily = max(0, int(cfg.get("daily_calls", 0) or 0))
    if bool(cfg.get("free_only", True)):
        free_cap = max(0, int(cfg.get("free_daily_calls", FREE_DEFAULTS["free_daily_calls"]) or 0))
        pause = max(0.0, float(cfg.get("free_min_interval_seconds", FREE_DEFAULTS["free_min_interval_seconds"]) or 0))
        return {"free_only": True, "grounding": False, "daily_searches": 0,
                "daily_calls": min(daily, free_cap), "min_interval": pause}
    return {"free_only": False, "grounding": bool(cfg.get("grounding")),
            "daily_searches": max(0, int(cfg.get("daily_searches", 0) or 0)), "daily_calls": daily, "min_interval": 0.0}


# ------------------------------------------------------------------ contatori e stato

_ZERO = {"calls": 0, "searches": 0, "errors": 0, "keys_done": 0, "rate_limited": 0, "tokens_in": 0, "tokens_out": 0}


def usage(conn: sqlite3.Connection, day: str | None = None, now: datetime | None = None) -> dict:
    day = day or quota_day(now)
    r = conn.execute("SELECT * FROM ai_usage WHERE day=?", (day,)).fetchone()
    return dict(r) if r else dict(_ZERO, day=day)


def add_usage(conn: sqlite3.Connection, *, calls=0, searches=0, errors=0, keys=0, rate_limited=0, tokens_in=0,
              tokens_out=0, now: datetime | None = None) -> None:
    """Fuori da ogni transazione lunga: il conteggio resta anche se poi qualcosa va storto."""
    conn.execute(
        "INSERT INTO ai_usage(day, calls, searches, errors, keys_done, rate_limited, tokens_in, tokens_out)"
        " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET calls=calls+excluded.calls,"
        " searches=searches+excluded.searches, errors=errors+excluded.errors, keys_done=keys_done+excluded.keys_done,"
        " rate_limited=rate_limited+excluded.rate_limited, tokens_in=tokens_in+excluded.tokens_in,"
        " tokens_out=tokens_out+excluded.tokens_out",
        (quota_day(now), int(calls), int(searches), int(errors), int(keys), int(rate_limited), int(tokens_in),
         int(tokens_out)))


def state(conn: sqlite3.Connection) -> dict:
    r = conn.execute("SELECT * FROM ai_state WHERE id=1").fetchone()
    if r is None:
        conn.execute("INSERT OR IGNORE INTO ai_state(id) VALUES (1)")
        r = conn.execute("SELECT * FROM ai_state WHERE id=1").fetchone()
    return dict(r)


def _set_state(conn: sqlite3.Connection, **kw) -> None:
    state(conn)   # garantisce la riga
    conn.execute("UPDATE ai_state SET " + ", ".join(f"{k}=?" for k in kw) + " WHERE id=1", tuple(kw.values()))


def suspended_until(conn: sqlite3.Connection, now: datetime | None = None) -> datetime | None:
    """Fine della sospensione, se ancora in corso."""
    until = _parse(state(conn)["suspended_until"])
    return until if until and until > _utc(now) else None


def suspend(conn: sqlite3.Connection, reason: str, now: datetime | None = None) -> datetime:
    """Sospensione fino al reset della quota (dopo un 429)."""
    until = next_reset(now)
    _set_state(conn, suspended_until=_iso(until), suspended_reason=reason[:200], suspended_kind=KIND_QUOTA)
    log.warning("AI sospesa fino a %s (ora italiana): %s", local_str(until), reason[:120])
    return until


def overload_pauses(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Pause per sovraccarico (503) già fatte nel giorno della quota in corso."""
    st = state(conn)
    return int(st["overload_pauses"] or 0) if st["overload_day"] == quota_day(now) else 0


def pause_overload(conn: sqlite3.Connection, cfg: dict, now: datetime | None = None) -> datetime:
    """Il fornitore è sovraccarico (HTTP 503 anche dopo il nuovo tentativo): pausa breve, salvata nel database.
    Alla terza pausa dello stesso giorno ci si ferma fino al reset della quota."""
    now = _utc(now)
    minutes = max(1, int(cfg.get("overload_pause_minutes", OVERLOAD_DEFAULTS["overload_pause_minutes"]) or 60))
    most = max(1, int(cfg.get("overload_max_pauses", OVERLOAD_DEFAULTS["overload_max_pauses"]) or 3))
    n = overload_pauses(conn, now) + 1
    if n >= most:
        until, kind = next_reset(now), KIND_OVERLOAD_STOP
        reason = f"{n} pause per sovraccarico di Google oggi (HTTP 503)"
    else:
        until, kind = min(now + timedelta(minutes=minutes), next_reset(now)), KIND_OVERLOAD
        reason = f"sovraccarico di Google (HTTP 503), pausa {n} di oggi"
    _set_state(conn, suspended_until=_iso(until), suspended_reason=reason, suspended_kind=kind,
               overload_day=quota_day(now), overload_pauses=n)
    log.warning("AI in pausa fino a %s (ora italiana): %s", local_str(until), reason)
    return until


def block_label(conn: sqlite3.Connection, now: datetime | None = None) -> str | None:
    """Frase pronta se l'AI è ferma («in pausa per sovraccarico di Google fino alle 19:14», «sospesa fino alle …»)."""
    until = suspended_until(conn, now)
    if not until:
        return None
    kind = state(conn)["suspended_kind"]
    if kind == KIND_OVERLOAD:
        return f"in pausa per sovraccarico di Google fino alle {local_str(until)[11:]}"
    if kind == KIND_OVERLOAD_STOP:
        return f"ferma fino alle {local_str(until)} (troppe pause per sovraccarico di Google oggi)"
    return f"sospesa fino alle {local_str(until)}"


def one_line(text, limit: int = 200) -> str:
    """Testo d'errore su una sola riga (a capo e spazi ripetuti → uno spazio), senza segreti, troncato."""
    return " ".join(redact_text(str(text)).split())[:limit]


def _clean(text: str) -> str:
    return one_line(text, 200)


# ------------------------------------------------------------------ il guardiano

class Guard:
    """Un guardiano per giro di lavoro. `now` e `sleep` si possono sostituire nei test (niente attese vere)."""

    def __init__(self, conn: sqlite3.Connection, cfg: dict, *, now=None, sleep=time.sleep):
        self.conn, self.cfg, self.sleep = conn, cfg, sleep
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.limits = limits(cfg)

    def now(self) -> datetime:
        return _utc(self._now())

    def used(self) -> dict:
        return usage(self.conn, now=self.now())

    def check(self, grounding: bool = False, searches: int = 0) -> None:
        """Solleva AIBlocked se la chiamata non deve partire."""
        if not self.cfg.get("enabled", False):
            raise AIBlocked("off", "AI spenta in config.toml ([ai] enabled = false)")
        until = suspended_until(self.conn, self.now())
        if until:
            raise AIBlocked("suspended", f"AI {block_label(self.conn, self.now())} (ora italiana)")
        u, lim = self.used(), self.limits
        if u["calls"] >= lim["daily_calls"]:
            raise AIBlocked("cap", f"tetto giornaliero di {lim['daily_calls']} richieste raggiunto")
        if grounding:
            if not lim["grounding"]:
                raise AIBlocked("grounding", "ricerca web non permessa"
                                + (" in modalità solo gratuito" if lim["free_only"] else ""))
            if u["searches"] + max(0, searches) > lim["daily_searches"]:
                raise AIBlocked("searches", f"tetto giornaliero di {lim['daily_searches']} ricerche raggiunto")

    def _wait(self) -> None:
        pause = self.limits["min_interval"]
        last = _parse(state(self.conn)["last_call_at"])
        if pause <= 0 or last is None:
            return
        left = pause - (self.now() - last).total_seconds()
        if 0 < left <= pause:        # un orologio spostato all'indietro non deve bloccare per ore
            self.sleep(left)

    def call(self, fn, *, feature: str = "ai", grounding: bool = False, searches: int = 0):
        """Esegue `fn()` (la chiamata vera al fornitore) sotto controllo. `fn` restituisce un oggetto con,
        se li ha, `calls`, `searches`, `tokens_in`, `tokens_out`. `searches` = ricerche web previste."""
        self.check(grounding, searches)
        self._wait()
        _set_state(self.conn, last_call_at=_iso(self.now()))
        t0 = time.monotonic()

        def note(outcome: str) -> None:      # una riga di log per ogni tentativo: esito e durata, mai dati o chiavi
            log.info("AI %s: %s in %.1f s (oggi %s/%s richieste)", feature, outcome, time.monotonic() - t0,
                     self.used()["calls"], self.limits["daily_calls"])
        try:
            reply = fn()
        except AIRateLimited as exc:
            now = self.now()
            add_usage(self.conn, calls=max(1, exc.calls), errors=1, rate_limited=1, now=now)
            text = f"{feature}: {_clean(exc)}"
            _set_state(self.conn, last_429_at=_iso(now), last_429=text, last_call_at=_iso(now))
            if self.limits["free_only"]:
                suspend(self.conn, "limite di richieste del fornitore (HTTP 429)", now)
            add_alert(self.conn, ALERT_429, now)
            note("HTTP 429")
            raise
        except Exception as exc:
            now = self.now()
            add_usage(self.conn, calls=max(1, getattr(exc, "calls", 1)), errors=1, now=now)
            _set_state(self.conn, last_error_at=_iso(now), last_error=f"{feature}: {_clean(exc)}", last_call_at=_iso(now))
            note("errore " + _clean(exc))
            raise
        now = self.now()
        add_usage(self.conn, calls=max(1, int(getattr(reply, "calls", 1) or 1)), searches=getattr(reply, "searches", 0) or 0,
                  tokens_in=getattr(reply, "tokens_in", 0) or 0, tokens_out=getattr(reply, "tokens_out", 0) or 0, now=now)
        _set_state(self.conn, last_call_at=_iso(now))
        note("riuscita")
        cap = self.limits["daily_calls"]
        if cap > 0 and self.used()["calls"] >= math.ceil(WARN_RATIO * cap):
            add_alert(self.conn, ALERT_QUOTA, now)
        return reply


# ------------------------------------------------------------------ avvisi (al massimo uno al giorno per tipo)

def add_alert(conn: sqlite3.Connection, kind: str, now: datetime | None = None) -> bool:
    """Segna un avviso da mandare. La chiave (giorno, tipo) garantisce che sia uno solo al giorno per tipo."""
    cur = conn.execute("INSERT OR IGNORE INTO ai_alerts(day, kind, created_at) VALUES (?,?,?)",
                       (quota_day(now), kind, _iso(_utc(now))))
    return cur.rowcount > 0


def send_alerts(conn: sqlite3.Connection, notifiers: list, cfg: dict, link: str | None = None,
                now: datetime | None = None, dry_run: bool = False) -> int:
    """Manda sul canale degli avvisi quelli segnati e non ancora inviati. Restituisce quanti ne ha inviati."""
    from budget.core.notify import notify
    from budget.core.ports import Message

    if not notifiers:
        return 0
    lim, sent = limits(cfg), 0
    since = (_utc(now).astimezone(QUOTA_TZ).date() - timedelta(days=1)).isoformat()
    rows = conn.execute("SELECT day, kind FROM ai_alerts WHERE sent_at IS NULL AND day >= ? ORDER BY day, kind",
                        (since,)).fetchall()
    for r in rows:
        u, st = usage(conn, r["day"]), state(conn)
        if r["kind"] == ALERT_QUOTA:
            title = "Traccia: uso AI all'80% del tetto di oggi"
            body = (f"Richieste AI usate oggi: {u['calls']} su {lim['daily_calls']}. Al tetto l'AI si ferma da sola "
                    f"fino al reset della quota (circa le 09:00 italiane).")
        elif r["kind"] == ALERT_429:
            title = "Traccia: l'AI ha ricevuto un 429 (limite di richieste)"
            until = local_str(st["suspended_until"]) if suspended_until(conn, now) else None
            body = ("Il fornitore AI ha rifiutato una richiesta per limite di quota. "
                    + (f"L'AI è sospesa fino alle {until} (ora italiana)." if until else "Nessun altro tentativo in questo giro.")
                    + " Controlla in AI Studio che il progetto sia Free tier.")
        else:
            continue
        msg = Message(kind="ai_" + r["kind"], title=title, body=body, minimal=title, link=link,
                      dedup_key=f"ai:{r['kind']}:{r['day']}")
        res = notify(conn, notifiers, msg, dry_run=dry_run)
        if not dry_run and any(s in ("inviata", "già inviata") for _, s in res):
            conn.execute("UPDATE ai_alerts SET sent_at=? WHERE day=? AND kind=?", (_iso(_utc(now)), r["day"], r["kind"]))
            sent += 1
    return sent


# ------------------------------------------------------------------ riepilogo per sito, app e API

def month_totals(conn: sqlite3.Connection, month: str) -> dict:
    """Totali del mese (AAAA-MM) sommando le righe giornaliere di ai_usage: nessuna tabella in più."""
    r = conn.execute(
        "SELECT COALESCE(SUM(calls),0) calls, COALESCE(SUM(searches),0) searches, COALESCE(SUM(errors),0) errors,"
        " COALESCE(SUM(rate_limited),0) rate_limited, COALESCE(SUM(tokens_in),0) tokens_in,"
        " COALESCE(SUM(tokens_out),0) tokens_out, COALESCE(SUM(keys_done),0) keys_done"
        " FROM ai_usage WHERE substr(day,1,7)=?", (month,)).fetchone()
    return dict(r)


def month_days(conn: sqlite3.Connection, month: str) -> list[dict]:
    """Una riga per ogni giorno del mese (anche quelli a zero), per il grafico giornaliero."""
    y, m = int(month[:4]), int(month[5:7])
    rows = {r["day"]: r for r in conn.execute(
        "SELECT day, calls, errors, rate_limited, tokens_in, tokens_out FROM ai_usage WHERE substr(day,1,7)=?", (month,))}
    out = []
    for d in range(1, calendar.monthrange(y, m)[1] + 1):
        day = f"{month}-{d:02d}"
        r = rows.get(day)
        out.append({"day": day, "calls": r["calls"] if r else 0, "errors": r["errors"] if r else 0,
                    "rate_limited": r["rate_limited"] if r else 0, "tokens_in": r["tokens_in"] if r else 0,
                    "tokens_out": r["tokens_out"] if r else 0})
    return out


def report(conn: sqlite3.Connection, cfg: dict, key_present: bool, month: str | None = None,
           now: datetime | None = None) -> dict:
    """Tutto ciò che mostra la pagina «Uso AI» (sito, app iOS, GET /api/v1/ai/usage)."""
    now = _utc(now)
    lim, st, u = limits(cfg), state(conn), usage(conn, now=now)
    until = suspended_until(conn, now)
    if not cfg.get("enabled", False):
        code, label = "off", "Spenta"
    elif not key_present:
        code, label = "off", "Spenta (manca la chiave)"
    elif until:
        text = block_label(conn, now)
        code = "paused" if st["suspended_kind"] == KIND_OVERLOAD else "suspended"
        label = text[0].upper() + text[1:]
    else:
        code, label = "active", "Attiva"
    cap = lim["daily_calls"]
    month = month or quota_day(now)[:7]

    def event(at, text):
        return {"at": at, "at_local": local_str(at), "text": text} if at else None

    return {
        "state": code, "state_label": label,
        "suspended_until": _iso(until) if until else None, "suspended_until_local": local_str(until),
        "suspended_reason": st["suspended_reason"] if until else None,
        "overload_pauses_today": overload_pauses(conn, now),
        "mode": {"free_only": lim["free_only"], "model": cfg.get("model"), "fallback_model": cfg.get("fallback_model") or None,
                 "grounding": lim["grounding"],
                 "min_interval_seconds": lim["min_interval"], "key_present": bool(key_present)},
        "today": {"day": u["day"], "calls": u["calls"], "cap": cap,
                  "pct": min(100, round(100 * u["calls"] / cap)) if cap else (100 if u["calls"] else 0),
                  "searches": u["searches"], "search_cap": lim["daily_searches"], "errors": u["errors"],
                  "rate_limited": u["rate_limited"], "tokens_in": u["tokens_in"], "tokens_out": u["tokens_out"],
                  "resets_at": _iso(next_reset(now)), "resets_at_local": local_str(next_reset(now))},
        "month": dict(month_totals(conn, month), month=month, days=month_days(conn, month)),
        "last_error": event(st["last_error_at"], st["last_error"]),
        "last_429": event(st["last_429_at"], st["last_429"]),
        "reminder": REMINDER,
    }
