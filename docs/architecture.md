# Architecture

One Python package runs as two processes, the API and the worker. PostgreSQL is the only server they depend on.

```mermaid
flowchart LR
    B[Browser] -->|cookie, CSRF token| A[API<br/>role: app]
    A -->|incident, run, job, decision| D[(PostgreSQL<br/>row-level security)]
    W[Worker<br/>role: worker] -->|claims jobs, saves results| D
    W -->|starts, stdio, one capability| M[MCP evidence server<br/>role: reader, read-only]
    M -->|one tenant, one dataset| D
    W -->|HTTPS| G[Gemini or Claude]
    S[Search models<br/>local files] --> M
```

The browser reaches only the API, and only the worker reaches the internet.

## One investigation

```mermaid
flowchart TD
    P[Plan: AI proposes checks, code allows or refuses] --> C[Collect: logs, metrics, changes, research]
    C --> N[Analyse: AI compares causes and quotes evidence]
    N --> V{Check: code tests quotes, numbers and order.<br/>A second AI call reviews}
    V -->|still open, once| C
    V --> R[Advise]
    R --> U[Publish report 1]
    U -->|cause supported and a safe fix is known| I[/Wait for a person/]
    U -->|otherwise| E([End])
    I --> X[Check the approval again, change the simulation, measure]
    X --> F[Publish report 2] --> E
```

## States of a run

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> waiting_approval
    waiting_approval --> running: decision or expiry
    running --> completed
    running --> partial: a limit was reached
    running --> failed
    queued --> cancelled
    running --> cancelled
    waiting_approval --> cancelled
```

A run's state, its diagnosis and its recovery are three separate values. A completed run can be inconclusive.

## Three kinds of memory

| Kind | Where | Used for |
|---|---|---|
| Working memory | `checkpoints` schema | Continue one run after a restart |
| Runbooks | `documents`, `passages` | What to check. Never proof |
| Reviewed incidents | `episodes` | Ideas from earlier incidents. Never proof |

## Where to look

| Folder in `src/opsmind` | Contents |
|---|---|
| `api` | Routes, sessions, error format |
| `domain` | Types and rules without a database |
| `persistence` | All SQL |
| `worker` | Job loop and leases |
| `workflows` | Graph, check policy, claim checker, prompts |
| `tools`, `adapters` | MCP server, broker, simulated sources |
| `retrieval` | Runbook search and reviewed incidents |
| `models` | Gemini and Claude behind one gateway |
