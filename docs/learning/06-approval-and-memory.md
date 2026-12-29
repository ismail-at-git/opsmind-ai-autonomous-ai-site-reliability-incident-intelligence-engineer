# Learning note 6: approval and memory

## What it does

When the cause is well supported and one safe fix is known, the run pauses. A second person approves or rejects it. The app then changes the simulation, measures the result and writes the final report. An approver can also save the lesson for later investigations.

**Why a pause in the database instead of a waiting process?** People take minutes or hours. A waiting process would block other work and disappear in a restart.

## Walkthrough

1. Gemini finds that `chg-104` cut the pool from 50 to 10. The checks agree.
2. Code finds `db.pool.max_connections: 50 became 10` in the evidence and proposes 50.
3. Report version 1 is published as preliminary. The job becomes `waiting`.
4. An approver reads it. Their browser sends the digest of exactly what was shown.
5. The API stores the decision and puts the job back in the queue.
6. The worker checks everything again, then writes the change and its receipt together.
7. It measures errors and waiting time, and publishes report version 2.

## Internals that matter

- **One decision:** the proposal ID is the primary key of `decisions`, so a second one cannot exist.
- **One change:** the proposal ID is also the primary key of `receipts` and `overlays`.
- **A lost role counts:** the worker asks the database function `may_approve` just before it acts.

## Failure and recovery

| What happens | Result |
|---|---|
| The worker dies before the change is saved | The next worker makes it |
| It dies after the change, before the graph remembers | The next worker finds the receipt and continues |
| Nobody decides | The run ends after an hour without a change |
| The proposal is altered in the database | The digest does not match, so nothing happens |

## Limits

There is one kind of action, and it is simulated. Reviewed incidents are compared by meaning and by words among the newest 50, which is enough for a team but not for a company.

## Interview questions

**The graph saves its state. Why do you still need a receipt?**
The change and the saved state are two separate writes. A crash between them would repeat the change. The receipt is written with the change, so a repeat sees that it is done.

**Why may a past incident not support a claim?**
It shows what was true then. Using it as proof now would repeat an old answer without looking at the new data.
