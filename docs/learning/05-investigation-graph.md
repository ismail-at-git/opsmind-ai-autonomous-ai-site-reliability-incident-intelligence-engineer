# Learning note 5: the investigation graph

## What it does

It turns a report such as "customers get errors" into compared causes with checked evidence, or an honest "no cause established".

**Why LangGraph instead of plain functions?** It saves the state after each step, so a restarted worker continues instead of paying for the same AI calls again.

## Walkthrough

1. **Plan:** the model proposes checks. Code refuses any outside the incident.
2. **Collect:** up to two branches run at once and save evidence E1, E2 and so on.
3. **Analyse:** the model compares causes. Each claim names one piece of evidence and copies a quote.
4. **Check:** code looks for the quote and the numbers. Then a reviewer model gives its opinion.
5. **Again, once:** new checks or corrections, if they could settle the question.
6. **Advise and publish:** recommendations without valid evidence are dropped, and the report says so.

## Confidence rules

"Well supported" needs all of these: two independent sources, at least one measurement, a cause that started before the first error, a mechanism that fits, and no other cause that explains the evidence as well.

- **Counts as two:** errors in the log, and waiting time in the metrics.
- **Counts as one:** a log summary and a log search of the same service.

## Failure and recovery

The worker writes a row before every AI call. If it dies during the call, that row stays open and the report counts a call of unknown size. The next worker repeats only that step. A lock on the connection that writes the checkpoints stops two workers from continuing the same run.

## Limits

- Code can check that a quote exists. It cannot check that the reasoning is right.
- Good support is not proof, and the bands have not been compared with real accuracy.

## Interview questions

**A checkpoint resumes the graph. Why is that not enough to prevent duplicates?**
The worker can die after saving evidence and before the checkpoint. The step then runs again, so each effect also has a unique key in the database.

**Why keep a claim whose quote was invented?**
Removing it would hide that the model made something up. Showing it lets a person judge the rest.
