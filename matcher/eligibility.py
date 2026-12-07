from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from collector.base import is_mobile_focused_job, normalize_text
from models import JobPosting

JobTrack = Literal["frontend", "fullstack", "ai_automation"]

TITLE_EXCLUSIONS = (
    r"\b(?:senior|sr)\b",
    r"\bstaff\b",
    r"\bprincipal\b",
    r"\b(?:lead|lider)\b",
    r"\bhead\b",
    r"\b(?:manager|gestor|gestora|gerente)\b",
    r"\b(?:diretor|diretora|director)\b",
    r"\b(?:especialista|specialist)\b",
    r"\b(?:architect|arquiteto|arquiteta)\b",
)
INTERNSHIP_TERMS = r"\b(?:intern|internship|estagio|estagiario|estagiaria)\b"

REQUIREMENTS_HEADERS = re.compile(
    r"^\s*(?:requirements?|qualifications?|minimum qualifications?|"
    r"basic qualifications?|required skills?|requisitos|qualificacoes|"
    r"pre[- ]?requisitos|perfil desejado|perfil buscado|"
    r"what you(?:'|’)?ll need|what you bring|o que esperamos|o que buscamos|"
    r"o que voce precisa|quem procuramos|conhecimentos necessarios|"
    r"experiencia necessaria|experiencia exigida|must have)\b",
    re.IGNORECASE,
)
NON_REQUIREMENTS_HEADERS = re.compile(
    r"^\s*(?:responsibilities|responsabilidades|atividades|"
    r"what you(?:'|’)?ll do|what you(?:'|’)?ll be doing|o que voce vai fazer|"
    r"benefits|beneficios|vantagens|o que oferecemos|what we offer|"
    r"nice to have|diferenciais|desejavel|about us|about the company|"
    r"sobre a empresa|sobre nos|quem somos|nossa cultura|cultura)\b",
    re.IGNORECASE,
)
BOILERPLATE_SECTION_HEADERS = re.compile(
    r"^\s*(?:benefits|beneficios|vantagens|o que oferecemos|what we offer|"
    r"about us|about the company|sobre a empresa|sobre nos|quem somos|"
    r"nossa cultura|cultura)\b",
    re.IGNORECASE,
)
FUNCTIONAL_SECTION_HEADERS = re.compile(
    r"^\s*(?:requirements?|qualifications?|minimum qualifications?|"
    r"basic qualifications?|required skills?|requisitos|qualificacoes|"
    r"pre[- ]?requisitos|perfil desejado|perfil buscado|"
    r"what you(?:'|’)?ll need|what you bring|o que esperamos|o que buscamos|"
    r"o que voce precisa|quem procuramos|conhecimentos necessarios|"
    r"experiencia necessaria|experiencia exigida|must have|"
    r"responsibilities|responsabilidades|atividades|"
    r"what you(?:'|’)?ll do|what you(?:'|’)?ll be doing|o que voce vai fazer|"
    r"stack|tecnologias|technologies|skills|habilidades|competencias|"
    r"sobre a vaga|about the role|the role|description|descricao)\b",
    re.IGNORECASE,
)

SENIOR_REQUIREMENT_PATTERNS = (
    r"\b(?:senior|sr|staff|principal)[- ](?:level|profile|role|position|"
    r"engineer|developer|professional|candidate)\b",
    r"\b(?:senior|staff|principal) (?:engineer|developer|architect|candidate)\b",
    r"\b(?:perfil|nivel|atuacao|cargo|vaga|experiencia)\s+(?:de\s+)?"
    r"(?:senior|sr|staff|principal|especialista|tech\s*lead|arquiteto|arquiteta)\b",
    r"\b(?:desenvolvedor(?:a)?|engenheiro(?:a)?|profissional)\s+"
    r"(?:senior|sr|staff|principal|especialista|arquiteto|arquiteta)\b",
    r"\batuar\s+como\s+(?:senior|tech\s*lead|lider\s+tecnico|staff|"
    r"principal|especialista|arquiteto|arquiteta)\b",
    r"\b(?:leadership|technical leadership|lideranca tecnica)\s+"
    r"(?:experience|experiencia)\b",
    r"\bexperiencia\s+(?:em\s+|com\s+)?lideranca\s+tecnica\b",
    r"\b(?:experience|experiencia)\s+(?:leading|managing|liderando|gerenciando)\s+"
    r"(?:teams|equipes|times)\b",
    r"\b(?:must|required|requer|necessari[oa])\b.{0,50}\b"
    r"(?:lead|manage|architect|liderar|gerenciar|arquitetar)\b.{0,35}\b"
    r"(?:team|teams|equipe|equipes|time|times|architecture|arquitetura)\b",
)

EXPERIENCE_RANGE = re.compile(
    r"\b(?P<min_years>\d{1,2})\s*(?:a|ate|to|-|–)\s*(?P<max_years>\d{1,2})\s*\+?\s*"
    r"(?:years?|anos?)\b",
    re.IGNORECASE,
)
YEARS_OF_EXPERIENCE = re.compile(
    r"(?<!\d)(?P<years>\d{1,2})\s*\+?\s*(?:years?|anos?)[’']?\s*"
    r"(?:of\s+|de\s+)?(?:professional\s+|profissional\s+|pratica\s+|comprovada\s+)?"
    r"(?:experience|experiencia)\b",
    re.IGNORECASE,
)
MINIMUM_YEARS_OF_EXPERIENCE = re.compile(
    r"\b(?:at least|minimum(?: of)?|more than|over|pelo menos|minimo(?: de)?|"
    r"mais de)\s*(?P<years>\d{1,2})\s*\+?\s*(?:years?|anos?)\b",
    re.IGNORECASE,
)

REACT_WEB = re.compile(r"\breact(?:\.?js)?\b(?!\s*native)", re.IGNORECASE)
NEXT_JS = re.compile(r"\bnext(?:\.?js)?\b", re.IGNORECASE)
ALTERNATIVE_UI_STACK = re.compile(
    r"\b(?:angular(?:js)?|vue(?:\.?js)?)\b",
    re.IGNORECASE,
)
FRONTEND_ROLE = re.compile(
    r"\b(?:front[ -]?end|ui engineer|ui developer|web interface developer|"
    r"web developer|web engineer|desenvolvedor(?:a)? web)\b",
    re.IGNORECASE,
)
FULLSTACK_ROLE = re.compile(r"\bfull[ -]?stack\b", re.IGNORECASE)
BACKEND_ONLY_TITLE = re.compile(
    r"\b(?:back[ -]?end|dados|data engineer|data scientist|devops|sre|qa|"
    r"quality assurance|mobile|android|ios)\b",
    re.IGNORECASE,
)
GENERIC_DEV_TITLE = re.compile(
    r"\b(?:software engineer|software developer|engenheiro(?:a)? de software|"
    r"desenvolvedor(?:a)?(?: de software)?|programador(?:a)?)\b",
    re.IGNORECASE,
)
BACKEND_STACK = re.compile(
    r"\b(?:python|fastapi|django|flask|node(?:\.?js)?|express(?:\.?js)?|"
    r"nest(?:\.?js)?|fastify)\b",
    re.IGNORECASE,
)
OPTIONAL_MARKERS = re.compile(
    r"\b(?:nice to have|a plus|plus|preferred|preferable|optional|"
    r"diferencial|desejavel|opcional|seria um diferencial)\b",
    re.IGNORECASE,
)
NEGATION_MARKERS = re.compile(
    r"\b(?:not|without|neither|sem|nao)\b"
    r"|\bno\s+(?:react(?:\.?js)?|next(?:\.?js)?|python|node(?:\.?js)?|"
    r"fastapi|django|flask|express(?:\.?js)?|nest(?:\.?js)?|fastify|"
    r"ai|llm|llms|rag|mcp|n8n|zapier|langchain|crewai|automation|"
    r"agents?|workflows?|experience|need|prior|previous|requirement)\b",
    re.IGNORECASE,
)

DEDICATED_AI_AUTOMATION_SIGNAL = re.compile(
    r"\b(?:generative ai|ia generativa|genai|llm|llms|large language models?|"
    r"chatbots?|rag|retrieval augmented generation|embeddings?|"
    r"crewai|crew ai|mcp|model context protocol|n8n|make\.com|"
    r"zapier|langchain|langgraph|llamaindex|autogen|dify|flowise|typebot|"
    r"openai|anthropic|gemini api|"
    r"ai agents?|agentes? (?:de )?(?:ia|ai|autonomos?|inteligentes?)|"
    r"multi[- ]?agent\w*|multiagente\w*|"
    r"prompt engineering|engenharia de prompt)\b",
    re.IGNORECASE,
)
GENERIC_AI_TERM = re.compile(
    r"\b(?:ai|ia|artificial intelligence|inteligencia artificial)\b"
    r"|(?<!\w)i\.a\.?(?!\w)",
    re.IGNORECASE,
)
MAKE_TOOL_CONTEXT = re.compile(
    r"\b(?:n8n|zapier|integromat|automac(?:ao|oes)|workflow|workflows|"
    r"no[- ]?code|low[- ]?code|ia|ai)\b",
    re.IGNORECASE,
)
AI_CONTEXTUAL_PAIRING = re.compile(
    r"\b(?:automation|automac(?:ao|oes)|workflow|workflows|agent|agents|"
    r"agente|agentes|integrat\w*|integra\w*|orchestrat\w*|orquestr\w*|"
    r"llm|llms|chatbot|chatbots|rag|mcp|webhook|webhooks|api|apis|rpa)\b",
    re.IGNORECASE,
)
AI_PRODUCTIVITY_NOISE = re.compile(
    r"\b(?:uso de ferramentas de ia|ferramentas de ia no dia a dia|"
    r"empresa de (?:ia|inteligencia artificial)|"
    r"startup de (?:ia|inteligencia artificial))\b",
    re.IGNORECASE,
)
AI_PRACTICAL_FOCUS = re.compile(
    r"\b(?:automation|automac(?:ao|oes)|workflow|workflows|agent|agents|"
    r"agente|agentes|integrat\w*|integra\w*|develop\w*|desenvolv\w*|"
    r"implement\w*|build\w*|cria\w*|constru\w*|orchestrat\w*|orquestr\w*|"
    r"deploy\w*|webhooks?|apis?|prototip\w*|coding|programming|"
    r"engenharia|engineering|chatbots?|prompt engineering|"
    r"engenharia de prompt)\b",
    re.IGNORECASE,
)
AI_TECHNICAL_EVIDENCE = re.compile(
    r"\b(?:engineer|engineering|developer|desenvolvedor|desenvolvedora|"
    r"software|technical|tecnico|tecnica|python|node(?:\.?js)?|typescript|"
    r"javascript|api|apis|sdk|webhook|webhooks|n8n|make\.com|zapier|"
    r"langchain|langgraph|llamaindex|crewai|crew ai|mcp|rag|llm|llms|"
    r"openai|anthropic|workflow|workflows|automation|automac(?:ao|oes)|"
    r"agent|agents|agente|agentes|integrat\w*|integra\w*|dify|flowise|"
    r"typebot)\b",
    re.IGNORECASE,
)
NON_TECHNICAL_AI_TITLE = re.compile(
    r"\b(?:sales|vendas|comercial|account executive|account manager|"
    r"business development|customer success|marketing|recruiter|recruiting|"
    r"recrutador|product manager|project manager|product owner|gestor|gestora|"
    r"gerente|director|diretor|diretora|presales|pre[- ]?sales|pre[- ]?vendas|"
    r"sales engineer|sdr|bdr|closer|growth|social media|copywriter|"
    r"consultor(?:a)? comercial|scrum master|agile coach|coordenador(?:a)?|"
    r"coordinator|supervisor(?:a)?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    track: JobTrack | None
    reason: str


def _plain_lines(description: str) -> list[str]:
    text = html.unescape(description or "")
    text = re.sub(
        r"</(?:h[1-6]|p|li|div|section|article|tr|br)\s*>|<br\s*/?>",
        "\n",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("•", "\n").replace("\r", "\n")
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]


def _requirements_text(description: str) -> str:
    lines = _plain_lines(description)
    collected: list[str] = []
    collecting = False
    for line in lines:
        normalized_line = normalize_text(line)
        if NON_REQUIREMENTS_HEADERS.search(normalized_line):
            collecting = False
        header = REQUIREMENTS_HEADERS.search(normalized_line)
        if header:
            collecting = True
            normalized_line = normalized_line[header.end() :].lstrip(" :.-")
        if collecting and normalized_line:
            collected.append(normalized_line)

    explicit_experience_lines = [
        normalize_text(line)
        for line in lines
        if (
            YEARS_OF_EXPERIENCE.search(normalize_text(line))
            or MINIMUM_YEARS_OF_EXPERIENCE.search(normalize_text(line))
            or EXPERIENCE_RANGE.search(normalize_text(line))
        )
        and not OPTIONAL_MARKERS.search(normalize_text(line))
    ]
    return "\n".join([*collected, *explicit_experience_lines])


def _functional_lines(description: str) -> list[str]:
    lines = _plain_lines(description)
    kept: list[str] = []
    in_boilerplate = False
    for line in lines:
        normalized_line = normalize_text(line)
        if BOILERPLATE_SECTION_HEADERS.search(normalized_line):
            in_boilerplate = True
            continue
        if FUNCTIONAL_SECTION_HEADERS.search(normalized_line):
            in_boilerplate = False
        if not in_boilerplate:
            kept.append(line)
    return kept


def _exceeds_senior_years(requirements: str) -> bool:
    range_spans: list[tuple[int, int]] = []
    for match in EXPERIENCE_RANGE.finditer(requirements):
        range_spans.append(match.span())
        if int(match.group("min_years")) >= 5:
            return True

    def _years_inside_range(y_start: int, y_end: int) -> bool:
        return any(r_start <= y_start and y_end <= r_end for r_start, r_end in range_spans)

    for pattern in (YEARS_OF_EXPERIENCE, MINIMUM_YEARS_OF_EXPERIENCE):
        for match in pattern.finditer(requirements):
            if _years_inside_range(*match.span("years")):
                continue
            if int(match.group("years")) >= 5:
                return True
    return False


def _excluded_seniority(
    job: JobPosting,
    requirements: str,
    allow_internships: bool,
) -> str | None:
    title = normalize_text(job.title)
    for pattern in TITLE_EXCLUSIONS:
        if re.search(pattern, title):
            return "senioridade excluída no título"
    if not allow_internships and re.search(INTERNSHIP_TERMS, title):
        return "estágio/internship não habilitado na configuração"
    if not allow_internships and re.search(INTERNSHIP_TERMS, requirements):
        return "descrição exige estágio/internship"

    if _exceeds_senior_years(requirements):
        return "requisito de experiência indica perfil sênior (5+ anos)"
    if any(re.search(pattern, requirements) for pattern in SENIOR_REQUIREMENT_PATTERNS):
        return "requisitos da descrição indicam perfil sênior"
    return None


def _split_clauses(text: str) -> list[str]:
    return [
        clause.strip()
        for clause in re.split(r"[\n.!?;•]+", text)
        if clause.strip()
    ]


def _required_stack_term(
    text: str,
    title: str,
    pattern: re.Pattern[str],
) -> bool:
    if pattern.search(title):
        return True
    return any(
        pattern.search(clause)
        and not OPTIONAL_MARKERS.search(clause)
        and not NEGATION_MARKERS.search(clause)
        for clause in _split_clauses(text)
    )


def _has_react_as_primary_ui(text: str, title: str) -> bool:
    if ALTERNATIVE_UI_STACK.search(title) and not (
        REACT_WEB.search(title) or NEXT_JS.search(title)
    ):
        return False
    if REACT_WEB.search(title) or NEXT_JS.search(title):
        return True
    return _required_stack_term(text, title, REACT_WEB) or _required_stack_term(
        text, title, NEXT_JS
    )


def _has_make_tool(raw_clause: str, normalized_clause: str) -> bool:
    if re.search(r"\bmake\.com\b", normalized_clause):
        return True
    if not re.search(r"\bmake\b", normalized_clause):
        return False
    return bool(
        re.search(r"\bMake\b", raw_clause) or MAKE_TOOL_CONTEXT.search(normalized_clause)
    )


def _is_ai_automation_focus(job: JobPosting, raw_functional_text: str) -> bool:
    title = normalize_text(job.title)
    if NON_TECHNICAL_AI_TITLE.search(title):
        return False

    raw_clauses = _split_clauses(f"{job.title}\n{raw_functional_text}")
    positive_pairs = [
        (raw_clause, normalize_text(raw_clause))
        for raw_clause in raw_clauses
        if not NEGATION_MARKERS.search(normalize_text(raw_clause))
    ]
    positive_text = " ".join(norm for _, norm in positive_pairs)
    if not positive_text:
        return False

    has_strong_signal = False
    for raw_clause, norm_clause in positive_pairs:
        if AI_PRODUCTIVITY_NOISE.search(norm_clause):
            continue
        if DEDICATED_AI_AUTOMATION_SIGNAL.search(norm_clause) or _has_make_tool(
            raw_clause, norm_clause
        ):
            has_strong_signal = True
            break
        if GENERIC_AI_TERM.search(norm_clause) and AI_CONTEXTUAL_PAIRING.search(norm_clause):
            has_strong_signal = True
            break

    if not has_strong_signal and GENERIC_AI_TERM.search(title):
        has_strong_signal = True

    if not has_strong_signal:
        return False

    has_technical_evidence = bool(
        AI_TECHNICAL_EVIDENCE.search(positive_text)
        or any(_has_make_tool(raw_c, norm_c) for raw_c, norm_c in positive_pairs)
    )
    return bool(AI_PRACTICAL_FOCUS.search(positive_text) and has_technical_evidence)


def evaluate_job_eligibility(
    job: JobPosting,
    *,
    allow_internships: bool = False,
) -> EligibilityDecision:
    title = normalize_text(job.title)
    functional_lines = _functional_lines(job.description)
    raw_functional_text = "\n".join(functional_lines)
    functional_text = normalize_text(raw_functional_text)
    text = f"{title}\n{functional_text}"
    requirements = _requirements_text(job.description)

    seniority_reason = _excluded_seniority(job, requirements, allow_internships)
    if seniority_reason:
        return EligibilityDecision(False, None, seniority_reason)

    if is_mobile_focused_job(job.title, job.description):
        return EligibilityDecision(
            False,
            None,
            "vaga com foco em desenvolvimento mobile nativo sem trilha web elegível",
        )

    if _is_ai_automation_focus(job, raw_functional_text):
        return EligibilityDecision(
            True,
            "ai_automation",
            "foco técnico em automação, agentes ou integração de IA",
        )

    has_react = _has_react_as_primary_ui(text, title)
    has_backend = _required_stack_term(text, title, BACKEND_STACK)
    title_has_react = bool(REACT_WEB.search(title) or NEXT_JS.search(title))
    title_has_backend_stack = bool(BACKEND_STACK.search(title))
    is_generic_dev_title = bool(
        GENERIC_DEV_TITLE.search(title) and not BACKEND_ONLY_TITLE.search(title)
    )

    is_fullstack_role = bool(
        FULLSTACK_ROLE.search(title)
        or (title_has_react and title_has_backend_stack)
        or (is_generic_dev_title and FULLSTACK_ROLE.search(functional_text))
    )
    if is_fullstack_role:
        if has_react and has_backend:
            return EligibilityDecision(
                True,
                "fullstack",
                "Fullstack exige React e Python/Node.js ou framework correspondente",
            )
        return EligibilityDecision(
            False,
            None,
            "vaga fora das trilhas Frontend React, Fullstack React + Python/Node.js "
            "ou Automação de IA técnica",
        )

    is_frontend_role = bool(
        FRONTEND_ROLE.search(title)
        or (title_has_react and not BACKEND_ONLY_TITLE.search(title))
        or (is_generic_dev_title and FRONTEND_ROLE.search(functional_text))
    )
    if is_frontend_role and has_react:
        return EligibilityDecision(
            True,
            "frontend",
            "Frontend exige React/Next.js como stack principal de interface",
        )

    return EligibilityDecision(
        False,
        None,
        "vaga fora das trilhas Frontend React, Fullstack React + Python/Node.js "
        "ou Automação de IA técnica",
    )
