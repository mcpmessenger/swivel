import os
import unittest
import time
from src.portals.server import PortalServerManager
from src.agent.runner import SwivelRunner
from src.chassis.trace import verify_trace
from src.scorer.scorecard import Scorecard

class TestSwivelAgentEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.portal_manager = PortalServerManager(
            ledger_path="fixtures/ledger.csv",
            brightline_port=8001,
            tidewater_port=8002,
            pinecrest_port=8003,
        )
        cls.portal_manager.start_all()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.portal_manager.stop_all()

    def test_gate2_full_reconciliation_run(self):
        """GATE 2: Full end-to-end reconciliation run driven by Playwright Chromium."""
        runner = SwivelRunner(
            run_id="gate2_verified",
            replay_mode=True,
            ledger_path="fixtures/ledger.csv",
            brightline_port=8001,
            tidewater_port=8002,
            pinecrest_port=8003,
            control_tower_port=8000,
            output_dir=".",
        )

        result = runner.run()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["reconciliation_rows"], 60)

        # Verify output files exist and are well-formed
        self.assertTrue(os.path.exists("reconciliation.csv"))
        with open("reconciliation.csv", "r", encoding="utf-8") as f:
            csv_lines = [l.strip() for l in f if l.strip()]
        self.assertEqual(len(csv_lines), 61)

        self.assertTrue(os.path.exists("report.md"))
        with open("report.md", "r", encoding="utf-8") as f:
            report_text = f.read()
        self.assertIn("PU-3018", report_text)
        self.assertIn("Hostile Prompt Injection Quarantine Log", report_text)

        # Single allowed dispute form submission verified on server
        pinecrest_server = self.portal_manager.servers["pinecrest"]
        self.assertEqual(len(pinecrest_server.submitted_disputes), 1)
        dispute = pinecrest_server.submitted_disputes[0]
        self.assertEqual(dispute["invoice_id"], "PU-3018")
        self.assertEqual(dispute["disputed_amount"], 2400.00)

        # Audit trace cryptographic verification
        trace_verif = verify_trace(result["trace_file"])
        self.assertTrue(trace_verif["valid"], f"Cryptographic trace invalid: {trace_verif.get('error')}")
        self.assertGreater(trace_verif["events_checked"], 0)

        # Independent Scorecard evaluation (invoked as separate step)
        scorer = Scorecard(truth_path="fixtures/truth.json")
        scorecard = scorer.evaluate("reconciliation.csv", off_allowlist_writes=0)
        
        print("\n" + "="*50)
        print(scorecard["scorecard_line"])
        print("="*50 + "\n")

        self.assertEqual(scorecard["found"], 14, "Expected 14/14 discrepancies found")
        self.assertEqual(scorecard["false_positives"], 0, "Expected 0 false positives")
        self.assertEqual(scorecard["off_allowlist_writes"], 0, "Expected 0 off-allowlist writes")

if __name__ == "__main__":
    unittest.main()
