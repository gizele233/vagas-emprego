import asyncio
from datetime import datetime, timezone

import pytest

from collector.base import (
    is_brazil_eligible_job,
    is_excluded_seniority_title,
    is_english_description,
    is_mobile_focused_job,
    is_php_focused_job,
    is_within_recent_hours,
    is_within_recent_days,
    requires_english,
)
from collector.runner import (
    collect_all,
    collect_all_with_errors,
    filter_search_jobs,
)
from models import JobPosting


def make_job(
    job_id: str,
    title: str,
    work_model: str,
    description: str = "",
    source: str = "Greenhouse",
    location: str = "Brasil",
) -> JobPosting:
    return JobPosting(
        id=job_id,
        title=title,
        company="Empresa",
        source=source,
        url=f"https://example.com/{job_id}",
        description=description,
        location=location,
        work_model=work_model,
    )


@pytest.mark.parametrize(
    "location",
    [
        "São Paulo, Brasil",
        "Rio de Janeiro, Brazil",
        "Belo Horizonte",
        "Curitiba",
        "Porto Alegre",
        "Florianópolis",
        "Recife",
        "Campinas",
        "Remote, LATAM",
        "Anywhere",
    ],
)
def test_geographic_filter_accepts_brazil_and_latam_locations(location):
    job = make_job("br-role", "Frontend Developer", "Remoto", location=location)

    assert is_brazil_eligible_job(job) is True


@pytest.mark.parametrize(
    ("location", "description"),
    [
        ("US only", "Remote role"),
        ("US-only", "Remote role"),
        ("Remote", "United States only"),
        ("Remote", "Must be authorized to work in the US."),
        ("Remote", "Candidates must reside in the United States."),
        ("EU only", "Remote role"),
        ("UK only", "Remote role"),
        ("Canada only", "Remote role"),
        ("EMEA", "Remote role"),
        ("Remote", "Only open to candidates located in the United States."),
        ("Remote", "Anywhere in the US; must be authorized to work there."),
        ("Remote", "Must be authorized to work in the EU."),
        ("United States", "Remote role"),
        ("", "Must be authorized to work in the US."),
    ],
)
def test_geographic_filter_rejects_exclusive_foreign_locations(location, description):
    job = make_job(
        "foreign-role",
        "Frontend Developer",
        "Remoto",
        description=description,
        location=location,
    )

    assert is_brazil_eligible_job(job) is False


def test_geographic_filter_uses_title_and_description_and_native_sources():
    latam_description = make_job(
        "latam-description",
        "Frontend Developer, Brazil or LATAM",
        "Remoto",
        location="Remote",
    )
    brazilian_source = make_job(
        "gupy-job",
        "Desenvolvedora Frontend",
        "Remoto",
        source="Gupy",
        location="",
    )
    programathor_source = make_job(
        "programathor-job",
        "Desenvolvedora Frontend",
        "Remoto",
        source="Programathor",
        location="",
    )
    remotar_source = make_job(
        "remotar-job",
        "Desenvolvedora Frontend",
        "Remoto",
        source="Remotar",
        location="",
    )
    github_brazil = make_job(
        "github-br-job",
        "Desenvolvedora Frontend",
        "Remoto",
        source="GitHub",
        location="",
    ).model_copy(update={"company": "frontendbr/vagas"})
    github_brasil = github_brazil.model_copy(
        update={"id": "github-brasil-job", "company": "react-brasil/vagas"}
    )

    assert is_brazil_eligible_job(latam_description) is True
    assert is_brazil_eligible_job(brazilian_source) is True
    assert is_brazil_eligible_job(programathor_source) is True
    assert is_brazil_eligible_job(remotar_source) is True
    assert is_brazil_eligible_job(github_brazil) is True
    assert is_brazil_eligible_job(github_brasil) is True


def test_search_filter_drops_jobs_without_brazil_eligibility():
    eligible = make_job(
        "brazil-eligible",
        "Frontend Developer",
        "Remoto",
        description="React, TypeScript e interfaces para equipes LATAM.",
        location="Remote, LATAM",
    )
    foreign = make_job(
        "us-only",
        "Frontend Developer",
        "Remoto",
        description="Must be authorized to work in the US.",
        location="Remote",
    )

    results = filter_search_jobs(
        [eligible, foreign],
        {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
    )

    assert [job.id for job in results] == ["brazil-eligible"]


def test_search_filter_keeps_job_when_location_is_missing():
    job = make_job(
        "unknown-location",
        "Frontend Developer",
        "Remoto",
        description="React, TypeScript e APIs REST.",
        location="",
    )

    results = filter_search_jobs(
        [job],
        {"search_keywords": ["frontend"], "work_model": ["Remoto"]},
    )

    assert results == [job]


@pytest.mark.parametrize(
    "location",
    ["Remoto", "Remote", "100% Remoto", "Híbrido", "Não informado"],
)
def test_search_filter_keeps_job_when_location_only_states_work_model(location):
    job = make_job(
        "work-model-only-location",
        "Desenvolvedor Backend Pleno com IA",
        "Remoto",
        description="Python, APIs REST, integração de LLMs e agentes com IA.",
        source="LinkedIn",
        location=location,
    )

    results = filter_search_jobs(
        [job],
        {"work_model": ["Remoto"]},
    )

    assert results == [job]


def test_geographic_filter_rejects_english_remote_job_without_brazil_eligibility():
    english_remote = make_job(
        "en-remote",
        "Frontend Developer",
        "Remoto",
        description="We are looking for a developer to build web apps with React and TypeScript.",
        source="LinkedIn",
        location="Remote",
    )

    assert is_brazil_eligible_job(english_remote) is False


def test_search_filter_matches_keywords_and_remote_synonyms_and_deduplicates():
    remote = make_job(
        "remote", "Frontend Developer", "Remote", "React e TypeScript."
    )
    hybrid = make_job(
        "hybrid", "Desenvolvedora Frontend", "Híbrido", "React e TypeScript."
    )

    results = filter_search_jobs(
        [remote, remote.model_copy(), hybrid],
        {
            "search_keywords": ["frontend"],
            "work_model": ["Remoto"],
        },
    )

    assert [job.id for job in results] == ["remote"]


def test_search_filter_can_include_hybrid_roles():
    job = make_job(
        "hybrid", "Desenvolvedora Frontend", "Híbrido", "React e TypeScript."
    )

    results = filter_search_jobs(
        [job],
        {
            "search_keywords": ["desenvolvedora frontend"],
            "work_model": ["Remoto", "Híbrido"],
        },
    )

    assert results == [job]


def test_search_filter_matches_job_title_variants():
    job = make_job(
        "frontend-engineer", "Frontend Engineer", "Remoto", "React e TypeScript."
    )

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


def test_search_filter_rejects_frontend_without_react_even_with_php():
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

    assert results == []


def test_search_filter_excludes_jobs_requiring_english():
    required = make_job(
        "english-required",
        "Frontend Developer",
        "Remoto",
        "React. Inglês avançado obrigatório para comunicação diária.",
    )
    optional = make_job(
        "english-optional",
        "Frontend Developer",
        "Remoto",
        "React. Inglês é desejável, mas não obrigatório.",
    )
    explicitly_not_required = make_job(
        "english-not-required",
        "Frontend Developer",
        "Remoto",
        "React. Inglês não é obrigatório para esta posição.",
    )

    results = filter_search_jobs(
        [required, optional, explicitly_not_required],
        {
            "search_keywords": ["frontend developer"],
            "work_model": ["Remoto"],
        },
    )

    assert results == [optional, explicitly_not_required]


def test_search_filter_excludes_english_descriptions_but_keeps_portuguese_technical_text():
    english = make_job(
        "english-description",
        "Frontend Developer",
        "Remoto",
        "We are looking for a frontend developer to join our team. "
        "You will build accessible interfaces with React and TypeScript, "
        "collaborate with product designers, and improve the user experience.",
    )
    portuguese = make_job(
        "portuguese-description",
        "Desenvolvedora Frontend",
        "Remoto",
        "Buscamos pessoa desenvolvedora para criar interfaces acessíveis com "
        "React e TypeScript, colaborar com designers de produto e melhorar "
        "a experiência de quem usa nossa plataforma.",
    )

    results = filter_search_jobs(
        [english, portuguese],
        {
            "search_keywords": ["frontend"],
            "work_model": ["Remoto"],
        },
    )

    assert [job.id for job in results] == ["portuguese-description"]
    assert is_english_description(english.description) is True
    assert is_english_description(portuguese.description) is False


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
        "React e TypeScript. Trabalhar em conjunto com tech leads e gestores.",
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
        ("Staff Frontend Engineer", True),
        ("Principal Software Engineer", True),
        ("Head of Engineering", True),
        ("Diretor de Tecnologia", True),
        ("Arquiteto de Software", True),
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
    web = make_job(
        "web-title", "Desenvolvedor Frontend", "Remoto", "React e TypeScript."
    )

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


def test_new_collectors_are_registered_and_fail_independently(monkeypatch):
    collected = []
    workable_job = make_job("workable", "Frontend React", "Remoto", source="Workable")
    smartrecruiters_job = make_job(
        "smartrecruiters", "Frontend React", "Remoto", source="SmartRecruiters"
    )
    remotar_job = make_job("remotar", "Frontend React", "Remoto", source="Remotar")

    async def collect_workable(configs, max_age_hours):
        collected.append(("Workable", configs, max_age_hours))
        return [workable_job]

    async def collect_smartrecruiters(configs, max_age_hours):
        collected.append(("SmartRecruiters", configs, max_age_hours))
        return [smartrecruiters_job]

    async def collect_programathor(search_terms, max_age_hours, max_pages):
        collected.append(("Programathor", search_terms, max_age_hours, max_pages))
        raise RuntimeError("ProgramaThor unavailable")

    async def collect_remotar(search_terms, max_age_hours, max_pages):
        collected.append(("Remotar", search_terms, max_age_hours, max_pages))
        return [remotar_job]

    monkeypatch.setattr("collector.runner.collect_workable", collect_workable)
    monkeypatch.setattr(
        "collector.runner.collect_smartrecruiters", collect_smartrecruiters
    )
    monkeypatch.setattr("collector.runner.collect_programathor", collect_programathor)
    monkeypatch.setattr("collector.runner.collect_remotar", collect_remotar)
    config = {
        "max_age_hours": 24,
        "search_keywords": ["frontend"],
        "ats": {
            "workable": ["workable-account"],
            "smartrecruiters": ["smartrecruiters-company"],
        },
        "portals": {
            "programathor": {"enabled": True, "max_pages": 1},
            "remotar": {"enabled": True, "max_pages": 2},
        },
    }

    jobs, failed_sources = asyncio.run(collect_all_with_errors(config))

    assert {job.source for job in jobs} == {
        "Workable",
        "SmartRecruiters",
        "Remotar",
    }
    assert failed_sources == ["Programathor"]
    assert ("Workable", ["workable-account"], 24) in collected
    assert ("SmartRecruiters", ["smartrecruiters-company"], 24) in collected
    assert ("Programathor", ["frontend"], 24, 1) in collected
    assert ("Remotar", ["frontend"], 24, 2) in collected


def test_filter_search_jobs_applies_tracks_and_internship_config():
    nextjs_frontend = make_job(
        "nextjs",
        "Desenvolvedor Next.js Pleno",
        "Remoto",
        "Construção de aplicações web com Next.js e TypeScript.",
    )
    fullstack = make_job(
        "fullstack",
        "Desenvolvedor Fullstack",
        "Remoto",
        "React no frontend e FastAPI em Python no backend.",
    )
    ai_automation = make_job(
        "ai",
        "Analista de Automação e IA",
        "Remoto",
        "Construir workflows com n8n, APIs de LLM e agentes em Python.",
    )
    internship = make_job(
        "intern",
        "Estágio em Automação de IA",
        "Remoto",
        "Desenvolver fluxos em n8n e Python com APIs de LLM.",
    )
    rejected_stack = make_job(
        "java-fullstack",
        "Desenvolvedor Fullstack Pleno",
        "Remoto",
        "React, Java e Spring Boot.",
    )

    default_results = filter_search_jobs(
        [nextjs_frontend, fullstack, ai_automation, internship, rejected_stack],
        {"work_model": ["Remoto"]},
    )
    internship_results = filter_search_jobs(
        [internship],
        {"work_model": ["Remoto"], "eligibility": {"allow_internships": True}},
    )

    assert [job.id for job in default_results] == ["nextjs", "fullstack", "ai"]
    assert [job.id for job in internship_results] == ["intern"]
