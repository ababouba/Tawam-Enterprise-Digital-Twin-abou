"""Demonstration authentication — explicit, signed, and honest about what it is not.

SPDX-License-Identifier: Apache-2.0

Tawam ships no identity provider. In a real deployment the twin sits behind the plant's
SSO and the API reads a verified token from the gateway. This module provides the smallest
honest stand-in so the browser demo can exercise *authorisation* (which role may approve
which action) without pretending to provide *authentication*:

* the token is an HMAC over a JSON body — unforgeable without the server secret, so a
  client cannot simply claim to be the plant manager;
* the actor, the roles and the tenant come from that signed body, never from the URL;
* ``TAWAM_AUTH_SECRET`` is generated per boot when unset, which means tokens are only valid
  for the lifetime of the process — the correct behaviour for a demo, and the reason the
  README says so.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException, Request, status

#: Roles are catalogue entities: an approval names a role, never a person.
ALL_ROLES = (
    "twin_office_manager",
    "plant_manager",
    "production_manager",
    "purchasing_manager",
    "finance_manager",
    "quality_manager",
    "warehouse_manager",
    "maintenance_manager",
    "sales_manager",
    "hr_manager",
    "hse_manager",
    "legal_manager",
    "it_manager",
    "executive",
    "auditor",
)

#: Convenience personas for the demo switcher. Each is a plausible real reviewer.
PERSONAS: dict[str, dict[str, Any]] = {
    "twin-office": {
        "name": "Layla Haddad", "title": "Twin Office", "roles": ["twin_office_manager",
                                                                  "auditor", "executive"],
    },
    "purchasing": {
        "name": "Karim Belkacem", "title": "Purchasing manager",
        "roles": ["purchasing_manager"],
    },
    "production": {
        "name": "Nadia Cherif", "title": "Production manager",
        "roles": ["production_manager", "maintenance_manager"],
    },
    "finance": {
        "name": "Omar Ziani", "title": "Finance manager", "roles": ["finance_manager"],
    },
    "plant": {
        "name": "Sofia Marchetti", "title": "Plant manager",
        "roles": ["plant_manager", "quality_manager", "warehouse_manager", "sales_manager"],
    },
    "auditor": {
        "name": "Yusuf Kaya", "title": "External auditor", "roles": ["auditor"],
    },
}


def _secret() -> bytes:
    secret = os.environ.get("TAWAM_AUTH_SECRET")
    if secret:
        return secret.encode("utf-8")
    global _EPHEMERAL
    try:
        return _EPHEMERAL
    except NameError:  # pragma: no cover - first call in a process
        _EPHEMERAL = secrets.token_bytes(32)
        return _EPHEMERAL


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    mac = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def verify(token: str, *, max_age_seconds: int = 12 * 3600) -> dict[str, Any]:
    try:
        body, mac = token.split(".", 1)
    except ValueError as exc:
        raise ValueError("malformed token") from exc
    expected = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, _unb64(mac)):
        raise ValueError("bad signature")
    payload = json.loads(_unb64(body))
    issued = float(payload.get("iat", 0))
    if max_age_seconds and time.time() - issued > max_age_seconds:
        raise ValueError("token expired")
    return payload


@dataclass(frozen=True)
class Principal:
    """Who is asking. ``user`` is the approval actor recorded in the audit chain."""

    user: str
    name: str
    title: str
    roles: tuple[str, ...] = ()
    tenant: str = "default"
    persona: str = "twin-office"
    authenticated: bool = False

    def may(self, role: str | None) -> bool:
        if role is None:
            return True
        return role in self.roles

    def as_dict(self) -> dict[str, Any]:
        return {
            "user": self.user,
            "name": self.name,
            "title": self.title,
            "roles": list(self.roles),
            "tenant": self.tenant,
            "persona": self.persona,
            "authenticated": self.authenticated,
        }


#: The demo's anonymous principal: read-only, no approval rights. A browser that sends no
#: token can look at the twin but cannot decide anything — which is the point.
ANONYMOUS = Principal(user="anonymous", name="Anonymous", title="Read-only visitor",
                      roles=(), persona="anonymous")


def token_for(persona: str, *, tenant: str = "default") -> str:
    profile = PERSONAS[persona]
    return sign({
        "sub": f"persona:{persona}",
        "persona": persona,
        "name": profile["name"],
        "title": profile["title"],
        "roles": profile["roles"],
        "tenant": tenant,
        "iat": int(time.time()),
    })


def principal_from_header(authorization: str | None) -> Principal:
    if not authorization:
        return ANONYMOUS
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return ANONYMOUS
    try:
        payload = verify(token)
    except ValueError:
        return ANONYMOUS
    persona = payload.get("persona", "custom")
    return Principal(
        user=payload.get("sub", persona),
        name=payload.get("name", persona),
        title=payload.get("title", ""),
        roles=tuple(payload.get("roles", ())),
        tenant=payload.get("tenant", "default"),
        persona=persona,
        authenticated=True,
    )


def current_principal(
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    return principal_from_header(authorization)


PrincipalDep = Annotated[Principal, Depends(current_principal)]


def require(*roles: str):
    """Dependency factory: refuse the request unless the principal holds one of ``roles``."""

    def dependency(principal: PrincipalDep) -> Principal:
        if not principal.authenticated:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                detail="sign in as a persona to perform this action")
        if roles and not any(role in principal.roles for role in roles):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=(f"needs one of {', '.join(roles)}; "
                        f"you hold {', '.join(principal.roles) or 'none'}"),
            )
        return principal

    return dependency


def state_of(request: Request):
    return request.app.state.tawam
