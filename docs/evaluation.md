# Evaluating the diagnoses

The app does not score itself, and it must not see the right answers. Scoring happens outside it, in the `evaluation` folder, which is not part of the application image.

## The accuracy test

```powershell
.\.venv\Scripts\python evaluation/benchmark.py            # runs, or continues, the test
.\.venv\Scripts\python evaluation/benchmark.py --report   # only writes the report again
.\.venv\Scripts\python -m pytest evaluation               # checks the scorer
```

It investigates synthetic incidents in a throwaway copy of the app, unseen ones three times and known ones once, and saves every result at once. When the free limit of the AI is reached it stops. Run it again later to continue. The report is in `evaluation/results/`.

- **Eight incidents are unseen.** They were written before the current version ran on them. Do not tune the app on them. If you do, move them to the known group and write new ones.
- **Twenty-two are known.** They were used while building or improving the app, so they only show that nothing broke. They are counted separately.
- **Seven of the 30 cannot be solved** from what was recorded. There, "inconclusive" is the right answer.

| Result | Meaning |
|---|---|
| correct | The right cause as `probable_cause`, or `inconclusive` when it cannot be known |
| unsure | `inconclusive`, although the cause can be known |
| confidently wrong | A wrong `probable_cause`, or only a symptom such as "high CPU". This is the dangerous one |
| unfinished | The AI failed, was overloaded or too slow |
| needs a person | The right change in unexpected words. Read it before counting it |

Runs that were stopped by the limit of the AI plan are repeated and not counted, because they say nothing about the answers. The scorer looks for the change and for key words, so also read a few answers yourself.

## Scoring other settings by hand

1. Start a throwaway copy with a new tenant, then `seed` and `ingest`.
2. Create an incident and a run through the API, with one setting changed.
3. Wait until the run has finished or is `waiting_approval`.
4. Export it:

   ```powershell
   docker compose exec -T api /app/.venv/bin/python -m opsmind export --tenant demo --run RUN_ID > run.json
   ```

5. Compare `reports[0].report` with your own answer key, outside the app.
6. Delete the throwaway copy.

`tests/live/investigate.py` does steps 1 to 4 with the real AI and prints what it said. It accepts `--profile single`, `--search dense`, `--no-rerank`, `--no-memory`, and `--approve` to approve a proposed change as a second person.

The format is described by `docs/schemas/run-export.v1.json`. New optional fields keep version 1. Renaming or removing a field makes version 2.

## What to measure

| Question | Measure |
|---|---|
| Is the cause right? | Share of supported causes that match the answer key |
| Does it know when it cannot tell? | Share of unclear incidents that end inconclusive |
| Is the evidence real? | Share of claims without problems |
| Does search find the right runbook? | Rank of the expected passage in `candidates` |
| What does it cost? | Tokens, working time and price per run |

## Be careful with small numbers

All incidents were made for this app, so good results on them say little about real ones. Repeat each setting often, because the same model can answer differently. Report wrong and failed runs too.

RAGAS and DeepEval can score whether an answer follows from its text. They use a model as the judge, so they cost money and can be wrong as well. If you use them, do it on exports and never inside the app.
