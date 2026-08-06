"""Seed the entry content matrix: every combination of status, visibility, trash and dates.

Every write goes through `journals.service` so `entry_fts` is populated, `rev` is stamped, and
share rows follow the same validation the API applies. Marjorie's specs cover the matrix; a
much smaller table on Harold's journal exists so his home screen is not empty either.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from evertold.demo_seed.personas import DemoWorld
from evertold.journals.service import (
    create_conflict_copy,
    create_entry,
    publish_entry,
    set_visibility,
    trash_entry,
)
from evertold.models import Entry, OccurredPrecision, Visibility


@dataclass(frozen=True)
class EntrySpec:
    key: str
    title: str | None
    body: str
    publish: bool = True
    visibility: Visibility = Visibility.standing
    share_audiences: tuple[str, ...] = ()  # audience *names* on this journal
    share_people: tuple[str, ...] = ()  # persona keys
    trash: bool = False
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None


# A single long paragraph, kept as a module constant rather than generated, so it is stable
# across runs and gives the Find screen and reading view something substantial to render.
_LONG_READ_BODY = (
    "Biscuit came to us the same spring the elm out front finally had to come down, and I have "
    "never been able to think of one without the other. Harold found her shivering under the "
    "porch steps during a storm that knocked half the shingles loose, no bigger than a loaf of "
    "bread, and by the time he'd coaxed her out with a saucer of milk she had already decided "
    "the whole house belonged to her. We never did find out what she was mixed with — some "
    "terrier, certainly, and something with those short legs and that stubborn set to the jaw — "
    "but the children fell in love with her before the vet even had a chance to look her over, "
    "and that was that. She slept at the foot of Nina's bed every night for the better part of a "
    "decade, curled into the exact same dent in the quilt no matter how many times I washed and "
    "straightened it, and she had opinions about everyone who came through that front door. The "
    "mailman she tolerated. The man who came to read the gas meter she barked at without fail, "
    "every single month, as though she had never once seen him before and never would again. "
    "Alan used to test her by walking up the drive in Harold's coat and hat, thinking he could "
    "fool her, and every single time she saw straight through it before he'd cleared the mailbox. "
    "I remember the county fair the summer Ruth turned twelve, how Biscuit rode the whole way "
    "there with her head out the truck window, ears back, tongue out, looking for all the world "
    "like she'd arranged the trip herself. She wasn't allowed past the gate, of course, so she "
    "spent the afternoon tied to a stake by the truck with a bowl of water and a view of the "
    "midway, and every time we walked past to check on her she'd stand up on her hind legs "
    "against the rope like she meant to march the whole family home herself. She hated the sound "
    "of the Ferris wheel's motor starting up, hated fireworks even more, and spent every Fourth "
    "of July for twelve years pressed flat under the kitchen table until the last pop had faded "
    "from the sky. But she loved the icebox door — the particular creak it made — and would come "
    "running from wherever she was in the house the instant she heard it, certain, every single "
    "time, that this was finally the occasion someone had decided to feed her something off a "
    "plate. Mostly she was right. She got slower the last couple of winters, stiff in the hips, "
    "content to lie by the stove instead of chasing the barn cats the way she used to, and when "
    "she finally went it was quietly, in her sleep, in that same dent in Nina's old quilt, which "
    "by then lived on a cedar chest by the window where the afternoon sun came in. Harold dug a "
    "spot for her under the elm that used to stand out front, or rather where it used to stand, "
    "and put a flat stone over it that he never did get around to carving anything into, though "
    "he always meant to. I still hear that icebox door creak sometimes and, for just a half a "
    "second before I catch myself, listen for her nails on the linoleum. Forty years on a farm "
    "means you bury a great many animals, more than I could ever list here even if I tried, but "
    "Biscuit is the one who still gets a whole paragraph to herself, and I don't imagine that "
    "will ever change. Some creatures just decide a family is theirs to keep, and there is "
    "nothing to do but let them."
)

MARJORIE_ENTRY_SPECS: tuple[EntrySpec, ...] = (
    EntrySpec(
        key="draft_standing",
        title="The tin sled",
        body=(
            "The first snow always makes me think of the tin sled Harold's father welded "
            "together one winter. It screeched down Miller's hill like a kettle coming to a "
            "boil. We'd walk back up dragging it by a frayed rope, breath showing in the cold. "
            "I still keep it in the garage, dented as ever."
        ),
        publish=False,
    ),
    EntrySpec(
        key="draft_private",
        title="What's in the cedar chest",
        body=(
            "There are things I only keep in the cedar chest at the foot of the bed. Letters I "
            "never sent, a lock of hair, a ticket stub from a night I won't write about here. "
            "Some memories are mine alone to hold."
        ),
        publish=False,
        visibility=Visibility.private,
    ),
    EntrySpec(
        key="published_standing",
        title="The Ferris wheel",
        body=(
            "The summer the county fair came back after the war, Harold took me on the Ferris "
            "wheel three times running. We could see clear over the tents to the river from the "
            "top. I remember laughing so hard up there that the man running it stopped the "
            "wheel to ask if I was all right. That was the summer everything felt possible "
            "again."
        ),
        occurred_precision=OccurredPrecision.exact,
        occurred_start=date(1959, 8, 14),
    ),
    EntrySpec(
        key="published_private",
        title="My mother's rosewood piano",
        body=(
            "My mother's rosewood piano sat untouched for years after she passed, until Nina "
            "finally learned to coax a tune out of it. I still can't bring myself to have it "
            "tuned properly — some of the flat notes are hers."
        ),
        visibility=Visibility.private,
        occurred_precision=OccurredPrecision.year,
        occurred_start=date(1961, 1, 1),
    ),
    EntrySpec(
        key="custom_audience",
        title="The copper kettle",
        body=(
            "The copper kettle on the stove has whistled through every argument and every "
            "reconciliation this family has ever had. I bought it the week we moved into this "
            "house and never once wanted to replace it. Grandchildren, ask me about it "
            "sometime — every dent has a story."
        ),
        visibility=Visibility.custom,
        share_audiences=("Grandchildren",),
    ),
    EntrySpec(
        key="custom_person",
        title="The porch swing",
        body=(
            "Ruth, do you remember the porch swing your grandfather built the summer you turned "
            "six? You'd beg to be pushed until your father's arms gave out, and then beg some "
            "more."
        ),
        visibility=Visibility.custom,
        share_people=("ruth",),
    ),
    EntrySpec(
        key="custom_audience_and_person",
        title="The barn cats",
        body=(
            "The barn cats bred faster than we could ever name them, and Alan swore he'd "
            "counted eleven one August. Ruth, you cried for a week when the gray one "
            "disappeared. I still think about that gray cat sometimes."
        ),
        visibility=Visibility.custom,
        share_audiences=("Just Ruth",),
        share_people=("alan",),
    ),
    EntrySpec(
        key="trashed_published",
        title="The broken clock",
        body=(
            "The broken clock in the hallway stopped the day your grandfather died and I never "
            "had the heart to fix it. I said I'd write about this properly one day — some days "
            "it's easier not to look at."
        ),
        trash=True,
    ),
    EntrySpec(
        key="trashed_draft",
        title="The attic trunk",
        body=(
            "I started writing about the attic trunk and what's folded inside it, and then "
            "thought better of it. Not tonight."
        ),
        publish=False,
        trash=True,
    ),
    EntrySpec(
        key="dated_range",
        title="The Formica table",
        body=(
            "For years the Formica table in the kitchen was where every homework assignment, "
            "every hard conversation, and every Thanksgiving pie got made. Those were good, "
            "busy years. I wouldn't trade the scratches on that tabletop for a new one even "
            "now."
        ),
        occurred_precision=OccurredPrecision.range,
        occurred_start=date(1968, 6, 1),
        occurred_end=date(1972, 9, 30),
    ),
    EntrySpec(
        key="dated_era",
        title="The transistor radio",
        body=(
            "The transistor radio on the windowsill was always tuned to the same station back "
            "then, and the kitchen smelled like something baking more days than not. I'd have "
            "the news on low while I worked, just to feel like the world was still turning "
            "outside our little house."
        ),
        occurred_precision=OccurredPrecision.era,
        era_label="When the children were small",
    ),
    EntrySpec(
        key="untitled",
        title=None,
        body=(
            "You could set a clock by the church bell on Sunday mornings, and half the street "
            "would still be in their housecoats when it rang. I never minded being one of the "
            "late ones."
        ),
    ),
    EntrySpec(
        key="long_read",
        title="Biscuit",
        body=_LONG_READ_BODY,
    ),
    EntrySpec(
        key="conflict_parent",
        title="The wedding quilt",
        body=(
            "The wedding quilt took my mother and my aunts the better part of a winter to "
            "finish, stitch by stitch at the kitchen table. I have never let anyone wash it in "
            "a machine, not once in fifty years."
        ),
    ),
)

HAROLD_ENTRY_SPECS: tuple[EntrySpec, ...] = (
    EntrySpec(
        key="harold_published_standing",
        title="The workshop bench",
        body=(
            "I built that workbench in the garage the year we moved in and it has outlasted "
            "three houses' worth of tools laid on top of it. Every scorch mark has a story I "
            "could probably still tell you."
        ),
    ),
    EntrySpec(
        key="harold_published_second",
        title="Toledo winters",
        body=(
            "Toledo winters off the lake could take the paint off a barn door, and we lost "
            "power more Christmases than I can count. We always had the fireplace going and "
            "somebody's cousin asleep on the couch by nine."
        ),
    ),
    EntrySpec(
        key="harold_draft",
        title="The fishing boat",
        body=(
            "I keep meaning to finish writing about the fishing boat Sam and I patched up one "
            "summer. It never did float quite right, but it got us out on the lake."
        ),
        publish=False,
    ),
    EntrySpec(
        key="harold_custom_person",
        title="Sam's first catch",
        body=(
            "Sam, you still owe me a rematch for that bass you pulled up off the dock — I've "
            "never let you forget it and I don't plan to start now."
        ),
        visibility=Visibility.custom,
        share_people=("sam",),
    ),
)


def _seed_journal_entries(
    session: Session, world: DemoWorld, journaler_key: str, specs: tuple[EntrySpec, ...]
) -> None:
    person_id = world.person_ids[journaler_key]
    journal_id = world.journal_ids[journaler_key]

    for spec in specs:
        entry = create_entry(
            session,
            person_id,
            journal_id,
            title=spec.title,
            body=spec.body,
            visibility=spec.visibility,
            occurred_precision=spec.occurred_precision,
            occurred_start=spec.occurred_start,
            occurred_end=spec.occurred_end,
            era_label=spec.era_label,
        )
        if spec.publish:
            publish_entry(session, person_id, entry.id)
        if spec.visibility is Visibility.custom:
            # Must run before the trash step below: `set_visibility` rejects a trashed entry.
            set_visibility(
                session,
                person_id,
                entry.id,
                visibility=Visibility.custom,
                audience_ids=[
                    world.audience_ids[(journaler_key, name)] for name in spec.share_audiences
                ],
                person_ids=[world.person_ids[key] for key in spec.share_people],
            )
        if spec.trash:
            trash_entry(session, person_id, entry.id)
        world.entry_ids[spec.key] = entry.id


def seed_entries(session: Session, world: DemoWorld) -> None:
    """Fill Marjorie's and Harold's journals with the entry matrix, plus a conflict pair."""
    _seed_journal_entries(session, world, "marjorie", MARJORIE_ENTRY_SPECS)
    _seed_journal_entries(session, world, "harold", HAROLD_ENTRY_SPECS)

    parent = session.get(Entry, world.entry_ids["conflict_parent"])
    copy = create_conflict_copy(
        session,
        parent,
        fields={"body": parent.body + "\n\nI wrote this again on the iPad before it synced."},
    )
    world.entry_ids["conflict_copy"] = copy.id
