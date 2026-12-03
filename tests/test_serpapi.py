import asyncio

import httpx
import pytest

from collector.serpapi import _job_from_result, _search, collect_serpapi


def test_job_from_result_maps_application_and_remote_fields():
    job = _job_from_result(
        {
            "job_id": "job-123",
            "title": "Frontend Developer",
            "company_name": "Empresa",
            "location": "Brazil",
            "via": "LinkedIn",
            "description": "React, TypeScript e APIs REST.",
            "apply_options": [
                {"title": "LinkedIn", "link": "https://example.com/apply"}
            ],
            "share_link": "https://google.com/jobs/job-123",
            "detected_extensions": {
                "work_from_home": True,
                "posted_at": "2 days ago",
                "schedule_type": "Full-time",
            },
        }
    )

    assert job is not None
    assert job.source == "SerpApi"
    assert str(job.url) == "https://example.com/apply"
    assert job.work_model == "Remoto"
    assert job.employment_type == "Full-time"
    assert job.posted_at == "2 days ago"


def test_job_from_result_falls_back_to_google_share_link():
    job = _job_from_result(
        {
            "job_id": "job-456",
            "title": "Fullstack Developer",
            "company_name": "Empresa",
            "share_link": "https://google.com/jobs/job-456",
        }
    )

    assert job is not None
    assert str(job.url) == "https://google.com/jobs/job-456"


def test_search_uses_google_jobs_and_maps_results_without_logging_key():
    response_body = {
        "jobs_results": [
            {
                "job_id": "job-789",
                "title": "Frontend Developer",
                "company_name": "Empresa",
                "share_link": "https://google.com/jobs/job-789",
            }
        ]
    }
    seen_requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(200, json=response_body, request=request)

    async def run_search():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_request)
        ) as client:
            return await _search(
                client,
                "test-api-key",
                "frontend developer",
                {
                    "location": "Brazil",
                    "gl": "br",
                    "hl": "pt-BR",
                },
            )

    jobs = asyncio.run(run_search())

    assert len(jobs) == 1
    assert seen_requests[0].url.params["engine"] == "google_jobs"
    assert seen_requests[0].url.params["q"] == "frontend developer"
    assert seen_requests[0].url.params["location"] == "Brazil"
    assert seen_requests[0].url.params["api_key"] == "test-api-key"


def test_job_from_result_rejects_missing_required_fields():
    assert _job_from_result({"title": "Frontend Developer"}) is None


def test_search_reports_sanitized_serpapi_error_detail():
    api_key = "private-test-api-key"

    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": f"Invalid key {api_key}"},
            request=request,
        )

    async def run_search():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_request)
        ) as client:
            return await _search(client, api_key, "frontend developer", {})

    with pytest.raises(RuntimeError, match=r"HTTP 400: Invalid key \[redacted\]"):
        asyncio.run(run_search())


def test_search_reports_sanitized_error_in_success_response():
    api_key = "private-test-api-key"

    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"error": f"Invalid key {api_key}"},
            request=request,
        )

    async def run_search():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_request)
        ) as client:
            return await _search(client, api_key, "frontend developer", {})

    with pytest.raises(
        RuntimeError,
        match=r"SerpApi reported an error: Invalid key \[redacted\]",
    ):
        asyncio.run(run_search())


def test_search_treats_google_no_results_as_empty_query():
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"error": "Google hasn't returned any results for this query."},
            request=request,
        )

    async def run_search():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_request)
        ) as client:
            return await _search(client, "test-api-key", "rare job title", {})

    assert asyncio.run(run_search()) == []


def test_collect_serpapi_requires_api_key(monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)

    try:
        asyncio.run(collect_serpapi({}, ["frontend developer"]))
    except RuntimeError as error:
        assert "SERPAPI_API_KEY is missing" in str(error)
    else:
        raise AssertionError("Expected missing SerpApi API key to be reported.")


def test_collect_serpapi_adds_configured_query_suffix(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test-api-key")
    queries: list[str] = []

    async def search(_client, _api_key, query, _config):
        queries.append(query)
        return []

    monkeypatch.setattr("collector.serpapi._search", search)

    asyncio.run(
        collect_serpapi(
            {"query_suffix": "remoto"},
            ["frontend developer", "desenvolvedor fullstack"],
        )
    )

    assert queries == [
        "frontend developer remoto",
        "desenvolvedor fullstack remoto",
    ]
