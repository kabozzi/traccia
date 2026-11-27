"""Email a te stesso via SMTP (Gmail con password per le app). Portabile su Linux."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from budget.core.ports import Message


class EmailNotifier:
    name = "email"
    sensitive_ok = True

    def __init__(self, host: str, port: int, user: str, password: str, to: str,
                 smtp_factory=None, timeout: int = 30) -> None:
        missing = [k for k, v in {"BUDGET_SMTP_USER": user, "BUDGET_SMTP_PASSWORD": password,
                                  "BUDGET_EMAIL_TO": to}.items() if not v]
        if missing:
            raise ValueError(f"configurazione email incompleta: {', '.join(missing)}")
        self.host, self.port, self.user, self._password, self.to = host, port, user, password, to
        self._factory = smtp_factory
        self.timeout = timeout

    def build(self, msg: Message, html: str | None = None) -> EmailMessage:
        em = EmailMessage()
        em["Subject"] = f"[Budget] {msg.title}"
        em["From"] = self.user
        em["To"] = self.to
        em["Date"] = formatdate(localtime=True)
        em["Message-ID"] = make_msgid(domain="budget.local")
        body = msg.body + (f"\n\n{msg.link}" if msg.link else "")
        em.set_content(body)
        if html:
            em.add_alternative(html, subtype="html")
        return em

    def send(self, msg: Message, html: str | None = None) -> None:
        em = self.build(msg, html)
        if self._factory:
            smtp = self._factory(self.host, self.port)
        elif self.port == 465:
            smtp = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
        else:
            smtp = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            smtp.starttls(context=ssl.create_default_context())
        try:
            smtp.login(self.user, self._password)
            smtp.send_message(em)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
