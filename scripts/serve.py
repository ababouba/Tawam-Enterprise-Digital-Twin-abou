"""Run the twin in a browser: ``python scripts/serve.py`` (or ``tawam-serve``).

SPDX-License-Identifier: Apache-2.0

Kept as a script rather than a shell one-liner so that the host and port the preview
environment needs (``0.0.0.0``) are the default, and so that a reviewer can see exactly
what is being started.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the Tawam twin and its UI.")
    # 0.0.0.0 by default so the demo is reachable from a container preview; the server has no
    # privileged operation that is not gated by a persona token.
    parser.add_argument("--host", default=os.environ.get("TAWAM_HOST", "0.0.0.0"))  # noqa: S104
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAWAM_PORT", "8000")))
    parser.add_argument("--database", default=os.environ.get("TAWAM_DB", ""),
                        help="SQLite file; defaults to .tawam/twin.db in the repository")
    parser.add_argument("--no-seed", action="store_true",
                        help="start with an empty twin instead of the synthetic company")
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    if args.database:
        os.environ["TAWAM_DB"] = str(Path(args.database).expanduser().resolve())
    if args.no_seed:
        os.environ["TAWAM_AUTOSEED"] = "0"

    import uvicorn

    uvicorn.run(
        "tawam.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
