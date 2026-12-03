import asyncio
import json
import re
from typing import Any

import httpx

from collector.base import (
    KEYWORDS,
    as_job,
    matches_keywords,
    retry_request,
    text_value,
    work_model,
)
from models import JobPosting

TIMEOUT = httpx.Timeout(20.0)
HEADERS = {"User-Agent": "job-monitor-mvp/1.0"}
NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>'
)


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
        for config in configs:
            subdomain = config.get("subdomain", "")
            board_id = config.get("job_board_id", "")
            if not subdomain or not board_id:
                continue
            if not re.fullmatch(r"[a-z0-9-]+", subdomain):
                raise ValueError(
                    "Gupy subdomain must contain only lowercase letters, digits and hyphens."
                )

            response = await retry_request(client, f"https://{subdomain}.gupy.io/")
            page_data = _gupy_page_data(response.text)
            career_page = page_data.get("careerPage", {})
            if str(career_page.get("id")) != str(board_id):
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


async def collect_greenhouse(configs: list[dict[str, str]]) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for config in configs:
            board = config.get("board_token", "")
            if not board:
                continue
            url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
            response = await retry_request(client, url, params={"content": "true"})
            for item in response.json().get("jobs", []):
                job = as_job(
                    "Greenhouse",
                    config.get("company", board),
                    item.get("title", ""),
                    item.get("absolute_url", ""),
                    text_value(item.get("content")),
                    text_value(item.get("location")),
                    posted_at=item.get("updated_at"),
                )
                if job:
                    jobs.append(job)
    return jobs


async def collect_lever(configs: list[dict[str, str]]) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for config in configs:
            site = config.get("site", "")
            if not site:
                continue
            url = f"https://api.lever.co/v0/postings/{site}"
            response = await retry_request(client, url, params={"mode": "json"})
            for item in response.json():
                categories = item.get("categories", {})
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
                    item.get("createdAt"),
                )
                if job:
                    jobs.append(job)
    return jobs


async def collect_ashby(configs: list[dict[str, str]]) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for config in configs:
            board = config.get("board", "")
            if not board:
                continue
            url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            response = await retry_request(client, url, params={"includeCompensation": "false"})
            for item in response.json().get("jobs", []):
                job = as_job(
                    "Ashby",
                    config.get("company", board),
                    item.get("title", ""),
                    item.get("jobUrl") or item.get("applyUrl", ""),
                    text_value(item.get("description")),
                    text_value(item.get("location")),
                    text_value(item.get("employmentType")),
                    item.get("publishedAt"),
                )
                if job:
                    jobs.append(job)
    return jobs
