"""`mail/links.py`: deep-link URL builders for email."""

import pytest

from evertold.config import get_settings
from evertold.mail.links import entry_url, feed_url, nudge_url, unsubscribe_url


@pytest.fixture(autouse=True)
def _public_base_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EVERTOLD_PUBLIC_BASE_URL", "https://evertold.example.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_nudge_url_escapes_the_id() -> None:
    assert nudge_url("a b/c") == "https://evertold.example.com/write?prompt=a%20b%2Fc"


def test_unsubscribe_url_puts_the_token_in_the_fragment() -> None:
    url = unsubscribe_url("tok-1", "digest")
    assert url == "https://evertold.example.com/unsubscribe?kind=digest#tok-1"
    assert url.index("tok-1") > url.index("#")


def test_base_url_trailing_slash_is_normalised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_PUBLIC_BASE_URL", "https://x.test/")
    get_settings.cache_clear()
    for url in (nudge_url("p-1"), entry_url("e-1"), feed_url(), unsubscribe_url("t", "digest")):
        assert url.count("//") == 1


def test_nudge_url_empty_id_leaves_the_query_param_empty() -> None:
    assert nudge_url("") == "https://evertold.example.com/write?prompt="


def test_nudge_url_escapes_unicode() -> None:
    url = nudge_url("café ünïcode")
    assert url == "https://evertold.example.com/write?prompt=caf%C3%A9%20%C3%BCn%C3%AFcode"
    assert " " not in url


def test_entry_url_escapes_unicode_and_slashes() -> None:
    assert entry_url("e/1 café") == "https://evertold.example.com/read/e%2F1%20caf%C3%A9"


def test_nudge_url_handles_a_very_long_id() -> None:
    long_id = "a" * 500
    url = nudge_url(long_id)
    assert url == f"https://evertold.example.com/write?prompt={long_id}"


def test_unsubscribe_url_does_not_escape_the_token() -> None:
    """The token rides raw in the fragment (see links.py's docstring on why it's never
    logged), but that also means it is never percent-encoded. A token containing '#'
    would itself inject an extra fragment delimiter — real tokens are opaque hex/base64url
    and never contain one, but nothing in this function enforces that, so pin the current
    (unescaped) behavior down explicitly rather than leaving it as an implicit assumption."""
    url = unsubscribe_url("tok#with#hash", "digest")
    assert url == "https://evertold.example.com/unsubscribe?kind=digest#tok#with#hash"


def test_unsubscribe_url_empty_token() -> None:
    url = unsubscribe_url("", "digest")
    assert url == "https://evertold.example.com/unsubscribe?kind=digest#"


def test_unsubscribe_url_escapes_the_kind() -> None:
    url = unsubscribe_url("tok-1", "some kind/x")
    assert url == "https://evertold.example.com/unsubscribe?kind=some%20kind%2Fx#tok-1"
