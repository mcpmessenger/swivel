"""Swivel IMAP Fetcher: Mirrors live mailbox messages to disk as .eml files under intake_spool/<business>/."""
import os
import re
import email
import email.policy
import imaplib
import argparse
from typing import Dict, Any, List, Optional

class IMAPFetcher:
    """Connects to IMAP over SSL and mirrors unmirrored messages to local disk spool."""

    def __init__(
        self,
        host: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        port: int = 993,
        spool_base: str = "intake_spool",
        imap_class: Any = None,
    ):
        from src.config import load_config
        cfg = load_config()

        self.host = host or os.getenv("SWIVEL_IMAP_HOST") or cfg.get("imap_host")
        self.user = user or os.getenv("SWIVEL_IMAP_USER") or cfg.get("imap_user") or cfg.get("inbox_email")
        self.password = password or os.getenv("SWIVEL_IMAP_PASSWORD") or cfg.get("imap_password")
        self.port = port
        self.spool_base = spool_base
        self.imap_class = imap_class or imaplib.IMAP4_SSL

        # Validate credentials strictly
        self._validate_credentials()

    def _validate_credentials(self):
        """Fails with clear error if any required credential environment variable is missing."""
        missing = []
        if not self.host:
            missing.append("SWIVEL_IMAP_HOST")
        if not self.user:
            missing.append("SWIVEL_IMAP_USER")
        if not self.password:
            missing.append("SWIVEL_IMAP_PASSWORD")

        if missing:
            raise ValueError(
                f"Missing required IMAP credential environment variable(s): {', '.join(missing)}. "
                "Ensure SWIVEL_IMAP_HOST, SWIVEL_IMAP_USER, and SWIVEL_IMAP_PASSWORD are set."
            )

    def fetch(self, business: str) -> Dict[str, Any]:
        """
        Connects over SSL, searches INBOX, and mirrors any unmirrored messages to intake_spool/<business>/.
        Never duplicates messages across runs.
        """
        if not business or not business.strip():
            raise ValueError("Business name must be specified for IMAP fetch.")

        clean_business = re.sub(r"[^\w.-]", "_", business.strip())
        spool_dir = os.path.join(self.spool_base, clean_business)
        os.makedirs(spool_dir, exist_ok=True)

        # Connect to IMAP server over SSL
        client = self.imap_class(self.host, self.port)
        try:
            client.login(self.user, self.password)
            client.select("INBOX", readonly=True)

            # Search all message UIDs
            status, data = client.uid("search", None, "ALL")
            if status != "OK" or not data or not data[0]:
                print(f"[i] No messages found in INBOX for business '{clean_business}'.")
                return {
                    "business": clean_business,
                    "spool_dir": spool_dir,
                    "mirrored_count": 0,
                    "total_messages": 0,
                    "saved_files": [],
                }

            uids = data[0].split()
            mirrored_count = 0
            saved_files: List[str] = []

            for uid in uids:
                uid_str = uid.decode("utf-8", errors="ignore") if isinstance(uid, bytes) else str(uid)
                status, msg_data = client.uid("fetch", uid, "(RFC822)")
                if status != "OK" or not msg_data:
                    continue

                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2:
                        raw_bytes = part[1]
                        break

                if not raw_bytes:
                    continue

                # Parse message header to obtain Message-ID
                msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
                msg_id = str(msg.get("Message-ID", "")).strip("<>").strip()

                if msg_id:
                    safe_id = re.sub(r"[^\w.-]", "_", msg_id)[:80]
                    filename = f"msg_{safe_id}.eml"
                else:
                    filename = f"msg_uid_{uid_str}.eml"

                filepath = os.path.join(spool_dir, filename)

                # Deduplication check: if file already exists, skip
                if os.path.exists(filepath):
                    continue

                with open(filepath, "wb") as f:
                    f.write(raw_bytes)

                mirrored_count += 1
                saved_files.append(filepath)

            print(f"[+] Mirrored {mirrored_count} new message(s) for business '{clean_business}' to {spool_dir}")
            return {
                "business": clean_business,
                "spool_dir": spool_dir,
                "mirrored_count": mirrored_count,
                "total_messages": len(uids),
                "saved_files": saved_files,
            }

        finally:
            try:
                client.close()
            except Exception:
                pass
            try:
                client.logout()
            except Exception:
                pass

def main():
    parser = argparse.ArgumentParser(description="Swivel Live IMAP Mailbox Fetcher")
    parser.add_argument("--business", type=str, required=True, help="Business name namespace for message spooling")
    parser.add_argument("--spool-dir", type=str, default="intake_spool", help="Base directory for message spooling")
    args = parser.parse_args()

    try:
        fetcher = IMAPFetcher(spool_base=args.spool_dir)
        res = fetcher.fetch(args.business)
        print(f"[*] Fetch completed: {res['mirrored_count']} new message(s) mirrored in {res['spool_dir']}.")
    except Exception as e:
        print(f"[!] IMAP Fetch error: {e}")
        exit(1)

if __name__ == "__main__":
    main()
