from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

from collector.base import as_job, stable_job_id
from models import JobPosting

SERPAPI_URL = "https://serpapi.com/search.json"
TIMEOUT = httpx.Timeout(30.0)
logger = logging.getLogger(__name__)


def _job_from_result(item: Any) -> JobPosting | None:
    if not isinstance(item, dict):
        return None

    extensions = item.get("detected_extensions") or {}
    if not isinstance(extensions, dict):
        extensions = {}

    application_options = item.get("apply_options") or []
    application_url = next(
        (
            option.get("link")
            for option in application_options
            if isinstance(option, dict) and option.get("link")
        ),
        "",
    )
    url = application_url or item.get("share_link", "")
    title = item.get("title", "")
    company = item.get("company_name", "")
    if not title or not company or not url:
        return None

    location = item.get("location", "")
    description = item.get("description", "")
    work_from_home = str(extensions.get("work_from_home", "")).casefold() in {
        "true",
        "yes",
    }
    location_and_description = f"{location} {description}".casefold()
    listed_extensions = item.get("extensions", [])
    extension_text = (
        " ".join(str(value) for value in listed_extensions).casefold()
        if isinstance(listed_extensions, list)
        else ""
    )
    is_remote = work_from_home or any(
        term in f"{location_and_description} {extension_text}"
        for term in ("remoto", "remote")
    )
    work_model = "Remoto" if is_remote else "Não informado"
    job = as_job(
        "SerpApi",
        company,
        title,
        url,
        description,
        location,
        str(extensions.get("schedule_type", "")),
        str(extensions.get("posted_at", "")) or None,
    )
    if job is None:
        return None
    job.id = stable_job_id("SerpApi", str(item.get("job_id") or job.url))
    job.work_model = work_model
    return job


async def _search(
    client: httpx.AsyncClient,
    api_key: str,
    query: str,
    config: dict[str, Any],
) -> list[JobPosting]:
    params = {
        "engine": "google_jobs",
        "q": query,
        "api_key": api_key,
        "location": config.get("location", "Brazil"),
        "gl": config.get("gl", "br"),
        "hl": config.get("hl", "pt-BR"),
        "google_domain": config.get("google_domain", "google.com.br"),
        "output": "json",
    }

    response: httpx.Response | None = None
    for attempt in range(3):
        try:
            response = await client.get(SERPAPI_URL, params=params)
        except httpx.HTTPError:
            if attempt == 2:
                raise RuntimeError(
                    "SerpApi request failed due to a network error."
                ) from None
            await asyncio.sleep(2**attempt)
            continue

        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 2:
                raise RuntimeError(
                    f"SerpApi returned HTTP {response.status_code} after retries."
                )
            await asyncio.sleep(2**attempt)
            continue
        if response.is_error:
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get("error") if isinstance(body, dict) else None
            if isinstance(detail, str):
                detail = detail.replace(api_key, "[redacted]")[:300]
                message = f"SerpApi returned HTTP {response.status_code}: {detail}"
            else:
                message = f"SerpApi returned HTTP {response.status_code}."
            raise RuntimeError(message)
        break

    if response is None:
        raise RuntimeError("SerpApi did not return a response.")
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("SerpApi returned invalid JSON.") from None
    if not isinstance(data, dict):
        raise RuntimeError("SerpApi returned an unexpected response shape.")
    error = data.get("error")
    if error:
        if isinstance(error, str):
            detail = error.replace(api_key, "[redacted]")[:300]
            if detail.casefold() == "google hasn't returned any results for this query.":
                logger.info(
                    "serpapi_query_returned_no_results",
                    extra={"query": query},
                )
                return []
            message = f"SerpApi reported an error: {detail}"
        else:
            message = "SerpApi reported an error for the search request."
        raise RuntimeError(message)

    results = data.get("jobs_results", [])
    if not isinstance(results, list):
        raise RuntimeError("SerpApi returned an invalid jobs_results field.")
    return [job for item in results if (job := _job_from_result(item))]


async def collect_serpapi(
    config: dict[str, Any], keywords: list[str]
) -> list[JobPosting]:
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "SERPAPI_API_KEY is missing; configure it in the local .env file."
        )
    if not keywords:
        return []

    query_suffix = str(config.get("query_suffix", "")).strip()
    queries = [
        f"{keyword} {query_suffix}".strip() for keyword in keywords if keyword.strip()
    ]
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        results = await asyncio.gather(
            *(_search(client, api_key, query, config) for query in queries)
        )
    unique_jobs = {job.id: job for result in results for job in result}
    return list(unique_jobs.values())
