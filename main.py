import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from collector.n8n_webhook import N8nProcessingServer
from collector.runner import load_config
from collector.scheduler import JobCollectionScheduler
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
    ats_config_path = Path(
        os.getenv(
            "ATS_COMPANIES_CONFIG",
            search_config.get(
                "ats_companies_config", "config/ats_companies.json"
            ),
        )
    )
    if not ats_config_path.exists():
        example_ats_config_path = Path("config/ats_companies.example.json")
        initial_ats_config = load_json(example_ats_config_path)
        ats_config_path.parent.mkdir(parents=True, exist_ok=True)
        with ats_config_path.open("w", encoding="utf-8") as config_file:
            json.dump(initial_ats_config, config_file, ensure_ascii=False, indent=2)
            config_file.write("\n")
    search_config["ats"] = load_json(ats_config_path)
    database = JobDatabase(os.getenv("DATABASE_PATH", "jobs.db"))
    server = N8nProcessingServer(
        host=os.getenv("N8N_INGEST_HOST", "127.0.0.1"),
        port=int(os.getenv("N8N_INGEST_PORT", "8765")),
        token=os.getenv("N8N_INGEST_TOKEN", ""),
        database=database,
        resume=resume,
        output_dir=os.getenv("OUTPUT_DIR", "output"),
        minimum_score=int(os.getenv("MIN_MATCH_SCORE", "70")),
        allow_internships=bool(
            search_config.get("eligibility", {}).get("allow_internships", False)
        ),
    )
    scheduler: JobCollectionScheduler | None = None
    webhook_url = os.getenv("N8N_JOB_WEBHOOK_URL", "").strip()
    if webhook_url:
        schedule_config = search_config.get("scheduler", {})
        scheduler = JobCollectionScheduler(
            config=search_config,
            database=database,
            webhook_url=webhook_url,
            token=os.getenv("N8N_INGEST_TOKEN", ""),
            minimum_score=int(os.getenv("MIN_MATCH_SCORE", "70")),
            frequent_interval_minutes=int(
                schedule_config.get("frequent_interval_minutes", 20)
            ),
            jobspy_interval_minutes=int(
                schedule_config.get("jobspy_interval_minutes", 120)
            ),
            ats_config_path=ats_config_path,
            ats_validation_interval_hours=int(
                schedule_config.get("ats_validation_interval_hours", 24)
            ),
        )
    else:
        logger.warning(
            "job_collection_scheduler_not_started",
            extra={"missing_configuration": "N8N_JOB_WEBHOOK_URL"},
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
