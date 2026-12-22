"""Explicit builders for test graphs. No factory library — these stay readable on purpose."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.passwords import hash_password
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import (
    Attachment,
    AttachmentKind,
    Audience,
    AudienceMember,
    DeviceSession,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    LifeFact,
    LifeFactKind,
    LifeFactStatus,
    LinkPurpose,
    LinkToken,
    Person,
    Prompt,
    PromptSource,
    PromptState,
    PromptVisibility,
    Reaction,
    Relation,
    ReservoirPrompt,
    Visibility,
)
from evertold.models.base import new_id, utcnow

# Long enough to satisfy the bootstrap minimum; shared so tests and helpers agree.
STEWARD_PASSWORD = "correct-horse-battery"
SETUP_CODE = "TEST-SETUP-CODE"


def make_person(session: Session, *, name: str = "P", steward: bool = False) -> Person:
    person = Person(display_name=name, is_steward=steward)
    session.add(person)
    session.commit()
    return person


def make_link_payload(
    session: Session, person: Person, *, purpose: LinkPurpose = LinkPurpose.claim
) -> dict[str, Any]:
    """A link email job payload backed by a real emailable `LinkToken` — the URL is re-derived
    at send time, so a literal URL no longer works."""
    from evertold.auth.links import issue_link

    issued = issue_link(session, person=person, purpose=purpose, created_by=person, emailable=True)
    return {"purpose": purpose.value, "link_token_id": issued.token.id, "journaler": "Mary"}


def make_steward(
    session: Session, *, name: str = "Sam", password: str = "correct-horse-battery"
) -> Person:
    """A Steward with a real argon2 hash, so password login can be exercised end to end."""
    person = Person(display_name=name, is_steward=True, password_hash=hash_password(password))
    session.add(person)
    session.commit()
    return person


def make_journal(session: Session, journaler: Person, *, title: str = "J") -> Journal:
    journal = Journal(journaler_person_id=journaler.id, title=title)
    session.add(journal)
    session.commit()
    return journal


def make_audience(
    session: Session,
    journal: Journal,
    members: Sequence[Person],
    *,
    name: str = "A",
    default: bool = False,
) -> Audience:
    """Create an audience with members, optionally making it the journal's default."""
    audience = Audience(journal_id=journal.id, name=name)
    session.add(audience)
    session.flush()
    session.add_all(
        [AudienceMember(audience_id=audience.id, person_id=member.id) for member in members]
    )
    if default:
        journal.default_audience_id = audience.id
    session.commit()
    return audience


def make_grant(
    session: Session, journal: Journal, person: Person, *, role: GrantRole = GrantRole.viewer
) -> Grant:
    grant = Grant(journal_id=journal.id, person_id=person.id, role=role)
    session.add(grant)
    session.commit()
    return grant


def make_entry(
    session: Session,
    journal: Journal,
    *,
    status: EntryStatus = EntryStatus.published,
    visibility: Visibility = Visibility.standing,
    title: str | None = None,
    body: str = "hello",
) -> Entry:
    entry = Entry(
        journal_id=journal.id, status=status, visibility=visibility, title=title, body=body
    )
    session.add(entry)
    session.commit()
    return entry


def make_reservoir_prompt(
    session: Session,
    *,
    id: str = "res-test-0001",
    text: str = "A test question?",
    category: str = "childhood",
    era_min_age: int | None = None,
    era_max_age: int | None = None,
    requires_facts: list[Any] | None = None,
) -> ReservoirPrompt:
    """A global seed prompt with a fixed id, so no-repeat draw tests can pin which was used.

    `requires_facts` defaults to empty (drawable); pass a non-empty list, or a `{token}` in
    `text`, to build a variable-bearing prompt the draw must skip until phase 7.
    """
    reservoir = ReservoirPrompt(
        id=id,
        text=text,
        category=category,
        era_min_age=era_min_age,
        era_max_age=era_max_age,
        requires_facts=requires_facts if requires_facts is not None else [],
    )
    session.add(reservoir)
    session.commit()
    return reservoir


def make_prompt(
    session: Session,
    journal: Journal,
    *,
    source: PromptSource = PromptSource.custom,
    state: PromptState = PromptState.pile,
    template_text: str = "Your question?",
    rendered_text: str | None = None,
    category: str | None = None,
    position: int = 0,
    reservoir_prompt_id: str | None = None,
    author_person_id: str | None = None,
    offered_at: datetime | None = None,
    snooze_until: datetime | None = None,
    visibility: PromptVisibility = PromptVisibility.private,
    telling_group_id: str | None = None,
) -> Prompt:
    """A journal-scoped prompt in any state. `rendered_text` mirrors `template_text` by default.

    `offered_at` / `snooze_until` are exposed so tests can build a live `offered` question or a
    past-due snooze without reaching past the factory into the row afterwards.
    """
    prompt = Prompt(
        journal_id=journal.id,
        source=source,
        state=state,
        template_text=template_text,
        rendered_text=rendered_text if rendered_text is not None else template_text,
        category=category,
        position=position,
        reservoir_prompt_id=reservoir_prompt_id,
        author_person_id=author_person_id,
        offered_at=offered_at,
        snooze_until=snooze_until,
        visibility=visibility,
        telling_group_id=telling_group_id,
    )
    session.add(prompt)
    session.commit()
    return prompt


def make_life_fact(
    session: Session,
    journal: Journal,
    *,
    kind: LifeFactKind = LifeFactKind.person,
    name: str = "Someone",
    role: str | None = None,
    relation: Relation | None = None,
    birth_year: int | None = None,
    status: LifeFactStatus = LifeFactStatus.confirmed,
    suggested_by: Person | None = None,
) -> LifeFact:
    """A journal-scoped life fact in any status. Seeds the row directly so a test can pin a
    `suggested` fact (the Viewer-suggest path) without walking the whole grant flow."""
    fact = LifeFact(
        journal_id=journal.id,
        kind=kind,
        name=name,
        role=role,
        relation=relation,
        birth_year=birth_year,
        status=status,
        suggested_by_person_id=suggested_by.id if suggested_by is not None else None,
    )
    session.add(fact)
    session.commit()
    return fact


def make_attachment(
    session: Session,
    entry: Entry,
    *,
    kind: AttachmentKind = AttachmentKind.photo,
    sha256: str = "a" * 64,
    mime: str = "image/jpeg",
    size_bytes: int = 1024,
    original_filename: str | None = "photo.jpg",
    caption: str | None = None,
    position: int = 0,
) -> Attachment:
    """An attachment row. The blob is NOT written — tests that need one call
    `blobs.put_bytes` themselves, so a metadata-only test never touches the filesystem."""
    attachment = Attachment(
        entry_id=entry.id,
        kind=kind,
        sha256=sha256,
        mime=mime,
        size_bytes=size_bytes,
        original_filename=original_filename,
        caption=caption,
        position=position,
    )
    session.add(attachment)
    session.flush()
    return attachment


def make_reaction(session: Session, entry: Entry, person: Person, *, emoji: str = "❤️") -> Reaction:
    """One live reaction. `emoji` defaults to the curated heart so `.label` is never None."""
    reaction = Reaction(entry_id=entry.id, person_id=person.id, emoji=emoji)
    session.add(reaction)
    session.commit()
    return reaction


def share_entry(
    session: Session,
    entry: Entry,
    *,
    audience: Audience | None = None,
    person: Person | None = None,
) -> EntryShare:
    """Share an entry with exactly one target (the entry_share_xor CHECK enforces this)."""
    share = EntryShare(
        entry_id=entry.id,
        audience_id=audience.id if audience is not None else None,
        person_id=person.id if person is not None else None,
    )
    session.add(share)
    session.commit()
    return share


def make_link(
    session: Session,
    person: Person,
    *,
    purpose: LinkPurpose = LinkPurpose.claim,
    created_by: Person | None = None,
    expires_in_days: float = 14,
    used: bool = False,
    grant_payload: dict[str, Any] | None = None,
) -> tuple[LinkToken, str]:
    """Create a link with a known raw token.

    Returns `(row, raw_token)` — the only place a test learns a raw link token, mirroring
    how `login_as()` handles session tokens.
    """
    raw_token = f"link-{new_id()}"
    token = LinkToken(
        person_id=person.id,
        token_hash=hash_token(raw_token),
        purpose=purpose,
        grant_payload=grant_payload or {},
        expires_at=utcnow() + timedelta(days=expires_in_days),
        used_at=utcnow() if used else None,
        created_by=(created_by or person).id,
    )
    session.add(token)
    session.commit()
    return token, raw_token


def steward_client(client: TestClient, *, name: str = "Sam", password: str = STEWARD_PASSWORD):
    """Bootstrap a Steward through the real endpoint and leave `client` signed in.

    Admin tests exercise the production path this way rather than hand-building a Person
    and a DeviceSession row.
    """
    response = client.post(
        "/api/auth/bootstrap",
        json={"display_name": name, "password": password, "setup_code": SETUP_CODE},
    )
    response.raise_for_status()
    return response.json()


def login_as(
    client: TestClient, session: Session, person: Person, *, token: str | None = None
) -> str:
    """Give `person` a device session and put its raw token on the client's cookie jar.

    Returns the raw token; only its hash is ever stored, so this is the sole place a test
    can learn it. Re-entrant: signing the same person back in (as tests that switch
    between people do) reuses their existing session rather than colliding on the unique
    token hash.
    """
    raw_token = token or f"tok-{person.id}"
    token_hash = hash_token(raw_token)
    existing = session.execute(
        select(DeviceSession).where(DeviceSession.token_hash == token_hash)
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            DeviceSession(
                person_id=person.id,
                token_hash=token_hash,
                label="test device",
                # Explicit, so a freshly built test session is never accidentally sitting
                # outside its expiry window before the test has done anything.
                last_seen_at=utcnow(),
            )
        )
        session.commit()
    client.cookies.set(get_settings().session_cookie_name, raw_token)
    return raw_token
