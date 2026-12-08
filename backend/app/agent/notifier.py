"""Email notification via SMTP (optional; configured only through environment variables)."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

from app.core.config import get_settings
from app.core.logging import log_event

log = logging.getLogger("dbguard.notifier")


def email_configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and s.alert_email)


def _send(msg: EmailMessage) -> str:
    s = get_settings()
    try:
        if s.smtp_port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=10,
                                                    context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10)
            if s.smtp_use_tls:
                server.starttls(context=ssl.create_default_context())
        with server:
            if s.smtp_user:
                server.login(s.smtp_user, s.smtp_password)
            server.send_message(msg)
        log_event(log, "email sent", subject=msg["Subject"], to=s.alert_email)
        return "sent"
    except Exception as exc:  # noqa: BLE001
        log_event(log, "email failed", logging.WARNING, error=str(exc)[:200])
        return f"failed: {type(exc).__name__}: {str(exc)[:120]}"


def send_text_email(subject: str, body: str) -> str:
    """Send a plain-text (Markdown) e-mail, e.g. an incident summary. Never raises."""
    s = get_settings()
    if not email_configured():
        return "not_configured"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s.smtp_from
    msg["To"] = s.alert_email
    msg.set_content(body)
    return _send(msg)


def send_alert_email(alert: dict[str, Any]) -> str:
    """Send an alert e-mail. Returns a status string; never raises."""
    s = get_settings()
    if not email_configured():
        return "not_configured"
    msg = EmailMessage()
    msg["Subject"] = f"[DBGuard][{alert['severity']}] {alert['title']}"
    msg["From"] = s.smtp_from
    msg["To"] = s.alert_email
    msg.set_content(
        f"DBGuard alert #{alert.get('id', '?')}\n\n"
        f"Severity:   {alert['severity']}\n"
        f"Database:   {alert['database_name']}\n"
        f"Metric:     {alert['metric_name']}\n"
        f"Observed:   {alert.get('observed_value')} {alert.get('unit', '')}\n"
        f"Threshold:  {alert.get('threshold')} {alert.get('unit', '')}\n"
        f"Query ID:   {alert.get('query_id') or '-'}\n\n"
        f"{alert['description']}\n\n"
        f"Recommended action:\n{alert['recommended_action']}\n"
    )
    return _send(msg)
