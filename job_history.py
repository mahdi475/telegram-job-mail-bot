"""Jobbhistorik i SQLite: en rad per klassificerat mail.

Bara standardbiblioteket, och inga importer fran resten av boten. Da kan
mcp_server.py lasa historiken utan att ladda koden for Gmail eller Telegram.
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gmail_ai_watcher import EmailMessage


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_NAME = "job_history.db"

COLUMNS = (
    "message_id",
    "date",
    "sender",
    "subject",
    "company_name",
    "category",
    "application_status",
    "importance",
    "requires_action",
    "uncertain",
    "refers_to_user_application",
    "is_mass_mailing",
    "evidence",
    "summary",
    "guardrail",
    "source",
)
BOOL_COLUMNS = ("requires_action", "uncertain", "is_mass_mailing")

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS job_history (
    message_id TEXT PRIMARY KEY,
    date TEXT,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    company_name TEXT NOT NULL,
    category TEXT NOT NULL,
    application_status TEXT NOT NULL,
    importance TEXT NOT NULL,
    requires_action INTEGER NOT NULL,
    uncertain INTEGER NOT NULL,
    refers_to_user_application TEXT NOT NULL,
    is_mass_mailing INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    summary TEXT NOT NULL,
    guardrail TEXT,
    source TEXT NOT NULL
)
"""

# En rad fran AI:n far bara ersattas av en ny rad fran AI:n, aldrig av reglerna.
UPSERT = f"""
INSERT INTO job_history ({", ".join(COLUMNS)})
VALUES ({", ".join(f":{name}" for name in COLUMNS)})
ON CONFLICT(message_id) DO UPDATE SET
    {", ".join(f"{name} = excluded.{name}" for name in COLUMNS[1:])}
WHERE excluded.source IN ('gemini', 'openai')
   OR job_history.source NOT IN ('gemini', 'openai')
"""

# AI:n ombeds citera max 20 ord, men inget tvingar den. Gransen har gor att ett
# helt mail aldrig kan hamna i databasen via evidence eller summary.
MAX_TEXT_CHARS = 300

COMPANY_SUFFIXES = {"ab", "publ", "inc", "ltd", "llc", "plc", "corp", "gmbh", "as", "oy", "sa", "sl"}


def db_path() -> Path:
    """JOB_HISTORY_DB eller job_history.db. Relativa sokvagar raknas fran repot."""
    value = os.environ.get("JOB_HISTORY_DB", "").strip() or DEFAULT_DB_NAME
    return BASE_DIR / Path(value).expanduser()


def connect_read_only() -> sqlite3.Connection:
    path = db_path()
    if not path.exists():
        raise FileNotFoundError(
            f"No job history at {path}. Create it with: python gmail_imap_watcher.py backfill"
        )
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def utc_date(value: str) -> str | None:
    """Mailets Date-header som ISO 8601 i UTC, eller None om den ar trasig."""
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return None


def clean_text(value: Any) -> str:
    # Trasiga mail kan innehalla halva tecken (surrogates) som SQLite vagrar spara.
    return str(value or "").encode("utf-8", errors="replace").decode("utf-8")


def normalize_application_key(value: str) -> str:
    normalized = "".join(
        char
        for char in unicodedata.normalize("NFKD", value.lower())
        if not unicodedata.combining(char)
    )
    return re.sub(r"[^a-z0-9]+", "", normalized)


def company_key(name: str) -> str:
    """'ACME AB', 'AB Acme' och 'acme' ger alla 'acme'."""
    words = name.split()
    while len(words) > 1 and normalize_application_key(words[-1]) in COMPANY_SUFFIXES:
        words.pop()
    if len(words) > 1 and normalize_application_key(words[0]) == "ab":
        words.pop(0)
    return normalize_application_key(" ".join(words))


def save_classification(email_message: EmailMessage, classification: dict[str, Any]) -> None:
    """Spara eller uppdatera ett mail. Mailets text (body) sparas aldrig."""
    guardrail = classification.get("_guardrail")
    row = {
        "message_id": clean_text(email_message.message_id),
        "date": utc_date(email_message.date),
        "sender": clean_text(email_message.sender),
        "subject": clean_text(email_message.subject),
        "company_name": clean_text(classification.get("company_name")) or "Okant foretag",
        "category": classification.get("category") or "other",
        "application_status": classification.get("application_status") or "unknown",
        "importance": classification.get("importance") or "low",
        "requires_action": bool(classification.get("requires_action")),
        "uncertain": bool(classification.get("uncertain")),
        "refers_to_user_application": classification.get("refers_to_user_application") or "unclear",
        "is_mass_mailing": bool(classification.get("is_mass_mailing")),
        "evidence": clean_text(classification.get("evidence"))[:MAX_TEXT_CHARS],
        "summary": clean_text(classification.get("summary"))[:MAX_TEXT_CHARS],
        "guardrail": clean_text(guardrail) if guardrail else None,
        "source": classification.get("_classification_source") or "unknown",
    }
    with closing(sqlite3.connect(db_path())) as connection, connection:
        connection.execute(CREATE_TABLE)
        connection.execute(UPSERT, row)


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    for name in BOOL_COLUMNS:
        record[name] = bool(record[name])
    return record


def list_important(days: int, limit: int) -> list[dict[str, Any]]:
    """Mail som kraver nagot eller ar osakra, nyast forst.

    Mail med trasigt datum tas med sist: hellre visa ett for mycket an gomma ett.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with closing(connect_read_only()) as connection:
        rows = connection.execute(
            """
            SELECT * FROM job_history
            WHERE (requires_action = 1 OR uncertain = 1) AND (date >= ? OR date IS NULL)
            ORDER BY date DESC LIMIT ?
            """,
            (since, limit),
        ).fetchall()
    return [row_to_dict(row) for row in rows]


def search_company(company: str) -> list[dict[str, Any]]:
    """Mail fran foretag vars namn borjar med sokordet, nyast forst. Inte annonser och reklam."""
    key = company_key(company)
    if not key:
        return []
    with closing(connect_read_only()) as connection:
        rows = connection.execute(
            """
            SELECT * FROM job_history
            WHERE category NOT IN ('job_ad', 'newsletter_or_spam')
            ORDER BY date DESC
            """
        ).fetchall()
    return [row_to_dict(row) for row in rows if company_key(row["company_name"]).startswith(key)]


def get_by_id(message_id: str) -> dict[str, Any] | None:
    with closing(connect_read_only()) as connection:
        row = connection.execute(
            "SELECT * FROM job_history WHERE message_id = ?", (message_id,)
        ).fetchone()
    return row_to_dict(row) if row else None
