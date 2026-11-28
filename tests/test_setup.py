"""Tests for Swivel First-Run Setup: configuration persistence, secret redaction, and validation."""
import os
import json
import shutil
import tempfile
import unittest
import imaplib
from unittest.mock import patch, MagicMock

from src.config import config_dir, config_path, load_config, save_config, redacted
from src.first_run import validate_imap, sanitize_secret, normalize_domains
from src.intake.imap_fetch import IMAPFetcher
from src.intake.email_intake import run_business_intake, resolve_allowed_domains, DEFAULT_ALLOWED_DOMAINS

class TestFirstRunSetup(unittest.TestCase):
    """Test suite covering Swivel config persistence, secret redaction, precedence, and IMAP validation."""

    def setUp(self):
        self.temp_home = tempfile.mkdtemp(prefix="swivel_test_home_")
        self.orig_env = os.environ.copy()
        os.environ["SWIVEL_HOME"] = self.temp_home
        # Clean any IMAP env vars
        os.environ.pop("SWIVEL_IMAP_HOST", None)
        os.environ.pop("SWIVEL_IMAP_USER", None)
        os.environ.pop("SWIVEL_IMAP_PASSWORD", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)
        shutil.rmtree(self.temp_home, ignore_errors=True)

    def test_config_save_load_roundtrip(self):
        """Proves configuration saves to JSON and loads cleanly in a custom SWIVEL_HOME."""
        self.assertEqual(load_config(), {})

        data = {
            "business_name": "Summit Trail Outfitters",
            "inbox_email": "books@summit.com",
            "imap_host": "imap.summit.com",
            "imap_user": "books@summit.com",
            "imap_password": "supersecretpassword123",
            "gemini_api_key": "AIzaSyTestSecretKey456",
        }
        saved_file = save_config(data)
        self.assertTrue(os.path.exists(saved_file))
        self.assertEqual(saved_file, config_path())

        loaded = load_config()
        self.assertEqual(loaded, data)

    def test_redaction_secrets_never_leak(self):
        """Proves redacted() never contains plain passwords or API keys and outputs (saved)/(not set)."""
        secret_pw = "very_sensitive_password_xyz999"
        secret_key = "AIzaSy_secret_gemini_key_abc000"

        cfg = {
            "business_name": "Peak Accounting",
            "inbox_email": "inbox@peak.com",
            "imap_host": "imap.peak.com",
            "imap_password": secret_pw,
            "gemini_api_key": secret_key,
            "custom_token": "secret_oauth_token",
        }

        red = redacted(cfg)
        red_str = json.dumps(red)

        # Assert raw secrets never appear anywhere in redacted string
        self.assertNotIn(secret_pw, red_str)
        self.assertNotIn(secret_key, red_str)
        self.assertNotIn("secret_oauth_token", red_str)

        # Assert masked values
        self.assertEqual(red["imap_password"], "(saved)")
        self.assertEqual(red["gemini_api_key"], "(saved)")
        self.assertEqual(red["custom_token"], "(saved)")
        self.assertEqual(red["business_name"], "Peak Accounting")

        # Assert empty dictionary produces (not set) for standard keys
        empty_red = redacted({})
        self.assertEqual(empty_red["imap_password"], "(not set)")
        self.assertEqual(empty_red["gemini_api_key"], "(not set)")

    def test_env_over_config_precedence(self):
        """Proves environment variables take strict precedence over config.json values for IMAP settings."""
        # 1. Save config with baseline values
        save_config({
            "imap_host": "config.host.com",
            "imap_user": "config_user@test.com",
            "imap_password": "config_password_123",
        })

        # 2. When env vars are set, env takes precedence
        os.environ["SWIVEL_IMAP_HOST"] = "env.host.com"
        os.environ["SWIVEL_IMAP_USER"] = "env_user@test.com"
        os.environ["SWIVEL_IMAP_PASSWORD"] = "env_password_456"

        fetcher_env = IMAPFetcher()
        self.assertEqual(fetcher_env.host, "env.host.com")
        self.assertEqual(fetcher_env.user, "env_user@test.com")
        self.assertEqual(fetcher_env.password, "env_password_456")

        # 3. When env vars are unset, falls back to config
        os.environ.pop("SWIVEL_IMAP_HOST", None)
        os.environ.pop("SWIVEL_IMAP_USER", None)
        os.environ.pop("SWIVEL_IMAP_PASSWORD", None)

        fetcher_cfg = IMAPFetcher()
        self.assertEqual(fetcher_cfg.host, "config.host.com")
        self.assertEqual(fetcher_cfg.user, "config_user@test.com")
        self.assertEqual(fetcher_cfg.password, "config_password_123")

    def test_imap_validation_monkeypatch_success_and_failure(self):
        """Proves IMAP validation handles success count and login failure without network or credential leaks."""
        # Success fake
        class FakeIMAPSuccess:
            def __init__(self, host, port):
                self.host = host
                self.port = port
            def login(self, user, password):
                return "OK", [b"Success"]
            def select(self, mailbox, readonly=False):
                return "OK", [b"38"]
            def logout(self):
                return "BYE", []

        count = validate_imap("test.imap.com", "user@test.com", "secret_pw", imap_class=FakeIMAPSuccess)
        self.assertEqual(count, 38)

        # Failure fake with sensitive password reflected in mock error
        leak_password = "my_sensitive_password_777"
        class FakeIMAPFailure:
            def __init__(self, host, port):
                pass
            def login(self, user, password):
                raise imaplib.IMAP4.error(f"AUTHENTICATIONFAILED Invalid credentials for {password}")

        with self.assertRaises(RuntimeError) as ctx:
            validate_imap("test.imap.com", "user@test.com", leak_password, imap_class=FakeIMAPFailure)

        err_msg = str(ctx.exception)
        self.assertIn("IMAP login failed", err_msg)
        self.assertNotIn(leak_password, err_msg)
        self.assertIn("[REDACTED]", err_msg)

    def test_no_config_no_env_live_intake_fails_as_today(self):
        """Proves that with no config and no env vars, live intake fails exactly as before."""
        # Ensure no config file and no env
        self.assertEqual(load_config(), {})
        os.environ.pop("SWIVEL_IMAP_HOST", None)
        os.environ.pop("SWIVEL_IMAP_USER", None)
        os.environ.pop("SWIVEL_IMAP_PASSWORD", None)

        with self.assertRaises(ValueError) as ctx:
            fetcher = IMAPFetcher()
        self.assertIn("Missing required IMAP credential", str(ctx.exception))
        self.assertIn("SWIVEL_IMAP_HOST", str(ctx.exception))
        self.assertIn("SWIVEL_IMAP_USER", str(ctx.exception))
        self.assertIn("SWIVEL_IMAP_PASSWORD", str(ctx.exception))

    def test_business_name_default_from_config(self):
        """Proves that live intake defaults --business from config.json when omitted."""
        save_config({
            "business_name": "Blue Mountain Roasters",
            "imap_host": "imap.test.com",
            "imap_user": "user@test.com",
            "imap_password": "pw",
        })

        mock_fetcher = MagicMock()
        mock_fetcher.fetch.return_value = {"mirrored_count": 0, "saved_files": []}

        with patch("src.intake.email_intake.EmailIntake.process_all") as mock_process:
            mock_process.return_value = {
                "processed_count": 0,
                "extracted_count": 0,
                "quarantined_count": 0,
                "invoices_file": "intake/Blue_Mountain_Roasters/invoices.json",
                "quarantine_file": "intake/Blue_Mountain_Roasters/quarantine.json",
                "trace_file": "intake/Blue_Mountain_Roasters/trace.jsonl",
            }
            res = run_business_intake(business=None, fetcher=mock_fetcher)
            self.assertEqual(res["business"], "Blue_Mountain_Roasters")
            mock_fetcher.fetch.assert_called_once_with("Blue_Mountain_Roasters")

    def test_allowed_domains_normalization(self):
        """Proves normalize_domains handles email addresses, casing, trailing dots, empties, and dedupes."""
        raw_inputs = [
            "  Owner@MyCompany.COM  ",
            "vendor1.com.",
            "billing@vendor2.com",
            "   ",
            "",
            "VENDOR1.COM",
            "support@sub.vendor3.co.uk.",
            "billing@Vendor2.com",
        ]
        normalized = normalize_domains(raw_inputs)
        expected = [
            "mycompany.com",
            "vendor1.com",
            "vendor2.com",
            "sub.vendor3.co.uk",
        ]
        self.assertEqual(normalized, expected)

    def test_allowed_domains_precedence(self):
        """Proves allowlist precedence: CLI flag > config allowed_domains > DEFAULT_ALLOWED_DOMAINS."""
        # 1. Neither flag nor config: returns default
        self.assertEqual(load_config(), {})
        domains_default = resolve_allowed_domains(cli_flag=None)
        self.assertEqual(domains_default, DEFAULT_ALLOWED_DOMAINS)

        # 2. Config present, no flag: config beats default
        save_config({
            "allowed_domains": ["customvendor.com", "partnercorp.org"],
        })
        domains_from_cfg = resolve_allowed_domains(cli_flag=None)
        self.assertEqual(domains_from_cfg, ["customvendor.com", "partnercorp.org"])

        # 3. Flag present alongside config: flag beats config
        domains_from_flag = resolve_allowed_domains(cli_flag="cli-vendor.com, cli-partner.io")
        self.assertEqual(domains_from_flag, ["cli-vendor.com", "cli-partner.io"])

if __name__ == "__main__":
    unittest.main()
