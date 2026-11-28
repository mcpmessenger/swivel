"""Tests for Swivel Assistant-First: status tool, cold-start greetings, check-inbox, and prompt rewrite."""
import os
import json
import shutil
import tempfile
import unittest
import threading
import urllib.request
import urllib.error
from unittest.mock import patch, MagicMock

from src.assistant.status import get_status, compute_greeting
from src.assistant.chat import OwnerChat, SYSTEM_PROMPT, GEMINI_FUNCTION_DECLARATIONS
from src.assistant.server import AssistantServer
from src.assistant.books import Books
from src.config import save_config


class TestAssistantFirst(unittest.TestCase):
    """Test suite for assistant-first status tool, greetings, check_inbox, and system prompt rewrite."""

    def setUp(self):
        self.temp_home = tempfile.mkdtemp(prefix="swivel_ast_home_")
        self.temp_work = tempfile.mkdtemp(prefix="swivel_ast_work_")
        self.orig_env = os.environ.copy()
        os.environ["SWIVEL_HOME"] = self.temp_home
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("SWIVEL_MODEL", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)
        shutil.rmtree(self.temp_home, ignore_errors=True)
        shutil.rmtree(self.temp_work, ignore_errors=True)

    def test_get_status_shape_in_three_states(self):
        """Proves get_status() returns expected shape across unconfigured, configured-no-data, and data states."""
        # 1. State: Unconfigured
        empty_books = MagicMock()
        empty_books.ledger = {}
        empty_books.intake_records = {}

        status_unconfigured = get_status(books=empty_books)
        self.assertFalse(status_unconfigured["configured"])
        self.assertIsNone(status_unconfigured["business_name"])
        self.assertIsNone(status_unconfigured["inbox_email"])
        self.assertIsNone(status_unconfigured["auth_method"])
        self.assertFalse(status_unconfigured["gemini_key_present"])
        self.assertFalse(status_unconfigured["books_data_present"])
        self.assertEqual(status_unconfigured["invoice_count"], 0)
        self.assertEqual(status_unconfigured["spool_counts"]["extracted"], 0)
        self.assertEqual(status_unconfigured["spool_counts"]["quarantined"], 0)

        # Ensure no credential keys exist
        for key in status_unconfigured.keys():
            self.assertNotIn("password", key.lower())
            self.assertNotIn("token", key.lower())
            self.assertNotIn("secret", key.lower())

        # 2. State: Configured, no data
        save_config({
            "business_name": "Alpine Trail Outfitters",
            "inbox_email": "books@alpinetrail.com",
            "auth_method": "oauth",
            "oauth_refresh_token": "secret_refresh_token_xyz999",
            "imap_password": "super_secret_password_abc",
        })

        status_no_data = get_status(books=empty_books)
        self.assertTrue(status_no_data["configured"])
        self.assertEqual(status_no_data["business_name"], "Alpine Trail Outfitters")
        self.assertEqual(status_no_data["inbox_email"], "books@alpinetrail.com")
        self.assertEqual(status_no_data["auth_method"], "oauth")
        self.assertFalse(status_no_data["gemini_key_present"])
        self.assertFalse(status_no_data["books_data_present"])
        self.assertEqual(status_no_data["invoice_count"], 0)
        self.assertEqual(status_no_data["spool_counts"]["extracted"], 0)
        self.assertEqual(status_no_data["spool_counts"]["quarantined"], 0)

        # Security check: secrets must NEVER be present anywhere in the status dictionary
        status_json = json.dumps(status_no_data)
        self.assertNotIn("secret_refresh_token_xyz999", status_json)
        self.assertNotIn("super_secret_password_abc", status_json)

        # 3. State: Configured with spool and intake data
        biz_intake_dir = os.path.join("intake", "Alpine_Trail_Outfitters")
        biz_spool_dir = os.path.join("intake_spool", "Alpine_Trail_Outfitters")
        os.makedirs(biz_intake_dir, exist_ok=True)
        os.makedirs(biz_spool_dir, exist_ok=True)

        try:
            # Create intake outputs
            with open(os.path.join(biz_intake_dir, "invoices.json"), "w", encoding="utf-8") as f:
                json.dump([{"invoice_id": "INV-101"}, {"invoice_id": "INV-102"}], f)
            with open(os.path.join(biz_intake_dir, "quarantine.json"), "w", encoding="utf-8") as f:
                json.dump([{"invoice_id": "INV-BAD"}], f)

            # Create spool .eml files
            with open(os.path.join(biz_spool_dir, "msg1.eml"), "wb") as f:
                f.write(b"From: test@test.com\r\n\r\nHello")
            with open(os.path.join(biz_spool_dir, "msg2.eml"), "wb") as f:
                f.write(b"From: test@test.com\r\n\r\nWorld")

            books_with_data = MagicMock()
            books_with_data.ledger = {"BR-1001": {"invoice_id": "BR-1001"}}
            books_with_data.intake_records = {"INV-101": {}, "INV-102": {}}

            status_with_data = get_status(books=books_with_data)
            self.assertTrue(status_with_data["configured"])
            self.assertTrue(status_with_data["books_data_present"])
            self.assertEqual(status_with_data["invoice_count"], 3)
            self.assertEqual(status_with_data["spool_counts"]["extracted"], 2)
            self.assertEqual(status_with_data["spool_counts"]["quarantined"], 1)
            self.assertEqual(status_with_data["spool_counts"]["spooled"], 2)
        finally:
            shutil.rmtree(biz_intake_dir, ignore_errors=True)
            shutil.rmtree(biz_spool_dir, ignore_errors=True)

    def test_greeting_selection_per_state(self):
        """Proves compute_greeting() returns accurate instant text for all three states."""
        # State 1: Unconfigured
        g1 = compute_greeting({"configured": False})
        self.assertIn("Welcome to Swivel", g1)
        self.assertIn("swivel setup", g1)

        # State 2: Configured, no data
        g2 = compute_greeting({
            "configured": True,
            "books_data_present": False,
            "inbox_email": "bills@peakcoffee.com",
        })
        self.assertIn("bills@peakcoffee.com", g2)
        self.assertIn("Forward", g2)
        self.assertIn("check my inbox", g2)
        self.assertIn("swivel receipt", g2)

        # State 3: Configured with data
        g3 = compute_greeting({
            "configured": True,
            "books_data_present": True,
        })
        self.assertIn("Swivel Books Assistant", g3)
        self.assertIn("total spend", g3.lower())
        self.assertIn("PU-3018", g3)
        self.assertIn("what do we still owe", g3.lower())

    def test_check_inbox_not_configured_result(self):
        """Proves check_inbox returns not-configured error and dispatcher guides to swivel setup."""
        chat = OwnerChat(api_key=None)

        # 1. Tool execution directly
        tool_res = chat.execute_tool("check_inbox", {})
        self.assertFalse(tool_res.get("configured"))
        self.assertIn("swivel setup", tool_res.get("error", "").lower())

        # 2. Intent dispatcher via chat.ask
        ask_res = chat.ask("check my inbox")
        self.assertIn("swivel setup", ask_res["reply"].lower())
        self.assertEqual(len(ask_res["tools_called"]), 1)
        self.assertEqual(ask_res["tools_called"][0]["tool"], "check_inbox")

    def test_system_prompt_dead_end_sentence_removed(self):
        """Proves SYSTEM_PROMPT replaced the dead-end sentence with actionable next steps and status routing."""
        # Strict assertion from directive
        self.assertNotIn(
            "The data does not contain this information.",
            SYSTEM_PROMPT,
            "The old dead-end sentence must be completely removed from SYSTEM_PROMPT",
        )

        # New rules must be present
        self.assertIn("get_status()", SYSTEM_PROMPT)
        self.assertIn("When data is missing", SYSTEM_PROMPT)
        self.assertIn("tool error", SYSTEM_PROMPT)

        # Declarations must include get_status and check_inbox
        names = [d["name"] for d in GEMINI_FUNCTION_DECLARATIONS]
        self.assertIn("get_status", names)
        self.assertIn("check_inbox", names)

    def test_deterministic_dispatcher_status_queries(self):
        """Proves deterministic intent dispatcher answers status questions in plain English."""
        chat = OwnerChat(api_key=None)

        # Unconfigured
        res_unconf = chat.ask("Am I set up?")
        self.assertIn("swivel setup", res_unconf["reply"].lower())
        self.assertEqual(res_unconf["tools_called"][0]["tool"], "get_status")

        res_need = chat.ask("What do you need?")
        self.assertIn("swivel setup", res_need["reply"].lower())

        # Configured, no data
        save_config({
            "business_name": "Trailside Bakery",
            "inbox_email": "inbox@trailside.com",
            "auth_method": "app_password",
        })

        mock_empty_books = MagicMock()
        mock_empty_books.ledger = {}
        mock_empty_books.intake_records = {}
        chat_configured = OwnerChat(books=mock_empty_books, api_key=None)

        res_conf = chat_configured.ask("What's my status?")
        self.assertIn("Trailside Bakery", res_conf["reply"])
        self.assertIn("inbox@trailside.com", res_conf["reply"])
        self.assertIn("check my inbox", res_conf["reply"])

    def test_cli_server_unconfigured_robustness(self):
        """Proves swivel assistant starts and serves on 127.0.0.1 with NO config and NO GEMINI_API_KEY without crashing."""
        mock_books = MagicMock()
        mock_books.ledger = {}
        mock_books.reconciliation = {}
        mock_books.intake_records = {}
        mock_books.dispute_notes = {}
        mock_books.statement.return_value = {
            "period": "October",
            "expenses_by_vendor": {},
            "total_expenses": 0.0,
            "income_rows": [],
            "income_note": "No income records in this data set.",
            "has_income": False,
            "printable_text": "SWIVEL STATEMENT\nTotal Expenses: $0.00",
        }

        server = AssistantServer(host="127.0.0.1", port=8022, books=mock_books)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        try:
            # 1. GET / - Serves HTML with unconfigured greeting
            req = urllib.request.Request("http://127.0.0.1:8022/")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("Swivel Books Assistant", html)
                self.assertIn("swivel setup", html)
                self.assertIn("Welcome to Swivel", html)

            # 2. GET /api/status - Returns valid JSON status
            req_status = urllib.request.Request("http://127.0.0.1:8022/api/status")
            with urllib.request.urlopen(req_status, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                stat_data = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(stat_data["configured"])

            # 3. POST /api/chat with status question
            chat_payload = json.dumps({"message": "Am I set up?"}).encode("utf-8")
            req_chat = urllib.request.Request(
                "http://127.0.0.1:8022/api/chat",
                data=chat_payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_chat, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                chat_res = json.loads(resp.read().decode("utf-8"))
                self.assertIn("swivel setup", chat_res["reply"].lower())

            # 4. POST /api/chat with check inbox question
            inbox_payload = json.dumps({"message": "Check my inbox"}).encode("utf-8")
            req_inbox = urllib.request.Request(
                "http://127.0.0.1:8022/api/chat",
                data=inbox_payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_inbox, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                inbox_res = json.loads(resp.read().decode("utf-8"))
                self.assertIn("swivel setup", inbox_res["reply"].lower())

        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
