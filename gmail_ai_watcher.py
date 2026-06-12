from __future__ import annotations

import argparse
import base64
import json
import os
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import telegram_bot


BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = BASE_DIR / "credentials.json"
GMAIL_TOKEN_FILE = BASE_DIR / "token_gmail.json"
STATE_FILE = BASE_DIR / "processed_emails.json"
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


@dataclass
class EmailMessage:
    message_id: str
    thread_id: str
    sender: str
    subject: str
    date: str
    snippet: str
    body: str


class HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if text:
            self.parts.append(text)

    def get_text(self) -> str:
        return " ".join(self.parts)


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "ja", "y"}


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def import_google_clients():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as error:
        raise SystemExit(
            "Gmail-biblioteken saknas. Kor: python -m pip install -r requirements.txt"
        ) from error

    return Request, Credentials, InstalledAppFlow, build


def build_gmail_service():
    Request, Credentials, InstalledAppFlow, build = import_google_clients()

    creds = None
    if GMAIL_TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(GMAIL_TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDENTIALS_FILE.exists():
                raise SystemExit(
                    "Saknar credentials.json. Ladda ner OAuth Desktop credentials fran "
                    "Google Cloud och lagg filen i samma mapp som detta script."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)

        GMAIL_TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def get_profile(service: Any) -> dict[str, Any]:
    return service.users().getProfile(userId="me").execute()


def list_message_ids(service: Any, query: str, max_results: int) -> list[dict[str, str]]:
    response = (
        service.users()
        .messages()
        .list(userId="me", q=query, maxResults=max_results)
        .execute()
    )
    return response.get("messages", [])


def get_message(service: Any, message_id: str) -> dict[str, Any]:
    return (
        service.users()
        .messages()
        .get(userId="me", id=message_id, format="full")
        .execute()
    )


def decode_gmail_data(data: str) -> str:
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    raw = base64.urlsafe_b64decode((data + padding).encode("utf-8"))
    return raw.decode("utf-8", errors="replace")


def strip_html(html: str) -> str:
    parser = HTMLTextExtractor()
    parser.feed(html)
    return parser.get_text()


def normalize_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def headers_to_dict(payload: dict[str, Any]) -> dict[str, str]:
    headers = payload.get("headers", [])
    return {header.get("name", "").lower(): header.get("value", "") for header in headers}


def iter_payload_parts(payload: dict[str, Any]):
    parts = payload.get("parts")
    if parts:
        for part in parts:
            yield from iter_payload_parts(part)
    else:
        yield payload


def extract_body(payload: dict[str, Any]) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    for part in iter_payload_parts(payload):
        mime_type = part.get("mimeType", "")
        data = part.get("body", {}).get("data", "")
        if not data:
            continue

        decoded = decode_gmail_data(data)
        if mime_type == "text/plain":
            plain_parts.append(decoded)
        elif mime_type == "text/html":
            html_parts.append(strip_html(decoded))

    if plain_parts:
        return normalize_text("\n".join(plain_parts))
    return normalize_text("\n".join(html_parts))


def parse_email(raw: dict[str, Any]) -> EmailMessage:
    payload = raw.get("payload", {})
    headers = headers_to_dict(payload)

    return EmailMessage(
        message_id=raw.get("id", ""),
        thread_id=raw.get("threadId", ""),
        sender=headers.get("from", ""),
        subject=headers.get("subject", "(utan amne)"),
        date=headers.get("date", ""),
        snippet=raw.get("snippet", ""),
        body=extract_body(payload),
    )


def load_state() -> set[str]:
    if not STATE_FILE.exists():
        return set()
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    return set(data.get("processed_message_ids", []))


def save_state(processed_message_ids: set[str]) -> None:
    data = {"processed_message_ids": sorted(processed_message_ids)}
    STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def classify_with_rules(email: EmailMessage) -> dict[str, Any]:
    text = f"{email.subject}\n{email.snippet}\n{email.body}".lower()

    important_patterns = [
        "interview",
        "intervju",
        "phone screen",
        "screening",
        "next step",
        "nasta steg",
        "nästa steg",
        "assessment",
        "arbetsprov",
        "test",
        "case",
        "technical",
        "schedule",
        "boka",
        "book a time",
        "choose a time",
        "calendly",
        "meet",
        "meeting",
        "confirm your availability",
        "komplettera",
        "skicka in",
        "offer",
        "erbjudande",
    ]
    rejection_patterns = [
        "unfortunately",
        "tyvarr",
        "tyvärr",
        "not moving forward",
        "not proceed",
        "gått vidare med andra",
        "gatt vidare med andra",
        "other candidates",
    ]
    confirmation_patterns = [
        "thank you for applying",
        "thanks for applying",
        "tack for din ansokan",
        "tack för din ansökan",
        "received your application",
        "tagit emot din ansokan",
        "tagit emot din ansökan",
        "we will get back",
        "vi aterkommer",
        "vi återkommer",
    ]

    if any(pattern in text for pattern in important_patterns):
        return {
            "category": "next_step",
            "importance": "high",
            "requires_action": True,
            "summary": "Mailet verkar handla om intervju, test eller nasta steg i processen.",
            "suggested_action": "Oppna mailet och svara sa snart du kan.",
            "deadline": None,
            "confidence": 0.72,
        }

    if any(pattern in text for pattern in rejection_patterns):
        return {
            "category": "rejection",
            "importance": "medium",
            "requires_action": False,
            "summary": "Mailet verkar vara ett avslag eller att de gar vidare med andra kandidater.",
            "suggested_action": "Ingen akut atgard, men uppdatera din jobblista.",
            "deadline": None,
            "confidence": 0.68,
        }

    if any(pattern in text for pattern in confirmation_patterns):
        return {
            "category": "confirmation",
            "importance": "low",
            "requires_action": False,
            "summary": "Mailet verkar bara bekrafta att ansokan ar mottagen.",
            "suggested_action": "Ingen atgard behovs.",
            "deadline": None,
            "confidence": 0.75,
        }

    return {
        "category": "other",
        "importance": "low",
        "requires_action": False,
        "summary": "Inget tydligt viktigt jobbmail hittades med regelbaserad klassning.",
        "suggested_action": "Kolla manuellt om du ar osaker.",
        "deadline": None,
        "confidence": 0.45,
    }


def classify_with_openai(email: EmailMessage) -> dict[str, Any]:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key or api_key.startswith("valfritt_"):
        return classify_with_rules(email)

    try:
        from openai import OpenAI
    except ImportError as error:
        raise SystemExit(
            "OpenAI-biblioteket saknas. Kor: python -m pip install -r requirements.txt"
        ) from error

    model = os.environ.get("OPENAI_MODEL", "gpt-5.4-nano").strip() or "gpt-5.4-nano"
    max_body_chars = env_int("MAX_BODY_CHARS", 5000)

    schema = {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": [
                    "interview_invitation",
                    "next_step",
                    "assessment",
                    "offer",
                    "rejection",
                    "confirmation",
                    "newsletter_or_spam",
                    "other",
                ],
            },
            "importance": {"type": "string", "enum": ["high", "medium", "low"]},
            "requires_action": {"type": "boolean"},
            "summary": {"type": "string"},
            "suggested_action": {"type": "string"},
            "deadline": {"type": ["string", "null"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": [
            "category",
            "importance",
            "requires_action",
            "summary",
            "suggested_action",
            "deadline",
            "confidence",
        ],
        "additionalProperties": False,
    }

    client = OpenAI(api_key=api_key)
    response = client.responses.create(
        model=model,
        instructions=(
            "Du klassificerar jobbansokningsmail pa svenska. "
            "Skilj mellan enkla mottagningsbekraftelser och mail som kraver uppmarksamhet. "
            "Satt high om mailet handlar om intervju, test, arbetsprov, erbjudande, deadline "
            "eller att anvandaren maste svara. Satt low for rena tack-for-ansokan-mail."
        ),
        input=(
            f"Fran: {email.sender}\n"
            f"Datum: {email.date}\n"
            f"Amne: {email.subject}\n"
            f"Snippet: {email.snippet}\n"
            f"Body:\n{email.body[:max_body_chars]}"
        ),
        text={
            "format": {
                "type": "json_schema",
                "name": "job_email_classification",
                "strict": True,
                "schema": schema,
            }
        },
    )

    return json.loads(response.output_text)


def should_notify(classification: dict[str, Any]) -> bool:
    if classification.get("requires_action"):
        return True

    if classification.get("importance") in {"high", "medium"}:
        if classification.get("category") == "rejection":
            return env_bool("NOTIFY_REJECTIONS", True)
        return True

    return env_bool("NOTIFY_LOW_IMPORTANCE", False)


def build_telegram_text(email: EmailMessage, classification: dict[str, Any]) -> str:
    lines = [
        "VIKTIGT JOBBMAIL",
        "",
        f"Fran: {email.sender}",
        f"Amne: {email.subject}",
        f"Typ: {classification.get('category', 'unknown')}",
        f"Viktighet: {classification.get('importance', 'unknown')}",
        f"Sammanfattning: {classification.get('summary', '')}",
        f"Atgard: {classification.get('suggested_action', '')}",
    ]

    deadline = classification.get("deadline")
    if deadline:
        lines.append(f"Deadline: {deadline}")

    return "\n".join(lines)


def auth_command() -> None:
    service = build_gmail_service()
    profile = get_profile(service)
    actual_email = profile.get("emailAddress", "")
    expected_email = os.environ.get("GMAIL_ACCOUNT", "").strip()

    print(f"Gmail-inloggning fungerar for: {actual_email}")
    if expected_email and actual_email.lower() != expected_email.lower():
        print(f"OBS: .env sager {expected_email}, men du loggade in som {actual_email}.")


def preview_command(max_results: int) -> None:
    service = build_gmail_service()
    query = os.environ.get("GMAIL_QUERY", "is:unread newer_than:30d")
    messages = list_message_ids(service, query=query, max_results=max_results)

    if not messages:
        print(f"Inga mail hittades for query: {query}")
        return

    print(f"Hittade {len(messages)} mail for query: {query}\n")
    for item in messages:
        email = parse_email(get_message(service, item["id"]))
        print(f"- {email.date} | {email.sender} | {email.subject}")


def check_once_command(max_results: int, dry_run: bool) -> None:
    service = build_gmail_service()
    query = os.environ.get("GMAIL_QUERY", "is:unread newer_than:30d")
    processed = load_state()
    messages = list_message_ids(service, query=query, max_results=max_results)

    if not messages:
        print(f"Inga mail hittades for query: {query}")
        return

    new_count = 0
    notified_count = 0

    for item in reversed(messages):
        message_id = item["id"]
        if message_id in processed:
            continue

        email = parse_email(get_message(service, message_id))
        classification = classify_with_openai(email)
        new_count += 1

        print(
            f"{email.subject} -> {classification.get('category')} "
            f"({classification.get('importance')})"
        )

        if should_notify(classification):
            notified_count += 1
            text = build_telegram_text(email, classification)
            if dry_run:
                print("\n--- Telegram-preview ---")
                print(text)
                print("--- slut ---\n")
            else:
                telegram_bot.send_message(text)

        processed.add(message_id)

    save_state(processed)
    print(f"Klart. Nya mail: {new_count}. Telegram-notiser: {notified_count}.")


def classify_text_command(text: str) -> None:
    email = EmailMessage(
        message_id="demo",
        thread_id="demo",
        sender="demo@example.com",
        subject="Demo",
        date="",
        snippet=text[:200],
        body=text,
    )
    print(json.dumps(classify_with_openai(email), indent=2, ensure_ascii=False))


def main() -> None:
    telegram_bot.load_env()

    parser = argparse.ArgumentParser(description="Las Gmail och skicka viktiga jobbmail till Telegram.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("auth", help="Logga in mot Gmail och skapa token_gmail.json.")

    preview = subparsers.add_parser("preview", help="Visa mail som matchar GMAIL_QUERY.")
    preview.add_argument("--max", type=int, default=env_int("MAX_EMAILS", 10))

    check = subparsers.add_parser("check-once", help="Klassificera nya mail och notifiera Telegram.")
    check.add_argument("--max", type=int, default=env_int("MAX_EMAILS", 10))
    check.add_argument("--dry-run", action="store_true", help="Visa Telegram-text utan att skicka.")

    demo = subparsers.add_parser("classify-text", help="Testa klassificering pa inklistrad text.")
    demo.add_argument("text")

    args = parser.parse_args()

    if args.command == "auth":
        auth_command()
    elif args.command == "preview":
        preview_command(max_results=args.max)
    elif args.command == "check-once":
        check_once_command(max_results=args.max, dry_run=args.dry_run)
    elif args.command == "classify-text":
        classify_text_command(args.text)


if __name__ == "__main__":
    main()

