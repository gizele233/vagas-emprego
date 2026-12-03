import asyncio
import json
from datetime import datetime, timezone

import httpx

from collector.ats import _gupy_job_detail
from collector.github import recent_issue_query


def test_gupy_job_detail_maps_public_page_fields():
    page_data = {
        "props": {
            "pageProps": {
                "job": {
                    "id": 123,
                    "name": "Frontend Developer",
                    "description": "<p>React and TypeScript</p>",
                    "responsibilities": ["Build web interfaces"],
                    "prerequisites": ["Testing experience"],
                    "jobType": "CLT",
                    "publishedAt": "2026-12-01",
                    "addressCity": "Remoto",
                    "workplaceType": "remote",
                }
            }
        }
    }
    html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(page_data)}"
        "</script>"
    )

    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, request=request)

    async def collect():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_request)
        ) as client:
            return await _gupy_job_detail(
                client,
                {"id": 123, "title": "Frontend Developer"},
                "Empresa",
                "empresa",
            )

    job = asyncio.run(collect())

    assert job is not None
    assert job.source == "Gupy"
    assert str(job.url) == "https://empresa.gupy.io/jobs/123"
    assert job.work_model == "Remoto"
    assert "React and TypeScript" in job.description
    assert "Testing experience" in job.description


def test_github_query_limits_results_to_recent_openings():
    query = recent_issue_query(
        'is:issue is:open "frontend developer"',
        14,
        datetime(2026, 12, 3, tzinfo=timezone.utc),
    )

    assert query.endswith("created:>=2026-11-19")
