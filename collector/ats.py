import asyncio
import json
import logging
import random
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from collector.base import (
    KEYWORDS,
    as_job,
    is_within_recent_hours,
    matches_keywords,
    retry_request,
    text_value,
    work_model,
)
from models import JobPosting

TIMEOUT = httpx.Timeout(20.0)
HEADERS = {"User-Agent": "job-monitor-mvp/1.0"}
logger = logging.getLogger(__name__)
NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>'
)


def _published_at(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        timestamp = value / 1000 if value > 10_000_000_000 else value
        try:
            parsed = datetime.fromtimestamp(timestamp, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        return str(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


async def _ats_get(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    for attempt in range(3):
        if attempt:
            await asyncio.sleep(min(2**attempt, 30))
        response = await client.get(url, params=params)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < 2:
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    try:
                        await asyncio.sleep(min(float(retry_after), 60))
                    except ValueError:
                        pass
                continue
        response.raise_for_status()
        return response
    raise RuntimeError(f"ATS endpoint remained unavailable: {url}")


async def _request_pause() -> None:
    await asyncio.sleep(random.uniform(1, 2))


def _normalize_company_config(
    entry: dict[str, str] | str, slug_field: str
) -> dict[str, str]:
    if isinstance(entry, str):
        slug = entry.strip()
        return {slug_field: slug, "company": slug} if slug else {}
    return entry if isinstance(entry, dict) else {}


def _gupy_page_data(html: str) -> dict[str, Any]:
    match = NEXT_DATA.search(html)
    if not match:
        raise ValueError("Gupy career page did not include its public job data.")
    data = json.loads(match.group(1))
    page_data = data.get("props", {}).get("pageProps", {})
    if not isinstance(page_data, dict):
        raise ValueError("Gupy career page returned an unexpected data shape.")
    return page_data


async def _gupy_job_detail(
    client: httpx.AsyncClient,
    listing: dict[str, Any],
    company: str,
    subdomain: str,
) -> JobPosting | None:
    job_id = listing.get("id")
    if not job_id:
        return None
    response = await retry_request(
        client, f"https://{subdomain}.gupy.io/jobs/{job_id}"
    )
    page_data = _gupy_page_data(response.text)
    details = page_data.get("job")
    if not isinstance(details, dict):
        raise ValueError("Gupy job page did not include job details.")

    location = ", ".join(
        str(details[key])
        for key in ("addressCity", "addressState", "addressCountry")
        if details.get(key)
    )
    description = " ".join(
        text_value(details.get(key))
        for key in (
            "description",
            "responsibilities",
            "prerequisites",
            "relevantExperiences",
            "skills",
        )
        if details.get(key)
    )
    workplace_type = str(details.get("workplaceType", "")).casefold()
    model = {
        "remote": "Remoto",
        "hybrid": "Híbrido",
        "on-site": "Presencial",
    }.get(workplace_type, work_model(location, description))
    job = as_job(
        "Gupy",
        company,
        details.get("name") or listing.get("title", ""),
        f"https://{subdomain}.gupy.io/jobs/{job_id}",
        description,
        location,
        text_value(details.get("jobType") or listing.get("type")),
        details.get("publishedAt"),
    )
    return job.model_copy(update={"work_model": model}) if job else None


async def collect_gupy(
    configs: list[dict[str, str]], keywords: list[str] | None = None
) -> list[JobPosting]:
    search_terms = keywords or KEYWORDS
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(
        timeout=TIMEOUT, headers=HEADERS, follow_redirects=True
    ) as client:
        for entry in configs:
            config = _normalize_company_config(entry, "subdomain")
            subdomain = config.get("subdomain", "")
            board_id = config.get("job_board_id", "")
            if not subdomain:
                continue
            if not re.fullmatch(r"[a-z0-9-]+", subdomain):
                raise ValueError(
                    "Gupy subdomain must contain only lowercase letters, digits and hyphens."
                )

            response = await retry_request(client, f"https://{subdomain}.gupy.io/")
            page_data = _gupy_page_data(response.text)
            career_page = page_data.get("careerPage", {})
            discovered_board_id = str(career_page.get("id", ""))
            if not discovered_board_id:
                raise ValueError(
                    f"Gupy career page did not include a board ID for {subdomain}."
                )
            if board_id and discovered_board_id != str(board_id):
                raise ValueError(
                    f"Gupy board ID mismatch for configured subdomain {subdomain}."
                )
            listings = page_data.get("jobs", [])
            if not isinstance(listings, list):
                raise ValueError("Gupy career page returned an invalid jobs list.")
            candidates = [
                item
                for item in listings
                if isinstance(item, dict)
                and matches_keywords(str(item.get("title", "")), search_terms)
            ]
            semaphore = asyncio.Semaphore(5)

            async def fetch_detail(item: dict[str, Any]) -> JobPosting | None:
                async with semaphore:
                    return await _gupy_job_detail(
                        client,
                        item,
                        config.get("company", subdomain),
                        subdomain,
                    )

            jobs.extend(
                job
                for job in await asyncio.gather(
                    *(fetch_detail(item) for item in candidates)
                )
                if job is not None
            )
    return jobs


async def collect_greenhouse(
    configs: list[dict[str, str]], max_age_hours: int = 24
) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for index, entry in enumerate(configs):
            config = _normalize_company_config(entry, "board_token")
            board = config.get("board_token", "")
            if not board:
                continue
            url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
            if index:
                await _request_pause()
            try:
                response = await _ats_get(client, url, params={"content": "true"})
                for item in response.json().get("jobs", []):
                    posted_at = _published_at(item.get("updated_at"))
                    if not is_within_recent_hours(posted_at, max_age_hours):
                        continue
                    job = as_job(
                        "Greenhouse",
                        config.get("company", board),
                        item.get("title", ""),
                        item.get("absolute_url", ""),
                        text_value(item.get("content")),
                        text_value(item.get("location")),
                        posted_at=posted_at,
                    )
                    if job:
                        jobs.append(job)
            except Exception:
                logger.exception("ats_company_collection_failed", extra={"platform": "Greenhouse", "board": board})
    return jobs


async def collect_lever(
    configs: list[dict[str, str]], max_age_hours: int = 24
) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for index, entry in enumerate(configs):
            config = _normalize_company_config(entry, "site")
            site = config.get("site", "")
            if not site:
                continue
            url = f"https://api.lever.co/v0/postings/{site}"
            if index:
                await _request_pause()
            try:
                response = await _ats_get(client, url, params={"mode": "json"})
                for item in response.json():
                    categories = item.get("categories", {})
                    posted_at = _published_at(item.get("createdAt"))
                    if not is_within_recent_hours(posted_at, max_age_hours):
                        continue
                    job = as_job(
                        "Lever",
                        config.get("company", site),
                        item.get("text", ""),
                        item.get("hostedUrl") or item.get("applyUrl", ""),
                        " ".join(
                            text_value(item.get(key))
                            for key in ("description", "lists", "additional")
                        ),
                        text_value(categories.get("location")),
                        text_value(categories.get("commitment")),
                        posted_at,
                    )
                    if job:
                        jobs.append(job)
            except Exception:
                logger.exception("ats_company_collection_failed", extra={"platform": "Lever", "site": site})
    return jobs


async def collect_ashby(
    configs: list[dict[str, str]], max_age_hours: int = 24
) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for index, entry in enumerate(configs):
            config = _normalize_company_config(entry, "board")
            board = config.get("board", "")
            if not board:
                continue
            url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            if index:
                await _request_pause()
            try:
                response = await _ats_get(
                    client, url, params={"includeCompensation": "false"}
                )
                for item in response.json().get("jobs", []):
                    posted_at = _published_at(item.get("publishedAt"))
                    if not is_within_recent_hours(posted_at, max_age_hours):
                        continue
                    job = as_job(
                        "Ashby",
                        config.get("company", board),
                        item.get("title", ""),
                        item.get("jobUrl") or item.get("applyUrl", ""),
                        text_value(item.get("description")),
                        text_value(item.get("location")),
                        text_value(item.get("employmentType")),
                        posted_at,
                    )
                    if job:
                        jobs.append(job)
            except Exception:
                logger.exception("ats_company_collection_failed", extra={"platform": "Ashby", "board": board})
    return jobs
