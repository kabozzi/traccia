"""Rotte di accesso e sicurezza: login in due passaggi (password + 2FA TOTP obbligatoria), configurazione
della 2FA, codici di recupero, cambio password, sessioni attive, registro accessi, blocco geografico."""
from __future__ import annotations

import logging
from types import SimpleNamespace

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from budget.core.db.connection import connect, transaction
from budget.core.ports import Message
from budget.core.security import auth, totp

log = logging.getLogger("budget.web.auth")
EU = ("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE").split()


def qr_data_uri(text: str) -> str:
    import segno

    # svg_data_uri include xmlns: un SVG «inline» senza xmlns non viene mostrato come immagine
    return segno.make(text, error="m").svg_data_uri(scale=5, dark="#0b0b0b", light="#ffffff", border=2)


def allowed_countries(spec: str) -> set[str]:
    out: set[str] = set()
    for tok in (spec or "").replace(";", ",").replace(" ", ",").split(","):
        tok = tok.strip().upper()
        if tok == "EU":
            out.update(EU)
        elif len(tok) == 2 and tok.isalpha():
            out.add(tok)
    return out


def register(app: FastAPI, c: SimpleNamespace) -> None:
    """c: settings, render, flash, csrf_token, check_csrf, client_ip, country_of, user, notifiers."""
    s = c.settings
    secret = s.session_secret

    def db():
        return connect(s.db_path)

    def ua(request: Request) -> str:
        return request.headers.get("user-agent", "")[:300]

    def notify_event(title: str, body: str, minimal: str, key: str | None) -> None:
        try:
            from budget.core.notify import notify
            notify(None, c.notifiers(), Message(kind="security", title=title, body=body, minimal=minimal,
                                                link=(s.get("BUDGET_PUBLIC_URL") or "") + "/sicurezza", dedup_key=key))
        except Exception:
            log.exception("avviso di sicurezza non inviato")

    def throttled_page(request: Request, t: auth.Throttle, template: str = "login.html") -> HTMLResponse:
        msg = (f"Troppi tentativi: accesso bloccato per {max(1, t.wait_seconds // 60)} minuti." if t.locked
               else f"Attendi {t.wait_seconds} secondi prima di riprovare.")
        return c.render(request, template, error=msg)

    def after_failure(conn, request: Request, stage: str, reason: str) -> None:
        ip = c.client_ip(request)
        auth.record_attempt(conn, ip, stage, False, reason, c.country_of(ip), ua(request))
        t = auth.throttle(conn, ip)
        if t.locked:
            notify_event("Budget: accesso bloccato",
                         f"{t.failures} tentativi sbagliati di fila ({stage}) da {auth.approx_ip(ip)} "
                         f"({c.country_of(ip) or '?'}). Accesso sospeso per {auth.LOCK_MINUTES} minuti.",
                         "Budget: tentativi di accesso falliti ripetuti, accesso sospeso.",
                         f"lock:{ip}:{__import__('datetime').datetime.now():%Y%m%d%H}")

    # ------------------------------------------------------------------ passo 1: password
    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        return c.render(request, "login.html")

    @app.post("/login")
    def login(request: Request, password: str = Form(...), csrf: str = Form(...)):
        c.verify_form_csrf(request, csrf)
        ip = c.client_ip(request)
        conn = db()
        try:
            with transaction(conn):
                t = auth.throttle(conn, ip)
                if not t.allowed:
                    return throttled_page(request, t)
                if not auth.verify_password(conn, password, s.web_password_hash):
                    after_failure(conn, request, "password", "password errata")
                    return c.render(request, "login.html", error="Password errata.")
                auth.record_attempt(conn, ip, "password", True, "", c.country_of(ip), ua(request))
                stage = "password_ok" if auth.totp_enabled(conn) else "enrolling"
                token = auth.create_session(conn, stage, ip, ua(request), c.country_of(ip))
                if stage == "enrolling":
                    auth.set_session_stage(conn, token, "enrolling")
        finally:
            conn.close()
        nxt, csrf_keep = request.session.get("next"), request.session.get("csrf")
        request.session.clear()                       # nessun dato della sessione precedente sopravvive...
        request.session["sid"] = token
        request.session["csrf"] = csrf_keep           # ...tranne il codice CSRF della pagina appena mostrata
        if nxt:
            request.session["next"] = nxt
        return RedirectResponse("/login/2fa" if stage == "password_ok" else "/login/configura-2fa", status_code=303)

    def pending(request: Request, stage: str):
        conn = db()
        try:
            sess = auth.get_session(conn, request.session.get("sid"))
        finally:
            conn.close()
        return sess if sess and sess.stage == stage else None

    # ------------------------------------------------------------------ passo 2: codice 2FA o di recupero
    @app.get("/login/2fa", response_class=HTMLResponse)
    def twofa_form(request: Request):
        if not pending(request, "password_ok"):
            return RedirectResponse("/login", status_code=303)
        return c.render(request, "login_2fa.html")

    @app.post("/login/2fa")
    def twofa(request: Request, code: str = Form(""), recovery: str = Form(""), remember: str = Form(""),
              csrf: str = Form(...)):
        c.verify_form_csrf(request, csrf)
        if not pending(request, "password_ok"):
            return RedirectResponse("/login", status_code=303)
        ip = c.client_ip(request)
        token = request.session.get("sid")
        conn = db()
        try:
            with transaction(conn):
                t = auth.throttle(conn, ip)
                if not t.allowed:
                    return throttled_page(request, t, "login_2fa.html")
                if recovery.strip():
                    ok, stage = auth.use_recovery_code(conn, recovery), "recovery"
                else:
                    ok, stage = auth.verify_totp(conn, secret, code), "totp"
                if not ok:
                    after_failure(conn, request, stage, "codice errato")
                    return c.render(request, "login_2fa.html", error="Codice non valido.")
                auth.record_attempt(conn, ip, stage, True, "", c.country_of(ip), ua(request))
                auth.activate_session(conn, token, bool(remember))
                left = auth.recovery_codes_left(conn)
                weak = auth.password_is_weak(conn)
        finally:
            conn.close()
        notify_event("Budget: nuovo accesso",
                     f"Accesso riuscito da {auth.describe_device(ua(request))}, IP {auth.approx_ip(ip)} "
                     f"({c.country_of(ip) or '?'}){', con codice di recupero' if stage == 'recovery' else ''}"
                     f"{', resta collegato 30 giorni' if remember else ''}. Se non eri tu, chiudi tutte le sessioni e cambia password.",
                     "Budget: nuovo accesso alla dashboard.", None)
        if stage == "recovery":
            c.flash(request, f"Hai usato un codice di recupero: ne restano {left}. Se hai perso il telefono, "
                             "riconfigura la 2FA da Sicurezza.", "err")
        if weak:
            return RedirectResponse("/sicurezza?forza=password", status_code=303)
        nxt = request.session.pop("next", None)
        return RedirectResponse(nxt if nxt in ("/banca", "/banca/rinnova") else "/", status_code=303)

    # ------------------------------------------------------------------ configurazione 2FA (primo accesso o rifacimento)
    @app.get("/login/configura-2fa", response_class=HTMLResponse)
    def enroll_form(request: Request):
        if not pending(request, "enrolling"):
            return RedirectResponse("/login", status_code=303)
        conn = db()
        try:
            with transaction(conn):
                sec = auth.pending_secret(conn, secret) or auth.start_enrollment(conn, secret)
        finally:
            conn.close()
        uri = totp.provisioning_uri(sec)
        return c.render(request, "enroll_2fa.html", qr=qr_data_uri(uri), otpauth=uri, secret_plain=sec,
                        secret_groups=" ".join(sec[i:i + 4] for i in range(0, len(sec), 4)))

    @app.post("/login/configura-2fa")
    def enroll(request: Request, code: str = Form(...), csrf: str = Form(...)):
        c.verify_form_csrf(request, csrf)
        if not pending(request, "enrolling"):
            return RedirectResponse("/login", status_code=303)
        ip = c.client_ip(request)
        conn = db()
        try:
            with transaction(conn):
                t = auth.throttle(conn, ip)
                if not t.allowed:
                    return throttled_page(request, t)
                try:
                    codes = auth.confirm_enrollment(conn, secret, code)
                except auth.AuthError as exc:
                    after_failure(conn, request, "totp", "configurazione 2FA")
                    return RedirectResponse("/login/configura-2fa?errore=" + ("1" if "codice" in str(exc) else "2"),
                                            status_code=303)
                auth.record_attempt(conn, ip, "totp", True, "2FA configurata", c.country_of(ip), ua(request))
                auth.activate_session(conn, request.session.get("sid"), False)
                auth.revoke_all(conn, except_id=auth.get_session(conn, request.session.get("sid")).id)
        finally:
            conn.close()
        request.session["show_codes"] = codes
        notify_event("Budget: 2FA configurata", "È stata configurata l'autenticazione a due fattori. "
                     "Le altre sessioni sono state chiuse.", "Budget: 2FA configurata.", None)
        return RedirectResponse("/sicurezza/codici", status_code=303)

    @app.get("/sicurezza/codici", response_class=HTMLResponse, dependencies=[Depends(c.user)])
    def show_codes(request: Request):
        codes = request.session.pop("show_codes", None)
        if not codes:
            return RedirectResponse("/sicurezza", status_code=303)
        return c.render(request, "recovery_codes.html", codes=codes)

    # ------------------------------------------------------------------ logout
    @app.post("/logout", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def logout(request: Request):
        conn = db()
        try:
            with transaction(conn):
                auth.revoke_token(conn, request.session.get("sid"))
        finally:
            conn.close()
        request.session.clear()
        resp = RedirectResponse("/login", status_code=303)
        resp.headers["Clear-Site-Data"] = '"cache"'   # via le pagine precaricate dalla memoria del browser
        return resp

    # ------------------------------------------------------------------ pagina Sicurezza
    @app.get("/sicurezza", response_class=HTMLResponse, dependencies=[Depends(c.user)])
    def security_page(request: Request, forza: str | None = None, accessi: int = 100):
        conn = db()
        try:
            sessions = auth.active_sessions(conn)
            attempts = auth.attempts_log(conn, max(20, min(1000, accessi)))
            info = dict(left=auth.recovery_codes_left(conn), weak=auth.password_is_weak(conn),
                        changed=auth.get_state(conn, "password_changed_at"),
                        totp_since=auth.get_state(conn, "totp_confirmed_at"),
                        geo_on=c.geo_enabled(conn), geo_spec=c.geo_spec(conn))
        finally:
            conn.close()
        current = request.state.auth_session_id
        for x in sessions:
            x["device"] = auth.describe_device(x["user_agent"])
            x["ip_approx"] = auth.approx_ip(x["ip"])
            x["current"] = x["id"] == current
        for a in attempts:
            a["device"] = auth.describe_device(a["user_agent"])
            a["ip_approx"] = auth.approx_ip(a["ip"])
        return c.render(request, "security.html", sessions=sessions, attempts=attempts, forza=forza,
                        my_country=c.country_of(c.client_ip(request)), geo_ready=c.geo_ready(),
                        min_len=auth.MIN_PASSWORD_LEN, **info)

    # ------------------------------------------------------------------ accessi in sola lettura (chiavi dell'API /api/ro/v1)
    def _ro_page(request: Request, new_token: str | None = None, new_name: str | None = None) -> HTMLResponse:
        from datetime import datetime, timezone
        from budget.core import readonly_keys as rk

        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None
        conn = db()
        try:
            ks, logrows = rk.list_keys(conn), rk.access_log(conn, 200)
            geo_on, geo_spec = c.geo_enabled(conn), c.geo_spec(conn)
        finally:
            conn.close()
        for k in ks:
            for f in ("created_at", "expires_at", "revoked_at", "last_used_at"):
                k[f] = iso(k[f])
        for r in logrows:
            r["at"], r["ip_approx"] = iso(r["at"]), auth.approx_ip(r["ip"])
        return c.render(request, "ro_keys.html", keys=ks, log=logrows, new_token=new_token, new_name=new_name,
                        durations=rk.DURATIONS, per_minute=rk.PER_MINUTE, per_day=rk.PER_DAY, geo_on=geo_on, geo_spec=geo_spec,
                        base_url=(s.get("BUDGET_PUBLIC_URL") or "") + "/api/ro/v1")

    @app.get("/sicurezza/accessi", response_class=HTMLResponse, dependencies=[Depends(c.user)])
    def ro_keys_page(request: Request):
        return _ro_page(request)

    @app.post("/sicurezza/accessi/crea", response_class=HTMLResponse, dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def ro_key_create(request: Request, name: str = Form(""), level: str = Form("statistiche"), days: str = Form("90")):
        """Crea una chiave (serve la sessione con password e 2FA). La chiave compare SOLO in questa risposta:
        non passa dal cookie di sessione e sul server resta solo la sua impronta."""
        from budget.core import readonly_keys as rk

        conn = db()
        try:
            with transaction(conn):
                _, token = rk.create_key(conn, name, level, int(days) if days.isdigit() else 0)
        except rk.KeyError_ as exc:
            c.flash(request, str(exc), "err")
            return RedirectResponse("/sicurezza/accessi", status_code=303)
        finally:
            conn.close()
        shown = " ".join(name.split())[:60]
        notify_event("Traccia: nuova chiave in sola lettura",
                     f"È stata creata la chiave «{shown}» (livello {level}, scade tra {days} giorni) per l'API in sola "
                     "lettura. Se non sei stato tu, revocala dalla pagina Sicurezza e cambia password.",
                     "Traccia: creata una nuova chiave in sola lettura.", None)
        return _ro_page(request, new_token=token, new_name=shown)

    @app.post("/sicurezza/accessi/revoca", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def ro_key_revoke(request: Request, key_id: str = Form("")):
        from budget.core import readonly_keys as rk

        conn = db()
        try:
            with transaction(conn):
                ok = key_id.isdigit() and rk.revoke_key(conn, int(key_id))
        finally:
            conn.close()
        c.flash(request, "Chiave revocata: da adesso non funziona più." if ok else "Chiave non trovata o già revocata.",
                "ok" if ok else "err")
        return RedirectResponse("/sicurezza/accessi", status_code=303)

    @app.post("/sicurezza/accessi/estero", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def ro_key_abroad(request: Request, key_id: str = Form(""), allow: str = Form("")):
        """Interruttore «consenti dall'estero»: solo le chiavi che lo hanno acceso passano il blocco geografico."""
        from budget.core import readonly_keys as rk

        on = allow == "1"
        conn = db()
        try:
            with transaction(conn):
                ok = key_id.isdigit() and rk.set_abroad(conn, int(key_id), on)
        finally:
            conn.close()
        c.flash(request, ("Questa chiave ora funziona anche dall'estero (solo per l'API in sola lettura)." if on
                          else "Questa chiave ora funziona solo dai Paesi ammessi dal blocco geografico.") if ok
                else "Chiave non trovata o revocata.", "ok" if ok else "err")
        return RedirectResponse("/sicurezza/accessi", status_code=303)

    @app.post("/sicurezza/accessi/rinnova", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def ro_key_renew(request: Request, key_id: str = Form(""), days: str = Form("90")):
        from budget.core import readonly_keys as rk

        conn = db()
        try:
            with transaction(conn):
                ok = key_id.isdigit() and rk.renew_key(conn, int(key_id), int(days) if days.isdigit() else 0)
        except rk.KeyError_ as exc:
            c.flash(request, str(exc), "err")
            return RedirectResponse("/sicurezza/accessi", status_code=303)
        finally:
            conn.close()
        c.flash(request, f"Chiave rinnovata: scade tra {days} giorni." if ok else "Una chiave revocata non si può rinnovare: creane una nuova.",
                "ok" if ok else "err")
        return RedirectResponse("/sicurezza/accessi", status_code=303)

    def require_code(conn, request: Request, code: str) -> bool:
        ok = auth.verify_totp(conn, secret, code)
        if not ok:
            after_failure(conn, request, "totp", "conferma operazione")
        return ok

    @app.post("/sicurezza/password", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def change_password(request: Request, current: str = Form(...), new: str = Form(...), new2: str = Form(...),
                        code: str = Form(...)):
        conn = db()
        try:
            with transaction(conn):
                if not auth.throttle(conn, c.client_ip(request)).allowed:
                    c.flash(request, "Troppi tentativi, riprova più tardi.", "err")
                elif not auth.verify_password(conn, current, s.web_password_hash):
                    after_failure(conn, request, "password", "cambio password")
                    c.flash(request, "Password attuale errata.", "err")
                elif not require_code(conn, request, code):
                    c.flash(request, "Codice 2FA non valido.", "err")
                elif new != new2:
                    c.flash(request, "Le due nuove password non coincidono.", "err")
                else:
                    try:
                        auth.set_password(conn, new)
                        n = auth.revoke_all(conn, except_id=request.state.auth_session_id)
                        c.flash(request, f"Password cambiata. Chiuse le altre {n} sessioni.")
                        notify_event("Budget: password cambiata", "La password della dashboard è stata cambiata.",
                                     "Budget: password cambiata.", None)
                    except auth.AuthError as exc:
                        c.flash(request, str(exc).capitalize() + ".", "err")
        finally:
            conn.close()
        return RedirectResponse("/sicurezza", status_code=303)

    @app.post("/sicurezza/sessioni", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def close_sessions(request: Request, action: str = Form(...), session_id: int = Form(0)):
        conn = db()
        try:
            with transaction(conn):
                if action == "all":
                    n = auth.revoke_all(conn)
                    request.session.clear()
                    c.flash(request, f"Chiuse tutte le sessioni ({n}), anche questa.")
                    return RedirectResponse("/login", status_code=303)
                if action == "others":
                    n = auth.revoke_all(conn, except_id=request.state.auth_session_id)
                    c.flash(request, f"Chiuse {n} altre sessioni.")
                elif action == "one" and session_id:
                    auth.revoke_session(conn, session_id)
                    if session_id == request.state.auth_session_id:
                        request.session.clear()
                        return RedirectResponse("/login", status_code=303)
                    c.flash(request, "Sessione chiusa.")
        finally:
            conn.close()
        return RedirectResponse("/sicurezza", status_code=303)

    @app.post("/sicurezza/codici", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def regenerate_codes(request: Request, code: str = Form(...)):
        conn = db()
        try:
            with transaction(conn):
                if not require_code(conn, request, code):
                    c.flash(request, "Codice 2FA non valido.", "err")
                    return RedirectResponse("/sicurezza", status_code=303)
                codes = auth.new_recovery_codes(conn)
        finally:
            conn.close()
        request.session["show_codes"] = codes
        return RedirectResponse("/sicurezza/codici", status_code=303)

    @app.post("/sicurezza/2fa", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def redo_2fa(request: Request, code: str = Form(""), recovery: str = Form("")):
        """Riconfigura la 2FA (es. telefono nuovo): serve un codice attuale o un codice di recupero."""
        conn = db()
        try:
            with transaction(conn):
                ok = auth.use_recovery_code(conn, recovery) if recovery.strip() else require_code(conn, request, code)
                if not ok:
                    c.flash(request, "Codice non valido.", "err")
                    return RedirectResponse("/sicurezza", status_code=303)
                auth.start_enrollment(conn, secret)
                auth.set_session_stage(conn, request.session.get("sid"), "enrolling")
        finally:
            conn.close()
        return RedirectResponse("/login/configura-2fa", status_code=303)

    @app.post("/sicurezza/geo", dependencies=[Depends(c.user), Depends(c.check_csrf)])
    def geo_settings(request: Request, enabled: str = Form(""), countries: str = Form("IT")):
        conn = db()
        try:
            with transaction(conn):
                allowed = allowed_countries(countries)
                mine = c.country_of(c.client_ip(request))
                if enabled and not c.geo_ready():
                    c.flash(request, "Database geografico non ancora scaricato: riprova tra qualche minuto.", "err")
                elif enabled and mine and mine != "LAN" and mine not in allowed:
                    c.flash(request, f"Non attivato: ti escluderesti (ora risulti in {mine}).", "err")
                else:
                    auth.set_state(conn, "geo_enabled", "1" if enabled else "0")
                    auth.set_state(conn, "geo_countries", ",".join(sorted(allowed)) or "IT")
                    c.flash(request, ("Blocco geografico attivo: " + ", ".join(sorted(allowed))) if enabled
                            else "Blocco geografico disattivato.")
        finally:
            conn.close()
        return RedirectResponse("/sicurezza", status_code=303)
