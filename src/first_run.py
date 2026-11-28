"""Swivel First-Run Setup Wizard: Guided interactive onboarding to connect the books inbox."""
import os
import sys
import json
import imaplib
import getpass
import http.client
from typing import Dict, Any, Optional, Tuple, List

from src.config import load_config, save_config, redacted, config_path
from src.oauth_client import oauth_configured
from src.google_oauth import run_signin, gmail_profile

def sanitize_secret(text: str, *secrets: Optional[str]) -> str:
    """Removes any secret values from error text so passwords and API keys never leak."""
    if not text:
        return ""
    result = str(text)
    for s in secrets:
        if s and len(s) > 3:
            result = result.replace(s, "[REDACTED]")
    return result

def normalize_domains(entries: List[str]) -> List[str]:
    """Normalizes domains/email addresses:
    - strip whitespace
    - lowercase
    - if entry contains '@', keep only the part after the last '@'
    - strip any trailing dot
    - drop empties
    - dedupe preserving order
    """
    seen = set()
    result = []
    for entry in entries:
        if not entry:
            continue
        cleaned = entry.strip().lower()
        if "@" in cleaned:
            cleaned = cleaned.split("@")[-1].strip()
        cleaned = cleaned.rstrip(".")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result

def validate_imap(
    host: str,
    user: str,
    password: str,
    port: int = 993,
    imap_class: Any = None,
) -> int:
    """Connects to IMAP over SSL, authenticates, opens INBOX, and returns message count.
    
    Raises Exception on failure. Guarantees secrets never appear in error messages.
    """
    client_factory = imap_class or imaplib.IMAP4_SSL
    client = None
    try:
        client = client_factory(host, port)
        client.login(user, password)
        status, data = client.select("INBOX", readonly=True)
        if status != "OK" or not data:
            raise RuntimeError(f"Could not open INBOX (status: {status})")
        raw_count = data[0].decode("utf-8", errors="ignore") if isinstance(data[0], bytes) else str(data[0])
        try:
            return int(raw_count.strip())
        except ValueError:
            return 0
    except Exception as exc:
        msg = sanitize_secret(str(exc), password)
        raise RuntimeError(f"IMAP login failed: {msg}") from None
    finally:
        if client:
            try:
                client.logout()
            except Exception:
                pass

def validate_gemini(
    api_key: str,
    model_name: str = "gemini-2.5-flash",
) -> None:
    """Makes a minimal Gemini call through the HTTPS endpoint to verify the API key."""
    if not api_key:
        raise ValueError("Gemini API key is empty.")
    
    conn = None
    try:
        conn = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=10)
        endpoint = f"/v1beta/models/{model_name}:generateContent?key={api_key}"
        payload = json.dumps({
            "contents": [{"parts": [{"text": "ping"}]}],
            "generationConfig": {"temperature": 0.0}
        })
        headers = {"Content-Type": "application/json"}
        conn.request("POST", endpoint, body=payload, headers=headers)
        resp = conn.getresponse()
        raw_body = resp.read().decode("utf-8", errors="ignore")
        if resp.status != 200:
            sanitized = sanitize_secret(raw_body, api_key)
            try:
                err_json = json.loads(sanitized)
                err_msg = err_json.get("error", {}).get("message", f"HTTP {resp.status}")
            except Exception:
                err_msg = f"HTTP {resp.status}"
            raise RuntimeError(err_msg)
    except Exception as exc:
        clean_err = sanitize_secret(str(exc), api_key)
        raise RuntimeError(clean_err) from None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

def prompt_input(prompt_text: str, default: Optional[str] = None) -> str:
    """Reads input with clean prompt, returning default if entered empty."""
    val = input(prompt_text).strip()
    if not val and default is not None:
        return default
    return val

def prompt_secret(prompt_text: str) -> str:
    """Reads sensitive input without echoing to the terminal."""
    if not sys.stdin.isatty():
        sys.stderr.write(prompt_text)
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        return line.strip()
    val = getpass.getpass(prompt_text).strip()
    return val

def run_wizard():
    """Interactive wizard execution logic."""
    print("=" * 70)
    print("  SWIVEL // FIRST-RUN SETUP WIZARD")
    print("  Connect your business inbox in under two minutes")
    print("=" * 70)
    print()

    # Check existing configuration
    existing = load_config()
    if existing:
        red = redacted(existing)
        print("An existing Swivel configuration was found at:")
        print(f"  {config_path()}")
        print()
        print("Current configuration summary:")
        print(f"  - Business Name : {red.get('business_name', '(not set)')}")
        print(f"  - Books Inbox   : {red.get('inbox_email', '(not set)')}")
        print(f"  - Auth Method   : {'Google Sign-In (OAuth)' if existing.get('auth_method') == 'oauth' else 'App Password'}")
        print(f"  - IMAP Host     : {red.get('imap_host', '(not set)')}")
        if existing.get("auth_method") == "oauth":
            print(f"  - OAuth Token   : {red.get('oauth_refresh_token', '(saved)')}")
        else:
            print(f"  - App Password  : {red.get('imap_password')}")
        print(f"  - Gemini API Key: {red.get('gemini_api_key')}")
        existing_domains = existing.get("allowed_domains", [])
        domains_disp = ", ".join(existing_domains) if existing_domains else "(not set)"
        print(f"  - Approved Senders: {domains_disp}")
        print()
        again = prompt_input("Set up again? [y/N]: ", default="n").lower()
        if again not in ("y", "yes"):
            print("Setup cancelled. Existing configuration remains unchanged.")
            return

        print()

    # Step (a): Business name
    print("1. Business Name")
    print("   Used to namespace intake output folders and financial statements.")
    default_biz = existing.get("business_name") if existing else None
    biz_prompt = f"   Business name [{default_biz}]: " if default_biz else "   Business name: "
    business_name = ""
    while not business_name:
        business_name = prompt_input(biz_prompt, default=default_biz)
        if not business_name:
            print("   [!] Business name cannot be blank. Please enter your business name.")

    print()

    # Step (b): Books inbox email address
    print("2. Books Inbox Address")
    print("   The address you'll forward bills to — a free Gmail made for your books works best.")
    default_email = existing.get("inbox_email") if existing else None
    email_prompt = f"   Books inbox email [{default_email}]: " if default_email else "   Books inbox email: "
    inbox_email = ""
    while not inbox_email:
        inbox_email = prompt_input(email_prompt, default=default_email)
        if not inbox_email:
            print("   [!] Inbox email address cannot be blank.")

    print()

    # Step (c): IMAP host
    print("3. IMAP Host")
    print("   Mail server host (press Enter for default).")
    default_host = existing.get("imap_host", "imap.gmail.com") if existing else "imap.gmail.com"
    imap_host = prompt_input(f"   IMAP host [{default_host}]: ", default=default_host)

    print()

    # Step (d): Inbox authentication
    app_password = ""
    oauth_tokens = None
    auth_method = "app_password"

    print("4. Inbox Authentication")
    if not oauth_configured():
        print("   Google sign-in isn't configured in this build yet.")
        print("   Using app password authentication.")
        print("   This is an app password from your Google account security settings,")
        print("   not your normal password; it stays on this machine.")
        while not app_password:
            app_password = prompt_secret("   App password: ")
            if not app_password:
                print("   [!] App password cannot be blank.")
    else:
        print("   [1] Sign in with Google (recommended)")
        print("   [2] App password")
        auth_choice = prompt_input("   Choose authentication method [1]: ", default="1").strip().lower()
        if auth_choice in ("1", "google", "oauth", ""):
            auth_method = "oauth"
            for attempt in range(2):
                try:
                    tokens = run_signin(inbox_email=inbox_email)
                    prof = gmail_profile(tokens["access_token"])
                    prof_email = (prof.get("emailAddress") or "").strip()
                    if prof_email.lower() != inbox_email.strip().lower():
                        print(f"\n[-] Account mismatch: signed in as {prof_email}, but books inbox is {inbox_email}.")
                        if attempt == 0:
                            retry = prompt_input("   Retry Google sign-in? [Y/n]: ", default="y").lower()
                            if retry in ("y", "yes"):
                                continue
                        print("   Google sign-in cancelled due to account mismatch.")
                        sys.exit(1)
                    else:
                        msg_total = prof.get("messagesTotal", 0)
                        print(f"\n[+] Successfully authenticated as {prof_email}! ({msg_total} messages in mailbox)")
                        oauth_tokens = tokens
                        break
                except Exception as exc:
                    print(f"\n[-] Google sign-in failed: {exc}")
                    if attempt == 0:
                        retry = prompt_input("   Retry Google sign-in? [Y/n]: ", default="y").lower()
                        if retry in ("y", "yes"):
                            continue
                    print("   Google sign-in could not be completed.")
                    sys.exit(1)
        else:
            auth_method = "app_password"
            print("   This is an app password from your Google account security settings,")
            print("   not your normal password; it stays on this machine.")
            while not app_password:
                app_password = prompt_secret("   App password: ")
                if not app_password:
                    print("   [!] App password cannot be blank.")

    print()

    # Step (e): Gemini API key
    print("5. Gemini API Key")
    env_key = os.getenv("GEMINI_API_KEY")
    gemini_key = ""
    if env_key:
        print("   Found in environment variable GEMINI_API_KEY. Using environment key.")
        gemini_key = env_key
    else:
        print("   Used for AI document extraction and bookkeeper chat.")
        print("   Get a free key from Google AI Studio: https://aistudio.google.com/")
        default_key = existing.get("gemini_api_key") if existing else ""
        key_prompt = "   Gemini API key (leave blank to skip): "
        gemini_key = prompt_secret(key_prompt)
        if not gemini_key and default_key:
            gemini_key = default_key

    print()

    # Step 6: Approved Senders
    print("6. Approved Senders")
    print("   Swivel only opens mail from senders you approve; everything else is quarantined untouched.")
    raw_senders = []

    print("   Your email address (your forwards come from this address):")
    owner_email = prompt_input("   Owner email: ")
    if owner_email:
        raw_senders.append(owner_email)

    print("   Vendor domains or sender emails (one per line, blank line to finish):")
    while True:
        entry = prompt_input("   Vendor domain / email: ")
        if not entry:
            break
        raw_senders.append(entry)

    allowed_domains = normalize_domains(raw_senders)
    if not allowed_domains and existing.get("allowed_domains"):
        allowed_domains = existing.get("allowed_domains", [])

    print()
    print("-" * 70)
    print("  VERIFYING CREDENTIALS BEFORE SAVING")
    print("-" * 70)

    # Validation: Mailbox Check
    if auth_method == "app_password":
        print(f"[*] Connecting to {inbox_email} on {imap_host}...")
        try:
            msg_count = validate_imap(imap_host, inbox_email, app_password)
            print(f"[+] Successfully connected to books inbox! ({msg_count} message(s) in INBOX)")
        except Exception as exc:
            clean_err = sanitize_secret(str(exc), app_password)
            print(f"\n[-] Could not connect to books inbox:\n    {clean_err}\n")
            print("    Likely causes:")
            print("    1. 2-Step Verification is not turned on in your Google Account.")
            print("    2. The app password was mistyped or revoked (make sure to use a 16-character")
            print("       App Password from myaccount.google.com/apppasswords, not your standard login).")
            print("    3. IMAP access is disabled in Gmail Settings > Forwarding and POP/IMAP > Enable IMAP.")
            print("\nPlease check these settings and re-run: swivel setup")
            sys.exit(1)
    else:
        print("[+] Books inbox verified via Google Sign-In.")

    # Validation: Model Check
    if gemini_key:
        print("[*] Verifying Gemini API connection...")
        try:
            validate_gemini(gemini_key)
            print("[+] Gemini API key verified successfully!")
        except Exception as exc:
            clean_err = sanitize_secret(str(exc), gemini_key)
            print(f"\n[-] Gemini API verification failed: {clean_err}")
            save_anyway = prompt_input("Save anyway? [y/N]: ", default="n").lower()
            if save_anyway not in ("y", "yes"):
                print("Setup cancelled without saving. Please check your Gemini API key and re-run: swivel setup")
                sys.exit(1)

    # Save Configuration
    cfg: Dict[str, Any] = {
        "business_name": business_name,
        "inbox_email": inbox_email,
        "auth_method": auth_method,
        "imap_host": imap_host,
        "imap_user": inbox_email,
        "gemini_api_key": gemini_key,
        "allowed_domains": allowed_domains,
    }
    if auth_method == "oauth" and oauth_tokens:
        cfg["oauth_refresh_token"] = oauth_tokens.get("refresh_token", "")
        cfg["imap_password"] = ""
    else:
        cfg["imap_password"] = app_password

    saved_path = save_config(cfg)
    red_summary = redacted(cfg)
    domains_summary = ", ".join(cfg.get("allowed_domains", [])) if cfg.get("allowed_domains") else "(not set)"

    print()
    print("=" * 70)
    print("  SETUP COMPLETE — CONFIGURATION SAVED")
    print("=" * 70)
    print(f"Saved configuration to: {saved_path}")
    print()
    print("Configured settings:")
    print(f"  - Business Name   : {red_summary['business_name']}")
    print(f"  - Books Inbox     : {red_summary['inbox_email']}")
    print(f"  - Auth Method     : {'Google Sign-In (OAuth)' if cfg.get('auth_method') == 'oauth' else 'App Password'}")
    print(f"  - IMAP Host       : {red_summary['imap_host']}")
    if cfg.get("auth_method") == "oauth":
        print(f"  - OAuth Token     : {red_summary.get('oauth_refresh_token')}")
    else:
        print(f"  - App Password    : {red_summary['imap_password']}")
    print(f"  - Gemini API Key  : {red_summary['gemini_api_key']}")
    print(f"  - Approved Senders: {domains_summary}")
    print()
    print("Next steps:")
    print("  1. Ingest bills from your inbox:")
    print("     swivel intake")
    print()
    print("  2. Open your Owner Assistant chat:")
    print("     swivel assistant")
    print("=" * 70)

def main():
    """Main entrypoint handling Ctrl-C and EOF gracefully without tracebacks."""
    try:
        run_wizard()
    except (KeyboardInterrupt, EOFError):
        print("\n\nSetup cancelled. Nothing was saved.")
        sys.exit(0)

if __name__ == "__main__":
    main()
