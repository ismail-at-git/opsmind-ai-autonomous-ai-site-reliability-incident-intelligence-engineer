from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from opsmind.domain.aggregate import clip, covers, ratio, statistics_of
from opsmind.domain.evidence import Gap, SearchLogs, Window

START = datetime(2026, 1, 1, tzinfo=UTC)


def at(minute: int) -> datetime:
    return START + timedelta(minutes=minute)


def gap(start: int, end: int) -> Gap:
    return Gap(start=at(start), end=at(end), reason="x")


def test_percentiles_are_never_averaged() -> None:
    plain = statistics_of("error_rate", [1, 2, 6])
    percentile = statistics_of("latency_p95", [1, 2, 6])

    assert plain is not None
    assert percentile is not None
    assert (plain.mean, plain.median) == (3, 2)
    assert (percentile.mean, percentile.median) == (None, 2)
    assert statistics_of("error_rate", []) is None


def test_ratio_needs_both_windows_and_a_non_zero_baseline() -> None:
    zero, two, six = (statistics_of("error_rate", [value]) for value in (0, 2, 6))

    assert ratio(two, six) == 3
    assert ratio(zero, six) is None
    assert ratio(None, six) is None


def test_gaps() -> None:
    assert clip([gap(0, 10), gap(50, 60)], at(5), at(20)) == [gap(5, 10)]
    assert covers([gap(0, 10), gap(10, 30)], at(0), at(20))
    assert not covers([gap(0, 10), gap(12, 30)], at(0), at(20))
    assert not covers([], at(0), at(20))


def test_requests_are_strict() -> None:
    window = {"start": START, "end": at(60)}

    with pytest.raises(ValidationError):
        SearchLogs.model_validate({"service": "a", "window": window, "tenant": "other"})
    with pytest.raises(ValidationError):
        SearchLogs.model_validate({"service": "a", "window": window, "limit": 51})
    with pytest.raises(ValidationError):
        Window(start=START, end=at(6 * 60 + 1))
    with pytest.raises(ValidationError):
        Window(start=datetime(2026, 1, 1), end=at(1))
