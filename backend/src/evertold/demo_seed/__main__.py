"""CLI entry point: `python -m evertold.demo_seed`.

Wipes and rebuilds the local database, then seeds the whole cast of people, journals,
audiences, grants, sessions, and claim links, and prints a persona table with sign-in URLs.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.demo_seed.bulk import seed_bulk
from evertold.demo_seed.entries import seed_entries
from evertold.demo_seed.facts import seed_facts
from evertold.demo_seed.people import seed_people
from evertold.demo_seed.prompts import seed_prompts
from evertold.demo_seed.report import print_report, write_manifest
from evertold.demo_seed.reset import (
    RefusedToResetError,
    check_resumable,
    prepare_schema,
    reset_database,
)
from evertold.models import Entry, LifeFact, Prompt, PromptState

logger = logging.getLogger(__name__)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m evertold.demo_seed",
        description="Wipe and rebuild the local database, then seed the demo cast.",
    )
    parser.add_argument(
        "--reset",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="back up and rebuild the database first (default: on)",
    )
    parser.add_argument(
        "--force", action="store_true", help="reset even without the .demo-seed marker"
    )
    parser.add_argument(
        "--check-resumable",
        action="store_true",
        help="only check that there is a database to resume; change nothing",
    )
    parser.add_argument("--json", metavar="PATH", help="also write the manifest to PATH")
    parser.add_argument(
        "--base-url",
        default="http://localhost:5173",
        help="origin used to build claim URLs (default: http://localhost:5173)",
    )
    parser.add_argument(
        "--bulk",
        type=int,
        default=0,
        metavar="N",
        help="extra filler entries on Marjorie's journal, for paging and search testing",
    )
    return parser.parse_args()


def _collect_counts(session: Session) -> dict[str, int]:
    """Snapshot fixture counts for the report and manifest, queried once after seeding."""
    return {
        "entries": session.query(Entry).count(),
        "trashed_entries": session.query(Entry).filter(Entry.deleted_at.is_not(None)).count(),
        "conflict_copies": session.query(Entry)
        .filter(Entry.conflict_of_entry_id.is_not(None))
        .count(),
        "prompts": session.query(Prompt).filter(Prompt.state != PromptState.template).count(),
        "life_facts": session.query(LifeFact).count(),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args()

    if args.check_resumable:
        problem = check_resumable()
        if problem is not None:
            print(problem, file=sys.stderr)
            sys.exit(1)
        return

    # Must happen before any get_settings() call: reading the base URL after would silently
    # build claim URLs against the default origin and every opened link would 404 in the SPA.
    os.environ["EVERTOLD_PUBLIC_BASE_URL"] = args.base_url
    get_settings.cache_clear()

    if args.reset:
        try:
            backup = reset_database(force=args.force)
        except RefusedToResetError as exc:
            print(str(exc), file=sys.stderr)
            sys.exit(1)
        if backup is not None:
            print(f"Backed up existing database to {backup}")

    count = prepare_schema()
    print("Migrated to head")
    print(f"Reservoir loaded ({count} prompts)")

    with db.session_scope() as session:
        world = seed_people(session)
        seed_facts(session, world)
        seed_entries(session, world)
        seed_prompts(session, world)
        counts = _collect_counts(session)
        # Runs last so filler entries never become a follow-up target.
        counts["bulk_entries"] = seed_bulk(session, world, args.bulk)

    print_report(world, counts)
    if args.json:
        write_manifest(world, Path(args.json), counts=counts)


if __name__ == "__main__":
    main()
