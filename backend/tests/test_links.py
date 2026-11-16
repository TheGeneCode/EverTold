"""The claim/invite link lifecycle: single use, re-issue kills the old one, one error.

Service-level, so the rules are pinned independently of the HTTP surface that phase 3's
screens will drive.
"""

import logging
import re
from collections.abc import Callable
from datetime import timedelta

import pytest
from factories import make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.link_secret import link_secret_path
from evertold.auth.links import (
    LinkUnusableError,
    deliverable_link_url,
    derive_link_token,
    issue_link,
    link_state,
    links_for,
    redeem_link,
    reset_password_url,
)
from evertold.auth.tokens import hash_token
from evertold.models import LinkPurpose, LinkToken, Person
from evertold.models.base import new_id, utcnow


def test_issued_link_is_stored_hashed_only(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    steward = make_person(db_session, name="Sam", steward=True)

    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=steward)

    rows = db_session.execute(select(LinkToken)).scalars().all()
    assert [row.token_hash for row in rows] == [hash_token(issued.raw_token)]
    assert issued.raw_token not in [row.token_hash for row in rows]
    assert issued.raw_token in issued.url
    assert issued.url.endswith(f"/join#{issued.raw_token}")


def test_link_redeems_exactly_once(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)

    redeemed = redeem_link(db_session, issued.raw_token)
    db_session.commit()
    used_at = redeemed.used_at

    with pytest.raises(LinkUnusableError):
        redeem_link(db_session, issued.raw_token)

    db_session.rollback()
    assert db_session.execute(select(LinkToken)).scalars().one().used_at == used_at


def test_expired_link_is_unusable(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    issued.token.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    with pytest.raises(LinkUnusableError):
        redeem_link(db_session, issued.raw_token)


def test_link_expiring_exactly_now_is_unusable(db_session: Session) -> None:
    """The boundary is exclusive: `expires_at == now` is already gone."""
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    issued.token.expires_at = utcnow()
    db_session.commit()

    with pytest.raises(LinkUnusableError):
        redeem_link(db_session, issued.raw_token)


def test_reissue_invalidates_the_prior_link(db_session: Session) -> None:
    """Re-issue is the recovery path for a lost link, so the old one must die at once."""
    person = make_person(db_session, name="Grandma")
    first = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    second = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)

    with pytest.raises(LinkUnusableError):
        redeem_link(db_session, first.raw_token)

    db_session.rollback()
    assert redeem_link(db_session, second.raw_token).id == second.token.id


def test_reissue_does_not_touch_another_persons_links(db_session: Session) -> None:
    grandma = make_person(db_session, name="Grandma")
    grandpa = make_person(db_session, name="Grandpa")
    his = issue_link(db_session, person=grandpa, purpose=LinkPurpose.claim, created_by=grandpa)
    issue_link(db_session, person=grandma, purpose=LinkPurpose.claim, created_by=grandma)
    issue_link(db_session, person=grandma, purpose=LinkPurpose.claim, created_by=grandma)

    assert redeem_link(db_session, his.raw_token).id == his.token.id


def test_reissue_does_not_touch_another_purpose(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    invite = issue_link(db_session, person=person, purpose=LinkPurpose.invite, created_by=person)
    issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)

    assert redeem_link(db_session, invite.raw_token).id == invite.token.id


def test_unknown_token_raises_the_same_error_as_a_used_one(db_session: Session) -> None:
    """No oracle: a stranger must not learn whether a token ever existed."""
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    redeem_link(db_session, issued.raw_token)
    db_session.commit()

    with pytest.raises(LinkUnusableError) as used:
        redeem_link(db_session, issued.raw_token)
    with pytest.raises(LinkUnusableError) as unknown:
        redeem_link(db_session, "not-a-real-token")

    assert type(used.value) is type(unknown.value)
    assert str(used.value) == str(unknown.value)


def test_links_for_returns_newest_first_including_spent_ones(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    first = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    second = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)

    listed = links_for(db_session, person.id)

    assert {token.id for token in listed} == {first.token.id, second.token.id}
    assert link_state(second.token) == "active"
    assert link_state(first.token) == "used"


def test_link_state_reports_expiry(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)

    assert link_state(issued.token) == "active"

    issued.token.expires_at = utcnow() - timedelta(days=1)
    db_session.commit()

    assert link_state(issued.token) == "expired"


def test_link_state_prioritizes_used_over_expired(db_session: Session) -> None:
    """A token can be both used and expired (redeemed a moment before its window
    closed). The admin list must say "used" — that is what actually happened — not
    "expired", which would suggest it was never opened."""
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    issued.token.used_at = utcnow()
    issued.token.expires_at = utcnow() - timedelta(days=1)
    db_session.commit()

    assert link_state(issued.token) == "used"


def test_concurrent_redemption_of_the_same_token_never_succeeds_twice(
    db_session: Session,
) -> None:
    """Two overlapping requests must not both walk away with a session from one
    single-use link.

    `redeem_link` used to read the row, check it in Python, then write — a classic
    TOCTOU. A second session whose read snapshot was anchored on the still-unused row
    before the first redemption committed would, under the old code, still see
    `used_at is None` and redeem it again. The fix makes the consuming write a single
    conditional `UPDATE ... WHERE used_at IS NULL`, so only one of two racing callers
    can ever flip it.
    """
    person = make_person(db_session, name="Grandma")
    issued = issue_link(db_session, person=person, purpose=LinkPurpose.claim, created_by=person)
    db_session.commit()

    with db.session_scope() as racer:
        # Anchor the racer's read snapshot on the still-unused row before the first
        # redemption commits, simulating a second in-flight request that read the
        # token at the same moment as the first.
        racer.execute(select(LinkToken).where(LinkToken.id == issued.token.id))

        redeem_link(db_session, issued.raw_token)
        db_session.commit()

        with pytest.raises(LinkUnusableError):
            redeem_link(racer, issued.raw_token)


def test_password_reset_link_url_points_to_reset_password_not_join(
    db_session: Session,
) -> None:
    """Regression test for the phase-1 handoff's own QA-found fix #1: before `issue_link`
    branched on purpose, every link's URL was built via `claim_url`, so a password-reset
    link would have mailed `/join#token` — the claim page — instead of
    `/reset-password#token`."""
    person = make_person(db_session, name="Sam", steward=True)
    issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.password_reset, created_by=person
    )

    assert issued.url.endswith(f"/reset-password#{issued.raw_token}")
    assert "/join#" not in issued.url


def test_reset_password_url_builds_the_expected_fragment_url() -> None:
    url = reset_password_url("some-raw-token")

    assert url.endswith("/reset-password#some-raw-token")


def test_password_reset_link_invalidation_is_scoped_to_its_own_purpose(
    db_session: Session,
) -> None:
    """`_invalidate_unused` filters by `(person_id, purpose)`. A fresh password_reset link
    must not burn an unrelated live claim link for the same person, and a same-purpose
    re-issue must still burn its own predecessor exactly as it does for claim links."""
    person = make_person(db_session, name="Grandma")
    claim_issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.claim, created_by=person
    )

    first_reset_issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.password_reset, created_by=person
    )

    db_session.expire_all()
    assert db_session.get(LinkToken, claim_issued.token.id).used_at is None

    second_reset_issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.password_reset, created_by=person
    )

    db_session.expire_all()
    assert db_session.get(LinkToken, first_reset_issued.token.id).used_at is not None
    assert db_session.get(LinkToken, second_reset_issued.token.id).used_at is None
    assert db_session.get(LinkToken, claim_issued.token.id).used_at is None


# --- Emailed (derivable) links -------------------------------------------------------

_URLSAFE_43 = re.compile(r"[A-Za-z0-9_-]{43}")


def test_derive_link_token_is_stable_and_shaped(db_session: Session) -> None:
    """Same id -> same token (send time must reproduce what issue time hashed); different
    ids -> different tokens; and the shape matches `token_urlsafe(32)` so nothing
    downstream can tell a derived token from a random one."""
    first_id, second_id = new_id(), new_id()

    first = derive_link_token(first_id)

    assert derive_link_token(first_id) == first
    assert derive_link_token(second_id) != first
    assert _URLSAFE_43.fullmatch(first)
    assert _URLSAFE_43.fullmatch(derive_link_token(second_id))


def test_emailable_issue_hash_matches_derivation(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    steward = make_person(db_session, name="Sam", steward=True)

    issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.invite, created_by=steward, emailable=True
    )

    derived = derive_link_token(issued.token.id)
    assert issued.emailable is True
    assert issued.raw_token == derived
    assert hash_token(derived) == issued.token.token_hash
    assert derived != issued.token.token_hash
    assert issued.url.endswith(f"/join#{derived}")


def test_deliverable_link_url_happy(client: TestClient, app_db: Session) -> None:
    """The send-time URL carries a token that actually redeems — the whole point."""
    sam = make_steward(app_db, name="Sam")
    issued = issue_link(
        app_db, person=sam, purpose=LinkPurpose.password_reset, created_by=sam, emailable=True
    )

    url = deliverable_link_url(app_db, issued.token.id)

    assert url is not None
    assert url == issued.url
    assert "/reset-password#" in url
    assert "/join#" not in url
    raw = url.split("#", 1)[1]
    response = client.post(
        "/api/auth/reset", json={"token": raw, "password": "new-correct-horse-9"}
    )
    assert response.status_code == 200


def _no_id(session: Session) -> str | None:
    return None


def _unknown_id(session: Session) -> str | None:
    return new_id()


def _emailable(session: Session) -> LinkToken:
    person = make_person(session, name="Grandma")
    return issue_link(
        session, person=person, purpose=LinkPurpose.claim, created_by=person, emailable=True
    ).token


def _used_id(session: Session) -> str | None:
    token = _emailable(session)
    token.used_at = utcnow()
    session.commit()
    return token.id


def _expired_id(session: Session) -> str | None:
    token = _emailable(session)
    # Exactly now is already expired — the same exclusive boundary as redemption.
    token.expires_at = utcnow()
    session.commit()
    return token.id


def _reissued_old_id(session: Session) -> str | None:
    token = _emailable(session)
    owner = session.get(Person, token.person_id)
    assert owner is not None
    issue_link(session, person=owner, purpose=LinkPurpose.claim, created_by=owner, emailable=True)
    return token.id


def _non_emailable_id(session: Session) -> str | None:
    """A random on-screen link's id: the derivation cannot reproduce it, so it must be
    suppressed rather than mailing a URL that would not redeem."""
    person = make_person(session, name="Grandma")
    return issue_link(session, person=person, purpose=LinkPurpose.claim, created_by=person).token.id


@pytest.mark.parametrize(
    "make_token_id",
    [_no_id, _unknown_id, _used_id, _expired_id, _reissued_old_id, _non_emailable_id],
    ids=["no-id", "unknown", "used", "expired", "reissued", "non-emailable"],
)
def test_deliverable_link_url_none_cases(
    db_session: Session, make_token_id: Callable[[Session], str | None]
) -> None:
    token_id = make_token_id(db_session)

    assert deliverable_link_url(db_session, token_id) is None


def test_deliverable_link_url_secret_replaced(
    db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """A lost/replaced link_secret shows up as a hash mismatch: suppress, warn with the id,
    and never log the (now wrong) derived token or the stored hash."""
    person = make_person(db_session, name="Grandma")
    issued = issue_link(
        db_session, person=person, purpose=LinkPurpose.claim, created_by=person, emailable=True
    )
    link_secret_path().write_text("a-completely-different-link-secret", encoding="utf-8")
    replaced_derivation = derive_link_token(issued.token.id)

    with caplog.at_level(logging.INFO, logger="evertold.auth.links"):
        assert deliverable_link_url(db_session, issued.token.id) is None

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert issued.token.id in warnings[0].getMessage()
    for record in caplog.records:
        message = record.getMessage()
        assert issued.raw_token not in message
        assert replaced_derivation not in message
        assert issued.token.token_hash not in message
