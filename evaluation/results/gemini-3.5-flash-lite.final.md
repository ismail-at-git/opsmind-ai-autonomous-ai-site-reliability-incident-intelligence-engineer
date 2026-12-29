# Accuracy of gemini-3.5-flash-lite.final

Written by `evaluation/benchmark.py`. The incidents are synthetic. Repeated runs of one incident resemble each other, so the real uncertainty is larger than the ranges say.

## Unseen incidents: the fair score

| Measure | Runs | Share | 95% range |
|---|---|---|---|
| Finished | 8 of 8 | 100% | 68% to 100% |
| Correct, of finished | 8 of 8 | 100% | 68% to 100% |
| Right cause, when it can be known | 6 of 6 | 100% | 61% to 100% |
| Said it cannot tell, when it cannot | 2 of 2 | 100% | 34% to 100% |
| Confidently wrong, of finished | 0 of 8 | 0% | 0% to 32% |

## Known incidents: seen while building or improving the app

| Measure | Runs | Share | 95% range |
|---|---|---|---|
| Finished | 17 of 17 | 100% | 82% to 100% |
| Correct, of finished | 15 of 17 | 88% | 66% to 97% |
| Right cause, when it can be known | 13 of 14 | 93% | 69% to 99% |
| Said it cannot tell, when it cannot | 2 of 3 | 67% | 21% to 94% |
| Confidently wrong, of finished | 1 of 17 | 6% | 1% to 27% |

## Per incident

| Incident | What is really wrong | Results |
|---|---|---|
| SIM-7F3A | Change cut the connection pool | 1 correct |
| SIM-B19C | More traffic, the deployment is a false lead | 1 correct |
| SIM-E62D | Cannot be known: telemetry is missing | 1 confidently wrong |
| SIM-2C41 | Change cut the card provider timeout | 1 unsure |
| SIM-9D07 | New release has a broken query parser | 1 correct |
| SIM-5A8E | Change in the dependency cut its threads | 1 correct |
| SIM-C362 | The dependency is overloaded by other callers, the deployment is a false lead | 1 correct |
| SIM-71FB | More traffic uses up an unchanged connection pool | 1 correct |
| SIM-A0E9 | A scheduled export uses the processor | 1 correct |
| SIM-48D3 | A certificate expired | 1 correct |
| SIM-E15B | Cannot be known: two changes at the same moment | 1 correct |
| SIM-36F6 | Cannot be known: nothing recorded explains it | 1 correct |
| SIM-83B2 | Change switched the cache off | 1 correct |
| SIM-1FD4 | The disk is full | 1 correct |
| SIM-D706 | A campaign exceeds the quota of the mail provider | 1 correct |
| SIM-64CE | Change in the dependency made it slow, the own release is a false lead | 1 correct |
| SIM-B95A | New release holds database connections longer | 1 correct |
| SIM-07E8 | The name of the provider cannot be resolved | not run yet |
| SIM-F2A3 | One client sends most of the requests | not run yet |
| SIM-5C1D | The card provider is down, declines are routine | not run yet |
| SIM-98F0 | Cannot be known: the service was not recorded at the start | not run yet |
| SIM-CA67 | Cannot be known: two dependencies slow down together | not run yet |
| SIM-4B71 | Change made the service repeat its calls and overload the dependency | 1 correct |
| SIM-A96D | New release is slow | 1 correct |
| SIM-0DE8 | Maintenance work in a dependency of the dependency | 1 correct |
| SIM-E3C7 | Change refuses the website of the customers | 1 correct |
| SIM-52BF | A report session holds locks in the database | 1 correct |
| SIM-C90A | Change points to a wrong address | 1 correct |
| SIM-7E25 | Cannot be known: the dependency was not recorded | 1 correct |
| SIM-B04F | Cannot be known: both revisions fail and nothing else changed | 1 correct |

In 1 of the 1 unsure runs the leading idea was right.
Half of the finished runs took 64 seconds or less.
21 planned runs are still open.
