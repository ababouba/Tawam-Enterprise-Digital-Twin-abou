"""Create a private local .env for the Compose development stack.

SPDX-License-Identifier: Apache-2.0
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path


def main() -> int:
    target = Path(".env")
    if target.exists():
        print(
            "Refusing to overwrite .env; back it up or remove it deliberately first.",
            file=sys.stderr,
        )
        return 2

    values = {
        "POSTGRES_PASSWORD": secrets.token_hex(32),
        "TAWAM_APP_PASSWORD": secrets.token_hex(32),
        "TAWAM_AUTH_SECRET": secrets.token_hex(32),
    }
    body = "# Generated locally. Never commit this file.\n" + "".join(
        f"{key}={value}\n" for key, value in values.items()
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)

    print("Created .env with three independent 256-bit secrets (file mode 0600).")
    print("Keep it private; rotate secrets deliberately and never commit it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
