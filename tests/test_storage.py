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
