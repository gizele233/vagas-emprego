from models import JobPosting
from storage.database import JobDatabase


def test_job_deduplication_and_message_delivery_state(tmp_path):
    database = JobDatabase(tmp_path / "jobs.db")
    job = JobPosting(
        id="job-1",
        title="Frontend Developer",
        company="Empresa",
        source="Greenhouse",
        url="https://example.com/job",
    )

    assert database.save_job(job)
    assert not database.save_job(job)
    assert not database.message_was_sent(job.id)
    database.mark_message_sent(job.id)
    assert database.message_was_sent(job.id)


def test_job_deduplication_normalizes_company_title_across_sources(tmp_path):
    database = JobDatabase(tmp_path / "jobs.db")
    original = JobPosting(
        id="greenhouse-job",
        title="Desenvolvedora Frontend Pleno",
        company="Café Tech",
        source="Greenhouse",
        url="https://jobs.example.com/role/123?utm_source=board",
    )
    from_other_source = JobPosting(
        id="linkedin-job",
        title="  DESENVOLVEDORA   FRONTEND PLENO ",
        company="Cafe   Tech",
        source="LinkedIn",
        url="https://linkedin.example.com/jobs/456",
    )

    assert database.save_job(original)
    assert database.has_duplicate_identity(from_other_source)
    assert not database.save_job(from_other_source)
    assert not database.has_job(from_other_source.id)


def test_legacy_serpapi_rows_remain_readable_after_collector_removal(tmp_path):
    database = JobDatabase(tmp_path / "jobs.db")
    legacy_job = JobPosting(
        id="legacy-serpapi-job",
        title="Frontend Developer",
        company="Empresa Legada",
        source="SerpApi",
        url="https://example.com/legacy-job",
    )

    assert database.save_job(legacy_job)
    assert database.pending_jobs() == [legacy_job]


def test_new_source_names_round_trip_through_database(tmp_path):
    database = JobDatabase(tmp_path / "jobs.db")
    sources = ("Workable", "SmartRecruiters", "Programathor", "Remotar")

    for source in sources:
        job = JobPosting(
            id=f"{source}-job",
            title=f"Frontend Developer {source}",
            company=f"Company {source}",
            source=source,
            url=f"https://example.com/{source.lower()}",
        )
        assert database.save_job(job)

    assert {job.source for job in database.pending_jobs()} == set(sources)
