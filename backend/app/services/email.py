import smtplib
import ssl
import logging
from collections.abc import Mapping
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class EmailNotConfigured(Exception):
    pass


def email_is_configured() -> bool:
    settings = get_settings()
    return bool(settings.smtp_host and settings.smtp_from_email)


def send_email(
    to_address: str,
    subject: str,
    body: str,
    *,
    html_body: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> None:
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from_email:
        raise EmailNotConfigured("SMTP_HOST and SMTP_FROM_EMAIL are required to send email")
    message = EmailMessage()
    message["From"] = settings.smtp_from_email
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)
    if html_body is not None:
        message.add_alternative(html_body, subtype="html")
    for name, value in (headers or {}).items():
        message[name] = value
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context, timeout=15) as server:
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password.get_secret_value() if settings.smtp_password else "")
            server.send_message(message)
            logger.info("Email accepted by SMTP host %s; final delivery is not confirmed", settings.smtp_host)
        return
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.ehlo()
        if settings.smtp_starttls:
            server.starttls(context=context)
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password.get_secret_value() if settings.smtp_password else "")
        server.send_message(message)
        logger.info("Email accepted by SMTP host %s; final delivery is not confirmed", settings.smtp_host)
