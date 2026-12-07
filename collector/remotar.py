from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

from collector.ats import HEADERS, TIMEOUT
from collector.base import (
    KEYWORDS,
    as_job,
    is_brazil_eligible_job,
    is_within_recent_hours,
    matches_keywords,
    normalize_text,
    retry_request,
)
from models import JobPosting

API_URL = "https://api.remotar.com.br/jobs"
JOB_URL = "https://remotar.com.br/job"
logger = logging.getLogger(__name__)
TECH_TERMS = re.compile(
    r"\b(?:tech|technology|tecnologia|software|developer|desenvolvedor|"
    r"desenvolvedora|programador|programadora|programming|development|"
    r"desenvolvimento|engenharia|engineering|frontend|front-end|backend|"
    r"back-end|fullstack|devops|dados|data engineering)\b"
)


def _utc_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        published = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    return published.astimezone(timezone.utc).isoformat()


def _tag_names(items: Any, nested_key: str) -> list[str]:
    if not isinstance(items, list):
        return []
    names = []
    for item in items:
        if not isinstance(item, dict):
            continue
        nested = item.get(nested_key)
        if isinstance(nested, dict) and nested.get("name"):
            names.append(str(nested["name"]))
        elif item.get("name"):
            names.append(str(item["name"]))
    return names


def _description(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return BeautifulSoup(value, "html.parser").get_text(" ", strip=True)


def _is_technology_job(item: dict[str, Any], search_terms: list[str]) -> bool:
    categories = _tag_names(item.get("jobCategories"), "category")
    tags = _tag_names(item.get("jobTags"), "tag")
    description = _description(item.get("description"))
    searchable = " ".join(
        str(value or "")
        for value in (
            item.get("title"),
            item.get("subtitle"),
            *categories,
            *tags,
            description,
        )
    )
    return bool(TECH_TERMS.search(normalize_text(searchable))) or matches_keywords(
        searchable, search_terms
    )


def _job_from_record(item: dict[str, Any]) -> JobPosting | None:
    job_id = str(item.get("id", "")).strip()
    if not job_id:
        return None
    company = item.get("company")
    if isinstance(company, dict):
        company = company.get("name")
    company = item.get("companyDisplayName") or company or "Empresa não informada"

    location = ", ".join(
        str(item.get(key, ""))
        for key in ("city", "state", "country")
        if item.get(key)
    )
    categories = _tag_names(item.get("jobCategories"), "category")
    tags = _tag_names(item.get("jobTags"), "tag")
    description = "\n".join(
        part
        for part in (
            str(item.get("subtitle", "")),
            _description(item.get("description")),
            f"Categorias: {', '.join(categories)}" if categories else "",
            f"Tecnologias: {', '.join(tags)}" if tags else "",
        )
        if part
    )
    posted_at = _utc_timestamp(item.get("createdAt"))
    external_url = item.get("externalLink")
    url = (
        external_url
        if isinstance(external_url, str) and external_url.startswith("https://")
        else f"{JOB_URL}/{job_id}"
    )
    return as_job(
        "Remotar",
        str(company),
        str(item.get("title", "")),
        url,
        description,
        location,
        str(item.get("type", "")),
        posted_at,
    )


async def collect_remotar(
    search_terms: list[str] | None = None,
    max_age_hours: int = 24,
    max_pages: int = 20,
) -> list[JobPosting]:
    terms = search_terms or KEYWORDS
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for page in range(1, max_pages + 1):
            try:
                response = await retry_request(
                    client,
                    API_URL,
                    params={"active": "true", "page": page},
                )
                payload = response.json()
                records = payload.get("data", [])
                if not isinstance(records, list):
                    raise ValueError("Remotar returned an invalid jobs list.")
            except Exception:
                logger.exception(
                    "portal_page_collection_failed",
                    extra={"source": "Remotar", "page": page},
                )
                break

            if not records:
                break
            recent_page: list[JobPosting] = []
            page_has_recent_records = False
            for item in records:
                if not isinstance(item, dict):
                    continue
                posted_at = _utc_timestamp(item.get("createdAt"))
                is_recent = bool(
                    posted_at and is_within_recent_hours(posted_at, max_age_hours)
                )
                page_has_recent_records = page_has_recent_records or is_recent
                if not is_recent or not _is_technology_job(item, terms):
                    continue
                try:
                    job = _job_from_record(item)
                    if (
                        job
                        and matches_keywords(f"{job.title} {job.description}", terms)
                        and is_brazil_eligible_job(job)
                    ):
                        recent_page.append(job.model_copy(update={"work_model": "Remoto"}))
                except Exception:
                    logger.exception(
                        "portal_job_collection_failed",
                        extra={"source": "Remotar", "job_id": item.get("id")},
                    )
            jobs.extend(recent_page)

            meta = payload.get("meta", {})
            if (
                not page_has_recent_records
                or not isinstance(meta, dict)
                or page >= int(meta.get("last_page", page))
                or page == max_pages
            ):
                break
            await asyncio.sleep(random.uniform(1, 2))
    return jobs