"""Swivel Conversational Onboarding: Interactive in-chat setup engine for unconfigured state."""
import os
import re
from typing import Dict, Any, Optional

from src.config import load_config, save_config
from src.oauth_client import oauth_configured
from src.google_oauth import run_signin, gmail_profile, HttpTransport
from src.first_run import normalize_domains

STEP_BUSINESS_NAME = "business_name"
STEP_INBOX_EMAIL = "inbox_email"
STEP_AUTH = "auth"
STEP_OWNER_EMAIL = "owner_email"
STEP_VENDOR_DOMAINS = "vendor_domains"
STEP_COMPLETE = "complete"

# In-memory tracking of OAuth attempt count per session
_oauth_attempts: Dict[str, int] = {}


def reset_oauth_attempts(email: Optional[str] = None) -> None:
    """Resets the OAuth retry attempt counter."""
    global _oauth_attempts
    if email:
        _oauth_attempts.pop(email.strip().lower(), None)
    else:
        _oauth_attempts.clear()


def get_current_onboarding_step(cfg: Optional[Dict[str, Any]] = None) -> str:
    """Determines current onboarding step from persistent configuration."""
    if cfg is None:
        cfg = load_config()

    if cfg.get("onboarding_complete"):
        return STEP_COMPLETE

    if not cfg.get("business_name"):
        return STEP_BUSINESS_NAME

    if not cfg.get("inbox_email"):
        return STEP_INBOX_EMAIL

    # Check authentication state
    has_auth = bool(
        (cfg.get("auth_method") == "oauth" and cfg.get("oauth_refresh_token"))
        or (cfg.get("auth_method") == "app_password" and cfg.get("imap_password"))
        or cfg.get("oauth_refresh_token")
        or cfg.get("imap_password")
    )
    if not has_auth:
        return STEP_AUTH

    if not cfg.get("owner_email"):
        return STEP_OWNER_EMAIL

    if "allowed_domains" not in cfg:
        return STEP_VENDOR_DOMAINS

    return STEP_COMPLETE


def get_step_prompt(step: str, cfg: Dict[str, Any]) -> str:
    """Returns the user-facing prompt for the given onboarding step."""
    if step == STEP_BUSINESS_NAME:
        return (
            "Welcome to Swivel! Let's get your books connected right here in chat.<br><br>"
            "First, what is your <strong>business name</strong>? "
            "(This will namespace your financial statements and records. You can also run <code>swivel setup</code> in your terminal anytime.)"
        )
    elif step == STEP_INBOX_EMAIL:
        biz = cfg.get("business_name", "your business")
        return (
            f"Great, <strong>{biz}</strong>! Next, what is your <strong>books inbox email address</strong>? "
            "(The dedicated email address where you forward bills and invoices — a free Gmail works best.)"
        )
    elif step == STEP_AUTH:
        inbox = cfg.get("inbox_email", "your books inbox")
        can_oauth = oauth_configured()
        if can_oauth:
            return (
                f"Now let's connect your books inbox (<strong>{inbox}</strong>). "
                "Swivel uses read-only access to download invoices and receipts.<br><br>"
                "<div style='margin: 14px 0;'>"
                "<button id='btn-google-oauth' class='quick-btn' style='background:#4285F4;color:#FFFFFF;border-color:#4285F4;font-weight:600;padding:8px 18px;' onclick='triggerGoogleOAuth()'>🔑 Sign in with Google</button>"
                "</div>"
                "<span style='font-size:12px;color:var(--muted);'>Or <a href='#' onclick=\"triggerQuick('use app password'); return false;\" style='color:var(--sky);'>use an app password instead</a>.</span>"
            )
        else:
            return (
                f"Now let's connect your books inbox (<strong>{inbox}</strong>). "
                "Google Sign-In is not configured in this build. Please enter your 16-character <strong>Google App Password</strong> "
                "(from myaccount.google.com/apppasswords):"
            )
    elif step == STEP_OWNER_EMAIL:
        return (
            "Inbox connected successfully!<br><br>"
            "Now let's configure <strong>approved senders</strong> so Swivel only processes mail from trusted sources.<br><br>"
            "What is your <strong>owner email address</strong>? (The email address you will forward invoices from.)"
        )
    elif step == STEP_VENDOR_DOMAINS:
        return (
            "Got your email address. Now, enter any <strong>vendor domains</strong> you want to approve "
            "(separated by commas, e.g. <code>vendor.com, supplier.org</code>), or type <code>skip</code> if none yet:"
        )
    else:
        inbox = cfg.get("inbox_email", "your inbox")
        return (
            f"🎉 <strong>Onboarding complete!</strong> Swivel is now watching <code>{inbox}</code> for incoming bills.<br><br>"
            f"To get started, forward a bill to <code>{inbox}</code>, then say <strong>\"check my inbox\"</strong>."
        )


def handle_onboarding_message(
    msg: str,
    cfg: Optional[Dict[str, Any]] = None,
    transport: Optional[HttpTransport] = None,
) -> Dict[str, Any]:
    """Processes an incoming chat message during onboarding, advancing state and saving immediately."""
    if cfg is None:
        cfg = load_config()

    clean_msg = msg.strip()
    step = get_current_onboarding_step(cfg)

    # 1. Step: Business Name
    if step == STEP_BUSINESS_NAME:
        if not clean_msg:
            return {"reply": "Please enter your business name to continue.", "step": step}
        # Check if user asked status question or other commands before configuring
        if any(w in clean_msg.lower() for w in ["am i set up", "what's my status", "what do you need", "what does swivel do", "check my inbox", "check inbox", "any new bills"]):
            return {
                "reply": "Swivel is not configured yet. To connect your books inbox, you can answer right here or run 'swivel setup' in your terminal. First: what is your business name?",
                "step": step,
            }

        cfg["onboarding_complete"] = False
        cfg["business_name"] = clean_msg
        save_config(cfg)
        next_step = get_current_onboarding_step(cfg)
        return {"reply": get_step_prompt(next_step, cfg), "step": next_step}

    # 2. Step: Books Inbox Email
    elif step == STEP_INBOX_EMAIL:
        if not clean_msg or "@" not in clean_msg:
            return {
                "reply": "Please enter a valid email address for your books inbox (e.g. <code>books@yourbusiness.com</code>):",
                "step": step,
            }

        cfg["inbox_email"] = clean_msg.lower()
        save_config(cfg)
        next_step = get_current_onboarding_step(cfg)
        return {"reply": get_step_prompt(next_step, cfg), "step": next_step}

    # 3. Step: Auth (App Password typed in chat)
    elif step == STEP_AUTH:
        low = clean_msg.lower()
        if low in ("use app password", "app password", "use an app password", "use an app password instead"):
            return {
                "reply": "Please enter your 16-character Google App Password (it stays strictly on this machine):",
                "step": step,
            }

        if len(clean_msg) < 4:
            return {
                "reply": "Please enter your Google App Password, or click 'Sign in with Google' above.",
                "step": step,
            }

        cfg["auth_method"] = "app_password"
        cfg["imap_password"] = clean_msg
        if not cfg.get("imap_host"):
            cfg["imap_host"] = "imap.gmail.com"
        cfg["imap_user"] = cfg.get("inbox_email")
        save_config(cfg)
        next_step = get_current_onboarding_step(cfg)
        return {"reply": get_step_prompt(next_step, cfg), "step": next_step}

    # 4. Step: Owner Email
    elif step == STEP_OWNER_EMAIL:
        if not clean_msg or "@" not in clean_msg:
            return {
                "reply": "Please enter your valid owner email address (e.g. <code>owner@mybusiness.com</code>):",
                "step": step,
            }

        cfg["owner_email"] = clean_msg.lower()
        save_config(cfg)
        next_step = get_current_onboarding_step(cfg)
        return {"reply": get_step_prompt(next_step, cfg), "step": next_step}

    # 5. Step: Vendor Domains
    elif step == STEP_VENDOR_DOMAINS:
        low = clean_msg.lower()
        vendor_entries = []
        if low not in ("skip", "none", "", "no", "no vendors", "none yet"):
            parts = [p.strip() for p in clean_msg.split(",") if p.strip()]
            vendor_entries.extend(parts)

        owner = cfg.get("owner_email", "")
        raw_list = ([owner] if owner else []) + vendor_entries
        allowed_domains = normalize_domains(raw_list)

        cfg["allowed_domains"] = allowed_domains
        cfg["onboarding_complete"] = True
        save_config(cfg)
        return {"reply": get_step_prompt(STEP_COMPLETE, cfg), "step": STEP_COMPLETE}

    # Already complete
    return {"reply": get_step_prompt(STEP_COMPLETE, cfg), "step": STEP_COMPLETE}


def handle_onboarding_oauth(
    cfg: Optional[Dict[str, Any]] = None,
    transport: Optional[HttpTransport] = None,
    open_browser: bool = True,
    signin_fn: Optional[Any] = None,
) -> Dict[str, Any]:
    """Runs loopback Google OAuth flow for onboarding, enforcing wrong-account check and retry limit."""
    global _oauth_attempts

    if cfg is None:
        cfg = load_config()

    inbox_email = cfg.get("inbox_email")
    if not inbox_email:
        return {
            "success": False,
            "retry_allowed": False,
            "error": "Books inbox email has not been configured yet. Please enter your inbox email first.",
        }

    key = inbox_email.strip().lower()
    attempt = _oauth_attempts.get(key, 0)

    runner = signin_fn or run_signin
    try:
        tokens = runner(
            inbox_email=inbox_email,
            open_browser=open_browser,
            transport=transport,
        )
    except Exception as exc:
        return {
            "success": False,
            "retry_allowed": True,
            "error": f"Google Sign-In could not be completed: {exc}",
        }

    access_tok = tokens.get("access_token")
    if not access_tok:
        return {
            "success": False,
            "retry_allowed": True,
            "error": "Google Sign-In returned no access token. Please try again.",
        }

    try:
        prof = gmail_profile(access_tok, transport=transport)
    except Exception as exc:
        return {
            "success": False,
            "retry_allowed": True,
            "error": f"Could not verify profile for signed-in Google account: {exc}",
        }

    prof_email = (prof.get("emailAddress") or "").strip().lower()

    # Wrong-account guard
    if prof_email != key:
        _oauth_attempts[key] = attempt + 1
        if attempt == 0:
            return {
                "success": False,
                "retry_allowed": True,
                "error": (
                    f"Account mismatch: Signed in as <strong>{prof_email}</strong>, "
                    f"but your books inbox is <strong>{inbox_email}</strong>. "
                    f"Please click 'Sign in with Google' again and choose <strong>{inbox_email}</strong>."
                ),
            }
        else:
            return {
                "success": False,
                "retry_allowed": False,
                "error": (
                    f"Account mismatch: Signed in as <strong>{prof_email}</strong> instead of <strong>{inbox_email}</strong>. "
                    "Google Sign-In stopped. Please ensure you sign in with your books inbox account."
                ),
            }

    # Match confirmed: reset attempts and save tokens
    _oauth_attempts.pop(key, None)
    cfg["auth_method"] = "oauth"
    cfg["oauth_refresh_token"] = tokens.get("refresh_token", "")
    cfg["imap_password"] = ""
    save_config(cfg)

    next_step = get_current_onboarding_step(cfg)
    return {
        "success": True,
        "email": prof_email,
        "reply": get_step_prompt(next_step, cfg),
        "step": next_step,
    }
