"""Life-fact domain service: journaler CRUD, Viewer suggest, and confirm.

Pure functions over a `Session`, no HTTP — exactly the shape of `journals/service.py` and
`prompts/service.py`, and for the same reason: the REST routers *and* phase 4's sync push
path both call these, so the rules (journaler-only writes, the singleton-role upsert, the
suggest/confirm authority split, no hard deletes) live here rather than in a router where
sync would skip them.

A `role` (self | hometown) is a singleton slot, enforced here rather than by a database CHECK:
one live holder per role per journal, and a re-answer corrects the existing row rather than
minting a second one. Viewer suggestions land as ordinary `suggested` rows so they sync and
soft-delete like everything else; `prompts.facts.build_context` already excludes them, so a
well-meant guess never rewrites what an elder is asked. Confirming is a plain status flip.
"""

import logging
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import (
    ConflictStateError,
    InvalidShareTargetError,
    NotFoundError,
    _has_grant,
    _require_journaler,
)
from evertold.models import Journal, LifeFact, LifeFactKind, LifeFactStatus, Relation
from evertold.prompts import agemath
from evertold.prompts import facts as fact_context
from evertold.prompts.facts import ROLE_HOMETOWN, ROLE_SELF
from evertold.sync.revision import restore, soft_delete

logger = logging.getLogger(__name__)

# The only roles a fact may claim. Enforced in the service, not by a CHECK constraint, so a
# future singleton slot ("first_school", say) needs no SQLite table rebuild.
LEGAL_ROLES: frozenset[str] = frozenset({ROLE_SELF, ROLE_HOMETOWN})

# Fields `update_fact` may touch. `status`, the trash flag, and suggest/confirm each have
# their own function because they carry rules a blind field-merge would skip.
_PATCHABLE_FIELDS: frozenset[str] = frozenset(
    {
        "kind",
        "name",
        "role",
        "relation",
        "birth_year",
        "death_year",
        "start_year",
        "end_year",
        "details",
    }
)


def _display_key(fact: LifeFact) -> tuple[Any, ...]:
    """Role holders first, then by relation, then the phase-1 fact sort key.

    Reuses `prompts.facts._sort_key` for the tail so a display list and a fan-out queue agree
    on how two members with the same relation order.
    """
    return (
        0 if fact.role else 1,
        fact.role or "",
        fact.relation.value if fact.relation is not None else "",
        *fact_context._sort_key(fact),
    )


def _validate_fact(
    *,
    role: str | None,
    name: str,
    birth_year: int | None,
    death_year: int | None,
    start_year: int | None,
    end_year: int | None,
) -> None:
    """Shared guard for every fact write. `name` must already be stripped.

    Years are sanity-checked, never clamped: a clamp would invent a fact an elder never gave.

    Every year field gets the same window, not just `birth_year`. The REST schemas already
    bound all four (`LifeFactCreate`/`LifeFactPatch`, ge=1800 le=3000), but the sync push path
    reaches this function without them — it coerces a year to an int and stops — so a queued
    op could otherwise store `death_year = 99999` and hand the era maths nonsense to reason
    about. `is_plausible_birth_year` is named for its first caller; the window it applies is
    generic.
    """
    if role is not None and role not in LEGAL_ROLES:
        raise ConflictStateError("We don't know what to do with that kind of detail.")
    if not name:
        raise ConflictStateError("A detail needs a name.")
    for year in (birth_year, death_year, start_year, end_year):
        if year is not None and not agemath.is_plausible_birth_year(year):
            raise ConflictStateError("That year doesn't look right — please check it.")
    if death_year is not None and birth_year is not None and death_year < birth_year:
        raise ConflictStateError("Those years are the wrong way round.")
    if end_year is not None and start_year is not None and end_year < start_year:
        raise ConflictStateError("Those years are the wrong way round.")


def _require_reader(session: Session, person_id: str, journal_id: str) -> Journal:
    """The journaler *or* anyone holding a grant on this journal may see it.

    Someone with neither gets `NotFoundError`, not 403 — the same "invisible looks
    nonexistent" rule entry reads use, so a stranger cannot probe which journal ids are real
    by watching a suggest call 403 instead of 404.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    if journal.journaler_person_id == person_id:
        return journal
    if _has_grant(session, journal_id, person_id):
        return journal
    raise NotFoundError("We couldn't find that journal.")


def list_facts(
    session: Session, journal_id: str, *, include_suggested: bool = True
) -> list[LifeFact]:
    """Every live fact in a journal, ordered by role then relation then the sort key.

    System function: no guard, callers guard. `include_suggested=False` drops a Viewer's
    unconfirmed proposals — the caller `confirmed_facts` uses that to feed the engine.
    """
    query = sa.select(LifeFact).where(
        LifeFact.journal_id == journal_id, LifeFact.deleted_at.is_(None)
    )
    if not include_suggested:
        query = query.where(LifeFact.status == LifeFactStatus.confirmed)
    facts = list(session.execute(query).scalars())
    return sorted(facts, key=_display_key)


def confirmed_facts(session: Session, journal_id: str) -> list[LifeFact]:
    """Only what may personalize a prompt. The single input to `prompts.facts.build_context`."""
    return list_facts(session, journal_id, include_suggested=False)


def journal_for_fact(session: Session, fact_id: str) -> Journal:
    """Resolve the journal a fact belongs to — the way in for a per-fact route.

    Mirrors `prompts.service.journal_for_prompt`: the per-fact REST routes (journaler and
    Steward alike) resolve the journal from the row rather than trusting a path parameter, and
    an unknown fact id is the same plain-language NotFound the guarded path gives.
    """
    fact = session.get(LifeFact, fact_id)
    if fact is None:
        raise NotFoundError("We couldn't find that detail.")
    journal = session.get(Journal, fact.journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that detail.")
    return journal


def get_fact(
    session: Session,
    person_id: str,
    journal_id: str,
    fact_id: str,
    *,
    allow_trashed: bool = False,
) -> LifeFact:
    """Guard the caller writes this journal, then load a fact that belongs to it.

    An unknown id and a fact living in another journal are the same NotFound outcome, exactly
    as `prompts.service._require_prompt` does — telling them apart would leak fact ids. A
    trashed fact is rejected for mutation unless `allow_trashed` (trash/restore/dismiss).
    """
    _require_journaler(session, person_id, journal_id)
    fact = session.get(LifeFact, fact_id)
    if fact is None or fact.journal_id != journal_id:
        raise NotFoundError("We couldn't find that detail.")
    if fact.deleted_at is not None and not allow_trashed:
        raise ConflictStateError("This detail is in the trash — restore it first.")
    return fact


def _confirmed_role_holder(
    session: Session, journal_id: str, role: str, *, excluding_id: str | None = None
) -> LifeFact | None:
    """The one live, confirmed fact holding `role` in this journal, or None.

    "One live *confirmed* holder per role" is the singleton rule, and it is why a Viewer's
    `suggested` fact is deliberately excluded: a proposal does not occupy the slot, so it can
    neither block a Journaler's own upsert nor be silently overwritten by one. `excluding_id`
    lets a caller ask "is this role taken by *someone else*" when re-roling a specific fact.
    """
    query = sa.select(LifeFact).where(
        LifeFact.journal_id == journal_id,
        LifeFact.role == role,
        LifeFact.deleted_at.is_(None),
        LifeFact.status == LifeFactStatus.confirmed,
    )
    if excluding_id is not None:
        query = query.where(LifeFact.id != excluding_id)
    return session.execute(
        query.order_by(LifeFact.created_at, LifeFact.id).limit(1)
    ).scalar_one_or_none()


def _resolve_upsert_target(
    session: Session, journal_id: str, *, role: str | None, fact_id: str | None
) -> LifeFact | None:
    """Find the row an upsert should update, or None to create a fresh one.

    A `role` is a singleton: if a live confirmed fact already holds it in this journal, that
    row is the target and any different `fact_id` is ignored (and logged) — a Steward
    re-answering "When were you born?" is correcting, not creating a second `self`. Otherwise a
    supplied `fact_id` (phase 4's client-minted id) reuses that row when it belongs to this
    journal.
    """
    if role is not None:
        existing = _confirmed_role_holder(session, journal_id, role)
        if existing is not None:
            if fact_id is not None and fact_id != existing.id:
                logger.info(
                    "Ignoring fact_id %s: role %s already held by %s in journal %s",
                    fact_id,
                    role,
                    existing.id,
                    journal_id,
                )
            return existing

    if fact_id is not None:
        target = session.get(LifeFact, fact_id)
        if target is not None and target.journal_id == journal_id:
            return target
    return None


def upsert_fact(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    kind: LifeFactKind,
    name: str,
    role: str | None = None,
    relation: Relation | None = None,
    birth_year: int | None = None,
    death_year: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    details: dict[str, Any] | None = None,
    fact_id: str | None = None,
    status: LifeFactStatus = LifeFactStatus.confirmed,
    suggested_by_person_id: str | None = None,
) -> LifeFact:
    """Create or correct a life fact. Journaler-only; the singleton `role` upserts in place."""
    _require_journaler(session, person_id, journal_id)
    clean_name = name.strip()
    _validate_fact(
        role=role,
        name=clean_name,
        birth_year=birth_year,
        death_year=death_year,
        start_year=start_year,
        end_year=end_year,
    )

    target = _resolve_upsert_target(session, journal_id, role=role, fact_id=fact_id)
    created = target is None
    if target is None:
        target = LifeFact(**({"id": fact_id} if fact_id is not None else {}), journal_id=journal_id)
        session.add(target)

    target.kind = kind
    target.name = clean_name
    target.role = role
    target.relation = relation
    target.birth_year = birth_year
    target.death_year = death_year
    target.start_year = start_year
    target.end_year = end_year
    target.details = details if details is not None else {}
    target.status = status
    target.suggested_by_person_id = suggested_by_person_id
    session.commit()
    logger.info(
        "%s life fact %s in journal %s (role=%s, status=%s)",
        "Created" if created else "Updated",
        target.id,
        journal_id,
        role,
        status,
    )
    return target


def update_fact(
    session: Session, person_id: str, journal_id: str, fact_id: str, *, fields: dict[str, Any]
) -> LifeFact:
    """Apply only the fields the caller actually sent (set-only, like `journals.update_entry`).

    An omitted key means "leave alone", never "set to null". `fields` is validated against the
    merged result so a patch that only changes `death_year` still catches a wrong-way-round pair.
    """
    fact = get_fact(session, person_id, journal_id, fact_id)
    unknown = set(fields) - _PATCHABLE_FIELDS
    if unknown:
        # The schema should have rejected these; failing loudly beats writing them.
        raise InvalidShareTargetError(f"Unknown fields: {', '.join(sorted(unknown))}")

    if "name" in fields and fields["name"] is not None:
        fields = {**fields, "name": fields["name"].strip()}

    def _merged(attr: str) -> Any:  # noqa: ANN401 -- patch value merged from `dict[str, Any]` fields with heterogeneous model attrs
        return fields[attr] if attr in fields else getattr(fact, attr)

    merged_role = _merged("role")
    _validate_fact(
        role=merged_role,
        name=_merged("name"),
        birth_year=_merged("birth_year"),
        death_year=_merged("death_year"),
        start_year=_merged("start_year"),
        end_year=_merged("end_year"),
    )
    # A patch that hands this fact a singleton role must honour "one live confirmed holder per
    # role" just as `upsert_fact` does — otherwise `PATCH {"role": "self"}` on an unrelated
    # fact would mint a second `self`. Refuse rather than silently steal or duplicate the slot.
    if (
        merged_role is not None
        and "role" in fields
        and _confirmed_role_holder(session, journal_id, merged_role, excluding_id=fact.id)
        is not None
    ):
        raise ConflictStateError("There's already one of those on file — remove it first.")

    for attr, value in fields.items():
        setattr(fact, attr, value)
    session.commit()
    logger.info("Updated life fact %s (fields=%s)", fact.id, sorted(fields))
    return fact


def trash_fact(session: Session, person_id: str, journal_id: str, fact_id: str) -> LifeFact:
    """Soft delete into the 30-day trash. Idempotent, never a hard delete."""
    fact = get_fact(session, person_id, journal_id, fact_id, allow_trashed=True)
    if fact.deleted_at is None:
        soft_delete(fact)
        session.commit()
        logger.info("Trashed life fact %s", fact.id)
    return fact


def restore_fact(session: Session, person_id: str, journal_id: str, fact_id: str) -> LifeFact:
    """Restore a fact from the trash. Idempotent."""
    fact = get_fact(session, person_id, journal_id, fact_id, allow_trashed=True)
    if fact.deleted_at is not None:
        restore(fact)
        session.commit()
        logger.info("Restored life fact %s", fact.id)
    return fact


def suggest_fact(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    kind: LifeFactKind,
    name: str,
    relation: Relation | None = None,
    role: str | None = None,
    birth_year: int | None = None,
    fact_id: str | None = None,
) -> LifeFact:
    """A Viewer proposes a fact. Requires a grant on this journal, NOT journaler rights.

    Lands as an ordinary `suggested` row: it syncs and soft-deletes like everything else, and
    `build_context` excludes it, so nothing an elder is asked changes until someone confirms.
    """
    _require_reader(session, person_id, journal_id)
    clean_name = name.strip()
    _validate_fact(
        role=role,
        name=clean_name,
        birth_year=birth_year,
        death_year=None,
        start_year=None,
        end_year=None,
    )
    fact = LifeFact(
        **({"id": fact_id} if fact_id is not None else {}),
        journal_id=journal_id,
        kind=kind,
        name=clean_name,
        relation=relation,
        role=role,
        birth_year=birth_year,
        status=LifeFactStatus.suggested,
        suggested_by_person_id=person_id,
    )
    session.add(fact)
    session.commit()
    logger.info("Person %s suggested life fact %s for journal %s", person_id, fact.id, journal_id)
    return fact


def confirm_fact(session: Session, person_id: str, journal_id: str, fact_id: str) -> LifeFact:
    """Journaler or Steward turns a suggestion into a fact. Idempotent.

    Only the status flips: `suggested_by_person_id` is kept so the Steward can still see the
    fact came from a family member. Re-confirming an already-confirmed fact burns no rev.

    Confirming a suggestion that claims a singleton `role` would create a second live holder
    (a suggestion is not a holder until confirmed), so it is refused when the slot is already
    taken — the confirmer removes the existing fact first, exactly as an upsert would force.
    """
    fact = get_fact(session, person_id, journal_id, fact_id)
    if fact.status is not LifeFactStatus.confirmed:
        if (
            fact.role is not None
            and _confirmed_role_holder(session, journal_id, fact.role, excluding_id=fact.id)
            is not None
        ):
            raise ConflictStateError("There's already one of those on file — remove it first.")
        fact.status = LifeFactStatus.confirmed
        session.commit()
        logger.info("Confirmed life fact %s in journal %s", fact.id, journal_id)
    return fact


def dismiss_suggestion(session: Session, person_id: str, journal_id: str, fact_id: str) -> LifeFact:
    """Soft-delete an unconfirmed suggestion.

    Refuses a confirmed fact (`ConflictStateError`) so "no thanks" can never quietly bin a
    real fact — dismissing is only for a suggestion. Idempotent on an already-trashed row.
    """
    fact = get_fact(session, person_id, journal_id, fact_id, allow_trashed=True)
    if fact.status is LifeFactStatus.confirmed:
        raise ConflictStateError("That's a confirmed detail, not a suggestion.")
    if fact.deleted_at is None:
        soft_delete(fact)
        session.commit()
        logger.info("Dismissed suggested life fact %s", fact.id)
    return fact
