"""Schemas for auth, claim, and the signed-in person's own record."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evertold.api.schemas.common import normalize_optional_email
from evertold.auth.passwords import MIN_PASSWORD_LENGTH


class AuthStatusOut(BaseModel):
    """What the SPA needs before it can decide which screen to show."""

    setup_complete: bool
    signed_in: bool


class BootstrapIn(BaseModel):
    setup_code: str = Field(min_length=1, max_length=64)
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
    help-line phone number.

    `current_password` is required only when a Steward changes `email` (BACKLOG #34b): the
    reset path mails that address, so a stolen session must not be able to redirect it.
    Checked, never stored; ignored for everyone else and for a phone-only edit.
    """

    email: str | None = None
    phone: str | None = Field(default=None, max_length=64)
    current_password: str | None = Field(default=None, max_length=1024)

    _check_email = field_validator("email")(normalize_optional_email)

    @field_validator("phone")
    @classmethod
    def _blank_phone_is_none(cls, value: str | None) -> str | None:
        """Blank and whitespace mean "no number", not an empty footer link."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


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


class ClaimUnusableOut(BaseModel):
    """The one response for unknown / used / expired.

    It carries only the Steward's name so the page can say "ask Sam for a new link"
    without revealing which of the three actually happened.
    """

    steward_name: str


class ForgotPasswordIn(BaseModel):
    display_name: str = Field(max_length=100)


class ForgotPasswordOut(BaseModel):
    """Always the same shape, regardless of whether `display_name` matched anyone, whether
    they have an email on file, or whether mail is configured — see
    `strategy-steward-password-reset.md`'s Stack Decisions on non-enumeration."""


class ResetPasswordIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)


class HelpContactOut(BaseModel):
    """Who an elder calls when they are stuck (UX-PRINCIPLES §14).

    The name is public; the number is sent only to a browser that has held a session here
    (`phone` is None for a stranger). It deliberately carries nothing but those two.
    """

    steward_name: str
    phone: str | None
