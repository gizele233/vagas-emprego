import json
import logging
import os
import re
from typing import Any

import httpx

from collector.base import normalize_text
from matcher.eligibility import EligibilityDecision, evaluate_job_eligibility
from models import JobPosting, MatchResult

logger = logging.getLogger(__name__)
CLASSICAL_ML = (
    "treinar modelos do zero", "train models from scratch", "deep learning",
    "machine learning engineer", "pytorch", "tensorflow", "mlops",
    "data scientist", "data science", "phd", "doutorado",
)
SENIOR_BACKEND = (
    "arquitetura distribuída", "distributed systems", "microsserviços complexos",
    "complex microservices", "kafka", "alta escala", "high scale",
    "kubernetes", "mensageria",
    "liderança técnica de backend", "backend architecture",
)
FRONTEND_TERMS = (
    "frontend", "front-end", "front end", "react", "next.js", "nextjs", "vue", "javascript",
    "typescript", "design system", "interface", "redux", "html", "css", "tailwind"
)
BACKEND_TERMS = (
    "backend", "back-end", "back end", "api", "python", "node.js", "nodejs",
    "spring boot", "sql", "microsserviço",
)
REACT_FRAMEWORK = r"(?<!\w)react(?:\.js|js)?(?!\w)"
NEXT_FRAMEWORK = r"(?<!\w)next(?:\.js|js)?(?!\w)"
REST_API_SKILL = r"\b(?:apis?\s+rest(?:ful)?|rest(?:ful)?\s+apis?)\b"
TEST_SKILL = r"\b(?:testes?|tests?|testing|unit\s+tests?|integration\s+tests?)\b"


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    normalized_text = normalize_text(text)
    return any(normalize_text(term) in normalized_text for term in terms)


def _skill_matches(skill: str, text: str) -> bool:
    normalized_skill = normalize_text(skill)
    normalized_text = normalize_text(text)
    short_skill = normalized_skill.split("(", maxsplit=1)[0].strip()
    if re.search(REACT_FRAMEWORK, normalized_skill):
        return re.search(REACT_FRAMEWORK, normalized_text) is not None
    if "rest" in normalized_skill and "api" in normalized_skill:
        return re.search(REST_API_SKILL, normalized_text) is not None
    if re.search(r"\b(?:test|tests|testing|testes)\b", normalized_skill):
        return re.search(TEST_SKILL, normalized_text) is not None
    aliases = {
        "crewai": r"\b(?:crew\s*ai|crewai)\b",
        "mcp": r"\b(?:mcp|model context protocol)\b",
        "engenharia de prompt": r"\b(?:engenharia de prompt|prompt engineering)\b",
        "node.js": r"\bnode(?:\.?js)?\b",
        "make": (
            r"\bmake\.com\b"
            r"|\bmake\b.{0,40}\b(?:n8n|zapier|integromat|automac(?:ao|oes)|"
            r"workflow|workflows|no[- ]?code|low[- ]?code|ia|ai)\b"
            r"|\b(?:n8n|zapier|integromat|automac(?:ao|oes)|workflow|workflows|"
            r"no[- ]?code|low[- ]?code|ia|ai)\b.{0,40}\bmake\b"
        ),
    }
    pattern = aliases.get(short_skill, rf"(?<!\w){re.escape(short_skill)}(?!\w)")
    return bool(re.search(pattern, normalized_text))


def _profile(job: JobPosting, text: str, track: str) -> str:
    if track == "ai_automation":
        return "ai_automation"
    if track == "frontend":
        return "frontend_pleno"
    front_count = sum(text.count(term) for term in FRONTEND_TERMS)
    back_count = sum(text.count(term) for term in BACKEND_TERMS)
    if (
        front_count > back_count * 1.15
        and not _contains_any(text, SENIOR_BACKEND)
    ):
        return "fullstack_front_heavy"
    return "fullstack_balanced"


def _heuristic_score(
    job: JobPosting,
    resume: dict[str, Any],
    allow_internships: bool = False,
) -> tuple[int, str, str]:
    text = normalize_text(f"{job.title}\n{job.description}")
    decision = evaluate_job_eligibility(job, allow_internships=allow_internships)
    if not decision.eligible or decision.track is None:
        return 0, "frontend_pleno", decision.reason
    profile = _profile(job, text, decision.track)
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
    if decision.track in {"fullstack", "ai_automation"}:
        score = 60 + min(len(matched_skills) * 5, 25)
    else:
        score = 65 + min(len(matched_skills) * 5, 25)
    reasons = []
    if decision.track == "ai_automation":
        reasons.append("aderência à trilha técnica de automação de IA")
    elif decision.track == "fullstack":
        if job_backend > job_frontend * 1.5 and job_backend > 5:
            score = min(score, 59)
            reasons.append("exigência predominante de Backend")
        elif _contains_any(text, SENIOR_BACKEND):
            score = min(score, 59)
            reasons.append("sinais de arquitetura/infraestrutura Backend avançada")
        else:
            reasons.append("escopo Fullstack compatível com Backend de suporte ou equilibrado")
    else:
        reasons.append("alinhamento com atuação Frontend em React")

    if _contains_any(text, CLASSICAL_ML):
        score = min(score, 49)
        reasons.append("requisitos de Machine Learning/Data Science clássico acima do foco do perfil")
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
                    "A vaga já foi validada em uma trilha: Frontend exige React/Next.js; "
                    "Fullstack exige React e Python/Node.js; ai_automation aceita stack "
                    "variada quando há implementação prática de automação, agentes ou "
                    "integrações de IA. Avalie somente competências existentes no currículo. "
                    "Não reclassifique a trilha nem compense senioridade excluída. "
                    "Fullstack com exigência predominante de Backend avançado deve ficar "
                    "abaixo de 60. Machine Learning clássico pesado deve ficar abaixo de 50. "
                    "Retorne somente JSON com score (0-100), profile (um dos frontend_pleno, "
                    "fullstack_front_heavy, fullstack_balanced, fullstack_ai_applied, "
                    "backend_jr, ai_automation) e reason em português."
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
    # Hard eligibility and scoring constraints override an LLM result.
    result.profile = baseline.profile
    if baseline.score < 70:
        result.score = min(result.score, baseline.score)
        result.reason = f"{baseline.reason}. {result.reason}"
    elif (
        baseline.profile == "frontend_pleno"
        and baseline.score >= 70
        and (
            re.search(REACT_FRAMEWORK, f"{job.title}\n{job.description}".lower())
            or re.search(NEXT_FRAMEWORK, f"{job.title}\n{job.description}".lower())
        )
    ):
        result.score = max(result.score, baseline.score)
        result.profile = baseline.profile
        if result.score == baseline.score:
            result.reason = f"{baseline.reason}. {result.reason}"
    result.passed = result.score >= 70
    return result


async def score_job(
    job: JobPosting,
    resume: dict[str, Any],
    allow_internships: bool = False,
) -> MatchResult:
    score, profile, reason = _heuristic_score(job, resume, allow_internships)
    baseline = MatchResult(
        score=score,
        profile=profile,
        reason=reason,
        passed=score >= 70,
    )
    if score == 0:
        return baseline
    if not os.getenv("OPENAI_API_KEY"):
        return baseline
    try:
        return await _llm_score(job, resume, baseline)
    except (httpx.HTTPError, KeyError, ValueError):
        logger.exception("llm_match_failed", extra={"job_id": job.id})
        return baseline
