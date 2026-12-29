# ADR 0004: Gemini first, Claude as an alternative

- **Status:** accepted by the project owner; Gemini verified live, Claude contract-tested only
- **Date:** 2026-12-29

## Context

The specification names hosted Claude or local Ollama. The Claude API has no free tier, and a useful local model does not fit beside Docker in 16 GB of memory. The owner wants to start free and be able to change later.

## Decision

- Gemini is the first provider and Claude the second. This departs from the specification.
- `OPSMIND_AI_PROVIDER` and `OPSMIND_AI_MODEL` in `.env` choose the model. A restart applies the change.
- Both sit behind `ModelGateway`, which owns the deadline, one retry and one repair of an invalid answer. The SDKs' own retries are off, so every attempt is counted.
- There is no fallback to another provider. A failure is shown, and nobody is moved to a paid model without choosing it.
- Only the worker receives a key. The API learns only whether one exists.

## Consequences

- Google may use free-tier content to improve its products. Use synthetic data only. Requests are sent with `store=false`.
- The free tier has request limits, so an investigation can stop with `rate_limited`.
- Answer quality can differ between models. The three datasets will be used to compare them after Phase 5.
- The Gemini SDK has no public name for this API's exceptions, so we import a private one. The contract tests fail if an update moves it.
