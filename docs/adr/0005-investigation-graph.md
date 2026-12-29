# ADR 0005: A bounded graph where code decides and models answer

- **Status:** accepted
- **Date:** 2026-12-29

## Context

A model can plan well and still invent a quote, blame the nearest deployment or keep asking for more data. The app needs its judgement without depending on its honesty.

## Decision

- LangGraph runs a fixed graph: plan, collect, analyse, check, advise, publish. Models never choose the next step.
- The planner proposes checks. `policy.py` turns them into requests, or refuses them. Basic checks of the logs, metrics and changes always run. Example messages of the logged codes are always read.
- `verify.py` checks every quote, number, reference and order of events. A failed claim stays visible and gives no support.
- A second model call reviews the claims. It can lower the confidence but cannot repair a failed check.
- Code applies the confidence rubric. The model does not rate itself.
- One follow-up round, 24 tool calls, 12 AI calls and 200,000 tokens per run.

## Changed limits

The specification suggests 45 seconds per AI call and 4 minutes per run. On the free tier `gemini-helium` took from 34 to more than 60 seconds for one analysis, and one call never answered. An attempt now gets 90 seconds and one retry, and a run gets 10 minutes. The time limit starts again after a worker restart, which can happen at most twice.

The limit of AI calls is higher than the 8 planned first, to leave room for retries. A run without problems uses 4 to 6. On 2026-12-29 the free service refused 85 of 157 calls because it was overloaded. Such a call is now tried up to seven more times, over about two minutes. It did no work, so it does not count towards the limits of calls and tokens. The time limit still ends the run.

The specification suggests 16 tool calls. In the first accuracy test the planner had to guess an error code before any had been seen. It guessed wrong, so the message that named the cause was never read. Code now reads messages of up to three codes per service, new codes first, and compares the logs with the time before the incident. That needs up to 24 calls. They are local and take little time.

Two rules were added to the confidence rubric after wrong or weak results. If neither the logs nor the error rate show how the incident began, no cause can be more than tentative. A claim that the reviewer calls partly supported does not count as a full source.

## Alternatives

- **A free agent loop:** more flexible, but its cost and end cannot be predicted.
- **One call for everything:** cheaper. It is available as the `single` profile for comparison, but it reviews its own work.

## Consequences

- LangGraph stores its progress in the `checkpoints` schema. The worker role can use it and the API cannot. It has no row-level security, so it holds short model answers and never raw evidence.
- Money is calculated only in the export, and only if prices are configured.
