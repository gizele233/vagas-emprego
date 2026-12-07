import json
import socket
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from collector.n8n_webhook import N8nProcessingServer
from models import MatchResult, TailoredResume
from storage.database import JobDatabase


TOKEN = "t" * 32


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database = JobDatabase(tmp_path / "jobs.db")
    resume = {"candidate": {"full_name": "Candidata Exemplo"}}
    tailored = TailoredResume(
        target_role="Desenvolvedora Frontend Pleno",
        tailored_summary="Resumo factual.",
        skill_groups=[],
        experiences=[],
        projects=[],
        education=[],
        certifications_and_courses=[],
        adaptations=["Headline adaptada."],
        application_notes={},
    )
    pdf_path = tmp_path / "curriculo.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake test pdf")

    async def score_job(*args):
        return MatchResult(
            score=88,
            profile="frontend_pleno",
            reason="Aderência de teste.",
            passed=True,
        )

    monkeypatch.setattr("collector.n8n_webhook.score_job", score_job)
    async def tailor_resume(*args):
        return tailored

    monkeypatch.setattr("collector.n8n_webhook.tailor_resume", tailor_resume)
    monkeypatch.setattr("collector.n8n_webhook.render_pdf", lambda *args: pdf_path)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = N8nProcessingServer(
        host="127.0.0.1",
        port=port,
        token=TOKEN,
        database=database,
        resume=resume,
        output_dir=str(tmp_path),
        minimum_score=70,
    )
    server.start()
    try:
        yield f"http://127.0.0.1:{port}", database
    finally:
        server.stop()


def request(api_url: str, path: str, body: dict, token: str = TOKEN):
    headers = {"Content-Type": "application/json"}
    headers["Authorization"] = "Bearer " + token
    req = Request(
        f"{api_url}{path}",
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def get_request(api_url: str, path: str, token: str = TOKEN):
    req = Request(
        f"{api_url}{path}",
        headers={"Authorization": "Bearer " + token},
        method="GET",
    )
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def valid_job() -> dict:
    return {
        "source": "LinkedIn",
        "title": "Desenvolvedora Frontend",
        "company": "Exemplo",
        "url": "https://example.com/vaga/123",
        "description": "React, TypeScript e APIs REST.",
        "location": "Brasil",
    }


def test_process_job_returns_pdf_for_qualified_job(api):
    api_url, database = api
    status, result = request(api_url, "/process-job", valid_job())

    assert status == 200
    assert result["passed"] is True
    assert result["match"]["score"] == 88
    assert result["pdf_filename"] == "curriculo.pdf"
    assert result["pdf_base64"]


def test_reprocessing_claimed_job_does_not_return_another_pdf(api):
    api_url, database = api
    _, first_result = request(api_url, "/process-job", valid_job())
    job_id = first_result["job"]["id"]

    status, repeated_result = request(api_url, "/process-job", valid_job())

    assert status == 200
    assert database.delivery_was_claimed(job_id)
    assert repeated_result["duplicate"] is True
    assert "pdf_base64" not in repeated_result


def test_process_job_deduplicates_same_company_title_across_sources(api):
    api_url, database = api
    original = {
        **valid_job(),
        "source": "Greenhouse",
        "company": "Café Tech",
        "title": "Desenvolvedora Frontend Pleno",
    }
    _, first_result = request(api_url, "/process-job", original)
    repeated = {
        **valid_job(),
        "source": "LinkedIn",
        "company": "Cafe   Tech",
        "title": "  DESENVOLVEDORA FRONTEND PLENO ",
        "url": "https://example.com/vaga-espelhada",
    }

    status, repeated_result = request(api_url, "/process-job", repeated)

    assert status == 200
    assert database.has_job(first_result["job"]["id"])
    assert repeated_result["duplicate"] is True
    assert "pdf_base64" not in repeated_result


def test_process_job_accepts_github_and_preserves_search_id(api):
    api_url, database = api
    job = {
        **valid_job(),
        "source": "GitHub",
        "id": "github-stable-job-id",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["job"]["id"] == "github-stable-job-id"
    assert database.has_job("github-stable-job-id")


@pytest.mark.parametrize(
    "source",
    ["Workable", "SmartRecruiters", "Programathor", "Remotar"],
)
def test_process_job_accepts_new_collector_sources_without_changing_payload(
    api, source
):
    api_url, database = api
    job = {**valid_job(), "source": source}

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is True
    assert result["job"]["source"] == source
    assert result["pdf_base64"]
    assert database.has_job(result["job"]["id"])


def test_process_job_score_69_does_not_return_pdf(api, monkeypatch):
    api_url, _ = api

    async def score_below_threshold(*args):
        return MatchResult(
            score=69,
            profile="frontend_pleno",
            reason="Aderência abaixo do corte.",
            passed=False,
        )

    monkeypatch.setattr("collector.n8n_webhook.score_job", score_below_threshold)
    status, result = request(api_url, "/process-job", valid_job())

    assert status == 200
    assert result["passed"] is False
    assert "pdf_base64" not in result
    assert "telegram_message" not in result


def test_process_job_score_70_returns_pdf(api, monkeypatch):
    api_url, _ = api

    async def score_at_threshold(*args):
        return MatchResult(
            score=70,
            profile="frontend_pleno",
            reason="Aderência no limite configurado.",
            passed=True,
        )

    monkeypatch.setattr("collector.n8n_webhook.score_job", score_at_threshold)
    status, result = request(api_url, "/process-job", valid_job())

    assert status == 200
    assert result["passed"] is True
    assert result["match"]["score"] == 70
    assert result["pdf_base64"]


def test_process_job_rejects_mandatory_english_before_matching(api, monkeypatch):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("Rejected job should not be scored.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {
        **valid_job(),
        "description": "Inglês fluente obrigatório.",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == "Vaga descartada: exige inglês."
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


def test_process_job_rejects_english_description_before_matching(api, monkeypatch):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("English descriptions should be rejected before scoring.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {
        **valid_job(),
        "description": (
            "We are looking for a frontend developer to join our team. "
            "You will build accessible interfaces with React and TypeScript, "
            "collaborate with product designers, and improve the user experience."
        ),
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == "Vaga descartada: descrição em inglês."
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


def test_process_job_rejects_foreign_only_role_before_matching(api, monkeypatch):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("Foreign-only jobs should be rejected before scoring.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {
        **valid_job(),
        "location": "Remote, United States only",
        "description": "Must be authorized to work in the US.",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == (
        "Vaga descartada: localização não elegível para Brasil/LATAM."
    )
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


def test_process_job_accepts_job_without_location(api):
    api_url, _ = api
    job = {**valid_job(), "location": ""}

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is True
    assert result.get("rejected") is not True
    assert result["pdf_base64"]


def test_process_job_rejects_vacancy_older_than_24_hours_before_matching(
    api, monkeypatch
):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("Expired job should not be scored.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {**valid_job(), "posted_at": "3 weeks ago"}

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == "Vaga descartada: publicada há mais de 24 horas."
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


@pytest.mark.parametrize(
    "title",
    [
        "Especialista Frontend",
        "Engineering Manager",
        "Senior Frontend Developer",
        "Desenvolvedor Frontend Sênior",
        "Sr. Frontend Engineer",
        "Tech Lead Frontend",
    ],
)
def test_process_job_rejects_excluded_titles_before_matching(api, monkeypatch, title):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("Excluded title should not be scored.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {**valid_job(), "title": title}

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == (
        "Vaga descartada: senioridade acima de Pleno ou título de gestão/"
        "liderança técnica."
    )
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


def test_process_job_rejects_mobile_role_before_matching(api, monkeypatch):
    api_url, database = api

    async def scoring_must_not_run(*args):
        raise AssertionError("Mobile-focused job should not be scored.")

    monkeypatch.setattr("collector.n8n_webhook.score_job", scoring_must_not_run)
    job = {
        **valid_job(),
        "title": "Desenvolvedor Frontend",
        "description": "Desenvolvimento de aplicativo mobile com React Native.",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert result["reason"] == "Vaga descartada: foco em desenvolvimento mobile."
    assert "match" not in result
    assert not database.has_job(result["job"]["id"])


def test_process_job_backend_php_without_ai_is_rejected_before_matching(api, monkeypatch):
    api_url, _ = api

    async def score_php_role(*args):
        return MatchResult(
            score=59,
            profile="backend_jr",
            reason="Stack principal PHP sem React.",
            passed=False,
        )

    monkeypatch.setattr("collector.n8n_webhook.score_job", score_php_role)
    job = {
        **valid_job(),
        "title": "Desenvolvedor Backend PHP",
        "description": "PHP, Laravel e MySQL.",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is False
    assert result["rejected"] is True
    assert "fora das trilhas" in result["reason"]
    assert "match" not in result
    assert "pdf_base64" not in result


def test_process_job_keeps_react_role_with_incidental_php_mention(api, monkeypatch):
    api_url, _ = api
    job = {
        **valid_job(),
        "description": "React e TypeScript; integração com serviço legado em PHP.",
    }

    status, result = request(api_url, "/process-job", job)

    assert status == 200
    assert result["passed"] is True
    assert result["match"]["score"] == 88


def test_delivery_callback_marks_job_as_notified_and_deduplicates(api):
    api_url, database = api
    _, result = request(api_url, "/process-job", valid_job())
    job_id = result["job"]["id"]

    status, callback = request(
        api_url,
        "/delivery-status",
        {"job_id": job_id, "status": "sent"},
    )
    assert status == 200
    assert callback["ok"] is True
    assert database.was_notified(job_id)

    status, duplicate = request(api_url, "/process-job", valid_job())
    assert status == 200
    assert duplicate["duplicate"] is True
    assert "pdf_base64" not in duplicate


def test_process_job_requires_valid_token_and_single_job(api):
    api_url, _ = api

    status, unauthorized = request(api_url, "/process-job", valid_job(), "bad")
    assert status == 401
    assert unauthorized["error"] == "unauthorized"

    status, invalid = request(api_url, "/process-job", {"jobs": [valid_job()]})
    assert status == 400
    assert invalid["error"] == "invalid_request_body"


def test_search_jobs_route_is_not_exposed(api):
    api_url, _ = api

    status, result = request(api_url, "/search-jobs", {}, "bad")

    assert status == 404
    assert result["error"] == "not_found"


def test_rejected_jobs_history_requires_token_and_returns_match_details(
    api, monkeypatch
):
    api_url, database = api

    async def reject_job(*args):
        return MatchResult(
            score=54,
            profile="frontend_pleno",
            reason="Pouca experiência com React.",
            passed=False,
        )

    monkeypatch.setattr("collector.n8n_webhook.score_job", reject_job)
    status, processed = request(api_url, "/process-job", valid_job())
    assert status == 200
    assert processed["passed"] is False

    status, unauthorized = get_request(api_url, "/rejected-jobs", "bad")
    assert status == 401
    assert unauthorized["error"] == "unauthorized"

    status, history = get_request(api_url, "/rejected-jobs?limit=10")
    assert status == 200
    assert history["count"] == 1
    assert history["minimum_score"] == 70
    assert history["jobs"][0]["score"] == 54
    assert history["jobs"][0]["reason"] == "Pouca experiência com React."
    assert database.has_job(processed["job"]["id"])
