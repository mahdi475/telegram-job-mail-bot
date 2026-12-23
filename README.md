# Telegram Job Mail Bot

When you apply for a lot of jobs, your inbox gets messy fast. Confirmations, newsletters and job ads pile up, and somewhere in the middle is the one mail asking if you're free for an interview.

I built this bot so I don't have to dig for that mail. It reads my Gmail, works out what each message is about, and pings me on Telegram when a company wants something from me.

```text
Gmail (IMAP) -> Gemini, or keyword rules if Gemini is down -> Telegram
```

It runs on a small Linux server and checks the inbox at 08:00 and 18:00. I can also send it `/check` from my phone whenever I'm curious.

Built with Python, Gmail IMAP, the Gemini API, the Telegram Bot API, SQLite, systemd and MCP. The bot itself only needs the Python standard library.

## Job ads that look like interviews

The first version kept falling for job ads. "Apply now, we're booking interviews this week!" uses the same words as a real invitation, so it sent me alerts about jobs I had never applied for.

Now the AI doesn't get to decide what is important. It answers a few questions about each mail: which sentence shows what this is about, have I already applied, was it sent to lots of people, and which category fits? Regular Python code makes the decision from there.

| The AI says | Have I applied? | What happens |
|---|---|---|
| interview, next step, test or offer | yes | alert on Telegram |
| interview, next step, test or offer | unclear | listed as uncertain, no alert |
| interview, next step, test or offer | no, and it's a mass mailing | counted as a job ad |
| interview, next step, test or offer | no, but it's personal | a recruiter, alert on Telegram |

If Gemini is down, a set of keyword rules takes over. When those rules aren't sure, the bot leaves the mail and tries again on the next check.

## Telegram commands

| Command | What it does |
|---|---|
| `/check` | Looks at new unread mail |
| `/check_all` | Goes through up to 100 mails, read and unread, and sums up every application |
| `/preview` | Shows how many unread mails are waiting |
| `/status` | Shows if Gmail and the AI are set up |
| `/schedule` | Shows the automatic check times |
| `/reset` | Forgets which mails have been handled |

The bot answers in Swedish.

## Running it yourself

You need Python 3, a Gmail account and a Telegram account.

```bash
git clone https://github.com/mahdi475/telegram-job-mail-bot.git
cd telegram-job-mail-bot
cp .env.example .env
```

All settings and passwords go in `.env`, which git ignores.

**Telegram.** Create a bot with [@BotFather](https://t.me/BotFather) and put the token in `TELEGRAM_BOT_TOKEN`. Send your new bot a message, then run this to find your `TELEGRAM_CHAT_ID`:

```bash
python telegram_bot.py get-chat-id
python telegram_bot.py send-test
```

**Gmail.** Turn on 2-Step Verification in your Google account and create an [app password](https://myaccount.google.com/apppasswords). Put it in `GMAIL_APP_PASSWORD`, and your address in `GMAIL_ACCOUNT`. Your normal Gmail password won't work here.

**Gemini.** Create an API key in [Google AI Studio](https://aistudio.google.com/) and put it in `GEMINI_API_KEY`. OpenAI also works, through `OPENAI_API_KEY`, after `pip install -r requirements.txt`. The Telegram bot needs one of the two to start. The `gmail_imap_watcher.py` commands below also run without a key and then use the simpler keyword rules.

Then try it in small steps:

```bash
python gmail_imap_watcher.py auth                  # can it log in?
python gmail_imap_watcher.py preview               # which mails does it see?
python gmail_imap_watcher.py check-once --dry-run  # what would it send?
python telegram_control_bot.py                     # start the bot
```

To keep it running on a server, see [README_DEPLOY.md](README_DEPLOY.md).

A few settings in `.env` that are nice to know about:

| Setting | Meaning |
|---|---|
| `SCHEDULE_TIMES` | When to check the inbox, for example `08:00,18:00` |
| `IMAP_MAILBOXES` | Which folders to read, including spam if you want |
| `MAX_EMAILS` | How many mails to read per folder in each check |
| `NOTIFY_RECRUITERS` | Alert when a recruiter writes to you personally |

There is also an older version that uses the Gmail API and OAuth instead of an app password, in `gmail_ai_watcher.py`. It needs a Google Cloud project, a `credentials.json` file and `requirements.txt`.

## Asking an AI assistant about your job mail

The bot saves how it sorted each mail in a small SQLite database, `job_history.db`. `mcp_server.py` lets an AI assistant such as Claude Code read that database through [MCP](https://modelcontextprotocol.io), a standard way to give assistants access to tools. You can then ask things like:

- Did I miss anything important this week?
- Have I heard back from Fjordbyte?
- Why was that mail marked as a recruiter?

The server can only read. It can't send, delete or change mail, and it never contacts Gmail or Gemini.

Install it (Python 3.11 or newer):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-mcp.txt
```

**Try the demo.** This creates 12 made-up mails from made-up companies, so no real inbox is needed. Replace `/full/path` with the path to this folder.

```bash
.venv/bin/python demo_history.py
claude mcp add --env JOB_HISTORY_DB=demo_history.db --transport stdio job-mail-demo -- /full/path/.venv/bin/python /full/path/mcp_server.py
```

**Use your own mail.** Fill the database with your latest 100 mails, then add the server. Nothing is sent to Telegram.

```bash
python gmail_imap_watcher.py backfill --max 100
claude mcp add --transport stdio job-mail -- /full/path/.venv/bin/python /full/path/mcp_server.py
```

The database is created on the machine where the bot runs. If the bot lives on a server, run `backfill` on your own computer as well. To keep the file somewhere else, set `JOB_HISTORY_DB`. The MCP server doesn't read `.env`, so pass it with `--env` like in the demo.

## What happens to your mail

- With a Gemini or OpenAI key, the sender, subject and text of each mail are sent to that service to be sorted.
- The database holds the sender, subject, category, a short summary and a short quote. The full text is never saved.
- An assistant connected through MCP sees what is in the database.
- `.env` and all database files are ignored by git.

## Tests

```bash
python -m unittest discover -s tests
```

They need no network and no accounts. The MCP tests are skipped if the MCP package isn't installed.

## Known limits

- If you apply for two roles at the same company, a search shows one latest status for both. The mails are still listed one by one.
- The keyword rules only know Swedish and English.
