import asyncio
import hashlib
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from langdetect import DetectorFactory, LangDetectException, detect_langs

from models import JobPosting

DetectorFactory.seed = 0

logger = logging.getLogger(__name__)
MAX_JOB_AGE_DAYS = 14
KEYWORDS = [
    "frontend",
    "front-end",
    "react",
    "next.js",
    "nextjs",
    "fullstack",
    "full-stack",
    "automacao",
    "n8n",
    "langchain",
    "crewai",
    "llm",
    "mcp",
    "rag",
    "agentes ia",
    "inteligencia artificial",
]
IGNORED_KEYWORD_TERMS = {
    "de",
    "desenvolvedor",
    "desenvolvedora",
    "developer",
    "engenheiro",
    "engenheira",
    "engineer",
    "software",
    "junior",
    "júnior",
    "pleno",
    "senior",
    "sênior",
}


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def is_within_recent_days(
    posted_at: str | None,
    max_age_days: int = MAX_JOB_AGE_DAYS,
    now: datetime | None = None,
) -> bool:
    if max_age_days < 0:
        raise ValueError("max_age_days cannot be negative.")
    if not posted_at or not posted_at.strip():
        return True

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    normalized = normalize_text(posted_at.strip())
    recent_labels = (
        "today",
        "just posted",
        "recently posted",
        "agora",
        "agora mesmo",
        "hoje",
        "ontem",
        "yesterday",
    )
    if normalized in recent_labels:
        return True

    raw_posted_at = posted_at.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_posted_at):
        try:
            published_date = date.fromisoformat(raw_posted_at)
        except ValueError:
            return True
        age_days = (current_time.date() - published_date).days
        return 0 <= age_days <= max_age_days

    relative_pattern = re.compile(
        r"\b(?:(?:ha)\s*)?(?P<amount>\d+|um|uma|one)(?P<plus>\+)?\s*"
        r"(?P<unit>minute|minutes|minuto|minutos|hour|hours|hora|horas|"
        r"day|days|dia|dias|week|weeks|semana|semanas|month|months|mes|meses|"
        r"year|years|ano|anos)\b"
        r"(?:\s+ago|\s+atras)?\b"
    )
    relative_match = relative_pattern.search(normalized)
    if relative_match:
        amounts = {"um": 1, "uma": 1, "one": 1}
        amount_text = relative_match.group("amount")
        amount = int(amount_text) if amount_text.isdigit() else amounts[amount_text]
        unit = relative_match.group("unit")
        unit_days = {
            "minute": 1 / 1440,
            "minutes": 1 / 1440,
            "minuto": 1 / 1440,
            "minutos": 1 / 1440,
            "hour": 1 / 24,
            "hours": 1 / 24,
            "hora": 1 / 24,
            "horas": 1 / 24,
            "day": 1,
            "days": 1,
            "dia": 1,
            "dias": 1,
            "week": 7,
            "weeks": 7,
            "semana": 7,
            "semanas": 7,
            "month": 30,
            "months": 30,
            "mes": 30,
            "meses": 30,
            "year": 365,
            "years": 365,
            "ano": 365,
            "anos": 365,
        }
        age_days = amount * unit_days[unit]
        preceding_text = normalized[: relative_match.start()]
        if re.search(r"\b(?:mais de|more than|over|older than)\s*$", preceding_text):
            return age_days < max_age_days
        if relative_match.group("plus"):
            return age_days < max_age_days
        return age_days <= max_age_days

    try:
        published = datetime.fromisoformat(raw_posted_at.replace("Z", "+00:00"))
    except ValueError:
        try:
            published_date = date.fromisoformat(raw_posted_at)
        except ValueError:
            for date_format in ("%d/%m/%Y", "%Y/%m/%d"):
                try:
                    published_date = datetime.strptime(
                        raw_posted_at, date_format
                    ).date()
                    break
                except ValueError:
                    continue
            else:
                return True
        age_days = (current_time.date() - published_date).days
        return 0 <= age_days <= max_age_days
    except OverflowError:
        return True

    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    age = current_time - published.astimezone(timezone.utc)
    return timedelta(0) <= age <= timedelta(days=max_age_days)


def is_within_recent_hours(
    posted_at: str | None,
    max_age_hours: int = 24,
    now: datetime | None = None,
    clock_skew: timedelta = timedelta(minutes=5),
) -> bool:
    if max_age_hours < 0:
        raise ValueError("max_age_hours cannot be negative.")
    if not posted_at or not posted_at.strip():
        return True

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    raw_posted_at = posted_at.strip()
    normalized = normalize_text(raw_posted_at)
    if normalized in {
        "today",
        "just posted",
        "recently posted",
        "agora",
        "agora mesmo",
        "hoje",
        "yesterday",
        "ontem",
    }:
        return True

    relative_pattern = re.compile(
        r"\b(?P<amount>\d+|um|uma)\s*"
        r"(?P<unit>minutes?|mins?|minutos?|hours?|hrs?|horas?|h|days?|dias?|d|"
        r"weeks?|semanas?|months?|mes(?:es)?|years?|anos?)\b"
        r"(?:\s+ago|\s+atras)?\b"
    )
    relative_match = relative_pattern.search(normalized)
    if relative_match:
        amount_text = relative_match.group("amount")
        amount = int(amount_text) if amount_text.isdigit() else 1
        unit = relative_match.group("unit")
        if unit.startswith(("minute", "minuto", "min")):
            elapsed = timedelta(minutes=amount)
        elif unit.startswith(("hour", "hora", "hr")) or unit == "h":
            elapsed = timedelta(hours=amount)
        elif unit.startswith(("day", "dia")) or unit == "d":
            elapsed = timedelta(days=amount)
        elif unit.startswith(("week", "semana")):
            elapsed = timedelta(weeks=amount)
        elif unit.startswith(("month", "mes")):
            elapsed = timedelta(days=30 * amount)
        else:
            elapsed = timedelta(days=365 * amount)
        return elapsed <= timedelta(hours=max_age_hours) + clock_skew

    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_posted_at):
            published_date = date.fromisoformat(raw_posted_at)
            earliest_acceptable_date = (
                current_time - timedelta(hours=max_age_hours) - clock_skew
            ).date()
            return published_date >= earliest_acceptable_date
        published = datetime.fromisoformat(raw_posted_at.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        for date_format in ("%d/%m/%Y", "%Y/%m/%d"):
            try:
                published_date = datetime.strptime(
                    raw_posted_at, date_format
                ).date()
                earliest_acceptable_date = (
                    current_time - timedelta(hours=max_age_hours) - clock_skew
                ).date()
                return published_date >= earliest_acceptable_date
            except ValueError:
                continue
        return True

    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    age = current_time - published.astimezone(timezone.utc)
    return -clock_skew <= age <= timedelta(hours=max_age_hours) + clock_skew


def is_excluded_seniority_title(title: str) -> bool:
    normalized = normalize_text(title)
    excluded_patterns = (
        r"\b(?:senior|sr\.?)\b",
        r"\bstaff\b",
        r"\bprincipal\b",
        r"\b(?:lead|lider)\b",
        r"\bhead\b",
        r"\b(?:especialista|specialist)\b",
        r"\b(?:gestor|gestora|gerente|manager)\b",
        r"\b(?:diretor|diretora|director)\b",
        r"\b(?:architect|arquiteto|arquiteta)\b",
    )
    return any(re.search(pattern, normalized) for pattern in excluded_patterns)


def is_mobile_focused_job(title: str, description: str) -> bool:
    normalized_title = normalize_text(title)
    normalized_description = normalize_text(description)
    mobile_web_title = re.search(
        r"\b(?:mobile\s+web|web\s+mobile|mobile[- ]first\s+web)\b",
        normalized_title,
    )
    native_title_patterns = (
        r"\bandroid\b",
        r"\bios\b",
        r"\breact\s*native\b",
        r"\bflutter\b",
        r"\b(?:app|aplicativo|aplicativos)\s+"
        r"(?:developer|desenvolvedor|desenvolvedora|engineer)\b",
        r"\b(?:desenvolvedor|desenvolvedora|developer|engineer)\s+"
        r"(?:de\s+)?(?:app|aplicativo|aplicativos)\b",
    )
    if mobile_web_title and not any(
        re.search(pattern, normalized_title) for pattern in native_title_patterns
    ):
        return False

    mobile_title_patterns = (
        r"\bmobile\b",
        *native_title_patterns,
    )
    if any(re.search(pattern, normalized_title) for pattern in mobile_title_patterns):
        return True

    mobile_description_patterns = (
        r"\breact\s*native\b",
        r"\bflutter\b",
        r"\b(?:desenvolvimento|desenvolver|desenvolvendo|desenvolve)\s+"
        r"(?:de\s+)?(?:aplicativos?|apps?)\s+(?:moveis|mobile|nativos?)\b",
        r"\b(?:mobile|android|ios)\s+apps?\b",
        r"\b(?:aplicativos?|apps?)\s+(?:moveis|mobile|nativos?)\b",
        r"\b(?:ios|android)\s+(?:development|applications?|apps?)\b",
        r"\b(?:swift|kotlin)\b.{0,50}\b(?:mobile|app|android|ios)\b",
        r"\b(?:mobile|app|android|ios)\b.{0,50}\b(?:swift|kotlin)\b",
    )
    return any(
        re.search(pattern, normalized_description)
        for pattern in mobile_description_patterns
    )


def is_php_focused_job(title: str, description: str) -> bool:
    normalized_title = normalize_text(title)
    normalized_description = normalize_text(description)
    php_terms = r"\b(?:php|laravel|symfony|wordpress|drupal)\b"
    if re.search(php_terms, normalized_title):
        return True

    optional_markers = (
        "diferencial",
        "desejavel",
        "nice to have",
        "a plus",
        "bonus",
    )
    php_requirement = re.compile(
        r"\b(?:php|laravel|symfony|wordpress|drupal)\b.{0,80}"
        r"\b(?:obrigatori|necessari|requerid|requer|exigid|requirement|"
        r"required|must|experiencia|conhecimento|dominio|stack|backend|"
        r"desenvolvimento|desenvolver)\b"
        r"|\b(?:obrigatori|necessari|requerid|requer|exigid|requirement|"
        r"required|must|experiencia|conhecimento|dominio|stack|backend|"
        r"desenvolvimento|desenvolver)\b.{0,80}"
        r"\b(?:php|laravel|symfony|wordpress|drupal)\b"
    )
    for clause in re.split(r"[\n.!?;,]+", normalized_description):
        if not re.search(php_terms, clause):
            continue
        if any(marker in clause for marker in optional_markers):
            continue
        if re.search(r"\b(?:laravel|symfony|wordpress|drupal)\b", clause):
            return True
        if php_requirement.search(clause):
            return True
    return False


def requires_english(text: str) -> bool:
    normalized = normalize_text(text)
    optional_markers = (
        "diferencial",
        "desejavel",
        "preferencial",
        "nice to have",
        "a plus",
        "bonus",
        "advantage",
    )
    required_markers = (
        "obrigatori",
        "necessari",
        "requerid",
        "requer",
        "exigid",
        "exigencia",
        "requisito",
        "requirement",
        "imprescind",
        "mandatory",
        "required",
        "must",
        "fluente",
        "fluent",
        "fluenc",
        "fluencia",
        "proficien",
        "avancad",
        "intermediari",
        "basic",
        "basico",
    )
    clauses = re.split(r"[\n.!?;,]+", normalized)
    for clause in clauses:
        if not re.search(r"\b(?:ingles|english)\b", clause):
            continue
        if any(marker in clause for marker in optional_markers):
            continue
        if re.search(
            r"\b(?:nao|not)\b.{0,25}\b"
            r"(?:obrigatori|necessari|requerid|requisito|requirement|exigid|"
            r"imprescind|required|mandatory)\w*",
            clause,
        ):
            continue
        if re.search(
            r"\b(?:not|no)\b.{0,25}\b(?:require|requires|need|needed)\b",
            clause,
        ):
            continue
        if any(marker in clause for marker in required_markers):
            return True
        if re.search(
            r"\b(?:exige|exigem|exigimos|requer|requerem|requeremos|require|requires)\b",
            clause,
        ):
            return True
    return False


def is_english_description(description: str) -> bool:
    alphabetical_characters = sum(character.isalpha() for character in description)
    if alphabetical_characters < 80:
        return False
    try:
        languages = detect_langs(description)
    except LangDetectException:
        return False
    return any(
        language.lang == "en" and language.prob >= 0.85 for language in languages
    )


BRAZIL_ELIGIBILITY_INDICATORS = (
    "brazil",
    "brazilian",
    "brasil",
    "brasileiro",
    "brasileira",
    "sao paulo",
    "rio de janeiro",
    "belo horizonte",
    "curitiba",
    "porto alegre",
    "florianopolis",
    "recife",
    "campinas",
    "brasilia",
    "fortaleza",
    "salvador",
    "goiania",
    "manaus",
    "belem",
    "sao luis",
    "vitoria",
    "natal",
    "joao pessoa",
    "maceio",
    "teresina",
    "campo grande",
    "cuiaba",
    "aracaju",
    "joinville",
    "londrina",
    "maringa",
    "ribeirao preto",
    "sorocaba",
    "sao jose dos campos",
    "latam",
    "latin america",
    "south america",
    "anywhere",
)
WORK_MODEL_ONLY_LOCATION_TERMS = re.compile(
    r"\b(?:100%|full(?:y)?|trabalho|vaga|modelo|modalidade)?\s*"
    r"(?:remoto|remote|home office|hibrido|hybrid|presencial|on[- ]?site|"
    r"flexivel|flexible)\b",
    re.IGNORECASE,
)
UNINFORMED_LOCATION_TERMS = re.compile(
    r"\b(?:nao informado|not informed|nao informada|not specified|a combinar)\b",
    re.IGNORECASE,
)
PORTUGUESE_TEXT_CUES = re.compile(
    r"\b(?:desenvolvedor(?:a)?|engenheiro(?:a)?|programador(?:a)?|analista|"
    r"estagio|estagiari[oa]|pleno|vaga|requisitos?|qualificacoes|"
    r"diferencial|diferenciais|beneficios|experiencia|conhecimento|"
    r"automacao|automacoes|inteligencia|solucoes|integracoes|aplicacoes|"
    r"trabalho|trabalhar|atuar|atuacao|desenvolver|construir|criar|"
    r"voce|nosso|nossa|empresa|remoto|hibrido|presencial|obrigatori[oa]|"
    r"desejavel)\b",
    re.IGNORECASE,
)
EXCLUSIVE_FOREIGN_LOCATION_PATTERNS = (
    r"\b(?:u\.s\.|us|usa|united states|estados unidos) only\b",
    r"\b(?:eu|european union|europe|uk|united kingdom|canada) only\b",
    r"\b(?:germany|france|india|australia) only\b",
    r"\bemea\b",
    r"\b(?:must be )?(?:legally )?authori[sz]ed to work in (?:the )?"
    r"(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|eu|"
    r"european union|europe|emea)\b",
    r"\b(?:must )?(?:reside|be located|be based) only in "
    r"(?:the )?(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|european union|europe|emea)\b",
    r"\b(?:u\.s\.|us|usa|united states|canada|uk|united kingdom) residents only\b",
    r"\bonly (?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|european union|europe|emea)(?:-based)? residents?\b",
    r"\bonly open to (?:candidates|applicants|residents) (?:located in|from|in) "
    r"(?:the )?(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|europe|emea)\b",
    r"\b(?:must|should) be (?:based|located) in "
    r"(?:the )?(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|european union|europe|emea)\b",
    r"\banywhere (?:in|within) (?:the )?(?:u\.s\.|us|usa|united states|"
    r"canada|uk|united kingdom|eu|european union|europe|emea)\b",
    r"\b(?:must|should) (?:reside|live|be located|be based) in "
    r"(?:the )?(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|european union|europe|emea)\b",
    r"\bonly (?:for )?(?:residents?|candidates?|applicants?) (?:of|from|in) "
    r"(?:the )?(?:u\.s\.|us|usa|united states|canada|uk|united kingdom|"
    r"eu|european union|europe|emea)\b",
)
NATIVE_BRAZILIAN_SOURCES = {"gupy", "programathor", "remotar"}


def _is_uninformed_location(location: str) -> bool:
    stripped = UNINFORMED_LOCATION_TERMS.sub(" ", normalize_text(location))
    stripped = re.sub(r"[\s,;|/\\\-_.()]+", "", stripped)
    return not stripped


def _is_work_model_only_location(location: str) -> bool:
    stripped = WORK_MODEL_ONLY_LOCATION_TERMS.sub(" ", normalize_text(location))
    stripped = UNINFORMED_LOCATION_TERMS.sub(" ", stripped)
    stripped = re.sub(r"[\s,;|/\\\-_.()]+", "", stripped)
    return not stripped


def _is_portuguese_job(job: JobPosting) -> bool:
    sample = f"{job.title}\n{job.description}".strip()
    if not sample:
        return False
    alphabetical_characters = sum(character.isalpha() for character in sample)
    if alphabetical_characters >= 40:
        try:
            languages = detect_langs(sample)
        except LangDetectException:
            languages = []
        if any(language.lang == "pt" and language.prob >= 0.7 for language in languages):
            return True
        if any(language.lang == "en" and language.prob >= 0.85 for language in languages):
            return False

    normalized = normalize_text(sample)
    cue_matches = {match.group(0) for match in PORTUGUESE_TEXT_CUES.finditer(normalized)}
    has_pt_diacritics = bool(re.search(r"[ãõç]", sample.casefold()))
    return len(cue_matches) >= 2 or (has_pt_diacritics and len(cue_matches) >= 1)


def is_brazil_eligible_job(job: JobPosting) -> bool:
    text = normalize_text(f"{job.location}\n{job.title}\n{job.description}")
    text = re.sub(r"[-_/]+", " ", text)
    if any(re.search(pattern, text) for pattern in EXCLUSIVE_FOREIGN_LOCATION_PATTERNS):
        return False

    if _is_uninformed_location(job.location):
        return True

    source = normalize_text(job.source)
    if source in NATIVE_BRAZILIAN_SOURCES:
        return True
    if source == "github":
        repository_parts = normalize_text(job.company).strip("/").split("/")
        if any(
            part in {"br", "brasil", "brazil"}
            or part.endswith(("br", "brasil", "brazil"))
            for part in repository_parts
        ):
            return True

    if any(
        re.search(rf"(?<!\w){re.escape(indicator)}(?!\w)", text)
        for indicator in BRAZIL_ELIGIBILITY_INDICATORS
    ):
        return True

    return _is_work_model_only_location(job.location) and _is_portuguese_job(job)


def matches_keywords(text: str, keywords: list[str]) -> bool:
    normalized_text = normalize_text(text)
    for keyword in keywords:
        terms = [
            term
            for term in normalize_text(keyword).split()
            if term not in IGNORED_KEYWORD_TERMS
        ]
        if terms and all(
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_text)
            for term in terms
        ):
            return True
    return not keywords


def stable_job_id(source: str, url: str) -> str:
    return hashlib.sha256(f"{source}:{url}".encode()).hexdigest()


def work_model(location: str, description: str) -> str:
    text = f"{location} {description}".lower()
    if "remoto" in text or "remote" in text:
        return "Remoto"
    if "híbrido" in text or "hybrid" in text:
        return "Híbrido"
    if "presencial" in text or "on-site" in text:
        return "Presencial"
    return "Não informado"


def text_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(str(item) for item in value.values() if item)
    if isinstance(value, list):
        return " ".join(text_value(item) for item in value if item)
    return ""


def as_job(
    source: str,
    company: str,
    title: str,
    url: str,
    description: str = "",
    location: str = "",
    employment_type: str = "",
    posted_at: str | None = None,
) -> JobPosting | None:
    if not title or not url.startswith(("https://", "http://")):
        return None
    return JobPosting(
        id=stable_job_id(source, url),
        source=source,
        company=company or "Empresa não informada",
        title=title,
        url=url,
        description=description,
        location=location,
        work_model=work_model(location, description),
        employment_type=employment_type,
        posted_at=posted_at,
    )


async def retry_request(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    attempts: int = 3,
) -> httpx.Response:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = await client.get(url, params=params)
            if response.status_code == 429 or response.status_code >= 500:
                response.raise_for_status()
            response.raise_for_status()
            return response
        except (httpx.HTTPError, httpx.TimeoutException) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                await asyncio.sleep(min(2**attempt, 8))
    assert last_error is not None
    raise last_error


async def collect_independently(
    collectors: list[tuple[str, Callable[[], Awaitable[list[JobPosting]]]]],
) -> list[JobPosting]:
    jobs, _ = await collect_independently_with_errors(collectors)
    return jobs


async def collect_independently_with_errors(
    collectors: list[tuple[str, Callable[[], Awaitable[list[JobPosting]]]]],
) -> tuple[list[JobPosting], list[str]]:
    async def run(name: str, collect: Callable[[], Awaitable[list[JobPosting]]]):
        try:
            return name, await collect(), None
        except Exception:
            logger.exception("collector_failed", extra={"source": name})
            return name, [], name

    results = await asyncio.gather(*(run(name, collect) for name, collect in collectors))
    return (
        [job for _, batch, _ in results for job in batch],
        [name for name, _, error in results if error],
    )
