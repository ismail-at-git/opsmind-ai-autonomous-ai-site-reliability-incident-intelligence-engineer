# OpsMind AI

**Autonomous AI Site Reliability & Incident Intelligence Engineer**

OpsMind AI will be an operator console for investigating service incidents. It is designed to gather evidence from logs, metrics, deployments and runbooks, compare possible causes, cite its sources, and ask a human before any simulated recovery action.

> **Status: early foundation (Phase 1, slice 1a).** Only the project setup and the `doctor` command work today. There is no API, web interface, database or AI investigation yet. See [progress](docs/PROGRESS.md).

## Set up

You need Git and [uv](https://docs.astral.sh/uv/). Run these in PowerShell from the project folder:

```powershell
uv python install 3.12
$python = uv python find --system --managed-python 3.12
& $python -m venv --without-pip .venv
uv sync --locked
uv run python -m opsmind doctor
```

On Linux or macOS, `uv sync --locked` creates the environment itself, so the two lines before it are not needed.

**Why create `.venv` separately on Windows?** Smart App Control can block the unsigned launchers that uv generates. A standard virtual environment and `python -m ...` commands avoid those launchers, so Smart App Control can stay on. See [tested versions](docs/compatibility.md).

`doctor` checks your machine without changing it. It exits with code 1 if a prerequisite for later slices, such as Docker or Node.js, is missing.

## Check the code

```powershell
uv run ruff check .
uv run ruff format --check .
uv run python -m mypy
uv run python -m pytest
```

There is nothing to start or stop yet.

## Documentation

- [Full specification](docs/SPECIFICATION.md)
- [Progress and next gate](docs/PROGRESS.md)
- [Tested versions](docs/compatibility.md)
- [Architecture decisions](docs/adr/)
- [Learning notes](docs/learning/)
