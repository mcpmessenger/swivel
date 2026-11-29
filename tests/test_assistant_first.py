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
from src.assistant.onboarding import (
    get_current_onboarding_step,
    get_step_prompt,
    handle_onboarding_message,
    handle_onboarding_oauth,
    reset_oauth_attempts,
    STEP_BUSINESS_NAME,
    STEP_INBOX_EMAIL,
    STEP_AUTH,
    STEP_OWNER_EMAIL,
    STEP_VENDOR_DOMAINS,
    STEP_COMPLETE,
)
from src.config import save_config, load_config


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

    def test_onboarding_step_transitions(self):
        """Proves onboarding transitions sequentially through all steps and saves each answer immediately."""
        reset_oauth_attempts()

        # Step 1: Initial state is business_name
        self.assertEqual(get_current_onboarding_step(), STEP_BUSINESS_NAME)
        res1 = handle_onboarding_message("Summit Outdoor Gear")
        self.assertEqual(res1["step"], STEP_INBOX_EMAIL)
        cfg1 = load_config()
        self.assertEqual(cfg1["business_name"], "Summit Outdoor Gear")
        self.assertNotIn("inbox_email", cfg1)

        # Step 2: Inbox email
        res2 = handle_onboarding_message("books@summitgear.com")
        self.assertEqual(res2["step"], STEP_AUTH)
        cfg2 = load_config()
        self.assertEqual(cfg2["inbox_email"], "books@summitgear.com")

        # Step 3: Auth via app password fallback
        res3 = handle_onboarding_message("abcd-efgh-ijkl-mnop")
        self.assertEqual(res3["step"], STEP_OWNER_EMAIL)
        cfg3 = load_config()
        self.assertEqual(cfg3["auth_method"], "app_password")
        self.assertEqual(cfg3["imap_password"], "abcd-efgh-ijkl-mnop")

        # Step 4: Owner email
        res4 = handle_onboarding_message("owner@summitgear.com")
        self.assertEqual(res4["step"], STEP_VENDOR_DOMAINS)
        cfg4 = load_config()
        self.assertEqual(cfg4["owner_email"], "owner@summitgear.com")

        # Step 5: Vendor domains
        res5 = handle_onboarding_message("acme-tents.com, mountain-supply.org")
        self.assertEqual(res5["step"], STEP_COMPLETE)
        self.assertIn("Onboarding complete", res5["reply"])
        cfg5 = load_config()
        self.assertTrue(cfg5["onboarding_complete"])
        self.assertIn("summitgear.com", cfg5["allowed_domains"])
        self.assertIn("acme-tents.com", cfg5["allowed_domains"])
        self.assertIn("mountain-supply.org", cfg5["allowed_domains"])

        # Status check
        status = get_status(books=MagicMock(ledger={}, intake_records={}))
        self.assertTrue(status["configured"])

    def test_onboarding_resume_after_refresh(self):
        """Proves refreshing the page mid-onboarding resumes at the exact step where user left off."""
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"

        # 1. User inputs business name
        handle_onboarding_message("Blue Ridge Roasters")
        cfg = load_config()
        self.assertEqual(cfg["business_name"], "Blue Ridge Roasters")

        # Refresh page: greeting should ask question 2
        status = get_status(books=MagicMock(ledger={}, intake_records={}))
        self.assertFalse(status["configured"])
        greeting = compute_greeting(status)
        self.assertIn("Blue Ridge Roasters", greeting)
        self.assertIn("books inbox email address", greeting)

        # 2. User inputs inbox email
        handle_onboarding_message("books@blueridgeroasters.com")
        # Refresh page: greeting should ask question 3 (auth)
        greeting2 = compute_greeting(status)
        self.assertIn("books@blueridgeroasters.com", greeting2)
        self.assertIn("Sign in with Google", greeting2)

    def test_onboarding_wrong_account_guard_with_fake_transport(self):
        """Proves OAuth wrong-account guard enforces email match, allows 1 retry, and stops with plain explanation."""
        save_config({
            "business_name": "Peak Valley Co",
            "inbox_email": "books@peakvalley.com",
        })
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"
        reset_oauth_attempts("books@peakvalley.com")

        # Fake transport returning mismatch account
        def fake_mismatch_transport(method, url, headers, body):
            if "gmail.googleapis.com" in url:
                return 200, {}, json.dumps({"emailAddress": "wrong_personal@gmail.com"}).encode("utf-8")
            return 404, {}, b"{}"

        fake_signin = lambda **kwargs: {"access_token": "ya29.wrong", "refresh_token": "1//wrong"}

        # Attempt 1: Mismatch detected, 1 retry allowed
        res1 = handle_onboarding_oauth(transport=fake_mismatch_transport, open_browser=False, signin_fn=fake_signin)
        self.assertFalse(res1["success"])
        self.assertTrue(res1["retry_allowed"])
        self.assertIn("wrong_personal@gmail.com", res1["error"])
        self.assertIn("books@peakvalley.com", res1["error"])
        self.assertIn("again", res1["error"].lower())

        # Attempt 2: Mismatch again, retry limit reached, stopped
        res2 = handle_onboarding_oauth(transport=fake_mismatch_transport, open_browser=False, signin_fn=fake_signin)
        self.assertFalse(res2["success"])
        self.assertFalse(res2["retry_allowed"])
        self.assertIn("stopped", res2["error"].lower())

    def test_onboarding_oauth_success_with_fake_transport(self):
        """Proves OAuth matching account saves tokens and advances to owner email step."""
        save_config({
            "business_name": "Peak Valley Co",
            "inbox_email": "books@peakvalley.com",
        })
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"
        reset_oauth_attempts("books@peakvalley.com")

        def fake_success_transport(method, url, headers, body):
            if "gmail.googleapis.com" in url:
                return 200, {}, json.dumps({"emailAddress": "books@peakvalley.com"}).encode("utf-8")
            return 404, {}, b"{}"

        fake_signin = lambda **kwargs: {"access_token": "ya29.good", "refresh_token": "1//good_refresh"}

        res = handle_onboarding_oauth(transport=fake_success_transport, open_browser=False, signin_fn=fake_signin)
        self.assertTrue(res["success"])
        self.assertEqual(res["step"], STEP_OWNER_EMAIL)
        cfg = load_config()
        self.assertEqual(cfg["auth_method"], "oauth")
        self.assertEqual(cfg["oauth_refresh_token"], "1//good_refresh")

    def test_server_onboarding_http_routes(self):
        """Proves server runs onboarding via POST /api/chat and POST /api/onboarding/oauth."""
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"

        def fake_transport(method, url, headers, body):
            if "gmail.googleapis.com" in url:
                return 200, {}, json.dumps({"emailAddress": "inbox@servertest.com"}).encode("utf-8")
            return 404, {}, b"{}"

        fake_signin = lambda **kwargs: {"access_token": "ya29.ok", "refresh_token": "1//token_xyz"}

        mock_books = MagicMock(ledger={}, intake_records={}, reconciliation={}, dispute_notes={})
        server = AssistantServer(
            host="127.0.0.1",
            port=8023,
            books=mock_books,
            oauth_transport=fake_transport,
            open_browser=False,
            oauth_signin_fn=fake_signin,
        )
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        try:
            # Step 1: Submit business name via /api/chat
            payload1 = json.dumps({"message": "Server Test Inc"}).encode("utf-8")
            req1 = urllib.request.Request("http://127.0.0.1:8023/api/chat", data=payload1, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req1, timeout=5) as resp:
                data1 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data1["step"], STEP_INBOX_EMAIL)

            # Step 2: Submit inbox email via /api/chat
            payload2 = json.dumps({"message": "inbox@servertest.com"}).encode("utf-8")
            req2 = urllib.request.Request("http://127.0.0.1:8023/api/chat", data=payload2, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req2, timeout=5) as resp:
                data2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data2["step"], STEP_AUTH)

            # Step 3: Trigger OAuth via /api/onboarding/oauth
            req3 = urllib.request.Request("http://127.0.0.1:8023/api/onboarding/oauth", data=b"{}", headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req3, timeout=5) as resp:
                data3 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data3["success"])
                self.assertEqual(data3["step"], STEP_OWNER_EMAIL)

        finally:
            server.shutdown()
            server.server_close()

    def test_unconfigured_with_books_data_does_not_intercept_chat(self):
        """Proves onboarding does NOT intercept chat or greeting when unconfigured IF books data exists."""
        books = Books(ledger_path="fixtures/ledger.csv")
        stat = get_status(books=books)
        self.assertFalse(stat["configured"])
        self.assertTrue(stat["books_data_present"])

        # Greeting should be the books assistant greeting, not onboarding step 1
        greeting = compute_greeting(stat)
        self.assertIn("Swivel Books Assistant", greeting)
        self.assertNotIn("Welcome to Swivel", greeting)

        server = AssistantServer(host="127.0.0.1", port=8024, books=books)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        try:
            req = urllib.request.Request(
                "http://127.0.0.1:8024/api/chat",
                data=json.dumps({"message": "What is our total spend?"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                # Answers from books normally, not intercepted by onboarding
                self.assertTrue(data["reply"].startswith("$119,660.50"))
                self.assertNotIn("step", data)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
