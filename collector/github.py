import os
from datetime import datetime, timedelta, timezone

import httpx

from collector.base import as_job, retry_request, text_value
from models import JobPosting


def recent_issue_query(
    query: str, max_age_days: int, today: datetime | None = None
) -> str:
    if max_age_days < 1:
        raise ValueError("GitHub max_age_days must be at least 1.")
    current_date = (today or datetime.now(timezone.utc)).date()
    cutoff = current_date - timedelta(days=max_age_days)
    return f"{query} created:>={cutoff.isoformat()}"


async def collect_github(
    queries: list[str], max_age_days: int = 14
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
        for query in queries:
            response = await retry_request(
                client,
                "https://api.github.com/search/issues",
                params={
                    "q": recent_issue_query(query, max_age_days),
                    "per_page": 100,
                    "sort": "created",
                    "order": "desc",
                },
            )
            for issue in response.json().get("items", []):
                if "pull_request" in issue:
                    continue
                repository = issue.get("repository_url", "").rstrip("/").split("/")[-1]
                job = as_job(
                    "GitHub",
                    repository or "GitHub Issues",
                    issue.get("title", ""),
                    issue.get("html_url", ""),
                    text_value(issue.get("body")),
                    posted_at=issue.get("created_at"),
                )
                if job:
                    jobs.append(job)
    return jobs
