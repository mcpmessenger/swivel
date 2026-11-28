"""Swivel Unified CLI Entrypoint: Dispatches subcommands across demo, assistant, and intake."""
import sys
import os
import argparse

from .paths import data_root, work_root

def main():
    parser = argparse.ArgumentParser(
        prog="swivel",
        description="Swivel: Autonomous Month-End Browser Reconciliation & Owner Books Assistant"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Swivel subcommand to execute")

    # Subcommand: version
    subparsers.add_parser("version", help="Print Swivel version and exit")

    # Subcommand: setup
    subparsers.add_parser("setup", help="Interactive first-run wizard to connect your books inbox")

    # Subcommand: assistant
    assistant_parser = subparsers.add_parser("assistant", help="Run the Swivel Owner Assistant web interface")
    assistant_parser.add_argument("--host", type=str, default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    assistant_parser.add_argument("--port", type=int, default=8010, help="Port to listen on (default: 8010)")

    # Subcommand: demo
    demo_parser = subparsers.add_parser("demo", help="Run the autonomous browser reconciliation demo")
    demo_parser.add_argument("--replay", action="store_true", help="Run in deterministic replay mode")
    demo_parser.add_argument("--live", action="store_true", help="Run in live LLM mode (requires GEMINI_API_KEY)")
    demo_parser.add_argument("--model", type=str, default=os.getenv("SWIVEL_MODEL", "gemini-2.5-flash"))
    demo_parser.add_argument("--ledger", type=str, default=None, help="Path to ledger CSV")
    demo_parser.add_argument("--port-control-tower", type=int, default=8000)
    demo_parser.add_argument("--port-brightline", type=int, default=8001)
    demo_parser.add_argument("--port-tidewater", type=int, default=8002)
    demo_parser.add_argument("--port-pinecrest", type=int, default=8003)

    # Subcommand: intake
    intake_parser = subparsers.add_parser("intake", help="Run the email invoice intake pipeline")
    intake_parser.add_argument("--business", type=str, default=None, help="Business name for live mailbox intake")
    intake_parser.add_argument("--inbox", type=str, default=None, help="Path to inbox directory with .eml files")
    intake_parser.add_argument("--out", type=str, default="intake", help="Output directory")
    intake_parser.add_argument("--ledger", type=str, default=None, help="Path to ledger CSV")
    intake_parser.add_argument("--allowed-domains", type=str, default=None, help="Comma-separated list of approved sender domains")

    # Subcommand: receipt
    receipt_parser = subparsers.add_parser("receipt", help="Run the paper receipt photo intake pipeline")
    receipt_parser.add_argument("target", nargs="?", default=None, help="Path to receipt image file or directory")
    receipt_parser.add_argument("--business", type=str, default=None, help="Business name")
    receipt_parser.add_argument("--out", type=str, default="intake", help="Output directory")
    receipt_parser.add_argument("--ledger", type=str, default=None, help="Path to ledger CSV")

    args, unknown = parser.parse_known_args()

    if not args.subcommand or args.subcommand == "help":
        parser.print_help()
        sys.exit(0)

    if args.subcommand == "version":
        print("Swivel 0.1.0")
        print(f"Data root: {data_root()}")
        print(f"Work root: {work_root()}")
        sys.exit(0)

    elif args.subcommand == "setup":
        from .first_run import main as setup_main
        setup_main()

    elif args.subcommand == "assistant":
        from .assistant.server import run_server
        run_server(host=args.host, port=args.port)

    elif args.subcommand == "demo":
        from .demo import main as demo_main
        # Re-construct sys.argv for demo parser
        demo_argv = [sys.argv[0]]
        if args.replay:
            demo_argv.append("--replay")
        if args.live:
            demo_argv.append("--live")
        if args.model:
            demo_argv.extend(["--model", args.model])
        if args.ledger:
            demo_argv.extend(["--ledger", args.ledger])
        if args.port_control_tower:
            demo_argv.extend(["--port-control-tower", str(args.port_control_tower)])
        if args.port_brightline:
            demo_argv.extend(["--port-brightline", str(args.port_brightline)])
        if args.port_tidewater:
            demo_argv.extend(["--port-tidewater", str(args.port_tidewater)])
        if args.port_pinecrest:
            demo_argv.extend(["--port-pinecrest", str(args.port_pinecrest)])
        demo_argv.extend(unknown)
        sys.argv = demo_argv
        demo_main()

    elif args.subcommand == "intake":
        from .intake.email_intake import main as intake_main
        intake_argv = [sys.argv[0]]
        if args.business:
            intake_argv.extend(["--business", args.business])
        if args.inbox:
            intake_argv.extend(["--inbox", args.inbox])
        if args.out:
            intake_argv.extend(["--out", args.out])
        if args.ledger:
            intake_argv.extend(["--ledger", args.ledger])
        if args.allowed_domains:
            intake_argv.extend(["--allowed-domains", args.allowed_domains])
        intake_argv.extend(unknown)
        sys.argv = intake_argv
        intake_main()

    elif args.subcommand == "receipt":
        from .intake.receipt_intake import main as receipt_main
        receipt_argv = [sys.argv[0]]
        if args.target:
            receipt_argv.append(args.target)
        if args.business:
            receipt_argv.extend(["--business", args.business])
        if args.out:
            receipt_argv.extend(["--out", args.out])
        if args.ledger:
            receipt_argv.extend(["--ledger", args.ledger])
        receipt_argv.extend(unknown)
        sys.argv = receipt_argv
        receipt_main()

if __name__ == "__main__":
    main()
