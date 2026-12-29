"""Creates the synthetic incident snapshots. Not shipped in the application image.

This file knows what is wrong in each scenario. The snapshots it writes, and the application,
do not: they contain only what a monitoring system would have recorded.
Run: uv run python fixtures/generate.py
"""

import hashlib
import json
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

OUTPUT = Path(__file__).parent / "snapshots"
UNITS = {
    "request_rate": "requests/s",
    "error_rate": "percent",
    "latency_p95": "ms",
    "cpu_utilization": "percent",
    "db_pool_in_use": "connections",
    "db_pool_wait_p95": "ms",
}
Values = dict[str, float]


def stamp(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


class Builder:
    def __init__(self, code: str, seed: int, start: datetime, **header: Any) -> None:
        self.random = random.Random(seed)  # noqa: S311 - repeatable noise, not security
        self.start = start
        self.header = {
            "schema_version": "1", "code": code, "version": 1, "seed": seed,
            "clock": stamp(start + timedelta(hours=3)), **header,
        }  # fmt: skip
        self.logs: list[dict[str, Any]] = []
        self.metrics: list[list[Any]] = []

    def at(self, minute: float) -> datetime:
        return self.start + timedelta(minutes=minute)

    def series(self, service: str, values: Callable[[int], Values], gaps: range | None = None,
               gap_metrics: tuple[str, ...] = ()) -> None:  # fmt: skip
        for minute in range(180):
            for name, value in values(minute).items():
                if gaps and minute in gaps and name in gap_metrics:
                    continue
                noisy = max(0.0, value * self.random.gauss(1, 0.04))
                self.metrics.append([service, name, stamp(self.at(minute)), round(noisy, 2)])

    def log(self, service: str, minute: float, level: str, code: str | None, revision: str,
            message: str, delay: float = 1) -> None:  # fmt: skip
        at = self.at(minute + self.random.random())
        self.logs.append({
            "service": service, "at": stamp(at), "ingested_at": stamp(at + timedelta(seconds=delay)),
            "level": level, "error_code": code, "revision": revision, "message": message,
        })  # fmt: skip

    def noise(self, service: str, revision: Callable[[int], str], gap: range | None = None) -> None:
        for minute in range(180):
            if gap and minute in gap:
                continue
            for _ in range(2):
                ms = self.random.randint(40, 160)
                self.log(service, minute, "INFO", None, revision(minute),
                         f"request completed status=200 duration_ms={ms}")  # fmt: skip
            if self.random.random() < 0.06:
                self.log(service, minute, "WARN", "CLIENT_DISCONNECT", revision(minute),
                         "client closed the connection early")  # fmt: skip

    def write(self) -> None:
        self.logs.sort(key=lambda record: record["at"])
        for number, record in enumerate(self.logs, 1):
            record["id"] = f"log-{number:05d}"
        content = {**self.header, "units": UNITS, "logs": self.logs, "metrics": self.metrics}
        text = json.dumps(content, sort_keys=True, separators=(",", ":"))
        content["fingerprint"] = hashlib.sha256(text.encode()).hexdigest()
        path = OUTPUT / f"{self.header['code']}.json"
        path.write_text(json.dumps(content, separators=(",", ":")) + "\n", "utf-8", newline="\n")
        print(path.name, len(self.logs), "logs", len(self.metrics), "points")


def ramp(minute: int, start: int, length: int = 5) -> float:
    return min(1.0, max(0.0, (minute - start) / length))


def configuration_regression() -> None:
    start = datetime(2026, 3, 10, 12, tzinfo=UTC)
    change = {
        "id": "chg-104", "service": "checkout-api", "kind": "config", "revision": "cfg-58",
        "started_at": stamp(start + timedelta(minutes=117)),
        "finished_at": stamp(start + timedelta(minutes=124)),
        "summary": "Update runtime configuration (rolling, half of the instances)",
        "diff": [{"key": "db.pool.max_connections", "before": "50", "after": "10"},
                 {"key": "log.sampling", "before": "0.1", "after": "0.2"}],
    }  # fmt: skip
    earlier = {
        "id": "chg-101", "service": "payments-api", "kind": "deploy", "revision": "pay-2.8.1",
        "started_at": stamp(start + timedelta(minutes=22)),
        "finished_at": stamp(start + timedelta(minutes=27)),
        "summary": "Deploy payments-api 2.8.1",
        "diff": [{"key": "image.tag", "before": "2.8.0", "after": "2.8.1"}],
    }  # fmt: skip
    b = Builder(
        "SIM-7F3A", 7301, start, service="checkout-api",
        reported_symptoms="The API returns 500s, latency increased and customers cannot check out.",
        window_start=stamp(start + timedelta(minutes=120)),
        window_end=stamp(start + timedelta(minutes=180)),
        topology={"checkout-api": ["payments-api"], "payments-api": []},
        changes=[earlier, change], gaps=[],
    )  # fmt: skip

    def checkout(minute: int) -> Values:
        bad = ramp(minute, 120)
        return {"request_rate": 120, "error_rate": 0.3 + 17 * bad, "latency_p95": 180 + 2100 * bad,
                "cpu_utilization": 38 - 6 * bad, "db_pool_in_use": 31 - 9 * bad,
                "db_pool_wait_p95": 3 + 1900 * bad}  # fmt: skip

    b.series("checkout-api", checkout)
    b.series("payments-api", lambda _: {"request_rate": 60, "error_rate": 0.2,
                                        "latency_p95": 95, "cpu_utilization": 30})  # fmt: skip
    b.noise(
        "checkout-api", lambda m: b.random.choice(["cfg-57", "cfg-58"]) if m > 123 else "cfg-57"
    )
    b.noise("payments-api", lambda m: "pay-2.8.1" if m > 26 else "pay-2.8.0")
    for minute in range(121, 180):
        for _ in range(b.random.randint(4, 8)):
            wait = b.random.randint(2000, 2100)
            b.log("checkout-api", minute, "ERROR", "DB_POOL_TIMEOUT", "cfg-58",
                  f"could not get a database connection waited_ms={wait} status=500")  # fmt: skip
    b.write()


def load_with_distraction() -> None:
    start = datetime(2026, 4, 2, 7, tzinfo=UTC)
    change = {
        "id": "chg-221", "service": "catalog-api", "kind": "deploy", "revision": "cat-5.4.0",
        "started_at": stamp(start + timedelta(minutes=105)),
        "finished_at": stamp(start + timedelta(minutes=112)),
        "summary": "Deploy catalog-api 5.4.0 to half of the instances",
        "diff": [{"key": "image.tag", "before": "5.3.2", "after": "5.4.0"},
                 {"key": "ui.badge_text", "before": "New", "after": "Just in"}],
    }  # fmt: skip
    b = Builder(
        "SIM-B19C", 1903, start, service="catalog-api",
        reported_symptoms="Product pages are slow and some return errors.",
        window_start=stamp(start + timedelta(minutes=120)),
        window_end=stamp(start + timedelta(minutes=180)),
        topology={"catalog-api": ["search-api"], "search-api": []},
        changes=[change], gaps=[],
    )  # fmt: skip

    def catalog(minute: int) -> Values:
        load = ramp(minute, 117, 12)
        bad = ramp(minute, 122, 8)
        return {"request_rate": 200 + 460 * load, "error_rate": 0.2 + 9 * bad,
                "latency_p95": 140 + 1250 * bad, "cpu_utilization": 42 + 54 * load,
                "db_pool_in_use": 14 + 9 * load, "db_pool_wait_p95": 2 + 3 * load}  # fmt: skip

    b.series("catalog-api", catalog)
    b.series("search-api", lambda m: {"request_rate": 80 + 130 * ramp(m, 117, 12),
             "error_rate": 0.1, "latency_p95": 60, "cpu_utilization": 25 + 18 * ramp(m, 117, 12)})  # fmt: skip

    def revision(minute: int) -> str:
        return b.random.choice(["cat-5.3.2", "cat-5.4.0"]) if minute > 111 else "cat-5.3.2"

    b.noise("catalog-api", revision)
    b.noise("search-api", lambda _: "sea-1.9.0")
    for minute in range(123, 180):
        for _ in range(b.random.randint(3, 7)):
            depth = b.random.randint(512, 540)
            b.log("catalog-api", minute, "ERROR", "REQUEST_QUEUE_FULL", revision(minute),
                  f"request rejected queue_depth={depth} status=503")  # fmt: skip
    b.write()


def ambiguous() -> None:
    start = datetime(2026, 5, 19, 20, tzinfo=UTC)
    change = {
        "id": "chg-310", "service": "orders-api", "kind": "deploy", "revision": "ord-3.2.0",
        "started_at": stamp(start + timedelta(minutes=118)),
        "finished_at": stamp(start + timedelta(minutes=123)),
        "summary": "Deploy orders-api 3.2.0 to all instances",
        "diff": [{"key": "image.tag", "before": "3.1.7", "after": "3.2.0"},
                 {"key": "http.client.library", "before": "4.1", "after": "4.2"}],
    }  # fmt: skip
    gap = range(116, 150)

    def missing(service: str, source: str, reason: str) -> dict[str, str]:
        return {"service": service, "source": source, "start": stamp(start + timedelta(minutes=116)),
                "end": stamp(start + timedelta(minutes=150)), "reason": reason}  # fmt: skip

    b = Builder(
        "SIM-E62D", 6204, start, service="orders-api",
        reported_symptoms="Placing an order sometimes times out.",
        window_start=stamp(start + timedelta(minutes=120)),
        window_end=stamp(start + timedelta(minutes=180)),
        topology={"orders-api": ["inventory-api"], "inventory-api": []},
        changes=[change],
        gaps=[missing("inventory-api", "logs", "log collector restarted"),
              *(missing("inventory-api", f"metric:{name}", "metrics agent restarted")
                for name in ("request_rate", "error_rate", "latency_p95", "cpu_utilization"))],
    )  # fmt: skip

    def orders(minute: int) -> Values:
        bad = ramp(minute, 121)
        return {"request_rate": 45, "error_rate": 0.3 + 6 * bad, "latency_p95": 210 + 1500 * bad,
                "cpu_utilization": 33, "db_pool_in_use": 9, "db_pool_wait_p95": 2}  # fmt: skip

    b.series("orders-api", orders)
    names = ("request_rate", "error_rate", "latency_p95", "cpu_utilization")
    b.series("inventory-api", lambda m: {"request_rate": 44, "error_rate": 0.2,
             "latency_p95": 110 + 35 * ramp(m, 121), "cpu_utilization": 48}, gap, names)  # fmt: skip
    b.noise("orders-api", lambda m: "ord-3.2.0" if m > 121 else "ord-3.1.7")
    b.noise("inventory-api", lambda _: "inv-7.0.4", gap)
    for minute in range(122, 180):
        for _ in range(b.random.randint(1, 3)):
            b.log("orders-api", minute, "ERROR", "UPSTREAM_TIMEOUT", "ord-3.2.0",
                  "no response from inventory-api timeout_ms=2000 status=504",
                  delay=b.random.choice([1, 1, 140]))  # fmt: skip
    b.write()


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    configuration_regression()
    load_with_distraction()
    ambiguous()
