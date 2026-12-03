import json
import logging
import os
from datetime import datetime, timezone


SAFE_LOG_FIELDS = {
    "candidates",
    "daily_run_hour",
    "delivery_failures",
    "discovered",
    "failed_sources",
    "host",
    "job_id",
    "level",
    "logger",
    "message",
    "missing_configuration",
    "port",
    "query",
    "request",
    "sent",
    "source",
    "status_code",
    "timezone",
    "timestamp",
    "webhook_host",
    "webhook_path",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry.update(
            {
                key: value
                for key, value in record.__dict__.items()
                if key in SAFE_LOG_FIELDS and key not in entry
            }
        )
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    logging.getLogger("httpx").setLevel(logging.WARNING)
