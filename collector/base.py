import asyncio
import hashlib
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from models import JobPosting

logger = logging.getLogger(__name__)
KEYWORDS = [
    "desenvolvedor frontend",
    "frontend developer",
    "desenvolvedor fullstack",
    "fullstack developer",
    "engenheiro de software frontend",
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


def is_excluded_seniority_title(title: str) -> bool:
    normalized = normalize_text(title)
    excluded_patterns = (
        r"\b(?:especialista|specialist)\b",
        r"\b(?:gestor|gestora|gerente|manager)\b",
        r"\b(?:tech\s*lead|technical\s+lead|team\s+lead)\b",
        r"\b(?:lead|lider)\s+(?:frontend|front\s*end|software|engineering|"
        r"engineer|tecnico|de\s+tecnologia|de\s+engenharia)\b",
        r"\b(?:frontend|front\s*end|software|engineering|engineer)\s+"
        r"(?:lead|lider)\b",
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
