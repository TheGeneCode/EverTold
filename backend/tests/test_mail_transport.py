"""`mail/transport.py`: `get_transport` selection, `FileMailboxTransport`, and `SmtpTransport`.

None of this module had direct coverage yet — `test_mail_queue.py`/`test_mail_worker.py`
only exercise `FileMailboxTransport` indirectly via the `mailbox` fixture, and `SmtpTransport`
had zero tests (flagged as the highest untested risk in the phase-1 handoff: the
`smtplib.SMTPException`/`OSError` -> `TransportError` wrapping was "unverified beyond reading
the code"). This file closes both gaps with mocked `smtplib`, no real network.
"""

import json
import ssl
from pathlib import Path
from typing import Any

import pytest

from evertold.config import Settings
from evertold.mail import transport as transport_module
from evertold.mail.transport import (
    FileMailboxTransport,
    OutgoingMessage,
    SmtpTransport,
    TransportError,
    get_transport,
)

_MESSAGE = OutgoingMessage(to="person@example.com", subject="Hi", text="hello", html="<p>hello</p>")


# --- get_transport: which backend wins ---------------------------------------------


def test_get_transport_is_none_when_mail_disabled() -> None:
    settings = Settings(mail_enabled=False, dev_mailbox=True, smtp_host="smtp.example.com")

    assert get_transport(settings) is None


def test_get_transport_is_none_when_nothing_is_configured() -> None:
    settings = Settings(mail_enabled=True, dev_mailbox=False, smtp_host=None)

    assert get_transport(settings) is None


def test_get_transport_prefers_dev_mailbox_over_smtp(tmp_path: Path) -> None:
    """Both a dev mailbox and a real relay configured at once (e.g. a half-finished env
    file) must not silently start sending real email — the dev mailbox wins."""
    settings = Settings(
        mail_enabled=True,
        dev_mailbox=True,
        smtp_host="smtp.example.com",
        data_dir=tmp_path,
    )

    result = get_transport(settings)

    assert isinstance(result, FileMailboxTransport)


def test_get_transport_returns_smtp_when_host_configured() -> None:
    settings = Settings(mail_enabled=True, dev_mailbox=False, smtp_host="smtp.example.com")

    result = get_transport(settings)

    assert isinstance(result, SmtpTransport)


# --- FileMailboxTransport ------------------------------------------------------------


def test_file_mailbox_creates_missing_directory(tmp_path: Path) -> None:
    directory = tmp_path / "does" / "not" / "exist" / "yet"
    assert not directory.exists()

    FileMailboxTransport(directory).send(_MESSAGE)

    assert directory.is_dir()
    assert len(list(directory.glob("*.json"))) == 1


def test_file_mailbox_writes_every_field(tmp_path: Path) -> None:
    message = OutgoingMessage(
        to="a@example.com",
        subject="Subject",
        text="text body",
        html="<p>html body</p>",
        headers={"X-Custom": "1"},
    )

    FileMailboxTransport(tmp_path).send(message)

    written = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert written["to"] == "a@example.com"
    assert written["subject"] == "Subject"
    assert written["text"] == "text body"
    assert written["html"] == "<p>html body</p>"
    assert written["headers"] == {"X-Custom": "1"}
    assert "written_at" in written


def test_file_mailbox_rapid_sends_do_not_collide(tmp_path: Path) -> None:
    """Filenames are `{timestamp}-{id[:8]}.json`; two sends inside the same microsecond
    (plausible under a fast batch send) must still land as two distinct files rather than
    the second silently overwriting the first."""
    sender = FileMailboxTransport(tmp_path)

    for _ in range(10):
        sender.send(_MESSAGE)

    assert len(list(tmp_path.glob("*.json"))) == 10


# --- SmtpTransport ---------------------------------------------------------------------


class _FakeSmtpClient:
    """Stands in for `smtplib.SMTP`/`SMTP_SSL`: itself a context manager, records calls."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: int,
        *,
        calls: list[tuple[Any, ...]],
        raise_on_send: Exception | None = None,
        context: ssl.SSLContext | None = None,
    ) -> None:
        calls.append(("connect", host, port, timeout))
        self.connect_context = context
        self._calls = calls
        self._raise_on_send = raise_on_send

    def __enter__(self) -> "_FakeSmtpClient":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def starttls(self, context: ssl.SSLContext | None = None) -> None:
        self._calls.append(("starttls", context))

    def login(self, username: str, password: str) -> None:
        self._calls.append(("login", username, password))

    def send_message(self, msg: object) -> None:
        if self._raise_on_send is not None:
            raise self._raise_on_send
        self._calls.append(("send_message", msg))


def _settings(**overrides: Any) -> Settings:
    return Settings(
        mail_enabled=True,
        smtp_host="smtp.example.com",
        smtp_port=587,
        mail_from="from@example.com",
        mail_from_name="Evertold",
        **overrides,
    )


def test_smtp_transport_sends_over_plain_smtp_with_starttls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP",
        lambda host, port, timeout: _FakeSmtpClient(host, port, timeout, calls=calls),
    )
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP_SSL",
        lambda *a, **k: pytest.fail("SMTP_SSL must not be used when smtp_use_ssl is False"),
    )
    settings = _settings(smtp_use_tls=True, smtp_use_ssl=False)

    SmtpTransport(settings).send(_MESSAGE)

    kinds = [call[0] for call in calls]
    assert kinds == ["connect", "starttls", "send_message"]
    sent_msg = calls[-1][1]
    assert sent_msg["To"] == _MESSAGE.to
    assert sent_msg["Subject"] == _MESSAGE.subject


def test_smtp_transport_uses_ssl_variant_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP",
        lambda *a, **k: pytest.fail("SMTP (STARTTLS) must not be used when smtp_use_ssl is True"),
    )
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP_SSL",
        lambda host, port, timeout, context=None: _FakeSmtpClient(
            host, port, timeout, calls=calls, context=context
        ),
    )
    settings = _settings(smtp_use_ssl=True, smtp_use_tls=False)

    SmtpTransport(settings).send(_MESSAGE)

    kinds = [call[0] for call in calls]
    assert "connect" in kinds
    assert "starttls" not in kinds  # implicit TLS: no separate STARTTLS handshake


def _assert_verifying(context: object) -> None:
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_smtp_starttls_uses_verifying_context(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP",
        lambda host, port, timeout: _FakeSmtpClient(host, port, timeout, calls=calls),
    )

    SmtpTransport(_settings(smtp_use_tls=True, smtp_use_ssl=False)).send(_MESSAGE)

    starttls = [call for call in calls if call[0] == "starttls"]
    assert len(starttls) == 1
    _assert_verifying(starttls[0][1])


def test_smtp_ssl_uses_verifying_context(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []
    seen: list[_FakeSmtpClient] = []

    def _make(host: str, port: int, timeout: int, context: object = None) -> _FakeSmtpClient:
        client = _FakeSmtpClient(host, port, timeout, calls=calls, context=context)  # type: ignore[arg-type]
        seen.append(client)
        return client

    monkeypatch.setattr(transport_module.smtplib, "SMTP_SSL", _make)

    SmtpTransport(_settings(smtp_use_ssl=True, smtp_use_tls=False)).send(_MESSAGE)

    _assert_verifying(seen[0].connect_context)


def test_smtp_transport_logs_in_only_when_username_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP",
        lambda host, port, timeout: _FakeSmtpClient(host, port, timeout, calls=calls),
    )
    settings = _settings(smtp_username=None, smtp_password=None)

    SmtpTransport(settings).send(_MESSAGE)

    assert not any(call[0] == "login" for call in calls)


def test_smtp_transport_login_defaults_missing_password_to_empty_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        transport_module.smtplib,
        "SMTP",
        lambda host, port, timeout: _FakeSmtpClient(host, port, timeout, calls=calls),
    )
    settings = _settings(smtp_username="relay-user", smtp_password=None)

    SmtpTransport(settings).send(_MESSAGE)

    login_calls = [call for call in calls if call[0] == "login"]
    assert login_calls == [("login", "relay-user", "")]


def test_smtp_transport_wraps_smtp_exception_as_transport_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import smtplib

    calls: list[tuple[Any, ...]] = []

    def _make_client(host: str, port: int, timeout: int) -> _FakeSmtpClient:
        return _FakeSmtpClient(
            host,
            port,
            timeout,
            calls=calls,
            raise_on_send=smtplib.SMTPRecipientsRefused({"x@example.com": (550, b"no")}),
        )

    monkeypatch.setattr(transport_module.smtplib, "SMTP", _make_client)
    settings = _settings()

    with pytest.raises(TransportError):
        SmtpTransport(settings).send(_MESSAGE)


def test_smtp_transport_wraps_os_error_as_transport_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DNS failure or refused connection raises inside the constructor itself, before any
    client object exists — not from `send_message`. Must still come out as `TransportError`,
    not an unwrapped `OSError`, or the worker's retry path would depend on which failure
    happened (see `SmtpTransport.send`'s comment)."""

    def _refuse(host: str, port: int, timeout: int) -> _FakeSmtpClient:
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(transport_module.smtplib, "SMTP", _refuse)
    settings = _settings()

    with pytest.raises(TransportError):
        SmtpTransport(settings).send(_MESSAGE)


def test_smtp_transport_propagates_unexpected_exceptions_unwrapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only `smtplib.SMTPException`/`OSError` are wrapped; anything else (a bug, not a
    transient relay problem) must surface as-is rather than being silently reclassified as
    retryable."""

    def _boom(host: str, port: int, timeout: int) -> _FakeSmtpClient:
        raise RuntimeError("not a transport problem")

    monkeypatch.setattr(transport_module.smtplib, "SMTP", _boom)
    settings = _settings()

    with pytest.raises(RuntimeError):
        SmtpTransport(settings).send(_MESSAGE)
