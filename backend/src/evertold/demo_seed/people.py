"""Seed the demo cast: Steward, Journalers, Viewers, claim links, and device sessions.

Every row goes through the existing service layer so the invariants (default audience
set, `rev` stamping, grant/audience scoping) hold exactly as they do through the API.
Direct ORM construction is reserved for the three states the service layer has no door
for: an already-used link, an expired link, and an additional Steward.
"""

from datetime import timedelta

from sqlalchemy.orm import Session

from evertold.auth.links import issue_link
from evertold.auth.passwords import hash_password
from evertold.auth.sessions import create_device_session
from evertold.auth.tokens import hash_token
from evertold.demo_seed.personas import (
    DEMO_PASSWORD,
    JOURNALERS,
    STEWARD_EMAIL,
    STEWARD_MEMBERSHIPS,
    STEWARD_NAME,
    STEWARD_PHONE,
    VIEWERS,
    DemoWorld,
)
from evertold.journals.service import set_cadence
from evertold.models import Cadence, LinkPurpose, LinkToken, Person
from evertold.models.base import utcnow
from evertold.people.service import (
    create_audience,
    create_journaler,
    create_viewer,
    grant_viewer,
    list_audiences,
    rename_audience,
)

# The starter audience `create_journaler` makes for every journal is always named the
# same generic thing; this renames each journaler's to the name their persona spec's
# `memberships`/`extra_audiences` actually reference.
_STARTER_AUDIENCE_NAMES: dict[str, str] = {"marjorie": "Everyone", "harold": "Family"}


def seed_people(session: Session) -> DemoWorld:
    steward = Person(
        display_name=STEWARD_NAME,
        is_steward=True,
        email=STEWARD_EMAIL,
        phone=STEWARD_PHONE,
        password_hash=hash_password(DEMO_PASSWORD),
    )
    session.add(steward)
    session.flush()

    world = DemoWorld(
        steward_id=steward.id, person_ids={}, journal_ids={}, audience_ids={}, claim_urls={}
    )
    people_by_key: dict[str, Person] = {}

    for spec in JOURNALERS:
        person, journal = create_journaler(
            session,
            display_name=spec.display_name,
            email=spec.email,
            journal_title=spec.journal_title,
        )
        people_by_key[spec.key] = person
        world.person_ids[spec.key] = person.id
        world.journal_ids[spec.key] = journal.id

        starter = list_audiences(session, journal.id)[0]
        starter_name = _STARTER_AUDIENCE_NAMES[spec.key]
        rename_audience(session, audience_id=starter.id, name=starter_name)
        world.audience_ids[(spec.key, starter_name)] = starter.id

        for name in spec.extra_audiences:
            audience = create_audience(session, journal_id=journal.id, name=name)
            world.audience_ids[(spec.key, name)] = audience.id

        set_cadence(
            session,
            journal_id=journal.id,
            cadence=Cadence(spec.cadence),
            cadence_n=spec.cadence_n,
            timezone=spec.timezone,
        )

    for journaler_key, audience_names in STEWARD_MEMBERSHIPS.items():
        grant_viewer(
            session,
            journal_id=world.journal_ids[journaler_key],
            person_id=steward.id,
            audience_ids=[world.audience_ids[(journaler_key, name)] for name in audience_names],
        )

    for spec in VIEWERS:
        memberships = list(spec.memberships.items())
        first_journaler_key, first_audience_names = memberships[0]
        first_audience_ids = [
            world.audience_ids[(first_journaler_key, name)] for name in first_audience_names
        ]
        person = create_viewer(
            session,
            display_name=spec.display_name,
            email=spec.email,
            journal_id=world.journal_ids[first_journaler_key],
            audience_ids=first_audience_ids,
        )
        people_by_key[spec.key] = person
        world.person_ids[spec.key] = person.id

        for journaler_key, audience_names in memberships[1:]:
            audience_ids = [world.audience_ids[(journaler_key, name)] for name in audience_names]
            grant_viewer(
                session,
                journal_id=world.journal_ids[journaler_key],
                person_id=person.id,
                audience_ids=audience_ids,
            )
            session.commit()

    # Claim links must be issued before the hand-built historical links below: `issue_link`
    # invalidates a person's prior unused links, which would burn one we just hand-built.
    for key, person in people_by_key.items():
        issued = issue_link(session, person=person, purpose=LinkPurpose.claim, created_by=steward)
        world.claim_urls[key] = issued.url

    ruth = people_by_key["ruth"]
    dana = people_by_key["dana"]
    session.add_all(
        [
            LinkToken(
                person_id=ruth.id,
                token_hash=hash_token("demo-used-link"),
                purpose=LinkPurpose.claim,
                grant_payload={},
                expires_at=utcnow() + timedelta(days=14),
                used_at=utcnow() - timedelta(days=2),
                created_by=steward.id,
            ),
            LinkToken(
                person_id=dana.id,
                token_hash=hash_token("demo-expired-link"),
                purpose=LinkPurpose.claim,
                grant_payload={},
                expires_at=utcnow() - timedelta(days=1),
                used_at=None,
                created_by=steward.id,
            ),
        ]
    )
    session.commit()

    # Discard the raw tokens: the browser signs in through the claim links, and a printed
    # session token would be a second, confusing credential.
    create_device_session(session, people_by_key["marjorie"], label="Marjorie's iPad")
    create_device_session(session, ruth, label="Ruth's phone")

    return world
