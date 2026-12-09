"""``tawam.api`` — the HTTP and server-sent-event surface of the twin.

SPDX-License-Identifier: Apache-2.0

Design rules, in order of precedence:

1. **The API is a view of the log, never an owner of state.** Every read is either a
   projection (`object_state`, beliefs, KPIs) or a query over append-only tables. The only
   writes are: append an event (ingest), run a projection or a cycle, decide a proposal,
   change a governance control. Each of those goes through the same code the tests drive,
   so the browser cannot reach a capability the CLI cannot.
2. **Nothing is trusted from the client.** Approval decisions carry the proposal hash the
   client was shown; a hash the server did not compute is refused. Roles are taken from a
   signed dev token and checked against the catalogue's approver for the action.
3. **Every action is audited.** A decision, a promotion, a suspension, a kill switch, a
   scenario, an ingest batch — each appends to the hash-chained audit log with the actor.
"""

from __future__ import annotations

from .app import AppState, create_app

__all__ = ["AppState", "create_app"]
