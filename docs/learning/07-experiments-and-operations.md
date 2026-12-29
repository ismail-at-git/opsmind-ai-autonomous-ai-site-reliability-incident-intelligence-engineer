# Learning note 7: experiments and operations

## What it does

Four settings can be changed for each investigation, and every run can be exported with everything it recorded. That makes it possible to compare settings, and to score results outside the app.

**Why per run instead of a global switch?** The same incident can be investigated twice, side by side, without a restart.

| Setting | Choices |
|---|---|
| AI | Separate roles, or one call for everything |
| Runbook search | By meaning and by words, or by meaning only |
| Reranking | On or off |
| Reviewed incidents | On or off |

## Walkthrough

1. Open an incident, choose **Compare settings**, and switch reranking off.
2. The setting is stored with the run and reaches the search request.
3. The activity says "not reranked", and the evidence lists the rank of each candidate.
4. **Download everything as JSON** gives a record that matches `docs/schemas/run-export.v1.json`.

## Internals that matter

- The export separates time in the queue, waiting for a person, and working.
- A cost appears only if prices are set and every call reported its tokens. Otherwise it is `null`, not zero.
- Each log line is one JSON object with a request ID or run ID. It never contains incident text or a full address.

## Failure and recovery

`tests/smoke/backup_restore.py` backs up a run that waits for approval, deletes the database, restores it, approves, and checks that the change was made once.

## Limits

One comparison proves little, because a model can answer differently each time. See [evaluation](../evaluation.md). There are no traces or metric charts yet.

## Interview questions

**Why is the "one call" setting not a fully fair comparison with separate roles?**
It also changes how much context each decision sees, not only how many calls there are.

**Why not write zero when a cost is unknown?**
Zero is a claim. Someone would add it up and believe the total.
