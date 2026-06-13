# Server Deploy

This is the always-on setup for a small Linux server such as Oracle Cloud Always Free.

## Server idea

The server runs:

```bash
python3 telegram_control_bot.py
```

as a `systemd` service. It can check mail automatically at fixed times, and you can also open Telegram anywhere and send:

```text
/check
```

## 1. Install packages

On Ubuntu:

```bash
sudo apt update
sudo apt install -y git python3
```

Gemini mode does not need extra Python packages.

## 2. Clone the repo

```bash
cd /opt
sudo git clone https://github.com/mahdi475/telegram-job-mail-bot.git
sudo chown -R "$USER":"$USER" /opt/telegram-job-mail-bot
cd /opt/telegram-job-mail-bot
```

If the repo is private, GitHub may ask you to authenticate.

## 3. Create `.env`

```bash
cp .env.example .env
nano .env
```

Fill in your real secrets on the server:

```env
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
GMAIL_ACCOUNT=mahdi.mosavi.work@gmail.com
GMAIL_APP_PASSWORD=...
IMAP_HOST=imap.gmail.com
IMAP_MAILBOX=INBOX
IMAP_MAILBOXES=INBOX,[Gmail]/Spam,[Gmail]/All Mail
IMAP_SEARCH=UNSEEN
MAX_EMAILS=10
MAX_BODY_CHARS=5000
SCHEDULE_TIMES=08:00,18:00
SCHEDULE_NOTIFY_WHEN_EMPTY=true
GEMINI_API_KEY=...
GEMINI_MODEL=gemini-2.5-flash-lite
NOTIFY_REJECTIONS=true
```

Never commit `.env`.

## 4. Test manually

```bash
python3 telegram_control_bot.py
```

Open Telegram and send:

```text
/status
/schedule
/check
```

Stop the manual run with `Ctrl+C`.

## 5. Install systemd service

```bash
sudo cp deploy/jobmail-bot.service /etc/systemd/system/jobmail-bot.service
sudo systemctl daemon-reload
sudo systemctl enable jobmail-bot
sudo systemctl start jobmail-bot
```

The service sets `TZ=Europe/Stockholm`, so `SCHEDULE_TIMES=08:00,18:00` uses Swedish time.

## 6. Check logs

```bash
sudo systemctl status jobmail-bot
sudo journalctl -u jobmail-bot -f
```

## 7. Update later

```bash
cd /opt/telegram-job-mail-bot
git pull
sudo systemctl restart jobmail-bot
```
