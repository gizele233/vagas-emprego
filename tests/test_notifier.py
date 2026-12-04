from models import JobPosting, MatchResult, TailoredResume
from notifier.telegram import (
    _contract_label,
    _seniority_label,
    format_message,
)


def make_job(
    *,
    title: str = "Desenvolvedor Frontend Pleno",
    company: str = "Empresa Exemplo",
    employment_type: str = "CLT",
    description: str = "Desenvolvimento com React.",
    url: str = "https://example.com/vaga",
) -> JobPosting:
    return JobPosting(
        id="job-1",
        source="LinkedIn",
        title=title,
        company=company,
        url=url,
        description=description,
        employment_type=employment_type,
    )


def make_match() -> MatchResult:
    return MatchResult(
        score=88,
        profile="frontend_pleno",
        reason="Aderência às competências.",
        passed=True,
    )


def make_tailored_resume() -> TailoredResume:
    return TailoredResume(
        target_role="Desenvolvedor Frontend Pleno",
        tailored_summary="Resumo",
        skill_groups=[],
        experiences=[],
        projects=[],
        education=[],
        certifications_and_courses=[],
        adaptations=[],
        application_notes={},
    )


def test_format_message_contains_standardized_job_details():
    message = format_message(make_job(), make_match(), make_tailored_resume())

    assert "<b>Vaga: Desenvolvedor Frontend Pleno</b>" in message
    assert "Empresa: Empresa Exemplo" in message
    assert "Aderência: <b>88/100</b>" in message
    assert "Contrato: CLT" in message
    assert "Senioridade buscada: Pleno" in message
    assert '<a href="https://example.com/vaga">Link para inscrição</a>' in message


def test_contract_label_only_reports_explicit_clt_or_pj():
    assert _contract_label("CLT - tempo integral") == "CLT"
    assert _contract_label("Pessoa Jurídica (PJ)") == "PJ"
    assert _contract_label("CLT ou PJ") == "CLT / PJ"
    assert _contract_label("Full-time") == "Não informado"
    assert _contract_label("") == "Não informado"


def test_contract_label_detects_clt_or_pj_from_description():
    assert _contract_label(
        "Full-time",
        "Modelo de contratação: CLT.",
    ) == "CLT"
    assert _contract_label(
        "",
        "Regime de contratação PJ (Pessoa Jurídica).",
    ) == "PJ"
    assert _contract_label(
        "",
        "Contratação CLT ou PJ.",
    ) == "CLT / PJ"
    assert _contract_label(
        "",
        "Atendimento a clientes PJ e empresas.",
    ) == "Não informado"


def test_message_detects_contract_type_from_vacancy_description():
    job = make_job(
        employment_type="Full-time",
        description="Desenvolvimento com React. Regime de contratação: PJ.",
    )

    message = format_message(job, make_match(), make_tailored_resume())

    assert "Contrato: PJ" in message


def test_seniority_uses_title_before_other_description_mentions():
    assert _seniority_label(
        "Frontend Pleno",
        "Você colaborará com profissionais júnior e sênior.",
    ) == "Pleno"
    assert _seniority_label(
        "Frontend Developer",
        "Vaga para nível Júnior ou Pleno.",
    ) == "Júnior / Pleno"
    assert _seniority_label("Frontend Developer", "React e TypeScript.") == (
        "Não informado"
    )


def test_message_escapes_html_in_text_and_link():
    job = make_job(
        title="Frontend <Pleno>",
        company="Empresa & Filhos",
        url="https://example.com/?a=1&b=2",
    )

    message = format_message(job, make_match(), make_tailored_resume())

    assert "Frontend &lt;Pleno&gt;" in message
    assert "Empresa &amp; Filhos" in message
    assert "a=1&amp;b=2" in message
