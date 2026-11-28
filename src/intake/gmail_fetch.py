"""Swivel Gmail API Fetcher: Mirrors live mailbox messages to disk as .eml files via Gmail REST API."""
import os
import re
import json
import base64
import email
import email.policy
import urllib.parse
import argparse
from typing import Dict, Any, List, Optional

from src.google_oauth import (
    fetch_access_token,
    default_http_transport,
    HttpTransport,
)
from src.oauth_client import client_credentials
from src.config import load_config


class GmailAPIFetcher:
    """Fetches messages via the Gmail REST API (read-only) and mirrors to local disk spool."""

    def __init__(
        self,
        refresh_token: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        spool_base: str = "intake_spool",
        transport: Optional[HttpTransport] = None,
    ):
        cfg = load_config()
        self.refresh_token = refresh_token or os.getenv("SWIVEL_OAUTH_REFRESH_TOKEN") or cfg.get("oauth_refresh_token")

        cid, csec = client_credentials()
        self.client_id = client_id or cid
        self.client_secret = client_secret or csec

        self.spool_base = spool_base
        self.transport = transport or default_http_transport

        # Validate credentials strictly
        self._validate_credentials()

    def _validate_credentials(self) -> None:
        """Fails with clear error if required OAuth configuration is missing."""
        missing = []
        if not self.client_id:
            missing.append("OAuth Client ID")
        if not self.client_secret:
            missing.append("OAuth Client Secret")
        if not self.refresh_token:
            missing.append("OAuth Refresh Token (run 'swivel setup' or set SWIVEL_OAUTH_REFRESH_TOKEN)")

        if missing:
            raise ValueError(
                f"Missing required OAuth credential(s): {', '.join(missing)}. "
                "Ensure client credentials and refresh token are set."
            )

    def fetch(self, business: str) -> Dict[str, Any]:
        """Fetches all INBOX messages via Gmail API and mirrors unmirrored messages to intake_spool/<business>/."""
        if not business or not business.strip():
            raise ValueError("Business name must be specified for Gmail fetch.")

        clean_business = re.sub(r"[^\w.-]", "_", business.strip())
        spool_dir = os.path.join(self.spool_base, clean_business)
        os.makedirs(spool_dir, exist_ok=True)

        # Exchange refresh token for fresh short-lived access token
        token_info = fetch_access_token(
            client_id=self.client_id,
            client_secret=self.client_secret,
            refresh_token=self.refresh_token,
            transport=self.transport,
        )
        access_token = token_info.get("access_token")
        if not access_token:
            raise RuntimeError("OAuth token refresh returned no access token.")

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }

        # List all message IDs in INBOX
        message_refs: List[Dict[str, str]] = []
        page_token = None

        while True:
            params = {"q": "in:inbox"}
            if page_token:
                params["pageToken"] = page_token
            query_str = urllib.parse.urlencode(params)
            url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages?{query_str}"

            status, _, content = self.transport("GET", url, headers, None)
            try:
                data = json.loads(content.decode("utf-8", errors="ignore"))
            except Exception:
                data = {}

            if status != 200:
                err_msg = data.get("error", {}).get("message") if isinstance(data.get("error"), dict) else data.get("error") or f"HTTP {status}"
                raise RuntimeError(f"Gmail message listing failed ({err_msg})")

            msgs = data.get("messages", [])
            message_refs.extend(msgs)

            page_token = data.get("nextPageToken")
            if not page_token:
                break

        if not message_refs:
            print(f"[i] No messages found in INBOX for business '{clean_business}'.")
            return {
                "business": clean_business,
                "spool_dir": spool_dir,
                "mirrored_count": 0,
                "total_messages": 0,
                "saved_files": [],
            }

        mirrored_count = 0
        saved_files: List[str] = []

        for ref in message_refs:
            msg_id = ref["id"]
            fetch_url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{urllib.parse.quote(msg_id)}?format=raw"
            status, _, content = self.transport("GET", fetch_url, headers, None)
            if status != 200:
                continue

            try:
                msg_data = json.loads(content.decode("utf-8", errors="ignore"))
            except Exception:
                continue

            raw_b64 = msg_data.get("raw", "")
            if not raw_b64:
                continue

            # Base64url decode with padding fix
            padding = "=" * (-len(raw_b64) % 4)
            raw_bytes = base64.urlsafe_b64decode((raw_b64 + padding).encode("ascii"))

            # Parse message header to obtain Message-ID
            msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
            header_msg_id = str(msg.get("Message-ID", "")).strip("<>").strip()

            if header_msg_id:
                safe_id = re.sub(r"[^\w.-]", "_", header_msg_id)[:80]
                filename = f"msg_{safe_id}.eml"
            else:
                filename = f"msg_{msg_id}.eml"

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
            "total_messages": len(message_refs),
            "saved_files": saved_files,
        }


def main():
    parser = argparse.ArgumentParser(description="Swivel Live Gmail API Mailbox Fetcher")
    parser.add_argument("--business", type=str, required=True, help="Business name namespace for message spooling")
    parser.add_argument("--spool-dir", type=str, default="intake_spool", help="Base directory for message spooling")
    args = parser.parse_args()

    try:
        fetcher = GmailAPIFetcher(spool_base=args.spool_dir)
        res = fetcher.fetch(args.business)
        print(f"[*] Fetch completed: {res['mirrored_count']} new message(s) mirrored in {res['spool_dir']}.")
    except Exception as e:
        print(f"[!] Gmail Fetch error: {e}")
        exit(1)


if __name__ == "__main__":
    main()
