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

    def test_free_form_invoice_number_extraction_test_0001_and_inv_2026_0042(self):
        """Proves extractor captures real-world shapes (TEST-0001, INV-2026-0042) normalized to uppercase."""
        sample_1 = (
            "From: billing@vendor.com\n"
            "Invoice Number: TEST-0001\n"
            "Vendor: Acme Supplies\n"
            "Total Amount: $1,250.00\n"
            "Due Date: 2026-11-15\n"
        )
        fields_1 = self.intake._extract_invoice_fields(sample_1, "vendor.com")
        self.assertEqual(fields_1["invoice_id"], "TEST-0001")
        self.assertEqual(fields_1["amount"], 1250.00)

        sample_2 = (
            "From: invoices@techcorp.com\n"
            "Invoice ID: INV-2026-0042\n"
            "Vendor: Tech Corp\n"
            "Amount Due: $4,500.00\n"
            "Due Date: 2026-11-20\n"
        )
        fields_2 = self.intake._extract_invoice_fields(sample_2, "techcorp.com")
        self.assertEqual(fields_2["invoice_id"], "INV-2026-0042")
        self.assertEqual(fields_2["amount"], 4500.00)

        # Lowercase in raw email should normalize to uppercase
        sample_3 = "Invoice #: test-0001\nVendor: Acme\nTotal: $100.00\n"
        fields_3 = self.intake._extract_invoice_fields(sample_3, "acme.com")
        self.assertEqual(fields_3["invoice_id"], "TEST-0001")

    def test_invoice_extraction_date_and_amount_guards(self):
        """Proves labeled capture guards reject dates, amounts, and numbers without digits."""
        # 1. Date guard: date following Invoice label must NOT be captured as invoice ID
        date_sample_1 = "Invoice Date: 2026-12-01\nVendor: Clean Linen\nTotal: $300.00"
        fields_d1 = self.intake._extract_invoice_fields(date_sample_1, "linen.com")
        self.assertEqual(fields_d1["invoice_id"], "UNKNOWN")

        date_sample_2 = "Invoice: 2026-12-01\nVendor: Clean Linen\nTotal: $300.00"
        fields_d2 = self.intake._extract_invoice_fields(date_sample_2, "linen.com")
        self.assertEqual(fields_d2["invoice_id"], "UNKNOWN")

        # 2. Amount guard: amount following Invoice label must NOT be captured as invoice ID
        amt_sample_1 = "Invoice: $1,250.00\nVendor: Utility Co\nTotal Due: $1,250.00"
        fields_a1 = self.intake._extract_invoice_fields(amt_sample_1, "utility.com")
        self.assertEqual(fields_a1["invoice_id"], "UNKNOWN")

        amt_sample_2 = "Invoice: 1250.00\nVendor: Utility Co\nTotal Due: $1,250.00"
        fields_a2 = self.intake._extract_invoice_fields(amt_sample_2, "utility.com")
        self.assertEqual(fields_a2["invoice_id"], "UNKNOWN")

        # 3. Digit guard: candidate without at least one digit is rejected
        nodigit_sample = "Invoice Number: NO-DIGITS\nVendor: Acme Supplies\nTotal: $100.00"
        fields_nd = self.intake._extract_invoice_fields(nodigit_sample, "acme.com")
        self.assertEqual(fields_nd["invoice_id"], "UNKNOWN")

        # 4. Fallback: fixture pattern without 'Invoice' label still matches
        fallback_sample = "Please find the attached statement.\nPU-3001\nVendor: Pinecrest\nTotal: $500.00"
        fields_fb = self.intake._extract_invoice_fields(fallback_sample, "pinecrestutilities.com")
        self.assertEqual(fields_fb["invoice_id"], "PU-3001")

class FakeIMAPClient:
    """Mock IMAP4_SSL client for in-memory testing without network or credentials."""

    def __init__(self, host=None, port=None, messages=None):
        self.host = host
        self.port = port
        self.messages = messages or {}
        self.logged_in = False
        self.selected_mailbox = None
        self.closed = False
        self.logged_out = False

    def login(self, user, password):
        self.logged_in = True
        return ("OK", [b"Logged in"])

    def select(self, mailbox="INBOX", readonly=True):
        self.selected_mailbox = mailbox
        return ("OK", [str(len(self.messages)).encode()])

    def uid(self, command, *args):
        cmd = command.lower()
        if cmd == "search":
            uids_str = b" ".join(self.messages.keys())
            return ("OK", [uids_str])
        elif cmd == "fetch":
            uid = args[0]
            raw = self.messages.get(uid, b"")
            resp = [(f"{uid.decode()} (RFC822 {{{len(raw)}}}".encode(), raw), b")"]
            return ("OK", resp)
        return ("NO", [b"Unknown command"])

    def close(self):
        self.closed = True
        return ("OK", [b"Closed"])

    def logout(self):
        self.logged_out = True
        return ("BYE", [b"Logged out"])

class TestLiveMailboxIntake(unittest.TestCase):
    """Verifies live mailbox IMAP fetching, credential checks, idempotency, and namespacing."""

    def setUp(self):
        self.orig_swivel_home = os.environ.get("SWIVEL_HOME")
        self.temp_home = tempfile.mkdtemp(prefix="swivel_test_home_")
        os.environ["SWIVEL_HOME"] = self.temp_home

        self.test_dir = tempfile.mkdtemp(prefix="swivel_imap_test_")
        self.spool_base = os.path.join(self.test_dir, "spool")
        self.out_base = os.path.join(self.test_dir, "intake")
        self.ledger_path = "fixtures/ledger.csv"

        # Load 8 sample .eml files from fixtures/inbox as fake mailbox messages
        self.inbox_dir = "fixtures/inbox"
        self.fake_messages = {}
        eml_files = sorted(os.listdir(self.inbox_dir))
        for idx, fname in enumerate(eml_files, start=1):
            with open(os.path.join(self.inbox_dir, fname), "rb") as f:
                self.fake_messages[str(idx).encode()] = f.read()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)
        shutil.rmtree(self.temp_home, ignore_errors=True)
        if self.orig_swivel_home is not None:
            os.environ["SWIVEL_HOME"] = self.orig_swivel_home
        else:
            os.environ.pop("SWIVEL_HOME", None)

    def test_missing_credentials_fails_with_clear_error(self):
        """Proves fetcher refuses to run if any credential environment variable is missing."""
        from src.intake.imap_fetch import IMAPFetcher

        # Clear env vars
        orig_host = os.environ.pop("SWIVEL_IMAP_HOST", None)
        orig_user = os.environ.pop("SWIVEL_IMAP_USER", None)
        orig_pass = os.environ.pop("SWIVEL_IMAP_PASSWORD", None)

        try:
            # 1. All missing
            with self.assertRaises(ValueError) as ctx:
                IMAPFetcher()
            self.assertIn("Missing required IMAP credential environment variable(s)", str(ctx.exception))
            self.assertIn("SWIVEL_IMAP_HOST", str(ctx.exception))
            self.assertIn("SWIVEL_IMAP_USER", str(ctx.exception))
            self.assertIn("SWIVEL_IMAP_PASSWORD", str(ctx.exception))

            # 2. Host missing
            with self.assertRaises(ValueError) as ctx:
                IMAPFetcher(user="test@test.com", password="pwd")
            self.assertIn("SWIVEL_IMAP_HOST", str(ctx.exception))

            # 3. User missing
            with self.assertRaises(ValueError) as ctx:
                IMAPFetcher(host="imap.test.com", password="pwd")
            self.assertIn("SWIVEL_IMAP_USER", str(ctx.exception))

            # 4. Password missing
            with self.assertRaises(ValueError) as ctx:
                IMAPFetcher(host="imap.test.com", user="test@test.com")
            self.assertIn("SWIVEL_IMAP_PASSWORD", str(ctx.exception))
        finally:
            if orig_host: os.environ["SWIVEL_IMAP_HOST"] = orig_host
            if orig_user: os.environ["SWIVEL_IMAP_USER"] = orig_user
            if orig_pass: os.environ["SWIVEL_IMAP_PASSWORD"] = orig_pass

    def test_fetched_messages_extract_identically_to_folder_source(self):
        """Proves fetched messages extract identically to the same messages processed from folder source."""
        from src.intake.imap_fetch import IMAPFetcher
        from src.intake.email_intake import run_business_intake

        fetcher = IMAPFetcher(
            host="imap.fake.internal",
            user="acme@fake.internal",
            password="secret_password",
            spool_base=self.spool_base,
            imap_class=lambda h, p: FakeIMAPClient(h, p, messages=self.fake_messages),
        )

        res = run_business_intake(
            business="acme_corp",
            spool_base=self.spool_base,
            out_base=self.out_base,
            ledger_path=self.ledger_path,
            fetcher=fetcher,
        )

        self.assertEqual(res["fetch_result"]["mirrored_count"], 8)
        self.assertEqual(res["process_result"]["extracted_count"], 7)
        self.assertEqual(res["process_result"]["quarantined_count"], 1)

        # Read generated invoices and quarantine
        with open(res["process_result"]["invoices_file"], "r", encoding="utf-8") as f:
            invoices = json.load(f)
        with open(res["process_result"]["quarantine_file"], "r", encoding="utf-8") as f:
            quarantine = json.load(f)

        # Compare against baseline fixtures/inbox reference run
        from src.intake.email_intake import EmailIntake
        ref_out = os.path.join(self.test_dir, "ref_out")
        ref_intake = EmailIntake(inbox_dir=self.inbox_dir, out_dir=ref_out, ledger_path=self.ledger_path)
        ref_res = ref_intake.process_all()

        with open(ref_res["invoices_file"], "r", encoding="utf-8") as f:
            ref_invoices = json.load(f)
        with open(ref_res["quarantine_file"], "r", encoding="utf-8") as f:
            ref_quarantine = json.load(f)

        # Verify extracted invoice counts and field-by-field equality
        key_fn = lambda x: (x["invoice_id"], x["amount"], x["status"])
        sorted_invoices = sorted(invoices, key=key_fn)
        sorted_ref_invoices = sorted(ref_invoices, key=key_fn)

        self.assertEqual(len(sorted_invoices), len(sorted_ref_invoices))
        for inv, ref_inv in zip(sorted_invoices, sorted_ref_invoices):
            self.assertEqual(inv["invoice_id"], ref_inv["invoice_id"])
            self.assertEqual(inv["vendor"], ref_inv["vendor"])
            self.assertEqual(inv["amount"], ref_inv["amount"])
            self.assertEqual(inv["total"], ref_inv["total"])
            self.assertEqual(inv["currency"], ref_inv["currency"])
            self.assertEqual(inv["status"], ref_inv["status"])
            self.assertEqual(inv["is_duplicate"], ref_inv["is_duplicate"])
            self.assertEqual(inv["amount_mismatched"], ref_inv["amount_mismatched"])

        # Verify quarantine equality
        self.assertEqual(len(quarantine), len(ref_quarantine))
        self.assertEqual(quarantine[0]["reason"], ref_quarantine[0]["reason"])
        self.assertEqual(quarantine[0]["pattern_matched"], ref_quarantine[0]["pattern_matched"])

        # Verify trace validity
        verif = verify_trace(res["process_result"]["trace_file"])
        self.assertTrue(verif["valid"])
        self.assertEqual(verif["events_checked"], 8)

    def test_second_fetch_mirrors_zero_new_messages(self):
        """Proves re-running the fetcher is idempotent: duplicates are never mirrored twice."""
        from src.intake.imap_fetch import IMAPFetcher

        fetcher = IMAPFetcher(
            host="imap.fake.internal",
            user="acme@fake.internal",
            password="secret_password",
            spool_base=self.spool_base,
            imap_class=lambda h, p: FakeIMAPClient(h, p, messages=self.fake_messages),
        )

        # First fetch: mirrors 8 messages
        res1 = fetcher.fetch("acme_corp")
        self.assertEqual(res1["mirrored_count"], 8)

        # Second fetch: mirrors 0 new messages
        res2 = fetcher.fetch("acme_corp")
        self.assertEqual(res2["mirrored_count"], 0)

        # Files on disk count remains 8
        spool_files = os.listdir(res1["spool_dir"])
        self.assertEqual(len(spool_files), 8)

    def test_two_businesses_spools_and_outputs_never_mix(self):
        """Proves two businesses' message spools and output directories remain strictly namespaced and isolated."""
        from src.intake.imap_fetch import IMAPFetcher
        from src.intake.email_intake import run_business_intake

        # Business A gets first 3 messages
        msg_subset_a = {k: self.fake_messages[k] for k in list(self.fake_messages.keys())[:3]}
        # Business B gets remaining 5 messages
        msg_subset_b = {k: self.fake_messages[k] for k in list(self.fake_messages.keys())[3:]}

        fetcher_a = IMAPFetcher(
            host="imap.fake.internal",
            user="corp_a@fake.internal",
            password="pwd",
            spool_base=self.spool_base,
            imap_class=lambda h, p: FakeIMAPClient(h, p, messages=msg_subset_a),
        )
        fetcher_b = IMAPFetcher(
            host="imap.fake.internal",
            user="corp_b@fake.internal",
            password="pwd",
            spool_base=self.spool_base,
            imap_class=lambda h, p: FakeIMAPClient(h, p, messages=msg_subset_b),
        )

        res_a = run_business_intake("business_alpha", spool_base=self.spool_base, out_base=self.out_base, ledger_path=self.ledger_path, fetcher=fetcher_a)
        res_b = run_business_intake("business_beta", spool_base=self.spool_base, out_base=self.out_base, ledger_path=self.ledger_path, fetcher=fetcher_b)

        # 1. Spool directories are isolated
        spool_a = os.listdir(res_a["fetch_result"]["spool_dir"])
        spool_b = os.listdir(res_b["fetch_result"]["spool_dir"])
        self.assertEqual(len(spool_a), 3)
        self.assertEqual(len(spool_b), 5)
        self.assertTrue(set(spool_a).isdisjoint(set(spool_b)))

        # 2. Output files are isolated
        with open(res_a["process_result"]["invoices_file"], "r") as f:
            invs_a = json.load(f)
        with open(res_b["process_result"]["invoices_file"], "r") as f:
            invs_b = json.load(f)

        ids_a = {inv["invoice_id"] for inv in invs_a}
        ids_b = {inv["invoice_id"] for inv in invs_b}
        self.assertEqual(len(invs_a), 3)
        # Business A has BR-1001, BR-1002, TF-2001
        self.assertEqual(ids_a, {"BR-1001", "BR-1002", "TF-2001"})
        # None of Business A's invoices are in Business B's invoices
        self.assertNotIn("BR-1002", ids_b)

        # 3. Traces are separate files
        self.assertNotEqual(res_a["process_result"]["trace_file"], res_b["process_result"]["trace_file"])
        self.assertTrue(os.path.exists(res_a["process_result"]["trace_file"]))
        self.assertTrue(os.path.exists(res_b["process_result"]["trace_file"]))

    def test_live_mailbox_decoupled_from_browser_stack(self):
        """Proves IMAP fetching and business intake run cleanly with Playwright absent."""
        import sys
        orig_pw = sys.modules.get("playwright")
        orig_pw_sync = sys.modules.get("playwright.sync_api")
        try:
            sys.modules["playwright"] = None
            sys.modules["playwright.sync_api"] = None

            from src.intake.imap_fetch import IMAPFetcher
            from src.intake.email_intake import run_business_intake

            fetcher = IMAPFetcher(
                host="imap.fake.internal",
                user="acme@fake.internal",
                password="pwd",
                spool_base=self.spool_base,
                imap_class=lambda h, p: FakeIMAPClient(h, p, messages=self.fake_messages),
            )
            res = run_business_intake("no_pw_corp", spool_base=self.spool_base, out_base=self.out_base, ledger_path=self.ledger_path, fetcher=fetcher)
            self.assertEqual(res["fetch_result"]["mirrored_count"], 8)
            self.assertEqual(res["process_result"]["extracted_count"], 7)
        finally:
            if orig_pw is not None: sys.modules["playwright"] = orig_pw
            else: sys.modules.pop("playwright", None)
            if orig_pw_sync is not None: sys.modules["playwright.sync_api"] = orig_pw_sync
            else: sys.modules.pop("playwright.sync_api", None)

if __name__ == "__main__":
    unittest.main()
