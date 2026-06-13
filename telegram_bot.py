from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def load_env() -> None:
    if not ENV_FILE.exists():
        return

    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(
            f"Saknar {name}. Skapa en .env-fil från .env.example och fyll i värdet."
        )
    return value


def telegram_request(method: str, params: dict[str, str] | None = None) -> dict:
    token = require_env("TELEGRAM_BOT_TOKEN")
    url = f"https://api.telegram.org/bot{token}/{method}"

    data = None
    if params:
        data = urllib.parse.urlencode(params).encode("utf-8")

    request = urllib.request.Request(url, data=data, method="POST" if data else "GET")

    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Telegram API-fel: {error.code}\n{body}") from error
    except urllib.error.URLError as error:
        raise SystemExit(f"Kunde inte nå Telegram API: {error}") from error
    except TimeoutError as error:
        raise SystemExit(f"Timeout mot Telegram API: {error}") from error


def get_chat_id() -> None:
    result = telegram_request("getUpdates")
    updates = result.get("result", [])

    if not updates:
        print("Inga meddelanden hittades.")
        print("Skriv /start eller hej till din bot i Telegram och kör kommandot igen.")
        return

    seen: set[int] = set()
    for update in updates:
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None or chat_id in seen:
            continue

        seen.add(chat_id)
        name = " ".join(
            part
            for part in [
                chat.get("first_name"),
                chat.get("last_name"),
                chat.get("username"),
                chat.get("title"),
            ]
            if part
        )
        print(f"chat_id: {chat_id}  namn: {name or 'okant'}")


def send_message_to(chat_id: str, text: str) -> None:
    result = telegram_request(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
        },
    )

    if result.get("ok"):
        print("Meddelandet skickades till Telegram.")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


def send_message(text: str) -> None:
    send_message_to(require_env("TELEGRAM_CHAT_ID"), text)


def print_help() -> None:
    print("Användning:")
    print("  python telegram_bot.py get-chat-id")
    print("  python telegram_bot.py send-test")
    print('  python telegram_bot.py send "ditt meddelande"')


def main() -> None:
    load_env()

    command = sys.argv[1] if len(sys.argv) > 1 else ""

    if command == "get-chat-id":
        get_chat_id()
    elif command == "send-test":
        send_message("Hej! Din jobbmail-bot kan skicka Telegram-notiser.")
    elif command == "send":
        text = " ".join(sys.argv[2:]).strip()
        if not text:
            raise SystemExit('Skriv ett meddelande, t.ex. python telegram_bot.py send "hej"')
        send_message(text)
    else:
        print_help()


if __name__ == "__main__":
    main()
