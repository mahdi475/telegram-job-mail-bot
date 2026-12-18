# Telegram Job Mail Bot

A Python bot that watches my job-search inbox, uses an LLM to find the emails that matter and sends me a Telegram alert. No more checking 100 emails by hand.

```text
Gmail (IMAP) -> classify with Gemini, or rules as fallback -> Telegram alert
```

- Sorts mail into interview invitations, assessments, offers, next steps, rejections, recruiter outreach, job ads and more
- Tells job ads ("apply here!") apart from real interview invites: a process category needs proof that I actually applied
- Runs as a `systemd` service on a small Linux server and checks mail at set times (by default 08:00 and 18:00)
- Telegram commands such as `/check`, `/check_all`, `/status` and `/schedule` work from anywhere
- Gemini mode needs only the Python standard library
- Secrets stay in a local `.env` file that is never committed

**Tech:** Python, Gmail IMAP, Gemini API (OpenAI optional), Telegram Bot API, systemd, Linux

Deployment guide: [README_DEPLOY.md](README_DEPLOY.md). The setup guide below is in Swedish.

### How classification works

```text
mail -> clean text (no CSS/JS, no invisible preheader chars) + bulk-header hint
     -> Gemini with a JSON schema (evidence -> "did I apply?" -> mass mail? -> category)
        or local rules if Gemini is down
     -> guardrails in code -> notify / list / count
```

The model only reports facts. Code decides importance and notifications:

| Category from the model | Did I apply? | Result |
|---|---|---|
| interview / next step / assessment / offer | yes | Telegram ping |
| interview / next step / assessment / offer | unclear | listed as "osäkert", no ping |
| interview / next step / assessment / offer | no, mass mail | job ad, only counted |
| interview / next step / assessment / offer | no, personal | recruiter outreach, ping |
| recruiter outreach | mass mail | job ad, only counted |

Tests (no network, Gemini is mocked):

```bash
python -m unittest discover -s tests -v
```

---

## Setup (svenska)

En lokal bot som kan läsa jobbmail, klassificera dem och skicka Telegram-notis när något verkar viktigt.

Rekommenderad väg just nu:

```text
Gmail IMAP -> klassificering -> Telegram
```

Den vägen kräver inte Google Cloud och ska inte be dig betala Google.

## 1. Telegram är redan klart

Du har redan testat:

```powershell
python telegram_bot.py send-test
```

Om du får ett Telegram-meddelande fungerar Telegram-delen.

## 2. Lägg aldrig hemligheter i GitHub

Filen `.env` är ignorerad av git och ska bara finnas lokalt på din dator.

Fyll i `.env` genom att köra:

```powershell
notepad .env
```

## 3. Gratis Gmail-väg: IMAP + App Password

Om Google Cloud visar en ruta om betalning, prepayment eller billing, lämna den sidan.

Gör istället detta:

1. Gå till ditt Google-konto.
2. Öppna Security / Säkerhet.
3. Slå på 2-Step Verification om den inte redan är på.
4. Öppna Google App Passwords:

```text
https://myaccount.google.com/apppasswords
```

5. Skapa ett app password, till exempel med namnet `Jobbmail Bot`.
6. Kopiera lösenordet med 16 tecken.

Viktigt: använd inte ditt vanliga Gmail-lösenord i boten.

## 4. Fyll i `.env`

Din `.env` ska innehålla ungefär detta:

```env
TELEGRAM_BOT_TOKEN=din_telegram_token
TELEGRAM_CHAT_ID=ditt_chat_id

GMAIL_ACCOUNT=your.address@gmail.com
GMAIL_APP_PASSWORD=ditt_16_tecken_google_app_password
IMAP_HOST=imap.gmail.com
IMAP_MAILBOX=INBOX
IMAP_SEARCH=UNSEEN
MAX_EMAILS=10

GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash-lite
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-nano
MAX_BODY_CHARS=5000
NOTIFY_REJECTIONS=true
```

Om `OPENAI_API_KEY` är tom använder boten regelbaserad klassificering. Det räcker för första versionen.

## 5. Testa Gmail-inloggning

```powershell
python gmail_imap_watcher.py auth
```

Om det fungerar ser du:

```text
Gmail IMAP-inloggning fungerar for: your.address@gmail.com
```

## 6. Se vilka mail den hittar

```powershell
python gmail_imap_watcher.py preview
```

Standard är att bara läsa olästa mail:

```env
IMAP_SEARCH=UNSEEN
```

## 7. Testa utan att skicka Telegram

```powershell
python gmail_imap_watcher.py check-once --dry-run
```

Om du tidigare testade med en gammal version och vill lata boten kolla samma mail igen:

```powershell
python gmail_imap_watcher.py reset-state
```

Det visar vad den skulle skicka till Telegram, men skickar inget och sparar ingen historik.

## 8. Kör på riktigt

```powershell
python gmail_imap_watcher.py check-once
```

Om ett mail verkar viktigt skickas en Telegram-notis.

I Telegram kan du anvanda `/check_all` for att analysera upp till 100 bade lasta och
olasta mail utan att andra historiken for den vanliga `/check`:

```env
MAX_ALL_EMAILS=100
CHECK_ALL_BATCH_SIZE=10
CHECK_ALL_BODY_CHARS=1600
```

## 9. Testa klassificering med text

```powershell
python gmail_imap_watcher.py classify-text "Tack för din ansökan, vi återkommer."
python gmail_imap_watcher.py classify-text "Vi vill gärna boka en intervju med dig nästa vecka."
```

## 10. Aktivera riktig AI-klassificering

For 200+ jobb ar lokal regelklassning okej som backup, men du vill helst ha en riktig liten AI-hjarna.

1. Skapa en Gemini API-nyckel i Google AI Studio.
2. Oppna `.env`:

```powershell
notepad .env
```

3. Fyll i:

```env
GEMINI_API_KEY=din_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash-lite
MAX_BODY_CHARS=5000
```

Nar `GEMINI_API_KEY` finns skickas amne, avsandare och mailtext till Gemini for klassificering.
Om du hellre vill anvanda OpenAI senare kan du fylla i `OPENAI_API_KEY`; Gemini anvands forst om bada finns.

## 11. Installera extra Python-bibliotek

För IMAP-vägen behövs inga extra bibliotek om du kör utan OpenAI API.

Om du vill använda OpenAI API eller den gamla Google Cloud-vägen:

```powershell
python -m pip install -r requirements.txt
```

## 12. Alternativ: Gmail API via Google Cloud

Det här är den gamla OAuth-vägen. Hoppa över den om Google ber om prepayment.

1. Skapa Google Cloud-projekt.
2. Aktivera Gmail API.
3. Skapa OAuth consent screen i testläge.
4. Lägg till test user: `your.address@gmail.com`.
5. Skapa OAuth Client ID med typen `Desktop app`.
6. Ladda ner JSON-filen.
7. Döp den till `credentials.json`.
8. Lägg den i samma mapp som `gmail_ai_watcher.py`.

Kör sedan:

```powershell
python gmail_ai_watcher.py auth
python gmail_ai_watcher.py preview
python gmail_ai_watcher.py check-once --dry-run
```

## Telegram-kontrollbot

Starta kontrollboten i ett PowerShell-fonster:

```powershell
python telegram_control_bot.py
```

Lat fonstret vara oppet. Skriv sedan i Telegram:

```text
/check
```

Du kan ocksa skriva:

```text
las mail
kolla mail
/preview
/reset
/schedule
/help
```

`/check` laser nya olasta mail och skickar viktiga notiser.

## Server

For always-on serverdeploy, se `README_DEPLOY.md`.
