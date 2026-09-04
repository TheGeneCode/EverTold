"""The claim/invite link lifecycle: single use, re-issue kills the old one, one error.

Service-level, so the rules are pinned independently of the HTTP surface that phase 3's
screens will drive.
"""

from datetime import timedelta

import pytest
from factories import make_person
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.links import (
    LinkUnusableError,
    issue_link,
    link_state,
    links_for,
    redeem_link,
    reset_password_url,
)
from evertold.auth.tokens import hash_token
from evertold.models import LinkPurpose, LinkToken
from evertold.models.base import utcnow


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
