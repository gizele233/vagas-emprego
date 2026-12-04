import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from collector.base import (
    KEYWORDS,
    collect_independently,
    collect_independently_with_errors,
    is_excluded_seniority_title,
    is_mobile_focused_job,
    is_within_recent_days,
    matches_keywords,
    normalize_text,
    requires_english,
)
from collector.serpapi import collect_serpapi
from models import JobPosting


def load_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def _collector_list(
    config: dict[str, Any]
) -> list[tuple[str, Callable[[], Awaitable[list[JobPosting]]]]]:
    keywords = config.get("search_keywords", KEYWORDS)
    provider_config = config.get("serpapi", {})
    return [
        (
            "SerpApi",
            lambda: collect_serpapi(provider_config, keywords),
        )
    ]


async def collect_all(
    config: dict[str, Any]
) -> list[JobPosting]:
    return await collect_independently(_collector_list(config))


async def collect_all_with_errors(
    config: dict[str, Any]
) -> tuple[list[JobPosting], list[str]]:
    return await collect_independently_with_errors(
        _collector_list(config)
    )


def filter_search_jobs(
    jobs: list[JobPosting], config: dict[str, Any]
) -> list[JobPosting]:
    keywords = config.get("search_keywords", KEYWORDS)
    work_models = config.get("work_model", [])
    normalized_models = {normalize_text(model) for model in work_models if model}
    model_aliases = {
        "remote": "remoto",
        "remoto": "remoto",
        "hybrid": "hibrido",
        "hibrido": "hibrido",
        "presencial": "presencial",
        "on-site": "presencial",
    }

    filtered: list[JobPosting] = []
    seen: set[str] = set()
    for job in jobs:
        if job.id in seen:
            continue
        seen.add(job.id)

        if is_excluded_seniority_title(job.title):
            continue
        if is_mobile_focused_job(job.title, job.description):
            continue
        if not is_within_recent_days(job.posted_at):
            continue
        text = f"{job.title} {job.description}"
        if not matches_keywords(text, keywords):
            continue
        if requires_english(text):
            continue
        if normalized_models:
            normalized_job_model = normalize_text(job.work_model)
            job_model = model_aliases.get(normalized_job_model, normalized_job_model)
            allowed_models = {
                model_aliases.get(model, model) for model in normalized_models
            }
            if job_model not in allowed_models:
                continue
        filtered.append(job)
    return filtered
