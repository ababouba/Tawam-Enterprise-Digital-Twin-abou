"""Dependencies shared by every router.

SPDX-License-Identifier: Apache-2.0
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, Request

from .state import AppState


def state(request: Request) -> AppState:
    return request.app.state.tawam


StateDep = Annotated[AppState, Depends(state)]


def bus_publish(state: AppState, topic: str, data: dict[str, Any]) -> None:
    state.bus.publish(topic, data)


def iso(value: Any) -> Any:
    """Serialise datetimes for the browser without dragging a custom encoder everywhere."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value
