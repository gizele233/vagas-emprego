import pytest

from matcher.eligibility import evaluate_job_eligibility
from models import JobPosting


def job(title: str, description: str = "", source: str = "Greenhouse") -> JobPosting:
    return JobPosting(
        id="eligibility-test",
        title=title,
        company="Empresa",
        source=source,
        url="https://example.com/job",
        description=description,
    )


@pytest.mark.parametrize(
    ("title", "description", "expected_track"),
    [
        (
            "Desenvolvedora Frontend Pleno",
            "React, TypeScript e construção de interfaces web.",
            "frontend",
        ),
        (
            "Frontend Developer",
            "Next.js, React, TypeScript and responsive web interfaces.",
            "frontend",
        ),
        (
            "Full Stack Developer Mid-level",
            "React, Python, FastAPI and REST APIs.",
            "fullstack",
        ),
        (
            "Fullstack Developer Associate",
            "React, Node.js, Express and PostgreSQL.",
            "fullstack",
        ),
        (
            "Backend Pleno com IA",
            "Desenvolver integrações de APIs com LLMs, agentes e automações n8n.",
            "ai_automation",
        ),
        (
            "AI Automation Engineer",
            "Build agents with CrewAI, MCP and Python integrations.",
            "ai_automation",
        ),
    ],
)
def test_eligible_tracks(title, description, expected_track):
    decision = evaluate_job_eligibility(job(title, description))

    assert decision.eligible is True
    assert decision.track == expected_track


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Frontend Developer", "Angular and TypeScript interfaces."),
        ("Frontend Developer", "React is a nice to have; Angular is required."),
        ("Frontend Developer", "Vue.js is the primary UI framework."),
        ("Full Stack Developer", "React, Java, Spring Boot and SQL."),
        ("Fullstack Engineer", "React and PHP are required; no Python or Node.js."),
        ("Backend Developer", "Python, APIs and SQL, without AI automation."),
        ("AI Sales Executive", "Sell LLM subscriptions to enterprise customers."),
        ("AI Product Manager", "Manage the roadmap for generative AI products."),
    ],
)
def test_jobs_outside_the_three_tracks_are_rejected(title, description):
    decision = evaluate_job_eligibility(job(title, description))

    assert decision.eligible is False
    assert decision.track is None


@pytest.mark.parametrize(
    "title",
    [
        "Senior Frontend Developer",
        "Sr. Fullstack Engineer",
        "Staff Software Engineer",
        "Principal Developer",
        "Lead Frontend Engineer",
        "Tech Lead Fullstack",
        "Head of Automation",
        "AI Manager",
        "Diretor de Engenharia",
        "AI Specialist",
        "Software Architect",
        "Estágio em Automação de IA",
        "AI Engineering Intern",
    ],
)
def test_seniority_exclusions_apply_to_every_track(title):
    decision = evaluate_job_eligibility(
        job(title, "React, Python, LLM integrations and n8n automation.")
    )

    assert decision.eligible is False
    assert "senioridade excluída" in decision.reason or "estágio" in decision.reason


def test_internships_require_explicit_configuration():
    internship = job(
        "AI Automation Intern",
        "Implementar agentes com Python, APIs de LLM e n8n.",
    )

    assert evaluate_job_eligibility(internship).eligible is False
    decision = evaluate_job_eligibility(internship, allow_internships=True)
    assert decision.eligible is True
    assert decision.track == "ai_automation"


def test_senior_experience_requirement_is_rejected():
    decision = evaluate_job_eligibility(
        job(
            "Fullstack Developer",
            "<h3>Requirements</h3><ul><li>React and Python</li>"
            "<li>5+ years of professional experience required.</li></ul>",
        )
    )

    assert decision.eligible is False
    assert "5+ anos" in decision.reason


def test_senior_mentions_in_company_culture_do_not_disqualify():
    decision = evaluate_job_eligibility(
        job(
            "Frontend Developer",
            "<h3>About the company</h3><p>Collaborate with senior engineers.</p>"
            "<h3>Requirements</h3><p>React and TypeScript.</p>",
        )
    )

    assert decision.eligible is True
    assert decision.track == "frontend"


@pytest.mark.parametrize(
    ("title", "description", "expected_track"),
    [
        (
            "Desenvolvedor React Pleno",
            "ReactJS, TypeScript e testes automatizados.",
            "frontend",
        ),
        (
            "Next.js Developer Jr",
            "Construção de aplicações web com NextJS e TypeScript.",
            "frontend",
        ),
        (
            "Desenvolvedor Web Pleno",
            "Interfaces responsivas com React e consumo de APIs REST.",
            "frontend",
        ),
        (
            "Desenvolvedor React e Node.js",
            "Desenvolvimento de interfaces React e APIs em NodeJS/NestJS.",
            "fullstack",
        ),
        (
            "Desenvolvedor de Software Pleno",
            "Atuação fullstack com React no frontend e FastAPI em Python no backend.",
            "fullstack",
        ),
        (
            "Analista de Automação e I.A.",
            "Criar automações e fluxos com n8n, Make e integrações de APIs.",
            "ai_automation",
        ),
        (
            "Desenvolvedor de Agentes de IA",
            "Construir workflows multiagente com LangChain, RAG e NodeJS.",
            "ai_automation",
        ),
    ],
)
def test_additional_eligible_track_variants(title, description, expected_track):
    decision = evaluate_job_eligibility(job(title, description))

    assert decision.eligible is True
    assert decision.track == expected_track


@pytest.mark.parametrize(
    ("title", "description"),
    [
        (
            "Desenvolvedor Backend Java",
            "<h3>Requisitos</h3><p>APIs REST em Java e Spring Boot.</p>"
            "<h3>Sobre a empresa</h3><p>Somos uma startup de inteligência artificial.</p>",
        ),
        (
            "Desenvolvedor Frontend Angular",
            "Angular, TypeScript e APIs REST. Incentivamos o uso de ferramentas de IA no dia a dia.",
        ),
        (
            "Backend Java Developer",
            "Build Java APIs to make payments faster.",
        ),
        (
            "Desenvolvedor Fullstack",
            "React, C#, .NET e SQL. Python é diferencial.",
        ),
        (
            "Desenvolvedor Fullstack",
            "React, Ruby on Rails e PostgreSQL.",
        ),
        (
            "Frontend Mobile Developer",
            "Desenvolvimento de aplicativos mobile nativos com React Native, Android e iOS.",
        ),
        (
            "Analista de Pré-vendas IA",
            "Demonstrações comerciais de automações e chatbots com n8n.",
        ),
        (
            "Líder Técnico de Frontend",
            "React, TypeScript e liderança de equipe.",
        ),
    ],
)
def test_false_positives_and_non_eligible_variants_are_rejected(title, description):
    decision = evaluate_job_eligibility(job(title, description))

    assert decision.eligible is False
    assert decision.track is None


@pytest.mark.parametrize(
    "description",
    [
        "<h3>Qualificações</h3><p>React e Python. 5+ anos de experiência em desenvolvimento web.</p>",
        "<h3>Experiência necessária</h3><p>React, TypeScript e mínimo de 5 anos de experiência.</p>",
        "<h3>Requisitos</h3><p>Perfil sênior com React e Node.js.</p>",
    ],
)
def test_portuguese_senior_requirements_are_rejected(description):
    decision = evaluate_job_eligibility(job("Desenvolvedor Fullstack", description))

    assert decision.eligible is False


def test_experience_range_starting_below_five_and_culture_sections_stay_eligible():
    decision = evaluate_job_eligibility(
        job(
            "Desenvolvedor Fullstack Pleno",
            "<h3>Requisitos</h3><p>React, Python e 3 a 5 anos de experiência.</p>"
            "<h3>Benefícios</h3><p>Colaboração direta com arquitetos e engenheiros sêniores.</p>"
            "<h3>Sobre nós</h3><p>Nossos líderes apoiam seu crescimento.</p>",
        )
    )

    assert decision.eligible is True
    assert decision.track == "fullstack"
