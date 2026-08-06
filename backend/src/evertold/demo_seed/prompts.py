"""Seed the prompt matrix: every `PromptState`, a fan-out, and the pile/offered singleton dance.

`draw_reservoir` *offers* the question it draws, so a pile of reservoir questions is built by
drawing and immediately returning each one to the pile; a single `ensure_offered` at the end
leaves the journal with exactly one live "today's question".
"""

from datetime import timedelta

from sqlalchemy.orm import Session

from evertold.demo_seed.personas import DemoWorld
from evertold.journals.service import create_entry, publish_entry
from evertold.models.base import utcnow
from evertold.prompts.service import (
    compose_custom,
    compose_fanout,
    compose_viewer_prompt,
    draw_reservoir,
    ensure_offered,
    retire_prompt,
    return_to_pile,
    skip_prompt,
    snooze_prompt,
)

_RESERVOIR_PILE_DRAWS = 3


def seed_prompts(session: Session, world: DemoWorld) -> None:
    marjorie_id = world.person_ids["marjorie"]
    journal_id = world.journal_ids["marjorie"]
    steward_id = world.steward_id
    ruth_id = world.person_ids["ruth"]
    alan_id = world.person_ids["alan"]

    # 1. Reservoir pile: draw and immediately return to the pile, so it waits rather than
    # sitting "offered". The reservoir can run dry against a small demo fact set; stop early
    # rather than raising.
    for index in range(_RESERVOIR_PILE_DRAWS):
        drawn = draw_reservoir(session, journal_id)
        if drawn is None:
            break
        return_to_pile(session, marjorie_id, journal_id, drawn.id)
        world.prompt_ids[f"reservoir_pile_{index}"] = drawn.id

    # 2. Journaler-written custom question — exercises `{hometown}` rendering.
    custom_by_journaler = compose_custom(
        session,
        marjorie_id,
        journal_id,
        text="What did the kitchen in {hometown} smell like on a Sunday?",
        author_person_id=marjorie_id,
    )
    world.prompt_ids["custom_by_journaler"] = custom_by_journaler.id

    # 3. Steward-composed on the Journaler's behalf — the admin composer's path. The pile
    # shows the *author*, not the caller, as "From …".
    custom_by_steward = compose_custom(
        session,
        marjorie_id,
        journal_id,
        text="What did the kitchen in {hometown} smell like on a Sunday?",
        author_person_id=steward_id,
    )
    world.prompt_ids["custom_by_steward"] = custom_by_steward.id

    # 4. Viewer follow-up on a published, visible entry.
    followup_from_ruth = compose_viewer_prompt(
        session,
        ruth_id,
        journal_id,
        text="You mentioned the Ferris wheel — how old were you that summer?",
        about_entry_id=world.entry_ids["published_standing"],
    )
    world.prompt_ids["followup_from_ruth"] = followup_from_ruth.id

    # 5. Viewer free-standing ask.
    ask_from_alan = compose_viewer_prompt(
        session,
        alan_id,
        journal_id,
        text="What was Grandad like when you first met him?",
    )
    world.prompt_ids["ask_from_alan"] = ask_from_alan.id

    # 6. Snoozed.
    to_snooze = compose_custom(
        session,
        marjorie_id,
        journal_id,
        text="What was your favorite chore as a child, if you had one?",
        author_person_id=marjorie_id,
    )
    snooze_prompt(
        session, marjorie_id, journal_id, to_snooze.id, until=utcnow() + timedelta(days=3)
    )
    world.prompt_ids["snoozed"] = to_snooze.id

    # 7. Skipped.
    to_skip = compose_custom(
        session,
        marjorie_id,
        journal_id,
        text="What did your first apartment look like?",
        author_person_id=marjorie_id,
    )
    skip_prompt(session, marjorie_id, journal_id, to_skip.id)
    world.prompt_ids["skipped"] = to_skip.id

    # 8. Retired (soft-deleted).
    to_retire = compose_custom(
        session,
        marjorie_id,
        journal_id,
        text="What was the first car you ever drove?",
        author_person_id=marjorie_id,
    )
    retire_prompt(session, marjorie_id, journal_id, to_retire.id)
    world.prompt_ids["retired"] = to_retire.id

    # 9. Fan-out: one `template` parent plus one child per seeded sibling (Alan, Ruth).
    fanout_result = compose_fanout(
        session,
        marjorie_id,
        journal_id,
        template_text="What do you remember most about {each sibling}?",
        author_person_id=marjorie_id,
    )
    _parent, *fanout_children = fanout_result
    world.prompt_ids["fanout_child_0"] = fanout_children[0].id
    world.prompt_ids["fanout_child_1"] = fanout_children[1].id
    world.prompt_ids["fanout_parent"] = fanout_children[0].parent_prompt_id

    # 10. Answered — answers Alan's own free-standing ask (a Viewer-authored prompt), not a
    # journaler-authored one: `record_answer` only notifies when the prompt's author isn't the
    # journal's own Journaler, so answering `ask_from_alan` is what actually rings Alan's bell.
    # `create_entry` flips the prompt to `answered` atomically; publishing raises the
    # notification.
    answer_entry = create_entry(
        session,
        marjorie_id,
        journal_id,
        title="Answering that question",
        body=(
            "Loud, mostly — that's what I remember first. He walked into your "
            "great-grandmother's kitchen with mud still on his boots and had everyone "
            "laughing before he'd said a proper hello. It took him three visits to work up "
            "the nerve to ask if he could walk me home, though he'll tell you now it was "
            "only one."
        ),
        answered_prompt_id=ask_from_alan.id,
    )
    publish_entry(session, marjorie_id, answer_entry.id)
    world.prompt_ids["answered"] = ask_from_alan.id
    world.entry_ids["answered_entry"] = answer_entry.id

    # 11. Today's question — run last so the journal ends with exactly one live offer.
    offered = ensure_offered(session, journal_id)
    if offered is not None:
        world.prompt_ids["offered"] = offered.id

    # Harold: just enough that his home screen is not blank.
    ensure_offered(session, world.journal_ids["harold"])
