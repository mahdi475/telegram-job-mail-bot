from __future__ import annotations

import os
import time
import unicodedata

import gmail_imap_watcher
import telegram_bot
from gmail_ai_watcher import env_int


HELP_TEXT = """Jobbmail-bot kommandon:

/check - las nya olasta mail och skicka viktiga notiser
/preview - visa hur manga olasta mail som hittas
/reset - glom lokal historik over behandlade mail
/help - visa denna hjalp

Du kan ocksa skriva:
las mail
las mina mail
kolla mail
"""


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

    if command == "help":
        send(chat_id, HELP_TEXT)
        return

    if command == "preview":
        max_results = env_int("MAX_EMAILS", 10)
        try:
            client = gmail_imap_watcher.connect()
            try:
                uids = gmail_imap_watcher.search_uids(client, max_results)
            finally:
                client.logout()
        except SystemExit as error:
            send(chat_id, f"Kunde inte lasa Gmail:\n{error}")
            return

        send(chat_id, f"Jag hittade {len(uids)} olasta mail som matchar IMAP_SEARCH.")
        return

    if command == "reset":
        gmail_imap_watcher.reset_state_command()
        send(chat_id, "Historiken ar nollstalld.")
        return

    if command == "check":
        send(chat_id, "Jag laser dina senaste olasta mail nu...")
        try:
            result = gmail_imap_watcher.check_once(
                max_results=env_int("MAX_EMAILS", 10),
                dry_run=False,
            )
        except SystemExit as error:
            send(chat_id, f"Kunde inte lasa mailen:\n{error}")
            return

        if result["new_count"] == 0:
            send(chat_id, "Jag hittade inga nya olasta mail.")
        elif result["notified_count"] == 0:
            send(
                chat_id,
                f"Jag kollade {result['new_count']} nya mail. Inget verkade akut viktigt.",
            )
        else:
            send(
                chat_id,
                f"Klart. Jag kollade {result['new_count']} nya mail och skickade "
                f"{result['notified_count']} viktig(a) notis(er).",
            )
        return

    send(chat_id, "Jag forstod inte. Skriv /help for kommandon.")


def run() -> None:
    telegram_bot.load_env()
    print("Telegram-kontrollbot startad. Skriv /check i Telegram.")

    offset = 0
    while True:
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
            print(error)
            time.sleep(5)
            continue

        for update in response.get("result", []):
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            handle_update(update)


if __name__ == "__main__":
    run()
