# Plan: Reactions — Phase 1: The reaction record

## Phase Context

Phase 1 of 7. Nothing about reactions exists yet. This phase builds the whole backend record:
the `Reaction` model and its migration, the module that decides what counts as an emoji and
what to call it in English, and the service that sets, clears and lists them. No API, no sync,
no UI — a later phase adds each.

Strategy index: `plans/entry-reactions/strategy-entry-reactions.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Sync columns every syncable table carries | `backend/src/evertold/models/base.py:72` (`SyncMixin`) |
| "Index names must match the migration exactly" | `backend/src/evertold/models/misc.py:96` (`EmailJob.__table_args__`) |
| A derived string surfaced as a property, not a column | `backend/src/evertold/models/entry.py:92` (`answered_prompt_text`), `models/prompt.py:72` (`author_display_name`) |
| `selectin` viewonly relationship for a display name | `backend/src/evertold/models/prompt.py:42` (`Prompt.author`) |
| Tombstone / restore, and why `restore`'s guard is load-bearing | `backend/src/evertold/sync/revision.py:56` |
| The visibility-checked entry fetch to guard on | `backend/src/evertold/journals/service.py:224` (`get_entry`) |
| Error types the sync push path already maps to `rejected` | `backend/src/evertold/journals/service.py:47-60` |
| A service that accepts a client-minted id | `backend/src/evertold/prompts/service.py::compose_question` (`prompt_id=`) |
| The additive migration to model on (naming, docstring style) | `backend/alembic/versions/d7e2a9c4b1f0_add_life_fact_role_status.py`, `b7e39f53c68e_add_person_notify_asked.py` |
| Test factories | `backend/tests/factories.py` (`make_person`, `make_journal`, `make_grant`, `make_entry`) |

## Approach

A reaction is one row per `(entry, person, emoji)` triple, protected by a UNIQUE index that
spans tombstones. That single decision drives the service: because a second row for a triple
that already has one cannot exist, "react again after un-reacting" is a **restore**, not an
insert — which is also what keeps the sync tombstone stream honest, since the same id
transitions live→tombstone→live and every client already knows how to apply that.

`emoji.py` is a stdlib-only leaf module doing two jobs that are the same question twice: does
this string contain *only* emoji (a free-text reaction field is a comment box with extra steps,
and comments are the thing this feature is defined against), and what is this emoji called in
words a Journaler can read. `models/reaction.py` imports it for the `label` property; that is
safe precisely because `emoji.py` imports nothing from `evertold`.

The Journaler is refused explicitly rather than filtered out. It reads as a rule ("you do not
react to your own memory") and it makes drafts and private entries unreactable by construction:
nobody but the writer can see them, and the writer is refused.

Considered and rejected: a `label` column (a migration for text that is recomputable, and the
curated names will improve — a stored label would freeze the worst version forever); one row
per person carrying a JSON list of emoji (the sync stream is per-row, and a list column makes
"Ruth removed one heart" an opaque whole-row rewrite); a hard delete on un-react (CLAUDE.md
forbids hard deletes and the mirror needs a tombstone to act on).

## Implementation Steps

### Step 1 — The emoji module

**Model:** opus — this function is the boundary that keeps this feature from becoming a comment
box, and the Unicode categories involved are exactly the kind of detail that passes a happy-path
test while admitting `"nice story"`.

Create `backend/src/evertold/reactions/__init__.py` (empty, matching
`backend/src/evertold/notifications/__init__.py`) and
`backend/src/evertold/reactions/emoji.py`:

```python
"""What counts as an emoji, and what to call it in a sentence.

Two jobs, one module, because they are the same question asked twice.

`is_emoji` is a *boundary*, not a convenience: `docs/FUTURE-IDEAS.md` keeps comments deferred
on purpose, and a reaction field that accepts "lovely story Nan" is a comment box that nobody
decided to build. Anything with a letter, a space or a full stop in it is refused.

`describe` exists because an 80-year-old should never be shown a symbol nobody has named for
them. Five curated names cover the defaults — `unicodedata.name("\\u2764")` is
`HEAVY BLACK HEART`, which is accurate and useless read aloud — and everything else falls back
to a cleaned-up Unicode name so an unexpected bicycle still becomes "a bicycle".

Imports nothing from `evertold`. That is deliberate: `models/reaction.py` imports this module
for its `label` property, and a leaf with no project imports cannot create a cycle.
"""

import unicodedata

#: A reaction longer than this is not an emoji, it is a message. Eight leaves room for the
#: longest realistic ZWJ sequence (a four-person family emoji is 7 codepoints with its joiners)
#: without leaving room for a sentence.
MAX_CODEPOINTS = 8

_ZWJ = "‍"
_VS15 = "︎"
_VS16 = "️"
_KEYCAP = "⃣"

#: Skin-tone modifiers (category Sk) and the tag characters flag sequences are built from.
_SKIN_TONES = frozenset(chr(cp) for cp in range(0x1F3FB, 0x1F400))
_TAGS = frozenset(chr(cp) for cp in range(0xE0020, 0xE0080))
_JOINERS = frozenset({_ZWJ, _VS15, _VS16, _KEYCAP}) | _SKIN_TONES | _TAGS

#: Only legal inside a keycap sequence ("1️⃣"), which is why they are gated on the
#: presence of the keycap character rather than allowed outright.
_KEYCAP_BASES = frozenset("0123456789#*")

#: Unicode general categories a pictograph can carry. `So` is the bulk of emoji; `Sk` covers
#: the skin-tone modifiers and a few standalone marks.
_PICTOGRAPH_CATEGORIES = frozenset({"So", "Sk"})

#: The five defaults, plus the handful whose Unicode name is actively unhelpful. Values are
#: written to drop straight into "⟨name⟩ sent ___".
CURATED: dict[str, str] = {
    "❤️": "a heart",
    "❤": "a heart",
    "\U0001fac2": "a hug",
    "\U0001f60a": "a smile",
    "\U0001f62e": "a surprised face",
    "\U0001f44f": "applause",
    "\U0001f44d": "a thumbs up",
    "\U0001f970": "a smile full of love",
    "\U0001f979": "a face holding back tears",
    "\U0001f622": "a tear",
    "\U0001f602": "a laugh",
    "\U0001f64f": "folded hands",
}

#: Unicode name prefixes that describe the *ink* rather than the thing. Stripped so
#: "HEAVY BLACK HEART" would read "heart" if it ever reached the fallback.
_NOISE_PREFIXES = ("heavy ", "black ", "white ", "large ", "small ", "medium ")


def is_emoji(value: str) -> bool:
    """Whether `value` is one emoji (possibly a sequence) and nothing else.

    Rejects the empty string, anything longer than `MAX_CODEPOINTS`, and any string containing
    a letter, digit (outside a keycap sequence), space, punctuation or control character. At
    least one codepoint must actually be a pictograph — a bare joiner or a lone variation
    selector is not a reaction.
    """
    if not value or len(value) > MAX_CODEPOINTS:
        return False
    has_keycap = _KEYCAP in value
    seen_pictograph = False
    for char in value:
        if char in _JOINERS:
            continue
        if has_keycap and char in _KEYCAP_BASES:
            continue
        if unicodedata.category(char) in _PICTOGRAPH_CATEGORIES:
            seen_pictograph = True
            continue
        return False
    return seen_pictograph


def describe(value: str) -> str | None:
    """Plain English for one emoji — "a heart", "a bicycle" — or None if it cannot be named.

    None is a real answer, not a failure: a four-person ZWJ family sequence has no single
    Unicode name, and the copy layer says "something" rather than inventing one.
    """
    curated = CURATED.get(value)
    if curated is not None:
        return curated
    stripped = "".join(char for char in value if char not in _JOINERS)
    if len(stripped) != 1:
        return None
    name = unicodedata.name(stripped, "")
    if not name:
        return None
    words = name.lower().replace("-", " ")
    for prefix in _NOISE_PREFIXES:
        if words.startswith(prefix):
            words = words[len(prefix) :]
            break
    if not words:
        return None
    article = "an" if words[0] in "aeiou" else "a"
    return f"{article} {words}"
```

### Step 2 — The model

**Model:** opus — the UNIQUE index spans tombstones, which is the fact the whole service
depends on, and `test_migrations.py::test_migration_matches_metadata` compares index *names*.

Create `backend/src/evertold/models/reaction.py`:

```python
"""Reaction domain: one emoji one person left on one entry."""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evertold.models.base import Base, SyncMixin
from evertold.reactions.emoji import describe

if TYPE_CHECKING:
    from evertold.models.people import Person


class Reaction(SyncMixin, Base):
    """One emoji, from one person, on one entry.

    A family member may leave several (a heart *and* a hug); they may not leave the same one
    twice, which is what the UNIQUE index below is for.
    """

    __tablename__ = "reaction"
    # Named explicitly to match the migration's `create_index` calls exactly — the model↔
    # migration drift check (`test_migrations.py::test_migration_matches_metadata`) compares
    # index names, not just column sets (same reason as `models/misc.py::EmailJob`).
    #
    # The unique index deliberately spans tombstones: `deleted_at` is not in it, so an
    # un-reacted row still occupies its triple. That is what makes re-reacting a *restore*
    # rather than an insert — see `reactions/service.py::set_reaction` — and it is also what
    # keeps the sync stream sane, because the same id transitions live→tombstone→live and
    # every client already knows how to apply that.
    __table_args__ = (
        sa.Index("ix_reaction_entry_person_emoji", "entry_id", "person_id", "emoji", unique=True),
    )

    entry_id: Mapped[str] = mapped_column(ForeignKey("entry.id"), nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    # 64 chars is eight codepoints of headroom over `emoji.MAX_CODEPOINTS`; the real gate is
    # `is_emoji`, and the column width is only here so a bug cannot store a paragraph.
    emoji: Mapped[str] = mapped_column(String(64), nullable=False)
    # Read-only, `selectin`-batched: every reaction is rendered as "⟨name⟩ sent …", so the
    # join happens on every read. Same shape and same reason as `Prompt.author`.
    person: Mapped["Person"] = relationship("Person", viewonly=True, lazy="selectin")

    @property
    def person_display_name(self) -> str | None:
        """Who sent this. Nullable only because a `selectin` load can be skipped in a unit test."""
        return self.person.display_name if self.person is not None else None

    @property
    def label(self) -> str | None:
        """What this emoji is called, in words. None when it cannot be named.

        A property rather than a column, exactly like `Entry.answered_prompt_text`: it is
        derived, it travels on the wire because the client cannot recompute it, and storing it
        would freeze today's wording into rows a better `describe` should be free to improve.
        """
        return describe(self.emoji)
```

Then in `backend/src/evertold/models/__init__.py`, add
`from evertold.models.reaction import Reaction` beside the other domain imports and `"Reaction"`
to `__all__` (the list is alphabetical — it goes between `"Prompt"` and `"Relation"`).

### Step 3 — The migration

**Model:** opus — Alembic on SQLite, and the drift test compares index names one for one.

Create the migration with `cd backend; uv run alembic revision -m "add reaction"` so the
revision id and `down_revision` are generated correctly (`down_revision` must be the current
head — `b7e39f53c68e` at the time of writing; do **not** hard-code it if `alembic heads`
disagrees). Fill in:

```python
"""add reaction

One emoji, from one person, on one entry — `docs/FUTURE-IDEAS.md` item 6, reactions half.

A whole new table rather than a column, and a *syncable* one: it carries the `SyncMixin`
columns so it can ride the same rev cursor entries, prompts and facts already ride.

The unique index spans tombstones on purpose. `deleted_at` is not part of it, so un-reacting
leaves the row occupying its (entry, person, emoji) triple and re-reacting restores that same
row instead of inserting a second one. Every index below is named explicitly so
`test_migrations.py::test_migration_matches_metadata` matches the model.
"""


def upgrade() -> None:
    op.create_table(
        "reaction",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entry_id", sa.String(length=36), nullable=False),
        sa.Column("person_id", sa.String(length=36), nullable=False),
        sa.Column("emoji", sa.String(length=64), nullable=False),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"]),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_reaction_entry_id", "reaction", ["entry_id"])
    op.create_index("ix_reaction_person_id", "reaction", ["person_id"])
    op.create_index("ix_reaction_rev", "reaction", ["rev"])
    op.create_index(
        "ix_reaction_entry_person_emoji",
        "reaction",
        ["entry_id", "person_id", "emoji"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_reaction_entry_person_emoji", table_name="reaction")
    op.drop_index("ix_reaction_rev", table_name="reaction")
    op.drop_index("ix_reaction_person_id", table_name="reaction")
    op.drop_index("ix_reaction_entry_id", table_name="reaction")
    op.drop_table("reaction")
```

`ix_reaction_rev` comes from `SyncMixin`'s `rev: ... index=True`; check what the other syncable
tables' migrations named theirs (`1312f37a0f4b_v1_schema.py`) and match that convention exactly
rather than trusting the name above. Run `uv run alembic upgrade head` and then
`uv run pytest tests/test_migrations.py -x -q` before moving on — the drift test is the verifier
for this whole step.

### Step 4 — The service

**Model:** opus — this composes the app's single read boundary, and the restore path is a
documented rev-burning footgun (`sync/revision.py::restore`).

Create `backend/src/evertold/reactions/service.py`:

```python
"""Reactions: setting one, clearing one, and reading a journal's back.

Every write goes through `journals.service.get_entry`, which composes `visible_entry_filter` —
so "can this person reach this entry at all" is never restated here, and a revoked grant stops
reactions the same moment it stops reads.

Commits, matching every other service in this codebase.
"""

import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals import service as journals
from evertold.models import Entry, Journal, Reaction, new_id
from evertold.reactions.emoji import is_emoji
from evertold.sync.revision import restore, soft_delete

logger = logging.getLogger(__name__)

#: Live reactions one person may hold on one entry. Many are allowed on purpose (a heart *and*
#: a hug is a real thing to feel about a memory); an unbounded pile is not, because the
#: Journaler's view of it is a sentence they have to read.
MAX_PER_PERSON = 12


class InvalidEmojiError(ValueError):
    """The reaction was not an emoji. Its own type so the sync push path can reject one op."""


class TooManyReactionsError(Exception):
    """This person already holds `MAX_PER_PERSON` live reactions on this entry."""


def _reachable_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """The entry, if this person may react to it at all.

    Two checks, in this order. `get_entry` is the visibility boundary and raises
    `NotFoundError` for an entry this person cannot see — which is also the right answer for
    one that does not exist, so nothing about which entries exist leaks. Then the writer is
    refused: reacting to your own memory is self-congratulation, and because a draft or a
    private entry is visible to nobody *but* the writer, this one line is also what makes
    those unreactable without a second rule to keep in sync.
    """
    entry = journals.get_entry(session, person_id, entry_id)
    journal = session.get(Journal, entry.journal_id)
    if journal is not None and journal.journaler_person_id == person_id:
        raise journals.ForbiddenError("You can't react to your own memory.")
    return entry


def set_reaction(
    session: Session,
    person_id: str,
    entry_id: str,
    emoji: str,
    *,
    reaction_id: str | None = None,
) -> Reaction:
    """Leave `emoji` on `entry_id`, or restore it if this person left it before.

    Idempotent: a live row is returned untouched, which deliberately burns no rev and pushes
    no no-op change to every client.

    `reaction_id` lets an offline client keep the id it minted, mirroring
    `prompts.service.compose_question(prompt_id=...)`. It is honoured only when a row for this
    triple does not already exist — a row minted on another device wins, and the caller gets
    that row back so the ack can reconcile.
    """
    if not is_emoji(emoji):
        raise InvalidEmojiError("Please pick an emoji.")
    _reachable_entry(session, person_id, entry_id)

    existing = session.execute(
        sa.select(Reaction).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.emoji == emoji,
        )
    ).scalar_one_or_none()
    if existing is not None:
        # `restore` is a no-op on a live row, and its `is not None` guard is what stops that
        # no-op from marking the object dirty and burning a rev (see sync/revision.py).
        restore(existing)
        session.commit()
        return existing

    live = session.execute(
        sa.select(sa.func.count(Reaction.id)).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.deleted_at.is_(None),
        )
    ).scalar_one()
    if live >= MAX_PER_PERSON:
        raise TooManyReactionsError("That's plenty of reactions for one memory.")

    reaction = Reaction(
        id=reaction_id or new_id(),
        entry_id=entry_id,
        person_id=person_id,
        emoji=emoji,
    )
    session.add(reaction)
    session.commit()
    logger.info("Person %s reacted to entry %s", person_id, entry_id)
    return reaction


def clear_reaction(session: Session, person_id: str, entry_id: str, emoji: str) -> Reaction | None:
    """Take `emoji` back off `entry_id`. Returns the tombstoned row, or None if there was none.

    Keyed on the triple rather than on a row id, for the same reason `set_reaction` is: the
    client that queued this may have minted a different id than the row that actually exists.

    Soft delete, never a hard one (CLAUDE.md). The tombstone is also what the client's mirror
    needs in order to forget the row.
    """
    if not is_emoji(emoji):
        raise InvalidEmojiError("Please pick an emoji.")
    _reachable_entry(session, person_id, entry_id)

    reaction = session.execute(
        sa.select(Reaction).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.emoji == emoji,
            Reaction.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if reaction is None:
        return None
    soft_delete(reaction)
    session.commit()
    return reaction


def list_for_entry(session: Session, person_id: str, entry_id: str) -> list[Reaction]:
    """Every live reaction on one entry, oldest first — for a caller who may read that entry.

    Goes through `get_entry` rather than `_reachable_entry`: *reading* the reactions on your
    own memory is the entire point of the feature, even though leaving one is not.
    """
    journals.get_entry(session, person_id, entry_id)
    return list(
        session.execute(
            sa.select(Reaction)
            .where(Reaction.entry_id == entry_id, Reaction.deleted_at.is_(None))
            .order_by(Reaction.created_at, Reaction.id)
        ).scalars()
    )
```

Note for the implementer: `journals.service` already defines `NotFoundError` and
`ForbiddenError`; import the module (`from evertold.journals import service as journals`) rather
than the names, so `_REJECTABLE` in `sync/service.py` keeps matching the same classes when phase
3 adds the reaction op.

### Step 5 — Tests

**Model:** haiku — every case, its setup and its expectation is enumerated in the Tests table
below, against existing factories.

Create `backend/tests/test_reactions_emoji.py` and `backend/tests/test_reactions_service.py`.

## Tests

Fixtures: `backend/tests/conftest.py`; factories from `backend/tests/factories.py`
(`make_person`, `make_journal`, `make_grant`, `make_entry`, `make_audience`).

| Test name | Setup | Expected result |
|---|---|---|
| `test_defaults_are_emoji` | Each of `❤️ 🫂 😊 😮 👏` | `is_emoji` True for all five |
| `test_sequences_and_modifiers_are_emoji` | `👍🏽`, `👨‍👩‍👧`, `🇬🇧`, `1️⃣` | True for all |
| `test_text_is_not_emoji` | `"lovely story"`, `"❤️ lovely"`, `"a"`, `"5"`, `""`, `" "`, `"."` | False for all — the `"❤️ lovely"` case is the one that matters |
| `test_overlong_is_not_emoji` | 9 hearts | False |
| `test_bare_joiner_is_not_emoji` | `"‍"`, `"️"` | False — no pictograph seen |
| `test_curated_names` | `describe("❤️")`, `describe("🫂")` | `"a heart"`, `"a hug"` |
| `test_fallback_name` | `describe("🚲")` | `"a bicycle"` |
| `test_fallback_article` | `describe("⚓")` (`ANCHOR`) | starts with `"an "` |
| `test_unnameable_sequence` | `describe("👨‍👩‍👧")` | `None` |
| `test_set_reaction_creates_a_row` | Viewer V granted on journal A, entry E published + visible | One live `Reaction`, `emoji` matches, `rev > 0` |
| `test_set_reaction_honours_a_client_id` | `set_reaction(..., reaction_id="…")` | Row has that id |
| `test_set_reaction_is_idempotent` | Called twice with the same triple | One row; `rev` **unchanged** by the second call |
| `test_set_reaction_restores_a_cleared_one` | set → clear → set | One row, same id, `deleted_at is None`, `rev` higher than after the clear |
| `test_many_emoji_per_person_allowed` | V sends ❤️ then 🫂 on E | Two live rows |
| `test_reaction_cap` | V sends 12 distinct emoji, then a 13th | `TooManyReactionsError`; still 12 live rows |
| `test_cap_counts_live_only` | 12 sent, one cleared, then a 13th distinct | Succeeds |
| `test_text_reaction_rejected` | `set_reaction(..., emoji="nice!")` | `InvalidEmojiError`; no row |
| `test_journaler_cannot_react_to_own_entry` | The journal's writer reacts to their own E | `ForbiddenError`; no row |
| `test_stranger_cannot_react` | Person with no grant on A | `NotFoundError` (not Forbidden — existence must not leak) |
| `test_cannot_react_to_a_private_entry` | E `visibility=private`, V granted | `NotFoundError` |
| `test_cannot_react_to_a_draft` | E `status=draft` | `NotFoundError` |
| `test_cannot_react_to_a_trashed_entry` | E soft-deleted | `NotFoundError` |
| `test_clear_returns_none_when_nothing_to_clear` | V clears an emoji never sent | `None`; no row written |
| `test_clear_tombstones_and_bumps_rev` | V sends then clears | `deleted_at` set, `rev` higher |
| `test_list_for_entry_excludes_cleared` | Two sent, one cleared | One row returned |
| `test_list_for_entry_is_oldest_first` | Three reactions | Ordered by `created_at`, `id` |
| `test_journaler_may_list_own_entry_reactions` | Writer calls `list_for_entry` on own E | Returns the rows — reading is allowed even though reacting is not |
| `test_list_for_entry_refuses_a_stranger` | No grant | `NotFoundError` |
| `test_migration_matches_metadata` (existing) | — | Still passes with the new table and its four indexes |

## Verification

```powershell
cd backend; uv run alembic upgrade head
cd backend; uv run pytest tests/test_reactions_emoji.py tests/test_reactions_service.py tests/test_migrations.py -x -q
cd backend; uv run pytest tests/test_visibility.py tests/test_entries_api.py tests/test_db.py -q
cd backend; uv run ruff check src tests
```

`test_visibility.py` and `test_entries_api.py` are in the list because step 4 composes
`get_entry`; nothing about the existing predicate may have moved.
