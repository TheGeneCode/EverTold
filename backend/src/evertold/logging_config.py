"""One logging setup for the whole process: redaction, rotation, and a quiet access log.

Two things must never reach a log file. Claim, invite and unsubscribe tokens are single-use
secrets that arrive in a URL the browser navigates to (`/join?token=...`), and that URL is
served by the SPA catch-all — so uvicorn's default access log writes every family member's
claim token in plaintext. And entry bodies are the family's memories; nothing in this app
has any business logging one.

The access-log rule is to DROP the query string entirely rather than pattern-match secrets
out of it. The only query strings this app uses are the token links and search terms, and
neither belongs in a log; a redaction pattern that misses a parameter added next year fails
silently, whereas dropping the whole query cannot.
"""

import logging
import logging.config
import re
from pathlib import Path
from typing import Any

#: `Authorization: Bearer <token>` is two words wherever it appears, quoted or not — matched
#: and redacted as a unit *before* the single-word patterns below run, so the bare pattern
#: never gets a chance to redact only the word "Bearer" and leave the real token sitting
#: right after it. Matching the bare word "bearer" case-insensitively risks a false positive
#: on ordinary prose ("bearer bonds"), which this app has no reason to ever log; over-redacting
#: costs nothing.
_BEARER_TOKEN_PATTERN = re.compile(r"\bBearer\s+([A-Za-z0-9._\-]{6,})", re.IGNORECASE)
#: A quoted value (`"authorization": "Bearer abc123"`) redacts everything up to the closing
#: quote — an unquoted class would stop at the first space and leave a `Bearer`-prefixed
#: token's actual value sitting right after the redacted word. `(?:\\.|[^"\\])*` treats a
#: backslash-escaped quote (as a JSON-serialized value would carry) as part of the value
#: rather than its terminator, so an escaped quote inside the secret cannot truncate the match
#: and leave the rest of the value unredacted.
_QUOTED_TOKEN_PATTERN = re.compile(
    r"""((?:token|secret|password|authorization)["']?\s*[=:]\s*")((?:\\.|[^"\\])*)(?=")""",
    re.IGNORECASE,
)
#: An unquoted value (`token=abc123` in a query string) stops at the first non-word
#: character, so prose containing "password" is never mistaken for one.
_BARE_TOKEN_PATTERN = re.compile(
    r"""((?:token|secret|password|authorization)["']?\s*[=:]\s*)([A-Za-z0-9._\-]{6,})""",
    re.IGNORECASE,
)
_REDACTED = "[redacted]"

#: uvicorn's access formatter puts the request line (with query string) in args[2].
_ACCESS_LOGGER = "uvicorn.access"


class RedactingFilter(logging.Filter):
    """Rewrites token-shaped values out of a record, and strips query strings from
    access-log records. Returns True always — the record is sanitised, never dropped, so a
    request that was rate-limited or refused is still visible in the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        is_access_record = (
            record.name == _ACCESS_LOGGER
            and isinstance(record.args, tuple)
            and len(record.args) > 2
        )
        if is_access_record:
            args = list(record.args)
            path = args[2]
            if isinstance(path, str) and "?" in path:
                args[2] = path.split("?", 1)[0] + "?[redacted]"
                record.args = tuple(args)
        message = record.getMessage()
        # Bearer first: it must consume "Bearer <token>" as one unit before the bare pattern
        # gets a chance to redact only the word "Bearer" and expose the token right after it.
        redacted = _BEARER_TOKEN_PATTERN.sub(f"Bearer {_REDACTED}", message)
        redacted = _QUOTED_TOKEN_PATTERN.sub(rf"\1{_REDACTED}", redacted)
        redacted = _BARE_TOKEN_PATTERN.sub(rf"\1{_REDACTED}", redacted)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def logging_config(data_dir: Path, *, level: str = "INFO") -> dict[str, Any]:
    """The dictConfig. Split out from `configure_logging` so tests can assert on it
    without mutating the interpreter's global logging state."""
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        # False is load-bearing, the same way it is in alembic/env.py: True switches off
        # every logger that already exists, and `evertold.*` loggers are created at import
        # time — before create_app() runs — so True would silence the whole application.
        "disable_existing_loggers": False,
        "filters": {"redact": {"()": RedactingFilter}},
        "formatters": {
            "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "plain",
                "filters": ["redact"],
            },
            "file": {
                # Rotation on the data volume, independent of Docker's json-file rotation
                # (docker-compose.prod.yml). Both exist on purpose: the Docker log is what
                # `docker compose logs` shows, this one survives a container recreate.
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(log_dir / "evertold.log"),
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
                "encoding": "utf-8",
                "formatter": "plain",
                "filters": ["redact"],
            },
        },
        "root": {"level": level, "handlers": ["console", "file"]},
        "loggers": {
            "uvicorn": {"level": level, "handlers": ["console", "file"], "propagate": False},
            "uvicorn.access": {
                "level": level,
                "handlers": ["console", "file"],
                "filters": ["redact"],
                "propagate": False,
            },
        },
    }


def configure_logging(data_dir: Path, *, level: str = "INFO") -> None:
    logging.config.dictConfig(logging_config(data_dir, level=level))
