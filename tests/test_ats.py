import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from collector.ats import (
    _normalize_company_config,
    _gupy_job_detail,
    collect_ashby,
    collect_greenhouse,
    collect_gupy,
    collect_lever,
    collect_smartrecruiters,
    collect_workable,
)
from collector.github import collect_github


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


def test_gupy_collector_derives_board_id_from_slug(monkeypatch):
    page_data = {
        "props": {
            "pageProps": {
                "careerPage": {"id": "board-123"},
                "jobs": [],
            }
        }
    }
    response = type(
        "FakeResponse",
        (),
        {"text": '<script id="__NEXT_DATA__" type="application/json">'
                 f"{json.dumps(page_data)}"
                 "</script>"},
    )()
    requested_urls = []

    async def fake_retry_request(_client, url):
        requested_urls.append(url)
        return response

    monkeypatch.setattr("collector.ats.retry_request", fake_retry_request)

    jobs = asyncio.run(collect_gupy(["gupyco"], ["frontend"]))

    assert jobs == []
    assert requested_urls == ["https://gupyco.gupy.io/"]


def test_ats_string_slugs_normalize_to_runtime_config():
    assert _normalize_company_config("gupy-slug", "subdomain") == {
        "subdomain": "gupy-slug",
        "company": "gupy-slug",
    }
    assert _normalize_company_config("greenhouse-slug", "board_token") == {
        "board_token": "greenhouse-slug",
        "company": "greenhouse-slug",
    }
    assert _normalize_company_config("lever-slug", "site") == {
        "site": "lever-slug",
        "company": "lever-slug",
    }
    assert _normalize_company_config("ashby-slug", "board") == {
        "board": "ashby-slug",
        "company": "ashby-slug",
    }


def test_github_collects_open_recent_issues_and_respects_rate_limit(monkeypatch):
    now = datetime.now(timezone.utc)
    requests: list[httpx.Request] = []
    recent_issue = {
        "title": "Frontend React developer",
        "body": "React, TypeScript, remote",
        "html_url": "https://github.com/frontendbr/vagas/issues/42",
        "created_at": now.isoformat(),
        "labels": [],
    }
    older_issue = {
        **recent_issue,
        "title": "Old Frontend developer",
        "html_url": "https://github.com/frontendbr/vagas/issues/41",
        "created_at": "2026-12-01T10:00:00Z",
    }
    real_async_client = httpx.AsyncClient

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[recent_issue, older_issue],
            headers={"X-RateLimit-Remaining": "0"},
            request=request,
        )

    def client_factory(*args, **kwargs):
        return real_async_client(
            *args,
            transport=httpx.MockTransport(handle_request),
            **kwargs,
        )

    monkeypatch.setattr("collector.github.httpx.AsyncClient", client_factory)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    jobs = asyncio.run(collect_github(["frontendbr/vagas", "react-brasil/vagas"]))

    assert len(jobs) == 1
    assert jobs[0].title == "Frontend React developer"
    assert len(requests) == 1
    assert requests[0].url.path == "/repos/frontendbr/vagas/issues"
    assert requests[0].url.params["state"] == "open"
    assert requests[0].url.params["sort"] == "created"
    assert requests[0].url.params["direction"] == "desc"
    assert requests[0].headers["Authorization"] == "Bearer test-token"


def test_github_stops_after_429_when_rate_limit_is_exhausted(monkeypatch):
    requests: list[httpx.Request] = []
    real_async_client = httpx.AsyncClient

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            429,
            json={"message": "rate limit"},
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "0"},
            request=request,
        )

    def client_factory(*args, **kwargs):
        return real_async_client(
            *args,
            transport=httpx.MockTransport(handle_request),
            **kwargs,
        )

    monkeypatch.setattr("collector.github.httpx.AsyncClient", client_factory)
    jobs = asyncio.run(collect_github(["frontendbr/vagas", "react-brasil/vagas"]))

    assert jobs == []
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("collector", "config", "payload", "expected_source"),
    [
        (
            collect_greenhouse,
            [{"board_token": "example", "company": "Example"}],
            {
                "jobs": [
                    {
                        "title": "Frontend React",
                        "absolute_url": "https://example.com/gh/1",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "content": "React",
                    },
                    {
                        "title": "Old React",
                        "absolute_url": "https://example.com/gh/2",
                        "updated_at": "2026-12-01T00:00:00Z",
                    },
                ]
            },
            "Greenhouse",
        ),
        (
            collect_lever,
            [{"site": "example", "company": "Example"}],
            [
                {
                    "text": "Frontend React",
                    "hostedUrl": "https://example.com/lever/1",
                    "createdAt": int(datetime.now(timezone.utc).timestamp() * 1000),
                },
                {
                    "text": "Old React",
                    "hostedUrl": "https://example.com/lever/2",
                    "createdAt": 1,
                },
            ],
            "Lever",
        ),
        (
            collect_ashby,
            [{"board": "example", "company": "Example"}],
            {
                "jobs": [
                    {
                        "title": "Frontend React",
                        "jobUrl": "https://example.com/ashby/1",
                        "publishedAt": datetime.now(timezone.utc).isoformat(),
                    },
                    {
                        "title": "Old React",
                        "jobUrl": "https://example.com/ashby/2",
                        "publishedAt": "2026-12-01T00:00:00Z",
                    },
                ]
            },
            "Ashby",
        ),
    ],
)
def test_public_ats_collectors_filter_to_recent_jobs(
    monkeypatch, collector, config, payload, expected_source
):
    class FakeResponse:
        def json(self):
            return payload

    async def fake_get(_client, _url, params=None):
        return FakeResponse()

    async def no_wait():
        return None

    monkeypatch.setattr("collector.ats._ats_get", fake_get)
    monkeypatch.setattr("collector.ats._request_pause", no_wait)
    jobs = asyncio.run(collector(config))

    assert len(jobs) == 1
    assert jobs[0].source == expected_source
    assert jobs[0].title == "Frontend React"


def test_workable_collector_filters_old_and_foreign_jobs(monkeypatch):
    now = datetime.now(timezone.utc)
    payload = {
        "name": "Brazil Company",
        "jobs": [
            {
                "title": "Frontend React Developer",
                "shortcode": "BRA-123",
                "published_at": now.isoformat(),
                "location": {"city": "São Paulo", "country": "Brazil"},
                "description": "<p>Build React interfaces.</p>",
                "employment_type": "Full-time",
            },
            {
                "title": "Frontend Developer",
                "shortcode": "US-123",
                "published_at": now.isoformat(),
                "location": {"country": "United States"},
                "description": "Remote role.",
            },
            {
                "title": "Old Frontend Developer",
                "shortcode": "OLD-123",
                "published_at": "2020-01-01T00:00:00Z",
                "location": {"country": "Brazil"},
            },
        ],
    }
    requested_urls = []

    class FakeResponse:
        def json(self):
            return payload

    async def fake_get(_client, url, params=None):
        requested_urls.append(url)
        return FakeResponse()

    async def no_wait():
        return None

    monkeypatch.setattr("collector.ats._ats_get", fake_get)
    monkeypatch.setattr("collector.ats._request_pause", no_wait)

    jobs = asyncio.run(collect_workable(["brazil-company"]))

    assert len(jobs) == 1
    assert jobs[0].source == "Workable"
    assert jobs[0].company == "Brazil Company"
    assert jobs[0].location == "São Paulo, Brazil"
    assert jobs[0].description == "Build React interfaces."
    assert str(jobs[0].url) == (
        "https://apply.workable.com/brazil-company/j/BRA-123/"
    )
    assert requested_urls == [
        "https://apply.workable.com/api/v1/widget/accounts/brazil-company"
    ]


def test_smartrecruiters_filters_location_and_date_before_detail(monkeypatch):
    now = datetime.now(timezone.utc)
    listings = {
        "totalFound": 3,
        "content": [
            {
                "id": "br-1",
                "name": "Frontend React Developer",
                "postingUrl": "https://jobs.example.com/br-1",
                "releasedDate": now.isoformat(),
                "location": {
                    "city": "São Paulo",
                    "country": "br",
                    "fullLocation": "São Paulo, Brazil",
                },
            },
            {
                "id": "us-1",
                "name": "Frontend Developer",
                "postingUrl": "https://jobs.example.com/us-1",
                "releasedDate": now.isoformat(),
                "location": {
                    "country": "us",
                    "fullLocation": "United States",
                },
            },
            {
                "id": "old-1",
                "name": "Old Frontend Developer",
                "postingUrl": "https://jobs.example.com/old-1",
                "releasedDate": "2020-01-01T00:00:00Z",
                "location": {
                    "country": "br",
                    "fullLocation": "Brazil",
                },
            },
        ],
    }
    requested_urls = []

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    async def fake_get(_client, url, params=None):
        requested_urls.append(url)
        if url.endswith("/br-1"):
            return FakeResponse(
                {
                    "postingUrl": "https://jobs.example.com/br-1",
                    "jobAd": {
                        "sections": {
                            "jobDescription": {
                                "title": "Job Description",
                                "text": "<p>Build React interfaces in Brazil.</p>",
                            }
                        }
                    },
                }
            )
        return FakeResponse(listings)

    async def no_wait():
        return None

    monkeypatch.setattr("collector.ats._ats_get", fake_get)
    monkeypatch.setattr("collector.ats._request_pause", no_wait)

    jobs = asyncio.run(collect_smartrecruiters(["brazil-company"]))

    assert len(jobs) == 1
    assert jobs[0].source == "SmartRecruiters"
    assert jobs[0].company == "brazil-company"
    assert jobs[0].description == "Build React interfaces in Brazil."
    assert requested_urls == [
        "https://api.smartrecruiters.com/v1/companies/brazil-company/postings",
        "https://api.smartrecruiters.com/v1/companies/brazil-company/postings/br-1",
    ]
