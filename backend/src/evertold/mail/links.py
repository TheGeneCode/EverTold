"""Deep-link URL builders for email — every link an email ever sends, in one place."""

from urllib.parse import quote

from evertold.config import get_settings


def _base() -> str:
    return get_settings().public_base_url.rstrip("/")


def answer_url(prompt_id: str) -> str:
    """Straight into the answer editor with the question already loaded.

    `/write?prompt=<id>` is the route the SPA already reads (see the journaler write page).
    A signed-out device lands on the claim-refresh page instead.
    """
    return f"{_base()}/write?prompt={quote(prompt_id, safe='')}"


def nudge_url(prompt_id: str) -> str:
    """The cadence nudge's destination — the same editor `answer_url` opens.

    Kept as its own name because `render.py`'s `_ACTION_URLS` is keyed by kind and reads
    better that way; delegating rather than duplicating so the two can never drift.
    """
    return answer_url(prompt_id)


def entry_url(entry_id: str) -> str:
    return f"{_base()}/read/{quote(entry_id, safe='')}"


def feed_url() -> str:
    return f"{_base()}/feed"


def unsubscribe_url(raw_token: str, kind: str) -> str:
    """The login-free opt-out.

    The token rides in the **fragment**, exactly as `auth/links.py::claim_url` does it, so it
    never reaches an access log, a proxy log, or a `Referer` header. The query string carries
    only which toggle to flip, which is not a secret.
    """
    return f"{_base()}/unsubscribe?kind={quote(kind, safe='')}#{raw_token}"
