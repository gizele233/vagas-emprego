import sqlite3
import hashlib
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from collector.base import normalize_text
from models import JobPosting, MatchResult


class JobDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    work_model TEXT NOT NULL DEFAULT 'Não informado',
                    employment_type TEXT NOT NULL DEFAULT '',
                    posted_at TEXT,
                    collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    score INTEGER,
                    profile TEXT,
                    match_reason TEXT,
                    message_sent_at TEXT,
                    webhook_sent_at TEXT,
                    delivery_claimed_at TEXT,
                    notified_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_pending
                    ON jobs(score, notified_at);
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_aliases (
                    alias_key TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(id)
                );
                """
            )
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(jobs)")
            }
            if "message_sent_at" not in columns:
                connection.execute("ALTER TABLE jobs ADD COLUMN message_sent_at TEXT")
            if "webhook_sent_at" not in columns:
                connection.execute("ALTER TABLE jobs ADD COLUMN webhook_sent_at TEXT")
            if "delivery_claimed_at" not in columns:
                connection.execute(
                    "ALTER TABLE jobs ADD COLUMN delivery_claimed_at TEXT"
                )
                connection.execute(
                    """
                    UPDATE jobs
                    SET delivery_claimed_at=COALESCE(notified_at, webhook_sent_at)
                    WHERE notified_at IS NOT NULL OR webhook_sent_at IS NOT NULL
                    """
                )
            if connection.execute("SELECT 1 FROM job_aliases LIMIT 1").fetchone() is None:
                rows = connection.execute(
                    "SELECT id, company, title, url FROM jobs"
                ).fetchall()
                for row in rows:
                    for alias in self._aliases(
                        row["company"], row["title"], row["url"]
                    ):
                        connection.execute(
                            "INSERT OR IGNORE INTO job_aliases(alias_key, job_id) VALUES (?, ?)",
                            (alias, row["id"]),
                        )

    @staticmethod
    def _aliases(company: str, title: str, url: str) -> set[str]:
        normalized_company = " ".join(normalize_text(company).split())
        normalized_title = " ".join(normalize_text(title).split())
        aliases = set()
        if normalized_company and normalized_title:
            identity = f"{normalized_company}\x1f{normalized_title}"
            identity_hash = hashlib.sha256(identity.encode()).hexdigest()
            aliases.add(f"company-title:{identity_hash}")

        parsed = urlsplit(url)
        if parsed.scheme and parsed.netloc:
            query = [
                (key, value)
                for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                if not key.casefold().startswith("utm_")
                and key.casefold() not in {"source", "ref", "trackingid"}
            ]
            normalized_url = urlunsplit(
                (
                    parsed.scheme.casefold(),
                    parsed.netloc.casefold(),
                    parsed.path.rstrip("/") or "/",
                    urlencode(sorted(query)),
                    "",
                )
            )
            aliases.add(f"url:{normalized_url}")
        return aliases

    def has_duplicate_identity(self, job: JobPosting) -> bool:
        aliases = self._aliases(job.company, job.title, str(job.url))
        if not aliases:
            return False
        placeholders = ",".join("?" for _ in aliases)
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT 1 FROM job_aliases
                WHERE alias_key IN ({placeholders}) AND job_id != ?
                LIMIT 1
                """,
                (*aliases, job.id),
            ).fetchone()
        return row is not None

    def save_job(self, job: JobPosting) -> bool:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            aliases = self._aliases(job.company, job.title, str(job.url))
            placeholders = ",".join("?" for _ in aliases)
            if aliases:
                duplicate = connection.execute(
                    f"""
                    SELECT 1 FROM job_aliases
                    WHERE alias_key IN ({placeholders}) AND job_id != ?
                    LIMIT 1
                    """,
                    (*aliases, job.id),
                ).fetchone()
                if duplicate:
                    return False
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO jobs
                (id, source, company, title, url, description, location, work_model,
                 employment_type, posted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id,
                    job.source,
                    job.company,
                    job.title,
                    str(job.url),
                    job.description,
                    job.location,
                    job.work_model,
                    job.employment_type,
                    job.posted_at,
                ),
            )
            for alias in aliases:
                connection.execute(
                    "INSERT OR IGNORE INTO job_aliases(alias_key, job_id) VALUES (?, ?)",
                    (alias, job.id),
                )
            return cursor.rowcount == 1

    def pending_jobs(self) -> list[JobPosting]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE score IS NULL ORDER BY collected_at"
            ).fetchall()
        return [
            JobPosting(
                id=row["id"],
                source=row["source"],
                company=row["company"],
                title=row["title"],
                url=row["url"],
                description=row["description"],
                location=row["location"],
                work_model=row["work_model"],
                employment_type=row["employment_type"],
                posted_at=row["posted_at"],
            )
            for row in rows
        ]

    def save_match(self, job_id: str, result: MatchResult) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE jobs SET score=?, profile=?, match_reason=? WHERE id=?",
                (result.score, result.profile, result.reason, job_id),
            )

    def get_match(self, job_id: str) -> MatchResult | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT score, profile, match_reason FROM jobs WHERE id=?",
                (job_id,),
            ).fetchone()
        if row is None or row["score"] is None or row["profile"] is None:
            return None
        return MatchResult(
            score=row["score"],
            profile=row["profile"],
            reason=row["match_reason"] or "Aderência identificada pelo matcher.",
            passed=row["score"] >= 70,
        )

    def rejected_jobs(
        self, minimum_score: int, limit: int = 100, offset: int = 0
    ) -> tuple[int, list[dict[str, object]]]:
        with self._connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM jobs WHERE score < ?", (minimum_score,)
            ).fetchone()[0]
            rows = connection.execute(
                """
                SELECT id, source, company, title, url, description, location,
                       work_model, employment_type, posted_at, collected_at,
                       score, profile, match_reason AS reason
                FROM jobs
                WHERE score < ?
                ORDER BY collected_at DESC, id
                LIMIT ? OFFSET ?
                """,
                (minimum_score, limit, offset),
            ).fetchall()
        return count, [dict(row) for row in rows]

    def unnotified_matches(self, minimum_score: int) -> list[tuple[JobPosting, MatchResult]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM jobs
                WHERE score >= ? AND notified_at IS NULL
                ORDER BY score DESC, collected_at
                """,
                (minimum_score,),
            ).fetchall()
        pairs = []
        for row in rows:
            job = JobPosting(
                id=row["id"],
                source=row["source"],
                company=row["company"],
                title=row["title"],
                url=row["url"],
                description=row["description"],
                location=row["location"],
                work_model=row["work_model"],
                employment_type=row["employment_type"],
                posted_at=row["posted_at"],
            )
            match = MatchResult(
                score=row["score"],
                profile=row["profile"],
                reason=row["match_reason"] or "Aderência identificada pelo matcher.",
                passed=True,
            )
            pairs.append((job, match))
        return pairs

    def mark_notified(self, job_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE jobs SET notified_at=CURRENT_TIMESTAMP WHERE id=?",
                (job_id,),
            )

    def was_notified(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT notified_at FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        return bool(row and row["notified_at"])

    def delivery_was_claimed(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT delivery_claimed_at FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        return bool(row and row["delivery_claimed_at"])

    def claim_delivery(self, job_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE jobs SET delivery_claimed_at=CURRENT_TIMESTAMP
                WHERE id=? AND delivery_claimed_at IS NULL AND notified_at IS NULL
                """,
                (job_id,),
            )
        return cursor.rowcount == 1

    def has_job(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        return row is not None

    def message_was_sent(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT message_sent_at FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        return bool(row and row["message_sent_at"])

    def mark_message_sent(self, job_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE jobs SET message_sent_at=CURRENT_TIMESTAMP WHERE id=?",
                (job_id,),
            )

    def webhook_was_sent(self, job_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT webhook_sent_at
                FROM jobs WHERE id=? AND webhook_sent_at IS NOT NULL
                """,
                (job_id,),
            ).fetchone()
        return row is not None

    def mark_webhook_sent(self, job_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE jobs SET webhook_sent_at=CURRENT_TIMESTAMP WHERE id=?",
                (job_id,),
            )

    def get_state(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM app_state WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row else None

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO app_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (key, value),
            )
