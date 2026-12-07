from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from collector.runner import collect_all_with_errors, filter_search_jobs
from models import JobPosting
from storage.database import JobDatabase

logger = logging.getLogger(__name__)
DEFAULT_FREQUENT_INTERVAL_MINUTES = 20
DEFAULT_JOBSPY_INTERVAL_MINUTES = 120


@dataclass(frozen=True)
class SearchDispatchResult:
    discovered: int
    candidates: int
    sent: int
    failed: int
    failed_sources: list[str]


def validate_webhook_url(webhook_url: str) -> str:
    parsed = urlsplit(webhook_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("N8N_JOB_WEBHOOK_URL must be an absolute HTTP(S) URL.")
    if parsed.username or parsed.password:
        raise ValueError("Do not put credentials in N8N_JOB_WEBHOOK_URL.")
    return webhook_url


def _pending_candidates(
    jobs: list[JobPosting], database: JobDatabase, minimum_score: int
) -> list[JobPosting]:
    candidates: list[JobPosting] = []
    for job in jobs:
        if (
            database.was_notified(job.id)
            or database.webhook_was_sent(job.id)
            or database.delivery_was_claimed(job.id)
            or database.has_duplicate_identity(job)
        ):
            continue
        match = database.get_match(job.id)
        if match is not None and match.score < minimum_score:
            continue
        candidates.append(job)
    return candidates


async def _post_job(
    client: httpx.AsyncClient,
    webhook_url: str,
    token: str,
    job: JobPosting,
) -> bool:
    headers = {"Authorization": f"Bearer {token}"}
    payload = job.model_dump(mode="json")
    for attempt in range(3):
        try:
            response = await client.post(
                webhook_url,
                headers=headers,
                json=payload,
            )
        except httpx.HTTPError:
            if attempt == 2:
                logger.exception(
                    "job_webhook_delivery_failed",
                    extra={"job_id": job.id},
                )
                return False
            await asyncio.sleep(2**attempt)
            continue

        if response.status_code == 429 or response.status_code >= 500:
            if attempt < 2:
                await asyncio.sleep(2**attempt)
                continue
        if not 200 <= response.status_code < 300:
            logger.error(
                "job_webhook_rejected",
                extra={"job_id": job.id, "status_code": response.status_code},
            )
            return False
        return True
    return False


async def dispatch_jobs(
    config: dict[str, Any],
    database: JobDatabase,
    webhook_url: str,
    token: str,
    minimum_score: int,
    source_group: str = "frequent",
    transport: httpx.AsyncBaseTransport | None = None,
) -> SearchDispatchResult:
    found_jobs, failed_sources = await collect_all_with_errors(config, source_group)
    candidates = _pending_candidates(
        filter_search_jobs(found_jobs, config), database, minimum_score
    )
    client_options: dict[str, Any] = {"timeout": httpx.Timeout(30.0)}
    if transport is not None:
        client_options["transport"] = transport

    sent = 0
    failed = 0
    async with httpx.AsyncClient(**client_options) as client:
        for job in candidates:
            saved = database.save_job(job)
            if not saved and not database.has_job(job.id):
                continue
            if await _post_job(client, webhook_url, token, job):
                sent += 1
                database.mark_webhook_sent(job.id)
            else:
                failed += 1

    return SearchDispatchResult(
        discovered=len(found_jobs),
        candidates=len(candidates),
        sent=sent,
        failed=failed,
        failed_sources=failed_sources,
    )


class JobCollectionScheduler:
    def __init__(
        self,
        config: dict[str, Any],
        database: JobDatabase,
        webhook_url: str,
        token: str,
        minimum_score: int,
        frequent_interval_minutes: int = DEFAULT_FREQUENT_INTERVAL_MINUTES,
        jobspy_interval_minutes: int = DEFAULT_JOBSPY_INTERVAL_MINUTES,
        ats_config_path: Path | str | None = None,
        ats_validation_interval_hours: int = 24,
    ) -> None:
        if not token or len(token) < 24:
            raise RuntimeError(
                "N8N_INGEST_TOKEN must contain at least 24 random characters."
            )
        self.config = config
        self.database = database
        self.webhook_url = validate_webhook_url(webhook_url)
        self.token = token
        self.minimum_score = minimum_score
        self.stop_event = threading.Event()
        if frequent_interval_minutes < 1 or jobspy_interval_minutes < 1:
            raise ValueError("Collector intervals must be positive minutes.")
        if ats_validation_interval_hours < 1:
            raise ValueError("ATS validation interval must be positive hours.")
        self.intervals = {
            "frequent": frequent_interval_minutes,
            "jobspy": jobspy_interval_minutes,
        }
        self.ats_config_path = Path(ats_config_path) if ats_config_path else None
        self.ats_validation_interval_hours = ats_validation_interval_hours
        self.threads = [
            threading.Thread(
                target=self._run_group,
                args=(group, interval),
                name=f"job-collector-{group}",
                daemon=True,
            )
            for group, interval in self.intervals.items()
        ]
        if self.ats_config_path is not None:
            self.threads.append(
                threading.Thread(
                    target=self._run_daily_ats_validation,
                    name="ats-slug-validation",
                    daemon=True,
                )
            )

    def _run_cycle(self, source_group: str) -> SearchDispatchResult:
        result = asyncio.run(
            dispatch_jobs(
                self.config,
                self.database,
                self.webhook_url,
                self.token,
                self.minimum_score,
                source_group,
            )
        )
        logger.info(
            "job_collection_cycle_completed",
            extra={
                "source_group": source_group,
                "discovered": result.discovered,
                "candidates": result.candidates,
                "sent": result.sent,
                "delivery_failures": result.failed,
                "failed_sources": json.dumps(result.failed_sources),
            },
        )
        return result

    def _run_group(self, source_group: str, interval_minutes: int) -> None:
        interval = interval_minutes * 60
        while not self.stop_event.is_set():
            try:
                self._run_cycle(source_group)
            except Exception:
                logger.exception(
                    "job_collection_cycle_failed",
                    extra={"source_group": source_group},
                )
            if self.stop_event.wait(interval):
                return

    def _validate_ats_slugs(self) -> None:
        if self.ats_config_path is None:
            return
        from scripts.validate_ats_slugs import validate_and_save_config

        filtered_config = validate_and_save_config(
            self.ats_config_path,
            progress=lambda message: logger.info(
                "ats_slug_validation_progress",
                extra={"validation_detail": message},
            ),
        )
        self.config["ats"] = filtered_config
        logger.info(
            "ats_slug_validation_completed",
            extra={
                "config_path": str(self.ats_config_path),
                "validated_platforms": [
                    platform
                    for platform in (
                        "gupy",
                        "greenhouse",
                        "lever",
                        "ashby",
                        "workable",
                        "smartrecruiters",
                    )
                    if filtered_config.get(platform)
                ],
            },
        )

    def _run_daily_ats_validation(self) -> None:
        interval = self.ats_validation_interval_hours * 60 * 60
        while not self.stop_event.is_set():
            try:
                self._validate_ats_slugs()
            except Exception:
                logger.exception("ats_slug_validation_failed")
            if self.stop_event.wait(interval):
                return

    def start(self) -> None:
        for thread in self.threads:
            thread.start()
        logger.info(
            "job_collection_scheduler_started",
            extra={
                "webhook_host": urlsplit(self.webhook_url).netloc,
                "webhook_path": urlsplit(self.webhook_url).path,
                "frequent_interval_minutes": self.intervals["frequent"],
                "jobspy_interval_minutes": self.intervals["jobspy"],
                "ats_validation_interval_hours": self.ats_validation_interval_hours,
            },
        )

    def stop(self) -> None:
        self.stop_event.set()
        for thread in self.threads:
            if thread.is_alive():
                thread.join(timeout=5)
