"""Every word that reaches a family member by email.

The backend counterpart to `frontend/src/lib/strings.ts`, and bound by the same rules —
`docs/UX-PRINCIPLES.md` §9 (plain, warm, no jargon: a *question*, never a *prompt*) and §14
(kind, actionable, always a way out).
"""

from datetime import datetime
from zoneinfo import ZoneInfo

FOOTER_WHY_HTML = "You're getting this because {name} is set up to hear from Evertold."
FOOTER_UNSUB = "Don't want these? Turn them off — no sign-in needed."
FOOTER_HELP = "Need help? Ask {steward}."
FOOTER_HELP_PHONE = "Need help? Call {steward} on {phone}."


def nudge_subject(display_name: str, weekday: str) -> str:
    return f"{display_name}, your {weekday} question is ready"


def nudge_greeting(display_name: str) -> str:
    return f"Hello {display_name},"


NUDGE_BODY = "Here's a question for you today. There's no rush, and there's no wrong answer."
NUDGE_ACTION = "Answer this question"
NUDGE_CLOSING = "If today isn't the day, that's fine — it'll still be here tomorrow."


def digest_subject(count: int) -> str:
    return "A new story from your family" if count == 1 else f"{count} new stories from your family"


def digest_greeting(display_name: str) -> str:
    return f"Hello {display_name},"


DIGEST_BODY_ONE = "{journaler} wrote something new this week."
DIGEST_BODY_MANY = "Your family wrote {count} new things this week."
DIGEST_ACTION = "Read them"
DIGEST_ITEM_UNTITLED = "Untitled"


def answered_subject(journaler: str) -> str:
    return f"{journaler} answered your question"


ANSWERED_BODY = "You asked {journaler} something, and they've written an answer."
ANSWERED_ACTION = "Read the answer"


def asked_subject(asker: str) -> str:
    return f"{asker} has a question for you"


ASKED_BODY = "{asker} would love to hear about this."
ASKED_ACTION = "Answer this question"
ASKED_CLOSING = "There's no rush, and there's no wrong answer."

CLAIM_SUBJECT = "Your place in {journaler}'s journal"
CLAIM_BODY = (
    "This link opens your journal on this device and keeps you signed in. "
    "It works once, so open it on the device you'll use."
)
CLAIM_ACTION = "Open my journal"
INVITE_SUBJECT = "You've been invited to read {journaler}'s journal"
INVITE_BODY = (
    "This link opens {journaler}'s journal on this device and keeps you signed in. "
    "It works once, so open it on the device you'll use."
)
INVITE_ACTION = "Open the journal"
RESET_SUBJECT = "Reset your Evertold password"
RESET_BODY = (
    "This link lets you set a new password. It works once, so open it on the device you'll use."
)
RESET_ACTION = "Set a new password"
LINK_EXPIRY = "The link stops working after two weeks. Ask {steward} for a new one if it does."


def weekday_name(when: datetime, tz: str) -> str:
    """The weekday name of `when` in the journal's own timezone, e.g. `"Tuesday"`.

    Passing a naive `datetime` is a bug in the caller: without a timezone there is no way
    to know which day it actually is for the journal, so this asserts `when.tzinfo is not
    None` rather than silently assuming UTC.
    """
    assert when.tzinfo is not None, "weekday_name requires an aware datetime"
    return when.astimezone(ZoneInfo(tz)).strftime("%A")
