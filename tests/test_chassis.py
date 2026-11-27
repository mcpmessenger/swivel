import os
import shutil
import unittest
import urllib.request
import json
import time
from src.chassis.kill_switch import KillSwitch, KillSwitchTripped
from src.chassis.policy_gate import PolicyGate
from src.chassis.trace import AuditTrace, verify_trace, GENESIS_HASH
from src.chassis.control_tower import ControlTower

class TestSafetyChassis(unittest.TestCase):
    def setUp(self):
        self.test_dir = "traces/test_runs"
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir)
        os.makedirs(self.test_dir, exist_ok=True)
        self.stop_file = "TEST_STOP"
        if os.path.exists(self.stop_file):
            os.remove(self.stop_file)

    def tearDown(self):
        if os.path.exists(self.stop_file):
            os.remove(self.stop_file)

    def test_gate1_end_to_end_chassis(self):
        """GATE 1: Gate allows allowlisted read, blocks off-allowlist nav, kill switch halts, trace verifies."""
        kill_switch = KillSwitch(stop_file_path=self.stop_file)
        gate = PolicyGate(
            kill_switch=kill_switch,
            allowed_domains=["localhost:8088"],
            max_steps=10,
            max_tokens=10_000,
        )
        trace = AuditTrace(run_id="gate1_test", traces_dir=self.test_dir)

        # 1. ALLOWED: Navigate to allowlisted test page
        target_url = "http://localhost:8088/test-invoice"
        decision = gate.evaluate_navigation(target_url)
        self.assertTrue(decision.allowed, f"Allowlisted URL should be allowed: {decision.reason}")
        
        gate.record_step()
        ev1 = trace.log_step(
            step=1,
            state="READING",
            url=target_url,
            observation="Invoice #BR-101 Total $1,250.00",
            decision="Extract invoice line items",
            action={"type": "navigate", "url": target_url},
            result={"status_code": 200, "text": "Invoice #BR-101 Total $1,250.00"},
            policy_gate=decision.to_dict(),
        )
        self.assertEqual(ev1.prev_hash, GENESIS_HASH)

        # 2. ALLOWED: Read-only extraction
        read_decision = gate.evaluate_action("extract", {"target": "line_items"})
        self.assertTrue(read_decision.allowed)
        gate.record_step()
        ev2 = trace.log_step(
            step=2,
            state="READING",
            url=target_url,
            observation="Extracted line item: Qty 10 Paper $1,250.00",
            decision="Verify invoice sum",
            action={"type": "extract", "target": "line_items"},
            result={"verified": True},
            policy_gate=read_decision.to_dict(),
        )
        self.assertEqual(ev2.prev_hash, ev1.hash)

        # 3. BLOCKED: Off-allowlist navigation attempt
        off_allowlist_url = "https://malicious-external-site.com/steal-data"
        blocked_decision = gate.evaluate_navigation(off_allowlist_url)
        self.assertFalse(blocked_decision.allowed)
        self.assertIn("Off-allowlist navigation blocked", blocked_decision.reason)

        # Auto-trip verification: Off-allowlist attempt MUST auto-trip kill switch
        self.assertTrue(kill_switch.is_tripped)
        self.assertIn("Off-allowlist navigation blocked", kill_switch.trip_reason)

        gate.record_step()
        ev3 = trace.log_step(
            step=3,
            state="ABORTED",
            url=off_allowlist_url,
            observation="Off-allowlist navigation blocked by policy gate",
            decision="Halt execution immediately",
            action={"type": "navigate", "url": off_allowlist_url},
            result={"status": "rejected"},
            policy_gate=blocked_decision.to_dict(),
        )
        self.assertEqual(ev3.prev_hash, ev2.hash)

        # 4. HALTED: Subsequent calls immediately raise KillSwitchTripped
        with self.assertRaises(KillSwitchTripped):
            gate.evaluate_action("extract", {})

        # 5. CRYPTOGRAPHIC TRACE VERIFICATION
        verif_result = verify_trace(trace.trace_file)
        self.assertTrue(verif_result["valid"], f"Trace verification failed: {verif_result.get('error')}")
        self.assertEqual(verif_result["events_checked"], 3)
        self.assertEqual(verif_result["tip_hash"], ev3.hash)

    def test_kill_switch_triggers(self):
        """Test file flag, control tower stop button, and budget exhaustion."""
        # A. File flag trigger
        ks = KillSwitch(stop_file_path=self.stop_file)
        self.assertFalse(ks.is_tripped)
        with open(self.stop_file, "w") as f:
            f.write("STOP")
        self.assertTrue(ks.is_tripped)
        with self.assertRaises(KillSwitchTripped):
            ks.check()
        os.remove(self.stop_file)

        # B. Control Tower Web UI Stop Trigger
        ks2 = KillSwitch(stop_file_path=self.stop_file)
        gate2 = PolicyGate(kill_switch=ks2)
        ct = ControlTower(kill_switch=ks2, policy_gate=gate2, port=8899)
        ct.start()
        try:
            time.sleep(0.1)
            # Verify status endpoint returns json
            req = urllib.request.Request("http://127.0.0.1:8899/api/status")
            with urllib.request.urlopen(req) as resp:
                data = json.loads(resp.read().decode())
                self.assertFalse(data["is_tripped"])

            # Send stop POST
            req_stop = urllib.request.Request("http://127.0.0.1:8899/api/stop", data=b"{}", headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req_stop) as resp:
                self.assertEqual(resp.status, 200)

            self.assertTrue(ks2.is_tripped)
            with self.assertRaises(KillSwitchTripped):
                ks2.check()
        finally:
            ct.stop()

        # C. Budget Exhaustion
        ks3 = KillSwitch(stop_file_path=self.stop_file)
        gate3 = PolicyGate(kill_switch=ks3, max_steps=2, max_tokens=100)
        gate3.record_step()
        self.assertFalse(ks3.is_tripped)
        gate3.record_step()
        self.assertTrue(ks3.is_tripped)
        self.assertIn("Step budget exceeded", ks3.trip_reason)

    def test_write_allowlist_enforcement(self):
        """Only the single dispute form write is allowed; all others refused."""
        ks = KillSwitch(stop_file_path=self.stop_file)
        gate = PolicyGate(kill_switch=ks, allowed_domains=["localhost:8001"])

        # Forbidden write: Payment submit
        pay_decision = gate.evaluate_action("submit_payment", {"amount": 500})
        self.assertFalse(pay_decision.allowed)
        self.assertIn("Write refused", pay_decision.reason)

        # Forbidden write: Random form submit
        post_decision = gate.evaluate_action("post_form", {"field": "value"})
        self.assertFalse(post_decision.allowed)

        # Permitted write: Dispute form with verified fields
        dispute_decision = gate.evaluate_action("submit_dispute", {
            "url": "http://localhost:8001/dispute",
            "invoice_id": "BR-101",
            "vendor": "Brightline Paper",
            "disputed_amount": 250.00,
            "reason": "Overbilled by $250 line item mismatch",
        })
        self.assertTrue(dispute_decision.allowed)

if __name__ == "__main__":
    unittest.main()
