"""Numbers are calculated here, in code. A language model never does the arithmetic."""

from collections.abc import Sequence
from datetime import datetime
from statistics import fmean, median

from opsmind.domain.evidence import PERCENTILE_METRICS, Gap, WindowStatistics


def statistics_of(metric: str, values: Sequence[float]) -> WindowStatistics | None:
    if not values:
        return None
    return WindowStatistics(
        samples=len(values),
        minimum=min(values),
        maximum=max(values),
        median=round(median(values), 3),
        mean=None if metric in PERCENTILE_METRICS else round(fmean(values), 3),
    )


def ratio(baseline: WindowStatistics | None, incident: WindowStatistics | None) -> float | None:
    if baseline is None or incident is None or baseline.median == 0:
        return None
    return round(incident.median / baseline.median, 2)


def clip(gaps: Sequence[Gap], start: datetime, end: datetime) -> list[Gap]:
    """The parts of the gaps that fall inside a window."""
    return [
        Gap(start=max(gap.start, start), end=min(gap.end, end), reason=gap.reason)
        for gap in gaps
        if gap.start < end and gap.end > start
    ]


def covers(gaps: Sequence[Gap], start: datetime, end: datetime) -> bool:
    """Whether nothing at all was recorded in the window."""
    reached = start
    for gap in sorted(clip(gaps, start, end), key=lambda item: item.start):
        if gap.start > reached:
            return False
        reached = max(reached, gap.end)
    return reached >= end
