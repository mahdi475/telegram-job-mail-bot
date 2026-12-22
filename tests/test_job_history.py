"""Tester for jobbhistoriken. Varje test far en egen tom databas i en temp-mapp."""

from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

import gmail_ai_watcher as watcher
import gmail_imap_watcher
import job_history
from gmail_ai_watcher import EmailMessage


def make_email(message_id: str = "imap:<1@example.com>", days_ago: float = 1, **overrides) -> EmailMessage:
    fields = {
        "message_id": message_id,
        "thread_id": "test",
        "sender": "Acme <jobs@example.com>",
        "subject": "Interview",
        "date": format_datetime(datetime.now(timezone.utc) - timedelta(days=days_ago)),
        "snippet": "",
        "body": "HEMLIG MAILTEXT",
    }
    fields.update(overrides)
    return EmailMessage(**fields)


def make_classification(source: str = "gemini", **answer) -> dict:
    fields = {
        "category": "interview_invitation",
        "refers_to_user_application": "yes",
        "is_mass_mailing": False,
        "company_name": "Acme",
        "evidence": "we would like to invite you",
        "summary": "Inbjudan till intervju",
    }
    fields.update(answer)
    result = watcher.normalize_classification(make_email(), fields)
    result["_classification_source"] = source
    return result


class HistoryTestCase(unittest.TestCase):
    """Pekar JOB_HISTORY_DB pa en temp-fil, sa att den riktiga databasen aldrig rors."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_file = Path(folder.name) / "test.db"
        env = mock.patch.dict(os.environ, {"JOB_HISTORY_DB": str(self.db_file)})
        env.start()
        self.addCleanup(env.stop)

    def row_count(self) -> int:
        connection = sqlite3.connect(self.db_file)
        try:
            return connection.execute("SELECT COUNT(*) FROM job_history").fetchone()[0]
        finally:
            connection.close()


class SaveTest(HistoryTestCase):
    def test_save_and_read_back(self):
        email = make_email(date="Thu, 17 Dec 2026 09:00:00 +0100")
        job_history.save_classification(email, make_classification())
        row = job_history.get_by_id(email.message_id)

        self.assertEqual(tuple(row), job_history.COLUMNS)
        self.assertEqual(row["date"], "2026-12-17T08:00:00+00:00")
        self.assertEqual(row["category"], "interview_invitation")
        self.assertIs(row["requires_action"], True)
        self.assertIsNone(row["guardrail"])
        self.assertEqual(row["source"], "gemini")

    def test_same_email_twice_updates_the_row(self):
        job_history.save_classification(make_email(), make_classification())
        job_history.save_classification(make_email(), make_classification(category="rejection"))

        self.assertEqual(self.row_count(), 1)
        self.assertEqual(job_history.get_by_id(make_email().message_id)["category"], "rejection")

    def test_rules_never_overwrite_ai(self):
        for ai_source in ("gemini", "openai"):
            for rule_source in ("local_fallback", "rules"):
                with self.subTest(ai=ai_source, rules=rule_source):
                    email = make_email(message_id=f"{ai_source}-{rule_source}")
                    job_history.save_classification(email, make_classification(ai_source))
                    job_history.save_classification(
                        email, make_classification(rule_source, category="other")
                    )
                    row = job_history.get_by_id(email.message_id)
                    self.assertEqual(row["source"], ai_source)
                    self.assertEqual(row["category"], "interview_invitation")

    def test_ai_overwrites_rules(self):
        job_history.save_classification(make_email(), make_classification("local_fallback"))
        job_history.save_classification(make_email(), make_classification("gemini", category="offer"))
        row = job_history.get_by_id(make_email().message_id)
        self.assertEqual((row["source"], row["category"]), ("gemini", "offer"))

    def test_body_is_never_stored(self):
        # Aven om AI:n skulle kopiera in hela mailet i evidence och summary.
        long_text = "x" * 5000
        job_history.save_classification(
            make_email(), make_classification(evidence=long_text, summary=long_text)
        )
        row = job_history.get_by_id(make_email().message_id)
        self.assertEqual(len(row["evidence"]), job_history.MAX_TEXT_CHARS)
        self.assertEqual(len(row["summary"]), job_history.MAX_TEXT_CHARS)
        self.assertNotIn(b"HEMLIG MAILTEXT", self.db_file.read_bytes())

    def test_broken_characters_and_date(self):
        email = make_email(subject="Trasig \udce4 rubrik", date="inte ett datum")
        job_history.save_classification(email, make_classification())
        row = job_history.get_by_id(email.message_id)
        self.assertEqual(row["subject"], "Trasig ? rubrik")
        self.assertIsNone(row["date"])


class ReadTest(HistoryTestCase):
    def test_list_important_filters_and_sorts(self):
        def save(name: str, days_ago: float, **answer) -> None:
            job_history.save_classification(
                make_email(message_id=name, days_ago=days_ago), make_classification(**answer)
            )

        save("old", 20)
        save("older", 3)
        save("newer", 1)
        save("uncertain", 2, refers_to_user_application="unclear")
        save("rejection", 1, category="rejection")

        ids = [row["message_id"] for row in job_history.list_important(days=7, limit=20)]
        self.assertEqual(ids, ["newer", "uncertain", "older"])
        self.assertEqual(len(job_history.list_important(days=7, limit=2)), 2)

    def test_important_mail_with_broken_date_is_not_hidden(self):
        job_history.save_classification(make_email(date=""), make_classification())
        self.assertEqual(len(job_history.list_important(days=1, limit=20)), 1)

    def test_search_ignores_case_accents_spaces_and_company_form(self):
        job_history.save_classification(make_email("1"), make_classification(company_name="ACME AB"))
        job_history.save_classification(make_email("2"), make_classification(company_name="Pixel Älv"))

        for query in ("ACME AB", "acme", " Acme ", "AB Acme", "acme inc."):
            with self.subTest(query):
                self.assertEqual([r["message_id"] for r in job_history.search_company(query)], ["1"])
        self.assertEqual([r["message_id"] for r in job_history.search_company("pixelalv")], ["2"])

    def test_search_matches_start_of_name_only(self):
        job_history.save_classification(make_email("1"), make_classification(company_name="Acme Cars"))
        self.assertEqual(len(job_history.search_company("acme")), 1)
        self.assertEqual(job_history.search_company("cars"), [])

    def test_search_skips_ads_and_empty_queries(self):
        job_history.save_classification(make_email("1"), make_classification(category="job_ad"))
        job_history.save_classification(
            make_email("2"), make_classification(category="newsletter_or_spam")
        )
        self.assertEqual(job_history.search_company("acme"), [])

        job_history.save_classification(make_email("3"), make_classification())
        for query in ("", "   ", "!?", "Unknown Company"):
            with self.subTest(query):
                self.assertEqual(job_history.search_company(query), [])

    def test_reading_never_creates_or_changes_the_database(self):
        with self.assertRaises(FileNotFoundError):
            job_history.get_by_id("1")
        self.assertFalse(self.db_file.exists())

        job_history.save_classification(make_email(), make_classification())
        connection = job_history.connect_read_only()
        self.addCleanup(connection.close)
        with self.assertRaises(sqlite3.OperationalError):
            connection.execute("DELETE FROM job_history")


class BotTest(HistoryTestCase):
    """check_once, check_all och backfill utan riktig Gmail, Gemini eller Telegram."""

    def setUp(self):
        super().setUp()
        self.sent: list[str] = []
        self.emails = [make_email()]
        self.answer = make_classification()
        for target, name, value in (
            (gmail_imap_watcher, "STATE_FILE", self.db_file.with_name("state.json")),
            (gmail_imap_watcher, "connect", mock.MagicMock()),
            (gmail_imap_watcher, "mailbox_names", lambda: ["INBOX"]),
            (gmail_imap_watcher, "select_mailbox", lambda client, mailbox: True),
            (gmail_imap_watcher, "search_uids", lambda client, limit: range(len(self.emails))),
            (gmail_imap_watcher, "fetch_message", lambda client, uid: object()),
            (gmail_imap_watcher, "parse_message", lambda uid, parsed, mailbox: self.emails[uid]),
            (gmail_imap_watcher, "classify_with_openai", lambda email: self.answer),
            (gmail_imap_watcher, "collect_all_messages", lambda max_results: self.emails),
            (
                gmail_imap_watcher,
                "classify_batch_with_gemini",
                lambda emails: [self.answer for _ in emails],
            ),
            (gmail_imap_watcher.telegram_bot, "send_message", self.sent.append),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check_once(self, dry_run: bool = False) -> str:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            gmail_imap_watcher.check_once(max_results=10, dry_run=dry_run)
        return output.getvalue()

    def test_check_once_saves_processed_mail(self):
        self.check_once()
        self.assertEqual(self.row_count(), 1)
        self.assertEqual(len(self.sent), 1)

    def test_dry_run_saves_nothing(self):
        self.check_once(dry_run=True)
        self.assertFalse(self.db_file.exists())
        self.assertEqual(self.sent, [])

    def test_deferred_mail_is_not_saved(self):
        self.answer = make_classification("local_fallback", refers_to_user_application="unclear")
        self.check_once()
        self.assertFalse(self.db_file.exists())

    def test_alerts_still_work_when_the_database_fails(self):
        self.db_file.write_text("det har ar ingen databas" * 100)
        output = self.check_once()
        self.assertIn("Varning: kunde inte spara i jobbhistoriken", output)
        self.assertEqual(len(self.sent), 1)

    def test_backfill_saves_everything_and_sends_nothing(self):
        self.emails = [make_email(str(number)) for number in range(25)]
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(
            gmail_imap_watcher.telegram_bot, "load_env"
        ), mock.patch.object(sys, "argv", ["gmail_imap_watcher.py", "backfill", "--max", "100"]):
            gmail_imap_watcher.main()
        self.assertEqual(self.row_count(), 25)
        self.assertEqual(self.sent, [])
        self.assertIn("Klassade mail: 25", output.getvalue())


if __name__ == "__main__":
    unittest.main()
