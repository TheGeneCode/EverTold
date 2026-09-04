"""Compose subject/html/text for a queued email job from templates + `copy.py`."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from evertold.config import get_settings
from evertold.mail import copy, links


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str


#: Autoescape is decided per template name, not globally: `.html.j2` must escape, `.txt.j2`
#: must not. A single global setting gets one of the two wrong every time — either titles
#: land unescaped in HTML mail, or `&amp;` lands in the plaintext part.
_ENV = Environment(
    loader=PackageLoader("evertold.mail", "templates"),
    autoescape=select_autoescape(
        enabled_extensions=("html.j2",),
        default_for_string=False,
        default=False,
    ),
    trim_blocks=True,
    lstrip_blocks=True,
    undefined=StrictUndefined,
)


KIND_NUDGE = "nudge"
KIND_DIGEST = "digest"
KIND_ANSWERED = "answered"
KIND_ASKED = "asked"
KIND_LINK = "link"


class UnknownEmailKindError(ValueError):
    """No template is registered for this `kind`.

    The worker treats this as a normal per-job failure, so a bad job dead-letters into
    admin instead of taking the whole tick down.
    """


def _link_action_text(context: dict[str, Any]) -> str:
    if context["purpose"] == "claim":
        return copy.CLAIM_ACTION
    if context["purpose"] == "password_reset":
        return copy.RESET_ACTION
    return copy.INVITE_ACTION


def _link_subject(context: dict[str, Any]) -> str:
    if context["purpose"] == "claim":
        template = copy.CLAIM_SUBJECT
    elif context["purpose"] == "password_reset":
        template = copy.RESET_SUBJECT
    else:
        template = copy.INVITE_SUBJECT
    # RESET_SUBJECT has no `{journaler}` placeholder; `str.format` ignores an unused
    # keyword argument, so this call stays correct for all three purposes.
    return template.format(journaler=context["journaler"])


#: Where the action button points, computed from context the caller supplies (a prompt id,
#: an entry id, a pre-built claim/invite URL) rather than asked of the caller directly — one
#: less thing every enqueue site has to get right.
_ACTION_URLS: dict[str, Callable[[dict[str, Any]], str]] = {
    KIND_NUDGE: lambda c: links.nudge_url(c["prompt_id"]),
    KIND_DIGEST: lambda c: links.feed_url(),
    KIND_ANSWERED: lambda c: links.entry_url(c["entry_id"]),
    KIND_ASKED: lambda c: links.answer_url(c["prompt_id"]),
    KIND_LINK: lambda c: c["claim_url"],
}

_ACTION_TEXTS: dict[str, Callable[[dict[str, Any]], str]] = {
    KIND_NUDGE: lambda c: copy.NUDGE_ACTION,
    KIND_DIGEST: lambda c: copy.DIGEST_ACTION,
    KIND_ANSWERED: lambda c: copy.ANSWERED_ACTION,
    KIND_ASKED: lambda c: copy.ASKED_ACTION,
    KIND_LINK: _link_action_text,
}

_SUBJECTS: dict[str, Callable[[dict[str, Any]], str]] = {
    KIND_NUDGE: lambda c: copy.nudge_subject(c["display_name"], c["weekday"]),
    KIND_DIGEST: lambda c: copy.digest_subject(len(c["items"])),
    KIND_ANSWERED: lambda c: copy.answered_subject(c["journaler"]),
    KIND_ASKED: lambda c: copy.asked_subject(c["asker"]),
    KIND_LINK: _link_subject,
}


def render(kind: str, context: dict[str, Any]) -> RenderedEmail:
    """Compose one message. Raises `UnknownEmailKindError` for an unregistered kind."""
    if kind not in _SUBJECTS:
        raise UnknownEmailKindError(f"no email template registered for kind {kind!r}")

    settings = get_settings()
    full_context: dict[str, Any] = {
        "copy": copy,
        "public_base_url": settings.public_base_url,
        **context,
    }
    full_context["action_url"] = _ACTION_URLS[kind](full_context)
    full_context["action_text"] = _ACTION_TEXTS[kind](full_context)

    html = _ENV.get_template(f"{kind}.html.j2").render(full_context)
    text = _ENV.get_template(f"{kind}.txt.j2").render(full_context)
    subject = _SUBJECTS[kind](full_context)
    return RenderedEmail(subject=subject, html=html, text=text)
