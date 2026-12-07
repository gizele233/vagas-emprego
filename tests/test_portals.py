import asyncio
from datetime import datetime, timezone

from collector.programathor import _publication_date, collect_programathor
from collector.remotar import collect_remotar


class FakeResponse:
    def __init__(self, *, text="", payload=None):
        self.text = text
        self.payload = payload

    def json(self):
        return self.payload


def test_programathor_relative_publication_labels_normalize_to_utc():
    for label in ("Hoje", "Novo", "Nova"):
        posted_at = _publication_date("Descrição sem data explícita", label)
        parsed = datetime.fromisoformat(posted_at)
        assert parsed.tzinfo == timezone.utc


def test_programathor_parses_recent_job_details_and_discards_old_jobs(monkeypatch):
    published = datetime.now(timezone.utc).strftime("%d/%m/%Y")
    listing = """
    <div class="cell-list">
      <a href="/jobs/123-frontend-react">
        <h3>Frontend React Pleno</h3>
        <div class="cell-list-content-icon">
          <span><i class="fa fa-briefcase"></i> Empresa A</span>
          <span><i class="fas fa-map-marker-alt"></i> Remoto</span>
        </div>
        <span class="tag-list">React</span>
        <span class="tag-list">TypeScript</span>
      </a>
    </div>
    <div class="cell-list">
      <a href="/jobs/456-old-frontend"><h3>Old Frontend</h3></a>
    </div>
    """
    details = {
        "https://programathor.com.br/jobs/123-frontend-react": (
            f"<h1>Frontend React Pleno</h1><div class='wrapper-content-job-show'>"
            f"<p>Publicada em {published}</p><h3>Descrição</h3>"
            "<p>Desenvolver interfaces React e TypeScript.</p></div>"
        ),
        "https://programathor.com.br/jobs/456-old-frontend": (
            "<h1>Old Frontend</h1><p>Publicada em 01/01/2020</p>"
        ),
    }
    requested_urls = []

    async def fake_request(_client, url, params=None):
        requested_urls.append(url)
        if url.endswith("/jobs"):
            return FakeResponse(text=listing)
        return FakeResponse(text=details[url])

    async def no_wait(_delay):
        return None

    monkeypatch.setattr("collector.programathor.retry_request", fake_request)
    monkeypatch.setattr("collector.programathor.asyncio.sleep", no_wait)

    jobs = asyncio.run(collect_programathor(["frontend"], max_pages=1))

    assert len(jobs) == 1
    assert jobs[0].source == "Programathor"
    assert jobs[0].company == "Empresa A"
    assert jobs[0].location == "Remoto"
    assert "React e TypeScript" in jobs[0].description
    assert str(jobs[0].url) == (
        "https://programathor.com.br/jobs/123-frontend-react"
    )
    assert requested_urls == [
        "https://programathor.com.br/jobs",
        "https://programathor.com.br/jobs/123-frontend-react",
        "https://programathor.com.br/jobs/456-old-frontend",
    ]


def test_remotar_parses_recent_tech_jobs_and_discards_stale_or_foreign_jobs(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    payload = {
        "meta": {"last_page": 1},
        "data": [
            {
                "id": 101,
                "title": "Frontend React Developer",
                "company": {"name": "Empresa Remota"},
                "createdAt": now.isoformat(),
                "description": "<p>Vaga remota aberta para LATAM.</p>",
                "jobCategories": [{"category": {"name": "Tecnologia"}}],
                "jobTags": [{"tag": {"name": "React"}}],
                "externalLink": "https://jobs.example.com/101",
            },
            {
                "id": 102,
                "title": "Old Frontend Developer",
                "company": {"name": "Empresa Antiga"},
                "createdAt": "2020-01-01T00:00:00Z",
                "description": "React role",
                "jobCategories": [{"category": {"name": "Tecnologia"}}],
            },
            {
                "id": 103,
                "title": "Frontend React Developer",
                "company": {"name": "US Company"},
                "createdAt": now.isoformat(),
                "description": "Only US residents may apply. React role.",
                "jobCategories": [{"category": {"name": "Technology"}}],
            },
            {
                "id": 104,
                "title": "Marketing Coordinator",
                "company": {"name": "Marketing Company"},
                "createdAt": now.isoformat(),
                "description": "Marketing campaign planning.",
                "jobCategories": [{"category": {"name": "Marketing"}}],
            },
        ],
    }
    requests = []

    async def fake_request(_client, url, params=None):
        requests.append((url, params))
        return FakeResponse(payload=payload)

    async def no_wait(_delay):
        return None

    monkeypatch.setattr("collector.remotar.retry_request", fake_request)
    monkeypatch.setattr("collector.remotar.asyncio.sleep", no_wait)

    jobs = asyncio.run(collect_remotar(["frontend", "react"]))

    assert len(jobs) == 1
    assert jobs[0].source == "Remotar"
    assert jobs[0].company == "Empresa Remota"
    assert jobs[0].work_model == "Remoto"
    assert jobs[0].description.startswith("Vaga remota aberta para LATAM.")
    assert str(jobs[0].url) == "https://jobs.example.com/101"
    assert requests == [("https://api.remotar.com.br/jobs", {"active": "true", "page": 1})]
