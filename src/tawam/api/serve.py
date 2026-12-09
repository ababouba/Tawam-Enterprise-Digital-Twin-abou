"""Run the twin in a browser: ``python scripts/serve.py`` (or ``tawam-serve``).

SPDX-License-Identifier: Apache-2.0

The default listener is local-only. Containers may explicitly bind to ``0.0.0.0`` inside
the container network, while forwarded headers remain disabled unless trusted proxy IPs are
provided through an explicit allow-list.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))  # source checkout; no-op once installed


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the Tawam twin and its UI.")
    parser.add_argument("--host", default=os.environ.get("TAWAM_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAWAM_PORT", "8000")))
    parser.add_argument("--database", default=os.environ.get("TAWAM_DB", ""),
                        help="SQLite file; defaults to .tawam/twin.db in the repository")
    parser.add_argument("--no-seed", action="store_true",
                        help="start with an empty twin instead of the synthetic company")
    parser.add_argument("--reload", action="store_true")
    parser.add_argument(
        "--trusted-proxy-ips",
        default=os.environ.get("TAWAM_TRUSTED_PROXY_IPS", "").strip(),
        help="comma-separated trusted proxy IPs; empty disables forwarded headers",
    )
    args = parser.parse_args()
    trusted_proxy_ips = args.trusted_proxy_ips.strip()
    if "*" in {part.strip() for part in trusted_proxy_ips.split(",")}:
        parser.error("wildcard proxy trust is unsafe; provide explicit proxy IPs")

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
        proxy_headers=bool(trusted_proxy_ips),
        forwarded_allow_ips=trusted_proxy_ips or "127.0.0.1",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
