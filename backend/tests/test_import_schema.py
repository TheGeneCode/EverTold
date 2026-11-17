"""`ImportPlanOut.from_plan` row selection, at the pure-function layer."""

from types import SimpleNamespace
from typing import Any, cast

from evertold.api.schemas.imports import ImportPlanOut
from evertold.importer.plan import Disposition, ImportPlan, RecordPlan


def _plan(records: list[RecordPlan]) -> ImportPlanOut:
    plan = ImportPlan(
        archive_instance_id="a",
        local_instance_id="b",
        same_lineage=True,
        journal_id="j",
        journal_title="T",
        journaler_display_name="J",
        records=records,
        people=[],
        max_archive_rev=1,
    )
    archive = SimpleNamespace(
        manifest={"format_version": 1, "generated_at": "2026-01-01T00:00:00Z"},
        journal={"id": "j"},
        people=[],
        grants=[],
        audiences=[],
        audience_members=[],
        life_facts=[],
        entries=[],
        attachments=[],
        prompts=[],
        entry_shares=[],
    )
    return ImportPlanOut.from_plan(plan, cast(Any, archive))


def test_from_plan_replacements_only_updated_entries() -> None:
    out = _plan(
        [
            RecordPlan("entries", "e1", Disposition.updated, "newer"),
            RecordPlan("prompts", "p1", Disposition.updated, "newer"),
            RecordPlan("entries", "e2", Disposition.conflict, "diverged"),
            RecordPlan("entries", "e3", Disposition.new, "new"),
        ]
    )

    assert [row.key for row in out.replacements] == ["e1"]
    assert [row.key for row in out.conflicts] == ["e2"]


def test_from_plan_replacements_capped_at_50() -> None:
    out = _plan([RecordPlan("entries", f"e{i}", Disposition.updated, "n") for i in range(60)])

    assert len(out.replacements) == 50
