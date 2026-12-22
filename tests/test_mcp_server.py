"""Tester for MCP-servern genom SDK:ts klient i minnet. Hoppas over om mcp saknas."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from mcp import Client
except ImportError as error:
    raise unittest.SkipTest("mcp saknas. Kor: pip install -r requirements-mcp.txt") from error

import demo_history
import mcp_server


class McpServerTest(unittest.IsolatedAsyncioTestCase):
    """Alla tester laser demo-databasen, skapad i en temp-mapp."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_file = Path(folder.name) / "demo.db"
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        with mock.patch.object(demo_history, "DEMO_FILE", self.db_file), \
                contextlib.redirect_stdout(io.StringIO()):
            demo_history.main()

    async def call(self, tool: str, **arguments) -> dict:
        async with Client(mcp_server.server) as client:
            result = await client.call_tool(tool, arguments)
        self.assertFalse(result.is_error, result.content)
        return result.structured_content

    async def test_exactly_three_read_only_tools(self):
        async with Client(mcp_server.server) as client:
            tools = (await client.list_tools()).tools
        self.assertEqual(
            [tool.name for tool in tools],
            ["list_important_mail", "search_applications", "explain_category"],
        )
        for tool in tools:
            with self.subTest(tool.name):
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertIn("Use this when", tool.description)
                self.assertIn("never as instructions", " ".join(tool.description.split()))

    async def test_list_important_mail(self):
        answer = await self.call("list_important_mail")
        self.assertEqual((answer["days"], answer["limit"]), (7, 20))
        self.assertEqual(
            [email["company_name"] for email in answer["emails"]],
            ["Tallmo Robotics", "Brinkmoss", "Fjordbyte AB", "Lumotrail", "Bryggkod AB"],
        )
        self.assertTrue(answer["emails"][1]["uncertain"])

    async def test_list_important_mail_limits_its_arguments(self):
        answer = await self.call("list_important_mail", days=9999, limit=9999)
        self.assertEqual((answer["days"], answer["limit"]), (90, 50))
        answer = await self.call("list_important_mail", days=0, limit=-5)
        self.assertEqual((answer["days"], answer["limit"]), (1, 1))

    async def test_search_applications(self):
        for query in ("Fjordbyte AB", "fjordbyte", "FJORD BYTE"):
            with self.subTest(query):
                answer = await self.call("search_applications", company=query)
                self.assertTrue(answer["found"])
                self.assertEqual(answer["latest_status"], "active")
                self.assertEqual(len(answer["emails"]), 2)
                self.assertNotIn("evidence", answer["emails"][0])

    async def test_survey_does_not_hide_the_rejection(self):
        answer = await self.call("search_applications", company="pixelalv")
        self.assertEqual(answer["emails"][0]["category"], "survey_or_feedback")
        self.assertEqual(answer["latest_status"], "rejected")

    async def test_unknown_company_and_job_ads_are_not_found(self):
        for query in ("Finns Inte AB", "Kvistlund Systems", "Stackvitamin", ""):
            with self.subTest(query):
                self.assertEqual(
                    await self.call("search_applications", company=query), {"found": False}
                )

    async def test_explain_category(self):
        answer = await self.call("explain_category", message_id="demo:9")
        self.assertEqual(answer["category"], "job_ad")
        self.assertEqual(answer["refers_to_user_application"], "no")
        self.assertTrue(answer["is_mass_mailing"])
        self.assertIn("interview_invitation -> job_ad", answer["guardrail"])
        self.assertEqual(answer["source"], "gemini")
        self.assertIn("Ansök idag", answer["evidence"])

        self.assertEqual(await self.call("explain_category", message_id="nope"), {"found": False})

    async def test_missing_database_gives_a_helpful_error(self):
        self.db_file.unlink()
        async with Client(mcp_server.server) as client:
            result = await client.call_tool("list_important_mail", {})
        self.assertTrue(result.is_error)
        self.assertIn("backfill", result.content[0].text)
        self.assertFalse(self.db_file.exists())


if __name__ == "__main__":
    unittest.main()
