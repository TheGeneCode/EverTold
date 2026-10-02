"""The demo cast, as data. No I/O — `people.py` turns these into rows."""

from dataclasses import dataclass, field

DEMO_PASSWORD = "demo-password"
DEMO_MARKER_FILENAME = ".demo-seed"
BACKUP_SUFFIX = ".pre-demo-reset.bak"

STEWARD_NAME = "Demo Steward"
STEWARD_EMAIL = "steward@demo.test"
STEWARD_PHONE = "555-0100"
# journaler key -> audience names, same shape as `ViewerSpec.memberships`. Makes the Steward
# multi-role, so the demo shows the admin header's switcher and the Viewer shell's way back.
STEWARD_MEMBERSHIPS: dict[str, tuple[str, ...]] = {"marjorie": ("Everyone",)}


@dataclass(frozen=True)
class JournalerSpec:
    key: str  # stable lookup key, e.g. "marjorie"
    display_name: str
    email: str
    journal_title: str
    timezone: str
    cadence: str  # a `Cadence` value, resolved in people.py
    cadence_n: int | None = None
    extra_audiences: tuple[str, ...] = ()  # beyond the starter audience
    default_audience: str | None = None  # name; None keeps the starter one


@dataclass(frozen=True)
class ViewerSpec:
    key: str
    display_name: str
    email: str
    # journaler key -> audience names to join on that journal
    memberships: dict[str, tuple[str, ...]] = field(default_factory=dict)


JOURNALERS: tuple[JournalerSpec, ...] = (
    JournalerSpec(
        key="marjorie",
        display_name="Marjorie Hale",
        email="marjorie@demo.test",
        journal_title="Marjorie's journal",
        timezone="America/New_York",
        cadence="daily",
        extra_audiences=("Grandchildren", "Just Ruth"),
    ),
    JournalerSpec(
        key="harold",
        display_name="Harold Hale",
        email="harold@demo.test",
        journal_title="Harold's journal",
        timezone="America/New_York",
        cadence="every_n_days",
        cadence_n=3,
    ),
)

VIEWERS: tuple[ViewerSpec, ...] = (
    # In the default audience *and* a narrow one — sees standing plus Just-Ruth entries.
    ViewerSpec("ruth", "Ruth Alvarez", "ruth@demo.test", {"marjorie": ("Everyone", "Just Ruth")}),
    # Cross-journal reader: both journals, and in Marjorie's Grandchildren audience.
    ViewerSpec(
        "alan",
        "Alan Hale",
        "alan@demo.test",
        {"marjorie": ("Everyone", "Grandchildren"), "harold": ("Family",)},
    ),
    # Deliberately NOT in the default audience: a grant alone must show no standing entries.
    ViewerSpec("dana", "Dana Kim", "dana@demo.test", {"marjorie": ("Grandchildren",)}),
    ViewerSpec("sam", "Sam Okafor", "sam@demo.test", {"harold": ("Family",)}),
)


@dataclass
class DemoWorld:
    """Everything phases 2 and 3 need to look up, keyed by persona key."""

    steward_id: str
    person_ids: dict[str, str]  # key -> person.id
    journal_ids: dict[str, str]  # journaler key -> journal.id
    audience_ids: dict[tuple[str, str], str]  # (journaler key, audience name) -> id
    claim_urls: dict[str, str]  # key -> /join#token
    entry_ids: dict[str, str] = field(default_factory=dict)  # filled in phase 2
    prompt_ids: dict[str, str] = field(default_factory=dict)  # filled in phase 2
