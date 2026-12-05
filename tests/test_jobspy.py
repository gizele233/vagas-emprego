import asyncio
import sys
from types import ModuleType

import pytest

from collector.jobspy import _jobs_from_frame, _scrape, collect_jobspy


class FakeFrame:
    def __init__(self, records):
        self.records = records
        self.empty = not records

    def to_dict(self, orient):
        assert orient == "records"
        return self.records


def test_jobspy_maps_result_fields_to_job_posting():
    frame = FakeFrame(
        [
            {
                "title": "Frontend Developer",
                "company": "Empresa",
                "job_url": "https://example.com/job/1",
                "description": "React e TypeScript",
                "location": "Remote, Brazil",
                "is_remote": True,
                "job_type": "Full-time",
                "date_posted": "2026-12-04T10:00:00Z",
            }
        ]
    )

    jobs = _jobs_from_frame(frame, "LinkedIn")

    assert len(jobs) == 1
    assert jobs[0].source == "LinkedIn"
    assert jobs[0].company == "Empresa"
    assert jobs[0].work_model == "Remoto"
    assert jobs[0].posted_at == "2026-12-04T10:00:00Z"


def test_jobspy_scrape_uses_requested_market_and_rate_limit_options(
    monkeypatch: pytest.MonkeyPatch,
):
    fake_module = ModuleType("jobspy")
    captured = {}

    def fake_scrape_jobs(**kwargs):
        captured.update(kwargs)
        return FakeFrame(
            [
                {
                    "title": "Frontend Developer",
                    "company": "Empresa",
                    "job_url": "https://example.com/job/1",
                    "date_posted": "2026-12-04T10:00:00Z",
                }
            ]
        )

    fake_module.scrape_jobs = fake_scrape_jobs
    monkeypatch.setitem(sys.modules, "jobspy", fake_module)

    jobs = _scrape("linkedin", "Frontend", "Brazil", "Brazil", 24, 15, False)

    assert len(jobs) == 1
    assert captured == {
        "site_name": ["linkedin"],
        "search_term": "Frontend",
        "location": "Brazil",
        "country_indeed": "Brazil",
        "hours_old": 24,
        "results_wanted": 15,
        "linkedin_fetch_description": False,
    }


def test_jobspy_linkedin_block_opens_circuit_but_preserves_indeed(
    monkeypatch: pytest.MonkeyPatch,
):
    fake_module = ModuleType("jobspy")
    monkeypatch.setitem(sys.modules, "jobspy", fake_module)
    monkeypatch.setattr("collector.jobspy._linkedin_cooldown_until", None)
    calls: list[tuple[object, ...]] = []

    def fake_scrape(
        site,
        term,
        location,
        country_indeed,
        hours_old,
        results_wanted,
        linkedin_fetch_description,
    ):
        calls.append(
            (
                site,
                term,
                location,
                country_indeed,
                hours_old,
                results_wanted,
                linkedin_fetch_description,
            )
        )
        if site == "linkedin":
            raise RuntimeError("429 rate limit")
        return [
            _jobs_from_frame(
                FakeFrame(
                    [
                        {
                            "title": f"{term} Frontend Developer",
                            "company": "Indeed Company",
                            "job_url": f"https://example.com/{term}",
                            "description": "React role",
                            "date_posted": "2026-12-04T10:00:00Z",
                        }
                    ]
                ),
                "Indeed",
            )[0]
        ]

    async def immediate_to_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    async def no_wait(_delay):
        return None

    monkeypatch.setattr("collector.jobspy._scrape", fake_scrape)
    monkeypatch.setattr("collector.jobspy.asyncio.to_thread", immediate_to_thread)
    monkeypatch.setattr("collector.jobspy.asyncio.sleep", no_wait)

    jobs = asyncio.run(
        collect_jobspy(
            {
                "terms": ["Frontend", "React"],
                "location": "Brazil",
                "country_indeed": "Brazil",
                "hours_old": 24,
                "results_wanted": 15,
                "linkedin_fetch_description": False,
                "linkedin_cooldown_hours": 6,
            }
        )
    )

    assert [job.source for job in jobs] == ["Indeed", "Indeed"]
    assert [call[0] for call in calls] == ["indeed", "indeed", "linkedin"]
    assert calls[-1][2:7] == ("Brazil", "Brazil", 24, 15, False)
    assert _linkedin_cooldown_is_active()


def _linkedin_cooldown_is_active() -> bool:
    from datetime import datetime, timezone

    from collector.jobspy import _cooldown_active

    return _cooldown_active(datetime.now(timezone.utc))