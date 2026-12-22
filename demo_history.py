"""Skapar demo_history.db med 12 pahittade mail, sa att projektet kan visas upp.

Foretag, personer och mail ar pahittade. AI-svaren nedan ar ocksa skrivna for
hand, men de gar genom samma guardrails som riktiga svar.

    python demo_history.py
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any

import job_history
from gmail_ai_watcher import EmailMessage, normalize_classification


DEMO_FILE = job_history.BASE_DIR / "demo_history.db"

# (dagar sedan, avsandare, amne, AI-svar)
DEMO_EMAILS: list[tuple[int, str, str, dict[str, Any]]] = [
    (21, "Fjordbyte <jobb@fjordbyte.example>", "Tack för din ansökan", {
        "category": "confirmation", "refers_to_user_application": "yes",
        "company_name": "Fjordbyte AB",
        "evidence": "Tack för din ansökan till rollen som backendutvecklare.",
        "summary": "Ansökan till backendutvecklare är mottagen.",
    }),
    (2, "Sara på Fjordbyte <sara@fjordbyte.example>", "Intervju nästa vecka?", {
        "category": "interview_invitation", "refers_to_user_application": "yes",
        "company_name": "Fjordbyte AB",
        "evidence": "Vi har läst din ansökan och vill gärna boka en intervju.",
        "summary": "Fjordbyte vill boka en intervju om din ansökan.",
    }),
    (30, "Pixelälv Careers <careers@pixelalv.example>", "We received your application", {
        "category": "confirmation", "refers_to_user_application": "yes",
        "company_name": "Pixelälv AB",
        "evidence": "We have received your application for Junior Developer.",
        "summary": "Ansökan till Junior Developer är mottagen.",
    }),
    (6, "Pixelälv Careers <careers@pixelalv.example>", "Update on your application", {
        "category": "rejection", "refers_to_user_application": "yes",
        "company_name": "Pixelälv AB",
        "evidence": "we have decided to move forward with other candidates",
        "summary": "Pixelälv går vidare med andra kandidater.",
    }),
    (4, "Pixelälv Careers <careers@pixelalv.example>", "How was your experience with us?", {
        "category": "survey_or_feedback", "refers_to_user_application": "yes",
        "company_name": "Pixelälv AB",
        "evidence": "Tell us about your experience as a candidate.",
        "summary": "Enkät om hur rekryteringen upplevdes.",
    }),
    (1, "Tallmo Robotics <hr@tallmo.example>", "Your coding test", {
        "category": "assessment", "refers_to_user_application": "yes",
        "company_name": "Tallmo Robotics",
        "evidence": "As the next part of your application, please complete the coding test.",
        "summary": "Kodtest att göra för ansökan hos Tallmo Robotics.",
    }),
    (5, "Bryggkod <hej@bryggkod.example>", "Offer: Summer internship", {
        "category": "offer", "refers_to_user_application": "yes",
        "company_name": "Bryggkod AB",
        "evidence": "We are happy to offer you the summer internship you applied for.",
        "summary": "Bryggkod erbjuder en sommarpraktik.",
    }),
    # AI:n kallar mailet intervju, men anvandaren har inte sokt: blir rekryterare.
    (3, "Elin Lumotrail <elin@lumotrail.example>", "Quick chat about a role?", {
        "category": "interview_invitation", "refers_to_user_application": "no",
        "company_name": "Lumotrail",
        "evidence": "I found your profile and would love to set up an interview.",
        "summary": "En rekryterare vill prata om en roll du inte har sökt.",
    }),
    # Samma fel, men ett massutskick: blir jobbannons.
    (2, "Kvistlund Systems <news@kvistlund.example>", "Vi bokar intervjuer nu!", {
        "category": "interview_invitation", "refers_to_user_application": "no",
        "is_mass_mailing": True, "company_name": "Kvistlund Systems",
        "evidence": "Ansök idag, vi bokar intervjuer löpande.",
        "summary": "Annons för flera lediga tjänster.",
    }),
    # Oklart om anvandaren har sokt: markeras som osaker.
    (1, "Anna Brinkmoss <anna@brinkmoss.example>", "Quick question", {
        "category": "interview_invitation", "refers_to_user_application": "unclear",
        "company_name": "Brinkmoss",
        "evidence": "Can we schedule an interview next week?",
        "summary": "Anna frågar om en intervju, men inte för vilken roll.",
    }),
    (3, "Stackvitamin <weekly@stackvitamin.example>", "10 tips for your CV", {
        "category": "newsletter_or_spam", "refers_to_user_application": "no",
        "is_mass_mailing": True, "company_name": "Stackvitamin",
        "evidence": "This week: 10 tips for a better CV.",
        "summary": "Nyhetsbrev med CV-tips.",
    }),
    # Som nar Gemini ar nere och de lokala reglerna tar over.
    (8, "Granlid Energi <rekrytering@granlid.example>", "Tack för din ansökan", {
        "category": "confirmation", "refers_to_user_application": "yes",
        "company_name": "Granlid Energi", "source": "local_fallback",
        "evidence": "tack for din ansokan",
        "summary": "Mailet bekräftar att ansökan är mottagen.",
    }),
]


def main() -> None:
    # Pekar om sokvagen, sa att demon aldrig kan skriva i den riktiga historiken.
    os.environ["JOB_HISTORY_DB"] = str(DEMO_FILE)
    DEMO_FILE.unlink(missing_ok=True)

    now = datetime.now(timezone.utc)
    for number, (days_ago, sender, subject, answer) in enumerate(DEMO_EMAILS, start=1):
        email_message = EmailMessage(
            message_id=f"demo:{number}",
            thread_id=f"demo:{number}",
            sender=sender,
            subject=subject,
            # Olika minut per mail, sa att ordningen alltid blir densamma.
            date=format_datetime(now - timedelta(days=days_ago, minutes=number)),
            snippet="",
            body="",
        )
        classification = normalize_classification(email_message, answer)
        classification["_classification_source"] = answer.get("source", "gemini")
        job_history.save_classification(email_message, classification)

    print(f"Skapade {DEMO_FILE.name} med {len(DEMO_EMAILS)} pahittade mail.")


if __name__ == "__main__":
    main()
