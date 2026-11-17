"""Schemas for the Steward's admin surface: people, grants, links, email, backups."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from evertold.api.schemas.common import normalize_optional_email
from evertold.models import LinkPurpose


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
    # Only `/forgot` mints `password_reset` links (BACKLOG #33), so an admin re-issue cannot.
    purpose: Literal["claim", "invite"] = "claim"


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


class AttachmentIntegrityOut(BaseModel):
    """Whether every `attachment` row still has its file on disk.

    Mirrors `attachments/integrity.py::IntegrityReport` field for field, plus `ok` — the one
    thing the Steward's screen actually leads with. A non-zero `missing_count` after a
    restore means the restore was database-only (Litestream replicates the database and not
    attachment files); the files need to come back from the restic snapshot.
    """

    attachment_count: int
    referenced_digest_count: int
    stored_blob_count: int
    missing_count: int
    missing_attachment_ids: list[str]
    orphan_count: int
    orphan_digests: list[str]
    corrupt_digests: list[str]
    deep: bool
    ok: bool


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


class DevicePatch(BaseModel):
    label: str = Field(min_length=1, max_length=100)

    @field_validator("label")
    @classmethod
    def _strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Label can't be blank.")
        return stripped


class QrIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
