import os
import logging
import asyncio
import re

import httpx

from collector.base import as_job, is_within_recent_hours, text_value, work_model
from models import JobPosting

logger = logging.getLogger(__name__)


async def collect_github(
    repositories: list[str], max_age_hours: int = 24
) -> list[JobPosting]:
    jobs: list[JobPosting] = []
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "job-monitor-mvp/1.0",
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        stop_due_to_rate_limit = False
        for repository in repositories:
            if stop_due_to_rate_limit:
                break
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
                logger.warning("github_repository_config_invalid", extra={"repository": repository})
                continue
            for page in range(1, 11):
                params = {
                    "state": "open",
                    "sort": "created",
                    "direction": "desc",
                    "per_page": 100,
                    "page": page,
                }
                response = None
                for attempt in range(3):
                    try:
                        response = await client.get(
                            f"https://api.github.com/repos/{repository}/issues",
                            params=params,
                        )
                    except httpx.HTTPError:
                        if attempt == 2:
                            logger.exception(
                                "github_repository_request_failed",
                                extra={"repository": repository},
                            )
                        else:
                            await asyncio.sleep(2**attempt)
                        continue

                    remaining = response.headers.get("X-RateLimit-Remaining")
                    if response.status_code in {403, 429} and remaining == "0":
                        logger.warning(
                            "github_rate_limit_exhausted",
                            extra={"repository": repository},
                        )
                        stop_due_to_rate_limit = True
                        response = None
                        break
                    if response.status_code == 429 or response.status_code >= 500:
                        if attempt < 2:
                            retry_after = response.headers.get("Retry-After")
                            try:
                                delay = float(retry_after) if retry_after else 2**attempt
                            except ValueError:
                                delay = 2**attempt
                            await asyncio.sleep(max(0, delay))
                            continue
                    if response.is_error:
                        logger.error(
                            "github_repository_request_rejected",
                            extra={
                                "repository": repository,
                                "status_code": response.status_code,
                            },
                        )
                        response = None
                        break
                    if remaining == "0":
                        logger.warning(
                            "github_rate_limit_exhausted",
                            extra={"repository": repository},
                        )
                        stop_due_to_rate_limit = True
                    break

                if response is None:
                    break
                issue_list = response.json()
                if not isinstance(issue_list, list) or not issue_list:
                    break
                older_than_window = False
                for issue in issue_list:
                    created_at = issue.get("created_at")
                    if not is_within_recent_hours(created_at, max_age_hours):
                        older_than_window = True
                        continue
                    if "pull_request" in issue:
                        continue
                    labels = issue.get("labels", [])
                    label_text = " ".join(
                        str(label.get("name", ""))
                        for label in labels
                        if isinstance(label, dict)
                    )
                    description = "\n".join(
                        part for part in (text_value(issue.get("body")), label_text) if part
                    )
                    job = as_job(
                        "GitHub",
                        repository,
                        issue.get("title", ""),
                        issue.get("html_url", ""),
                        description,
                        posted_at=created_at,
                    )
                    if job:
                        jobs.append(
                            job.model_copy(
                                update={"work_model": work_model("", description)}
                            )
                        )
                if stop_due_to_rate_limit or older_than_window or len(issue_list) < 100:
                    break
    return jobs
