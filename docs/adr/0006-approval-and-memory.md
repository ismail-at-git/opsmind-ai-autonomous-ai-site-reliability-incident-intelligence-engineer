# ADR 0006: Code proposes, a second person approves, the simulation changes

- **Status:** accepted
- **Date:** 2026-12-29

## Context

A model that is right most of the time must still not be able to change anything. An approval also has to survive crashes, expired time and people who lose their role while a run waits.

## Decision

- `domain/actions.py` creates a proposal only for a well supported cause, a configuration change on the affected service, and a setting on a short list. Today the list has one entry: `db.pool.max_connections`, up to 60. The model cannot name an action or a value.
- The run stops at a LangGraph `interrupt`. Its job becomes `waiting`, so no worker is held.
- A decision names the version and the SHA-256 digest of what was read. The person who started the investigation cannot decide, even with the approver role.
- After the decision the worker reads everything again: decision, expiry, digest, the approver's current role, and whether the setting was already changed. The change and its receipt are written in one transaction.
- The change goes to the `overlays` table. The recorded dataset is never altered.
- Recovery comes from measured values after the change, never from the approval.
- An approver may turn a finished report into a reviewed incident. Only the words that person submits are stored. Later investigations read them as ideas, and the checker refuses them as evidence.

## Alternatives

- **A long-running job that polls for the decision:** it would hold a worker and lose its place in a crash.
- **Letting the model propose actions from a list:** more flexible, but its parameters would then depend on text that an attacker could influence.
- **Remembering every report automatically:** one wrong diagnosis would then spread to later ones.

## Consequences

- One hour to decide. After that the run ends without a change.
- `simulated_change.py` is a small model of a connection pool. It shows the workflow. It does not predict how a real service would behave.
- A reviewed incident is not offered to incidents that happened earlier or that use the same dataset.
