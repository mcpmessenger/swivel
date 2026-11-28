"""Unit tests for Google OAuth 2.0 Sign-In, Gmail API Fetcher, and Token Storage."""
import os
import json
import shutil
import base64
import tempfile
import unittest
import urllib.parse
from unittest.mock import patch, MagicMock

from src.google_oauth import (
    build_authorize_url,
    generate_pkce_pair,
    exchange_code,
    fetch_access_token,
    gmail_profile,
    GMAIL_READONLY_SCOPE,
)
from src.intake.gmail_fetch import GmailAPIFetcher
from src.config import config_dir, config_path, save_config, load_config, redacted
from src.intake.email_intake import run_business_intake


class TestGoogleOAuth(unittest.TestCase):
    """Test suite for OAuth machinery, PKCE, Gmail REST fetcher, and config integration."""

    def setUp(self):
        self.temp_home = tempfile.mkdtemp(prefix="swivel_oauth_home_")
        self.temp_spool = tempfile.mkdtemp(prefix="swivel_oauth_spool_")
        self.orig_env = os.environ.copy()
        os.environ["SWIVEL_HOME"] = self.temp_home
        os.environ.pop("SWIVEL_OAUTH_CLIENT_ID", None)
        os.environ.pop("SWIVEL_OAUTH_CLIENT_SECRET", None)
        os.environ.pop("SWIVEL_OAUTH_REFRESH_TOKEN", None)
        os.environ.pop("GEMINI_API_KEY", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)
        shutil.rmtree(self.temp_home, ignore_errors=True)
        shutil.rmtree(self.temp_spool, ignore_errors=True)

    def test_pkce_pair_generation(self):
        """Proves PKCE pair generation produces valid verifier and URL-safe sha256 challenge."""
        verifier, challenge = generate_pkce_pair()
        self.assertGreater(len(verifier), 43)
        self.assertNotIn("=", challenge)
        self.assertNotIn("+", challenge)
        self.assertNotIn("/", challenge)

    def test_build_authorize_url_minimal_readonly_scope(self):
        """Proves authorization URL strictly requests read-only scope, offline access, PKCE, and login hint."""
        client_id = "test-client-id-123.apps.googleusercontent.com"
        redirect_uri = "http://127.0.0.1:8765/oauth2callback"
        state = "state-token-xyz"
        challenge = "challenge-string-abc"
        login_hint = "books@mybusiness.com"

        url = build_authorize_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=challenge,
            login_hint=login_hint,
        )

        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)

        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "accounts.google.com")
        self.assertEqual(parsed.path, "/o/oauth2/v2/auth")
        self.assertEqual(params["client_id"], [client_id])
        self.assertEqual(params["redirect_uri"], [redirect_uri])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["access_type"], ["offline"])
        self.assertEqual(params["prompt"], ["consent"])
        self.assertEqual(params["state"], [state])
        self.assertEqual(params["code_challenge"], [challenge])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["login_hint"], [login_hint])

        # Security check: scope must be read-only and nothing else
        self.assertEqual(params["scope"], [GMAIL_READONLY_SCOPE])
        self.assertNotIn("modify", params["scope"][0])
        self.assertNotIn("compose", params["scope"][0])
        self.assertNotIn("send", params["scope"][0])

    def test_exchange_code_with_fake_transport(self):
        """Proves exchange_code issues correct POST body and parses tokens."""
        calls = []

        def fake_transport(method, url, headers, body):
            calls.append({"method": method, "url": url, "headers": headers, "body": body})
            resp = {
                "access_token": "ya29.test_access_token",
                "refresh_token": "1//test_refresh_token",
                "expires_in": 3600,
                "token_type": "Bearer",
            }
            return 200, {"content-type": "application/json"}, json.dumps(resp).encode("utf-8")

        tokens = exchange_code(
            client_id="cid-1",
            client_secret="csec-1",
            code="auth-code-xyz",
            redirect_uri="http://127.0.0.1:1234/oauth2callback",
            code_verifier="verifier-secret",
            transport=fake_transport,
        )

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["method"], "POST")
        parsed_body = urllib.parse.parse_qs(calls[0]["body"].decode("utf-8"))
        self.assertEqual(parsed_body["grant_type"], ["authorization_code"])
        self.assertEqual(parsed_body["code"], ["auth-code-xyz"])
        self.assertEqual(parsed_body["client_id"], ["cid-1"])
        self.assertEqual(parsed_body["client_secret"], ["csec-1"])
        self.assertEqual(parsed_body["code_verifier"], ["verifier-secret"])

        self.assertEqual(tokens["access_token"], "ya29.test_access_token")
        self.assertEqual(tokens["refresh_token"], "1//test_refresh_token")

    def test_exchange_code_error_handling(self):
        """Proves exchange_code raises RuntimeError with error description on failure."""
        def fake_transport(method, url, headers, body):
            err_payload = {"error": "invalid_grant", "error_description": "Code has expired."}
            return 400, {}, json.dumps(err_payload).encode("utf-8")

        with self.assertRaises(RuntimeError) as ctx:
            exchange_code("cid", "csec", "bad_code", "http://uri", "ver", transport=fake_transport)

        self.assertIn("Code has expired", str(ctx.exception))

    def test_fetch_access_token(self):
        """Proves refresh token exchange obtains a new short-lived access token."""
        def fake_transport(method, url, headers, body):
            resp = {"access_token": "ya29.new_token", "expires_in": 3600, "token_type": "Bearer"}
            return 200, {}, json.dumps(resp).encode("utf-8")

        result = fetch_access_token("cid", "csec", "refresh_tok_123", transport=fake_transport)
        self.assertEqual(result["access_token"], "ya29.new_token")

    def test_gmail_profile(self):
        """Proves gmail_profile queries /users/me/profile with Bearer auth and returns dict."""
        calls = []

        def fake_transport(method, url, headers, body):
            calls.append({"method": method, "url": url, "headers": headers})
            resp = {"emailAddress": "books@mountain.com", "messagesTotal": 142}
            return 200, {}, json.dumps(resp).encode("utf-8")

        profile = gmail_profile("ya29.mytoken", transport=fake_transport)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer ya29.mytoken")
        self.assertEqual(profile["emailAddress"], "books@mountain.com")
        self.assertEqual(profile["messagesTotal"], 142)

    def test_gmail_api_fetcher_mirror_and_deduplicate(self):
        """Proves GmailAPIFetcher lists messages, downloads raw RFC822, saves .eml, and dedupes on re-run."""
        # Create 2 sample raw emails
        raw_email_1 = (
            b"From: billing@vendor.com\r\n"
            b"To: books@company.com\r\n"
            b"Subject: Invoice INV-9001\r\n"
            b"Message-ID: <inv9001@vendor.com>\r\n"
            b"Date: Mon, 15 Jan 2026 10:00:00 +0000\r\n\r\n"
            b"Please pay Invoice INV-9001 total $1,250.00\r\n"
        )
        b64_1 = base64.urlsafe_b64encode(raw_email_1).decode("ascii")

        raw_email_2 = (
            b"From: orders@supply.com\r\n"
            b"To: books@company.com\r\n"
            b"Subject: Receipt 4455\r\n"
            b"Date: Tue, 16 Jan 2026 11:00:00 +0000\r\n\r\n"
            b"Receipt 4455 total $85.00\r\n"
        )
        b64_2 = base64.urlsafe_b64encode(raw_email_2).decode("ascii")

        def fake_transport(method, url, headers, body):
            # Refresh token exchange
            if "oauth2.googleapis.com/token" in url:
                return 200, {}, json.dumps({"access_token": "ya29.fake"}).encode("utf-8")
            # Message list
            if "/messages?q=in%3Ainbox" in url or "/messages?q=in:inbox" in url:
                resp = {"messages": [{"id": "msg_id_1"}, {"id": "msg_id_2"}]}
                return 200, {}, json.dumps(resp).encode("utf-8")
            # Message 1 raw
            if "/messages/msg_id_1?format=raw" in url:
                return 200, {}, json.dumps({"id": "msg_id_1", "raw": b64_1}).encode("utf-8")
            # Message 2 raw
            if "/messages/msg_id_2?format=raw" in url:
                return 200, {}, json.dumps({"id": "msg_id_2", "raw": b64_2}).encode("utf-8")
            return 404, {}, b"{}"

        fetcher = GmailAPIFetcher(
            refresh_token="1//refresh_test",
            client_id="cid-test",
            client_secret="csec-test",
            spool_base=self.temp_spool,
            transport=fake_transport,
        )

        # First fetch: mirrors 2 messages
        res1 = fetcher.fetch("Mountain_Roasters")
        self.assertEqual(res1["mirrored_count"], 2)
        self.assertEqual(res1["total_messages"], 2)
        self.assertEqual(len(res1["saved_files"]), 2)

        # Verify saved files exist on disk
        for fp in res1["saved_files"]:
            self.assertTrue(os.path.exists(fp))

        # Check filename with Message-ID
        expected_file1 = os.path.join(self.temp_spool, "Mountain_Roasters", "msg_inv9001_vendor.com.eml")
        self.assertTrue(os.path.exists(expected_file1))

        # Second fetch: re-running skips existing files, mirrored_count is 0
        res2 = fetcher.fetch("Mountain_Roasters")
        self.assertEqual(res2["mirrored_count"], 0)
        self.assertEqual(res2["total_messages"], 2)
        self.assertEqual(len(res2["saved_files"]), 0)

    def test_oauth_token_redaction(self):
        """Proves oauth_refresh_token is automatically masked in redacted() output."""
        cfg = {
            "business_name": "Trailside Coffee",
            "inbox_email": "books@trailside.com",
            "auth_method": "oauth",
            "oauth_refresh_token": "1//super_secret_refresh_token_12345",
        }
        red = redacted(cfg)
        self.assertEqual(red["oauth_refresh_token"], "(saved)")
        self.assertNotIn("super_secret_refresh_token_12345", json.dumps(red))

        empty_red = redacted({})
        self.assertEqual(empty_red["oauth_refresh_token"], "(not set)")

    def test_fetcher_selection_by_auth_method(self):
        """Proves run_business_intake uses GmailAPIFetcher when auth_method is oauth, IMAPFetcher otherwise."""
        # 1. Configured with auth_method = oauth
        save_config({
            "business_name": "OAuth Biz",
            "auth_method": "oauth",
            "oauth_refresh_token": "refresh-123",
            "imap_host": "imap.gmail.com",
        })
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"

        with patch("src.intake.gmail_fetch.GmailAPIFetcher.fetch") as mock_gmail_fetch, \
             patch("src.intake.email_intake.EmailIntake.process_all") as mock_proc:
            mock_gmail_fetch.return_value = {"mirrored_count": 0, "saved_files": []}
            mock_proc.return_value = {"processed_count": 0, "extracted_count": 0, "quarantined_count": 0}

            run_business_intake()
            mock_gmail_fetch.assert_called_once_with("OAuth_Biz")

        # 2. Configured with auth_method = app_password
        save_config({
            "business_name": "IMAP Biz",
            "auth_method": "app_password",
            "imap_host": "imap.test.com",
            "imap_user": "user@test.com",
            "imap_password": "pw",
        })
        with patch("src.intake.imap_fetch.IMAPFetcher.fetch") as mock_imap_fetch, \
             patch("src.intake.email_intake.EmailIntake.process_all") as mock_proc:
            mock_imap_fetch.return_value = {"mirrored_count": 0, "saved_files": []}
            mock_proc.return_value = {"processed_count": 0, "extracted_count": 0, "quarantined_count": 0}

            run_business_intake()
            mock_imap_fetch.assert_called_once_with("IMAP_Biz")

    def test_profile_email_mismatch_handling(self):
        """Proves setup wizard rejects sign-in when Google profile email does not match books inbox."""
        from src.first_run import run_wizard

        # Enable oauth
        os.environ["SWIVEL_OAUTH_CLIENT_ID"] = "mock-cid"
        os.environ["SWIVEL_OAUTH_CLIENT_SECRET"] = "mock-csec"

        # Wizard inputs:
        # 1. Business name: "Alpine Co"
        # 2. Inbox email: "books@alpine.com"
        # 3. IMAP host: (default)
        # 4. Auth method: "1" (Google)
        # First sign-in returns "wrong@other.com"
        # Prompt retry: "y"
        # Second sign-in returns "books@alpine.com"
        # 5. Gemini key: (blank)
        # 6. Approved senders: owner email "owner@alpine.com", vendor "", then blank
        inputs = [
            "Alpine Co",
            "books@alpine.com",
            "",
            "1",
            "y",
            "",
            "owner@alpine.com",
            "",
        ]

        call_count = [0]
        def mock_signin(inbox_email=None):
            call_count[0] += 1
            return {"access_token": f"ya29.token_{call_count[0]}", "refresh_token": f"refresh_{call_count[0]}"}

        def mock_profile(access_token):
            if access_token == "ya29.token_1":
                return {"emailAddress": "wrong@other.com", "messagesTotal": 5}
            return {"emailAddress": "books@alpine.com", "messagesTotal": 10}

        with patch("src.first_run.prompt_input", side_effect=inputs), \
             patch("src.first_run.prompt_secret", return_value=""), \
             patch("src.first_run.run_signin", side_effect=mock_signin), \
             patch("src.first_run.gmail_profile", side_effect=mock_profile), \
             patch("src.first_run.validate_gemini") as mock_val_gemini:
            run_wizard()

        saved = load_config()
        self.assertEqual(saved["auth_method"], "oauth")
        self.assertEqual(saved["inbox_email"], "books@alpine.com")
        self.assertEqual(saved["oauth_refresh_token"], "refresh_2")
        self.assertEqual(call_count[0], 2)

    def test_unconfigured_oauth_falls_back_to_app_password(self):
        """Proves wizard prints fallback message and uses app password when client credentials are missing."""
        from src.first_run import run_wizard

        # Ensure no client credentials
        os.environ.pop("SWIVEL_OAUTH_CLIENT_ID", None)
        os.environ.pop("SWIVEL_OAUTH_CLIENT_SECRET", None)

        inputs = [
            "Test Biz",
            "inbox@test.com",
            "imap.test.com",
            # Step 4 will ask for app password directly because OAuth is unconfigured
            "",  # Step 5 gemini
            "owner@test.com",  # Step 6 approved senders
            "",
        ]

        secret_inputs = ["dummy_app_password", ""]

        with patch("src.first_run.prompt_input", side_effect=inputs), \
             patch("src.first_run.prompt_secret", side_effect=secret_inputs), \
             patch("src.first_run.validate_imap", return_value=15), \
             patch("src.first_run.validate_gemini"):
            run_wizard()

        saved = load_config()
        self.assertEqual(saved["auth_method"], "app_password")
        self.assertEqual(saved["imap_password"], "dummy_app_password")
        self.assertEqual(saved["inbox_email"], "inbox@test.com")


if __name__ == "__main__":
    unittest.main()
