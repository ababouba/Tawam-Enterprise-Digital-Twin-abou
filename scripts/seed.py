"""Seed or reseed the twin from the command line: ``python scripts/seed.py``.

SPDX-License-Identifier: Apache-2.0
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Load the synthetic company into the twin.")
    parser.add_argument("--database", default="", help="SQLite file (default .tawam/twin.db)")
    parser.add_argument("--days", type=int, default=50)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.database:
        import os

        os.environ["TAWAM_DB"] = args.database

    from tawam.api.seed import SeedOptions, seed_twin
    from tawam.api.state import build_state

    state = build_state()
    result = seed_twin(state, SeedOptions(history_days=args.days, seed=args.seed))
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
