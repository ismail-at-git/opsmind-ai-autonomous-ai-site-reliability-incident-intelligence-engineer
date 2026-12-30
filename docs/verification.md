# Verification

Everything here was run on 2026-12-29 on one Windows 11 computer with Docker Desktop. On the same day all three GitHub Actions jobs (`python`, `web` and `smoke`) passed for commit `e1587ca`.

## Features

| Feature | State | How it was checked |
|---|---|---|
| Clean install from the lock files | Verified locally | A copy without `.env` or `.venv` was installed, tested and started |
| Sign-in, roles, tenant isolation | Verified locally | `test_access.py` |
| Queue, crash recovery, cancellation | Verified locally | `test_runs.py`, browser journey with a killed worker |
| Evidence tools over MCP | Verified locally | `test_evidence.py` |
| Runbook search with the real models | Verified locally | `tests/integration/models` |
| Investigation rules, limits and restarts | Verified locally | `test_investigation.py`, with scripted answers |
| Investigation with a real AI | **Verified live with Gemini** | See below |
| Claude as the AI | **Not verified live** | Contract tests against a local stand-in only |
| Approval, simulated change, measurement | Verified locally, and live with Gemini | `test_approvals.py`, `investigate.py --approve` |
| Reviewed incidents | Verified locally | `test_approvals.py`, `test_real_models.py` |
| Comparison settings, JSON and Markdown export | Verified locally | `test_experiments.py`, `test_export.py` |
| Backup and restore during an approval | Verified locally | `tests/smoke/backup_restore.py` |
| Works without an AI | Verified locally | `test_without_an_ai_nothing_is_diagnosed` |
| Real monitoring systems | Not built | [How they would fit](real-adapters.md) |
| Shared server, HTTPS, single sign-on | Not built or tested | [Guidance](operations.md) |
| Traces and metric charts | Not built | Logs are structured, and each export has its timing |

## Real AI results

All finished and failed runs of the three synthetic incidents are listed. The models are from Google's free tier.

| Incident | What is really wrong | Model | Result |
|---|---|---|---|
| SIM-7F3A | A change cut the connection pool from 50 to 10 | `gemini-helium` | **Correct** twice. Once partial, because the first time limit was too short |
| SIM-7F3A | | `gemini-3.5-flash-lite` | **Correct** twice, in 36 and 46 seconds. Once failed: Google's servers were overloaded |
| SIM-B19C | More traffic than usual. A deployment at the same time is a false lead | `gemini-helium` | **Correct** once. Once failed: rate limit |
| SIM-B19C | | `gemini-3.5-flash-lite` | Inconclusive once, with the right cause as the leading possibility. Once partial: overloaded |
| SIM-E62D | Cannot be known, because data is missing | `gemini-helium` | No result twice: a timeout and the rate limit |
| SIM-E62D | | `gemini-3.5-flash-lite` | **Correctly inconclusive** once, and it named the missing data |

In a later attempt all three runs with `gemini-helium` stopped at once, because the free limit of 20 requests per day was used up.

These first runs named no wrong cause as well supported. The accuracy test below did find such mistakes.

## Accuracy test

All runs use `gemini-3.5-flash-lite`. The saved answers are in `evaluation/results`: `before` is the first version, `after` the second and `final` the current one.

| Version | Incidents | Runs | Correct | Unsure | Confidently wrong | Unfinished |
|---|---|---|---|---|---|---|
| First | 9 unseen | 9 | 7 | 1 | 1 | 0 |
| First | 3 known | 3 | 3 | 0 | 0 | 0 |
| Second | 10 unseen | 10 | 3 | 1 | 1 | 5 |
| Second | 10 known | 10 | 6 | 0 | 0 | 4 |
| Current | 8 unseen | 24 | 23 | 1 | 0 | 0 |
| Current | 22 known | 22 | 20 | 1 | 1 | 0 |

The test of the current version was stopped once by the free limit of the AI, after 25 runs. It was then continued and finished all 46 planned runs on 2026-12-30. The tests of the first two were stopped early, after 12 of 36 and 20 of 42 planned runs, because a fault had been found. No result was removed.

What went wrong, and what was changed:

| Incident | Mistake | Change |
|---|---|---|
| SIM-A0E9, first version | Confidently blamed high processor use and missed the scheduled job behind it | Messages of the logged codes are always read. A symptom is not accepted as a cause |
| SIM-48D3, first version | Suspected the expired certificate but stayed unsure | The same, and one more round if only a second source is missing |
| SIM-98F0, second version | Confidently blamed a change although the start was not recorded | No sure cause without a record of how the incident began |
| SIM-1FD4, second version | Unsure about a full disk | None. It is tested again as a known incident |
| SIM-E62D, current version | Confidently blamed a deployment although a dependency was not recorded at the start. Correct in the first version | None yet |
| SIM-2C41, current version | Named the right change but stayed unsure | None yet |
| SIM-52BF, current version | One of three runs stayed unsure, although the other two were correct | None yet |
| 9 runs, second version | Did not finish. The AI service refused 85 of 157 requests | Up to seven more attempts, which do not count towards the limits |

A second AI assistant scored 23 of these runs from the saved answers and agreed with every score. It also found four faults in the code, which are fixed.

![An honest "no cause established"](images/inconclusive.png)

## Known limits

- Gemini's free plan limits requests per day. An investigation needs 4 to 6, or more when Google is overloaded.
- The AI can be wrong even when every check passes. This happened three times in the accuracy test.
- One worker runs one investigation at a time.
- The recovery action is a small simulation of one setting.
