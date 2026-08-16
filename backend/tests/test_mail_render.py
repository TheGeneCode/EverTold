"""`mail/render.py::render`: subject/HTML/text composition from templates + `copy.py`."""

from datetime import UTC, datetime
from typing import Any

import jinja2
import pytest
from snapshot_helper import assert_snapshot

from evertold.config import get_settings
from evertold.mail.copy import weekday_name
from evertold.mail.render import UnknownEmailKindError, render

_STEWARD = "Sam"


@pytest.fixture(autouse=True)
def _public_base_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EVERTOLD_PUBLIC_BASE_URL", "https://evertold.example.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _nudge_context(**overrides: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "display_name": "Mary",
        "weekday": "Tuesday",
        "question": "What was your first job?",
        "prompt_id": "p-1",
        "steward": _STEWARD,
    }
    context.update(overrides)
    return context


def _digest_item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "title": "My first car",
        "url": "https://evertold.example.com/read/e-1",
        "journaler": "Mary",
        "written_on": "August 2, 2026",
    }
    item.update(overrides)
    return item


def _answered_context(**overrides: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "display_name": "Ann",
        "journaler": "Mary",
        "question": "What was your first job?",
        "entry_id": "e-9",
        "steward": _STEWARD,
    }
    context.update(overrides)
    return context


def _asked_context(**overrides: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "display_name": "Mary",
        "asker": "Ruth",
        "question": "What was your first job?",
        "prompt_id": "p-1",
        "steward": _STEWARD,
    }
    context.update(overrides)
    return context


def _link_context(purpose: str, **overrides: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "purpose": purpose,
        "journaler": "Mary",
        "claim_url": "https://evertold.example.com/join#tok-1",
        "steward": _STEWARD,
    }
    context.update(overrides)
    return context


def test_nudge_html_snapshot() -> None:
    rendered = render("nudge", _nudge_context())
    assert_snapshot("nudge.html", rendered.html)
    assert "https://evertold.example.com/write?prompt=p-1" in rendered.html


def test_nudge_text_snapshot() -> None:
    rendered = render("nudge", _nudge_context())
    assert_snapshot("nudge.txt", rendered.text)
    assert "&amp;" not in rendered.text
    assert "&#" not in rendered.text
    assert "<" not in rendered.text


def test_nudge_subject() -> None:
    rendered = render("nudge", _nudge_context())
    assert rendered.subject == "Mary, your Tuesday question is ready"


def test_digest_html_snapshot_one_item() -> None:
    context = {"display_name": "Ann", "items": [_digest_item()], "steward": _STEWARD}
    rendered = render("digest", context)
    assert_snapshot("digest_one.html", rendered.html)
    assert rendered.subject == "A new story from your family"


def test_digest_html_snapshot_many_items() -> None:
    items = [
        _digest_item(journaler=f"Person {i}", url=f"https://evertold.example.com/read/e-{i}")
        for i in range(12)
    ]
    items[3]["title"] = None
    context = {"display_name": "Ann", "items": items, "steward": _STEWARD}
    rendered = render("digest", context)
    assert_snapshot("digest_many.html", rendered.html)
    assert "Untitled" in rendered.html
    assert rendered.subject == "12 new stories from your family"


def test_answered_snapshot() -> None:
    rendered = render("answered", _answered_context())
    assert_snapshot("answered.html", rendered.html)
    assert "/read/e-9" in rendered.html


def test_asked_subject_names_the_asker() -> None:
    rendered = render("asked", _asked_context())
    assert rendered.subject == "Ruth has a question for you"


def test_asked_action_url_opens_the_editor() -> None:
    rendered = render("asked", _asked_context(prompt_id="p-42"))
    assert "https://evertold.example.com/write?prompt=p-42" in rendered.html
    assert "https://evertold.example.com/write?prompt=p-42" in rendered.text


def test_asked_names_the_asker_and_quotes_the_question_in_both_parts() -> None:
    rendered = render("asked", _asked_context(question="What was the wedding like?"))
    assert "Ruth" in rendered.html
    assert "Ruth" in rendered.text
    assert "What was the wedding like?" in rendered.html
    assert "What was the wedding like?" in rendered.text


def test_asked_html_escapes_hostile_question_text() -> None:
    hostile = "What was the wedding like? <script>alert(1)</script>&"
    rendered = render("asked", _asked_context(question=hostile))
    assert "<script>" not in rendered.html
    assert "&lt;script&gt;" in rendered.html
    assert hostile in rendered.text


def test_link_snapshot_claim() -> None:
    rendered = render("link", _link_context("claim"))
    assert_snapshot("link_claim.html", rendered.html)
    assert "unsubscribe" not in rendered.html.lower()


def test_link_snapshot_invite() -> None:
    rendered = render("link", _link_context("invite"))
    assert_snapshot("link_invite.html", rendered.html)
    assert "unsubscribe" not in rendered.html.lower()


def test_templates_reference_no_remote_assets() -> None:
    contexts = {
        "nudge": _nudge_context(),
        "digest": {"display_name": "Ann", "items": [_digest_item()], "steward": _STEWARD},
        "answered": _answered_context(),
        "asked": _asked_context(),
        "link": _link_context("claim"),
    }
    known_urls = {
        "https://evertold.example.com/write?prompt=p-1",
        "https://evertold.example.com/read/e-1",
        "https://evertold.example.com/feed",
        "https://evertold.example.com/read/e-9",
        "https://evertold.example.com/join#tok-1",
    }
    for kind, context in contexts.items():
        rendered = render(kind, context)
        html = rendered.html
        assert "<img" not in html
        assert "<style" not in html
        assert "<link" not in html
        assert "url(" not in html
        stripped = html
        for url in known_urls:
            stripped = stripped.replace(url, "")
        assert "http" not in stripped, f"unexpected remote reference in {kind}: {stripped}"


def test_html_escapes_hostile_content() -> None:
    hostile = '<script>alert(1)</script>&"'
    context = {"display_name": "Ann", "items": [_digest_item(title=hostile)], "steward": _STEWARD}
    rendered = render("digest", context)
    assert "&lt;script&gt;" in rendered.html
    assert "<script>" not in rendered.html
    assert hostile in rendered.text


def test_text_part_is_not_escaped() -> None:
    rendered = render("answered", _answered_context(journaler="Ann & Bob"))
    assert "Ann & Bob" in rendered.text
    assert "Ann &amp; Bob" in rendered.html


def test_missing_context_key_raises() -> None:
    context = _nudge_context()
    del context["question"]
    with pytest.raises(jinja2.UndefinedError):
        render("nudge", context)


def test_unknown_kind_raises() -> None:
    with pytest.raises(UnknownEmailKindError):
        render("gibberish", {})


def test_weekday_name_uses_the_given_timezone() -> None:
    when = datetime(2026, 8, 4, 23, 30, tzinfo=UTC)
    assert weekday_name(when, "Pacific/Auckland") == "Wednesday"


def test_weekday_name_rejects_naive_datetime() -> None:
    with pytest.raises(AssertionError):
        weekday_name(datetime(2026, 8, 4), "UTC")


# --- Boundary matrix: keys used by the pre-template Python callables (_ACTION_URLS /
# --- _ACTION_TEXTS / _SUBJECTS) raise KeyError, since they run before Jinja ever sees the
# --- context. Keys used only inside the templates raise jinja2.UndefinedError instead (see
# --- test_missing_context_key_raises above for the template-only case). Both are real,
# --- different failure modes a caller can hit with a malformed payload, and worker.py's
# --- `except Exception` must tolerate either.


def test_nudge_missing_prompt_id_raises_keyerror() -> None:
    """prompt_id is read by _ACTION_URLS before the template renders, not inside it."""
    context = _nudge_context()
    del context["prompt_id"]
    with pytest.raises(KeyError):
        render("nudge", context)


def test_digest_missing_items_key_raises_undefined_error() -> None:
    """Unlike prompt_id/entry_id/claim_url (read only by the pre-template Python callables,
    so a missing key raises KeyError), `items` is *also* referenced directly inside
    digest.html.j2 (`items|length`, `for item in items`) and the HTML template renders
    before `_SUBJECTS` ever runs — so a missing `items` key surfaces as
    jinja2.UndefinedError, not KeyError, unlike the other three "action" keys."""
    context = {"display_name": "Ann", "steward": _STEWARD}
    with pytest.raises(jinja2.UndefinedError):
        render("digest", context)


def test_answered_missing_entry_id_raises_keyerror() -> None:
    context = _answered_context()
    del context["entry_id"]
    with pytest.raises(KeyError):
        render("answered", context)


def test_link_missing_claim_url_raises_keyerror() -> None:
    context = _link_context("claim")
    del context["claim_url"]
    with pytest.raises(KeyError):
        render("link", context)


# --- digest item shape: missing key vs None vs empty string are three different states,
# --- and only one of them (None) is handled by the template's `or` fallback.


def test_digest_item_title_none_falls_back_to_untitled() -> None:
    context = {"display_name": "Ann", "items": [_digest_item(title=None)], "steward": _STEWARD}
    rendered = render("digest", context)
    assert "Untitled" in rendered.html


def test_digest_item_title_empty_string_falls_back_to_untitled() -> None:
    context = {"display_name": "Ann", "items": [_digest_item(title="")], "steward": _STEWARD}
    rendered = render("digest", context)
    assert "Untitled" in rendered.html


def test_digest_item_missing_title_key_raises() -> None:
    """Unlike title=None/"" (both handled by `item.title or ...`), a title key that is
    entirely absent makes StrictUndefined raise the moment the `or` checks its truthiness —
    this is a real crash a caller can hit if it ever omits the key instead of sending None."""
    item = {
        "url": "https://evertold.example.com/read/e-1",
        "journaler": "Mary",
        "written_on": "Aug 2",
    }
    context = {"display_name": "Ann", "items": [item], "steward": _STEWARD}
    with pytest.raises(jinja2.UndefinedError):
        render("digest", context)


def test_digest_item_missing_url_key_raises() -> None:
    """item.url has no `or` fallback, so a missing key raises directly on render."""
    item = {"title": "X", "journaler": "Mary", "written_on": "Aug 2"}
    context = {"display_name": "Ann", "items": [item], "steward": _STEWARD}
    with pytest.raises(jinja2.UndefinedError):
        render("digest", context)


@pytest.mark.parametrize(
    ("count", "expected_subject"),
    [
        (0, "0 new stories from your family"),
        (1, "A new story from your family"),
        (2, "2 new stories from your family"),
    ],
)
def test_digest_subject_count_boundaries(count: int, expected_subject: str) -> None:
    items = [_digest_item(journaler=f"P{i}") for i in range(count)]
    context = {"display_name": "Ann", "items": items, "steward": _STEWARD}
    rendered = render("digest", context)
    assert rendered.subject == expected_subject


def test_digest_empty_items_list_renders_zero_item_list() -> None:
    context = {"display_name": "Ann", "items": [], "steward": _STEWARD}
    rendered = render("digest", context)
    assert "Your family wrote 0 new things this week." in rendered.html
    assert "<li" not in rendered.html


# --- optional fields: steward_phone / unsubscribe_url each have three states — omitted,
# --- None-like falsy (empty string), and present-and-truthy. The template guard is
# --- `is defined and <value>`, so only the omitted case is distinguished from the falsy
# --- case by "is defined"; both omitted and "" must take the same (no-phone / no-unsub) branch.


def test_steward_phone_empty_string_takes_the_no_phone_branch() -> None:
    rendered = render("nudge", _nudge_context(steward_phone=""))
    assert "Need help? Ask Sam." in rendered.html
    assert "Call Sam on" not in rendered.html


def test_steward_phone_present_takes_the_phone_branch() -> None:
    rendered = render("nudge", _nudge_context(steward_phone="555-1234"))
    assert "Call Sam on 555-1234." in rendered.html


def test_unsubscribe_url_empty_string_omits_footer_link() -> None:
    rendered = render("nudge", _nudge_context(unsubscribe_url=""))
    assert "Turn them off" not in rendered.html


def test_unsubscribe_url_present_shows_footer_link() -> None:
    url = "https://evertold.example.com/unsubscribe?kind=nudge#tok-1"
    rendered = render("nudge", _nudge_context(unsubscribe_url=url))
    assert url in rendered.html


# --- extra/unexpected context keys: a genuinely unused extra key must be harmless, but the
# --- three keys `render()` injects itself (copy, public_base_url, action_url/action_text)
# --- are not namespaced away from caller-supplied context — the dict spread happens *after*
# --- copy/public_base_url are seeded, so a payload that happens to use the key "copy" (e.g.
# --- a malformed digest item field that got hoisted to the top level) silently replaces the
# --- copy module every template call depends on.


def test_unrelated_extra_context_key_is_ignored() -> None:
    rendered = render("nudge", _nudge_context(unrelated_field="anything"))
    assert rendered.subject == "Mary, your Tuesday question is ready"


def test_context_key_named_copy_shadows_the_copy_module() -> None:
    context = _nudge_context(copy="oops")
    with pytest.raises(jinja2.UndefinedError):
        render("nudge", context)


# --- link purpose: only "claim" is special-cased; every other value (including an unrelated
# --- string or None) silently falls through to the "invite" copy with no validation error.


def test_link_purpose_unrecognized_value_falls_back_to_invite_copy() -> None:
    rendered = render("link", _link_context("bogus"))
    assert rendered.subject == "You've been invited to read Mary's journal"
    assert "Open the journal" in rendered.html
    assert "Open my journal" not in rendered.html


def test_link_purpose_none_falls_back_to_invite_copy() -> None:
    rendered = render("link", _link_context(None))
    assert rendered.subject == "You've been invited to read Mary's journal"


# --- unicode / very long content: confirm autoescape and template rendering hold up on
# --- non-ASCII names and on pathologically long strings, not just the one hostile-HTML case.


def test_unicode_names_render_and_escape_correctly() -> None:
    rendered = render("answered", _answered_context(journaler="Renée 田中さん"))
    assert "Renée 田中さん" in rendered.html
    assert "Renée 田中さん" in rendered.text


def test_very_long_question_renders_without_truncation() -> None:
    long_question = "Why? " * 2000
    rendered = render("nudge", _nudge_context(question=long_question))
    assert long_question in rendered.html
    assert long_question in rendered.text
