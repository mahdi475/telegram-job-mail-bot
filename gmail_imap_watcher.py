from __future__ import annotations

import argparse
import email.utils
import imaplib
import json
import os
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage as ParsedEmailMessage
from email.parser import BytesParser
from pathlib import Path
from typing import Any, Iterable

import job_history
import telegram_bot
from gmail_ai_watcher import (
    EmailMessage,
    build_telegram_text,
    classify_batch_with_gemini,
    classify_with_openai,
    env_int,
    looks_like_bulk,
    normalize_text,
    should_notify,
    strip_html,
)
from job_history import normalize_application_key


BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "processed_imap_emails.json"


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("klistra_in_"):
        raise SystemExit(f"Saknar {name}. Oppna .env och fyll i vardet.")
    return value


def decode_header_value(value: str | None, default: str = "") -> str:
    if not value:
        return default
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def normalize_app_password(value: str) -> str:
    return value.replace(" ", "").strip()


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


def connect() -> imaplib.IMAP4_SSL:
    host = os.environ.get("IMAP_HOST", "imap.gmail.com").strip() or "imap.gmail.com"
    username = require_env("GMAIL_ACCOUNT")
    app_password = normalize_app_password(require_env("GMAIL_APP_PASSWORD"))

    client = imaplib.IMAP4_SSL(host)
    try:
        client.login(username, app_password)
    except imaplib.IMAP4.error as error:
        raise SystemExit(
            "Kunde inte logga in pa Gmail IMAP. Kontrollera att 2-Step Verification ar pa "
            "och att GMAIL_APP_PASSWORD ar ett Google App Password, inte ditt vanliga Gmail-losenord."
        ) from error

    return client


def mailbox_names() -> list[str]:
    raw = os.environ.get("IMAP_MAILBOXES", "").strip()
    if not raw:
        raw = os.environ.get("IMAP_MAILBOX", "INBOX").strip() or "INBOX"

    names = []
    for part in raw.split(","):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return names or ["INBOX"]


def select_mailbox(client: imaplib.IMAP4_SSL, mailbox: str) -> bool:
    mailbox_arg = mailbox
    if any(char.isspace() for char in mailbox):
        mailbox_arg = '"' + mailbox.replace("\\", "\\\\").replace('"', '\\"') + '"'

    status, _ = client.select(mailbox_arg, readonly=True)
    if status == "OK":
        return True
    print(f"Kunde inte oppna mailbox, hoppar over: {mailbox}")
    return False


def search_uids(
    client: imaplib.IMAP4_SSL,
    max_results: int,
    criteria: str | None = None,
) -> list[str]:
    if criteria is None:
        criteria = os.environ.get("IMAP_SEARCH", "UNSEEN").strip() or "UNSEEN"
    status, data = client.uid("search", None, criteria)
    if status != "OK" or not data:
        return []

    uids = data[0].decode("ascii", errors="replace").split()
    return uids[-max_results:]


def fetch_message(client: imaplib.IMAP4_SSL, uid: str) -> ParsedEmailMessage | None:
    status, data = client.uid("fetch", uid, "(BODY.PEEK[])")
    if status != "OK":
        return None

    for item in data:
        if isinstance(item, tuple):
            return BytesParser(policy=policy.default).parsebytes(item[1])
    return None


def text_parts(message: ParsedEmailMessage, content_type: str) -> Iterable[str]:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if part.get_content_disposition() == "attachment":
                continue
            if part.get_content_type() != content_type:
                continue
            try:
                yield part.get_content()
            except Exception:
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                yield payload.decode(charset, errors="replace")
    elif message.get_content_type() == content_type:
        try:
            yield message.get_content()
        except Exception:
            payload = message.get_payload(decode=True) or b""
            charset = message.get_content_charset() or "utf-8"
            yield payload.decode(charset, errors="replace")


def extract_body(message: ParsedEmailMessage) -> str:
    plain = "\n".join(text_parts(message, "text/plain")).strip()
    if plain:
        return plain

    html = "\n".join(text_parts(message, "text/html")).strip()
    if html:
        return strip_html(html)

    return ""


def parse_message(uid: str, message: ParsedEmailMessage, mailbox: str = "INBOX") -> EmailMessage:
    message_id = message.get("Message-ID") or f"{mailbox}:{uid}"
    subject = decode_header_value(message.get("Subject"), "(utan amne)")
    sender = decode_header_value(message.get("From"), "")
    date = decode_header_value(message.get("Date"), "")
    body = normalize_text(extract_body(message))
    snippet = body[:240]

    return EmailMessage(
        message_id=f"imap:{message_id}",
        thread_id=f"imap:{mailbox}:{uid}",
        sender=sender,
        subject=subject,
        date=date,
        snippet=snippet,
        body=body,
        is_bulk=looks_like_bulk(
            message.get("List-Unsubscribe"), message.get("List-Id"), message.get("Precedence")
        ),
        mailbox=mailbox,
    )


def email_timestamp(email_message: EmailMessage) -> float:
    try:
        parsed = email.utils.parsedate_to_datetime(email_message.date)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def save_history(email_message: EmailMessage, classification: dict[str, Any]) -> None:
    """Historiken ar en bonus: inget fel har far stoppa notiserna."""
    try:
        job_history.save_classification(email_message, classification)
    except Exception as error:
        print(f"Varning: kunde inte spara i jobbhistoriken: {error}", flush=True)


def collect_all_messages(max_results: int) -> list[EmailMessage]:
    client = connect()
    messages_by_id: dict[str, EmailMessage] = {}
    account = require_env("GMAIL_ACCOUNT").lower()
    mailboxes = mailbox_names()
    all_mail = [name for name in mailboxes if "all mail" in name.lower()]
    if all_mail:
        mailboxes = all_mail + [
            name
            for name in mailboxes
            if name not in all_mail and name.upper() != "INBOX"
        ]

    try:
        for mailbox in mailboxes:
            if not select_mailbox(client, mailbox):
                continue

            for uid in search_uids(client, max_results, criteria="ALL"):
                parsed = fetch_message(client, uid)
                if not parsed:
                    continue

                email_message = parse_message(uid, parsed, mailbox=mailbox)
                _, sender_address = email.utils.parseaddr(email_message.sender)
                if sender_address.lower() == account:
                    continue
                messages_by_id[email_message.message_id] = email_message
    finally:
        client.logout()

    messages = sorted(messages_by_id.values(), key=email_timestamp)
    return messages[-max_results:]


def check_all(max_results: int) -> dict[str, Any]:
    messages = collect_all_messages(max_results)
    batch_size = max(1, min(env_int("CHECK_ALL_BATCH_SIZE", 10), 20))
    classifications: list[dict[str, Any]] = []
    fallback_count = 0

    for start in range(0, len(messages), batch_size):
        batch = messages[start : start + batch_size]
        print(
            f"Check-all: klassificerar mail {start + 1}-"
            f"{start + len(batch)} av {len(messages)}.",
            flush=True,
        )
        batch_results = classify_batch_with_gemini(batch)

        for email_message, classification in zip(batch, batch_results):
            if classification.get("_classification_source") == "local_fallback":
                fallback_count += 1
            save_history(email_message, classification)
            classifications.append(
                {
                    "company_name": classification.get("company_name") or "Okant foretag",
                    "job_title": classification.get("job_title"),
                    "application_status": classification.get("application_status") or "unknown",
                    "category": classification.get("category") or "other",
                    "uncertain": bool(classification.get("uncertain")),
                    "subject": email_message.subject,
                    "date": email_message.date,
                    "timestamp": email_timestamp(email_message),
                    "summary": classification.get("summary") or "",
                }
            )

    return {
        "scanned_count": len(messages),
        "classifications": classifications,
        "fallback_count": fallback_count,
    }


def auth_command() -> None:
    client = connect()
    try:
        username = require_env("GMAIL_ACCOUNT")
        mailbox = mailbox_names()[0]
        if select_mailbox(client, mailbox):
            print(f"Gmail IMAP-inloggning fungerar for: {username}")
        else:
            print(f"Inloggning lyckades, men kunde inte oppna mailbox: {mailbox}")
    finally:
        client.logout()


def preview_command(max_results: int) -> None:
    client = connect()
    total = 0
    seen_message_ids: set[str] = set()
    try:
        for mailbox in mailbox_names():
            if not select_mailbox(client, mailbox):
                continue

            uids = search_uids(client, max_results)
            mailbox_lines = []
            for uid in uids:
                parsed = fetch_message(client, uid)
                if not parsed:
                    continue
                email_message = parse_message(uid, parsed, mailbox=mailbox)
                if email_message.message_id in seen_message_ids:
                    continue
                seen_message_ids.add(email_message.message_id)
                mailbox_lines.append(
                    f"- {email_message.date} | {email_message.sender} | {email_message.subject}"
                )

            mailbox_count = len(mailbox_lines)
            total += mailbox_count
            print(f"{mailbox}: hittade {mailbox_count} unika mail.\n")
            for line in mailbox_lines:
                print(line)
            if mailbox_lines:
                print()

        if total == 0:
            print("Inga mail hittades med IMAP_SEARCH.")
    finally:
        client.logout()


def check_once(
    max_results: int,
    dry_run: bool,
    send_notifications: bool = True,
) -> dict[str, Any]:
    client = connect()
    processed = load_state()
    seen_message_ids = set(processed)
    new_count = 0
    important_messages: list[str] = []
    classifications: list[dict[str, Any]] = []
    fallback_count = 0
    deferred_count = 0

    try:
        for mailbox in mailbox_names():
            if not select_mailbox(client, mailbox):
                continue

            for uid in search_uids(client, max_results):
                parsed = fetch_message(client, uid)
                if not parsed:
                    continue

                email_message = parse_message(uid, parsed, mailbox=mailbox)
                if email_message.message_id in seen_message_ids:
                    continue

                classification = classify_with_openai(email_message)
                new_count += 1
                used_fallback = (
                    classification.get("_classification_source") == "local_fallback"
                )
                if used_fallback:
                    fallback_count += 1
                classifications.append(
                    {
                        "company_name": classification.get("company_name") or "Okant foretag",
                        "application_status": classification.get("application_status") or "unknown",
                        "category": classification.get("category") or "other",
                        "uncertain": bool(classification.get("uncertain")),
                        "subject": email_message.subject,
                        "summary": classification.get("summary") or "",
                    }
                )

                guardrail = classification.get("_guardrail")
                print(
                    f"{mailbox}: {email_message.subject} -> {classification.get('category')} "
                    f"({classification.get('importance')}"
                    f"{', osaker' if classification.get('uncertain') else ''})"
                    f"{f' [guardrail: {guardrail}]' if guardrail else ''}"
                )

                if (
                    classification.get("category") != "rejection"
                    and should_notify(classification)
                ):
                    important_messages.append(build_telegram_text(email_message, classification))

                # Om Gemini var nere och reglerna inte ar sakra: prova med AI igen nasta gang.
                defer_until_ai_recovers = used_fallback and (
                    bool(classification.get("uncertain"))
                    or (
                        classification.get("category") == "other"
                        and classification.get("application_status") == "unknown"
                    )
                )
                if defer_until_ai_recovers:
                    deferred_count += 1
                elif not dry_run:
                    processed.add(email_message.message_id)
                    save_state(processed)
                    save_history(email_message, classification)
                seen_message_ids.add(email_message.message_id)
    finally:
        client.logout()

    if not dry_run:
        save_state(processed)
    else:
        print("Dry-run: ingen historik sparades.")

    if dry_run:
        for telegram_text in important_messages:
            print("\n--- Telegram-preview ---")
            print(telegram_text)
            print("--- slut ---\n")
    elif send_notifications:
        for telegram_text in important_messages:
            telegram_bot.send_message(telegram_text)

    notified_count = len(important_messages)
    print(f"Klart. Nya mail: {new_count}. Telegram-notiser: {notified_count}.")
    return {
        "new_count": new_count,
        "notified_count": notified_count,
        "classifications": classifications,
        "important_messages": important_messages,
        "fallback_count": fallback_count,
        "deferred_count": deferred_count,
    }


def check_once_command(max_results: int, dry_run: bool) -> None:
    check_once(max_results=max_results, dry_run=dry_run)


def backfill_command(max_results: int) -> None:
    result = check_all(max_results=max_results)
    print(
        f"Klart. Klassade mail: {result['scanned_count']}, "
        f"varav {result['fallback_count']} med lokala regler. Inget skickades till Telegram."
    )


def reset_state_command() -> None:
    if STATE_FILE.exists():
        STATE_FILE.unlink()
        print(f"Historiken nollstalldes: {STATE_FILE.name}")
    else:
        print("Ingen historikfil fanns att nollstalla.")


def classify_text_command(text: str) -> None:
    demo_email = EmailMessage(
        message_id="demo",
        thread_id="demo",
        sender="demo@example.com",
        subject="Demo",
        date=email.utils.formatdate(),
        snippet=text[:200],
        body=text,
    )
    print(json.dumps(classify_with_openai(demo_email), indent=2, ensure_ascii=False))


def main() -> None:
    telegram_bot.load_env()

    parser = argparse.ArgumentParser(
        description="Las Gmail gratis via IMAP och skicka viktiga jobbmail till Telegram."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("auth", help="Testa Gmail IMAP-inloggning.")

    preview = subparsers.add_parser("preview", help="Visa mail som matchar IMAP_SEARCH.")
    preview.add_argument("--max", type=int, default=env_int("MAX_EMAILS", 10))

    check = subparsers.add_parser("check-once", help="Klassificera nya mail och notifiera Telegram.")
    check.add_argument("--max", type=int, default=env_int("MAX_EMAILS", 10))
    check.add_argument("--dry-run", action="store_true", help="Visa Telegram-text utan att skicka.")

    backfill = subparsers.add_parser(
        "backfill", help="Fyll jobbhistoriken med gamla mail. Skickar inget till Telegram."
    )
    backfill.add_argument("--max", type=int, default=env_int("MAX_ALL_EMAILS", 100))

    subparsers.add_parser("reset-state", help="Nollstall lokal historik over behandlade mail.")

    demo = subparsers.add_parser("classify-text", help="Testa klassificering pa inklistrad text.")
    demo.add_argument("text")

    args = parser.parse_args()

    if args.command == "auth":
        auth_command()
    elif args.command == "preview":
        preview_command(max_results=args.max)
    elif args.command == "check-once":
        check_once_command(max_results=args.max, dry_run=args.dry_run)
    elif args.command == "backfill":
        backfill_command(max_results=args.max)
    elif args.command == "reset-state":
        reset_state_command()
    elif args.command == "classify-text":
        classify_text_command(args.text)


if __name__ == "__main__":
    main()
