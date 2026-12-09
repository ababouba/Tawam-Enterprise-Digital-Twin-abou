# ADR 0003 — Predictions carry intervals, verdicts and their stopping rule

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** A digital twin is bought to support decisions, and a point estimate from one run
  of a stochastic model invites a decision the evidence does not support.

## Decision

- Every scenario runs a discrete-event SimPy model of order-to-cash for a stated horizon.
- A run is a set of replications; each metric is reported as a mean with a 95 % half-width, so
  the screen can never show a figure without its uncertainty.
- Replications use **common random numbers** across scenarios, so a paired difference has much
  smaller variance than the difference of two independent means. The comparison screen reports
  the paired difference and says "no measurable effect" when the interval crosses zero.
- The engine stops when the half-width of every metric is under a target *or* the replication
  budget runs out. If a metric has not narrowed enough, the run is marked `inconclusive` and
  that metric is named — it is never quietly dropped.
- Every run is persisted with its seed, model version, replication count and the sequence number
  of the log it started from, so the exact result can be reproduced.

## Consequences

- `RunResult.as_dict()` reports `replications_used` next to `replications`, because the stopping
  rule may stop early and a reviewer must see what was actually spent.
- A change of model version invalidates cached comparisons by construction, because the version
  is part of what is stored.
