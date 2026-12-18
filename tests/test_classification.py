"""Tester for klassificeringen. Kor fran reposets rot:

    python -m unittest discover -s tests -v

Inga natverksanrop: Gemini mockas.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from email import policy
from email.parser import BytesParser
from unittest import mock

import gmail_ai_watcher as watcher
import gmail_imap_watcher
import telegram_control_bot
from gmail_ai_watcher import EmailMessage


def make_email(
    subject: str,
    body: str,
    sender: str = "Recruiter <jobs@example.com>",
    is_bulk: bool = False,
    mailbox: str = "INBOX",
) -> EmailMessage:
    return EmailMessage(
        message_id=f"test:{subject}",
        thread_id="test",
        sender=sender,
        subject=subject,
        date="Thu, 17 Dec 2026 09:00:00 +0100",
        snippet=body[:240],
        body=body,
        is_bulk=is_bulk,
        mailbox=mailbox,
    )


def llm_answer(**overrides) -> dict:
    answer = {
        "evidence": "",
        "refers_to_user_application": "unclear",
        "is_mass_mailing": False,
        "category": "other",
        "company_name": "Acme",
        "deadline": None,
        "summary": "Sammanfattning",
        "suggested_action": "Åtgärd",
        "confidence": 0.9,
    }
    answer.update(overrides)
    return answer


# Exempel som liknar det som gick fel: annonser som nämner intervju/deadline/offer.
JOB_AD_SV = make_email(
    "Sök våra lediga jobb – vi bokar intervjuer redan nästa vecka!",
    "Hej! Vi söker utvecklare till vårt team i Göteborg. Ansök här: https://example.com/jobs "
    "Vi bokar intervjuer löpande. Sista ansökningsdag 31 december. Avregistrera dig här.",
    is_bulk=True,
)
JOB_ALERT_EN = make_email(
    "New jobs for you: Junior Developer",
    "Take the next step in your career. Junior Developer at Example AB. Easy Apply. "
    "We offer competitive salary. Application deadline: Jan 15.",
    sender="LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
    is_bulk=True,
)
AD_WITHOUT_HEADER = make_email(
    "We're hiring!",
    "We're hiring backend developers. We offer great benefits and a fast interview process. Apply now!",
)
REAL_INTERVIEW = make_email(
    "Interview – Backend Intern",
    "Hi Mahdi, thank you for applying to the Backend Intern role at Acme. "
    "We would like to invite you to an interview. Please choose a time in Calendly.",
)
ATS_INTERVIEW_WITH_UNSUBSCRIBE = make_email(
    "Your application for Junior Developer at Volvo",
    "Hi! Your application for Junior Developer has been reviewed and we'd like to book an "
    "interview. Use the link to select a time. Manage email preferences.",
    sender="Volvo Careers <no-reply@teamtailor.com>",
    is_bulk=True,
)
REJECTION_WITH_JOB_LINKS = make_email(
    "Update on your application",
    "Thank you for your application to Spotify. Unfortunately we have decided to move forward "
    "with other candidates. See our other open positions at spotify.com/jobs.",
)
INTERVIEW_WITHOUT_CONTEXT = make_email(
    "Quick question",
    "Hi, can we schedule an interview next week? Best, Anna",
    sender="Anna <anna@startup.io>",
)
NEWSLETTER = make_email(
    "Final chance for 40% off",
    "Cyber Week sale ends in just 48 hours. Unsubscribe.",
    sender="Quillbot <updates@mail.quillbot.com>",
    is_bulk=True,
)
SECURITY = make_email(
    "Security alert",
    "New sign-in to your Google Account. no-reply@accounts.google.com",
    sender="Google <no-reply@accounts.google.com>",
)
CONFIRMATION_SV = make_email(
    "Tack för din ansökan",
    "Tack för din ansökan till tjänsten som IT-tekniker. Vi återkommer.",
)


def rules(email: EmailMessage) -> dict:
    return watcher.normalize_classification(email, watcher.classify_with_rules(email))


class FallbackRulesTest(unittest.TestCase):
    """Reservreglerna som anvands nar Gemini ar nere eller saknas."""

    def test_job_ads_are_not_interviews(self):
        for email in (JOB_AD_SV, JOB_ALERT_EN, AD_WITHOUT_HEADER):
            with self.subTest(email.subject):
                result = rules(email)
                self.assertEqual(result["category"], "job_ad")
                self.assertFalse(watcher.should_notify(result))

    def test_real_interview_is_high_and_notifies(self):
        result = rules(REAL_INTERVIEW)
        self.assertEqual(result["category"], "interview_invitation")
        self.assertEqual(result["importance"], "high")
        self.assertEqual(result["application_status"], "active")
        self.assertTrue(watcher.should_notify(result))

    def test_ats_interview_survives_unsubscribe_header(self):
        result = rules(ATS_INTERVIEW_WITH_UNSUBSCRIBE)
        self.assertEqual(result["category"], "interview_invitation")
        self.assertTrue(watcher.should_notify(result))

    def test_rejection_with_job_links_is_still_rejection(self):
        result = rules(REJECTION_WITH_JOB_LINKS)
        self.assertEqual(result["category"], "rejection")
        self.assertEqual(result["application_status"], "rejected")

    def test_interview_words_without_application_are_uncertain(self):
        result = rules(INTERVIEW_WITHOUT_CONTEXT)
        self.assertTrue(result["uncertain"])
        self.assertEqual(result["application_status"], "unknown")
        self.assertFalse(watcher.should_notify(result))

    def test_other_categories(self):
        self.assertEqual(rules(NEWSLETTER)["category"], "newsletter_or_spam")
        self.assertEqual(rules(SECURITY)["category"], "security_alert")
        self.assertEqual(rules(CONFIRMATION_SV)["category"], "confirmation")

    def test_whole_words_only(self):
        # "offers" och "styv" ska inte trigga "offer" eller "tyv".
        result = rules(make_email("Spring offers", "New offers on styva skor this week."))
        self.assertNotIn(result["category"], watcher.PROCESS_CATEGORIES | {"rejection"})


class GuardrailTest(unittest.TestCase):
    """Kod-reglerna som ratter till AI:ns svar."""

    def normalize(self, **answer) -> dict:
        return watcher.normalize_classification(JOB_AD_SV, llm_answer(**answer))

    def test_mass_mail_labelled_interview_becomes_job_ad(self):
        result = self.normalize(
            category="interview_invitation", refers_to_user_application="no", is_mass_mailing=True
        )
        self.assertEqual(result["category"], "job_ad")
        self.assertEqual(result["importance"], "low")
        self.assertIn("_guardrail", result)
        self.assertFalse(watcher.should_notify(result))

    def test_personal_interview_without_application_becomes_recruiter(self):
        result = self.normalize(
            category="interview_invitation", refers_to_user_application="no", is_mass_mailing=False
        )
        self.assertEqual(result["category"], "recruiter_outreach")
        self.assertTrue(watcher.should_notify(result))

    def test_mass_recruiter_mail_is_job_ad(self):
        result = self.normalize(category="recruiter_outreach", is_mass_mailing=True)
        self.assertEqual(result["category"], "job_ad")

    def test_unclear_process_mail_is_listed_not_pinged(self):
        result = self.normalize(category="next_step", refers_to_user_application="unclear")
        self.assertTrue(result["uncertain"])
        self.assertEqual(result["category"], "next_step")
        self.assertFalse(watcher.should_notify(result))

    def test_confirmed_process_mail_is_high(self):
        result = self.normalize(category="assessment", refers_to_user_application="yes")
        self.assertEqual(result["importance"], "high")
        self.assertTrue(result["requires_action"])
        self.assertTrue(watcher.should_notify(result))

    def test_ai_cannot_force_importance(self):
        result = self.normalize(category="job_ad", importance="high", requires_action=True)
        self.assertEqual(result["importance"], "low")
        self.assertFalse(result["requires_action"])
        self.assertFalse(watcher.should_notify(result))

    def test_invalid_values_are_safe(self):
        result = self.normalize(category="spam!!", refers_to_user_application="maybe")
        self.assertEqual(result["category"], "other")
        self.assertEqual(result["refers_to_user_application"], "unclear")

    def test_recruiter_ping_can_be_turned_off(self):
        result = self.normalize(category="recruiter_outreach")
        with mock.patch.dict(os.environ, {"NOTIFY_RECRUITERS": "false"}):
            self.assertFalse(watcher.should_notify(result))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def gemini_response(answer: dict) -> FakeResponse:
    payload = {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}
    return FakeResponse(json.dumps(payload).encode("utf-8"))


@mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_RETRY_SECONDS": "1"})
class GeminiPipelineTest(unittest.TestCase):
    def test_wrong_ai_label_is_corrected_end_to_end(self):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["payload"] = json.loads(request.data)
            return gemini_response(
                llm_answer(
                    evidence="Ansök här",
                    category="interview_invitation",
                    refers_to_user_application="no",
                    is_mass_mailing=True,
                )
            )

        with mock.patch.object(watcher.urllib.request, "urlopen", fake_urlopen):
            result = watcher.classify_with_openai(JOB_AD_SV)

        self.assertEqual(result["_classification_source"], "gemini")
        self.assertEqual(result["category"], "job_ad")
        self.assertFalse(watcher.should_notify(result))

        prompt = captured["payload"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Massutskicks-header: ja", prompt)
        self.assertIn("=== MAIL START ===", prompt)
        schema = captured["payload"]["generationConfig"]["responseSchema"]
        self.assertEqual(list(schema["properties"])[:4], [
            "evidence", "refers_to_user_application", "is_mass_mailing", "category"
        ])

    def test_gemini_down_uses_rules(self):
        def broken_urlopen(request, timeout):
            raise watcher.urllib.error.URLError("offline")

        with mock.patch.object(watcher.urllib.request, "urlopen", broken_urlopen), \
                mock.patch.object(watcher.time, "sleep"):
            result = watcher.classify_with_openai(JOB_ALERT_EN)

        self.assertEqual(result["_classification_source"], "local_fallback")
        self.assertEqual(result["category"], "job_ad")

    def test_batch_missing_item_falls_back(self):
        answer = {"results": [{"email_index": 0, "job_title": "Backend Intern", **llm_answer(
            category="interview_invitation", refers_to_user_application="yes"
        )}]}

        with mock.patch.object(
            watcher.urllib.request, "urlopen", lambda request, timeout: gemini_response(answer)
        ):
            results = watcher.classify_batch_with_gemini([REAL_INTERVIEW, JOB_AD_SV])

        self.assertEqual(results[0]["category"], "interview_invitation")
        self.assertEqual(results[0]["job_title"], "Backend Intern")
        self.assertEqual(results[1]["_classification_source"], "local_fallback")
        self.assertEqual(results[1]["category"], "job_ad")


class ParsingTest(unittest.TestCase):
    def test_html_without_css_and_scripts(self):
        html = (
            "<html><head><title>x</title><style>.a{color:red}</style></head>"
            "<body><p>Hej &amp; välkommen</p><script>var x=1;</script></body></html>"
        )
        self.assertEqual(watcher.strip_html(html), "Hej & välkommen")

    def test_broken_html_without_closing_head(self):
        self.assertEqual(watcher.strip_html("<head><style>x</style><body>Text kvar"), "Text kvar")

    def test_invisible_preheader_chars_removed(self):
        self.assertEqual(watcher.normalize_text("Hej \u034f \ufeff \u200b där"), "Hej där")

    def test_imap_message_detects_bulk_header(self):
        raw = (
            b"From: Jobs <jobs@example.com>\r\n"
            b"Subject: =?utf-8?q?S=C3=B6k_jobb?=\r\n"
            b"List-Unsubscribe: <mailto:unsub@example.com>\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n\r\n"
            b"<style>p{}</style><p>Ans\xc3\xb6k h\xc3\xa4r</p>"
        )
        message = BytesParser(policy=policy.default).parsebytes(raw)
        parsed = gmail_imap_watcher.parse_message("1", message, mailbox="[Gmail]/Spam")
        self.assertTrue(parsed.is_bulk)
        self.assertEqual(parsed.mailbox, "[Gmail]/Spam")
        self.assertEqual(parsed.subject, "Sök jobb")
        self.assertEqual(parsed.body, "Ansök här")

    def test_openai_schema_is_strict(self):
        schema = watcher.to_openai_strict_schema(watcher.classification_schema())
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["deadline"]["type"], ["string", "null"])
        self.assertNotIn("minimum", schema["properties"]["confidence"])


class ReportTest(unittest.TestCase):
    def test_check_report_counts_ads_and_lists_uncertain(self):
        items = []
        for email in (JOB_AD_SV, JOB_ALERT_EN, INTERVIEW_WITHOUT_CONTEXT, REAL_INTERVIEW):
            result = rules(email)
            items.append({**result, "subject": email.subject})
        report = telegram_control_bot.application_report({"classifications": items}, "Klart.")

        self.assertIn("Jobbannonser och jobbtips (ingen notis): 2", report)
        self.assertIn("OSÄKERT – KOLLA SJÄLV", report)
        self.assertIn("Quick question", report)
        self.assertIn("intervju - Interview – Backend Intern", report)

    def test_telegram_text_for_recruiter(self):
        result = watcher.normalize_classification(
            INTERVIEW_WITHOUT_CONTEXT,
            llm_answer(category="recruiter_outreach", evidence="can we schedule an interview"),
        )
        text = watcher.build_telegram_text(INTERVIEW_WITHOUT_CONTEXT, result)
        self.assertTrue(text.startswith("REKRYTERARE HÖR AV SIG"))
        self.assertIn('Varför: "can we schedule an interview"', text)


if __name__ == "__main__":
    unittest.main()
