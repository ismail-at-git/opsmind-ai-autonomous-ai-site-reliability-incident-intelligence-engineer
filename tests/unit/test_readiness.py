import asyncio
import time

from opsmind.persistence.readiness import UNAVAILABLE, Readiness, within_deadline


def test_slow_cleanup_does_not_delay_the_answer() -> None:
    """Regression: a frozen database held the health check open far past its deadline."""

    async def frozen() -> Readiness:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(1)  # the driver trying to cancel its query
        raise AssertionError("unreachable")

    async def measure() -> tuple[Readiness, float]:
        started = time.monotonic()
        result = await within_deadline(frozen(), 0.05)
        return result, time.monotonic() - started

    result, elapsed = asyncio.run(measure())

    assert result == UNAVAILABLE
    assert elapsed < 0.8
