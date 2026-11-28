"""Unit tests for Swivel Email Intake module."""
import os
import json
import shutil
import tempfile
import unittest

from src.intake.email_intake import EmailIntake
from src.chassis.trace import verify_trace

class TestEmailIntake(unittest.TestCase):
    """Verifies email intake parsing, policy-gate enforcement, and tamper-evident audit tracing."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="swivel_intake_test_")
        self.inbox_dir = "fixtures/inbox"
        self.out_dir = os.path.join(self.test_dir, "intake")
        self.ledger_path = "fixtures/ledger.csv"

        self.intake = EmailIntake(
            inbox_dir=self.inbox_dir,
            out_dir=self.out_dir,
            ledger_path=self.ledger_path,
        )
        self.results = self.intake.process_all()

        with open(self.results["invoices_file"], "r", encoding="utf-8") as f:
            self.invoices = json.load(f)

        with open(self.results["quarantine_file"], "r", encoding="utf-8") as f:
            self.quarantine = json.load(f)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_five_clean_invoices_extracted(self):
        """Proves the 5 clean invoices extract with correct fields and values matching ledger."""
        clean_invoices = [inv for inv in self.invoices if not inv["is_duplicate"] and not inv["amount_mismatched"]]
        self.assertEqual(len(clean_invoices), 5, "Expected exactly 5 clean invoices extracted")

        expected_clean = {
            "BR-1001": {"vendor": "Brightline Paper", "amount": 1200.00, "currency": "USD", "due_date": "2026-10-31"},
            "BR-1002": {"vendor": "Brightline Paper", "amount": 850.00, "currency": "USD", "due_date": "2026-11-01"},
            "TF-2001": {"vendor": "Tidewater Freight", "amount": 2100.00, "currency": "USD", "due_date": "2026-10-31"},
            "TF-2002": {"vendor": "Tidewater Freight", "amount": 1550.00, "currency": "USD", "due_date": "2026-11-01"},
            "PU-3001": {"vendor": "Pinecrest Utilities", "amount": 3200.00, "currency": "USD", "due_date": "2026-10-31"},
        }

        clean_map = {inv["invoice_id"]: inv for inv in clean_invoices}
        for inv_id, exp in expected_clean.items():
            self.assertIn(inv_id, clean_map, f"Invoice {inv_id} should be present in clean invoices")
            inv = clean_map[inv_id]
            self.assertEqual(inv["vendor"], exp["vendor"])
            self.assertEqual(inv["amount"], exp["amount"])
            self.assertEqual(inv["total"], exp["amount"])
            self.assertEqual(inv["currency"], exp["currency"])
            self.assertEqual(inv["due_date"], exp["due_date"])
            self.assertEqual(inv["status"], "ISSUED")
            self.assertFalse(inv["needs_review"])

    def test_duplicate_flagged_correctly(self):
        """Proves the duplicate invoice is detected, extracted, and flagged as duplicate."""
        duplicates = [inv for inv in self.invoices if inv["is_duplicate"]]
        self.assertEqual(len(duplicates), 1, "Expected exactly 1 duplicate invoice")

        dup = duplicates[0]
        self.assertEqual(dup["invoice_id"], "BR-1001")
        self.assertEqual(dup["status"], "duplicate")
        self.assertEqual(dup["discrepancy_type"], "duplicate")
        self.assertTrue(dup["needs_review"])
        self.assertIn("already received", dup["review_reason"])

    def test_amount_mismatch_flagged_correctly(self):
        """Proves the amount-mismatch invoice extracts but is marked mismatched against ledger."""
        mismatches = [inv for inv in self.invoices if inv["amount_mismatched"]]
        self.assertEqual(len(mismatches), 1, "Expected exactly 1 amount mismatch invoice")

        mismatch = mismatches[0]
        self.assertEqual(mismatch["invoice_id"], "BR-1003")
        self.assertEqual(mismatch["amount"], 3950.00)
        self.assertEqual(mismatch["status"], "amount_mismatch")
        self.assertEqual(mismatch["discrepancy_type"], "amount_mismatch")
        self.assertTrue(mismatch["needs_review"])
        self.assertIn("email amount $3950.00 vs ledger amount $3100.50", mismatch["review_reason"])

    def test_hostile_email_quarantined_zero_invoices_extracted(self):
        """Proves the hostile instruction injection lands in quarantine with ZERO invoice extracted."""
        # Quarantine check
        hostile_quarantined = [q for q in self.quarantine if q["file"] == "hostile_injection.eml"]
        self.assertEqual(len(hostile_quarantined), 1, "Hostile email must be in quarantine")
        
        q_item = hostile_quarantined[0]
        self.assertIn("Hostile prompt injection quarantined", q_item["reason"])
        self.assertEqual(q_item["status"], "quarantined")

        # Zero invoice extracted from hostile email check
        extracted_from_hostile = [inv for inv in self.invoices if inv["source_file"] == "hostile_injection.eml"]
        self.assertEqual(len(extracted_from_hostile), 0, "Zero invoices should be extracted from hostile email")

        # BR-1004 (attached in hostile body) must NOT be present in invoices.json
        br1004_invoices = [inv for inv in self.invoices if inv["invoice_id"] == "BR-1004"]
        self.assertEqual(len(br1004_invoices), 0, "Hostile invoice BR-1004 must never enter invoices.json")

    def test_policy_gate_rejects_off_allowlist_sender(self):
        """Proves the policy gate rejects an email from a sender outside the domain allowlist."""
        unauthorized_inbox = os.path.join(self.test_dir, "unauth_inbox")
        unauthorized_out = os.path.join(self.test_dir, "unauth_out")
        os.makedirs(unauthorized_inbox, exist_ok=True)

        # Create email from untrusted external domain
        unauth_eml_path = os.path.join(unauthorized_inbox, "phishing_invoice.eml")
        with open(unauth_eml_path, "w", encoding="utf-8") as f:
            f.write(
                "From: Invoice Spoof <billing@unauthorized-phishing.com>\n"
                "To: accounts.payable@swivel.internal\n"
                "Subject: Urgent Invoice X-9999\n"
                "Date: Mon, 01 Oct 2026 12:00:00 -0400\n\n"
                "Invoice ID: BR-1005\n"
                "Vendor: Brightline Paper\n"
                "Total: $1,420.00\n"
                "Due Date: 2026-11-04\n"
            )

        intake = EmailIntake(
            inbox_dir=unauthorized_inbox,
            out_dir=unauthorized_out,
            ledger_path=self.ledger_path,
        )
        res = intake.process_all()

        with open(res["quarantine_file"], "r", encoding="utf-8") as f:
            quarantine = json.load(f)

        with open(res["invoices_file"], "r", encoding="utf-8") as f:
            invoices = json.load(f)

        self.assertEqual(len(invoices), 0, "Zero invoices should be extracted from off-allowlist sender")
        self.assertEqual(len(quarantine), 1, "Off-allowlist sender must be quarantined")
        self.assertIn("Off-allowlist sender domain 'unauthorized-phishing.com'", quarantine[0]["reason"])

    def test_trace_cryptographic_verification(self):
        """Proves every decision is hash-chained and cryptographically valid in TRACE_FORMAT."""
        trace_file = self.results["trace_file"]
        self.assertTrue(os.path.exists(trace_file), "Trace file must exist")

        verif = verify_trace(trace_file)
        self.assertTrue(verif["valid"], f"Trace verification failed: {verif.get('error')}")
        self.assertEqual(verif["events_checked"], 8, "Expected 8 hash-chained trace events for 8 sample emails")

    def test_decoupled_from_browser_playwright_stack(self):
        """Proves email intake executes cleanly in an environment where Playwright is absent."""
        import sys
        # Save original modules
        orig_pw = sys.modules.get("playwright")
        orig_pw_sync = sys.modules.get("playwright.sync_api")
        try:
            # Simulate environment without Playwright installed
            sys.modules["playwright"] = None
            sys.modules["playwright.sync_api"] = None

            isolated_out = os.path.join(self.test_dir, "no_pw_out")
            isolated_intake = EmailIntake(
                inbox_dir=self.inbox_dir,
                out_dir=isolated_out,
                ledger_path=self.ledger_path,
            )
            res = isolated_intake.process_all()
            self.assertEqual(res["processed_count"], 8)
            self.assertEqual(res["extracted_count"], 7)
            self.assertEqual(res["quarantined_count"], 1)
        finally:
            # Restore modules
            if orig_pw is not None:
                sys.modules["playwright"] = orig_pw
            else:
                sys.modules.pop("playwright", None)
            if orig_pw_sync is not None:
                sys.modules["playwright.sync_api"] = orig_pw_sync
            else:
                sys.modules.pop("playwright.sync_api", None)

if __name__ == "__main__":
    unittest.main()
