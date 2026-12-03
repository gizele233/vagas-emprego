import asyncio
import json
from pathlib import Path

import httpx

from models import JobPosting, MatchResult
from tailor.service import tailor_resume


def test_tailoring_preserves_employment_facts_and_cleans_only_target_title():
    resume_path = Path(__file__).parents[1] / "base_resume.json"
    resume = json.loads(resume_path.read_text(encoding="utf-8"))
    job = JobPosting(
        id="job-1",
        title="Frontend Developer Pleno 🚀 [REQ-123]",
        company="Empresa",
        source="Lever",
        url="https://example.com/job",
        description="React.js e TypeScript",
    )
    match = MatchResult(
        score=80,
        profile="frontend_pleno",
        reason="Aderência às competências frontend.",
        passed=True,
    )

    tailored = asyncio.run(tailor_resume(job, match, resume))

    assert tailored.target_role == "Frontend Developer Pleno"
    assert [
        (experience["role"], experience["company"])
        for experience in tailored.experiences
    ] == [
        (experience["role"], experience["company"])
        for experience in resume["experiences"]
    ]


def test_target_headline_removes_company_suffix_from_job_title():
    job = JobPosting(
        id="job-2",
        title="Frontend Engineer na BotCity",
        company="BotCity",
        source="Lever",
        url="https://example.com/job-2",
        description="React.js e TypeScript",
    )
    match = MatchResult(
        score=80,
        profile="frontend_pleno",
        reason="Aderência às competências frontend.",
        passed=True,
    )

    tailored = asyncio.run(tailor_resume(job, match, {"skills": {}}))

    assert tailored.target_role == "Frontend Engineer"


def test_llm_prioritizes_existing_resume_content_without_rewriting_it(monkeypatch):
    base_resume = {
        "skills": {
            "frontend_core": ["React.js", "TypeScript"],
            "frontend_practices": ["Testes", "Acessibilidade"],
            "backend_junior": ["Python"],
            "tools_and_workflow": ["Git"],
        },
        "experiences": [
            {
                "role": "Desenvolvedora de Software",
                "company": "Empresa atual",
                "start_date": "2022",
                "end_date": "Atual",
                "highlights": [
                    {"text": "Bullet existente de backend.", "focus": "backend", "tags": ["python"]},
                    {"text": "Bullet existente de React.", "focus": "frontend", "tags": ["react"]},
                ],
            }
        ],
        "projects": [{"name": "Projeto original", "summary": "Resumo original.", "stack": ["React"]}],
        "summaries": {"frontend_pleno": "Resumo profissional original."},
    }
    ordering = {
        "skill_group_order": [
            "frontend_core",
            "frontend_practices",
            "tools_and_workflow",
            "backend_junior",
        ],
        "skill_item_order": {
            "frontend_core": [1, 0],
            "frontend_practices": [0, 1],
            "tools_and_workflow": [0],
            "backend_junior": [0],
        },
        "experience_highlight_order": {"0": [1, 0]},
        "project_order": [0],
    }
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(ordering)}}
                ]
            },
        )
    )
    original_async_client = httpx.AsyncClient
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "tailor.service.httpx.AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    job = JobPosting(
        id="job-3",
        title="Frontend Developer",
        company="Empresa",
        source="Lever",
        url="https://example.com/job-3",
        description="React, TypeScript, testes e acessibilidade.",
    )
    match = MatchResult(
        score=85,
        profile="frontend_pleno",
        reason="Aderência.",
        passed=True,
    )

    tailored = asyncio.run(tailor_resume(job, match, base_resume))

    assert tailored.tailored_summary == "Resumo profissional original."
    assert tailored.skill_groups[0]["items"] == ["TypeScript", "React.js"]
    assert tailored.experiences[0]["highlights"] == [
        "Bullet existente de React.",
        "Bullet existente de backend.",
    ]
    assert tailored.projects == base_resume["projects"]


def test_invalid_llm_ordering_falls_back_to_deterministic_tailoring(monkeypatch):
    base_resume = {
        "skills": {"frontend_core": ["React.js", "TypeScript"]},
        "experiences": [
            {
                "role": "Desenvolvedora",
                "highlights": [
                    {"text": "Bullet React.", "focus": "frontend", "tags": ["react"]},
                    {"text": "Bullet backend.", "focus": "backend", "tags": ["python"]},
                ],
            }
        ],
        "projects": [],
        "summaries": {"frontend_pleno": "Resumo original."},
    }
    ordering = {
        "skill_group_order": ["frontend_core"],
        "skill_item_order": {"frontend_core": [0, 0]},
        "experience_highlight_order": {"0": [1, 0]},
        "project_order": [],
    }
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(ordering)}}]},
        )
    )
    original_async_client = httpx.AsyncClient
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "tailor.service.httpx.AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    job = JobPosting(
        id="job-4",
        title="Frontend Developer",
        company="Empresa",
        source="Lever",
        url="https://example.com/job-4",
        description="React.",
    )
    match = MatchResult(
        score=80,
        profile="frontend_pleno",
        reason="Aderência.",
        passed=True,
    )

    tailored = asyncio.run(tailor_resume(job, match, base_resume))

    assert tailored.skill_groups[0]["items"] == ["React.js", "TypeScript"]
    assert tailored.experiences[0]["highlights"] == [
        "Bullet React.",
        "Bullet backend.",
    ]
