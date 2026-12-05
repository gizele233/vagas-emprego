from __future__ import annotations

import asyncio
import logging
import random
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from collector.base import as_job, is_within_recent_hours
from models import JobPosting

logger = logging.getLogger(__name__)
_cooldown_lock = threading.Lock()
_linkedin_cooldown_until: datetime | None = None


def _value(record: dict[str, Any], key: str) -> str:
    value = record.get(key)
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value).strip()


def _is_linkedin_block(error: Exception) -> bool:
    message = str(error).casefold()
    return any(
        marker in message
        for marker in ("429", "403", "rate limit", "blocked", "captcha", "challenge")
    )


def _cooldown_active(now: datetime) -> bool:
    with _cooldown_lock:
        return _linkedin_cooldown_until is not None and _linkedin_cooldown_until > now


def _start_linkedin_cooldown(hours: int) -> None:
    global _linkedin_cooldown_until
    with _cooldown_lock:
        _linkedin_cooldown_until = datetime.now(timezone.utc) + timedelta(hours=hours)


def _jobs_from_frame(frame: Any, source: str) -> list[JobPosting]:
    if frame is None or getattr(frame, "empty", False):
        return []
    records = frame.to_dict(orient="records")
    jobs = []
    for record in records:
        title = _value(record, "title")
        company = _value(record, "company") or "Empresa não informada"
        url = _value(record, "job_url") or _value(record, "url")
        if not title or not url:
            continue
        location = _value(record, "location")
        remote_value = record.get("is_remote")
        remote = str(remote_value).casefold() in {"true", "1", "yes"} or any(
            term in location.casefold() for term in ("remote", "remoto")
        )
        job = as_job(
            source,
            company,
            title,
            url,
            _value(record, "description"),
            location,
            _value(record, "job_type"),
            _value(record, "date_posted") or None,
        )
        if job:
            jobs.append(job.model_copy(update={"work_model": "Remoto" if remote else "Não informado"}))
    return jobs


def _scrape(
    site: str,
    term: str,
    location: str,
    country_indeed: str,
    hours_old: int,
    results_wanted: int,
    linkedin_fetch_description: bool,
) -> list[JobPosting]:
    from jobspy import scrape_jobs

    frame = scrape_jobs(
        site_name=[site],
        search_term=term,
        location=location,
        country_indeed=country_indeed,
        hours_old=hours_old,
        results_wanted=results_wanted,
        linkedin_fetch_description=linkedin_fetch_description,
    )
    source = "LinkedIn" if site == "linkedin" else "Indeed"
    return _jobs_from_frame(frame, source)


async def collect_jobspy(config: dict[str, Any]) -> list[JobPosting]:
    try:
        import jobspy  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("JobSpy is enabled but python-jobspy is not installed.") from exc

    terms = [str(term).strip() for term in config.get("terms", []) if str(term).strip()]
    if not terms:
        return []

    location = str(config.get("location", "Brazil"))
    country_indeed = str(config.get("country_indeed", "Brazil"))
    hours_old = int(config.get("hours_old", 24))
    results_wanted = min(int(config.get("results_wanted", 15)), 15)
    linkedin_fetch_description = bool(config.get("linkedin_fetch_description", False))
    delay_min, delay_max = config.get("linkedin_delay_seconds", [15, 30])
    indeed_delay_min, indeed_delay_max = config.get("indeed_delay_seconds", [5, 12])
    cooldown_hours = int(config.get("linkedin_cooldown_hours", 6))
    jobs: list[JobPosting] = []

    for index, term in enumerate(terms):
        if index:
            await asyncio.sleep(
                random.uniform(float(indeed_delay_min), float(indeed_delay_max))
            )
        try:
            jobs.extend(
                await asyncio.to_thread(
                    _scrape,
                    "indeed",
                    term,
                    location,
                    country_indeed,
                    hours_old,
                    results_wanted,
                    False,
                )
            )
        except Exception:
            logger.exception("jobspy_source_failed", extra={"source": "Indeed", "term": term})

    if _cooldown_active(datetime.now(timezone.utc)):
        logger.warning("jobspy_linkedin_circuit_open")
        return [job for job in jobs if is_within_recent_hours(job.posted_at, hours_old)]

    for index, term in enumerate(terms):
        if _cooldown_active(datetime.now(timezone.utc)):
            logger.warning("jobspy_linkedin_circuit_open")
            break
        if index:
            await asyncio.sleep(random.uniform(float(delay_min), float(delay_max)))
        try:
            jobs.extend(
                await asyncio.to_thread(
                    _scrape,
                    "linkedin",
                    term,
                    location,
                    country_indeed,
                    hours_old,
                    results_wanted,
                    linkedin_fetch_description,
                )
            )
        except Exception as error:
            logger.exception("jobspy_source_failed", extra={"source": "LinkedIn", "term": term})
            if _is_linkedin_block(error):
                _start_linkedin_cooldown(cooldown_hours)
                logger.warning(
                    "jobspy_linkedin_circuit_opened",
                    extra={"cooldown_hours": cooldown_hours},
                )
                break

    unique_jobs = {job.id: job for job in jobs}
    return [
        job
        for job in unique_jobs.values()
        if is_within_recent_hours(job.posted_at, hours_old)
    ]