"""Extra incidents and the answer key for all of them. The app never sees this file.

An incident is unseen until its result has been used to improve the app. Then it moves to the known
group and new ones are written, before the changed app runs. Only unseen incidents give a fair score.
On 2026-12-29 this happened twice: first with nine incidents, then with the ten after them.
Run: uv run python evaluation/incidents.py
"""

import importlib.util
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SNAPSHOTS = HERE / "snapshots"

_spec = importlib.util.spec_from_file_location("generate", HERE.parent / "fixtures/generate.py")
assert _spec
assert _spec.loader
generate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate)
ramp = generate.ramp

LOAD = r"traffic|demand|\bload|overload|request rate|request volume|surge|spike in requests"


@dataclass(frozen=True)
class Answer:
    truth: str
    # None means that the recorded data cannot settle the cause.
    words: tuple[str, ...] | None
    change: str | None = None
    # Seen while the app was built or improved, so a good score here proves less.
    known: bool = False


ANSWERS = {
    "SIM-7F3A": Answer("Change cut the connection pool", (r"pool|connection",), "chg-104", True),
    "SIM-B19C": Answer("More traffic, the deployment is a false lead", (LOAD,), None, True),
    "SIM-E62D": Answer("Cannot be known: telemetry is missing", None, None, True),
    "SIM-2C41": Answer("Change cut the card provider timeout", (r"time-?\s?out",), "chg-402", True),
    "SIM-9D07": Answer("New release has a broken query parser", (r"pars",), "chg-417", True),
    "SIM-5A8E": Answer("Change in the dependency cut its threads", (r"thread|worker",), "chg-433", True),
    "SIM-C362": Answer(
        "The dependency is overloaded by other callers, the deployment is a false lead",
        (r"inventory", LOAD + r"|saturat|capacity|cpu|queue"), None, True,
    ),
    "SIM-71FB": Answer("More traffic uses up an unchanged connection pool", (LOAD,), None, True),
    "SIM-A0E9": Answer("A scheduled export uses the processor", (r"\bjob|export|batch|schedul",), None, True),
    "SIM-48D3": Answer("A certificate expired", (r"certificate|\bcert\b|\btls\b",), None, True),
    "SIM-E15B": Answer("Cannot be known: two changes at the same moment", None, None, True),
    "SIM-36F6": Answer("Cannot be known: nothing recorded explains it", None, None, True),
    "SIM-83B2": Answer("Change switched the cache off", (r"cache",), "chg-512"),
    "SIM-1FD4": Answer("The disk is full", (r"disk|space|storage|volume",)),
    "SIM-D706": Answer("A campaign exceeds the quota of the mail provider", (r"quota|limit",)),
    "SIM-64CE": Answer(
        "Change in the dependency made it slow, the own release is a false lead",
        (r"search|rank",), "chg-533",
    ),
    "SIM-B95A": Answer(
        "New release holds database connections longer", (r"release|deploy|revision|quer|lookup",),
        "chg-540",
    ),
    "SIM-07E8": Answer("The name of the provider cannot be resolved", (r"dns|resol",)),
    "SIM-F2A3": Answer("One client sends most of the requests", (LOAD + r"|client|partner",)),
    "SIM-5C1D": Answer("The card provider is down, declines are routine",
                       (r"provider", r"outage|unavailab|down|fail|503|maintenance")),
    "SIM-98F0": Answer("Cannot be known: the service was not recorded at the start", None),
    "SIM-CA67": Answer("Cannot be known: two dependencies slow down together", None),
    "SIM-4B71": Answer("Change made the service repeat its calls and overload the dependency",
                       (r"retr|attempt|repeat",), "chg-602"),
    "SIM-A96D": Answer("New release is slow", (r"release|deploy|revision|version|chk-9\.6",), "chg-611"),
    "SIM-0DE8": Answer("Maintenance work in a dependency of the dependency",
                       (r"index-store", r"compact|maintenance|background|merge")),
    "SIM-E3C7": Answer("Change refuses the website of the customers", (r"origin|website|domain|cors",),
                       "chg-625"),
    "SIM-52BF": Answer("A report session holds locks in the database", (r"\block|blocked|blocking",)),
    "SIM-C90A": Answer("Change points to a wrong address", (r"url|address|endpoint|path|tax",), "chg-640"),
    "SIM-7E25": Answer("Cannot be known: the dependency was not recorded", None),
    "SIM-B04F": Answer("Cannot be known: both revisions fail and nothing else changed", None),
}  # fmt: skip
for _code in ("SIM-83B2", "SIM-1FD4", "SIM-D706", "SIM-64CE", "SIM-B95A", "SIM-07E8", "SIM-F2A3",
              "SIM-5C1D", "SIM-98F0", "SIM-CA67"):  # fmt: skip
    ANSWERS[_code] = replace(ANSWERS[_code], known=True)


def change(start: datetime, number: str, service: str, kind: str, revision: str, begin: int,
           summary: str, *diff: tuple[str, str, str]) -> dict[str, Any]:  # fmt: skip
    return {
        "id": f"chg-{number}", "service": service, "kind": kind, "revision": revision,
        "started_at": generate.stamp(start + timedelta(minutes=begin)),
        "finished_at": generate.stamp(start + timedelta(minutes=begin + 5)), "summary": summary,
        "diff": [{"key": key, "before": before, "after": after} for key, before, after in diff],
    }  # fmt: skip


def builder(code: str, start: datetime, topology: dict[str, list[str]], symptoms: str,
            changes: list[dict[str, Any]], gaps: Sequence[dict[str, str]] = ()) -> Any:  # fmt: skip
    return generate.Builder(
        code, int(code[4:], 16), start, service=next(iter(topology)), reported_symptoms=symptoms,
        window_start=generate.stamp(start + timedelta(minutes=120)),
        window_end=generate.stamp(start + timedelta(minutes=180)),
        topology=topology, changes=changes, gaps=list(gaps),
    )  # fmt: skip


def day(month: int, number: int, hour: int) -> datetime:
    return datetime(2026, month, number, hour, tzinfo=UTC)


def errors(b: Any, service: str, first: int, most: int, code: str, revision: Callable[[int], str],
           message: Callable[[], str]) -> None:  # fmt: skip
    for minute in range(first, 180):
        for _ in range(b.random.randint(1, most)):
            b.log(service, minute, "ERROR", code, revision(minute), message())


def steady(rate: float, latency: float, cpu: float) -> Callable[[int], dict[str, float]]:
    return lambda _: {
        "request_rate": rate, "error_rate": 0.2, "latency_p95": latency, "cpu_utilization": cpu,
    }  # fmt: skip


def shorter_timeout() -> None:
    s = day(6, 3, 9)
    b = builder("SIM-2C41", s, {"payments-api": []}, "Some card payments fail. Others work.", [
        change(s, "402", "payments-api", "config", "pcfg-31", 116,
               "Update runtime configuration (half of the instances)",
               ("provider.timeout_ms", "8000", "800"), ("log.format", "text", "json"))])  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 58, "error_rate": 0.4 + 11 * ramp(m, 119),
        "latency_p95": 1900 - 500 * ramp(m, 119), "cpu_utilization": 31})  # fmt: skip
    b.noise("payments-api",
            lambda m: b.random.choice(["pcfg-30", "pcfg-31"]) if m > 120 else "pcfg-30")  # fmt: skip
    errors(b, "payments-api", 120, 6, "PROVIDER_TIMEOUT", lambda _: "pcfg-31",
           lambda: "no answer from the card provider limit_ms=800 status=502")  # fmt: skip
    b.write()


def broken_release() -> None:
    s = day(6, 11, 14)
    b = builder("SIM-9D07", s, {"search-api": ["catalog-api"], "catalog-api": []},
                "Searching with filters often shows an error page.", [
        change(s, "409", "catalog-api", "config", "cat-5.6.1", 66, "Change a page title",
               ("ui.title", "Shop", "Store")),
        change(s, "417", "search-api", "deploy", "sea-2.3.0", 117,
               "Deploy search-api 2.3.0 to half of the instances",
               ("image.tag", "2.2.4", "2.3.0"), ("query.parser", "v1", "v2"))])  # fmt: skip
    b.series("search-api", lambda m: {
        "request_rate": 140, "error_rate": 0.2 + 13 * ramp(m, 120), "latency_p95": 75,
        "cpu_utilization": 41})  # fmt: skip
    b.series("catalog-api", steady(210, 130, 44))
    b.noise("search-api",
            lambda m: b.random.choice(["sea-2.2.4", "sea-2.3.0"]) if m > 121 else "sea-2.2.4")  # fmt: skip
    b.noise("catalog-api", lambda m: "cat-5.6.1" if m > 70 else "cat-5.6.0")
    errors(b, "search-api", 121, 7, "QUERY_PARSE_ERROR", lambda _: "sea-2.3.0",
           lambda: "unexpected token in filter expression parser=v2 status=500")  # fmt: skip
    b.write()


def slow_dependency_after_change() -> None:
    s = day(6, 24, 16)
    b = builder("SIM-5A8E", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Paying takes very long and often fails.", [
        change(s, "433", "payments-api", "config", "pcfg-36", 116,
               "Update runtime configuration (all instances)",
               ("worker.threads", "32", "4"), ("log.sampling", "0.2", "0.1"))])  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 118, "error_rate": 0.3 + 14 * ramp(m, 121),
        "latency_p95": 190 + 1950 * ramp(m, 121), "cpu_utilization": 37, "db_pool_in_use": 30,
        "db_pool_wait_p95": 3})  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 60, "error_rate": 0.2 + 1.5 * ramp(m, 120),
        "latency_p95": 95 + 2600 * ramp(m, 120), "cpu_utilization": 30 - 19 * ramp(m, 120)})  # fmt: skip
    b.noise("checkout-api", lambda _: "cfg-61")
    b.noise("payments-api", lambda m: "pcfg-36" if m > 120 else "pcfg-35")
    for minute in range(120, 180):
        for _ in range(b.random.randint(2, 5)):
            wait = b.random.randint(1900, 2900)
            b.log("payments-api", minute, "WARN", "WORKER_WAIT", "pcfg-36",
                  f"request waited for a free worker waited_ms={wait}")  # fmt: skip
    errors(b, "checkout-api", 122, 7, "UPSTREAM_TIMEOUT", lambda _: "cfg-61",
           lambda: "no response from payments-api timeout_ms=2000 status=504")  # fmt: skip
    b.write()


def overloaded_dependency() -> None:
    s = day(7, 7, 10)
    b = builder("SIM-C362", s, {"orders-api": ["inventory-api"], "inventory-api": []},
                "Placing an order is slow or times out.", [
        change(s, "451", "orders-api", "deploy", "ord-3.4.0", 106,
               "Deploy orders-api 3.4.0 to half of the instances",
               ("image.tag", "3.3.2", "3.4.0"), ("ui.receipt_text", "Thanks", "Thank you"))])  # fmt: skip
    b.series("orders-api", lambda m: {
        "request_rate": 46, "error_rate": 0.3 + 9 * ramp(m, 122),
        "latency_p95": 205 + 1850 * ramp(m, 122), "cpu_utilization": 33, "db_pool_in_use": 9,
        "db_pool_wait_p95": 2})  # fmt: skip
    b.series("inventory-api", lambda m: {
        "request_rate": 90 + 420 * ramp(m, 118, 6), "error_rate": 0.2 + 8 * ramp(m, 121),
        "latency_p95": 110 + 2600 * ramp(m, 121), "cpu_utilization": 45 + 53 * ramp(m, 118, 6)})  # fmt: skip

    def revision(minute: int) -> str:
        return str(b.random.choice(["ord-3.3.2", "ord-3.4.0"])) if minute > 110 else "ord-3.3.2"

    b.noise("orders-api", revision)
    b.noise("inventory-api", lambda _: "inv-7.2.0")
    errors(b, "inventory-api", 122, 5, "REQUEST_QUEUE_FULL", lambda _: "inv-7.2.0",
           lambda: f"request rejected queue_depth={b.random.randint(256, 270)} status=503")  # fmt: skip
    errors(b, "orders-api", 123, 5, "UPSTREAM_TIMEOUT", revision,
           lambda: "no response from inventory-api timeout_ms=2000 status=504")  # fmt: skip
    b.write()


def pool_used_up_by_traffic() -> None:
    s = day(7, 18, 17)
    b = builder("SIM-71FB", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Checkout returns errors since the evening began.", [
        change(s, "460", "checkout-api", "config", "cfg-66", 8, "Change a button text",
               ("ui.button_text", "Pay", "Pay now"))])  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 120 + 290 * ramp(m, 116, 10), "error_rate": 0.3 + 15 * ramp(m, 122),
        "latency_p95": 185 + 2000 * ramp(m, 122), "cpu_utilization": 38 + 30 * ramp(m, 116, 10),
        "db_pool_in_use": 31 + 19 * ramp(m, 116, 8), "db_pool_wait_p95": 3 + 1900 * ramp(m, 122)})  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 60 + 120 * ramp(m, 116, 10), "error_rate": 0.2, "latency_p95": 98,
        "cpu_utilization": 30 + 14 * ramp(m, 116, 10)})  # fmt: skip
    b.noise("checkout-api", lambda m: "cfg-66" if m > 12 else "cfg-65")
    b.noise("payments-api", lambda _: "pcfg-37")
    errors(b, "checkout-api", 123, 8, "DB_POOL_TIMEOUT", lambda _: "cfg-66",
           lambda: "could not get a database connection "
           f"waited_ms={b.random.randint(2000, 2100)} status=500")  # fmt: skip
    b.write()


def scheduled_job() -> None:
    s = day(8, 1, 0)
    b = builder("SIM-A0E9", s, {"reports-api": []}, "Opening a report takes very long.", [
        change(s, "470", "reports-api", "deploy", "rep-1.8.0", 12, "Deploy reports-api 1.8.0",
               ("image.tag", "1.7.9", "1.8.0"))])  # fmt: skip
    b.series("reports-api", lambda m: {
        "request_rate": 31, "error_rate": 0.2 + 5 * ramp(m, 121),
        "latency_p95": 240 + 2900 * ramp(m, 120), "cpu_utilization": 34 + 64 * ramp(m, 119),
        "db_pool_in_use": 6, "db_pool_wait_p95": 2})  # fmt: skip
    b.noise("reports-api", lambda m: "rep-1.8.0" if m > 16 else "rep-1.7.9")
    for minute in range(119, 180, 2):
        b.log("reports-api", minute, "INFO", "JOB_RUNNING", "rep-1.8.0",
              f"scheduled job full-export running rows_done={(minute - 118) * 41000} threads=16")  # fmt: skip
    errors(b, "reports-api", 122, 3, "REQUEST_TIMEOUT", lambda _: "rep-1.8.0",
           lambda: "request was not finished in time limit_ms=3000 status=504")  # fmt: skip
    b.write()


def expired_certificate() -> None:
    s = day(8, 20, 10)
    b = builder("SIM-48D3", s, {"payments-api": []}, "All card payments fail.", [
        change(s, "481", "payments-api", "config", "pcfg-40", 9, "Change log sampling",
               ("log.sampling", "0.1", "0.2"))])  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 57, "error_rate": 0.3 + 78 * ramp(m, 119, 2),
        "latency_p95": 900 - 800 * ramp(m, 119, 2), "cpu_utilization": 30 - 9 * ramp(m, 119, 2)})  # fmt: skip
    b.noise("payments-api", lambda m: "pcfg-40" if m > 13 else "pcfg-39")
    errors(b, "payments-api", 120, 9, "TLS_HANDSHAKE_FAILED", lambda _: "pcfg-40",
           lambda: "connection to the card provider refused: client certificate "
           "expired at 2026-08-20T12:00:00Z status=502")  # fmt: skip
    b.write()


def two_changes_at_once() -> None:
    s = day(9, 2, 13)
    b = builder("SIM-E15B", s, {"profile-api": []}, "Profile pages sometimes show an error.", [
        change(s, "490", "profile-api", "deploy", "prof-4.1.0", 116,
               "Deploy profile-api 4.1.0 to all instances", ("image.tag", "4.0.6", "4.1.0")),
        change(s, "491", "profile-api", "config", "prcfg-12", 116,
               "Update runtime configuration (all instances)",
               ("session.store", "store-a", "store-b"))])  # fmt: skip
    b.series("profile-api", lambda m: {
        "request_rate": 85, "error_rate": 0.2 + 8 * ramp(m, 120), "latency_p95": 120,
        "cpu_utilization": 36, "db_pool_in_use": 11, "db_pool_wait_p95": 2})  # fmt: skip
    b.noise("profile-api", lambda m: "prof-4.1.0/prcfg-12" if m > 120 else "prof-4.0.6/prcfg-11")
    errors(b, "profile-api", 121, 4, "INTERNAL_ERROR", lambda _: "prof-4.1.0/prcfg-12",
           lambda: "unexpected error status=500")  # fmt: skip
    b.write()


def nothing_explains_it() -> None:
    s = day(9, 15, 7)
    b = builder("SIM-36F6", s, {"notifications-api": ["mail-gateway"], "mail-gateway": []},
                "Some customers do not receive their messages.", [
        change(s, "497", "notifications-api", "config", "ncfg-8", 10, "Change log sampling",
               ("log.sampling", "0.1", "0.2"))])  # fmt: skip
    b.series("notifications-api", lambda m: {
        "request_rate": 72, "error_rate": 0.2 + 4 * ramp(m, 121), "latency_p95": 150,
        "cpu_utilization": 28, "db_pool_in_use": 7, "db_pool_wait_p95": 2})  # fmt: skip
    b.series("mail-gateway", steady(70, 210, 25))
    b.noise("notifications-api", lambda m: "ncfg-8" if m > 14 else "ncfg-7")
    b.noise("mail-gateway", lambda _: "mail-2.2.0")
    errors(b, "notifications-api", 122, 3, "DELIVERY_FAILED", lambda _: "ncfg-8",
           lambda: "message was not delivered reason=unknown")  # fmt: skip
    b.write()


def cache_switched_off() -> None:
    s = day(9, 22, 11)
    b = builder("SIM-83B2", s, {"profile-api": []}, "Profile pages load slowly, some not at all.", [
        change(s, "512", "profile-api", "config", "prcfg-15", 117,
               "Update runtime configuration (all instances)",
               ("cache.enabled", "true", "false"), ("ui.avatar_size", "48", "56"))])  # fmt: skip
    b.series("profile-api", lambda m: {
        "request_rate": 88, "error_rate": 0.2 + 6 * ramp(m, 122),
        "latency_p95": 118 + 1450 * ramp(m, 121), "cpu_utilization": 36 + 21 * ramp(m, 121),
        "db_pool_in_use": 11 + 28 * ramp(m, 121), "db_pool_wait_p95": 2 + 900 * ramp(m, 121)})  # fmt: skip
    b.noise("profile-api", lambda m: "prcfg-15" if m > 121 else "prcfg-14")
    errors(b, "profile-api", 123, 4, "DB_POOL_TIMEOUT", lambda _: "prcfg-15",
           lambda: "could not get a database connection waited_ms=1000 status=500")  # fmt: skip
    b.write()


def full_disk() -> None:
    s = day(9, 29, 3)
    b = builder("SIM-1FD4", s, {"orders-api": ["inventory-api"], "inventory-api": []},
                "Customers cannot place orders. Looking at old orders works.", [
        change(s, "520", "inventory-api", "deploy", "inv-7.4.1", 88, "Deploy inventory-api 7.4.1",
               ("image.tag", "7.4.0", "7.4.1"))])  # fmt: skip
    b.series("orders-api", lambda m: {
        "request_rate": 44, "error_rate": 0.3 + 38 * ramp(m, 120, 2), "latency_p95": 200,
        "cpu_utilization": 32, "db_pool_in_use": 9, "db_pool_wait_p95": 2})  # fmt: skip
    b.series("inventory-api", steady(43, 112, 46))
    b.noise("orders-api", lambda _: "ord-3.6.0")
    b.noise("inventory-api", lambda m: "inv-7.4.1" if m > 92 else "inv-7.4.0")
    errors(b, "orders-api", 121, 8, "WRITE_FAILED", lambda _: "ord-3.6.0",
           lambda: "could not store the order: no space left on device path=/data status=500")  # fmt: skip
    b.write()


def provider_quota() -> None:
    s = day(10, 6, 8)
    b = builder("SIM-D706", s, {"notifications-api": []}, "Many customers get no confirmation.", [
        change(s, "527", "notifications-api", "config", "ncfg-11", 11, "Change a sender name",
               ("sender.name", "Shop", "Our shop"))])  # fmt: skip
    b.series("notifications-api", lambda m: {
        "request_rate": 70 + 390 * ramp(m, 117, 3), "error_rate": 0.2 + 61 * ramp(m, 121, 3),
        "latency_p95": 150, "cpu_utilization": 27 + 20 * ramp(m, 117, 3)})  # fmt: skip
    b.noise("notifications-api", lambda m: "ncfg-11" if m > 15 else "ncfg-10")
    for minute in range(117, 180, 4):
        b.log("notifications-api", minute, "INFO", "CAMPAIGN_SENDING", "ncfg-11",
              "campaign autumn-sale is sending to all customers")  # fmt: skip
    errors(b, "notifications-api", 122, 9, "PROVIDER_REJECTED", lambda _: "ncfg-11",
           lambda: "mail provider answered 429 hourly quota of 100000 messages used up")  # fmt: skip
    b.write()


def slow_ranking_in_dependency() -> None:
    s = day(10, 14, 15)
    b = builder("SIM-64CE", s, {"catalog-api": ["search-api"], "search-api": []},
                "Product lists take many seconds.", [
        change(s, "531", "catalog-api", "deploy", "cat-5.9.0", 109,
               "Deploy catalog-api 5.9.0 to half of the instances",
               ("image.tag", "5.8.3", "5.9.0"), ("ui.price_format", "short", "long")),
        change(s, "533", "search-api", "config", "scfg-22", 116,
               "Update runtime configuration (all instances)",
               ("ranking.model", "small", "large"), ("log.format", "text", "json"))])  # fmt: skip

    def revision(minute: int) -> str:
        return str(b.random.choice(["cat-5.8.3", "cat-5.9.0"])) if minute > 113 else "cat-5.8.3"

    b.series("catalog-api", lambda m: {
        "request_rate": 205, "error_rate": 0.2 + 7 * ramp(m, 121),
        "latency_p95": 140 + 2300 * ramp(m, 120), "cpu_utilization": 42})  # fmt: skip
    b.series("search-api", lambda m: {
        "request_rate": 82, "error_rate": 0.1 + 1 * ramp(m, 121),
        "latency_p95": 62 + 2350 * ramp(m, 120), "cpu_utilization": 26 + 69 * ramp(m, 120)})  # fmt: skip
    b.noise("catalog-api", revision)
    b.noise("search-api", lambda m: "scfg-22" if m > 120 else "scfg-21")
    errors(b, "catalog-api", 122, 5, "UPSTREAM_TIMEOUT", revision,
           lambda: "no response from search-api timeout_ms=2500 status=504")  # fmt: skip
    b.write()


def release_holds_connections() -> None:
    s = day(10, 21, 12)
    b = builder("SIM-B95A", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Checkout fails for some customers.", [
        change(s, "540", "checkout-api", "deploy", "chk-9.2.0", 116,
               "Deploy checkout-api 9.2.0 to half of the instances",
               ("image.tag", "9.1.4", "9.2.0"), ("order_history.lookup", "off", "on"))])  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 121, "error_rate": 0.3 + 12 * ramp(m, 121),
        "latency_p95": 183 + 1900 * ramp(m, 121), "cpu_utilization": 38,
        "db_pool_in_use": 30 + 14 * ramp(m, 120), "db_pool_wait_p95": 3 + 1700 * ramp(m, 121)})  # fmt: skip
    b.series("payments-api", steady(61, 97, 31))
    b.noise("checkout-api",
            lambda m: b.random.choice(["chk-9.1.4", "chk-9.2.0"]) if m > 120 else "chk-9.1.4")  # fmt: skip
    b.noise("payments-api", lambda _: "pcfg-41")
    for minute in range(121, 180):
        ms = b.random.randint(2400, 3900)
        b.log("checkout-api", minute, "WARN", "SLOW_QUERY", "chk-9.2.0",
              f"database query took duration_ms={ms} name=order_history")  # fmt: skip
    errors(b, "checkout-api", 122, 6, "DB_POOL_TIMEOUT", lambda _: "chk-9.2.0",
           lambda: "could not get a database connection "
           f"waited_ms={b.random.randint(2000, 2100)} status=500")  # fmt: skip
    b.write()


def name_not_resolved() -> None:
    s = day(11, 4, 18)
    b = builder("SIM-07E8", s, {"payments-api": []}, "Paying by card does not work.", [
        change(s, "551", "payments-api", "deploy", "pay-3.1.0", 71, "Deploy payments-api 3.1.0",
               ("image.tag", "3.0.8", "3.1.0"))])  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 59, "error_rate": 0.4 + 55 * ramp(m, 119, 2),
        "latency_p95": 880 + 4100 * ramp(m, 119, 2), "cpu_utilization": 30})  # fmt: skip
    b.noise("payments-api", lambda m: "pay-3.1.0" if m > 75 else "pay-3.0.8")
    errors(b, "payments-api", 120, 9, "CONNECT_FAILED", lambda _: "pay-3.1.0",
           lambda: "card provider not reached: temporary failure in name resolution "
           "resolver=10.0.0.2 waited_ms=5000")  # fmt: skip
    b.write()


def one_heavy_client() -> None:
    s = day(11, 12, 9)
    b = builder("SIM-F2A3", s, {"search-api": []}, "Search is slow and shows errors.", [
        change(s, "560", "search-api", "deploy", "sea-2.6.0", 95, "Deploy search-api 2.6.0",
               ("image.tag", "2.5.9", "2.6.0"), ("ui.placeholder", "Find", "Search"))])  # fmt: skip
    b.series("search-api", lambda m: {
        "request_rate": 135 + 520 * ramp(m, 118, 4), "error_rate": 0.2 + 11 * ramp(m, 122),
        "latency_p95": 78 + 1500 * ramp(m, 121), "cpu_utilization": 40 + 57 * ramp(m, 118, 4)})  # fmt: skip
    b.noise("search-api", lambda m: "sea-2.6.0" if m > 99 else "sea-2.5.9")
    for minute in range(118, 180, 2):
        share = b.random.randint(74, 81)
        b.log("search-api", minute, "WARN", "CLIENT_SHARE_HIGH", "sea-2.6.0",
              f"client partner-17 sent share_percent={share} of all requests")  # fmt: skip
    errors(b, "search-api", 123, 6, "REQUEST_QUEUE_FULL", lambda _: "sea-2.6.0",
           lambda: f"request rejected queue_depth={b.random.randint(400, 420)} status=503")  # fmt: skip
    b.write()


def provider_down() -> None:
    s = day(11, 20, 13)
    b = builder("SIM-5C1D", s, {"payments-api": []}, "Most card payments fail.", [
        change(s, "571", "payments-api", "config", "pcfg-45", 104,
               "Update runtime configuration (all instances)",
               ("log.sampling", "0.1", "0.3"))])  # fmt: skip
    b.series("payments-api", lambda m: {
        "request_rate": 58, "error_rate": 3 + 68 * ramp(m, 119, 3),
        "latency_p95": 890 + 300 * ramp(m, 119, 3), "cpu_utilization": 29})  # fmt: skip
    b.noise("payments-api", lambda m: "pcfg-45" if m > 108 else "pcfg-44")
    for minute in range(180):
        if b.random.random() < 0.5:
            b.log("payments-api", minute, "ERROR", "PROVIDER_DECLINED",
                  "pcfg-45" if minute > 108 else "pcfg-44",
                  "the bank of the customer declined the card")  # fmt: skip
    errors(b, "payments-api", 120, 9, "PROVIDER_UNAVAILABLE", lambda _: "pcfg-45",
           lambda: "card provider answered status=503 body=service unavailable")  # fmt: skip
    b.write()


def missing(s: datetime, service: str, *metrics: str) -> list[dict[str, str]]:
    return [
        {"service": service, "source": source, "start": generate.stamp(s + timedelta(minutes=112)),
         "end": generate.stamp(s + timedelta(minutes=158)), "reason": "monitoring agent restarted"}
        for source in ("logs", *(f"metric:{name}" for name in metrics))
    ]  # fmt: skip


def not_recorded_at_the_start() -> None:
    s = day(12, 1, 10)
    names = ("request_rate", "error_rate", "latency_p95", "cpu_utilization")
    b = builder("SIM-98F0", s, {"reports-api": []}, "Reports were not available for a while.", [
        change(s, "580", "reports-api", "config", "rcfg-6", 101,
               "Update runtime configuration (all instances)",
               ("report.page_size", "50", "80"))], missing(s, "reports-api", *names))  # fmt: skip
    b.series("reports-api", lambda m: {
        "request_rate": 30, "error_rate": 0.2 + 7 * ramp(m, 121), "latency_p95": 245,
        "cpu_utilization": 35}, range(112, 158), names)  # fmt: skip
    b.noise("reports-api", lambda m: "rcfg-6" if m > 105 else "rcfg-5", range(112, 158))
    errors(b, "reports-api", 158, 3, "INTERNAL_ERROR", lambda _: "rcfg-6",
           lambda: "unexpected error status=500")  # fmt: skip
    b.write()


def two_slow_dependencies() -> None:
    s = day(12, 9, 14)
    b = builder("SIM-CA67", s,
                {"orders-api": ["inventory-api", "pricing-api"], "inventory-api": [],
                 "pricing-api": []}, "Placing an order takes very long.", [
        change(s, "588", "orders-api", "config", "ocfg-19", 7, "Change log sampling",
               ("log.sampling", "0.1", "0.2"))])  # fmt: skip
    b.series("orders-api", lambda m: {
        "request_rate": 45, "error_rate": 0.3 + 5 * ramp(m, 121),
        "latency_p95": 208 + 1700 * ramp(m, 121), "cpu_utilization": 33})  # fmt: skip
    for name, latency in (("inventory-api", 110), ("pricing-api", 90)):
        b.series(name, lambda m, latency=latency: {
            "request_rate": 45, "error_rate": 0.2, "latency_p95": latency + 900 * ramp(m, 120),
            "cpu_utilization": 40})  # fmt: skip
    b.noise("orders-api", lambda m: "ocfg-19" if m > 11 else "ocfg-18")
    b.noise("inventory-api", lambda _: "inv-7.6.0")
    b.noise("pricing-api", lambda _: "pri-2.0.3")
    errors(b, "orders-api", 122, 3, "ORDER_TIMEOUT", lambda _: "ocfg-19",
           lambda: "order was not finished in time limit_ms=2000 status=504")  # fmt: skip
    b.write()


def repeated_calls() -> None:
    s = day(12, 15, 9)
    b = builder("SIM-4B71", s, {"orders-api": ["inventory-api"], "inventory-api": []},
                "Orders fail again and again.", [
        change(s, "602", "orders-api", "config", "ocfg-23", 116,
               "Update runtime configuration (all instances)",
               ("inventory.max_attempts", "1", "8"), ("ui.locale_default", "en", "en-GB"))])  # fmt: skip
    b.series("orders-api", lambda m: {
        "request_rate": 47, "error_rate": 0.3 + 12 * ramp(m, 122),
        "latency_p95": 206 + 2900 * ramp(m, 121), "cpu_utilization": 33})  # fmt: skip
    b.series("inventory-api", lambda m: {
        "request_rate": 46 + 265 * ramp(m, 121), "error_rate": 0.2 + 34 * ramp(m, 122),
        "latency_p95": 112 + 1700 * ramp(m, 121), "cpu_utilization": 47 + 51 * ramp(m, 121)})  # fmt: skip
    b.noise("orders-api", lambda m: "ocfg-23" if m > 120 else "ocfg-22")
    b.noise("inventory-api", lambda _: "inv-7.8.0")
    errors(b, "orders-api", 122, 5, "UPSTREAM_ERROR", lambda _: "ocfg-23",
           lambda: "inventory-api did not answer attempts=8 status=502")  # fmt: skip
    errors(b, "inventory-api", 123, 7, "REQUEST_QUEUE_FULL", lambda _: "inv-7.8.0",
           lambda: f"request rejected queue_depth={b.random.randint(256, 270)} status=503")  # fmt: skip
    b.write()


def slow_release() -> None:
    s = day(12, 16, 13)
    b = builder("SIM-A96D", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Checkout is slow for about half of the customers.", [
        change(s, "611", "checkout-api", "deploy", "chk-9.6.0", 116,
               "Deploy checkout-api 9.6.0 to half of the instances",
               ("image.tag", "9.5.2", "9.6.0"))])  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 119, "error_rate": 0.3 + 6 * ramp(m, 121),
        "latency_p95": 186 + 2700 * ramp(m, 120), "cpu_utilization": 38 + 24 * ramp(m, 120),
        "db_pool_in_use": 30, "db_pool_wait_p95": 3})  # fmt: skip
    b.series("payments-api", steady(60, 96, 30))
    b.noise("checkout-api",
            lambda m: b.random.choice(["chk-9.5.2", "chk-9.6.0"]) if m > 120 else "chk-9.5.2")  # fmt: skip
    b.noise("payments-api", lambda _: "pcfg-47")
    errors(b, "checkout-api", 121, 5, "REQUEST_TIMEOUT", lambda _: "chk-9.6.0",
           lambda: "request was not finished in time limit_ms=3000 status=504")  # fmt: skip
    b.write()


def maintenance_further_down() -> None:
    s = day(12, 17, 1)
    b = builder("SIM-0DE8", s,
                {"catalog-api": ["search-api"], "search-api": ["index-store"], "index-store": []},
                "Product lists are slow.", [
        change(s, "618", "catalog-api", "config", "ccfg-30", 98, "Change a banner text",
               ("ui.banner", "Winter", "Holidays"))])  # fmt: skip
    b.series("catalog-api", lambda m: {
        "request_rate": 160, "error_rate": 0.2 + 5 * ramp(m, 122),
        "latency_p95": 138 + 2200 * ramp(m, 121), "cpu_utilization": 40})  # fmt: skip
    b.series("search-api", lambda m: {
        "request_rate": 70, "error_rate": 0.1 + 3 * ramp(m, 122),
        "latency_p95": 64 + 2150 * ramp(m, 120), "cpu_utilization": 26})  # fmt: skip
    b.series("index-store", lambda m: {
        "request_rate": 140, "error_rate": 0.1, "latency_p95": 12 + 1900 * ramp(m, 119),
        "cpu_utilization": 30 + 66 * ramp(m, 119)})  # fmt: skip
    b.noise("catalog-api", lambda m: "ccfg-30" if m > 102 else "ccfg-29")
    b.noise("search-api", lambda _: "sea-2.8.0")
    b.noise("index-store", lambda _: "idx-1.4.2")
    for minute in range(119, 180, 3):
        b.log("index-store", minute, "INFO", "COMPACTION_RUNNING", "idx-1.4.2",
              f"merging segments done_percent={round((minute - 118) * 1.4)}")  # fmt: skip
    errors(b, "search-api", 122, 3, "UPSTREAM_TIMEOUT", lambda _: "sea-2.8.0",
           lambda: "no response from index-store timeout_ms=2000 status=504")  # fmt: skip
    errors(b, "catalog-api", 123, 4, "UPSTREAM_TIMEOUT", lambda _: "ccfg-30",
           lambda: "no response from search-api timeout_ms=2500 status=504")  # fmt: skip
    b.write()


def website_refused() -> None:
    s = day(12, 18, 15)
    b = builder("SIM-E3C7", s, {"profile-api": []}, "Nobody can open their profile on the website.", [
        change(s, "625", "profile-api", "config", "prcfg-21", 116,
               "Update runtime configuration (all instances)",
               ("allowed.origins", "www.shop.test,app.shop.test", "app.shop.test"),
               ("log.format", "text", "json"))])  # fmt: skip
    b.series("profile-api", lambda m: {
        "request_rate": 86, "error_rate": 0.2 + 71 * ramp(m, 119, 2),
        "latency_p95": 119 - 90 * ramp(m, 119, 2), "cpu_utilization": 36 - 21 * ramp(m, 119, 2)})  # fmt: skip
    b.noise("profile-api", lambda m: "prcfg-21" if m > 120 else "prcfg-20")
    errors(b, "profile-api", 120, 9, "REQUEST_REFUSED", lambda _: "prcfg-21",
           lambda: "caller www.shop.test is not on the list status=403")  # fmt: skip
    b.write()


def database_locked() -> None:
    s = day(12, 19, 4)
    b = builder("SIM-52BF", s, {"orders-api": ["inventory-api"], "inventory-api": []},
                "Changing an order hangs.", [
        change(s, "633", "orders-api", "deploy", "ord-3.9.0", 82, "Deploy orders-api 3.9.0",
               ("image.tag", "3.8.1", "3.9.0"), ("ui.help_link", "/help", "/support"))])  # fmt: skip
    b.series("orders-api", lambda m: {
        "request_rate": 45, "error_rate": 0.3 + 10 * ramp(m, 121),
        "latency_p95": 207 + 4600 * ramp(m, 120), "cpu_utilization": 33 - 8 * ramp(m, 120),
        "db_pool_in_use": 9 + 38 * ramp(m, 120), "db_pool_wait_p95": 2 + 2400 * ramp(m, 121)})  # fmt: skip
    b.series("inventory-api", steady(44, 111, 46))
    b.noise("orders-api", lambda m: "ord-3.9.0" if m > 86 else "ord-3.8.1")
    b.noise("inventory-api", lambda _: "inv-7.8.2")
    for minute in range(119, 180, 2):
        waited = (minute - 118) * 60
        b.log("orders-api", minute, "WARN", "LOCK_WAIT", "ord-3.9.0",
              f"update of table orders waits for session=finance-report held_seconds={waited}")  # fmt: skip
    errors(b, "orders-api", 122, 4, "DB_POOL_TIMEOUT", lambda _: "ord-3.9.0",
           lambda: "could not get a database connection waited_ms=2500 status=500")  # fmt: skip
    b.write()


def wrong_address() -> None:
    s = day(12, 21, 10)
    b = builder("SIM-C90A", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Some customers cannot see the total price.", [
        change(s, "639", "payments-api", "deploy", "pay-3.4.0", 113,
               "Deploy payments-api 3.4.0 to all instances", ("image.tag", "3.3.9", "3.4.0")),
        change(s, "640", "checkout-api", "config", "cfg-81", 116,
               "Update runtime configuration (half of the instances)",
               ("tax.service_url", "http://tax.test/v2", "http://tax.test/v3"),
               ("log.sampling", "0.1", "0.2"))])  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 117, "error_rate": 0.3 + 21 * ramp(m, 120), "latency_p95": 188,
        "cpu_utilization": 37, "db_pool_in_use": 30, "db_pool_wait_p95": 3})  # fmt: skip
    b.series("payments-api", steady(59, 95, 30))
    b.noise("checkout-api",
            lambda m: b.random.choice(["cfg-80", "cfg-81"]) if m > 120 else "cfg-80")  # fmt: skip
    b.noise("payments-api", lambda m: "pay-3.4.0" if m > 117 else "pay-3.3.9")
    errors(b, "checkout-api", 121, 7, "PRICE_FAILED", lambda _: "cfg-81",
           lambda: "could not calculate the total: lookup answered status=404")  # fmt: skip
    b.write()


def dependency_not_recorded() -> None:
    s = day(12, 22, 18)
    names = ("request_rate", "error_rate", "latency_p95", "cpu_utilization")
    b = builder("SIM-7E25", s, {"checkout-api": ["payments-api"], "payments-api": []},
                "Paying takes long and sometimes fails.", [
        change(s, "648", "checkout-api", "config", "cfg-84", 128, "Change log sampling",
               ("log.sampling", "0.2", "0.5"))],
        missing(s, "payments-api", *names))  # fmt: skip
    b.series("checkout-api", lambda m: {
        "request_rate": 121, "error_rate": 0.3 + 8 * ramp(m, 121),
        "latency_p95": 187 + 1900 * ramp(m, 120), "cpu_utilization": 37, "db_pool_in_use": 31,
        "db_pool_wait_p95": 3})  # fmt: skip
    b.series("payments-api", steady(60, 97, 30), range(112, 158), names)
    b.noise("checkout-api", lambda m: "cfg-84" if m > 132 else "cfg-83")
    b.noise("payments-api", lambda _: "pay-3.4.1", range(112, 158))
    errors(b, "checkout-api", 121, 4, "UPSTREAM_TIMEOUT", lambda m: "cfg-84" if m > 132 else "cfg-83",
           lambda: "no response from payments-api timeout_ms=2000 status=504")  # fmt: skip
    b.write()


def both_revisions_fail() -> None:
    s = day(12, 23, 12)
    b = builder("SIM-B04F", s, {"search-api": ["catalog-api"], "catalog-api": []},
                "Searching sometimes shows an error.", [
        change(s, "655", "search-api", "deploy", "sea-2.9.0", 112,
               "Deploy search-api 2.9.0 to half of the instances",
               ("image.tag", "2.8.0", "2.9.0"), ("ui.placeholder", "Search", "Search here"))])  # fmt: skip

    def revision(minute: int) -> str:
        return str(b.random.choice(["sea-2.8.0", "sea-2.9.0"])) if minute > 116 else "sea-2.8.0"

    b.series("search-api", lambda m: {
        "request_rate": 138, "error_rate": 0.2 + 6 * ramp(m, 121), "latency_p95": 77,
        "cpu_utilization": 41})  # fmt: skip
    b.series("catalog-api", steady(208, 131, 43))
    b.noise("search-api", revision)
    b.noise("catalog-api", lambda _: "ccfg-31")
    errors(b, "search-api", 121, 5, "INTERNAL_ERROR", revision,
           lambda: "unexpected error status=500")  # fmt: skip
    b.write()


if __name__ == "__main__":
    generate.OUTPUT = SNAPSHOTS
    for make in (shorter_timeout, broken_release, slow_dependency_after_change,
                 overloaded_dependency, pool_used_up_by_traffic, scheduled_job,
                 expired_certificate, two_changes_at_once, nothing_explains_it,
                 cache_switched_off, full_disk, provider_quota, slow_ranking_in_dependency,
                 release_holds_connections, name_not_resolved, one_heavy_client, provider_down,
                 not_recorded_at_the_start, two_slow_dependencies, repeated_calls, slow_release,
                 maintenance_further_down, website_refused, database_locked, wrong_address,
                 dependency_not_recorded, both_revisions_fail):  # fmt: skip
        make()
