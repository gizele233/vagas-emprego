import asyncio
from datetime import datetime, timezone

import pytest

from collector.base import (
    is_excluded_seniority_title,
    is_mobile_focused_job,
    is_php_focused_job,
    is_within_recent_hours,
    is_within_recent_days,
    requires_english,
)
from collector.runner import collect_all, collect_all_with_errors, filter_search_jobs
from models import JobPosting


def make_job(
    job_id: str,
    title: str,
    work_model: str,
    description: str = "",
    source: str = "Greenhouse",
) -> JobPosting:
    return JobPosting(
        id=job_id,
        title=title,
        company="Empresa",
        source=source,
        url=f"https://example.com/{job_id}",
        description=description,
        work_model=work_model,
    )


def test_search_filter_matches_keywords_and_remote_synonyms_and_deduplicates():
    remote = make_job("remote", "Frontend Developer", "Remote")
    hybrid = make_job("hybrid", "Desenvolvedora Frontend", "Híbrido")

    results = filter_search_jobs(
        [remote, remote.model_copy(), hybrid],
        {
            "search_keywords": ["frontend"],
            "work_model": ["Remoto"],
        },
    )

    assert [job.id for job in results] == ["remote"]


def test_search_filter_can_include_hybrid_roles():
    job = make_job("hybrid", "Desenvolvedora Frontend", "Híbrido")

    results = filter_search_jobs(
        [job],
        {
            "search_keywords": ["desenvolvedora frontend"],
            "work_model": ["Remoto", "Híbrido"],
        },
    )

    assert results == [job]


def test_search_filter_matches_job_title_variants():
    job = make_job("frontend-engineer", "Frontend Engineer", "Remoto")

    results = filter_search_jobs(
        [job],
        {
            "search_keywords": ["desenvolvedor frontend", "frontend developer"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [job]


def test_search_filter_excludes_jobs_older_than_two_weeks_and_keeps_unknown_dates():
    old_job = make_job(
        "old-job",
        "Frontend Developer",
        "Remoto",
        "React, TypeScript.",
    ).model_copy(update={"posted_at": "3 weeks ago"})
    undated_job = make_job(
        "undated-job",
        "Frontend Developer",
        "Remoto",
        "React, TypeScript.",
    )

    results = filter_search_jobs(
        [old_job, undated_job],
        {
            "search_keywords": ["frontend developer"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [undated_job]


def test_search_filter_keeps_php_job_for_matcher_framework_scoring():
    job = make_job(
        "php-frontend",
        "Frontend Developer",
        "Remoto",
        "PHP obrigatório e desenvolvimento com Laravel.",
    )

    results = filter_search_jobs(
        [job],
        {
            "search_keywords": ["frontend developer"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [job]


def test_search_filter_excludes_jobs_requiring_english():
    required = make_job(
        "english-required",
        "Frontend Developer",
        "Remoto",
        "Inglês avançado obrigatório para comunicação diária.",
    )
    optional = make_job(
        "english-optional",
        "Frontend Developer",
        "Remoto",
        "Inglês é desejável, mas não obrigatório.",
    )
    explicitly_not_required = make_job(
        "english-not-required",
        "Frontend Developer",
        "Remoto",
        "Inglês não é obrigatório para esta posição.",
    )

    results = filter_search_jobs(
        [required, optional, explicitly_not_required],
        {
            "search_keywords": ["frontend developer"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [optional, explicitly_not_required]


@pytest.mark.parametrize(
    "title",
    [
        "Especialista Frontend",
        "Frontend Specialist",
        "Gestor de Engenharia",
        "Gerente de Tecnologia",
        "Engineering Manager",
        "Tech Lead Frontend",
        "Technical Lead, Software",
        "Frontend Lead",
        "Líder Técnico de Frontend",
    ],
)
def test_search_filter_excludes_specialist_manager_and_tech_lead_titles(title):
    excluded = make_job("excluded-title", title, "Remoto")
    regular = make_job(
        "regular-title",
        "Desenvolvedor Frontend Pleno",
        "Remoto",
        "Trabalhar em conjunto com tech leads e gestores.",
    )

    results = filter_search_jobs(
        [excluded, regular],
        {
            "search_keywords": ["frontend"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [regular]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Especialista Frontend", True),
        ("Engineering Manager", True),
        ("Senior Frontend Developer", True),
        ("Desenvolvedor Frontend Sênior", True),
        ("Sr. Frontend Engineer", True),
        ("Tech Lead Frontend", True),
        ("Frontend Lead", True),
        ("Desenvolvedor Frontend Pleno", False),
        ("Frontend Developer", False),
    ],
)
def test_excluded_seniority_title_detection(title, expected):
    assert is_excluded_seniority_title(title) is expected


@pytest.mark.parametrize(
    "title",
    [
        "Desenvolvedor Mobile",
        "Frontend Developer - Android",
        "iOS Developer",
        "React Native Developer",
        "Flutter Developer",
        "Desenvolvedor de Aplicativos",
    ],
)
def test_search_filter_excludes_mobile_titles(title):
    mobile = make_job("mobile-title", title, "Remoto")
    web = make_job("web-title", "Desenvolvedor Frontend", "Remoto")

    results = filter_search_jobs(
        [mobile, web],
        {
            "search_keywords": ["frontend", "mobile", "android", "ios", "flutter"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [web]


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Frontend Developer", "Desenvolver app mobile com React Native.", True),
        ("Frontend Developer", "Desenvolvimento de aplicativos nativos para iOS.", True),
        ("Frontend Developer", "Desenvolver site responsivo para mobile web.", False),
        ("Frontend Developer", "Interface web mobile-first e responsiva.", False),
        ("Frontend Developer", "Colaboração com a equipe mobile.", False),
        ("Frontend Developer", "React, HTML, CSS e JavaScript para navegador.", False),
        ("Mobile Web Developer", "HTML, CSS e JavaScript para navegador.", False),
    ],
)
def test_mobile_focused_job_detection(title, description, expected):
    assert is_mobile_focused_job(title, description) is expected


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Desenvolvedor PHP", "Laravel e APIs REST.", True),
        ("Backend Developer", "Experiência necessária com PHP e Laravel.", True),
        ("Frontend React Developer", "Integração com serviço legado escrito em PHP.", False),
        ("Frontend React Developer", "PHP é diferencial, não obrigatório.", False),
        ("Frontend React Developer", "React, TypeScript e APIs REST.", False),
    ],
)
def test_php_focused_job_detection(title, description, expected):
    assert is_php_focused_job(title, description) is expected


@pytest.mark.parametrize(
    ("posted_at", "expected"),
    [
        ("2 days ago", True),
        ("2 weeks ago", True),
        ("3 weeks ago", False),
        ("há 14 dias", True),
        ("há 15 dias", False),
        ("há mais de 2 semanas", False),
        ("2026-11-19", True),
        ("2026-11-18", False),
        ("unknown publication date", True),
        ("2026-13-40", True),
        (None, True),
    ],
)
def test_recent_job_date_filter(posted_at, expected):
    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)

    assert is_within_recent_days(posted_at, now=now) is expected


@pytest.mark.parametrize(
    ("posted_at", "expected"),
    [
        (None, True),
        ("", True),
        ("2026-12-04", True),
        ("2026-12-03", True),
        ("2026-12-03T11:55:00Z", True),
        ("2026-12-03T11:54:59Z", False),
        ("2026-12-04T11:00:00", True),
        ("2026-12-04T12:05:00Z", True),
        ("2026-12-04T12:05:01Z", False),
        ("date unavailable", True),
    ],
)
def test_recent_24_hour_filter_handles_precision_and_clock_skew(posted_at, expected):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)

    assert is_within_recent_hours(posted_at, now=now) is expected


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Inglês avançado obrigatório.", True),
        ("É necessário inglês fluente para comunicação diária.", True),
        ("A vaga requer inglês.", True),
        ("Must be fluent in English.", True),
        ("English proficiency is required.", True),
        ("Inglês é diferencial.", False),
        ("English is nice to have.", False),
        ("English is not required.", False),
        ("Inglês não é obrigatório.", False),
    ],
)
def test_english_requirement_detection(description, expected):
    assert requires_english(description) is expected


def test_runner_separates_frequent_sources_from_jobspy(monkeypatch):
    github_job = make_job(
        "github-job", "Frontend React", "Remoto", source="GitHub"
    )
    ats_job = make_job(
        "greenhouse-job", "Frontend React", "Remoto", source="Greenhouse"
    )
    indeed_job = make_job(
        "indeed-job", "Frontend React", "Remoto", source="Indeed"
    )
    captured: list[tuple[str, object]] = []

    async def collect_github(repositories, max_age_hours):
        captured.append(("github", (repositories, max_age_hours)))
        return [github_job]

    async def collect_greenhouse(companies, max_age_hours):
        captured.append(("greenhouse", (companies, max_age_hours)))
        return [ats_job]

    async def collect_jobspy(config):
        captured.append(("jobspy", config))
        return [indeed_job]

    monkeypatch.setattr("collector.runner.collect_github", collect_github)
    monkeypatch.setattr("collector.runner.collect_greenhouse", collect_greenhouse)
    monkeypatch.setattr("collector.runner.collect_jobspy", collect_jobspy)
    config = {
        "max_age_hours": 24,
        "search_keywords": ["frontend"],
        "github": {"repositories": ["frontendbr/vagas"]},
        "ats": {"greenhouse": [{"board_token": "example"}]},
        "jobspy": {"terms": ["Frontend"], "enabled": True},
    }

    frequent, frequent_errors = asyncio.run(
        collect_all_with_errors(config, "frequent")
    )
    jobspy, jobspy_errors = asyncio.run(collect_all_with_errors(config, "jobspy"))

    assert frequent == [github_job, ats_job]
    assert frequent_errors == []
    assert jobspy == [indeed_job]
    assert jobspy_errors == []
    assert {name for name, _ in captured} == {"github", "greenhouse", "jobspy"}
