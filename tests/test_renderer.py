import sys
from types import SimpleNamespace

from models import TailoredResume
from renderer.service import render_pdf


def test_pdf_filename_keeps_company_and_role_separate(tmp_path, monkeypatch):
    class FakeHTML:
        def __init__(self, *, string, base_url):
            self.string = string
            self.base_url = base_url

        def write_pdf(self, path):
            path.write_bytes(b"%PDF-1.4 test")

    monkeypatch.setitem(sys.modules, "weasyprint", SimpleNamespace(HTML=FakeHTML))
    tailored = TailoredResume(
        target_role="Desenvolvedora Frontend Pleno",
        tailored_summary="Resumo",
        skill_groups=[],
        experiences=[],
        projects=[],
        education=[],
        certifications_and_courses=[],
        adaptations=[],
        application_notes={},
    )

    pdf_path = render_pdf(
        {
            "candidate": {
                "full_name": "Gizele Silva",
                "contact": {},
            }
        },
        tailored,
        tmp_path,
        "BotCity",
    )

    assert pdf_path.name == "CV_gizele_BotCity_Desenvolvedora_Frontend_Pleno.pdf"
    assert pdf_path.is_file()
