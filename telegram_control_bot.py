from __future__ import annotations

import os
import time
import unicodedata
from datetime import datetime
import json
from pathlib import Path
from typing import Any

import gmail_imap_watcher
import telegram_bot
from gmail_ai_watcher import BASE_DIR, env_bool, env_int


SCHEDULE_STATE_FILE = BASE_DIR / "schedule_state.json"


HELP_TEXT = """Jobbmail-bot kommandon:

/check - lista avslag och pågående processer, sedan viktiga notiser
/preview - visa hur manga olasta mail som hittas
/reset - glom lokal historik over behandlade mail
/status - visa om boten, Gmail och AI verkar redo
/schedule - visa automatiska tider
/help - visa denna hjalp

Du kan ocksa skriva:
las mail
las mina mail
kolla mail
"""


REQUIRED_ENV = [
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GMAIL_ACCOUNT",
    "GMAIL_APP_PASSWORD",
]


def log(message: str) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} {message}", flush=True)


def env_value(name: str) -> str:
    return os.environ.get(name, "").strip()


def schedule_times() -> list[str]:
    raw = env_value("SCHEDULE_TIMES") or "08:00,18:00"
    times = []
    for part in raw.split(","):
        value = part.strip()
        if not value:
            continue
        try:
            datetime.strptime(value, "%H:%M")
        except ValueError:
            log(f"Ogiltig SCHEDULE_TIMES-tid ignoreras: {value}")
            continue
        times.append(value)
    return times


def load_schedule_state() -> dict[str, str]:
    if not SCHEDULE_STATE_FILE.exists():
        return {}
    try:
        return json.loads(SCHEDULE_STATE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def save_schedule_state(state: dict[str, str]) -> None:
    SCHEDULE_STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def missing_env() -> list[str]:
    missing = []
    for name in REQUIRED_ENV:
        value = env_value(name)
        if not value or value.startswith("klistra_in_") or value.startswith("valfritt_"):
            missing.append(name)
    gemini_key = env_value("GEMINI_API_KEY")
    openai_key = env_value("OPENAI_API_KEY")
    if (
        (not gemini_key or gemini_key.startswith("valfritt_"))
        and (not openai_key or openai_key.startswith("valfritt_"))
    ):
        missing.append("GEMINI_API_KEY eller OPENAI_API_KEY")
    return missing


def allowed_chat(chat_id: int) -> bool:
    expected = telegram_bot.require_env("TELEGRAM_CHAT_ID")
    return str(chat_id) == str(expected)


def send(chat_id: int, text: str) -> None:
    telegram_bot.send_message_to(str(chat_id), text)


def command_from_text(text: str) -> str:
    normalized = text.strip().lower()
    normalized = "".join(
        char
        for char in unicodedata.normalize("NFKD", normalized)
        if not unicodedata.combining(char)
    )
    if normalized in {"/start", "/help", "help", "hjalp", "hjälp"}:
        return "help"
    if normalized in {"/status", "status"}:
        return "status"
    if normalized in {"/schedule", "schedule", "schema", "tider"}:
        return "schedule"
    if normalized in {"/check", "check", "las mail", "las mina mail", "kolla mail", "kolla mina mail"}:
        return "check"
    if "mail" in normalized and (normalized.startswith("l") or normalized.startswith("kolla")):
        return "check"
    if normalized in {"/preview", "preview", "visa mail", "visa olasta"}:
        return "preview"
    if normalized in {"/reset", "reset", "nollstall"}:
        return "reset"
    if normalized.startswith("nollst"):
        return "reset"
    return "unknown"


def handle_update(update: dict) -> None:
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    text = message.get("text") or ""

    if chat_id is None or not text:
        return

    if not allowed_chat(chat_id):
        send(chat_id, "Den har boten ar privat.")
        return

    command = command_from_text(text)
    log(f"Command from {chat_id}: {command}")

    if command == "help":
        send(chat_id, HELP_TEXT)
        return

    if command == "status":
        send(chat_id, status_text())
        return

    if command == "schedule":
        send(chat_id, schedule_text())
        return

    if command == "preview":
        max_results = env_int("MAX_EMAILS", 10)
        try:
            client = gmail_imap_watcher.connect()
            try:
                seen_message_ids = set()
                for mailbox in gmail_imap_watcher.mailbox_names():
                    if gmail_imap_watcher.select_mailbox(client, mailbox):
                        for uid in gmail_imap_watcher.search_uids(client, max_results):
                            parsed = gmail_imap_watcher.fetch_message(client, uid)
                            if not parsed:
                                continue
                            email_message = gmail_imap_watcher.parse_message(uid, parsed, mailbox=mailbox)
                            seen_message_ids.add(email_message.message_id)
            finally:
                client.logout()
        except SystemExit as error:
            send(chat_id, f"Kunde inte lasa Gmail:\n{error}")
            return

        send(chat_id, f"Jag hittade {len(seen_message_ids)} unika mail som matchar IMAP_SEARCH i valda mappar.")
        return

    if command == "reset":
        gmail_imap_watcher.reset_state_command()
        send(chat_id, "Historiken ar nollstalld.")
        return

    if command == "check":
        send(chat_id, "Jag laser dina senaste olasta mail nu...")
        try:
            result = run_mail_check()
        except SystemExit as error:
            send(chat_id, f"Kunde inte lasa mailen:\n{error}")
            return
        send_check_summary(chat_id, result, prefix="Klart.")
        return

    send(chat_id, "Jag forstod inte. Skriv /help for kommandon.")


def status_text() -> str:
    missing = missing_env()
    ai_provider = "Gemini" if env_value("GEMINI_API_KEY") else "lokal regelklassning"
    lines = [
        "Status",
        "",
        f"Gmail: {env_value('GMAIL_ACCOUNT') or 'saknas'}",
        f"Mappar: {', '.join(gmail_imap_watcher.mailbox_names())}",
        f"IMAP_SEARCH: {env_value('IMAP_SEARCH') or 'UNSEEN'}",
        f"MAX_EMAILS: {env_value('MAX_EMAILS') or '10'}",
        f"Schema: {', '.join(schedule_times()) or 'av'}",
        f"AI: {ai_provider}",
        f"State-fil: {gmail_imap_watcher.STATE_FILE.name}",
    ]
    if missing:
        lines.append("")
        lines.append("Saknas i .env: " + ", ".join(missing))
    else:
        lines.append("")
        lines.append("Konfigurationen ser redo ut.")
    return "\n".join(lines)


def schedule_text() -> str:
    times = schedule_times()
    if not times:
        return "Inga automatiska tider ar aktiva. Satt SCHEDULE_TIMES i .env."
    notify_empty = env_bool("SCHEDULE_NOTIFY_WHEN_EMPTY", True)
    return (
        "Automatisk mailkoll ar aktiv.\n\n"
        f"Tider: {', '.join(times)}\n"
        f"Meddela aven nar inget hittas: {str(notify_empty).lower()}\n"
        "Servern maste vara igang for att tiderna ska koras."
    )


def run_mail_check() -> dict[str, Any]:
    return gmail_imap_watcher.check_once(
        max_results=env_int("MAX_EMAILS", 10),
        dry_run=False,
        send_notifications=False,
    )


def application_report(result: dict[str, Any], prefix: str) -> str:
    classifications = result.get("classifications") or []
    rejected = [
        item for item in classifications if item.get("application_status") == "rejected"
    ]
    active = [
        item for item in classifications if item.get("application_status") == "active"
    ]
    unknown = [
        item for item in classifications if item.get("application_status") == "unknown"
    ]
    not_job_related_count = sum(
        1
        for item in classifications
        if item.get("application_status") == "not_job_related"
    )

    category_labels = {
        "interview_invitation": "intervju",
        "next_step": "nästa steg",
        "assessment": "test eller arbetsprov",
        "offer": "erbjudande",
        "confirmation": "ansökan mottagen",
    }

    lines = [f"{prefix} ANSÖKNINGSSTATUS", ""]

    lines.append("AVSLAG")
    if rejected:
        for item in rejected:
            lines.append(f"- {item['company_name']}: {item['subject']}")
    else:
        lines.append("- Inga tydliga avslag hittades.")

    lines.extend(["", "INGET AVSLAG UPPTÄCKT / PROCESSEN VERKAR PÅGÅ"])
    if active:
        for item in active:
            category = item.get("category") or "jobbmail"
            category_label = category_labels.get(category, "pågående jobbprocess")
            lines.append(f"- {item['company_name']}: {category_label} - {item['subject']}")
    else:
        lines.append("- Inga tydligt pågående ansökningar hittades bland de nya mailen.")

    if unknown:
        lines.extend(["", "OKLAR JOBBSTATUS"])
        for item in unknown:
            lines.append(f"- {item['company_name']}: {item['subject']}")

    if not_job_related_count:
        lines.extend(
            [
                "",
                f"Övriga mail som inte verkade jobbrelaterade: {not_job_related_count}",
            ]
        )

    return "\n".join(lines)


def send_check_summary(chat_id: int | str, result: dict[str, Any], prefix: str) -> None:
    if result["new_count"] == 0:
        send(int(chat_id), f"{prefix} Jag hittade inga nya olasta mail.")
    else:
        send(int(chat_id), application_report(result, prefix))

    for important_message in result.get("important_messages") or []:
        send(int(chat_id), important_message)

    fallback_count = int(result.get("fallback_count") or 0)
    deferred_count = int(result.get("deferred_count") or 0)
    if fallback_count:
        lines = [
            "Gemini var tillfalligt upptagen.",
            f"Jag anvande reservklassning for {fallback_count} mail.",
        ]
        if deferred_count:
            lines.append(
                f"{deferred_count} oklara mail sparades och provas med Gemini igen "
                "vid nasta /check."
            )
        else:
            lines.append("Alla mail kunde anda sorteras.")
        send(int(chat_id), "\n".join(lines))


def run_scheduled_checks() -> None:
    times = schedule_times()
    if not times:
        return

    now = datetime.now()
    today = now.date().isoformat()
    current_time = now.strftime("%H:%M")
    if current_time not in times:
        return

    state = load_schedule_state()
    if state.get(current_time) == today:
        return

    state[current_time] = today
    save_schedule_state(state)

    chat_id = telegram_bot.require_env("TELEGRAM_CHAT_ID")
    log(f"Kor schemalagd mailkoll {current_time}")
    try:
        result = run_mail_check()
    except SystemExit as error:
        telegram_bot.send_message(f"Automatisk mailkoll {current_time} misslyckades:\n{error}")
        return

    if result["new_count"] == 0 and not env_bool("SCHEDULE_NOTIFY_WHEN_EMPTY", True):
        return

    send_check_summary(chat_id, result, prefix=f"Automatisk koll {current_time}:")


def run() -> None:
    telegram_bot.load_env()
    missing = missing_env()
    if missing:
        raise SystemExit("Saknar obligatoriska .env-varden: " + ", ".join(missing))

    log("Telegram-kontrollbot startad. Skriv /check i Telegram.")
    if env_bool("SEND_STARTUP_MESSAGE", False):
        try:
            telegram_bot.send_message("Jobbmail-boten ar startad. Skriv /check eller /status.")
        except SystemExit as error:
            log(f"Kunde inte skicka startmeddelande: {error}")
        except TimeoutError as error:
            log(f"Timeout vid startmeddelande: {error}")

    offset = 0
    while True:
        run_scheduled_checks()

        try:
            response = telegram_bot.telegram_request(
                "getUpdates",
                {
                    "offset": str(offset),
                    "timeout": "25",
                    "allowed_updates": '["message"]',
                },
            )
        except SystemExit as error:
            log(str(error))
            time.sleep(5)
            continue

        for update in response.get("result", []):
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            try:
                handle_update(update)
            except Exception as error:
                log(f"Fel vid hantering av update: {error}")


if __name__ == "__main__":
    run()
