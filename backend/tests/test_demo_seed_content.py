"""Tests for demo seed content: entries, prompts, visibility, search, and bulk generation."""

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.demo_seed import prompts as demo_prompts_module
from evertold.demo_seed.__main__ import _collect_counts
from evertold.demo_seed.bulk import seed_bulk
from evertold.demo_seed.entries import seed_entries
from evertold.demo_seed.facts import seed_facts
from evertold.demo_seed.people import seed_people
from evertold.demo_seed.personas import DemoWorld
from evertold.demo_seed.prompts import seed_prompts
from evertold.demo_seed.report import print_report, write_manifest
from evertold.journals.service import create_conflict_copy, list_journals
from evertold.journals.visibility import visible_entry_filter
from evertold.migrations import upgrade_to_head
from evertold.models import (
    Entry,
    EntryStatus,
    LifeFact,
    Notification,
    Prompt,
    PromptSource,
    PromptState,
    Visibility,
)
from evertold.prompts.reservoir import load_reservoir
from evertold.search import service as search_service


def _seeded(session: Session) -> DemoWorld:
    world = seed_people(session)
    seed_facts(session, world)
    seed_entries(session, world)
    seed_prompts(session, world)
    return world


def test_entry_matrix_covers_every_status_and_visibility(db_session: Session) -> None:
    """Marjorie's journal has >= 14 entries with all status/visibility combinations."""
    world = _seeded(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    entries = (
        db_session.execute(sa.select(Entry).where(Entry.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )

    assert len(entries) >= 14

    pairs = {(e.status, e.visibility) for e in entries}
    required_pairs = {
        (EntryStatus.draft, Visibility.standing),
        (EntryStatus.draft, Visibility.private),
        (EntryStatus.published, Visibility.standing),
        (EntryStatus.published, Visibility.private),
        (EntryStatus.published, Visibility.custom),
    }
    assert required_pairs.issubset(pairs)


def test_two_entries_are_in_the_trash(db_session: Session) -> None:
    """Exactly 2 entries have deleted_at set."""
    world = _seeded(db_session)

    trashed = (
        db_session.execute(sa.select(Entry).where(Entry.deleted_at.is_not(None))).scalars().all()
    )

    assert len(trashed) == 2
    trashed_ids = {e.id for e in trashed}
    expected_ids = {
        world.entry_ids["trashed_published"],
        world.entry_ids["trashed_draft"],
    }
    assert trashed_ids == expected_ids


def test_conflict_copy_is_draft_private_and_linked(db_session: Session) -> None:
    """Conflict copy is draft, private, and linked to its parent."""
    world = _seeded(db_session)

    copy = db_session.get(Entry, world.entry_ids["conflict_copy"])
    parent = db_session.get(Entry, world.entry_ids["conflict_parent"])

    assert copy.status == EntryStatus.draft
    assert copy.visibility == Visibility.private
    assert copy.conflict_of_entry_id == parent.id


def test_journaler_sees_every_entry_including_trash(db_session: Session) -> None:
    """Marjorie sees every entry on her journal including trashed ones."""
    world = _seeded(db_session)
    marjorie_id = world.person_ids["marjorie"]

    visible_ids = {
        e.id
        for e in db_session.execute(
            sa.select(Entry).where(visible_entry_filter(marjorie_id))
        ).scalars()
    }

    marjorie_entries = {
        key: eid for key, eid in world.entry_ids.items() if not key.startswith("harold_")
    }
    assert set(marjorie_entries.values()).issubset(visible_ids)


def test_ruth_sees_standing_and_her_shares_only(db_session: Session) -> None:
    """Ruth sees standing entries and entries explicitly shared with her."""
    world = _seeded(db_session)
    ruth_id = world.person_ids["ruth"]

    visible_ids = {
        e.id
        for e in db_session.execute(sa.select(Entry).where(visible_entry_filter(ruth_id))).scalars()
    }

    should_see = {
        world.entry_ids["published_standing"],
        world.entry_ids["custom_person"],
        world.entry_ids["custom_audience_and_person"],
    }
    should_not_see = {
        world.entry_ids["draft_standing"],
        world.entry_ids["draft_private"],
        world.entry_ids["published_private"],
        world.entry_ids["trashed_published"],
        world.entry_ids["custom_audience"],
        world.entry_ids["conflict_copy"],
    }

    assert should_see.issubset(visible_ids)
    assert should_not_see.isdisjoint(visible_ids)


def test_dana_sees_no_standing_entries(db_session: Session) -> None:
    """Dana has a grant but no default audience membership, so standing entries are not visible."""
    world = _seeded(db_session)
    dana_id = world.person_ids["dana"]

    visible_ids = {
        e.id
        for e in db_session.execute(sa.select(Entry).where(visible_entry_filter(dana_id))).scalars()
    }

    assert world.entry_ids["published_standing"] not in visible_ids
    assert world.entry_ids["custom_audience"] in visible_ids


def test_alan_sees_both_journals(db_session: Session) -> None:
    """Alan has grants on both Marjorie's and Harold's journals."""
    world = _seeded(db_session)
    alan_id = world.person_ids["alan"]

    journals = list_journals(db_session, alan_id)
    assert len(journals) == 2


def test_sam_sees_only_harolds_journal(db_session: Session) -> None:
    """Sam can only see Harold's entries, not Marjorie's."""
    world = _seeded(db_session)
    sam_id = world.person_ids["sam"]

    visible_ids = {
        e.id
        for e in db_session.execute(sa.select(Entry).where(visible_entry_filter(sam_id))).scalars()
    }

    assert world.entry_ids["harold_published_standing"] in visible_ids
    assert world.entry_ids["harold_custom_person"] in visible_ids

    marjorie_entries = {
        eid for key, eid in world.entry_ids.items() if not key.startswith("harold_")
    }
    assert marjorie_entries.isdisjoint(visible_ids)


def test_no_viewer_can_reach_a_trashed_entry(db_session: Session) -> None:
    """No viewer can see any trashed entry via visible_entry_filter."""
    world = _seeded(db_session)
    trashed_ids = {
        world.entry_ids["trashed_published"],
        world.entry_ids["trashed_draft"],
    }

    for viewer_key in ("ruth", "alan", "dana", "sam"):
        viewer_id = world.person_ids[viewer_key]
        visible_ids = {
            e.id
            for e in db_session.execute(
                sa.select(Entry).where(visible_entry_filter(viewer_id))
            ).scalars()
        }
        assert trashed_ids.isdisjoint(visible_ids)


def test_entries_are_indexed_for_search(db_session: Session) -> None:
    """Search finds entries by title text."""
    world = _seeded(db_session)
    marjorie_id = world.person_ids["marjorie"]

    results = search_service.search(db_session, marjorie_id, "Ferris wheel")

    all_hits = []
    for group in results.groups:
        all_hits.extend(group.hits)

    assert len(all_hits) >= 1
    hit_entry_ids = {hit.entry.id for hit in all_hits}
    assert world.entry_ids["published_standing"] in hit_entry_ids


def test_prompt_matrix_covers_every_state(db_session: Session) -> None:
    """Marjorie's prompts include all required states, including soft-deleted retired."""
    world = _seeded(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    prompts = (
        db_session.execute(sa.select(Prompt).where(Prompt.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )

    states = {p.state for p in prompts}
    required_states = {
        PromptState.pile,
        PromptState.offered,
        PromptState.answered,
        PromptState.skipped,
        PromptState.snoozed,
        PromptState.template,
    }
    assert required_states.issubset(states)

    offered_count = sum(1 for p in prompts if p.state == PromptState.offered)
    assert offered_count == 1


def test_fanout_queued_one_child_per_sibling(db_session: Session) -> None:
    """Fanout parent has exactly 2 children with names of siblings in rendered text."""
    world = _seeded(db_session)

    child_0 = db_session.get(Prompt, world.prompt_ids["fanout_child_0"])
    child_1 = db_session.get(Prompt, world.prompt_ids["fanout_child_1"])
    parent_id = world.prompt_ids["fanout_parent"]

    assert child_0.parent_prompt_id == parent_id
    assert child_1.parent_prompt_id == parent_id

    child_texts = {child_0.rendered_text, child_1.rendered_text}
    mentioned_names = set()
    for text in child_texts:
        if "Alan" in text:
            mentioned_names.add("Alan")
        if "Ruth" in text:
            mentioned_names.add("Ruth")

    assert mentioned_names == {"Alan", "Ruth"}

    parent = db_session.get(Prompt, parent_id)
    assert parent.state == PromptState.template


def test_followup_points_at_a_visible_published_entry(db_session: Session) -> None:
    """Followup prompt references published_standing and authored by Ruth."""
    world = _seeded(db_session)

    followup = db_session.get(Prompt, world.prompt_ids["followup_from_ruth"])

    assert followup.source == PromptSource.followup
    assert followup.about_entry_id == world.entry_ids["published_standing"]
    assert followup.author_person_id == world.person_ids["ruth"]


def test_answered_prompt_is_linked_to_its_entry(db_session: Session) -> None:
    """Answered prompt is linked to its answer entry."""
    world = _seeded(db_session)

    prompt = db_session.get(Prompt, world.prompt_ids["answered"])
    entry = db_session.get(Entry, world.entry_ids["answered_entry"])

    assert prompt.state == PromptState.answered
    assert entry.answered_prompt_id == prompt.id


def test_retired_prompt_is_soft_deleted_not_gone(db_session: Session) -> None:
    """Retired prompt still exists but has deleted_at set."""
    world = _seeded(db_session)

    retired = db_session.get(Prompt, world.prompt_ids["retired"])

    assert retired is not None
    assert retired.deleted_at is not None


def test_publishing_an_answer_notified_the_viewers(db_session: Session) -> None:
    """Seeding answers a Viewer-authored prompt, so publishing it notifies that viewer."""
    world = _seeded(db_session)

    notifications = db_session.execute(sa.select(Notification)).scalars().all()

    assert len(notifications) >= 1
    ruth_id = world.person_ids["ruth"]
    alan_id = world.person_ids["alan"]
    assert any(n.person_id in (ruth_id, alan_id) for n in notifications)


def test_bulk_writes_the_requested_count(db_session: Session) -> None:
    """Bulk seeding writes and returns the requested count."""
    world = _seeded(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    before = (
        db_session.execute(
            sa.select(Entry).where(
                Entry.journal_id == marjorie_journal_id,
                Entry.status == EntryStatus.published,
            )
        )
        .scalars()
        .all()
    )
    before_count = len(before)

    result = seed_bulk(db_session, world, 25)

    assert result == 25

    after = (
        db_session.execute(
            sa.select(Entry).where(
                Entry.journal_id == marjorie_journal_id,
                Entry.status == EntryStatus.published,
            )
        )
        .scalars()
        .all()
    )
    after_count = len(after)

    assert after_count - before_count == 25


def test_bulk_is_deterministic(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bulk generation produces identical titles across two isolated databases.

    `db_session` itself is the first database — queried before any monkeypatch/reset_engine
    call touches the module-global engine it is bound to, matching the safe pattern
    `test_demo_seed.py::test_seed_is_deterministic_in_names` already establishes.
    """
    world1 = seed_people(db_session)
    seed_bulk(db_session, world1, 10)
    titles1 = sorted(
        db_session.execute(
            sa.select(Entry.title).where(
                Entry.journal_id == world1.journal_ids["marjorie"],
                Entry.title.is_not(None),
            )
        ).scalars()
    )

    second_data_dir = tmp_path / "other"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(second_data_dir))
    get_settings.cache_clear()
    db.reset_engine()

    try:
        upgrade_to_head()
        with db.session_scope() as session2:
            world2 = seed_people(session2)
            seed_bulk(session2, world2, 10)
            titles2 = sorted(
                session2.execute(
                    sa.select(Entry.title).where(
                        Entry.journal_id == world2.journal_ids["marjorie"],
                        Entry.title.is_not(None),
                    )
                ).scalars()
            )

        assert titles1 == titles2
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_bulk_zero_is_a_no_op(db_session: Session) -> None:
    """Bulk with count=0 returns 0 and doesn't change the database."""
    world = _seeded(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    before_count = (
        db_session.execute(sa.select(Entry).where(Entry.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )
    before_total = len(before_count)

    result = seed_bulk(db_session, world, 0)

    assert result == 0

    after_count = (
        db_session.execute(sa.select(Entry).where(Entry.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )
    after_total = len(after_count)

    assert after_total == before_total


def test_bulk_negative_count_is_a_no_op(db_session: Session) -> None:
    """A negative count behaves exactly like 0: returns 0 and writes nothing.

    `seed_bulk` only guards `count <= 0`, so this exercises the "below min" boundary
    distinct from the already-covered "at min" (0) case.
    """
    world = _seeded(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    before_total = len(
        db_session.execute(sa.select(Entry).where(Entry.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )

    result = seed_bulk(db_session, world, -5)

    assert result == 0
    after_total = len(
        db_session.execute(sa.select(Entry).where(Entry.journal_id == marjorie_journal_id))
        .scalars()
        .all()
    )
    assert after_total == before_total


# === Reservoir pile: draws can run dry before the loop's 3 iterations ===


def test_reservoir_pile_empty_when_reservoir_immediately_dry(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the very first draw comes back `None`, the loop must `break` cleanly rather than
    crash, and record no `reservoir_pile_*` keys at all. The rest of the prompt matrix
    (which does not depend on the pile draws) must still complete."""
    world = seed_people(db_session)
    seed_facts(db_session, world)
    seed_entries(db_session, world)

    monkeypatch.setattr(
        demo_prompts_module, "draw_reservoir", lambda session, journal_id, **kwargs: None
    )

    seed_prompts(db_session, world)

    assert not any(key.startswith("reservoir_pile_") for key in world.prompt_ids)
    assert "custom_by_journaler" in world.prompt_ids
    assert "answered" in world.prompt_ids


def test_reservoir_pile_partial_draw_stops_early(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `None` on the *second* draw (of 3 requested) must stop the loop with exactly one
    `reservoir_pile_0` recorded, not raise and not fabricate `reservoir_pile_1`/`_2`.

    `load_reservoir` runs first so the first draw is a real, successful draw against real
    reservoir rows (mirroring what `prepare_schema` does before `main()` seeds) — otherwise
    `draw_reservoir` would return `None` on every call regardless of the patch, since
    `db_session` (unlike production boot) never populates `ReservoirPrompt` on its own.
    """
    load_reservoir(db_session)
    world = seed_people(db_session)
    seed_facts(db_session, world)
    seed_entries(db_session, world)

    real_draw_reservoir = demo_prompts_module.draw_reservoir
    calls = {"n": 0}

    def flaky_draw_reservoir(session, journal_id, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_draw_reservoir(session, journal_id, **kwargs)
        return None

    monkeypatch.setattr(demo_prompts_module, "draw_reservoir", flaky_draw_reservoir)

    seed_prompts(db_session, world)

    assert "reservoir_pile_0" in world.prompt_ids
    assert "reservoir_pile_1" not in world.prompt_ids
    assert "reservoir_pile_2" not in world.prompt_ids
    assert "offered" in world.prompt_ids


def test_reservoir_pile_draws_three_when_reservoir_is_loaded(db_session: Session) -> None:
    """With the reservoir actually populated (as `prepare_schema` does before `main()` seeds),
    the pile loop draws and returns all 3 requested prompts to the `pile` state.

    This is the "happy path" no existing test proves: `_seeded()` (used by every other test in
    this file) never calls `load_reservoir`, so `draw_reservoir` returns `None` on its very
    first call in every other test here and the reservoir section of `seed_prompts` runs as
    dead code as far as those tests are concerned.
    """
    load_reservoir(db_session)
    world = seed_people(db_session)
    seed_facts(db_session, world)
    seed_entries(db_session, world)

    seed_prompts(db_session, world)

    for index in range(3):
        key = f"reservoir_pile_{index}"
        assert key in world.prompt_ids, f"expected {key} to be drawn with a loaded reservoir"
        prompt = db_session.get(Prompt, world.prompt_ids[key])
        assert prompt.state == PromptState.pile
        assert prompt.source == PromptSource.reservoir


# === create_conflict_copy: the unguarded `session.get` miss (journals/service.py) ===


def test_create_conflict_copy_with_none_entry_raises_attributeerror(db_session: Session) -> None:
    """Documents current behavior: `create_conflict_copy` reads `entry.body`/`entry.id`
    unconditionally, so a `None` entry (e.g. a `session.get` miss) crashes with a bare
    `AttributeError` rather than a clear error.

    Not reachable through `demo_seed.entries.seed_entries` today: `_seed_journal_entries`
    populates `world.entry_ids["conflict_parent"]` unconditionally before `seed_entries`
    reads it back via `session.get`, and no code path calls `seed_entries` with a partial
    spec list or a mid-loop failure that skips that assignment. This test pins the service
    function's own (unrelated to demo_seed) fragility so a future caller doesn't rediscover
    it as a crash in production.
    """
    with pytest.raises(AttributeError):
        create_conflict_copy(db_session, None, fields={"body": "irrelevant"})


# === _collect_counts (demo_seed/__main__.py) ===


def test_collect_counts_matches_direct_queries_and_excludes_bulk(db_session: Session) -> None:
    """`_collect_counts` numbers match direct queries, and — since `__main__.main` calls it
    *before* `seed_bulk` runs — the returned dict has no `bulk_entries` key yet."""
    _seeded(db_session)

    counts = _collect_counts(db_session)

    assert (
        counts["entries"]
        == db_session.execute(sa.select(sa.func.count()).select_from(Entry)).scalar_one()
    )
    assert counts["trashed_entries"] == 2
    assert counts["conflict_copies"] == 1
    assert (
        counts["prompts"]
        == db_session.execute(
            sa.select(sa.func.count())
            .select_from(Prompt)
            .where(Prompt.state != PromptState.template)
        ).scalar_one()
    )
    assert (
        counts["life_facts"]
        == db_session.execute(sa.select(sa.func.count()).select_from(LifeFact)).scalar_one()
    )
    assert "bulk_entries" not in counts


# === print_report / write_manifest with `counts` (demo_seed/report.py) ===


def test_print_report_without_counts_omits_summary_line(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`counts=None` (the default) must print the persona table with no summary line at all."""
    world = seed_people(db_session)

    print_report(world)

    output = capsys.readouterr().out
    assert "Demo environment ready." in output
    assert "Seeded" not in output


def test_print_report_with_counts_shows_summary_and_bulk_line(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """A populated `counts` dict with a nonzero `bulk_entries` prints both the summary line
    and the bulk addendum line."""
    world = seed_people(db_session)
    counts = {
        "entries": 18,
        "trashed_entries": 2,
        "conflict_copies": 1,
        "prompts": 11,
        "life_facts": 12,
        "bulk_entries": 25,
    }

    print_report(world, counts)

    output = capsys.readouterr().out
    assert "Seeded  18 entries" in output
    assert "2 in the trash, 1 conflict copy" in output
    assert "11 questions, 12 life facts" in output
    assert "+ 25 bulk entries" in output


def test_print_report_with_zero_bulk_entries_omits_the_bulk_line(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`bulk_entries: 0` is falsy by design: `counts.get("bulk_entries", 0)` must skip the
    addendum line (never print "+ 0 bulk entries"), the same as when the key is absent."""
    world = seed_people(db_session)
    counts = {
        "entries": 18,
        "trashed_entries": 2,
        "conflict_copies": 1,
        "prompts": 11,
        "life_facts": 12,
        "bulk_entries": 0,
    }

    print_report(world, counts)

    output = capsys.readouterr().out
    assert "Seeded" in output
    assert "bulk entries" not in output


def test_manifest_includes_counts_when_provided(db_session: Session, tmp_path: Path) -> None:
    """`write_manifest(..., counts=...)` puts the whole dict under a `"counts"` key."""
    world = seed_people(db_session)
    manifest_path = tmp_path / "personas.json"
    counts = {
        "entries": 18,
        "trashed_entries": 2,
        "conflict_copies": 1,
        "prompts": 11,
        "life_facts": 12,
    }

    write_manifest(world, manifest_path, counts=counts)

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["counts"] == counts


def test_manifest_omits_counts_key_when_not_provided(db_session: Session, tmp_path: Path) -> None:
    """No `counts` argument -> no `"counts"` key in the manifest at all (not `null`, absent)."""
    world = seed_people(db_session)
    manifest_path = tmp_path / "personas.json"

    write_manifest(world, manifest_path)

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "counts" not in data
