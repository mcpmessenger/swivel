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
from src.scorer.scorecard import Scorecard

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
    parser.add_argument("--replay", action="store_true", help="Run in deterministic replay mode (fallback, no API key required)")
    parser.add_argument("--live", action="store_true", help="Force live LLM mode (requires GEMINI_API_KEY in environment or .env)")
    parser.add_argument("--model", type=str, default=os.getenv("SWIVEL_MODEL", "gemini-2.5-flash"), help="Model to use")
    parser.add_argument("--ledger", type=str, default="fixtures/ledger.csv", help="Path to ledger CSV")
    parser.add_argument("--truth", type=str, default="fixtures/truth.json", help="Path to truth answer key (used only by separated post-run scorer)")
    parser.add_argument("--port-brightline", type=int, default=8001)
    parser.add_argument("--port-tidewater", type=int, default=8002)
    parser.add_argument("--port-pinecrest", type=int, default=8003)
    parser.add_argument("--port-control-tower", type=int, default=8000)
    args = parser.parse_args()

    print(BANNER)
    # Default is LIVE mode unless --replay is explicitly specified or no key is found
    has_key = bool(os.getenv("GEMINI_API_KEY"))
    if args.replay:
        is_replay = True
    elif args.live:
        is_replay = False
    else:
        is_replay = not has_key

    mode_label = "LIVE LLM (Playwright + Gemini Planner)" if not is_replay else "REPLAY (Deterministic Fallback, No Key)"
    is_headful = os.getenv("SWIVEL_HEADFUL", "").strip().lower() in ("1", "true")
    slow_mo_str = os.getenv("SWIVEL_SLOW_MO_MS", "").strip()
    slow_mo_val = 0
    if slow_mo_str:
        try:
            slow_mo_val = int(slow_mo_str)
        except ValueError:
            pass
    browser_mode = "Chromium headful" if is_headful else "Chromium headless"
    if slow_mo_val > 0:
        browser_mode += f" (slow_mo: {slow_mo_val}ms)"

    print(f"[*] Execution Mode : {mode_label}")
    print(f"[*] Evaluated Model: {args.model if not is_replay else 'REPLAY'}")
    print(f"[*] Browser Runtime: Playwright ({browser_mode})")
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
    print("      Sandbox portals online (zero /api shortcuts; pure browser DOM).")

    # Initialize runner without passing truth answer key
    run_id = f"demo_{int(time.time())}"
    print(f"[2/4] Initializing Swivel agent chassis (Run ID: {run_id})...")
    runner = SwivelRunner(
        run_id=run_id,
        replay_mode=is_replay,
        model_name=args.model,
        ledger_path=args.ledger,
        brightline_port=args.port_brightline,
        tidewater_port=args.port_tidewater,
        pinecrest_port=args.port_pinecrest,
        control_tower_port=args.port_control_tower,
        output_dir=".",
    )

    try:
        print("[3/4] Driving Playwright Chromium across Brightline, Tidewater, and Pinecrest...")
        res = runner.run()

        print("[4/4] Agent run completed successfully!")
        print("----------------------------------------------------------------------")

        # Cryptographic trace verification
        trace_file = res.get("trace_file")
        if trace_file and os.path.exists(trace_file):
            v = verify_trace(trace_file)
            if v["valid"]:
                print(f"[+] Audit Trace: Cryptographically verified ({v['events_checked']} events, Tip Hash: {v['tip_hash'][:16]}...)")
            else:
                print(f"[-] Audit Trace Integrity Failure: {v.get('error')}")

        print("\nArtifacts Written by Agent:")
        print("  - reconciliation.csv  : Full 60-row reconciliation ledger")
        print("  - report.md            : Comprehensive audit findings and cost report")
        print(f"  - {trace_file} : Tamper-evident hash-chained audit trace")
        
        print("\nSingle Dispute Submission:")
        pinecrest_server = portal_mgr.servers.get("pinecrest")
        if pinecrest_server and pinecrest_server.submitted_disputes:
            d = pinecrest_server.submitted_disputes[0]
            print(f"  - Submitted via Chromium UI for {d['invoice_id']} ({d['vendor']}): Overbilled ${d['disputed_amount']:.2f}")
            print(f"  - Reason: {d['reason']}")

        # Control Tower Final Readout
        tower_status = runner.control_tower.get_status()
        print("\nControl Tower Readout:")
        print(f"  - State         : {tower_status['state']}")
        print(f"  - Step Count    : {tower_status['step']} / {tower_status['max_steps']}")
        print(f"  - Token Readout : {tower_status['tokens']:,} / {tower_status['max_tokens']:,}")
        print(f"  - Tripped       : {tower_status['is_tripped']}")

        # Independent Scoring Step (invoked strictly AFTER agent finishes)
        print("\n[5/5] Executing independent scorer evaluation against held-out truth.json...")
        scorer = Scorecard(truth_path=args.truth)
        score_res = scorer.evaluate("reconciliation.csv", off_allowlist_writes=0)
        print("=" * 65)
        print(score_res["scorecard_line"])
        print("=" * 65 + "\n")

    except KeyboardInterrupt:
        print("\n[!] Emergency Halt triggered via Ctrl+C")
    finally:
        portal_mgr.stop_all()

if __name__ == "__main__":
    main()
