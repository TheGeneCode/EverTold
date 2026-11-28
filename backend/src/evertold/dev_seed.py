"""Flag-gated development fixture: a Steward with a usable device session, a journal of
their own, and a starter set of life facts.

Exists only so API and personalization work can be exercised before MVP phase 3 ships real
claim/invite links and session creation, and before phase 8 ships a screen a Journaler can
use to enter life facts themselves. Guarded by `EVERTOLD_DEV_SEED`, which defaults to off.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.sessions import touch_session
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import (
    Audience,
    DeviceSession,
    Journal,
    LifeFact,
    LifeFactKind,
    Person,
    Relation,
)
from evertold.prompts.facts import ROLE_HOMETOWN, ROLE_SELF

logger = logging.getLogger(__name__)

DEV_STEWARD_NAME = "Dev Steward"
DEV_SESSION_LABEL = "dev fixture"
DEV_JOURNAL_TITLE = "Dev Steward's journal"
DEV_AUDIENCE_NAME = "Family"

# Mirrors `shared/template-cases.json`'s "full" golden case exactly, so every template
# variable ({name}, {hometown}, {spouse}, {ageIn …}, {each sibling}, …) has something to
# resolve against as soon as the fixture boots -- no fact-entry screen required.
_DEV_LIFE_FACTS: tuple[dict[str, object], ...] = (
    {"kind": LifeFactKind.person, "role": ROLE_SELF, "name": "Marjorie", "birth_year": 1942},
    {"kind": LifeFactKind.place, "role": ROLE_HOMETOWN, "name": "Dayton"},
    {
        "kind": LifeFactKind.person,
        "relation": Relation.spouse,
        "name": "Harold",
        "birth_year": 1940,
    },
    {"kind": LifeFactKind.person, "relation": Relation.sibling, "name": "Alan", "birth_year": 1938},
    {"kind": LifeFactKind.person, "relation": Relation.sibling, "name": "Ruth", "birth_year": 1944},
)


def ensure_dev_fixture(session: Session) -> None:
    """Idempotently create the dev Steward and device session, then ensure their journal
    and starter life facts exist too.

    The Steward half is keyed on the session's `token_hash`, so repeated boots reuse the
    existing rows rather than piling up duplicate Stewards. The journal/facts half is
    checked separately (keyed on the Steward's own id) rather than assumed to exist
    whenever the Steward does, so a dev database seeded by an older version of this file —
    back when it created only the Steward and session — gets backfilled instead of quietly
    staying without a journal forever.
    """
    settings = get_settings()
    # Settings refuses dev_seed without a token (config._dev_surfaces_refused_in_production),
    # so this only fires if a caller seeds while the flag is off.
    if settings.dev_session_token is None:
        raise RuntimeError("ensure_dev_fixture needs EVERTOLD_DEV_SESSION_TOKEN")
    token_hash = hash_token(settings.dev_session_token)

    existing = session.execute(
        select(DeviceSession).where(DeviceSession.token_hash == token_hash)
    ).scalar_one_or_none()
    if existing is not None:
        # The promise is a *live* session on every boot, not just a row: Steward sessions
        # expire on idle (steward_session_ttl_days), and a dev database left alone past
        # that would otherwise boot with the publicised cookie already dead. A revoked
        # session is a deliberate act and is left revoked.
        if existing.revoked_at is None:
            touch_session(session, existing)
        else:
            logger.warning("Dev fixture session %s is revoked; not reviving it", existing.id)
        steward = session.get(Person, existing.person_id)
        assert steward is not None  # the FK guarantees this
        _ensure_journal_and_facts(session, steward)
        return

    steward = Person(display_name=DEV_STEWARD_NAME, is_steward=True)
    session.add(steward)
    session.flush()
    session.add(DeviceSession(person_id=steward.id, token_hash=token_hash, label=DEV_SESSION_LABEL))
    _ensure_journal_and_facts(session, steward)


def _ensure_journal_and_facts(session: Session, steward: Person) -> None:
    """Create the dev Steward's own journal and starter life facts, unless they already
    exist for this Steward.

    The dev Steward doubles as their own Journaler (GLOSSARY.md: "roles are per-journal"),
    so the one seeded login can write entries, answer prompts, and exercise fan-out
    composition without a second person or session to juggle.
    """
    already_journaler = session.execute(
        select(Journal.id).where(Journal.journaler_person_id == steward.id)
    ).scalar_one_or_none()
    if already_journaler is not None:
        logger.info("Dev fixture already present (person_id=%s)", steward.id)
        return

    journal = Journal(journaler_person_id=steward.id, title=DEV_JOURNAL_TITLE)
    session.add(journal)
    session.flush()
    audience = Audience(journal_id=journal.id, name=DEV_AUDIENCE_NAME)
    session.add(audience)
    session.flush()
    journal.default_audience_id = audience.id

    session.add_all(LifeFact(journal_id=journal.id, **fields) for fields in _DEV_LIFE_FACTS)

    session.commit()
    logger.warning(
        "EVERTOLD_DEV_SEED is on — dev Steward %s now has a live device session, journal "
        "%s, and %d starter life facts",
        steward.id,
        journal.id,
        len(_DEV_LIFE_FACTS),
    )
