"""Schemas for the notification bell and per-person email preferences."""

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    # Type-only: schemas describe the wire, and importing a domain service at runtime would
    # invert that layering (every router imports schemas, not the other way round).
    from evertold.notifications.service import NotificationView
    from evertold.paging import Page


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


class NotificationPageOut(BaseModel):
    """One page of the bell's notifications, plus whether more follow."""

    items: list[NotificationOut]
    has_more: bool
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "Page[NotificationView]") -> "NotificationPageOut":
        return cls(
            items=[NotificationOut.from_view(view) for view in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )
