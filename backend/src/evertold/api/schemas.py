"""Request and response schemas for the auth, journals, and entries APIs."""

from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evertold.auth.passwords import MIN_PASSWORD_LENGTH
from evertold.importer.plan import Disposition
from evertold.importer.reader import key_of
from evertold.models import (
    Cadence,
    EntryStatus,
    LifeFactKind,
    LifeFactStatus,
    LinkPurpose,
    OccurredPrecision,
    PromptSource,
    PromptState,
    PromptVisibility,
    Relation,
    Visibility,
)

if TYPE_CHECKING:
    # Type-only: schemas describe the wire, and importing a domain service at runtime would
    # invert that layering (every router imports schemas, not the other way round).
    from evertold.importer.apply import ImportResult
    from evertold.importer.plan import ImportPlan
    from evertold.importer.reader import Archive
    from evertold.models import Prompt
    from evertold.notifications.service import NotificationView
    from evertold.prompts.service import Ask, FanoutPreview
    from evertold.search.service import SearchHit, SearchResults


def normalize_optional_email(value: str | None) -> str | None:
    """A shape check, not validation.

    Email is optional and never required anywhere in v1, so `email-validator` is not worth a
    dependency; this only catches an obvious typo. Blank and whitespace mean "not given".
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if "@" not in cleaned:
        raise ValueError("That doesn't look like an email address.")
    return cleaned


class AuthStatusOut(BaseModel):
    """What the SPA needs before it can decide which screen to show."""

    setup_complete: bool
    signed_in: bool


class BootstrapIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    email: str | None = None

    _check_email = field_validator("email")(normalize_optional_email)


class LoginIn(BaseModel):
    # Bounded like BootstrapIn: no credential this long can ever match, so rejecting it at
    # validation caps what one rate-limited attempt can cost in argon2 work.
    display_name: str = Field(max_length=100)
    password: str = Field(max_length=1024)


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    is_steward: bool
    email: str | None
    phone: str | None
    # Which app this person opens first when they hold more than one role, or null for
    # "work it out". The SPA's `landingRouteFor` re-validates it against what they can
    # actually reach, so a stale value degrades rather than stranding them.
    default_surface: Literal["admin", "journal", "feed"] | None = None


class MePatch(BaseModel):
    """Self-service edits: the optional email on the claim page, and the Steward's
    help-line phone number."""

    email: str | None = None
    phone: str | None = Field(default=None, max_length=64)

    _check_email = field_validator("email")(normalize_optional_email)

    @field_validator("phone")
    @classmethod
    def _blank_phone_is_none(cls, value: str | None) -> str | None:
        """Blank and whitespace mean "no number", not an empty footer link."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class NotificationPrefsOut(BaseModel):
    """What this person is set up to hear about. `email` is echoed so the settings screen can
    say "we'll write to sam@example.com" without a second request."""

    email: str | None
    nudge: bool
    digest: bool
    answered: bool
    asked: bool


class NotificationPrefsPatch(BaseModel):
    """Set-only, like `MePatch`: an omitted key leaves that toggle alone."""

    nudge: bool | None = None
    digest: bool | None = None
    answered: bool | None = None
    asked: bool | None = None


class ClaimIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class ClaimOut(BaseModel):
    """What the landing page needs to greet the person by name."""

    role: Literal["steward", "journaler", "viewer"]
    person_name: str
    journal_title: str
    # Only set for a viewer: whose journal they were invited to read.
    journaler_name: str | None = None
    steward_name: str
    # Whether the browser redeeming this link was *already* signed in as this person. Derived
    # per-request from the session cookie, never stored: it describes this redemption, not the
    # person. The claim page uses it to say "welcome back" instead of greeting somebody who has
    # been here for a year as though they had just arrived.
    returning: bool = False


class PersonJournalOut(BaseModel):
    """One journal a person has a relationship with, and which relationship it is.

    `relation` is the whole point: `AdminPersonOut.journal_id` cannot distinguish "the journal
    they write" from "a journal they were invited to read", and every screen that guessed got
    it wrong for somebody.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    relation: Literal["writes", "reads"]
    # True when this journal was retired because its writer was removed
    # (`people/service.py::remove_person`). It has left every Viewer's switcher and feed, but its
    # entries, shares and export are untouched — so the Steward's screen must still offer the
    # export link, labelled honestly.
    retired: bool = False


class AdminPersonOut(BaseModel):
    """A person as the Steward's people list sees them."""

    id: str
    display_name: str
    is_steward: bool
    email: str | None
    # Every role this person holds, most-defining first: journaler, viewer, steward. A person
    # can hold two or three of them — that is the whole feature.
    roles: list[Literal["steward", "journaler", "viewer"]]
    # Every journal they write or may read. `role`/`journal_id` below describe only the first
    # of these relationships; this is the honest list.
    journals: list[PersonJournalOut]
    # Which app they open first, or null for "work it out from what they hold".
    default_surface: Literal["admin", "journal", "feed"] | None
    # When a Steward removed this person from the family, or null. A removed person cannot sign
    # in (`auth/deps.py::resolve_current_person`) and receives no mail (`mail/prefs.py::may_send`),
    # but every grant and group membership they held is preserved, so `POST
    # /admin/people/{id}/restore` is a true undo. Only `GET /admin/people?include_removed=true`
    # ever returns a person with this set.
    removed_at: datetime | None = None
    # --- primary-relationship fields, kept for callers not yet reading `roles`/`journals` ---
    # The *primary* role, by the historical steward-first cascade. Kept because the Steward's
    # people list sorts and links off it; describe a person with `roles`, not with this.
    role: Literal["steward", "journaler", "viewer"]
    # The journal that primary role concerns: the one they write, else the first they may
    # read. Use `journals` to find a specific relationship — a Steward who also writes has a
    # `role` of "steward" and this will still be their own journal.
    journal_id: str | None
    device_count: int
    latest_link_state: Literal["active", "used", "expired"] | None
    # Per-kind email toggles, mirroring `mail.prefs.all_preferences` — only meaningful once
    # `email` is set, but shown regardless so the Steward's contact block can pre-check them.
    nudge: bool
    digest: bool
    answered: bool
    asked: bool


class RemovalImpactOut(BaseModel):
    """What removing this person would do, for the Steward to read *before* they tap.

    Its own request, not fields on `AdminPersonOut`: the people list renders one row per person
    and would otherwise run four counting queries per row for a control only the person's own
    page shows. Mirrors `people/service.py::RemovalImpact` field for field.
    """

    person_id: str
    display_name: str
    # The journal they write, which removal would retire. Null for somebody who only reads.
    writes_journal_id: str | None
    writes_journal_title: str | None
    # Memories in that journal not in the trash — the number the warning quotes, and the reason
    # the screen offers an export link before the remove button.
    entry_count: int
    # How many other people would lose sight of that journal when it retires.
    reader_count: int
    # How many journals this person would stop being able to read.
    reads_count: int
    # Live device sessions that would be signed out.
    device_count: int
    # Why removal would be refused, or null. The screen disables the control *and* explains why,
    # rather than offering a button whose only outcome is a 409.
    blocked: Literal["last_steward", "self"] | None


class PersonGrantOut(BaseModel):
    """One journal an existing person has been granted read access to.

    Carries the journal's title and its writer's name so the Steward's screen renders the row
    without a second request — the same reason `JournalOut` exposes `journaler_display_name`.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    journaler_person_id: str


class GrantCreateIn(BaseModel):
    """Give an existing person read access to one more journal.

    `audience_ids` is optional and defaults to empty, which the route fills with the journal's
    standing audience — the same default `routes/admin/+page.svelte::addViewer` already
    applies when creating a Viewer, so a freshly granted reader can see something immediately.
    """

    journal_id: str
    audience_ids: list[str] | None = None


class IssuedLinkOut(BaseModel):
    """The **only** response that ever carries a claim URL.

    A raw token exists exactly once, at issue time; `LinkOut` has no `url` on purpose. A
    Steward who loses this re-issues, which invalidates the old link.
    """

    id: str
    purpose: LinkPurpose
    url: str
    expires_at: datetime


class NewPersonOut(BaseModel):
    person: AdminPersonOut
    link: IssuedLinkOut


class GivenJournalOut(BaseModel):
    """The promotion response: a person who now writes, and a link only if one is needed.

    Deliberately *not* `NewPersonOut` with a nullable `link`. The two create flows always mint
    a link and `routes/admin/+page.svelte::created` hands it straight to
    `holdIssued(personId, link)`, which has no null branch — loosening the shared shape would
    push an impossible check into two screens. Promotion is the only caller that can honestly
    answer "nobody needs one".
    """

    person: AdminPersonOut
    #: `None` when the person already has a live device session: they are signed in somewhere
    #: already, and their new journal will simply be there the next time they open the app.
    link: IssuedLinkOut | None = None


class LinkOut(BaseModel):
    id: str
    purpose: LinkPurpose
    state: Literal["active", "used", "expired"]
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None


class LinkReissueIn(BaseModel):
    purpose: LinkPurpose = LinkPurpose.claim


class LinkSendIn(BaseModel):
    purpose: Literal["claim", "invite"]


class LinkSendOut(BaseModel):
    # Deliberately does NOT echo the URL. The person page already has a route that returns a
    # raw link for the copy/QR flow; this one exists so the Steward never has to handle it,
    # and returning it anyway would put a live credential in a response nobody asked to see.
    queued: bool
    to: str
    link_state: Literal["active", "used", "expired"]


class EmailJobOut(BaseModel):
    id: str
    person_id: str
    person_display_name: str
    # The address is shown so a Steward can spot a typo, which is the single most common
    # cause of a dead letter. This screen is Steward-only by router-level dependency.
    to: str | None
    kind: str
    status: str
    attempts: int
    due_at: datetime
    sent_at: datetime | None
    error: str | None


class EmailStatusOut(BaseModel):
    # False when neither SMTP nor the dev mailbox is configured. The screen leads with this:
    # "Email isn't set up on this server" explains an empty list far better than an empty list.
    configured: bool
    dev_mailbox: bool
    pending: int
    dead: int
    sent_last_7_days: int


class BackupTargetOut(BaseModel):
    target: str
    # "fresh" | "late" | "stale" | "missing". The screen leads with the worst of these.
    staleness: str
    ok: bool
    finished_at: datetime | None
    age_seconds: int | None
    threshold_seconds: int
    repository: str | None
    error: str | None


class BackupStatusOut(BaseModel):
    # Always both targets, even when a status file is absent: a missing target is the most
    # important thing on this screen, and omitting it would render a reassuring blank.
    targets: list[BackupTargetOut]
    overall: str


class AdminContactPatch(BaseModel):
    """The Steward's version of `MePatch` + `NotificationPrefsPatch`, set-only.

    An elder never opens a settings screen to type their own address (UX-PRINCIPLES §15 and
    the whole claim-link design), so this is the only path by which a Journaler gets one.
    """

    email: str | None = None
    nudge: bool | None = None
    digest: bool | None = None
    answered: bool | None = None
    asked: bool | None = None

    _check_email = field_validator("email")(normalize_optional_email)


class SurfaceUpdate(BaseModel):
    """Which app this person opens first. `null` clears it back to "work it out"."""

    default_surface: Literal["admin", "journal", "feed"] | None = None


class NewJournalerIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    email: str | None = None


class NewViewerIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    journal_id: str
    audience_ids: list[str] = []
    email: str | None = None


class GiveJournalIn(BaseModel):
    """Give somebody who already exists a journal of their own.

    `journal_title` is optional; omitted, the service names it after them, exactly as
    `POST /admin/people/journaler` does for a brand-new Journaler.
    """

    journal_title: str | None = Field(default=None, max_length=200)


class DeviceOut(BaseModel):
    id: str
    label: str
    created_at: datetime
    last_seen_at: datetime
    revoked_at: datetime | None
    # True when this row is the session making the request — revoking it signs the caller
    # out, so the UI needs to be able to warn first.
    is_current: bool


class AudienceOut(BaseModel):
    id: str
    journal_id: str
    name: str
    member_ids: list[str]
    is_default: bool
    shared_entry_count: int


class JournalAudienceOut(BaseModel):
    """An audience as the Journaler's own visibility picker sees it.

    Deliberately leaner than `AudienceOut`: the elder picking who reads a story needs the
    group's name, not its membership roster. Withholding `member_ids` keeps this
    non-privileged route from becoming a way to enumerate people.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str


class JournalReaderOut(BaseModel):
    """A person the Journaler may share a single entry with."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str


class AudienceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AudiencePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    # Replace-all when present; omitted means "leave membership alone".
    member_ids: list[str] | None = None


class DefaultAudienceUpdate(BaseModel):
    # Explicit null clears the default, which is a real (if discouraged) state.
    audience_id: str | None = None


class QrIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ClaimUnusableOut(BaseModel):
    """The one response for unknown / used / expired.

    It carries only the Steward's name so the page can say "ask Sam for a new link"
    without revealing which of the three actually happened.
    """

    steward_name: str


class HelpContactOut(BaseModel):
    """Who an elder calls when they are stuck (UX-PRINCIPLES §14).

    Every signed-in person may read this — a Journaler needs the footer without any
    admin scope — and it deliberately carries nothing but a name and a number.
    """

    steward_name: str
    phone: str | None


class EntryCreate(BaseModel):
    title: str | None = None
    body: str = ""
    # `None` means "the writer did not choose", not "no visibility". `create_entry` then derives
    # the audience from the question being answered; see journals/answer_audience.py. Kept
    # optional rather than defaulted so an old client that never sends the key behaves the same
    # as a new one that omits it.
    visibility: Visibility | None = None
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None
    # Set when this entry answers a drawn question; the server flips that prompt to
    # `answered` in the same transaction as the entry create (D7).
    answered_prompt_id: str | None = None


class EntryPatch(BaseModel):
    """A partial edit. The router sends `model_dump(exclude_unset=True)`.

    Fields are optional so "not sent" and "explicitly cleared" stay different things — a
    client editing only the body must never blank the title.
    """

    title: str | None = None
    body: str | None = None
    occurred_precision: OccurredPrecision | None = None
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None

    # `body` and `occurred_precision` are NOT NULL columns. They still have to be typed
    # optional (that is how "omitted" is expressed), so an explicit null would otherwise
    # sail through validation and blow up as an IntegrityError 500 at flush time.
    _NON_NULLABLE = ("body", "occurred_precision")

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> Self:
        cleared = [
            name
            for name in self._NON_NULLABLE
            if name in self.model_fields_set and getattr(self, name) is None
        ]
        if cleared:
            raise ValueError(f"These fields cannot be cleared: {', '.join(cleared)}.")
        return self


class VisibilityUpdate(BaseModel):
    visibility: Visibility
    audience_ids: list[str] = []
    person_ids: list[str] = []

    @model_validator(mode="after")
    def _targets_require_custom(self) -> Self:
        if self.visibility is not Visibility.custom and (self.audience_ids or self.person_ids):
            raise ValueError("Audiences and people can only be named when visibility is 'custom'.")
        return self


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    title: str | None
    body: str
    status: EntryStatus
    visibility: Visibility
    occurred_precision: OccurredPrecision
    occurred_start: date | None
    occurred_end: date | None
    era_label: str | None
    answered_prompt_id: str | None
    # The finished question this entry answers, denormalised for readers who hold no prompt
    # rows (every Viewer). Null when the entry answers nothing. See models/entry.py.
    answered_prompt_text: str | None
    conflict_of_entry_id: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int


class JournalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    journaler_person_id: str
    title: str
    # Whose journal this is. A Viewer has no person directory, so the name travels with the
    # journal rather than requiring a Steward-only lookup they would be refused.
    journaler_display_name: str
    default_audience_id: str | None
    cadence: Cadence
    cadence_n: int | None
    timezone: str
    created_at: datetime


class PromptOut(BaseModel):
    """A prompt as a Journaler sees it — today's question, or a drawn one.

    Carries the sync columns (`rev`, timestamps, `deleted_at`) so a prompt drawn on demand
    lands in the client mirror the same way a synced one does.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    source: PromptSource
    template_text: str
    rendered_text: str
    category: str | None
    # Who asked. Null for a reservoir draw. The Journaler's pile renders "From Ruth: …" from
    # this, which is what makes a family question read as a person rather than as more work.
    author_person_id: str | None
    author_display_name: str | None
    # Whether the asker is a Steward rather than a family member -- see
    # `journals/answer_audience.py::audience_for_answer` and its client-side mirror.
    author_is_steward: bool
    state: PromptState
    # Who else may see this question. Write-once; see models/prompt.py.
    visibility: PromptVisibility
    snooze_until: datetime | None
    offered_at: datetime | None
    position: int
    about_entry_id: str | None
    reservoir_prompt_id: str | None
    # Fan-out provenance (phase 5/6): the template row this question was expanded from, the
    # life fact it is *about*, and the frozen record of what fed its `rendered_text`. All
    # three are null/empty for an ordinary composed or drawn question.
    parent_prompt_id: str | None
    source_fact_id: str | None
    render_context: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int


def _strip_required_text(value: str) -> str:
    """A question's text, stripped, must still have words in it.

    Runs *after* `min_length` (Pydantic v2 `mode="after"` default), so `""` is caught by the
    length bound and `"   "` here. Shared by every composer input — the plain compose, the
    fan-out preview, and the fan-out queue all enforce one rule, not three copies of it.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("A question needs some words in it.")
    return cleaned


class PromptComposeIn(BaseModel):
    """A question a Steward writes into someone else's journal (admin path).

    `min_length=1` is enforced *after* stripping, so a whitespace-only question is a 422
    rather than a blank row an elder would be shown and could not answer.
    """

    text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("text")(_strip_required_text)


class ViewerAskIn(BaseModel):
    """A question a family member is asking. Same 1–280 bound as every other composer input.

    `about_entry_id` is what makes it a follow-up; the server derives `source` from its
    presence rather than accepting a claimed one, and validates that the entry is one the
    asker may actually see.
    """

    text: str = Field(min_length=1, max_length=280)
    about_entry_id: str | None = None
    # Public by default: the asker's composer states the choice in plain words while they
    # type, and public is the only default that stops duplicate questions. Immutable once
    # sent — there is no PATCH for this.
    visibility: PromptVisibility = PromptVisibility.public

    _strip = field_validator("text")(_strip_required_text)


class ReactionIn(BaseModel):
    """One reaction intent: this emoji, on or off.

    One request shape for both directions rather than a POST and a DELETE, so the REST path and
    the sync outbox's single `set` op carry the identical payload (see
    `plans/entry-reactions/strategy-entry-reactions.md` — the one-verb decision is what makes
    the client's outbox coalescing correct).
    """

    # Length is a cheap outer bound; `reactions.emoji.is_emoji` is the real gate.
    emoji: str = Field(min_length=1, max_length=64)
    on: bool = True


class ReactionOut(BaseModel):
    """One reaction, ready to render as a sentence.

    `label` is the whole reason this schema is not just the columns: a Journaler is never shown
    a bare emoji, so "a heart" travels with the ❤️ and the client — which has no Unicode name
    table and may be offline — renders "⟨name⟩ sent a heart ❤️" from what it was given.
    `label` is null for a sequence nobody can name; the copy layer says "something".
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    entry_id: str
    person_id: str
    person_display_name: str | None
    emoji: str
    label: str | None
    rev: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class AskOut(BaseModel):
    """One question the caller asked, as they see it.

    `answered` is false whenever the answer is not readable by this caller — including when
    an answer exists but its visibility excludes them. There is deliberately no third state
    for "answered privately": that would be the leak itself.
    """

    id: str
    journal_id: str
    journal_title: str
    journaler_display_name: str
    rendered_text: str
    source: PromptSource
    state: PromptState
    about_entry_id: str | None
    answered: bool
    answer_entry_id: str | None
    answer_entry_title: str | None
    created_at: datetime

    @classmethod
    def from_ask(cls, ask: "Ask") -> "AskOut":
        return cls(
            id=ask.prompt.id,
            journal_id=ask.prompt.journal_id,
            journal_title=ask.journal_title,
            journaler_display_name=ask.journaler_display_name,
            rendered_text=ask.prompt.rendered_text,
            source=ask.prompt.source,
            state=ask.prompt.state,
            about_entry_id=ask.prompt.about_entry_id,
            answered=ask.answer_entry_id is not None,
            answer_entry_id=ask.answer_entry_id,
            answer_entry_title=ask.answer_entry_title,
            created_at=ask.prompt.created_at,
        )


class NotificationOut(BaseModel):
    """One notification, already joined to whatever it points at (and already re-checked).

    Carries the answer's title and the Journaler's name, or the question's text and who asked
    it, so the bell reads as a sentence — "Mary answered your question", "Ruth asked you
    something" — without a second request while a menu is already open.

    The entry fields are nullable because an `asked` notification points at a *prompt*: a
    question has no entry, which is the whole reason it needs telling.
    """

    id: str
    kind: str
    journal_id: str
    journaler_display_name: str
    created_at: datetime
    read_at: datetime | None
    #: `answered` rows only.
    entry_id: str | None = None
    entry_title: str | None = None
    #: Set on both kinds: the question that was answered, or the question that was asked.
    prompt_id: str | None = None
    #: `asked` rows only.
    prompt_text: str | None = None
    asker_display_name: str | None = None

    @classmethod
    def from_view(cls, view: "NotificationView") -> "NotificationOut":
        payload = view.notification.payload
        return cls(
            id=view.notification.id,
            kind=view.notification.kind,
            journal_id=view.journal_id,
            journaler_display_name=view.journaler_display_name,
            created_at=view.notification.created_at,
            read_at=view.notification.read_at,
            entry_id=view.entry_id,
            entry_title=view.entry_title,
            prompt_id=view.prompt_id or payload.get("prompt_id"),
            prompt_text=view.prompt_text,
            asker_display_name=view.asker_display_name,
        )


class SearchSnippetOut(BaseModel):
    """A piece of text and where the search terms fall inside it.

    Offsets rather than markup, deliberately. The client renders a body a family member
    typed; handing it `<b>` would mean rendering that body through Svelte's `{@html}` — an
    injection hole in the least-validated field in the product. `marks` are half-open
    `[start, end)` character offsets into `text`, sorted and non-overlapping, so the client
    can slice and wrap in `<mark>` with no parsing at all.
    """

    text: str
    marks: list[tuple[int, int]]


class SearchHitOut(BaseModel):
    """One entry that matched, as a result card needs it.

    Carries the raw `occurred_*` quartet rather than a rendered date string: the fuzzy
    memory date is authored copy ("around 1972", "in her childhood") and all copy lives in
    `frontend/src/lib/strings.ts`. `memoryDateSummary` on the client renders it from these
    four fields, exactly as it does for feed cards and both reading views.

    Deliberately *not* `EntryOut` plus extras: `body` is absent, and `snippet` carries the
    window instead. A result list is not a reading view, and shipping every full body of a
    50-hit result set to render 50 two-line cards would be the wrong trade twice over.
    """

    entry_id: str
    journal_id: str
    title: str | None
    #: Offsets into `title`. Empty when the title did not match — or has no title at all.
    title_marks: list[tuple[int, int]]
    snippet: SearchSnippetOut
    #: Life-fact names that put this entry in the results ("found because you searched for
    #: a person"). Empty for an ordinary text match.
    matched_names: list[str]
    status: EntryStatus
    occurred_precision: OccurredPrecision
    occurred_start: date | None
    occurred_end: date | None
    era_label: str | None
    created_at: datetime

    @classmethod
    def from_hit(cls, hit: "SearchHit") -> "SearchHitOut":
        """Serialise explicitly. `hit.entry` is a live ORM `Entry`, and `model_validate` on
        it would put whatever columns get added later onto the wire by default."""
        entry = hit.entry
        return cls(
            entry_id=entry.id,
            journal_id=entry.journal_id,
            title=entry.title,
            title_marks=list(hit.title_marks),
            snippet=SearchSnippetOut(text=hit.snippet.text, marks=list(hit.snippet.marks)),
            matched_names=list(hit.matched_names),
            status=entry.status,
            occurred_precision=entry.occurred_precision,
            occurred_start=entry.occurred_start,
            occurred_end=entry.occurred_end,
            era_label=entry.era_label,
            created_at=entry.created_at,
        )


class SearchGroupOut(BaseModel):
    """Every hit from one journal, under that journal's identity.

    The journaler's display name rides along so a Viewer holding two grants reads "Mary's
    journal" and "Ruth's journal" rather than two ids — and so the client needs no second
    request while the results are already on screen.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    hits: list[SearchHitOut]


class SearchOut(BaseModel):
    """A whole result set, and where it came from.

    `source` is `"server"` here and `"device"` when the client falls back to its Dexie
    mirror. Both shapes are the same type on purpose: the UI renders one component and shows
    one status chip, rather than having a real path and a degraded path. It matters because
    the two are not equivalent — revoking a grant changes no entry's `rev`, so an incremental
    pull revisits nothing and a device keeps stale mirror rows until the next cursor-0
    re-mirror. Server results are current; device results may not be, and the chip says so.
    """

    #: What was actually searched: the query trimmed, with tag-shaped runs stripped. The screen
    #: names this rather than the raw typing, so it never reports back words the search ignored.
    query: str
    source: Literal["server", "device"]
    groups: list[SearchGroupOut]
    #: True when the cap was hit. The UI says "showing the first 50", never silently lies.
    truncated: bool

    @classmethod
    def from_results(cls, results: "SearchResults") -> "SearchOut":
        return cls(
            query=results.query,
            source="server",
            groups=[
                SearchGroupOut(
                    journal_id=group.journal_id,
                    journal_title=group.journal_title,
                    journaler_display_name=group.journaler_display_name,
                    hits=[SearchHitOut.from_hit(hit) for hit in group.hits],
                )
                for group in results.groups
            ],
            truncated=results.truncated,
        )


class PromptReorderIn(BaseModel):
    # `ge=0`: positions are an ordering within the custom pile, and a negative one would sort
    # above the frontmost question with no way to reach it from the admin controls.
    position: int = Field(ge=0)


class PromptPreviewIn(BaseModel):
    """A template the composer is asking about. Nothing is written for this request.

    Same 1–280 bound and same strip-then-validate rule as `PromptComposeIn`: previewing text
    the composer could not then submit would be a preview of nothing.
    """

    template_text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("template_text")(_strip_required_text)


class FanoutInstanceOut(BaseModel):
    """One concrete question a fan-out would queue, and the life fact it is about."""

    model_config = ConfigDict(from_attributes=True)

    fact_id: str
    fact_name: str
    text: str


class PromptPreviewOut(BaseModel):
    """What composing this template would do, before anything lands in an elder's pile.

    `count` is what the composer renders as "This will become 4 questions", and `instances`
    is the exact list shown underneath it — a fan-out creates more than it shows, so the
    preview must say precisely how much more.

    For a template that is *not* a fan-out, `is_fanout` is false, `count` is 0, and
    `rendered_text` carries the single question that would be composed instead.
    """

    is_fanout: bool
    relation: str | None
    count: int
    instances: list[FanoutInstanceOut]
    resolved: bool
    missing: list[str]
    rendered_text: str

    @classmethod
    def from_preview(cls, preview: "FanoutPreview") -> "PromptPreviewOut":
        return cls(
            is_fanout=preview.is_fanout,
            relation=preview.relation,
            count=preview.count,
            instances=[FanoutInstanceOut.model_validate(one) for one in preview.instances],
            resolved=preview.resolved,
            missing=sorted(preview.missing),
            rendered_text=preview.rendered_text,
        )


class FanoutComposeIn(BaseModel):
    """The template to queue. Deliberately a separate model from `PromptPreviewIn` so the
    preview and the queue can diverge later without a breaking change to either."""

    template_text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("template_text")(_strip_required_text)


class FanoutComposeOut(BaseModel):
    """The questions a fan-out queued, and the template row that produced them.

    `parent` is `None` when the template turned out not to be a fan-out at all — one plain
    question was composed and `prompts` holds it alone.
    """

    parent: PromptOut | None
    prompts: list[PromptOut]

    @classmethod
    def from_prompts(cls, composed: "Sequence[Prompt]") -> "FanoutComposeOut":
        """Split `compose_fanout`'s return into its parent and its children.

        The parent is identifiable by its state rather than its position in the list, so the
        fall-through case (a single `pile` prompt from `compose_custom`) needs no flag.
        """
        head, *rest = composed
        if head.state is PromptState.template:
            return cls(
                parent=PromptOut.model_validate(head),
                prompts=[PromptOut.model_validate(child) for child in rest],
            )
        return cls(parent=None, prompts=[PromptOut.model_validate(one) for one in composed])


def _strip_required_name(value: str) -> str:
    """A fact's name, stripped, must still have words in it.

    Runs *after* `min_length` (Pydantic v2 `mode="after"` default), so `""` is caught by the
    length bound and `"   "` here — the same ordering `PromptComposeIn._strip_text` relies on.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("A detail needs a name.")
    return cleaned


class LifeFactOut(BaseModel):
    """A life fact as a Journaler or Steward sees it, including who suggested it."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    kind: LifeFactKind
    role: str | None
    relation: Relation | None
    name: str
    birth_year: int | None
    death_year: int | None
    start_year: int | None
    end_year: int | None
    details: dict[str, Any]
    status: LifeFactStatus
    suggested_by_person_id: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int


class LifeFactCreate(BaseModel):
    """A fact the Journaler (or Steward, on their behalf) records through the guided form.

    Years are bounded to the plausible window `agemath.is_plausible_birth_year` uses, so an
    obvious typo is a 422 before it ever reaches the service's own sanity checks.
    """

    kind: LifeFactKind
    name: str = Field(min_length=1, max_length=120)
    role: str | None = None
    relation: Relation | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)
    death_year: int | None = Field(default=None, ge=1800, le=3000)
    start_year: int | None = Field(default=None, ge=1800, le=3000)
    end_year: int | None = Field(default=None, ge=1800, le=3000)
    details: dict[str, Any] = Field(default_factory=dict)

    _strip_name = field_validator("name")(_strip_required_name)


class LifeFactPatch(BaseModel):
    """A partial edit. The router sends `model_dump(exclude_unset=True)`.

    Every field is optional so "not sent" and "explicitly set" stay different things; an
    all-empty body is rejected rather than burning a rev on a no-op (mirrors `EntryPatch`).
    """

    kind: LifeFactKind | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = None
    relation: Relation | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)
    death_year: int | None = Field(default=None, ge=1800, le=3000)
    start_year: int | None = Field(default=None, ge=1800, le=3000)
    end_year: int | None = Field(default=None, ge=1800, le=3000)
    details: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _strip_optional_name(cls, value: str | None) -> str | None:
        return None if value is None else _strip_required_name(value)

    @model_validator(mode="after")
    def _reject_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("There is nothing to change here.")
        return self


class LifeFactSuggestIn(BaseModel):
    """A Viewer proposing a fact somebody has to confirm.

    Deliberately the narrowest input surface here — no `details` blob, no `start`/`end`/`death`
    years — because an unconfirmed guess should carry only what a confirmer can quickly check.
    """

    kind: LifeFactKind
    name: str = Field(min_length=1, max_length=120)
    relation: Relation | None = None
    role: str | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)

    _strip_name = field_validator("name")(_strip_required_name)


class DrawIn(BaseModel):
    # False: "give me a question" (offer the next one, or return the current). True: "a
    # different question" — return the current one to the pile and offer a genuinely new one.
    shuffle: bool = False


class CadenceUpdate(BaseModel):
    cadence: Cadence
    cadence_n: int | None = None
    timezone: str = "UTC"

    @model_validator(mode="after")
    def _check_cadence(self) -> Self:
        """`every_n_days` is meaningless without a positive count, and a cadence in an
        unknown timezone would silently never fire — reject both as 422 rather than store a
        journal that never surfaces a question."""
        if self.cadence is Cadence.every_n_days and (self.cadence_n is None or self.cadence_n < 1):
            raise ValueError("Choose how many days between questions (at least 1).")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("That isn't a timezone we recognise.") from error
        return self


class TombstoneOut(BaseModel):
    """A row the client must drop from its mirror.

    Deliberately covers two cases with one shape: the row was tombstoned (`deleted_at`
    set), or it is simply no longer visible to this caller. A disposable mirror needs the
    same action in both cases — forget it — and carrying only the id means an invisible
    row never leaks its content on the way out.
    """

    id: str
    rev: int


class SyncPullIn(BaseModel):
    # 0 means "I have nothing; send me everything" — the full re-mirror the disposable-
    # mirror design relies on being cheap.
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=200, ge=1, le=1000)


class SyncPullOut(BaseModel):
    entries: list[EntryOut]
    prompts: list[PromptOut]
    facts: list[LifeFactOut]
    reactions: list[ReactionOut]
    # Split by entity rather than one list carrying an `entity` tag: it makes each side of
    # the client's mirror-apply pass a plain iteration, not a filter.
    entry_tombstones: list[TombstoneOut]
    prompt_tombstones: list[TombstoneOut]
    fact_tombstones: list[TombstoneOut]
    reaction_tombstones: list[TombstoneOut]
    # The highest rev the client may now claim to hold. Never advanced past a row that
    # was cut by the limit, or the skipped rows would be invisible forever.
    new_cursor: int
    has_more: bool


# Verbs legal per entity (the server rejects an illegal pairing as `rejected`, not 422 —
# a malformed-but-well-typed op must not take the rest of the batch down with it):
#   entry:  create, update, publish, trash, restore, set_visibility
#   prompt: create, skip, snooze, reorder, answer, retire
#   fact:   create, update, trash, restore, confirm
#   reaction: set   (payload {entry_id, emoji, on} — one verb carrying the desired state, see
#                    plans/entry-reactions/strategy-entry-reactions.md)
SyncAction = Literal[
    "create",
    "update",
    "publish",
    "trash",
    "restore",
    "set_visibility",
    "skip",
    "snooze",
    "reorder",
    "answer",
    "retire",
    "confirm",
    "set",
]


class SyncOpIn(BaseModel):
    """One client intent. `op_id` is the idempotency key and is never server-generated."""

    op_id: str = Field(min_length=1, max_length=36)
    entity: Literal["entry", "prompt", "fact", "reaction"]
    action: SyncAction
    # Client-minted UUIDv7 (see models/base.py:new_id). Required for every action including
    # `create`, so an offline row has a stable identity from the first keystroke.
    entity_id: str = Field(min_length=1, max_length=36)
    payload: dict[str, Any] = Field(default_factory=dict)
    # Only meaningful for `update`. None means "I did not track a base" and skips the
    # conflict check entirely.
    base_rev: int | None = None


class SyncPushIn(BaseModel):
    # Bounded so one push cannot pin the single SQLite writer for an unbounded time.
    ops: list[SyncOpIn] = Field(default_factory=list, max_length=200)


class SyncOpResult(BaseModel):
    """What happened to one op.

    `rejected` is a deliberate addition to ARCHITECTURE's `applied | duplicate | conflict`.
    Without it, an op that can never succeed (the entry is in the trash, the journal is not
    the caller's) would sit at the head of the outbox and retry forever, blocking every
    write queued behind it. The client drops a `rejected` op and surfaces nothing — the
    entry is already correct on the server.
    """

    op_id: str
    status: Literal["applied", "duplicate", "conflict", "rejected"]
    # The authoritative server row after the op. Present for every status except a
    # `rejected` op whose target does not exist. Exactly one of `entry`/`prompt`/`fact`/
    # `reaction` is set, matching the op's `entity` — except `reaction`, which is also null on
    # an applied clear that had nothing to clear.
    entry: EntryOut | None = None
    # Only on `conflict`: the private draft copy holding the losing text.
    conflict_entry: EntryOut | None = None
    prompt: PromptOut | None = None
    fact: LifeFactOut | None = None
    reaction: ReactionOut | None = None
    # Only on `rejected`: plain-language copy, logged client-side, never shown as a dialog.
    detail: str | None = None


class SyncPushOut(BaseModel):
    results: list[SyncOpResult]


class ImportPersonOut(BaseModel):
    """One archive person and how the Steward's screen suggests handling them."""

    archive_person_id: str
    display_name: str
    match: str
    local_person_id: str | None
    is_journaler: bool
    has_grant_in_archive: bool
    suggested_action: str
    suggested_restore_grant: bool


class ImportCountsOut(BaseModel):
    new: int
    updated: int
    identical: int
    conflict: int


class ImportConflictOut(BaseModel):
    """One record the archive and this instance disagree about, named for the diff screen."""

    collection: str
    key: str
    title: str | None
    reason: str


#: The archive field a conflict's display title is drawn from, per collection. Collections
#: with no natural title (grants, audiences, audience_members, entry_shares) never produce a
#: `conflict` disposition in the first place (see `importer/plan.py`), so they need none.
_CONFLICT_TITLE_FIELD: dict[str, str] = {
    "journal": "title",
    "people": "display_name",
    "life_facts": "name",
    "entries": "title",
    "prompts": "rendered_text",
}


def _conflict_title(collection: str, record: dict[str, Any] | None) -> str | None:
    if record is None:
        return None
    field = _CONFLICT_TITLE_FIELD.get(collection)
    if field is None:
        return None
    value = record.get(field)
    return value if isinstance(value, str) and value else None


class ImportPlanOut(BaseModel):
    """What an import would do, for the Steward's review screen before anything is written."""

    format_version: int
    archive_instance_id: str
    local_instance_id: str
    same_lineage: bool
    journal_id: str
    journal_title: str
    journaler_display_name: str
    generated_at: datetime
    totals: ImportCountsOut
    by_collection: dict[str, ImportCountsOut]
    conflicts: list[ImportConflictOut]
    people: list[ImportPersonOut]

    @classmethod
    def from_plan(cls, plan: "ImportPlan", archive: "Archive") -> Self:
        archive_records: dict[str, list[dict[str, Any]]] = {
            "journal": [archive.journal],
            "people": archive.people,
            "grants": archive.grants,
            "audiences": archive.audiences,
            "audience_members": archive.audience_members,
            "life_facts": archive.life_facts,
            "entries": archive.entries,
            "prompts": archive.prompts,
            "entry_shares": archive.entry_shares,
        }
        records_by_key = {
            collection: {key_of(f"data/{collection}.json", record): record for record in records}
            for collection, records in archive_records.items()
        }

        # Capped at 50: a diff screen a Steward can actually read, not a dump of every row a
        # heavily-diverged archive disagrees about.
        conflicts = [
            ImportConflictOut(
                collection=record.collection,
                key=record.key,
                title=_conflict_title(
                    record.collection, records_by_key[record.collection].get(record.key)
                ),
                reason=record.reason,
            )
            for record in plan.records
            if record.disposition == Disposition.conflict
        ][:50]

        counts = plan.counts()
        return cls(
            format_version=archive.manifest["format_version"],
            archive_instance_id=plan.archive_instance_id,
            local_instance_id=plan.local_instance_id,
            same_lineage=plan.same_lineage,
            journal_id=plan.journal_id,
            journal_title=plan.journal_title,
            journaler_display_name=plan.journaler_display_name,
            generated_at=archive.manifest["generated_at"],
            totals=ImportCountsOut(**plan.totals()),
            by_collection={
                collection: ImportCountsOut(**tally) for collection, tally in counts.items()
            },
            conflicts=conflicts,
            people=[
                ImportPersonOut(
                    archive_person_id=candidate.archive_person_id,
                    display_name=candidate.display_name,
                    match=candidate.match.value,
                    local_person_id=candidate.local_person_id,
                    is_journaler=candidate.is_journaler,
                    has_grant_in_archive=candidate.has_grant_in_archive,
                    suggested_action=candidate.suggested_action.value,
                    suggested_restore_grant=candidate.already_has_local_grant,
                )
                for candidate in plan.people
            ],
        )


class ImportDecisionIn(BaseModel):
    """One of the Steward's choices about an archive person, submitted back with `/apply`."""

    archive_person_id: str
    action: Literal["map", "create", "skip"]
    local_person_id: str | None = None
    restore_grant: bool = False


class ImportResultOut(BaseModel):
    applied: dict[str, ImportCountsOut]
    totals: ImportCountsOut
    conflict_copy_ids: list[str]
    created_person_ids: list[str]
    restored_grant_person_ids: list[str]
    skipped_person_ids: list[str]
    dropped_references: int

    @classmethod
    def from_result(cls, result: "ImportResult") -> Self:
        applied = {
            collection: ImportCountsOut(**tally) for collection, tally in result.applied.items()
        }
        totals = ImportCountsOut(
            new=sum(tally.new for tally in applied.values()),
            updated=sum(tally.updated for tally in applied.values()),
            identical=sum(tally.identical for tally in applied.values()),
            conflict=sum(tally.conflict for tally in applied.values()),
        )
        return cls(
            applied=applied,
            totals=totals,
            conflict_copy_ids=result.conflict_copy_ids,
            created_person_ids=result.created_person_ids,
            restored_grant_person_ids=result.restored_grant_person_ids,
            skipped_person_ids=result.skipped_person_ids,
            dropped_references=result.dropped_references,
        )
