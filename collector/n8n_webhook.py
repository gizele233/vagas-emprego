from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError

from collector.base import (
    is_brazil_eligible_job,
    is_excluded_seniority_title,
    is_english_description,
    is_mobile_focused_job,
    is_within_recent_hours,
    normalize_text,
    requires_english,
    stable_job_id,
    work_model,
)
from matcher.eligibility import evaluate_job_eligibility
from matcher.scorer import score_job
from models import JobPosting, JobSource
from notifier.telegram import format_message
from renderer.service import render_pdf
from storage.database import JobDatabase
from tailor.service import tailor_resume

logger = logging.getLogger(__name__)
MAX_BODY_SIZE = 1_000_000


class AlertJob(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    source: JobSource
    id: str | None = Field(default=None, min_length=1, max_length=128)
    title: str = Field(min_length=1)
    company: str = "Empresa não informada"
    url: HttpUrl
    description: str = ""
    location: str = ""
    work_model: str = "Não informado"
    employment_type: str = ""
    posted_at: str | None = None


def parse_alert_job(payload: Any) -> AlertJob:
    if not isinstance(payload, dict) or "jobs" in payload:
        raise ValueError("Envie exatamente um objeto de vaga.")
    return AlertJob.model_validate(payload)


def process_alert(
    alert: AlertJob,
    database: JobDatabase,
    resume: dict[str, Any],
    output_dir: str,
    minimum_score: int,
    allow_internships: bool = False,
) -> dict[str, Any]:
    job = JobPosting(
        id=alert.id or stable_job_id(alert.source, str(alert.url)),
        source=alert.source,
        title=alert.title,
        company=alert.company or "Empresa não informada",
        url=alert.url,
        description=alert.description,
        location=alert.location,
        work_model=(
            alert.work_model
            if alert.work_model != "Não informado"
            else work_model(alert.location, alert.description)
        ),
        employment_type=alert.employment_type,
        posted_at=alert.posted_at,
    )

    if (
        database.was_notified(job.id)
        or database.delivery_was_claimed(job.id)
        or database.has_duplicate_identity(job)
    ):
        return {
            "passed": False,
            "duplicate": True,
            "job_id": job.id,
            "reason": "A vaga já foi reservada para envio ao Telegram.",
        }

    if normalize_text(job.work_model) in {"hibrido", "hybrid", "presencial", "on-site"}:
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": f"Vaga descartada: modelo de trabalho {job.work_model} não é remoto.",
        }

    if not is_brazil_eligible_job(job):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": "Vaga descartada: localização não elegível para Brasil/LATAM.",
        }

    if is_excluded_seniority_title(job.title):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": (
                "Vaga descartada: senioridade acima de Pleno ou título de gestão/"
                "liderança técnica."
            ),
        }

    if is_mobile_focused_job(job.title, job.description):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": "Vaga descartada: foco em desenvolvimento mobile.",
        }

    if requires_english(f"{job.title}\n{job.description}"):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": "Vaga descartada: exige inglês.",
        }

    if is_english_description(job.description):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": "Vaga descartada: descrição em inglês.",
        }

    eligibility = evaluate_job_eligibility(
        job,
        allow_internships=allow_internships,
    )
    if not eligibility.eligible:
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": f"Vaga descartada: {eligibility.reason}.",
        }

    if not is_within_recent_hours(job.posted_at, max_age_hours=24):
        return {
            "passed": False,
            "rejected": True,
            "job": job.model_dump(mode="json"),
            "reason": "Vaga descartada: publicada há mais de 24 horas.",
        }

    saved = database.save_job(job)
    if not saved and not database.has_job(job.id):
        return {
            "passed": False,
            "duplicate": True,
            "job_id": job.id,
            "reason": "A vaga já foi registrada por outra fonte.",
        }
    match = database.get_match(job.id)
    if match is None:
        if allow_internships:
            match = asyncio.run(
                score_job(job, resume, allow_internships=True)
            )
        else:
            match = asyncio.run(score_job(job, resume))
        database.save_match(job.id, match)
    result: dict[str, Any] = {
        "passed": match.score >= minimum_score,
        "job": job.model_dump(mode="json"),
        "match": match.model_dump(),
    }
    if not result["passed"]:
        return result

    tailored = asyncio.run(tailor_resume(job, match, resume))
    pdf_path = render_pdf(resume, tailored, output_dir, job.company)
    if not database.claim_delivery(job.id):
        return {
            "passed": False,
            "duplicate": True,
            "job_id": job.id,
            "reason": "A vaga já foi reservada para envio ao Telegram.",
        }
    result.update(
        {
            "tailored_resume": tailored.model_dump(),
            "telegram_message": format_message(job, match, tailored),
            "pdf_filename": pdf_path.name,
            "pdf_base64": base64.b64encode(pdf_path.read_bytes()).decode("ascii"),
        }
    )
    return result


class N8nProcessingServer:
    def __init__(
        self,
        host: str,
        port: int,
        token: str,
        database: JobDatabase,
        resume: dict[str, Any],
        output_dir: str,
        minimum_score: int,
        allow_internships: bool = False,
    ) -> None:
        if not token or len(token) < 24:
            raise RuntimeError(
                "Defina N8N_INGEST_TOKEN com pelo menos 24 caracteres aleatórios."
            )
        if not 0 <= minimum_score <= 100:
            raise ValueError("MIN_MATCH_SCORE deve estar entre 0 e 100.")
        self.database = database
        self.token = token
        self.resume = resume
        self.output_dir = output_dir
        self.minimum_score = minimum_score
        self.allow_internships = allow_internships
        self.server = self._create_server(host, port)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="n8n-job-processing",
            daemon=True,
        )

    def _create_server(self, host: str, port: int) -> ThreadingHTTPServer:
        database = self.database
        expected_token = self.token
        resume = self.resume
        output_dir = self.output_dir
        minimum_score = self.minimum_score
        allow_internships = self.allow_internships

        class RequestHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                logger.info("n8n_processing_http", extra={"request": format % args})

            def respond(self, status: int, body: dict[str, Any]) -> None:
                encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:
                parsed_path = urlsplit(self.path)
                if parsed_path.path == "/health":
                    self.respond(200, {"ok": True})
                    return
                if parsed_path.path != "/rejected-jobs":
                    self.respond(404, {"error": "not_found"})
                    return

                authorization = self.headers.get("Authorization", "")
                supplied_token = authorization.removeprefix("Bearer ").strip()
                if not hmac.compare_digest(supplied_token, expected_token):
                    self.respond(401, {"error": "unauthorized"})
                    return

                query = parse_qs(parsed_path.query)
                try:
                    limit = int(query.get("limit", ["100"])[0])
                    offset = int(query.get("offset", ["0"])[0])
                except ValueError:
                    self.respond(400, {"error": "invalid_pagination"})
                    return
                if not 1 <= limit <= 500 or offset < 0:
                    self.respond(400, {"error": "invalid_pagination"})
                    return

                count, jobs = database.rejected_jobs(minimum_score, limit, offset)
                self.respond(
                    200,
                    {
                        "minimum_score": minimum_score,
                        "count": count,
                        "limit": limit,
                        "offset": offset,
                        "jobs": jobs,
                    },
                )

            def do_POST(self) -> None:
                route = urlsplit(self.path).path
                if route not in ("/process-job", "/delivery-status"):
                    self.respond(404, {"error": "not_found"})
                    return

                authorization = self.headers.get("Authorization", "")
                supplied_token = authorization.removeprefix("Bearer ").strip()
                if not hmac.compare_digest(supplied_token, expected_token):
                    self.respond(401, {"error": "unauthorized"})
                    return
                if self.headers.get_content_type() != "application/json":
                    self.respond(415, {"error": "content_type_must_be_json"})
                    return
                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self.respond(400, {"error": "invalid_content_length"})
                    return
                if content_length <= 0 or content_length > MAX_BODY_SIZE:
                    self.respond(413, {"error": "invalid_or_oversized_body"})
                    return
                try:
                    payload = json.loads(self.rfile.read(content_length))
                    if route == "/process-job":
                        alert = parse_alert_job(payload)
                    else:
                        if not isinstance(payload, dict):
                            raise ValueError("Expected a JSON object.")
                        job_id = payload.get("job_id")
                        if not isinstance(job_id, str) or not job_id:
                            raise ValueError("job_id is required.")
                        if payload.get("status") != "sent":
                            raise ValueError("status must be sent.")
                except (
                    json.JSONDecodeError,
                    UnicodeDecodeError,
                    ValidationError,
                    ValueError,
                ):
                    self.respond(400, {"error": "invalid_request_body"})
                    return

                if route == "/delivery-status":
                    if not database.has_job(job_id):
                        self.respond(404, {"error": "job_not_found"})
                        return
                    try:
                        database.mark_notified(job_id)
                    except Exception:
                        logger.exception("delivery_status_persistence_failed")
                        self.respond(500, {"error": "delivery_status_failed"})
                        return
                    self.respond(200, {"ok": True, "job_id": job_id})
                    return

                try:
                    result = process_alert(
                        alert,
                        database,
                        resume,
                        output_dir,
                        minimum_score,
                        allow_internships,
                    )
                except Exception:
                    logger.exception("n8n_job_processing_failed")
                    self.respond(500, {"error": "job_processing_failed"})
                    return
                self.respond(200, result)

        class IngestionHTTPServer(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        return IngestionHTTPServer((host, port), RequestHandler)

    def start(self) -> None:
        self.thread.start()
        logger.info(
            "n8n_processing_api_started",
            extra={
                "host": self.server.server_address[0],
                "port": self.server.server_address[1],
            },
        )

    def stop(self) -> None:
        if self.thread.is_alive():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
