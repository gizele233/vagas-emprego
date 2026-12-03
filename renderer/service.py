import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from models import TailoredResume


def safe_filename(value: str) -> str:
    value = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE)
    return value.strip("._")[:80] or "vaga"


def render_pdf(
    resume_data: dict[str, Any],
    tailored: TailoredResume,
    output_dir: str | Path,
    company: str,
) -> Path:
    try:
        from weasyprint import HTML
    except ImportError as exc:
        raise RuntimeError("WeasyPrint não está instalado.") from exc

    template_dir = Path(__file__).parent / "templates"
    environment = Environment(
        loader=FileSystemLoader(template_dir),
        autoescape=select_autoescape(("html", "xml")),
    )
    template = environment.get_template("resume.html")
    candidate = resume_data.get("candidate", {})
    html = template.render(
        candidate=candidate,
        target_role=tailored.target_role,
        tailored_summary=tailored.tailored_summary,
        skill_groups=tailored.skill_groups,
        experiences=tailored.experiences,
        projects=tailored.projects,
        education=tailored.education,
        certifications_and_courses=tailored.certifications_and_courses,
    )
    first_name = safe_filename(
        candidate.get("full_name", "candidata").split()[0].lower()
    )
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    pdf_path = output_path / (
        f"CV_{first_name}_{safe_filename(company)}_"
        f"{safe_filename(tailored.target_role)}.pdf"
    )
    HTML(string=html, base_url=str(template_dir)).write_pdf(pdf_path)
    return pdf_path
