import html
import re
import unicodedata

from models import JobPosting, MatchResult, TailoredResume


def _normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _contract_label(employment_type: str, description: str = "") -> str:
    normalized_type = _normalize_text(employment_type)
    contract_types = []
    if re.search(r"\bclt\b", normalized_type):
        contract_types.append("CLT")
    if re.search(r"\b(?:pj|pessoa juridica)\b", normalized_type):
        contract_types.append("PJ")

    normalized_description = _normalize_text(description)
    clauses = re.split(r"[\n.!?;,]+", normalized_description)
    contract_context = re.compile(
        r"\b(?:contratacao|contrato|regime|modalidade|modelo|tipo de contrato)\b"
    )
    explicit_options = re.compile(
        r"\bclt\s*(?:/|ou|e|or)\s*(?:pj|pessoa juridica)\b"
        r"|\b(?:pj|pessoa juridica)\s*(?:/|ou|e|or)\s*clt\b"
    )
    for clause in clauses:
        if not (contract_context.search(clause) or explicit_options.search(clause)):
            continue
        if re.search(r"\bclt\b", clause) and "CLT" not in contract_types:
            contract_types.append("CLT")
        if re.search(r"\b(?:pj|pessoa juridica)\b", clause) and "PJ" not in contract_types:
            contract_types.append("PJ")
    return " / ".join(contract_types) if contract_types else "Não informado"


def _seniority_label(title: str, description: str) -> str:
    levels = (
        ("Estágio", r"\b(?:estagio|estagiario|estagiaria|intern|internship)\b"),
        ("Júnior", r"\b(?:junior|entry[- ]level)\b"),
        ("Pleno", r"\b(?:pleno|mid[- ]level|intermediario)\b"),
        ("Sênior", r"\b(?:senior|senioridade)\b"),
    )
    title_text = _normalize_text(title)
    title_levels = [
        label for label, pattern in levels if re.search(pattern, title_text)
    ]
    if title_levels:
        return " / ".join(title_levels)
    description_text = _normalize_text(description)
    description_levels = [
        label for label, pattern in levels if re.search(pattern, description_text)
    ]
    return " / ".join(description_levels) if description_levels else "Não informado"


def format_message(
    job: JobPosting, match: MatchResult, tailored: TailoredResume
) -> str:
    return (
        f"<b>Vaga: {html.escape(job.title)}</b>\n"
        f"Empresa: {html.escape(job.company)}\n"
        f"Aderência: <b>{match.score}/100</b>\n"
        f"Contrato: "
        f"{html.escape(_contract_label(job.employment_type, job.description))}\n"
        f"Senioridade buscada: "
        f"{html.escape(_seniority_label(job.title, job.description))}\n"
        f"<a href=\"{html.escape(str(job.url), quote=True)}\">Link para inscrição</a>"
    )
