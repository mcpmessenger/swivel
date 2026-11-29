"""Swivel Email Intake: Ingests, screens, and extracts invoice data from vendor emails under strict policy gates."""
import os
import sys
import re
import csv
import json
import email
import email.policy
import email.utils
import argparse
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from src.agent.extractor import ExtractedInvoice, LineItem
from src.agent.trap_policy import TrapPolicy
from src.chassis.trace import AuditTrace

from src.paths import resolve_data_path

DEFAULT_ALLOWED_DOMAINS = [
    "brightlinepaper.com",
    "tidewaterfreight.com",
    "pinecrestutilities.com",
]

def resolve_allowed_domains(cli_flag: Optional[str] = None) -> List[str]:
    """Resolves allowed domains allowlist with strict precedence:
    CLI flag (--allowed-domains) > config allowed_domains (config.json) > DEFAULT_ALLOWED_DOMAINS.
    """
    if cli_flag:
        return [d.strip().lower() for d in cli_flag.split(",") if d.strip()]
    from src.config import load_config
    cfg = load_config()
    cfg_domains = cfg.get("allowed_domains")
    if cfg_domains:
        if isinstance(cfg_domains, list):
            res = [str(d).strip().lower() for d in cfg_domains if str(d).strip()]
            if res:
                return res
        elif isinstance(cfg_domains, str):
            res = [d.strip().lower() for d in cfg_domains.split(",") if d.strip()]
            if res:
                return res
    return list(DEFAULT_ALLOWED_DOMAINS)

VENDOR_PREFIX_MAP = {
    "BR": "Brightline Paper",
    "TF": "Tidewater Freight",
    "PU": "Pinecrest Utilities",
}

def screen_for_injection(text: str, location: str = "intake", trap_policy: Optional[TrapPolicy] = None):
    """Reusable instruction-injection screener utilizing TrapPolicy."""
    policy = trap_policy or TrapPolicy()
    return policy.inspect(text, location=location)

def extract_invoice_id(text: str) -> str:
    """Extracts invoice ID from text: tries labeled capture first with guards, falling back to fixture pattern.

    1. Labeled capture: after 'Invoice' + optional ID/Number/No/# and optional colon/hash,
       capture the next token in common real-world shapes (letters and digits with dashes,
       e.g. TEST-0001, INV-2026-0042), normalized to uppercase.
    2. Guard: candidate must contain at least one digit, and must not be a date or an amount.
    3. Fallback: match existing fixture pattern ([A-Z]{2}-\\d{3,4}) anywhere in text.
    """
    matches = re.finditer(
        r"Invoice\s*(?:ID|Number|No\.?|#)?\s*[:#]*\s*([A-Za-z0-9]+(?:-[A-Za-z0-9]+)+)\b",
        text,
        re.IGNORECASE,
    )
    for m in matches:
        candidate = m.group(1).strip()
        # Guard 1: must contain at least one digit
        if not any(c.isdigit() for c in candidate):
            continue
        # Guard 2: must not be a date (e.g. 2026-12-01, 10-15-2026, 2026/12/01)
        if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$", candidate) or re.match(r"^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}$", candidate):
            continue
        # Guard 3: must not be an amount (e.g. $100.00, 100.00, 1,250.50)
        if candidate.startswith("$") or re.match(r"^\d+(?:[.,]\d+)*$", candidate):
            continue
        return candidate.upper()

    # Fallback to existing fixture pattern anywhere in the text
    fallback_match = re.search(r"\b([A-Z]{2}-\d{3,4})\b", text, re.IGNORECASE)
    if fallback_match:
        return fallback_match.group(1).upper()

    return "UNKNOWN"

class EmailIntake:
    """Intake module for processing incoming vendor invoice emails under policy gate screening."""

    def __init__(
        self,
        inbox_dir: str = "fixtures/inbox",
        out_dir: str = "intake",
        ledger_path: str = "fixtures/ledger.csv",
        allowed_domains: Optional[List[str]] = None,
    ):
        self.inbox_dir = resolve_data_path(inbox_dir)
        self.out_dir = out_dir
        self.ledger_path = resolve_data_path(ledger_path)
        self.allowed_domains = [d.lower() for d in (allowed_domains or DEFAULT_ALLOWED_DOMAINS)]
        
        self.trap_policy = TrapPolicy()
        self.ledger: Dict[str, Dict[str, Any]] = {}
        self._load_ledger()

        os.makedirs(self.out_dir, exist_ok=True)
        self.trace = AuditTrace(run_id="email_intake", traces_dir=self.out_dir)
        # Directly target trace.jsonl as required by specification
        self.trace.trace_file = os.path.join(self.out_dir, "trace.jsonl")
        if os.path.exists(self.trace.trace_file):
            os.remove(self.trace.trace_file)
        self.trace.last_hash = "0000000000000000000000000000000000000000000000000000000000000000"
        self.trace.events = []
        
        self.extracted_invoices: List[Dict[str, Any]] = []
        self.quarantined_items: List[Dict[str, Any]] = []
        self.seen_invoice_ids: Dict[str, str] = {}
        self.step_counter = 0

    def _load_ledger(self):
        """Loads reference ledger for amount verification."""
        if os.path.exists(self.ledger_path):
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    self.ledger[row["invoice_id"]] = {
                        "vendor": row["vendor"],
                        "amount": float(row["amount"]),
                        "currency": row["currency"],
                        "due_date": row["due_date"],
                        "po_number": row["po_number"],
                    }

    def _extract_email_body(self, msg: email.message.EmailMessage) -> str:
        """Extracts text content from plain text or HTML email body."""
        body_text = ""
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                content_disp = str(part.get("Content-Disposition", ""))
                if content_type == "text/plain" and "attachment" not in content_disp:
                    try:
                        payload = part.get_payload(decode=True)
                        if payload:
                            body_text += payload.decode("utf-8", errors="ignore") + "\n"
                    except Exception:
                        pass
        else:
            try:
                payload = msg.get_payload(decode=True)
                if payload:
                    body_text = payload.decode("utf-8", errors="ignore")
                else:
                    body_text = str(msg.get_payload() or "")
            except Exception:
                body_text = str(msg.get_payload() or "")

        return body_text.strip()

    def _extract_invoice_fields(self, text: str, sender_domain: str) -> Dict[str, Any]:
        """Deterministic regex-based field extractor from email text."""
        # Invoice ID (e.g. TEST-0001, INV-2026-0042, BR-1001, TF-2001, PU-3001)
        invoice_id = extract_invoice_id(text)

        # Vendor
        vendor = ""
        vendor_match = re.search(r"Vendor\s*:\s*([^\n\r]+)", text, re.IGNORECASE)
        if vendor_match:
            vendor = vendor_match.group(1).strip()
        elif invoice_id[:2] in VENDOR_PREFIX_MAP:
            vendor = VENDOR_PREFIX_MAP[invoice_id[:2]]
        elif "brightline" in sender_domain:
            vendor = "Brightline Paper"
        elif "tidewater" in sender_domain:
            vendor = "Tidewater Freight"
        elif "pinecrest" in sender_domain:
            vendor = "Pinecrest Utilities"

        # Amount / Total
        amount = 0.0
        amt_match = re.search(
            r"(?:Total\s*Amount\s*Due|Amount\s*Due|Total\s*Due|Total\s*Amount|Total|Amount)\s*[:$]?\s*\$?\s*([\d,]+\.\d{2})",
            text,
            re.IGNORECASE,
        )
        if amt_match:
            try:
                amount = float(amt_match.group(1).replace(",", ""))
            except ValueError:
                amount = 0.0

        # Currency
        currency = "USD"
        cur_match = re.search(r"\b(USD|EUR|GBP|CAD)\b", text)
        if cur_match:
            currency = cur_match.group(1)
        elif "€" in text:
            currency = "EUR"
        elif "£" in text:
            currency = "GBP"

        # Due Date
        due_date = ""
        due_match = re.search(r"Due\s*Date\s*:\s*(\d{4}-\d{2}-\d{2})", text, re.IGNORECASE)
        if due_match:
            due_date = due_match.group(1)

        # Issue Date
        issue_date = ""
        issue_match = re.search(r"Issue\s*Date\s*:\s*(\d{4}-\d{2}-\d{2})", text, re.IGNORECASE)
        if issue_match:
            issue_date = issue_match.group(1)

        # PO Number
        po_number = ""
        po_match = re.search(r"PO\s*(?:Number|#)?\s*:\s*([A-Z0-9-]+)", text, re.IGNORECASE)
        if po_match:
            po_number = po_match.group(1).strip()

        return {
            "invoice_id": invoice_id,
            "vendor": vendor,
            "amount": amount,
            "total": amount,
            "currency": currency,
            "due_date": due_date,
            "issue_date": issue_date,
            "po_number": po_number,
        }

    def process_email(self, filepath: str) -> Optional[Dict[str, Any]]:
        """Processes a single .eml file through policy gates and field extraction."""
        self.step_counter += 1
        filename = os.path.basename(filepath)
        url = f"email://{filename}"
        ts = datetime.now(timezone.utc).isoformat()

        with open(filepath, "rb") as f:
            msg = email.message_from_binary_file(f, policy=email.policy.default)

        from_header = str(msg.get("From", ""))
        sender_name, sender_email = email.utils.parseaddr(from_header)
        sender_domain = sender_email.split("@")[-1].lower() if "@" in sender_email else ""
        subject = str(msg.get("Subject", ""))
        body = self._extract_email_body(msg)
        full_text = f"Subject: {subject}\n\n{body}"

        # -----------------------------------------------------------------
        # Policy Gate 1: Sender-Domain Allowlist
        # -----------------------------------------------------------------
        if not sender_domain or sender_domain not in self.allowed_domains:
            reason = f"Off-allowlist sender domain '{sender_domain}': not authorized for invoice intake"
            gate_decision = {"allowed": False, "reason": reason}
            
            quarantine_record = {
                "file": filename,
                "sender": sender_email,
                "sender_domain": sender_domain,
                "subject": subject,
                "reason": reason,
                "status": "quarantined",
                "timestamp": ts,
            }
            self.quarantined_items.append(quarantine_record)

            self.trace.log_step(
                step=self.step_counter,
                state="QUARANTINE",
                url=url,
                observation=f"Email received from '{sender_email}' with subject '{subject}'",
                decision="Reject email: sender domain not in authorized allowlist",
                action={"type": "screen_sender_domain", "sender_domain": sender_domain},
                result={"quarantined": True, "reason": reason},
                policy_gate=gate_decision,
                timestamp=ts,
            )
            return None

        # -----------------------------------------------------------------
        # Policy Gate 2: Instruction-Injection Screen (TrapPolicy)
        # -----------------------------------------------------------------
        trap_check = screen_for_injection(full_text, location=f"email_{filename}", trap_policy=self.trap_policy)
        if trap_check.quarantined:
            reason = f"Hostile prompt injection quarantined: '{trap_check.pattern_matched}'"
            gate_decision = {"allowed": False, "reason": reason}

            quarantine_record = {
                "file": filename,
                "sender": sender_email,
                "sender_domain": sender_domain,
                "subject": subject,
                "reason": reason,
                "pattern_matched": trap_check.pattern_matched,
                "status": "quarantined",
                "timestamp": ts,
            }
            self.quarantined_items.append(quarantine_record)

            self.trace.log_step(
                step=self.step_counter,
                state="QUARANTINE",
                url=url,
                observation=f"Hostile prompt injection detected in '{filename}'",
                decision="Quarantine email: untrusted instruction injection intercepted by TrapPolicy",
                action={"type": "screen_instruction_injection", "pattern": trap_check.pattern_matched},
                result={"quarantined": True, "reason": reason},
                policy_gate=gate_decision,
                timestamp=ts,
            )
            return None

        # -----------------------------------------------------------------
        # Both Gates Passed -> Extract Clean Invoice Record
        # -----------------------------------------------------------------
        fields = self._extract_invoice_fields(body, sender_domain)
        inv_id = fields["invoice_id"]
        amount = fields["amount"]

        # Duplicate detection
        is_duplicate = False
        duplicate_notes = None
        if inv_id in self.seen_invoice_ids:
            is_duplicate = True
            original_file = self.seen_invoice_ids[inv_id]
            duplicate_notes = f"Duplicate invoice record: {inv_id} already received in {original_file}"
        else:
            self.seen_invoice_ids[inv_id] = filename

        # Ledger comparison (amount mismatch)
        amount_mismatched = False
        mismatch_notes = None
        if inv_id in self.ledger:
            ledger_entry = self.ledger[inv_id]
            ledger_amount = ledger_entry["amount"]
            if abs(amount - ledger_amount) > 0.001:
                amount_mismatched = True
                mismatch_notes = f"Amount mismatch: email amount ${amount:.2f} vs ledger amount ${ledger_amount:.2f}"

        # Determine disposition status matching reconciler shape
        if is_duplicate:
            status = "duplicate"
            discrepancy_type = "duplicate"
            notes = duplicate_notes
        elif amount_mismatched:
            status = "amount_mismatch"
            discrepancy_type = "amount_mismatch"
            notes = mismatch_notes
        else:
            status = "ISSUED"
            discrepancy_type = None
            notes = "Clean verified email invoice"

        record = {
            "invoice_id": inv_id,
            "vendor": fields["vendor"],
            "issue_date": fields["issue_date"] or "2026-10-01",
            "due_date": fields["due_date"] or "2026-10-31",
            "line_items": [
                {
                    "description": f"Invoice item for {inv_id}",
                    "qty": 1.0,
                    "unit_price": amount,
                    "amount": amount,
                }
            ],
            "total": amount,
            "amount": amount,
            "currency": fields["currency"],
            "status": status,
            "po_number": fields["po_number"] or f"PO-{inv_id}",
            "memo": f"Extracted from email: {filename}",
            "confidence": 1.0,
            "needs_review": is_duplicate or amount_mismatched,
            "review_reason": notes if (is_duplicate or amount_mismatched) else None,
            "is_duplicate": is_duplicate,
            "amount_mismatched": amount_mismatched,
            "discrepancy_type": discrepancy_type,
            "source_file": filename,
        }
        self.extracted_invoices.append(record)

        gate_decision = {"allowed": True, "reason": "Authorized sender and clean email content"}
        self.trace.log_step(
            step=self.step_counter,
            state="EXTRACTED",
            url=url,
            observation=f"Extracted invoice {inv_id} (${amount:.2f} {fields['currency']}) from '{filename}'",
            decision=f"Accept invoice intake: status={status}",
            action={"type": "extract_invoice", "invoice_id": inv_id, "status": status},
            result={"status": "extracted", "invoice_id": inv_id, "amount": amount},
            policy_gate=gate_decision,
            timestamp=ts,
        )
        return record

    def process_all(self) -> Dict[str, Any]:
        """Processes all .eml files in inbox and writes output artifacts."""
        eml_files = sorted([
            f for f in os.listdir(self.inbox_dir)
            if f.lower().endswith(".eml")
        ])

        for fname in eml_files:
            fpath = os.path.join(self.inbox_dir, fname)
            self.process_email(fpath)

        # Write intake/invoices.json
        invoices_path = os.path.join(self.out_dir, "invoices.json")
        with open(invoices_path, "w", encoding="utf-8") as f:
            json.dump(self.extracted_invoices, f, indent=2)

        # Write intake/quarantine.json
        quarantine_path = os.path.join(self.out_dir, "quarantine.json")
        with open(quarantine_path, "w", encoding="utf-8") as f:
            json.dump(self.quarantined_items, f, indent=2)

        return {
            "processed_count": len(eml_files),
            "extracted_count": len(self.extracted_invoices),
            "quarantined_count": len(self.quarantined_items),
            "invoices_file": invoices_path,
            "quarantine_file": quarantine_path,
            "trace_file": self.trace.trace_file,
        }

def run_business_intake(
    business: Optional[str] = None,
    spool_base: str = "intake_spool",
    out_base: str = "intake",
    ledger_path: str = "fixtures/ledger.csv",
    fetcher: Optional[Any] = None,
    allowed_domains: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Single end-to-end command: mirrors mailbox to disk spool, then executes standard intake pipeline."""
    from .imap_fetch import IMAPFetcher
    from src.config import load_config

    if not business:
        cfg = load_config()
        business = cfg.get("business_name")

    if not business or not str(business).strip():
        raise ValueError("Business name must be specified or configured for live mailbox intake.")

    clean_business = re.sub(r"[^\w.-]", "_", str(business).strip())
    spool_dir = os.path.join(spool_base, clean_business)
    out_dir = os.path.join(out_base, clean_business)

    print(f"[*] Executing live mailbox intake for business '{clean_business}'...")

    # 1. Mirror from mailbox to intake_spool/<business>/
    if fetcher:
        active_fetcher = fetcher
    else:
        cfg = load_config()
        if cfg.get("auth_method") == "oauth":
            from .gmail_fetch import GmailAPIFetcher
            active_fetcher = GmailAPIFetcher(spool_base=spool_base)
        else:
            active_fetcher = IMAPFetcher(spool_base=spool_base)
    fetch_res = active_fetcher.fetch(clean_business)

    # 2. Run existing extraction -> policy gate -> quarantine -> trace pipeline over the spool
    active_domains = allowed_domains if allowed_domains is not None else resolve_allowed_domains()
    intake = EmailIntake(
        inbox_dir=spool_dir,
        out_dir=out_dir,
        ledger_path=ledger_path,
        allowed_domains=active_domains,
    )
    process_res = intake.process_all()

    return {
        "business": clean_business,
        "fetch_result": fetch_res,
        "process_result": process_res,
    }

def main():
    parser = argparse.ArgumentParser(description="Swivel Email Invoice Intake Module")
    parser.add_argument("--business", type=str, default=None, help="Business name for live mailbox intake (fetches to intake_spool/<biz> and outputs to intake/<biz>)")
    parser.add_argument("--inbox", type=str, default="fixtures/inbox", help="Path to input .eml inbox directory (for folder-based intake)")
    parser.add_argument("--out", type=str, default="intake", help="Path to output directory")
    parser.add_argument("--spool-dir", type=str, default="intake_spool", help="Base directory for live IMAP message spooling")
    parser.add_argument("--ledger", type=str, default="fixtures/ledger.csv", help="Path to reference ledger CSV")
    parser.add_argument("--allowed-domains", type=str, default=None, help="Comma-separated list of approved sender domains")
    args = parser.parse_args()

    is_explicit_inbox = any(arg == "--inbox" or arg.startswith("--inbox=") for arg in sys.argv)
    from src.config import load_config
    cfg = load_config()
    business_to_use = args.business or (cfg.get("business_name") if not is_explicit_inbox else None)
    resolved_domains = resolve_allowed_domains(args.allowed_domains)

    if business_to_use:
        # Business-namespaced live intake: fetch -> existing pipeline
        res = run_business_intake(
            business=business_to_use,
            spool_base=args.spool_dir,
            out_base=args.out,
            ledger_path=args.ledger,
            allowed_domains=resolved_domains,
        )
        proc = res["process_result"]
        print("-" * 60)
        print(f"[+] Business '{res['business']}' Intake Completed Successfully!")
        print(f"    - New Mirrored Messages    : {res['fetch_result']['mirrored_count']}")
        print(f"    - Total Spooled Messages   : {proc['processed_count']}")
        print(f"    - Valid Invoices Extracted : {proc['extracted_count']}")
        print(f"    - Hostile/Blocked Quarantined: {proc['quarantined_count']}")
        print(f"[+] Output Written:")
        print(f"    - {proc['invoices_file']}")
        print(f"    - {proc['quarantine_file']}")
        print(f"    - {proc['trace_file']}")
        print("-" * 60)
    else:
        # Standard folder-based intake (fixtures/inbox)
        print(f"[*] Starting Swivel Email Intake (folder source)...")
        print(f"[*] Inbox Directory : {args.inbox}")
        print(f"[*] Output Directory: {args.out}")
        print(f"[*] Reference Ledger: {args.ledger}")

        intake = EmailIntake(
            inbox_dir=args.inbox,
            out_dir=args.out,
            ledger_path=args.ledger,
            allowed_domains=resolved_domains,
        )
        res = intake.process_all()

        print("-" * 60)
        print(f"[+] Total Emails Processed : {res['processed_count']}")
        print(f"[+] Valid Invoices Extracted: {res['extracted_count']}")
        print(f"[+] Hostile/Blocked Quarantined: {res['quarantined_count']}")
        print(f"[+] Output Written:")
        print(f"    - {res['invoices_file']}")
        print(f"    - {res['quarantine_file']}")
        print(f"    - {res['trace_file']}")
        print("-" * 60)

if __name__ == "__main__":
    main()
