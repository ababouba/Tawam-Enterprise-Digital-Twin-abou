# ADR 0005 — Signed persona tokens, and one writer outside the twin

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** The demo must be safe to open in a browser without shipping an identity provider,
  and it must not turn "approve" into an untraced side effect.

## Decision

**Identity.** The server mints an HMAC-signed token for a named demo persona
(`POST /api/personas/token?persona=…`), and every role decision is derived from that token —
never from the request body. `TAWAM_AUTH_SECRET` makes tokens survive a restart; without it a
random per-boot secret is used, so a stale token fails closed. Outside demo mode the persona
endpoint returns 404: a real deployment is expected to terminate its own OIDC provider in front
of the twin and pass a principal through.

**Execution.** Nothing is executed inside the request that decided it. An approved proposal is
written to an outbox with an idempotency key derived from the proposal id and its hash; the
executor dispatches it and records the external reference. A retried decision, a duplicated
request or a crashed worker therefore cannot produce a second external effect.

## Consequences

- `POST /api/inbox/{id}/decide` returns the *outcome vocabulary* (`executed`, `stale`,
  `expired`, `wrong_hash`, `already_decided`, `wrong_role`) and the browser says what happened in
  plain words instead of claiming success.
- The audit chain records refusals as well as approvals, so an attempted breach is as visible as
  a completed action.
