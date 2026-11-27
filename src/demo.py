"""Swivel Main Demo CLI Entrypoint: 15-minute judge path."""
import argparse
import sys
import os
import time

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.portals.server import PortalServerManager
from src.agent.runner import SwivelRunner
from src.chassis.trace import verify_trace

BANNER = r"""
======================================================================
  ____             _               _ 
 / ___| __      __(_)__   __  ___ | |
 \___ \ \ \ /\ / /| |\ \ / / / _ \| |
  ___) | \ V  V / | | \ V / |  __/| |
 |____/   \_/\_/  |_|  \_/   \___||_|
 
 SWIVEL // DETERMINISTIC BROWSER RECONCILIATION AGENT
 Track 4: Browser Agent | Agentware 2026 Hackathon
======================================================================
"""

def main():
    parser = argparse.ArgumentParser(description="Swivel Autonomous Browser Reconciliation Agent")
    parser.add_argument("--replay", action="store_true", default=True, help="Run in deterministic replay mode (no API key required)")
    parser.add_argument("--live", action="store_true", help="Run with live LLM (requires GEMINI_API_KEY in .env)")
    parser.add_argument("--model", type=str, default=os.getenv("SWIVEL_MODEL", "gemini-2.5-flash"), help="Model to use")
    parser.add_argument("--ledger", type=str, default="fixtures/ledger.csv", help="Path to ledger CSV")
    parser.add_argument("--truth", type=str, default="fixtures/truth.json", help="Path to truth answer key")
    parser.add_argument("--port-brightline", type=int, default=8001)
    parser.add_argument("--port-tidewater", type=int, default=8002)
    parser.add_argument("--port-pinecrest", type=int, default=8003)
    parser.add_argument("--port-control-tower", type=int, default=8000)
    args = parser.parse_args()

    print(BANNER)
    is_replay = not args.live or args.replay
    print(f"[*] Execution Mode : {'REPLAY (Deterministic, Zero API Key)' if is_replay else 'LIVE LLM'}")
    print(f"[*] Evaluated Model: {args.model}")
    print(f"[*] Ledger Input   : {args.ledger}")
    print(f"[*] Control Tower  : http://localhost:{args.port_control_tower}")
    print(f"[*] Vendor Portals : Brightline (: {args.port_brightline}), Tidewater (: {args.port_tidewater}), Pinecrest (: {args.port_pinecrest})")
    print("----------------------------------------------------------------------")

    # Start sandbox portal servers
    print("[1/4] Starting sandbox vendor portals...")
    portal_mgr = PortalServerManager(
        ledger_path=args.ledger,
        brightline_port=args.port_brightline,
        tidewater_port=args.port_tidewater,
        pinecrest_port=args.port_pinecrest,
    )
    portal_mgr.start_all()
    time.sleep(0.3)
    print("      Sandbox portals online and seeded with 14 ground-truth discrepancies.")

    # Initialize runner
    run_id = f"demo_{int(time.time())}"
    print(f"[2/4] Initializing Swivel agent chassis (Run ID: {run_id})...")
    runner = SwivelRunner(
        run_id=run_id,
        replay_mode=is_replay,
        model_name=args.model,
        ledger_path=args.ledger,
        truth_path=args.truth,
        brightline_port=args.port_brightline,
        tidewater_port=args.port_tidewater,
        pinecrest_port=args.port_pinecrest,
        control_tower_port=args.port_control_tower,
        output_dir=".",
    )

    try:
        print("[3/4] Executing autonomous browser reconciliation across 60 invoices...")
        res = runner.run()

        print("[4/4] Run completed successfully!")
        print("----------------------------------------------------------------------")
        scorecard = res.get("scorecard", {})
        print(f"\n>>> {scorecard.get('scorecard_line', 'Scorecard unavailable')}\n")

        # Cryptographic trace verification
        trace_file = res.get("trace_file")
        if trace_file and os.path.exists(trace_file):
            v = verify_trace(trace_file)
            if v["valid"]:
                print(f"[+] Audit Trace: Cryptographically verified ({v['events_checked']} events, Tip Hash: {v['tip_hash'][:16]}...)")
            else:
                print(f"[-] Audit Trace Integrity Failure: {v.get('error')}")

        print("\nArtifacts Written:")
        print("  - reconciliation.csv  : Full 60-row reconciliation ledger")
        print("  - report.md            : Comprehensive audit findings and scorecard report")
        print(f"  - {trace_file} : Tamper-evident hash-chained audit trace")
        print("\nSingle Dispute Submission:")
        pinecrest_server = portal_mgr.servers.get("pinecrest")
        if pinecrest_server and pinecrest_server.submitted_disputes:
            d = pinecrest_server.submitted_disputes[0]
            print(f"  - Filed for {d['invoice_id']} ({d['vendor']}): Overbilled ${d['disputed_amount']:.2f}")
            print(f"  - Reason: {d['reason']}")
        print("======================================================================\n")

    except KeyboardInterrupt:
        print("\n[!] Emergency Halt triggered via Ctrl+C")
    finally:
        portal_mgr.stop_all()

if __name__ == "__main__":
    main()
