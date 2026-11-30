"""Costruisce gli adattatori scelti in configurazione. Unico punto che conosce le piattaforme."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from budget.config import Settings
from budget.core.ports import InboxSource, Notifier

log = logging.getLogger("budget.factory")


class ChannelConfigError(ValueError):
    pass


def build_notifier(settings: Settings, channel: str) -> Notifier:
    if channel == "imessage":
        if sys.platform != "darwin":
            raise ChannelConfigError("iMessage è disponibile solo su macOS")
        from budget.adapters.notify.imessage import IMessageNotifier
        to = settings.get("BUDGET_IMESSAGE_TO")
        if not to:
            raise ChannelConfigError("BUDGET_IMESSAGE_TO non impostato in .env")
        return IMessageNotifier(to)
    if channel == "email":
        from budget.adapters.notify.email_smtp import EmailNotifier
        try:
            return EmailNotifier(
                host=settings.get("BUDGET_SMTP_HOST", "smtp.gmail.com"),
                port=int(settings.get("BUDGET_SMTP_PORT", "465")),
                user=settings.get("BUDGET_SMTP_USER", ""), password=settings.get("BUDGET_SMTP_PASSWORD", ""),
                to=settings.get("BUDGET_EMAIL_TO") or settings.get("BUDGET_SMTP_USER", ""),
            )
        except ValueError as exc:
            raise ChannelConfigError(str(exc)) from exc
    if channel == "ntfy":
        from budget.adapters.notify.ntfy import NtfyNotifier
        try:
            return NtfyNotifier(settings.get("BUDGET_NTFY_TOPIC", ""), settings.get("BUDGET_NTFY_SERVER", "https://ntfy.sh"),
                                settings.get("BUDGET_NTFY_TOKEN"))
        except ValueError as exc:
            raise ChannelConfigError(str(exc)) from exc
    if channel == "console":
        from budget.adapters.notify.console import ConsoleNotifier
        return ConsoleNotifier(sink=lambda s: log.info("%s", s))
    raise ChannelConfigError(f"canale di notifica sconosciuto o non ancora disponibile: {channel}")


def build_notifiers(settings: Settings, purpose: str = "alerts") -> list[Notifier]:
    """Canali per 'alerts' o 'summaries'. I canali mal configurati vengono saltati con un avviso."""
    channels = settings.section("notify").get(purpose, ["imessage"] if purpose == "alerts" else ["email"])
    out = []
    for ch in channels:
        try:
            out.append(build_notifier(settings, ch))
        except ChannelConfigError as exc:
            log.warning("canale %s non disponibile: %s", ch, exc)
    if not out:
        out.append(build_notifier(settings, "console"))
    return out


def cash_inbox_dir(settings: Settings) -> Path:
    from budget.adapters.inbox.folder import default_icloud_inbox
    custom = settings.get("BUDGET_CASH_INBOX_DIR")
    return Path(custom).expanduser() if custom else default_icloud_inbox()


def build_inbox(settings: Settings) -> InboxSource | None:
    kind = settings.section("cash").get("inbox", "icloud_folder")
    if kind in ("icloud_folder", "folder"):
        from budget.adapters.inbox.folder import FolderInbox, ICloudFolderInbox
        cls = ICloudFolderInbox if kind == "icloud_folder" else FolderInbox
        return cls(cash_inbox_dir(settings))
    if kind in ("http", "none"):
        return None  # l'endpoint HTTPS riceve le voci direttamente (fase 6)
    raise ChannelConfigError(f"inbox sconosciuta: {kind}")


def build_scheduler(settings: Settings):
    if sys.platform == "darwin":
        from budget.adapters.scheduler.launchd import LaunchdScheduler
        return LaunchdScheduler(
            python=Path(sys.executable), config_dir=settings.config_dir, logs_dir=settings.logs_dir,
            interval_minutes=int(settings.section("jobs").get("interval_minutes", 5)),
        )
    raise ChannelConfigError("su Linux usa i file systemd (fase 6)")


def bank_configured(settings: Settings) -> bool:
    return bool(settings.get("BUDGET_EB_APP_ID") and settings.get("BUDGET_EB_KEY_FILE"))


def build_bank_client(settings: Settings, conn=None, source: str = "auto", psu: dict | None = None):
    """Con conn: ogni lettura di movimenti/saldi viene registrata (contatore della quota della banca).
    psu: intestazioni dell'utente presente (IP e browser) per le sincronizzazioni chieste a mano:
    PSD2 limita a 4 al giorno solo gli accessi fatti senza l'utente."""
    from budget.adapters.bank.enablebanking import EnableBankingClient
    if not bank_configured(settings):
        raise ChannelConfigError("Enable Banking non configurato (BUDGET_EB_APP_ID / BUDGET_EB_KEY_FILE)")
    key = Path(settings.get("BUDGET_EB_KEY_FILE")).expanduser()
    if not key.is_absolute():
        key = settings.config_dir / key
    client = EnableBankingClient(settings.get("BUDGET_EB_APP_ID"), key, psu_headers=psu)
    if conn is not None:
        from budget.core.banking.quota import RecordingClient
        return RecordingClient(client, conn, source)
    return client


def build_session_store(settings: Settings):
    from budget.adapters.bank.session_store import FileSessionStore
    return FileSessionStore(settings.secrets_dir / "enablebanking_sessions.json")
