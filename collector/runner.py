import json
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from collector.base import (
    KEYWORDS,
    collect_independently,
    collect_independently_with_errors,
    is_brazil_eligible_job,
    is_excluded_seniority_title,
    is_english_description,
    is_mobile_focused_job,
    is_within_recent_hours,
    matches_keywords,
    normalize_text,
    requires_english,
)
from collector.ats import (
    collect_ashby,
    collect_greenhouse,
    collect_gupy,
    collect_lever,
    collect_smartrecruiters,
    collect_workable,
)
from collector.github import collect_github
from collector.jobspy import collect_jobspy
from collector.programathor import collect_programathor
from collector.remotar import collect_remotar
from matcher.eligibility import evaluate_job_eligibility
from models import JobPosting


def load_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def _collector_list(
    config: dict[str, Any], source_group: str = "frequent"
) -> list[tuple[str, Callable[[], Awaitable[list[JobPosting]]]]]:
    if source_group == "jobspy":
        jobspy_config = config.get("jobspy", {})
        if not jobspy_config.get("enabled", True):
            return []
        return [("JobSpy", lambda: collect_jobspy(jobspy_config))]
    if source_group != "frequent":
        raise ValueError(f"Unknown source group: {source_group}")

    max_age_hours = int(config.get("max_age_hours", 24))
    github_config = config.get("github", {})
    ats_config = config.get("ats", {})
    collectors: list[tuple[str, Callable[[], Awaitable[list[JobPosting]]]]] = []

    repositories = github_config.get("repositories", [])
    if repositories:
        collectors.append(
            (
                "GitHub",
                lambda: collect_github(repositories, max_age_hours),
            )
        )

    gupy_configs = ats_config.get("gupy", [])
    if gupy_configs:
        collectors.append(
            (
                "Gupy",
                lambda: collect_gupy(gupy_configs, config.get("search_keywords", KEYWORDS)),
            )
        )

    for name, key, collector in (
        ("Greenhouse", "greenhouse", collect_greenhouse),
        ("Lever", "lever", collect_lever),
        ("Ashby", "ashby", collect_ashby),
        ("Workable", "workable", collect_workable),
        ("SmartRecruiters", "smartrecruiters", collect_smartrecruiters),
    ):
        company_configs = ats_config.get(key, [])
        if company_configs:
            collectors.append(
                (
                    name,
                    lambda entries=company_configs, collect=collector: collect(
                        entries, max_age_hours
                    ),
                )
            )

    portal_config = config.get("portals", {})
    for name, collector, default_max_pages in (
        ("Programathor", collect_programathor, 3),
        ("Remotar", collect_remotar, 20),
    ):
        settings = portal_config.get(name.casefold(), {})
        if settings.get("enabled", False):
            collectors.append(
                (
                    name,
                    lambda options=settings, collect=collector, page_limit=default_max_pages: collect(
                        config.get("search_keywords", KEYWORDS),
                        max_age_hours,
                        int(options.get("max_pages", page_limit)),
                    ),
                )
            )
    return collectors


async def collect_all(
    config: dict[str, Any], source_group: str = "frequent"
) -> list[JobPosting]:
    return await collect_independently(_collector_list(config, source_group))


async def collect_all_with_errors(
    config: dict[str, Any], source_group: str = "frequent"
) -> tuple[list[JobPosting], list[str]]:
    return await collect_independently_with_errors(
        _collector_list(config, source_group)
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
    allow_internships = bool(
        config.get("eligibility", {}).get("allow_internships", False)
    )

    filtered: list[JobPosting] = []
    seen: set[str] = set()
    for job in jobs:
        if job.id in seen:
            continue
        seen.add(job.id)

        if not is_brazil_eligible_job(job):
            continue
        if is_excluded_seniority_title(job.title):
            continue
        if is_mobile_focused_job(job.title, job.description):
            continue
        if not is_within_recent_hours(
            job.posted_at,
            int(config.get("max_age_hours", 24)),
            clock_skew=timedelta(
                minutes=int(config.get("clock_skew_minutes", 5))
            ),
        ):
            continue
        text = f"{job.title} {job.description}"
        if requires_english(text):
            continue
        if is_english_description(job.description):
            continue
        eligibility = evaluate_job_eligibility(
            job,
            allow_internships=allow_internships,
        )
        if not eligibility.eligible:
            continue
        if eligibility.track != "ai_automation" and not matches_keywords(text, keywords):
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
