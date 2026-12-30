# OpsMind AI

**Autonomous AI Site Reliability & Incident Intelligence Engineer**

OpsMind AI is an operator console for investigating service incidents. It gathers evidence from logs, metrics, changes and runbooks, lets an AI compare possible causes, checks every quote with code, and asks a second person before it changes anything.

![An investigation that found the cause and waits for approval](docs/images/investigation.png)

> **It works on synthetic data only, and its one recovery action is simulated.** The AI can be wrong. The app then shows how weak the evidence is; it does not hide it. What has been tested, and how, is in [verification](docs/verification.md).

## What it does

- **Investigates:** an AI proposes checks and compares causes. Code allows or refuses each check, and stops after two rounds.
- **Shows its evidence:** every claim links to the log summary, metric or change that it quotes. Invented quotes are marked and not used.
- **Admits doubt:** "no cause established" is a normal result.
- **Asks first:** a known safe fix becomes a proposal. Someone other than the requester approves it, and the result is measured.
- **Survives crashes:** another worker continues from the last saved step, without repeating a change.
- **Remembers what people reviewed:** as ideas for later incidents, never as proof.

## How accurate is it?

Measured on 2026-12-29 and 2026-12-30 with the free model `gemini-3.5-flash-lite`, on synthetic incidents whose real cause is known:

| Version | Incidents | Runs | Correct | Unsure | Confidently wrong | Unfinished |
|---|---|---|---|---|---|---|
| First | 9 unseen | 9 | 7 | 1 | 1 | 0 |
| Second | 10 unseen | 10 | 3 | 1 | 1 | 5 |
| **Current** | 8 unseen | 24 | **23** | 1 | 0 | 0 |
| **Current** | 22 known | 22 | **20** | 1 | 1 | 0 |

"Unseen" means that the incidents were written before that version ran on them. "Known" ones were already used to improve the app. Each version was improved with the mistakes of the one before. The test of the current version was stopped once by the free limit of the AI, after 25 runs, and then finished all 46 planned runs. The [full report](evaluation/results/gemini-3.5-flash-lite.final.md) lists every incident.

Read these numbers with care:

- **They are few.** Even without a mistake in the 24 unseen runs, the real share of correct answers could be as low as about 80%.
- **They are synthetic.** They say nothing certain about real incidents, which are messier.
- **The free AI service is often overloaded.** It refused more than half of the requests during the test. The app tries again, so a run usually takes 1 to 4 minutes.
- **It can be confidently wrong.** The current version once blamed a deployment although monitoring data was missing and the cause could not be known. That is why a person approves every change.

[Verification](docs/verification.md) lists the mistakes. [Evaluation](docs/evaluation.md) explains the scoring and how to repeat it.

### Is it ready for production?

No. It is a working demonstration. It cannot read real monitoring systems yet, its only fix is simulated, and running it on a shared server with HTTPS and company sign-in has not been tested. [Real systems](docs/real-adapters.md) describes the next step.

## Set up

You need Git, [uv](https://docs.astral.sh/uv/) and [Docker Desktop](https://docs.docker.com/desktop/). Run these in PowerShell from the project folder:

```powershell
uv python install 3.12
$python = uv python find --system --managed-python 3.12
& $python -m venv --without-pip .venv
uv sync --locked
uv run python -m opsmind doctor
```

On Linux or macOS, `uv sync --locked` creates the environment itself, so the two lines before it are not needed.

**Why create `.venv` separately on Windows?** Smart App Control can block the unsigned launchers that uv generates. A standard virtual environment and `python -m ...` commands avoid those launchers, so Smart App Control can stay on. See [tested versions](docs/compatibility.md).

`doctor` checks your machine without changing it. It exits with code 1 if a prerequisite, such as Docker, is missing.

## Start and stop

Start Docker Desktop first.

```powershell
uv run python -m opsmind init-env   # adds missing random passwords to .env
docker compose up -d --build --wait # start everything
docker compose down                 # stop; your data is kept
```

The first time, create an organisation, load the synthetic datasets and create an account. The last command asks for a password of at least 12 characters:

```powershell
docker compose run --rm admin create-tenant --slug demo --name Demo --service checkout-api
docker compose run --rm admin seed --tenant demo
docker compose run --rm models                     # downloads the search models, about 180 MB
docker compose run --rm admin ingest --tenant demo # indexes the runbooks
docker compose run --rm admin create-user --email you@example.com --tenant demo --role investigator
docker compose run --rm admin create-user --email approver@example.com --tenant demo --role approver
```

Then open <http://127.0.0.1:8000>, sign in and create an incident from a synthetic dataset. **Collect evidence** works without an AI. **Investigate with AI** needs the next step. You need the second account because nobody can approve a change from their own investigation. Roles are `viewer`, `investigator`, `approver` and `admin`. Repeat `--role` to give several; `admin` does not include the others.

### Choose the AI model

In `.env`, set `OPSMIND_AI_PROVIDER` to `gemini` or `claude` and fill in the key of that provider. Then:

```powershell
docker compose up -d
docker compose run --rm worker check-ai
```

`check-ai` asks one small question and names the problem if it fails. The default Gemini model is fast. `OPSMIND_AI_MODEL=gemini-helium` was more decisive in our few tests, but slower, and its free plan allows 20 requests per day. An investigation needs 4 to 6. With Gemini's free tier, Google may use what you send to improve its products, so use synthetic data only. See [ADR 0004](docs/adr/0004-ai-providers.md).

The API documentation is at <http://127.0.0.1:8000/docs>. The API is reachable only from this computer, and the database has no port on it at all.

Do not add `-v` to `docker compose down` unless you want to delete the database.

**See an outage reported honestly:** run `docker compose stop db`, watch the System status page, then run `docker compose start db`.

## If something does not work

| What you see | What to do |
|---|---|
| `docker` cannot connect | Start Docker Desktop and wait until it says that it is running |
| **Investigate with AI** is grey | Set the provider and key in `.env`, then run `docker compose up -d` |
| A run ends with `rate_limited` | The AI's free limit was reached. Try again later |
| A run ends with `timeout` | The AI was too slow. Start the run again |
| A run ends with `overloaded` | The AI service was too busy for several minutes. Try again later |
| A run ends with `bad_credentials` | The key is wrong. Run `check-ai` after you change it |
| "No similar incident has been reviewed" | Normal until an approver has reviewed one |
| Anything else | `docker compose logs api worker` |

## Check the code

```powershell
uv run ruff check .
uv run ruff format --check .
uv run python -m mypy
uv run python -m pytest
```

Run every test against a real, disposable PostgreSQL. This does not touch your development data:

```powershell
docker compose -f compose.test.yaml --profile models build
docker compose -f compose.test.yaml run --rm tests
docker compose -f compose.test.yaml run --rm web
docker compose -f compose.test.yaml run --rm models # real search models
docker compose -f compose.test.yaml down -v
```

Run the whole journey in Microsoft Edge on a throwaway copy of the app, including a killed worker:

```powershell
uv run --group smoke python tests/smoke/browser_journey.py
```

Rehearse a backup and restore while a run waits for approval, also on a throwaway copy:

```powershell
uv run --group smoke python tests/smoke/backup_restore.py
```

Investigate the synthetic incidents with the real AI from `.env`. This uses your AI quota:

```powershell
uv run python tests/live/investigate.py
```

Measure the accuracy. This also uses your AI quota. It saves every result, so run it again to continue after a limit:

```powershell
uv run python evaluation/benchmark.py
uv run python -m pytest evaluation    # checks the scorer, without an AI
```

## Folders

| Folder | Contents |
|---|---|
| `src/opsmind` | The application: API, worker, AI steps, rules and tools |
| `web` | The website |
| `migrations` | Database changes |
| `deploy` | Docker files |
| `fixtures` | The three incidents and the runbooks that come with the app |
| `evaluation` | The accuracy test: more incidents, the answer key, the scorer and all results |
| `tests` | Automatic tests |
| `docs` | Documentation |

Never upload `.env` (keys and passwords) or `backup/` (database copies). Git ignores both, and also `.venv`, caches and test output.

## Documentation

| Read this | For |
|---|---|
| [Architecture](docs/architecture.md) | How the parts work together |
| [Verification](docs/verification.md) | What was tested, with results and limits |
| [Demo](docs/demo.md) and [interview guide](docs/interview-guide.md) | Showing and explaining the project |
| [Learning notes](docs/learning/) and [decisions](docs/adr/) | Why it is built this way |
| [Threat model](docs/threat-model.md) | Security, and what remains |
| [Operations](docs/operations.md) | Backup, upgrade, logs and shared servers |
| [Evaluation](docs/evaluation.md) and [real systems](docs/real-adapters.md) | Going further |
| [Specification](docs/SPECIFICATION.md), [progress](docs/PROGRESS.md), [versions](docs/compatibility.md) | Reference |
