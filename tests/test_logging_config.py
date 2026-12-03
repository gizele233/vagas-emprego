import json
import logging

from logging_config import JsonFormatter


def test_json_formatter_includes_safe_fields_but_excludes_secrets():
    record = logging.LogRecord(
        name="collector.scheduler",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="serpapi_job_webhook_rejected",
        args=(),
        exc_info=None,
    )
    record.status_code = 401
    record.job_id = "job-123"
    record.api_key = "must-not-be-logged"

    entry = json.loads(JsonFormatter().format(record))

    assert entry["status_code"] == 401
    assert entry["job_id"] == "job-123"
    assert "api_key" not in entry
    assert "must-not-be-logged" not in json.dumps(entry)
