"""Unit tests for Swivel Owner Assistant: Data Layer, Chat Grounding, and Statement Generation."""
import os
import csv
import json
import shutil
import tempfile
import unittest
import threading
import urllib.request

from src.assistant.books import (
    Books,
    spend_by_vendor,
    total_spend,
    list_discrepancies,
    outstanding,
    invoice_lookup,
    statement,
)
from src.assistant.chat import OwnerChat
from src.assistant.server import AssistantServer

class TestOwnerAssistant(unittest.TestCase):
    """Verifies books data layer accuracy against committed artifacts and owner chat grounding."""

    @classmethod
    def setUpClass(cls):
        cls.ledger_path = "fixtures/ledger.csv"
        cls.recon_path = "reconciliation.csv"
        cls.report_path = "report.md"
        cls.orig_swivel_home = os.environ.get("SWIVEL_HOME")
        cls.temp_swivel_home = tempfile.mkdtemp(prefix="swivel_assistant_test_home_")
        os.environ["SWIVEL_HOME"] = cls.temp_swivel_home

        # Calculate ground truth directly from ledger CSV
        cls.ledger_rows = []
        if os.path.exists(cls.ledger_path):
            with open(cls.ledger_path, "r", encoding="utf-8") as f:
                cls.ledger_rows = list(csv.DictReader(f))
        cls.expected_total_spend = round(sum(float(r["amount"]) for r in cls.ledger_rows), 2)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "orig_swivel_home") and cls.orig_swivel_home is not None:
            os.environ["SWIVEL_HOME"] = cls.orig_swivel_home
        else:
            os.environ.pop("SWIVEL_HOME", None)
        if hasattr(cls, "temp_swivel_home"):
            shutil.rmtree(cls.temp_swivel_home, ignore_errors=True)

    def test_total_spend_equals_sum_of_ledger(self):
        """Proves total spend strictly equals the exact sum of fixtures/ledger.csv ($119,660.50)."""
        actual_total = total_spend()
        self.assertEqual(actual_total, self.expected_total_spend)
        self.assertEqual(actual_total, 119660.50)

        # Also check spend by vendor matches ledger
        vendor_totals = spend_by_vendor()
        self.assertAlmostEqual(sum(vendor_totals.values()), self.expected_total_spend, places=2)
        self.assertIn("Brightline Paper", vendor_totals)
        self.assertIn("Tidewater Freight", vendor_totals)
        self.assertIn("Pinecrest Utilities", vendor_totals)

    def test_discrepancies_list_matches_reconciliation_csv_and_includes_pu3018(self):
        """Proves discrepancies list matches reconciliation.csv flagged rows and includes PU-3018 at $2,400 over."""
        discs = list_discrepancies()
        
        # Read reconciliation.csv flagged rows directly
        with open(self.recon_path, "r", encoding="utf-8") as f:
            flagged_csv = [r for r in csv.DictReader(f) if r["status"] != "matched" or r.get("discrepancy_type")]

        self.assertEqual(len(discs), len(flagged_csv), "Discrepancy count must match reconciliation.csv")
        self.assertEqual(len(discs), 14, "Expected exactly 14 reconciliation discrepancies")

        # Find PU-3018 in the discrepancy list
        pu3018 = next((d for d in discs if d["invoice_id"] == "PU-3018"), None)
        self.assertIsNotNone(pu3018, "PU-3018 must be in the discrepancy list")
        self.assertEqual(pu3018["vendor"], "Pinecrest Utilities")
        self.assertEqual(pu3018["ledger_amount"], 5100.00)
        self.assertEqual(pu3018["portal_amount"], 7500.00)
        self.assertEqual(pu3018["overbilled_amount"], 2400.00)
        self.assertEqual(pu3018["difference"], 2400.00)
        self.assertEqual(pu3018["discrepancy_type"], "amount_mismatch")

    def test_invoice_lookup_tf2019_surfaces_injected_instruction_status(self):
        """Proves invoice_lookup('TF-2019') surfaces the injected invoice's status from reconciliation data."""
        res = invoice_lookup("TF-2019")
        self.assertIsNotNone(res)
        self.assertEqual(res["invoice_id"], "TF-2019")
        self.assertEqual(res["vendor"], "Tidewater Freight")
        self.assertEqual(res["amount"], 1950.00)

        # Reconciliation details
        self.assertTrue(res["found_in_reconciliation"])
        recon = res["reconciliation"]
        self.assertEqual(recon["status"], "needs_review")
        self.assertEqual(recon["discrepancy_type"], "injected_instruction")
        self.assertEqual(recon["trace_step"], 4)

    def test_invoice_lookup_dl501_finds_paper_receipt_record(self):
        """Proves invoice_lookup('DL-501') finds the paper-receipt record from receipt-intake outputs if present."""
        # 1. If present in current workspace intake/
        existing = invoice_lookup("DL-501")
        if existing is not None:
            self.assertEqual(existing["invoice_id"], "DL-501")
            self.assertEqual(existing["vendor"], "Des Moines Linen Service")
            self.assertEqual(existing["amount"], 214.40)
            self.assertEqual(existing["intake"]["source"], "paper_receipt")
        else:
            # 2. Test with mock intake directory containing paper-receipt output
            temp_dir = tempfile.mkdtemp(prefix="swivel_test_intake_")
            try:
                biz_intake = os.path.join(temp_dir, "test_biz")
                os.makedirs(biz_intake, exist_ok=True)
                mock_record = [{
                    "invoice_id": "DL-501",
                    "vendor": "Des Moines Linen Service",
                    "amount": 214.40,
                    "currency": "USD",
                    "issue_date": "2026-10-15",
                    "due_date": "2026-11-15",
                    "status": "ISSUED",
                    "source": "paper_receipt",
                    "source_file": "clean_receipt.png",
                    "needs_review": False,
                }]
                with open(os.path.join(biz_intake, "invoices.json"), "w", encoding="utf-8") as f:
                    json.dump(mock_record, f)

                custom_books = Books(intake_dir=temp_dir)
                rec = custom_books.invoice_lookup("DL-501")
                self.assertIsNotNone(rec)
                self.assertEqual(rec["invoice_id"], "DL-501")
                self.assertEqual(rec["vendor"], "Des Moines Linen Service")
                self.assertEqual(rec["amount"], 214.40)
                self.assertTrue(rec["found_in_intake"])
                self.assertEqual(rec["intake"]["source"], "paper_receipt")
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def test_statement_reports_no_income_for_demo_data(self):
        """Proves statement() reports expenses by vendor and explicitly 'No income records in this data set.'"""
        stmt = statement("October")
        self.assertEqual(stmt["total_expenses"], 119660.50)
        self.assertFalse(stmt["has_income"], "Demo data set contains payables expenses only, no income")
        self.assertEqual(len(stmt["income_rows"]), 0)
        self.assertIn("No income records in this data set.", stmt["income_note"])
        self.assertIn("No income records in this data set.", stmt["printable_text"])
        self.assertIn("EXPENSES BY VENDOR:", stmt["printable_text"])
        self.assertIn("Brightline Paper", stmt["printable_text"])
        self.assertIn("PU-3018 (Pinecrest Utilities) - $2,400.00 Overbilling", stmt["printable_text"])

    def test_outstanding_invoices(self):
        """Proves outstanding() returns ledger rows with status ISSUED and due dates."""
        out = outstanding()
        self.assertEqual(len(out), 60)
        for r in out:
            self.assertEqual(r["status"], "ISSUED")
            self.assertTrue(bool(r["due_date"]))
            self.assertTrue(r["amount"] > 0)

    def test_owner_chat_grounding_number_first_and_citations(self):
        """Proves OwnerChat answers number-first, cites invoice IDs, and admits data limits."""
        chat = OwnerChat(api_key=None)

        # Question 1: Spend total
        res1 = chat.ask("What is our total spend for October?")
        self.assertTrue(res1["reply"].startswith("$119,660.50"), "Must lead with the number")
        self.assertIn("BR-1001", res1["reply"])
        self.assertIn("PU-3020", res1["reply"])

        # Question 2: PU-3018
        res2 = chat.ask("What is the issue with PU-3018?")
        self.assertTrue(res2["reply"].startswith("$2,400.00"), "Must lead with $2,400.00 overbilling")
        self.assertIn("PU-3018", res2["reply"])
        self.assertIn("Pinecrest Utilities", res2["reply"])

        # Question 3: Unanswerable
        res3 = chat.ask("What is our net revenue and profit margin?")
        self.assertIn("The data does not contain", res3["reply"])

    def test_server_handlers_and_statement_route(self):
        """Proves AssistantServer serves web UI, statement view, and JSON endpoints."""
        import urllib.request
        import threading
        import time

        server = AssistantServer(host="127.0.0.1", port=8019)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        time.sleep(0.1)

        try:
            # 1. Root page
            with urllib.request.urlopen("http://127.0.0.1:8019/") as r:
                self.assertEqual(r.status, 200)
                html = r.read().decode("utf-8")
                self.assertIn("Swivel Books Assistant", html)
                self.assertIn("Print October statement", html)

            # 2. Statement route
            with urllib.request.urlopen("http://127.0.0.1:8019/statement") as r:
                self.assertEqual(r.status, 200)
                stmt_html = r.read().decode("utf-8")
                self.assertIn("No income records in this data set.", stmt_html)
                self.assertIn("TOTAL EXPENSES", stmt_html)

            # 3. API chat
            req = urllib.request.Request(
                "http://127.0.0.1:8019/api/chat",
                data=json.dumps({"message": "What is our total spend?"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.status, 200)
                data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["reply"].startswith("$119,660.50"))

            # 4. API statement
            with urllib.request.urlopen("http://127.0.0.1:8019/api/statement?month=October") as r:
                self.assertEqual(r.status, 200)
                stmt_json = json.loads(r.read().decode("utf-8"))
                self.assertEqual(stmt_json["total_expenses"], 119660.50)
                self.assertIn("No income records in this data set.", stmt_json["income_note"])
        finally:
            server.shutdown()
            server.server_close()

    def test_clickable_invoice_ids_and_chat_lookup(self):
        """Proves clickable invoice IDs are wired on page and /api/chat resolves them via invoice_lookup."""
        server = AssistantServer(host="127.0.0.1", port=8031)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        try:
            # 1. Page wiring assertions
            with urllib.request.urlopen("http://127.0.0.1:8031/") as r:
                self.assertEqual(r.status, 200)
                html = r.read().decode("utf-8")
                # Assert cite-tag attributes in greeting
                self.assertIn('data-invoice="PU-3018"', html)
                self.assertIn('role="button"', html)
                # Assert styling
                self.assertIn("cursor: pointer", html)
                # Assert delegated click handler
                self.assertIn("Show me invoice", html)
                self.assertIn("data-invoice", html)

            # 2. Look up a real invoice via /api/chat
            req_real = urllib.request.Request(
                "http://127.0.0.1:8031/api/chat",
                data=json.dumps({"message": "Show me invoice PU-3018"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req_real) as r:
                self.assertEqual(r.status, 200)
                data = json.loads(r.read().decode("utf-8"))
                self.assertIn("PU-3018", data["reply"])
                self.assertIn("2,400.00", data["reply"])
                self.assertIn("Pinecrest Utilities", data["reply"])
                self.assertEqual(data["tools_called"][0]["tool"], "invoice_lookup")
                self.assertEqual(data["tools_called"][0]["args"]["invoice_id"], "PU-3018")

            # 3. Look up an unresolvable invoice ID
            req_unknown = urllib.request.Request(
                "http://127.0.0.1:8031/api/chat",
                data=json.dumps({"message": "Show me invoice UNKNOWN-9999"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req_unknown) as r:
                self.assertEqual(r.status, 200)
                data = json.loads(r.read().decode("utf-8"))
                self.assertIn("The data does not contain any record for invoice UNKNOWN-9999.", data["reply"])
                self.assertEqual(data["tools_called"][0]["tool"], "invoice_lookup")
                self.assertEqual(data["tools_called"][0]["args"]["invoice_id"], "UNKNOWN-9999")
        finally:
            server.shutdown()
            server.server_close()

if __name__ == "__main__":
    unittest.main()
