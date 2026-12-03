import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from collector.n8n_webhook import N8nProcessingServer
from collector.runner import load_config
from collector.scheduler import SerpApiJobScheduler
from logging_config import configure_logging
from storage.database import JobDatabase

logger = logging.getLogger(__name__)


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def main() -> None:
    load_dotenv()
    configure_logging()

    resume = load_json(os.getenv("BASE_RESUME_PATH", "base_resume.json"))
    search_config = load_config(
        os.getenv("JOB_SEARCH_CONFIG", "config/companies.json")
    )
    database = JobDatabase(os.getenv("DATABASE_PATH", "jobs.db"))
    server = N8nProcessingServer(
        host=os.getenv("N8N_INGEST_HOST", "127.0.0.1"),
        port=int(os.getenv("N8N_INGEST_PORT", "8765")),
        token=os.getenv("N8N_INGEST_TOKEN", ""),
        database=database,
        resume=resume,
        output_dir=os.getenv("OUTPUT_DIR", "output"),
        minimum_score=int(os.getenv("MIN_MATCH_SCORE", "70")),
    )
    scheduler: SerpApiJobScheduler | None = None
    webhook_url = os.getenv("N8N_JOB_WEBHOOK_URL", "").strip()
    serpapi_key = os.getenv("SERPAPI_API_KEY", "").strip()
    if webhook_url and serpapi_key:
        scheduler = SerpApiJobScheduler(
            config=search_config,
            database=database,
            webhook_url=webhook_url,
            token=os.getenv("N8N_INGEST_TOKEN", ""),
            minimum_score=int(os.getenv("MIN_MATCH_SCORE", "70")),
        )
    else:
        missing = []
        if not webhook_url:
            missing.append("N8N_JOB_WEBHOOK_URL")
        if not serpapi_key:
            missing.append("SERPAPI_API_KEY")
        logger.warning(
            "serpapi_job_scheduler_not_started",
            extra={"missing_configuration": ", ".join(missing)},
        )

    server.start()
    if scheduler:
        scheduler.start()
    logger.info("waiting_for_n8n_jobs")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        logger.info("stopping_n8n_processing_api")
    finally:
        if scheduler:
            scheduler.stop()
        server.stop()


if __name__ == "__main__":
    main()
