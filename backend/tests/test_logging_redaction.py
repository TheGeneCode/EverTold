"""`RedactingFilter` and `logging_config`: the two things that must never reach a log file
are a claim/invite/unsubscribe token and an entry body, and this is where both promises are
verified directly against the filter rather than by proxy through what application code
happens to log today.
"""

import logging
from pathlib import Path

import pytest
from factories import login_as, make_journal, make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.logging_config import RedactingFilter, configure_logging, logging_config


def _record(
    message: str, *args: object, name: str = "evertold.test", level: int = logging.INFO
) -> logging.LogRecord:
    return logging.LogRecord(name, level, __file__, 1, message, args, None)


def test_redacts_token_in_query_string() -> None:
    record = _record("GET /join?token=abc123def")

    assert RedactingFilter().filter(record) is True

    assert "[redacted]" in record.getMessage()
    assert "abc123def" not in record.getMessage()


def test_access_log_query_string_is_dropped() -> None:
    record = _record(
        '%s - "%s %s HTTP/1.1" %s',
        "127.0.0.1",
        "GET",
        "/join?token=abc123def",
        "200",
        name="uvicorn.access",
    )

    assert RedactingFilter().filter(record) is True

    assert record.args[2] == "/join?[redacted]"


def test_access_log_without_query_is_untouched() -> None:
    record = _record(
        '%s - "%s %s HTTP/1.1" %s',
        "127.0.0.1",
        "GET",
        "/api/health",
        "200",
        name="uvicorn.access",
    )

    assert RedactingFilter().filter(record) is True

    assert record.args[2] == "/api/health"


def test_redacts_password_and_authorization_shapes() -> None:
    password_record = _record("login failed for password=hunter2xyz")
    auth_record = _record('sent header "authorization": "Bearer abcdef123"')

    RedactingFilter().filter(password_record)
    RedactingFilter().filter(auth_record)

    assert "hunter2xyz" not in password_record.getMessage()
    assert "[redacted]" in password_record.getMessage()
    assert "abcdef123" not in auth_record.getMessage()
    assert "[redacted]" in auth_record.getMessage()


def test_redaction_never_drops_a_record() -> None:
    record = _record("Rate-limited a sync call: token=abc123def")

    assert RedactingFilter().filter(record) is True


def test_short_values_are_not_over_redacted() -> None:
    record = _record("token=ab is too short to be a real secret")

    RedactingFilter().filter(record)

    assert record.getMessage() == "token=ab is too short to be a real secret"


def test_entry_body_is_never_logged(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    distinctive_body = "a memory nobody else has ever written, xk7q2p"

    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"/api/journals/{journal.id}/entries", json={"body": distinctive_body}
        )

    assert response.status_code == 201
    assert all(distinctive_body not in record.getMessage() for record in caplog.records)


def test_logging_config_creates_the_log_directory(tmp_path: Path) -> None:
    config = logging_config(tmp_path)

    log_dir = tmp_path / "logs"
    assert log_dir.is_dir()
    assert config["handlers"]["file"]["filename"] == str(log_dir / "evertold.log")


def test_logging_config_level_flows_to_root_and_uvicorn_loggers(tmp_path: Path) -> None:
    config = logging_config(tmp_path, level="DEBUG")

    assert config["root"]["level"] == "DEBUG"
    assert config["loggers"]["uvicorn"]["level"] == "DEBUG"
    assert config["loggers"]["uvicorn.access"]["level"] == "DEBUG"


# --- ops-backups-deploy phase 3: redaction regex boundaries ------------------------------
# QA boundary-testing found two real gaps in the first cut of these patterns (a bare
# `Authorization: Bearer <token>` and a JSON-escaped quote embedded in a value both let the
# real secret through). `_BEARER_TOKEN_PATTERN` closes both: it redacts "Bearer <token>" as
# one unit before the single-word patterns run, and it doesn't care about surrounding quotes
# at all, so an embedded escaped quote inside a *quoted* Bearer value never gets a chance to
# defeat `_QUOTED_TOKEN_PATTERN`'s lookahead in the first place.


def test_unquoted_bearer_token_is_fully_redacted() -> None:
    """A real `Authorization: Bearer <token>` header logged WITHOUT surrounding quotes (e.g.
    `logger.info(f"Authorization: {header}")`, which is how a header value actually lands in
    an f-string) must not leak the token just because `_BARE_TOKEN_PATTERN`'s word-class
    would otherwise stop at the space after "Bearer"."""
    record = _record("Authorization: Bearer abc123def456")

    RedactingFilter().filter(record)

    message = record.getMessage()
    assert "abc123def456" not in message
    assert "[redacted]" in message


def test_embedded_quote_in_value_does_not_defeat_quoted_redaction() -> None:
    """A JSON-escaped `\\"` embedded inside a quoted value (as `json.dumps` would serialize
    one into a log line) must not truncate `_QUOTED_TOKEN_PATTERN`'s match and let the tail
    of the secret through unredacted."""
    message = r'sent header "authorization": "ab\"cdefgh"'
    record = _record(message)

    RedactingFilter().filter(record)

    redacted = record.getMessage()
    assert "cdefgh" not in redacted
    assert "[redacted]" in redacted


@pytest.mark.parametrize(
    ("value", "should_redact"),
    [("abcde", False), ("abcdef", True)],
    ids=["five-chars-below-floor", "six-chars-at-floor"],
)
def test_bare_token_length_floor_boundary(value: str, should_redact: bool) -> None:
    """`test_short_values_are_not_over_redacted` already proves 2 chars are left alone;
    this pins the exact edge of the `{6,}` floor itself, one char either side."""
    record = _record(f"token={value}")

    RedactingFilter().filter(record)

    message = record.getMessage()
    assert ("[redacted]" in message) is should_redact
    assert (value in message) is not should_redact


def test_quoted_and_bare_secrets_in_one_message_are_both_redacted() -> None:
    """Combination boundary: one message carrying both shapes must not have one pattern's
    substitution corrupt what the other pattern still needs to match."""
    record = _record('token="abc123def" and also secret=xyz789ghi')

    RedactingFilter().filter(record)

    message = record.getMessage()
    assert "abc123def" not in message
    assert "xyz789ghi" not in message
    assert message.count("[redacted]") == 2


@pytest.mark.parametrize("keyword", ["TOKEN", "Secret", "PASSWORD", "Authorization"])
def test_redaction_keyword_group_is_case_insensitive(keyword: str) -> None:
    record = _record(f"{keyword}=verysecretvalue123")

    RedactingFilter().filter(record)

    assert "verysecretvalue123" not in record.getMessage()


def test_configure_logging_end_to_end_redacts_file_handler_output(tmp_path: Path) -> None:
    """`test_entry_body_is_never_logged` only proves `caplog`'s own handler (attached
    independently of this filter chain) never saw the secret. This exercises the REAL
    dictConfig -> RotatingFileHandler pipeline end to end.

    Teardown closes and detaches every handler on every logger the config wires, so the
    RotatingFileHandler this test creates does not outlive `tmp_path`. It deliberately does
    NOT restore the handlers that were there before: `dictConfig` has already closed them and
    dropped them from logging's registry, and a closed FileHandler reopens its file on the
    next record — a handle no later `dictConfig` or `logging.shutdown` knows to close.
    """
    root = logging.getLogger()
    wired = [root, *(logging.getLogger(name) for name in logging_config(tmp_path)["loggers"])]
    try:
        configure_logging(tmp_path, level="INFO")
        logging.getLogger("evertold.test.e2e").info("login failed for password=hunter2xyz")
        for handler in root.handlers:
            handler.flush()

        contents = (tmp_path / "logs" / "evertold.log").read_text(encoding="utf-8")
        assert "hunter2xyz" not in contents
        assert "[redacted]" in contents
    finally:
        for logger in wired:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()
