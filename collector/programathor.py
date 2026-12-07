from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from collector.base import (
    KEYWORDS,
    as_job,
    is_brazil_eligible_job,
    is_within_recent_hours,
    matches_keywords,
    retry_request,
    work_model,
)
from collector.ats import HEADERS, TIMEOUT
from models import JobPosting

BASE_URL = "https://programathor.com.br"
logger = logging.getLogger(__name__)


def _card_field(card: Tag, icon_class: str) -> str:
    for item in card.select(".cell-list-content-icon span"):
        icon = item.find("i")
        if icon and icon_class in icon.get("class", []):
            return item.get_text(" ", strip=True)
    return ""


def _publication_date(page_text: str, listing_text: str = "") -> str | None:
    date_match = re.search(
        r"\bPublicada em\s+(\d{2}/\d{2}/\d{4})\b", page_text, re.IGNORECASE
    )
    if date_match:
        try:
            published = datetime.strptime(date_match.group(1), "%d/%m/%Y")
        except ValueError:
            return None
        return published.date().isoformat()

    normalized_listing = listing_text.casefold()
    if re.search(r"\b(?:hoje|novo|nova|agora)\b", normalized_listing):
        return datetime.now(timezone.utc).isoformat()

    normalized = page_text.casefold()
    if re.search(r"\bpublicad[ao]?\b.{0,30}\b(?:hoje|agora|novo|nova)\b", normalized):
        return datetime.now(timezone.utc).isoformat()

    relative_match = re.search(
        r"\bpublicad[ao]?\s+(?:ha\s+)?\d+\s*(?:minutos?|horas?|dias?)\b",
        normalized,
    )
    return relative_match.group(0) if relative_match else None


async def _fetch_job_detail(
    client: httpx.AsyncClient,
    card_link: Tag,
    max_age_hours: int,
) -> JobPosting | None:
    card = card_link.find_parent(class_="cell-list")
    if not card:
        return None

    detail_url = urljoin(BASE_URL, str(card_link.get("href", "")))
    response = await retry_request(client, detail_url)
    soup = BeautifulSoup(response.text, "html.parser")
    page_text = soup.get_text(" ", strip=True)
    posted_at = _publication_date(page_text, card.get_text(" ", strip=True))
    if not posted_at or not is_within_recent_hours(posted_at, max_age_hours):
        return None

    title_node = soup.find("h1")
    card_title = card.select_one("h3")
    title = (
        title_node.get_text(" ", strip=True)
        if title_node
        else card_title.get_text(" ", strip=True) if card_title else ""
    )
    company = _card_field(card, "fa-briefcase") or "Empresa não informada"
    location = _card_field(card, "fa-map-marker-alt")
    tags = [tag.get_text(" ", strip=True) for tag in card.select(".tag-list")]
    detail = soup.select_one(".wrapper-content-job-show") or soup.body
    description = detail.get_text(" \n ", strip=True) if detail else page_text
    if tags:
        description = f"{description}\nTecnologias: {', '.join(tags)}"

    job = as_job(
        "Programathor",
        company,
        title,
        detail_url,
        description,
        location,
        posted_at=posted_at,
    )
    if not job:
        return None
    model = work_model(location, description)
    job = job.model_copy(update={"work_model": model})
    return job if is_brazil_eligible_job(job) else None


async def collect_programathor(
    search_terms: list[str] | None = None,
    max_age_hours: int = 24,
    max_pages: int = 3,
) -> list[JobPosting]:
    terms = search_terms or KEYWORDS
    jobs: list[JobPosting] = []
    async with httpx.AsyncClient(
        timeout=TIMEOUT,
        headers=HEADERS,
        follow_redirects=True,
    ) as client:
        for page in range(1, max_pages + 1):
            url = f"{BASE_URL}/jobs" if page == 1 else f"{BASE_URL}/jobs/page/{page}"
            try:
                response = await retry_request(client, url)
                soup = BeautifulSoup(response.text, "html.parser")
                cards = [
                    link
                    for link in soup.find_all("a", href=True)
                    if str(link["href"]).startswith("/jobs/")
                ]
            except Exception:
                logger.exception(
                    "portal_page_collection_failed",
                    extra={"source": "Programathor", "page": page},
                )
                break

            if not cards:
                break
            semaphore = asyncio.Semaphore(3)

            async def fetch(link: Tag) -> JobPosting | None:
                async with semaphore:
                    await asyncio.sleep(random.uniform(0.3, 0.8))
                    try:
                        return await _fetch_job_detail(client, link, max_age_hours)
                    except Exception:
                        logger.exception(
                            "portal_job_collection_failed",
                            extra={
                                "source": "Programathor",
                                "url": urljoin(BASE_URL, str(link.get("href", ""))),
                            },
                        )
                        return None

            page_jobs = [
                job
                for job in await asyncio.gather(*(fetch(link) for link in cards))
                if job is not None
            ]
            jobs.extend(
                job
                for job in page_jobs
                if matches_keywords(f"{job.title} {job.description}", terms)
            )

            next_page = soup.find("a", href=re.compile(r"/jobs/page/\d+"))
            if page == max_pages or not next_page:
                break
            await asyncio.sleep(random.uniform(1, 2))
    return jobs