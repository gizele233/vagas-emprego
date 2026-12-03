import json
import logging
import os
import re
from typing import Any

import httpx

from collector.base import is_php_focused_job
from models import JobPosting, MatchResult

logger = logging.getLogger(__name__)
AI_APPLIED = (
    "llm", "large language model", "chatbot", "chat bot", "agente", "agent",
    "crew ai", "crewai", "mcp", "model context protocol", "n8n", "make.com",
    "engenharia de prompt", "prompt engineering", "generative ai", "ia generativa",
)
CLASSICAL_ML = (
    "treinar modelos do zero", "train models from scratch", "deep learning",
    "machine learning engineer", "pytorch", "tensorflow", "mlops",
    "data scientist", "data science", "phd", "doutorado",
)
SENIOR_BACKEND = (
    "arquitetura distribuída", "distributed systems", "microsserviços complexos",
    "complex microservices", "kafka", "alta escala", "high scale",
    "liderança técnica de backend", "backend architecture",
)
FRONTEND_TERMS = (
    "frontend", "front-end", "front end", "react", "vue", "javascript",
    "typescript", "design system", "interface", "ui",
)
BACKEND_TERMS = (
    "backend", "back-end", "back end", "api", "python", "node.js",
    "spring boot", "sql", "microsserviço",
)
ALTERNATIVE_FRONTEND_FRAMEWORKS = (
    r"(?<!\w)angular(?:\.js|js)?(?!\w)",
    r"(?<!\w)vue(?:\.js|js)?(?!\w)",
)
REACT_FRAMEWORK = r"(?<!\w)react(?:\.js|js)?(?!\w)"
REST_API_SKILL = r"\b(?:apis?\s+rest(?:ful)?|rest(?:ful)?\s+apis?)\b"
TEST_SKILL = r"\b(?:testes?|tests?|testing|unit\s+tests?|integration\s+tests?)\b"


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _skill_matches(skill: str, text: str) -> bool:
    normalized_skill = skill.casefold()
    if re.search(REACT_FRAMEWORK, normalized_skill):
        return re.search(REACT_FRAMEWORK, text) is not None
    if "rest" in normalized_skill and "api" in normalized_skill:
        return re.search(REST_API_SKILL, text) is not None
    if re.search(r"\b(?:test|tests|testing|testes)\b", normalized_skill):
        return re.search(TEST_SKILL, text) is not None
    return bool(re.search(rf"(?<!\w){re.escape(normalized_skill)}(?!\w)", text))


def _profile(job: JobPosting, text: str) -> str:
    title = job.title.lower()
    front_count = sum(text.count(term) for term in FRONTEND_TERMS)
    back_count = sum(text.count(term) for term in BACKEND_TERMS)
    frontend = _contains_any(title, ("frontend", "front-end", "front end"))
    backend_only = _contains_any(title, ("backend", "back-end", "back end")) and not (
        "fullstack" in title or "full-stack" in title
    )
    fullstack = "fullstack" in title or "full-stack" in title or (
        frontend and _contains_any(text, ("backend", "back-end"))
    )
    ai = _contains_any(text, AI_APPLIED)
    if backend_only:
        return "backend_jr"
    if fullstack and ai:
        return "fullstack_ai_applied"
    if (
        fullstack
        and front_count > back_count * 1.15
        and not _contains_any(text, SENIOR_BACKEND)
    ):
        return "fullstack_front_heavy"
    if fullstack:
        return "fullstack_balanced"
    return "frontend_pleno"


def _heuristic_score(job: JobPosting, resume: dict[str, Any]) -> tuple[int, str, str]:
    title = job.title.lower()
    text = f"{job.title}\n{job.description}".lower()
    profile = _profile(job, text)
    job_frontend = sum(text.count(term) for term in FRONTEND_TERMS)
    job_backend = sum(text.count(term) for term in BACKEND_TERMS)
    resume_skills = resume.get("skills", {})
    skills = [
        str(skill).lower()
        for group in resume_skills.values()
        for skill in (group if isinstance(group, list) else [])
    ]
    matched_skills = sorted(
        {skill for skill in skills if skill and _skill_matches(skill, text)}
    )
    if profile == "backend_jr" and _contains_any(
        text, ("júnior", "junior", "entry level", "estágio")
    ):
        score = 60 + min(len(matched_skills) * 5, 25)
    elif profile.startswith("fullstack"):
        score = 60 + min(len(matched_skills) * 5, 25)
    else:
        score = 65 + min(len(matched_skills) * 5, 25)
    reasons = []
    if profile == "backend_jr":
        if not _contains_any(text, ("júnior", "junior", "entry level", "estágio")):
            score = min(score, 49)
            reasons.append("vaga exclusivamente Backend sem senioridade Júnior explícita")
        else:
            reasons.append("vaga Backend compatível apenas quando limitada ao nível Júnior")
    elif profile.startswith("fullstack"):
        if job_backend > job_frontend * 1.5 and job_backend > 5:
            score = min(score, 59)
            reasons.append("exigência predominante de Backend")
        elif _contains_any(text, SENIOR_BACKEND):
            score = min(score, 59)
            reasons.append("sinais de arquitetura/infraestrutura Backend avançada")
        else:
            reasons.append("escopo Fullstack compatível com Backend de suporte ou equilibrado")
    else:
        reasons.append("alinhamento com atuação Frontend em nível Pleno")

    if _contains_any(text, CLASSICAL_ML):
        score = min(score, 49)
        reasons.append("requisitos de Machine Learning/Data Science clássico acima do foco do perfil")
    elif (
        _contains_any(title, ("frontend", "front-end", "front end", "fullstack", "full-stack"))
        and _contains_any(text, AI_APPLIED)
        and profile != "backend_jr"
        and score >= 60
    ):
        score = max(score, 75)
        score = min(score + 8, 92)
        reasons.append("bônus por IA aplicada a produto, agentes ou automação")
    requires_alternative_framework = any(
        re.search(pattern, text) for pattern in ALTERNATIVE_FRONTEND_FRAMEWORKS
    ) or is_php_focused_job(job.title, job.description)
    requires_react = re.search(REACT_FRAMEWORK, text) is not None
    if requires_alternative_framework and not requires_react:
        score = min(score, 59)
        reasons.append(
            "stack principal Angular/Vue/PHP sem React, abaixo da prioridade do perfil"
        )
    if matched_skills:
        reasons.append(f"competências correspondentes: {', '.join(matched_skills[:8])}")
    return min(score, 100), profile, "; ".join(reasons)


async def _llm_score(
    job: JobPosting, resume: dict[str, Any], baseline: MatchResult
) -> MatchResult:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return baseline
    skills = json.dumps(resume.get("skills", {}), ensure_ascii=False)
    payload = {
        "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Avalie aderência de vaga a currículo sem inventar competências. "
                    "Respeite Frontend Pleno e Backend Júnior: Backend puro só passa "
                    "se explicitamente Júnior; Fullstack com Backend sênior/distribuído "
                    "deve ter nota abaixo de 60. IA aplicada a produto pode ser bônus; "
                    "priorize vagas que usam React. Se a vaga de Frontend/Fullstack "
                    "é focada em Angular, Vue ou PHP e não menciona React, limite a "
                    "nota a 59; React junto com essas tecnologias é compatível. "
                    "ML clássico pesado deve ter nota abaixo de 50. Retorne somente JSON "
                    "com score (0-100), profile (um dos frontend_pleno, "
                    "fullstack_front_heavy, fullstack_balanced, fullstack_ai_applied, "
                    "backend_jr) e reason (string, em português)."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "job_title": job.title,
                        "job_description": job.description[:14000],
                        "resume_skills": skills,
                        "heuristic": baseline.model_dump(),
                    },
                    ensure_ascii=False,
                ),
            },
        ],
    }
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        response.raise_for_status()
    raw = response.json()["choices"][0]["message"]["content"]
    result = MatchResult.model_validate_json(raw)
    # Hard business constraints override an LLM score.
    if baseline.score < 60 or (
        baseline.profile == "backend_jr" and baseline.score < 70
    ):
        result.score = min(result.score, baseline.score)
        result.profile = baseline.profile
        result.reason = f"{baseline.reason}. {result.reason}"
    elif (
        baseline.profile == "frontend_pleno"
        and baseline.score >= 70
        and re.search(REACT_FRAMEWORK, f"{job.title}\n{job.description}".lower())
    ):
        result.score = max(result.score, baseline.score)
        result.profile = baseline.profile
        if result.score == baseline.score:
            result.reason = f"{baseline.reason}. {result.reason}"
    result.passed = result.score >= 70
    return result


async def score_job(job: JobPosting, resume: dict[str, Any]) -> MatchResult:
    score, profile, reason = _heuristic_score(job, resume)
    baseline = MatchResult(
        score=score,
        profile=profile,
        reason=reason,
        passed=score >= 70,
    )
    if not os.getenv("OPENAI_API_KEY"):
        return baseline
    try:
        return await _llm_score(job, resume, baseline)
    except (httpx.HTTPError, KeyError, ValueError):
        logger.exception("llm_match_failed", extra={"job_id": job.id})
        return baseline
