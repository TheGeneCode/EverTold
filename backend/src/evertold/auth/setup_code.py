"""The first-run setup code (BACKLOG #38).

`/api/auth/bootstrap` is reachable over the public tunnel before anyone has set up the
instance, so creating the first Steward needs a code only someone with access to the box
can read: `EVERTOLD_SETUP_CODE` if the owner set one, otherwise a code minted into the data
directory and printed in the app log on every boot until a Steward exists.
"""

import hmac
import logging
import secrets

from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile
from evertold.people.service import steward_exists

logger = logging.getLogger(__name__)

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
_GROUPS, _GROUP_LEN = 3, 4
_FILE = DataDirFile("setup_code", max_len=64, label="setup code")


def _mint() -> str:
    # Deliberately logs no value here; `announce_setup_code` is the one place it is shown.
    return "-".join(
        "".join(secrets.choice(_ALPHABET) for _ in range(_GROUP_LEN)) for _ in range(_GROUPS)
    )


def normalise(code: str) -> str:
    """Upper-case and drop spaces and hyphens, so a hand-typed code still matches."""
    return code.upper().replace(" ", "").replace("-", "")


def _env_code() -> str | None:
    configured = get_settings().setup_code
    stripped = configured.strip() if configured else ""
    # A value that normalises to nothing (e.g. "---") would match any equally empty
    # candidate, so it counts as unset and the minted code applies instead.
    return stripped if normalise(stripped) else None


def current_setup_code() -> str:
    """The owner's `EVERTOLD_SETUP_CODE` if set, else the minted data-dir code."""
    return _env_code() or _FILE.read(get_settings().data_dir, _mint)


def setup_code_matches(candidate: str) -> bool:
    """Constant-time comparison of normalised forms."""
    return hmac.compare_digest(
        normalise(candidate).encode(), normalise(current_setup_code()).encode()
    )


def announce_setup_code(session: Session) -> None:
    """Log the code at WARNING while no Steward exists; silent once one does."""
    if steward_exists(session):
        return
    if _env_code() is not None:
        logger.warning("Evertold is not set up yet. Use the setup code from EVERTOLD_SETUP_CODE.")
        return
    logger.warning(
        "Evertold is not set up yet. Setup code: %s — enter it on the /setup page.",
        current_setup_code(),
    )
