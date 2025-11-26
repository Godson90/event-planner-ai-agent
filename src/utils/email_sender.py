"""Email sending utility for signup and password reset notifications.

This module provides a small helper around smtplib and EmailMessage using
configuration from environment variables. It is intentionally minimal and
synchronous, but can be wrapped in background threads by callers if needed.
"""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Optional

from src.utils.logger import LOGGER


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def send_email(
    to_address: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> bool:
    """Send an email using SMTP configuration from environment variables.

    Returns True on apparent success, False if sending fails. Errors are logged
    but not raised so that critical flows (like signup) are not blocked by
    transient email issues.
    """
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    use_tls = _bool_env("SMTP_USE_TLS", True)
    use_ssl = _bool_env("SMTP_USE_SSL", False)
    from_address = os.getenv("EMAIL_FROM", smtp_username or "no-reply@example.com")

    if not smtp_host:
        LOGGER.warning("SMTP_HOST not configured; skipping email send to %s", to_address)
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_address
    msg["To"] = to_address
    msg.set_content(text_body)

    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        # Use a 10-second timeout for SMTP connections to prevent indefinite blocking
        smtp_timeout = int(os.getenv("SMTP_TIMEOUT", "10"))
        
        if use_ssl:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=smtp_timeout) as server:
                if smtp_username and smtp_password:
                    server.login(smtp_username, smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=smtp_timeout) as server:
                server.ehlo()
                if use_tls:
                    server.starttls()
                    server.ehlo()
                if smtp_username and smtp_password:
                    server.login(smtp_username, smtp_password)
                server.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("Failed to send email to %s: %s", to_address, exc, exc_info=True)
        return False

    LOGGER.info("Email successfully sent to %s with subject '%s'", to_address, subject)
    return True
