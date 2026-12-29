"""One JSON object per log line. It carries IDs and codes, never incident text or secrets."""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

request_context: ContextVar[str | None] = ContextVar("request_id", default=None)
run_context: ContextVar[str | None] = ContextVar("run_id", default=None)


class JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if request := request_context.get():
            line["request_id"] = request
        if run := run_context.get():
            line["run_id"] = run
        line.update(getattr(record, "fields", {}))
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line)


def configure(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLines())
    logging.basicConfig(level=level, handlers=[handler], force=True)
