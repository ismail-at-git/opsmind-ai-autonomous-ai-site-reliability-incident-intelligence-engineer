"""What the simulated service does in the ten minutes after a setting is restored.

It is a small model of a connection pool, not a script of a happy ending. Requests wait only while
they need more connections than the pool allows, so a value that is too low does not help, and a
service whose problem lies elsewhere does not recover.
"""

import random
from collections.abc import Mapping
from statistics import median
from uuid import UUID

METRICS = {"error_rate": "percent", "db_pool_wait_p95": "ms"}
MINUTES = 10
WAITING_MS = 100  # above this, the pool was what held requests back


def after_change(
    before: Mapping[str, float], during: Mapping[str, float], needed: float, limit: int, seed: UUID
) -> dict[str, float]:
    """Medians after the change. `needed` is how many connections the normal traffic used."""
    noise = random.Random(seed.int)  # noqa: S311 - repeatable simulation, not security
    pool_was_the_problem = during["db_pool_wait_p95"] > WAITING_MS
    fixed = pool_was_the_problem and limit >= needed
    level = before if fixed else during
    return {
        metric: round(median(level[metric] * noise.gauss(1, 0.05) for _ in range(MINUTES)), 2)
        for metric in METRICS
    }
