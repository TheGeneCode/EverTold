"""CLI entry point: `python -m evertold.demo_seed`.

Wipes and rebuilds the local database, then seeds the whole cast of people, journals,
audiences, grants, sessions, and claim links, and prints a persona table with sign-in URLs.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from evertold import db
from evertold.config import get_settings
from evertold.demo_seed.facts import seed_facts
from evertold.demo_seed.people import seed_people
from evertold.demo_seed.report import print_report, write_manifest
from evertold.demo_seed.reset import RefusedToResetError, prepare_schema, reset_database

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
        help="reserved; wired in phase 2 (accepted and ignored for now)",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args()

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

    print_report(world)
    if args.json:
        write_manifest(world, Path(args.json))


if __name__ == "__main__":
    main()
