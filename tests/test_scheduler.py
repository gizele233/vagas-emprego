import asyncio

import httpx
import pytest

from collector.scheduler import (
    DEFAULT_FREQUENT_INTERVAL_MINUTES,
    DEFAULT_JOBSPY_INTERVAL_MINUTES,
    JobCollectionScheduler,
    dispatch_jobs,
    validate_webhook_url,
)
from models import JobPosting, MatchResult
from storage.database import JobDatabase


TOKEN = "scheduler-test-token-1234567890"


def make_job(job_id: str, title: str = "Frontend Developer") -> JobPosting:
    return JobPosting(
        id=job_id,
        source="GitHub",
        title=title,
        company=f"Empresa {job_id}",
        url=f"https://example.com/{job_id}",
        description="React, TypeScript, vaga remota.",
        location="Brasil",
        work_model="Remoto",
    )


def test_dispatch_posts_candidate_jobs_to_n8n_webhook(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    job = make_job("job-to-n8n")
    observed: list[httpx.Request] = []

    async def collect(_config, _source_group):
        return [job], []

    def handle_request(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, json={"message": "Workflow was started."})

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_request),
        )
    )

    assert result.discovered == 1
    assert result.candidates == 1
    assert result.sent == 1
    assert result.failed == 0
    assert database.has_job(job.id)
    assert database.webhook_was_sent(job.id)
    assert observed[0].method == "POST"
    assert str(observed[0].url) == (
        "http://127.0.0.1:5680/webhook/normalized-job-relay"
    )
    assert observed[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert observed[0].read() == job.model_dump_json().encode()


def test_retry_skips_jobs_already_accepted_by_n8n(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    accepted = make_job("accepted-by-n8n")
    failed = make_job("failed-to-reach-n8n")
    jobs = [accepted, failed]

    async def collect(_config, _source_group):
        return jobs, []

    def handle_first_attempt(request: httpx.Request) -> httpx.Response:
        if accepted.id in request.read().decode():
            return httpx.Response(200, request=request)
        return httpx.Response(401, request=request)

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    first_result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_first_attempt),
        )
    )
    assert first_result.sent == 1
    assert first_result.failed == 1

    retried_jobs: list[str] = []

    def handle_retry(request: httpx.Request) -> httpx.Response:
        retried_jobs.append(request.read().decode())
        return httpx.Response(200, request=request)

    second_result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_retry),
        )
    )

    assert second_result.candidates == 1
    assert second_result.sent == 1
    assert len(retried_jobs) == 1
    assert retried_jobs[0] == failed.model_dump_json()


def test_accepted_job_is_not_resent_after_24_hours(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    accepted = make_job("accepted-more-than-a-day-ago")
    database.save_job(accepted)
    database.mark_webhook_sent(accepted.id)
    with database._connect() as connection:
        connection.execute(
            "UPDATE jobs SET webhook_sent_at=datetime('now', '-25 hours') WHERE id=?",
            (accepted.id,),
        )

    async def collect(_config, _source_group):
        return [accepted], []

    observed: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, request=request)

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_request),
        )
    )

    assert result.candidates == 0
    assert result.sent == 0
    assert observed == []


def test_dispatch_skips_rejected_and_already_notified_jobs(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    rejected = make_job("rejected")
    database.save_job(rejected)
    database.save_match(
        rejected.id,
        MatchResult(
            score=40,
            profile="frontend_pleno",
            reason="Aderência insuficiente.",
            passed=False,
        ),
    )
    notified = make_job("already-notified")
    database.save_job(notified)
    database.mark_notified(notified.id)
    new_job = make_job("new-job")
    observed: list[httpx.Request] = []

    async def collect(_config, _source_group):
        return [rejected, notified, new_job], []

    def handle_request(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200)

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_request),
        )
    )

    assert result.discovered == 3
    assert result.candidates == 1
    assert result.sent == 1
    assert observed[0].read() == new_job.model_dump_json().encode()


def test_dispatch_reports_webhook_rejection(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    job = make_job("webhook-rejected")

    async def collect(_config, _source_group):
        return [job], []

    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, request=request)

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_request),
        )
    )

    assert result.sent == 0
    assert result.failed == 1


def test_dispatch_does_not_treat_redirect_as_webhook_success(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    database = JobDatabase(tmp_path / "jobs.db")
    job = make_job("webhook-redirect")

    async def collect(_config, _source_group):
        return [job], []

    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "/signin"}, request=request)

    monkeypatch.setattr("collector.scheduler.collect_all_with_errors", collect)
    result = asyncio.run(
        dispatch_jobs(
            {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
            database,
            "http://127.0.0.1:5680/webhook/normalized-job-relay",
            TOKEN,
            75,
            transport=httpx.MockTransport(handle_request),
        )
    )

    assert result.sent == 0
    assert result.failed == 1


@pytest.mark.parametrize(
    "url",
    [
        "not-a-url",
        "ftp://localhost/webhook",
        "http://user:password@localhost/webhook",
    ],
)
def test_webhook_url_must_be_absolute_http_without_embedded_credentials(url):
    with pytest.raises(ValueError):
        validate_webhook_url(url)


def test_scheduler_defaults_have_separate_source_frequencies(tmp_path):
    scheduler = JobCollectionScheduler(
        {},
        JobDatabase(tmp_path / "jobs.db"),
        "http://127.0.0.1:5680/webhook/normalized-job-relay",
        TOKEN,
        70,
    )

    assert scheduler.intervals == {
        "frequent": DEFAULT_FREQUENT_INTERVAL_MINUTES,
        "jobspy": DEFAULT_JOBSPY_INTERVAL_MINUTES,
    }


def test_daily_ats_validation_replaces_runtime_slug_lists(tmp_path, monkeypatch):
    ats_config_path = tmp_path / "ats_companies.json"
    ats_config_path.write_text("{}", encoding="utf-8")
    scheduler = JobCollectionScheduler(
        {},
        JobDatabase(tmp_path / "jobs.db"),
        "http://127.0.0.1:5680/webhook/normalized-job-relay",
        TOKEN,
        70,
        ats_config_path=ats_config_path,
    )
    updated = {"gupy": ["valid-slug"], "greenhouse": [], "lever": [], "ashby": []}
    observed = []

    def fake_validate(path, *, progress):
        observed.append(path)
        return updated

    monkeypatch.setattr(
        "scripts.validate_ats_slugs.validate_and_save_config", fake_validate
    )

    scheduler._validate_ats_slugs()

    assert scheduler.ats_validation_interval_hours == 24
    assert observed == [ats_config_path]
    assert scheduler.config["ats"] == updated
    assert len(scheduler.threads) == 3
