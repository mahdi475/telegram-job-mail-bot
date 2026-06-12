# Telegram Jobbmail Bot

Det här är första byggstenen: en Telegram-bot som kan skicka meddelanden till dig.
Sen kan vi koppla den till mail och AI-klassificering.

## Viktigt först

Din bot-token syntes i en bild. Skapa därför en ny token i Telegram innan du fortsätter:

1. Öppna `@BotFather`.
2. Skriv `/revoke`.
3. Välj din bot.
4. BotFather ger dig en ny token.
5. Använd bara den nya token i `.env`.

## 1. Skapa din lokala `.env`

Kopiera filen `.env.example` och döp kopian till `.env`.

Fyll i:

```env
TELEGRAM_BOT_TOKEN=din_nya_token
TELEGRAM_CHAT_ID=ditt_chat_id
```

## 2. Hitta ditt chat_id

Skriv först `/start` eller `hej` till din bot i Telegram.

Kör sedan:

```powershell
python telegram_bot.py get-chat-id
```

Du får då se ett eller flera chat-id:n. Kopiera rätt id till `.env`.

## 3. Skicka testmeddelande

Kör:

```powershell
python telegram_bot.py send-test
```

Om allt fungerar får du ett meddelande i Telegram:

```text
Hej! Din jobbmail-bot kan skicka Telegram-notiser.
```

## 4. Skicka eget meddelande

```powershell
python telegram_bot.py send "Viktigt jobbmail: du har fått en intervju."
```

## 5. Installera Python-bibliotek

Kör detta i bot-mappen:

```powershell
python -m pip install -r requirements.txt
```

## 6. Skapa Gmail API credentials

Du ska inte skriva ditt Gmail-lösenord i koden. Gmail-delen använder Google OAuth.

1. Gå till Google Cloud Console.
2. Skapa ett nytt projekt, till exempel `Jobbmail Bot`.
3. Aktivera `Gmail API`.
4. Gå till OAuth consent screen och skapa en app i testläge.
5. Lägg till din mail som test user:

```text
mahdi.mosavi.work@gmail.com
```

6. Skapa OAuth Client ID med typen `Desktop app`.
7. Ladda ner JSON-filen.
8. Döp filen till `credentials.json`.
9. Lägg `credentials.json` i samma mapp som `gmail_ai_watcher.py`.

## 7. Lägg till Gmail och AI i `.env`

Öppna `.env`:

```powershell
notepad .env
```

Se till att dessa rader finns:

```env
GMAIL_ACCOUNT=mahdi.mosavi.work@gmail.com
GMAIL_QUERY=is:unread newer_than:30d
MAX_EMAILS=10
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-nano
NOTIFY_REJECTIONS=true
```

Om `OPENAI_API_KEY` är tom använder scriptet enkel regelbaserad klassning. När du lägger in en OpenAI API-nyckel använder det AI-klassning.

## 8. Logga in mot Gmail

Kör:

```powershell
python gmail_ai_watcher.py auth
```

En webbläsare öppnas. Logga in med:

```text
mahdi.mosavi.work@gmail.com
```

Om Google visar att appen är i testläge, välj att fortsätta till din egen app.

## 9. Förhandsgranska mail

```powershell
python gmail_ai_watcher.py preview
```

Det visar vilka olästa mail som matchar:

```text
is:unread newer_than:30d
```

## 10. Testa utan att skicka Telegram

```powershell
python gmail_ai_watcher.py check-once --dry-run
```

## 11. Kör på riktigt

```powershell
python gmail_ai_watcher.py check-once
```

Om ett mail är viktigt skickas en Telegram-notis.

## 12. Testa AI/regler med text

```powershell
python gmail_ai_watcher.py classify-text "Tack för din ansökan, vi återkommer."
python gmail_ai_watcher.py classify-text "Vi vill gärna boka en intervju med dig nästa vecka."
```
