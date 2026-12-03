from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from collector.runner import collect_all_with_errors, filter_search_jobs
from models import JobPosting
from storage.database import JobDatabase

logger = logging.getLogger(__name__)
SEARCH_TIMEZONE = ZoneInfo("America/Sao_Paulo")
SEARCH_HOUR = 9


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
        if database.was_notified(job.id) or database.webhook_was_sent_recently(job.id):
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
                    "serpapi_job_webhook_delivery_failed",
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
                "serpapi_job_webhook_rejected",
                extra={"job_id": job.id, "status_code": response.status_code},
            )
            return False
        return True
    return False


async def dispatch_serpapi_jobs(
    config: dict[str, Any],
    database: JobDatabase,
    webhook_url: str,
    token: str,
    minimum_score: int,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SearchDispatchResult:
    found_jobs, failed_sources = await collect_all_with_errors(config)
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
            database.save_job(job)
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


def _next_daily_run(now: datetime) -> datetime:
    tomorrow = now.date() + timedelta(days=1)
    return datetime.combine(
        tomorrow, time(hour=SEARCH_HOUR), tzinfo=SEARCH_TIMEZONE
    )


class SerpApiJobScheduler:
    def __init__(
        self,
        config: dict[str, Any],
        database: JobDatabase,
        webhook_url: str,
        token: str,
        minimum_score: int,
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
        self.thread = threading.Thread(
            target=self._run,
            name="serpapi-job-scheduler",
            daemon=True,
        )

    def _run_cycle(self) -> SearchDispatchResult:
        result = asyncio.run(
            dispatch_serpapi_jobs(
                self.config,
                self.database,
                self.webhook_url,
                self.token,
                self.minimum_score,
            )
        )
        logger.info(
            "serpapi_search_cycle_completed",
            extra={
                "discovered": result.discovered,
                "candidates": result.candidates,
                "sent": result.sent,
                "delivery_failures": result.failed,
                "failed_sources": json.dumps(result.failed_sources),
            },
        )
        if not result.failed_sources and not result.failed:
            self.database.set_state(
                "serpapi_last_successful_run_date",
                datetime.now(SEARCH_TIMEZONE).date().isoformat(),
            )
        return result

    def _run(self) -> None:
        today = datetime.now(SEARCH_TIMEZONE).date()
        last_attempted_date = (
            today
            if self.database.get_state("serpapi_last_successful_run_date")
            == today.isoformat()
            else None
        )
        if last_attempted_date is None:
            try:
                last_result = self._run_cycle()
            except Exception:
                logger.exception("serpapi_search_cycle_failed")
                last_result = None
            last_attempted_date = datetime.now(SEARCH_TIMEZONE).date()
        else:
            last_result = None

        while not self.stop_event.is_set():
            now = datetime.now(SEARCH_TIMEZONE)
            already_ran_today = last_attempted_date == now.date()
            if (
                last_result is not None
                and last_result.failed
                and not last_result.failed_sources
            ):
                next_run = now + timedelta(minutes=5)
            else:
                next_run = datetime.combine(
                    now.date(), time(hour=SEARCH_HOUR), tzinfo=SEARCH_TIMEZONE
                )
                if already_ran_today or next_run <= now:
                    next_run = _next_daily_run(now)
            delay = max(0.0, (next_run - now).total_seconds())
            if self.stop_event.wait(delay):
                return
            try:
                last_result = self._run_cycle()
            except Exception:
                logger.exception("serpapi_search_cycle_failed")
                last_result = None
            last_attempted_date = datetime.now(SEARCH_TIMEZONE).date()

    def start(self) -> None:
        self.thread.start()
        logger.info(
            "serpapi_job_scheduler_started",
            extra={
                "webhook_host": urlsplit(self.webhook_url).netloc,
                "webhook_path": urlsplit(self.webhook_url).path,
                "timezone": str(SEARCH_TIMEZONE),
                "daily_run_hour": SEARCH_HOUR,
            },
        )

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)
