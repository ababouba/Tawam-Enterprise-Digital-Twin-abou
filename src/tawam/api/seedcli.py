"""``tawam-seed``: load the synthetic company from the command line.

SPDX-License-Identifier: Apache-2.0
"""

from __future__ import annotations

import argparse
import os


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the synthetic company into the twin.")
    parser.add_argument("--database", default="", help="SQLite file (default .tawam/twin.db)")
    parser.add_argument("--days", type=int, default=50)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force", action="store_true", help="also seed a twin that has events")
    args = parser.parse_args(argv)
    if args.database:
        os.environ["TAWAM_DB"] = args.database

    from .seed import SeedOptions, seed_twin
    from .state import build_state

    state = build_state()
    if args.force and state.store.event_count() > 0:
        # a reseed is a new twin: the old file keeps its own history, so say what is lost
        print(f"note: the twin already holds {state.store.event_count()} events and will "
              f"not be reseeded; delete the database file to start over")
    result = seed_twin(state, SeedOptions(history_days=args.days, seed=args.seed))
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0
