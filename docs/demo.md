# Five-minute demo

## Before

- Start the app and check that **System status** shows no problem.
- Have two accounts: one `investigator` and one `approver`. Use a second browser or a private window for the approver.
- Investigate the incident once beforehand. The AI can be slow or reach its free limit, and then you can show the finished run.

## Script

| Time | Do | Say |
|---|---|---|
| 0:00 | Open **Command center** | "This investigates service incidents. The data is synthetic, and the screens say so." |
| 0:30 | **New incident**, dataset `SIM-7F3A`, **Create incident** | "The report says only what users noticed, not the cause." |
| 1:00 | **Investigate with AI** | "The AI proposes checks. Code decides which may run." |
| 1:30 | Show the activity, or open the earlier run | "Every step is saved, so a crash does not lose or repeat work." |
| 2:30 | Click a citation such as `E1` | "Each claim must quote its evidence. Code looks for the quote. An invented one is marked, not hidden." |
| 3:15 | Show the proposed change | "Fixed rules propose this, not the AI. I started this run, so I cannot approve it." |
| 3:45 | As the approver, open **Approvals** and approve | "The approval names a digest of exactly what was read." |
| 4:15 | Show the values after the change | "Success comes from a measurement, not from the approval." |
| 4:40 | Open the download, or `SIM-E62D` | "When the evidence is not enough, it says so. That is a good result." |

## If something goes wrong

- **The AI is slow or limited:** the run says so. Show the earlier run, and explain that a failure is reported and never replaced with a made-up answer.
- **Docker is not running:** start Docker Desktop, wait a minute, then run `docker compose up -d --wait`.

## Do not claim

- that it is always right, or was tested on real incidents;
- that it repairs real systems;
- that Claude works with it, until you have run `check-ai` with a Claude key.
