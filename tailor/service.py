import json
import logging
import os
import re
from collections.abc import Iterable
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from models import JobPosting, MatchResult, TailoredResume

logger = logging.getLogger(__name__)


class ResumeOrdering(BaseModel):
    skill_group_order: list[str]
    skill_item_order: dict[str, list[int]]
    experience_highlight_order: dict[str, list[int]]
    project_order: list[int]


_ANNOUNCEMENT_PREFIX = re.compile(
    r"^(?:vagas?(?:\s+(?:de|para))?|oportunidades?(?:\s+(?:de|para))?|"
    r"posic(?:ão|ao|ões|oes)(?:\s+(?:de|para))?|job(?:\s+opening)?)\b[\s:|\-–—]*",
    re.IGNORECASE,
)
_ROLE_NOUN_PATTERN = re.compile(
    r"\b(?:desenvolvedor(?:\(a\)|a)?|developer|engineer|engenheir[oa](?:\(a\))?|"
    r"programador(?:\(a\)|a)?|programmer|analista|analyst|architect|"
    r"arquitet[oa](?:\(a\))?|especialista|specialist|consultor(?:\(a\)|a)?|"
    r"consultant|estagi[áa]ri[oa](?:\(a\))?|intern|dev|tech\s*lead|"
    r"product\s+owner|product\s+manager|scrum\s+master|qa|sre|devops)\b",
    re.IGNORECASE,
)
_SENIORITY_ONLY_SEGMENT = re.compile(
    r"^(?:j[úu]nior|jr\.?|pleno|pl\.?|mid(?:[- ]level)?|associate|"
    r"s[êe]nior|sr\.?|i{1,3}|[1-3])$",
    re.IGNORECASE,
)
_METADATA_ONLY_SEGMENT = re.compile(
    r"^(?:(?:100%\s*)?(?:remoto|remote(?:\s+work)?|trabalho\s+remoto|"
    r"home\s+office|h[íi]brido|hybrid|presencial|on[- ]?site)|"
    r"pj|clt|tempo\s+integral|full[- ]?time|part[- ]?time|freelance|"
    r"com\s+ingl[êe]s|english\s+required|brasil|brazil|latam|"
    r"latin\s+america|south\s+america|anywhere|pcd|"
    r"(?:at|em|na|no|da|do|de|e|ou|or)+)$",
    re.IGNORECASE,
)
_TRAILING_METADATA = re.compile(
    r"(?:[\s,/\-–—]+(?:"
    r"(?:100%\s*)?(?:remoto(?:\s+em\s+d[óo]lar)?|remote(?:\s+work)?|"
    r"trabalho\s+remoto|home\s+office|h[íi]brido|hybrid|presencial|on[- ]?site)|"
    r"pj|clt|com\s+ingl[êe]s|brasil|brazil|latam|latin\s+america|south\s+america|"
    r"(?:brazil|brasil|latam)\s+(?:or|ou|e)\s+(?:brazil|brasil|latam)"
    r"))+$",
    re.IGNORECASE,
)


def _strip_non_gender_parentheticals(value: str) -> str:
    return re.sub(
        r"\((?!\s*(?:a|as|o|os)\s*\))[^)]*\)",
        " ",
        value,
        flags=re.IGNORECASE,
    )


def clean_target_title(title: str, company: str = "") -> str:
    """Extrai apenas o cargo anunciado, removendo modalidade, empresa e metadados."""
    cleaned = re.sub(
        r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]",
        "",
        title,
    )
    if company.strip():
        cleaned = re.sub(
            rf"(?<!\w){re.escape(company.strip())}(?!\w)",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
    cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
    cleaned = _strip_non_gender_parentheticals(cleaned)
    cleaned = re.sub(r"^\s*#?\d{3,}\s*[-–—|:]+\s*", "", cleaned)

    raw_segments = re.split(r"\s*[|•—–]\s*|\s+-\s+", cleaned)
    segments: list[str] = []
    for segment in raw_segments:
        candidate = _ANNOUNCEMENT_PREFIX.sub("", segment.strip())
        candidate = re.sub(r"\s+", " ", candidate).strip(" -|,:@/")
        candidate = re.sub(
            r"(?:\s+(?:at|em|na|no|da|do|de)\b)+$",
            "",
            candidate,
            flags=re.IGNORECASE,
        ).strip(" -|,:@/")
        if not candidate or _METADATA_ONLY_SEGMENT.fullmatch(candidate):
            continue
        segments.append(candidate)

    selected = ""
    selected_index = -1
    for index, segment in enumerate(segments):
        if _ROLE_NOUN_PATTERN.search(segment):
            selected = segment
            selected_index = index
            break
    if not selected and segments:
        selected = segments[0]
        selected_index = 0

    if (
        selected
        and selected_index + 1 < len(segments)
        and _SENIORITY_ONLY_SEGMENT.fullmatch(segments[selected_index + 1])
        and not _SENIORITY_ONLY_SEGMENT.search(selected.split()[-1])
    ):
        selected = f"{selected} {segments[selected_index + 1]}"

    selected = _TRAILING_METADATA.sub("", selected)
    selected = re.sub(
        r"(?:\s+(?:at|em|na|no|da|do|de)\b)+$",
        "",
        selected,
        flags=re.IGNORECASE,
    )
    selected = re.sub(r"\s+", " ", selected).strip(" -|,:@/")
    return selected or "Desenvolvedora de Software"


def _ordered_highlights(
    highlights: Iterable[dict[str, Any]], profile: str, description: str
) -> list[str]:
    vacancy_terms = set(re.findall(r"[a-zA-ZÀ-ÿ0-9+#.]{3,}", description.lower()))
    preferred = "frontend"
    if profile in ("fullstack_balanced", "fullstack_ai_applied", "ai_automation"):
        preferred = "fullstack"
    if profile == "backend_jr":
        preferred = "backend"

    def rank(item: dict[str, Any]) -> tuple[int, int]:
        tags = {str(tag).lower() for tag in item.get("tags", [])}
        overlap = sum(1 for term in tags if term in vacancy_terms)
        focus = item.get("focus", "")
        priority = 0 if focus == preferred else (1 if focus == "frontend" else 2)
        return priority, -overlap

    return [str(item.get("text", "")) for item in sorted(highlights, key=rank) if item.get("text")]


def _validate_order(order: list[int], size: int, label: str) -> None:
    if sorted(order) != list(range(size)):
        raise ValueError(f"LLM returned an invalid ordering for {label}.")


async def _llm_resume_ordering(
    job: JobPosting,
    profile: str,
    base_resume: dict[str, Any],
    selected_skill_groups: list[str],
) -> ResumeOrdering:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY is not configured.")

    skills = base_resume.get("skills", {})
    experiences = base_resume.get("experiences", [])
    projects = base_resume.get("projects", [])
    resume_content = {
        "skills": {
            key: skills.get(key, [])
            for key in selected_skill_groups
        },
        "experiences": [
            {
                "role": experience.get("role", ""),
                "highlights": [
                    {
                        "text": highlight.get("text", ""),
                        "focus": highlight.get("focus", ""),
                        "tags": highlight.get("tags", []),
                    }
                    for highlight in experience.get("highlights", [])
                ],
            }
            for experience in experiences
        ],
        "projects": [
            {
                key: project.get(key, [])
                for key in ("name", "summary", "stack")
            }
            for project in projects
        ],
    }
    payload = {
        "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Você prioriza conteúdo de currículo para ATS. Use a vaga somente "
                    "para ordenar competências, bullets e projetos já existentes no "
                    "currículo. Não crie, reescreva, remova ou infira conteúdo. "
                    "Respeite o perfil profissional informado. Retorne um JSON com "
                    "skill_group_order (permutação das chaves de skills), "
                    "skill_item_order (índices em cada grupo), "
                    "experience_highlight_order (índices de bullets por experiência) "
                    "e project_order (índices de projetos). Cada lista deve conter "
                    "todos os índices/chaves recebidos exatamente uma vez."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "job_title": clean_target_title(job.title, job.company),
                        "job_description": job.description[:14000],
                        "detected_profile": profile,
                        "resume_content": resume_content,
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
    result = ResumeOrdering.model_validate_json(
        response.json()["choices"][0]["message"]["content"]
    )
    if set(result.skill_group_order) != set(selected_skill_groups) or len(
        result.skill_group_order
    ) != len(selected_skill_groups):
        raise ValueError("LLM returned an invalid skill group ordering.")
    if set(result.skill_item_order) != set(selected_skill_groups):
        raise ValueError("LLM returned an incomplete skill ordering.")
    for key in selected_skill_groups:
        _validate_order(
            result.skill_item_order[key],
            len(skills.get(key, [])),
            f"skills.{key}",
        )
    expected_experience_keys = {str(index) for index in range(len(experiences))}
    if set(result.experience_highlight_order) != expected_experience_keys:
        raise ValueError("LLM returned an incomplete experience ordering.")
    for index, experience in enumerate(experiences):
        _validate_order(
            result.experience_highlight_order[str(index)],
            len(experience.get("highlights", [])),
            f"experiences.{index}",
        )
    _validate_order(result.project_order, len(projects), "projects")
    return result


async def tailor_resume(
    job: JobPosting, match: MatchResult, base_resume: dict[str, Any]
) -> TailoredResume:
    target_role = clean_target_title(job.title, job.company)
    summaries = base_resume.get("summaries", {})
    summary = summaries.get(match.profile, "")
    if match.profile == "ai_automation":
        summary = summary or summaries.get("fullstack_ai_applied", "")
    summary = summary or summaries.get("frontend_pleno", "")
    if not summary:
        summary = base_resume.get("candidate", {}).get("headline", "")

    groups = []
    categories = {
        "frontend_core": "Frontend",
        "frontend_practices": "Práticas de Frontend",
        "backend_junior": "Backend",
        "ai_and_automation": "IA e Automação",
        "tools_and_workflow": "Ferramentas e Fluxo",
    }
    selected = list(categories)
    if match.profile == "frontend_pleno":
        selected = ["frontend_core", "frontend_practices", "tools_and_workflow", "backend_junior"]
    elif match.profile == "backend_jr":
        selected = ["backend_junior", "frontend_core", "tools_and_workflow"]
    elif match.profile == "fullstack_ai_applied":
        selected = ["frontend_core", "ai_and_automation", "frontend_practices", "backend_junior"]
    elif match.profile == "ai_automation":
        selected = [
            "ai_and_automation",
            "backend_junior",
            "tools_and_workflow",
            "frontend_core",
            "frontend_practices",
        ]
    selected = [
        key
        for key in selected
        if base_resume.get("skills", {}).get(key, [])
    ]
    ordering = None
    if os.getenv("OPENAI_API_KEY"):
        try:
            ordering = await _llm_resume_ordering(job, match.profile, base_resume, selected)
        except (
            httpx.HTTPError,
            KeyError,
            TypeError,
            ValueError,
            ValidationError,
        ):
            logger.exception("llm_resume_tailoring_failed", extra={"job_id": job.id})

    ordered_skill_groups = (
        ordering.skill_group_order if ordering is not None else selected
    )
    for key in ordered_skill_groups:
        items = base_resume.get("skills", {}).get(key, [])
        if items:
            if ordering is not None:
                items = [items[index] for index in ordering.skill_item_order[key]]
            groups.append({"label": categories[key], "items": items})

    experiences = []
    for experience_index, experience in enumerate(base_resume.get("experiences", [])):
        start = experience.get("start_date", "")
        end = experience.get("end_date", "")
        if ordering is not None:
            highlights = [
                experience.get("highlights", [])[index]
                for index in ordering.experience_highlight_order[
                    str(experience_index)
                ]
            ]
            highlights = [
                str(item.get("text", "")) for item in highlights if item.get("text")
            ]
        else:
            highlights = _ordered_highlights(
                experience.get("highlights", []), match.profile, job.description
            )
        experiences.append(
            {
                "role": experience.get("role", ""),
                "company": experience.get("company", ""),
                "period": f"{start} – {end}".strip(" –"),
                "location": experience.get("location", ""),
                "highlights": highlights,
            }
        )

    adaptations = [
        f"Headline alinhada ao título anunciado: {target_role}.",
        f"Resumo e ordem das competências ajustados ao perfil {match.profile}.",
        "Experiências, cargos oficiais, empresas e competências preservados do currículo-base.",
    ]
    ai_description = any(
        term in job.description.lower()
        for term in ("ia", "ai ", "llm", "agente", "agent", "automação", "automation")
    )
    if ai_description and base_resume.get("ai_background"):
        adaptations.append(
            "Formação prática em IA e automação destacada sem atribuir experiência profissional inexistente."
        )

    projects = base_resume.get("projects", [])
    if ordering is not None:
        projects = [projects[index] for index in ordering.project_order]

    return TailoredResume(
        target_role=target_role,
        tailored_summary=summary,
        skill_groups=groups,
        experiences=experiences,
        projects=projects,
        education=base_resume.get("education", []),
        certifications_and_courses=base_resume.get("certifications_and_courses", []),
        adaptations=adaptations,
        application_notes=base_resume.get("application_notes", {}),
    )
