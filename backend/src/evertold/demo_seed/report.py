"""Persona report: a stdout table plus an optional JSON manifest."""

import json
from pathlib import Path

from evertold.config import get_settings
from evertold.demo_seed.personas import (
    DEMO_PASSWORD,
    JOURNALERS,
    STEWARD_NAME,
    VIEWERS,
    DemoWorld,
    JournalerSpec,
    ViewerSpec,
)


def _persona_rows() -> list[tuple[JournalerSpec | ViewerSpec, str]]:
    """Every persona, cast order, paired with its role."""
    return [(spec, "journaler") for spec in JOURNALERS] + [(spec, "viewer") for spec in VIEWERS]


def print_report(world: DemoWorld, counts: dict[str, int] | None = None) -> None:
    base_url = get_settings().public_base_url.rstrip("/")
    print()
    print("Demo environment ready.")
    print()
    if counts is not None:
        print(
            f"  Seeded  {counts['entries']} entries "
            f"({counts['trashed_entries']} in the trash, {counts['conflict_copies']} "
            f"conflict copy), {counts['prompts']} questions, {counts['life_facts']} life facts"
        )
        if counts.get("bulk_entries", 0):
            print(f"          + {counts['bulk_entries']} bulk entries")
        print()
    print(f"  Steward login   {base_url}/login")
    print(f'                  "{STEWARD_NAME}" / {DEMO_PASSWORD}')
    print()
    print("  Sign in as      open the link in a fresh browser profile or private window")
    print("  " + "-" * 72)
    for spec, role in _persona_rows():
        print(f"  {spec.display_name:<15} {role:<10} {world.claim_urls[spec.key]}")
    print()
    print("  Each claim link is single-use. Re-run the seeder for fresh links.")


def write_manifest(world: DemoWorld, path: Path, *, counts: dict[str, int] | None = None) -> None:
    base_url = get_settings().public_base_url.rstrip("/")
    personas = []
    for spec, role in _persona_rows():
        if role == "journaler":
            journal_ids = [world.journal_ids[spec.key]]
        else:
            journal_ids = [world.journal_ids[key] for key in spec.memberships]
        personas.append(
            {
                "key": spec.key,
                "display_name": spec.display_name,
                "role": role,
                "person_id": world.person_ids[spec.key],
                "journal_ids": journal_ids,
                "claim_url": world.claim_urls[spec.key],
            }
        )

    manifest = {
        "base_url": base_url,
        "steward": {
            "display_name": STEWARD_NAME,
            "password": DEMO_PASSWORD,
            "login_url": f"{base_url}/login",
        },
        "personas": personas,
    }
    if counts is not None:
        manifest["counts"] = counts
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
