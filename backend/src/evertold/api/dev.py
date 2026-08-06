import json
import logging
from typing import Any

from fastapi import APIRouter

from evertold.config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dev", tags=["dev"])


@router.get("/mailbox")
def list_mailbox(limit: int = 50) -> list[dict[str, Any]]:
    """Every message the dev file mailbox has written, newest first.

    Mounted ONLY when EVERTOLD_DEV_MAILBOX_API=1 (see api/__init__.py). It hands out claim
    links, invite links and unsubscribe tokens in plaintext, so it is a credential dump by
    design — that is acceptable for a Playwright run against a throwaway database and
    acceptable nowhere else.
    """
    directory = get_settings().dev_mailbox_dir
    if not directory.is_dir():
        return []

    entries: list[dict[str, Any]] = []
    for path in sorted(directory.iterdir(), reverse=True)[:limit]:
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning("Skipping unparseable dev mailbox file: %s", path)
            continue
        entry["file"] = path.name
        entries.append(entry)
    return entries
