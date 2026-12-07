import asyncio
import json

import httpx
import pytest

from models import JobPosting, MatchResult
from matcher.scorer import _heuristic_score, _llm_score


def job(title: str, description: str) -> JobPosting:
    return JobPosting(
        id="job-1",
        title=title,
        company="Empresa",
        source="Greenhouse",
        url="https://example.com/job",
        description=description,
    )


RESUME = {
    "skills": {
        "frontend_core": ["React.js", "TypeScript", "JavaScript"],
        "backend_junior": ["Python", "APIs RESTful"],
        "ai_and_automation": [
            "Engenharia de Prompt",
            "CrewAI (Orquestração de Agentes)",
            "MCP (Model Context Protocol em Python)",
            "n8n",
            "Make",
        ],
    }
}


def test_frontend_role_matches_pleno_profile():
    score, profile, _ = _heuristic_score(
        job("Frontend Developer Pleno", "React.js, TypeScript, JavaScript and testing"),
        RESUME,
    )
    assert profile == "frontend_pleno"
    assert score >= 75


def test_frontend_post_matches_react_rest_and_general_testing_terms():
    score, profile, reason = _heuristic_score(
        job(
            "Desenvolvedor Frontend Pleno",
            "React, TypeScript, testes e APIs REST.",
        ),
        {
            "skills": {
                "frontend_core": [
                    "React.js",
                    "TypeScript",
                    "Testes unitários, integração, interface/E2E e snapshot tests (Jest)",
                ],
                "backend_junior": ["APIs RESTful"],
            }
        },
    )

    assert profile == "frontend_pleno"
    assert score >= 75
    assert "react.js" in reason
    assert "apis restful" in reason


def test_llm_cannot_downgrade_qualifying_react_frontend_baseline(monkeypatch):
    baseline = MatchResult(
        score=85,
        profile="frontend_pleno",
        reason="Aderência frontend confirmada",
        passed=True,
    )
    llm_response = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "score": 70,
                            "profile": "frontend_pleno",
                            "reason": "Aderência moderada",
                            "passed": False,
                        }
                    )
                }
            }
        ]
    }
    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=llm_response)
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "matcher.scorer.httpx.AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    result = asyncio.run(
        _llm_score(
            job("Desenvolvedor Frontend Pleno", "React, TypeScript, testes e APIs REST."),
            RESUME,
            baseline,
        )
    )

    assert result.score == 85
    assert result.passed is True


def test_fullstack_role_with_senior_backend_is_penalized():
    score, profile, _ = _heuristic_score(
        job(
            "Senior Fullstack Engineer",
            "React and distributed systems, Kafka, complex microservices, high scale",
        ),
        RESUME,
    )
    assert profile == "frontend_pleno"
    assert score == 0


def test_ai_automation_is_an_independent_track_and_classical_ml_is_rejected():
    ai_score, ai_profile, _ = _heuristic_score(
        job("Frontend Developer", "React, chatbot interface, LLM and prompt engineering"),
        RESUME,
    )
    ml_score, _, _ = _heuristic_score(
        job("AI Engineer", "Train models from scratch with PyTorch and deep learning"),
        RESUME,
    )
    assert ai_score >= 70
    assert ai_profile == "ai_automation"
    assert ml_score < 50


def test_ai_bonus_does_not_override_heavy_backend_penalty():
    score, profile, _ = _heuristic_score(
        job(
            "Senior Fullstack Engineer",
            "React, distributed systems, Kafka, complex microservices, high scale, "
            "LLM and prompt engineering",
        ),
        RESUME,
    )

    assert profile == "frontend_pleno"
    assert score == 0


def test_ai_automation_roles_use_resume_skills_without_requiring_react():
    score, profile, reason = _heuristic_score(
        job(
            "AI Engineer Junior",
            "LLM integration and prompt engineering via n8n.",
        ),
        RESUME,
    )

    assert profile == "ai_automation"
    assert score >= 70
    assert "trilha técnica de automação de IA" in reason


def test_angular_or_vue_without_react_is_strongly_penalized():
    for framework in ("Angular", "AngularJS", "Vue.js", "VueJS"):
        score, profile, reason = _heuristic_score(
            job(
                "Desenvolvedor Frontend Pleno",
                f"{framework}, TypeScript, JavaScript e testes.",
            ),
            RESUME,
        )

        assert profile == "frontend_pleno"
        assert score == 0
        assert "fora das trilhas" in reason


def test_react_with_angular_or_vue_stays_eligible():
    score, _, reason = _heuristic_score(
        job(
            "Desenvolvedor Frontend Pleno",
            "React, Vue.js, TypeScript, JavaScript e testes.",
        ),
        RESUME,
    )

    assert score >= 75
    assert "sem React" not in reason


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Desenvolvedor Frontend Pleno", "Angular, TypeScript e JavaScript."),
        ("Desenvolvedor Frontend Pleno", "Vue.js, TypeScript e JavaScript."),
        ("Desenvolvedor Backend PHP", "PHP, Laravel, APIs REST e MySQL."),
    ],
)
def test_angular_vue_or_php_without_react_has_maximum_score_59(title, description):
    score, _, reason = _heuristic_score(job(title, description), RESUME)

    assert score == 0
    assert "fora das trilhas" in reason


def test_php_focused_role_with_react_is_not_capped():
    score, _, reason = _heuristic_score(
        job(
            "Desenvolvedor Frontend Pleno",
            "React, TypeScript, PHP e Laravel.",
        ),
        RESUME,
    )

    assert score >= 70
    assert "sem React" not in reason
