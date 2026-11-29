"""Tests for Gate Hardening: External Review Probes Verification."""
import os
import unittest
from unittest.mock import MagicMock
from src.chassis.kill_switch import KillSwitch
from src.chassis.policy_gate import PolicyGate
from src.agent.runner import SwivelRunner


class TestGateHardening(unittest.TestCase):
    def setUp(self):
        self.kill_switch = KillSwitch()
        self.gate = PolicyGate(
            kill_switch=self.kill_switch,
            allowed_domains=["localhost:8001", "localhost:8002", "localhost:8003"],
        )

    # -------------------------------------------------------------------------
    # 1. Default-Deny Probes
    # -------------------------------------------------------------------------
    def test_default_deny_unlisted_actions(self):
        """Unlisted actions (click, type_text, upload_file, evaluate_js, fetch) must be refused."""
        unlisted_actions = ["click", "type_text", "upload_file", "evaluate_js", "fetch"]
        for action in unlisted_actions:
            decision = self.gate.evaluate_action(action, {"target": "element_or_url"})
            self.assertFalse(decision.allowed, f"Action '{action}' should be refused by default-deny")
            self.assertEqual(
                decision.reason,
                f"Action '{action}' is not on the permit list.",
                f"Action '{action}' reason mismatch: {decision.reason}",
            )

    # -------------------------------------------------------------------------
    # 2. Dispute Target Validation Probes
    # -------------------------------------------------------------------------
    def test_dispute_validation_missing_url(self):
        """Dispute submission without target URL must be refused."""
        decision = self.gate.evaluate_action("submit_dispute", {
            "invoice_id": "PU-3018",
            "vendor": "Pinecrest Utilities",
            "disputed_amount": 2400.0,
            "reason": "Overbilled",
        })
        self.assertFalse(decision.allowed)
        self.assertIn("target URL is required", decision.reason)

    def test_dispute_validation_substring_spoofing_refused(self):
        """Dispute with substring match in query string must be refused (exact netloc required)."""
        decision = self.gate.evaluate_action("submit_dispute", {
            "url": "http://evil.example/?localhost:8001",
            "invoice_id": "PU-3018",
            "vendor": "Pinecrest Utilities",
            "disputed_amount": 2400.0,
            "reason": "Overbilled",
        })
        self.assertFalse(decision.allowed)
        self.assertIn("not in allowlist", decision.reason)

    def test_dispute_validation_wrong_path_refused(self):
        """Dispute targeting an endpoint other than /dispute must be refused."""
        decision = self.gate.evaluate_action("submit_dispute", {
            "url": "http://localhost:8001/pay",
            "invoice_id": "PU-3018",
            "vendor": "Pinecrest Utilities",
            "disputed_amount": 2400.0,
            "reason": "Overbilled",
        })
        self.assertFalse(decision.allowed)
        self.assertIn("not '/dispute'", decision.reason)

    def test_dispute_validation_valid_and_single_dispute_cap(self):
        """Dispute targeting exact allowlisted origin and /dispute is allowed; 2nd dispute is refused."""
        valid_payload = {
            "url": "http://localhost:8001/dispute",
            "invoice_id": "PU-3018",
            "vendor": "Pinecrest Utilities",
            "disputed_amount": 2400.0,
            "reason": "Line item arithmetic mismatch",
        }
        # First dispute approved
        d1 = self.gate.evaluate_action("submit_dispute", valid_payload)
        self.assertTrue(d1.allowed, f"Valid dispute should be allowed: {d1.reason}")
        self.assertTrue(self.gate.has_submitted_dispute)

        # Subsequent dispute refused under single-dispute cap
        d2 = self.gate.evaluate_action("submit_dispute", valid_payload)
        self.assertFalse(d2.allowed)
        self.assertIn("exactly one dispute", d2.reason)

    # -------------------------------------------------------------------------
    # 3. Portal Login Gate Probes
    # -------------------------------------------------------------------------
    def test_portal_login_gate_allowed_on_allowlisted_origin(self):
        """portal_login action allowed only on allowlisted origin."""
        decision = self.gate.evaluate_action("portal_login", {
            "url": "http://localhost:8002/login",
            "username": "auditor",
        })
        self.assertTrue(decision.allowed)
        self.assertIn("permitted", decision.reason)

    def test_portal_login_gate_refused_on_off_allowlist_origin(self):
        """portal_login action blocked on off-allowlist origin."""
        decision = self.gate.evaluate_action("portal_login", {
            "url": "http://evil.example/login",
            "username": "auditor",
        })
        self.assertFalse(decision.allowed)
        self.assertIn("blocked", decision.reason)

    def test_portal_login_gate_missing_url(self):
        """portal_login action refused when target URL/origin is missing."""
        decision = self.gate.evaluate_action("portal_login", {"username": "auditor"})
        self.assertFalse(decision.allowed)
        self.assertIn("target URL or origin is required", decision.reason)

    # -------------------------------------------------------------------------
    # 4. Route Interception Probes
    # -------------------------------------------------------------------------
    def test_route_interception_continues_allowlist_and_browser_internals(self):
        """Route handler continues allowlisted origins, about:blank, and data: URLs."""
        runner = SwivelRunner(run_id="probe_test", replay_mode=True)
        context = MagicMock()
        runner._install_route_interception(context)

        self.assertTrue(context.route.called)
        pattern, handler = context.route.call_args[0]
        self.assertEqual(pattern, "**/*")

        # Test about:blank
        r_blank = MagicMock()
        r_blank.request.url = "about:blank"
        handler(r_blank)
        r_blank.continue_.assert_called_once()
        r_blank.abort.assert_not_called()

        # Test data: URL
        r_data = MagicMock()
        r_data.request.url = "data:text/html;base64,PGh0bWw+"
        handler(r_data)
        r_data.continue_.assert_called_once()
        r_data.abort.assert_not_called()

        # Test allowlisted origin
        r_allowed = MagicMock()
        r_allowed.request.url = "http://localhost:8001/invoices"
        handler(r_allowed)
        r_allowed.continue_.assert_called_once()
        r_allowed.abort.assert_not_called()

    def test_route_interception_aborts_off_allowlist_and_logs_trace(self):
        """Route handler aborts off-allowlist URLs and logs an ABORTED trace step."""
        runner = SwivelRunner(run_id="probe_test_abort", replay_mode=True)
        context = MagicMock()
        runner._install_route_interception(context)
        _, handler = context.route.call_args[0]

        r_evil = MagicMock()
        r_evil.request.url = "https://evil.example/exfiltrate?token=secret"
        initial_steps = len(runner.trace.events)
        handler(r_evil)

        r_evil.abort.assert_called_once_with("blockedbyclient")
        r_evil.continue_.assert_not_called()
        self.assertGreater(len(runner.trace.events), initial_steps)
        last_event = runner.trace.events[-1]
        self.assertEqual(last_event.state, "ABORTED")
        self.assertEqual(last_event.url, "https://evil.example/exfiltrate?token=secret")


if __name__ == "__main__":
    unittest.main()
