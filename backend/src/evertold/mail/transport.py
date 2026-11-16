"""How a message leaves the building: a real relay, a file on disk, or nowhere at all.

Named `evertold.mail` rather than `evertold.email` on purpose — the latter sits one attribute
lookup away from the stdlib `email` package that `EmailMessage` comes from, and confusing the
two is a debugging session nobody needs.
"""

import json
import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from typing import Protocol

from evertold.config import Settings, get_settings
from evertold.models.base import new_id, utcnow

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutgoingMessage:
    to: str
    subject: str
    text: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)


class TransportError(Exception):
    """The relay would not take it *this time*.

    The worker treats it as retryable; anything else propagates and is treated the same way
    but logged as unexpected.
    """


class Transport(Protocol):
    def send(self, message: OutgoingMessage) -> None: ...


def _build_mime(message: OutgoingMessage, *, from_addr: str, from_name: str) -> EmailMessage:
    msg = EmailMessage()
    msg.set_content(message.text)
    msg.add_alternative(message.html, subtype="html")
    msg["Subject"] = message.subject
    msg["From"] = formataddr((from_name, from_addr))
    msg["To"] = message.to
    for key, value in message.headers.items():
        msg[key] = value
    return msg


class SmtpTransport:
    """Sends through a real relay over verified TLS.

    The relay must present a certificate valid for `EVERTOLD_SMTP_HOST`. A failed verification
    (`ssl.SSLCertVerificationError`) is an `OSError` subclass, so it is already wrapped as
    `TransportError` below: retried, then dead-lettered.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send(self, message: OutgoingMessage) -> None:
        settings = self._settings
        msg = _build_mime(message, from_addr=settings.mail_from, from_name=settings.mail_from_name)
        # Verifies the relay's certificate chain and hostname against the system CA store.
        context = ssl.create_default_context()
        try:
            if settings.smtp_use_ssl:
                connection = smtplib.SMTP_SSL(
                    settings.smtp_host,
                    settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds,
                    context=context,
                )
            else:
                connection = smtplib.SMTP(
                    settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds
                )
            with connection as client:
                if settings.smtp_use_tls:
                    client.starttls(context=context)
                if settings.smtp_username:
                    client.login(settings.smtp_username, settings.smtp_password or "")
                client.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            # A DNS failure or a refused connection is an OSError, not an SMTPException, and
            # letting it through unwrapped would make the worker's retry path depend on which
            # failure happened.
            raise TransportError(str(exc)) from exc


class FileMailboxTransport:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def send(self, message: OutgoingMessage) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        written_at = utcnow()
        path = self._directory / f"{written_at:%Y%m%dT%H%M%S%f}-{new_id()[:8]}.json"
        path.write_text(
            json.dumps(
                {
                    "to": message.to,
                    "subject": message.subject,
                    "text": message.text,
                    "html": message.html,
                    "headers": message.headers,
                    "written_at": written_at.isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        logger.info("Dev mailbox wrote %s", path)


def get_transport(settings: Settings | None = None) -> Transport | None:
    settings = settings or get_settings()
    if not settings.mail_enabled:
        return None
    if settings.dev_mailbox:
        return FileMailboxTransport(settings.dev_mailbox_dir)
    if settings.smtp_host:
        return SmtpTransport(settings)
    logger.info("No mail transport configured; email is off")
    return None
