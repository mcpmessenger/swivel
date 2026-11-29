"""Swivel Owner Assistant Status: Deterministic inspection of setup and books state."""
import os
import re
import json
from typing import Dict, Any, Optional

from src.config import load_config
from .books import Books, get_books


def get_status(
    books: Optional[Books] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Returns Swivel's configuration and books status without model involvement.
    
    Never exposes credentials, refresh tokens, passwords, or API keys.
    """
    cfg = config if config is not None else load_config()

    business_name = cfg.get("business_name") or None
    inbox_email = cfg.get("inbox_email") or None
    auth_method = cfg.get("auth_method") or None

    onboarding_complete = cfg.get("onboarding_complete")
    if onboarding_complete is not None:
        configured = bool(onboarding_complete)
    else:
        configured = bool(business_name and inbox_email)

    # API key presence: bool only, never return the actual key
    gemini_key = os.getenv("GEMINI_API_KEY") or cfg.get("gemini_api_key")
    gemini_key_present = bool(gemini_key and str(gemini_key).strip())

    # Spool / intake counts for configured business
    extracted = 0
    quarantined = 0
    spooled = 0

    if business_name:
        clean_biz = re.sub(r"[^\w.-]", "_", str(business_name).strip())
        out_dir = os.path.join("intake", clean_biz)
        spool_dir = os.path.join("intake_spool", clean_biz)

        invoices_path = os.path.join(out_dir, "invoices.json")
        if os.path.exists(invoices_path):
            try:
                with open(invoices_path, "r", encoding="utf-8") as f:
                    invs = json.load(f)
                    if isinstance(invs, list):
                        extracted = len(invs)
            except Exception:
                pass

        quarantine_path = os.path.join(out_dir, "quarantine.json")
        if os.path.exists(quarantine_path):
            try:
                with open(quarantine_path, "r", encoding="utf-8") as f:
                    quars = json.load(f)
                    if isinstance(quars, list):
                        quarantined = len(quars)
            except Exception:
                pass

        if os.path.exists(spool_dir):
            try:
                spooled = len([
                    f for f in os.listdir(spool_dir)
                    if f.lower().endswith(".eml")
                ])
            except Exception:
                pass

    # Books inspection
    b = books or get_books()
    ledger_count = len(b.ledger)
    intake_count = len(b.intake_records)
    unique_invoices = set(b.ledger.keys()) | set(b.intake_records.keys())
    invoice_count = len(unique_invoices)
    books_data_present = invoice_count > 0

    return {
        "configured": configured,
        "business_name": business_name,
        "inbox_email": inbox_email,
        "auth_method": auth_method,
        "gemini_key_present": gemini_key_present,
        "spool_counts": {
            "extracted": extracted,
            "quarantined": quarantined,
            "spooled": spooled,
        },
        "books_data_present": books_data_present,
        "invoice_count": invoice_count,
    }


def compute_greeting(status: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> str:
    """Computes instant server-side assistant greeting based on status (unconfigured / configured no data / with data)."""
    if not status.get("configured") and not status.get("books_data_present"):
        from .onboarding import get_current_onboarding_step, get_step_prompt
        cfg = config if config is not None else load_config()
        step = get_current_onboarding_step(cfg)
        return get_step_prompt(step, cfg)

    if not status.get("books_data_present"):
        inbox = status.get("inbox_email") or "your books inbox"
        return (
            f"Hello! I am connected to <strong>{inbox}</strong>, but I don't have any bills in your books yet.<br><br>"
            "Here are three ways to get bills in:<br>"
            f"1. <strong>Forward</strong> vendor invoices to <code>{inbox}</code><br>"
            "2. Say <strong>\"check my inbox\"</strong> to fetch new mail<br>"
            "3. Scan paper receipts with <code>swivel receipt &lt;photo&gt;</code>"
        )

    return (
        "Hello! I am your <strong>Swivel Books Assistant</strong>. "
        "I answer questions directly from your verified accounting ledger, audit findings, and paper receipts.<br><br>"
        "Here are three questions you can ask:<br>"
        "• <em>\"What was our total spend in October?\"</em><br>"
        "• <em>\"Show me the problems\"</em> (or ask about specific invoices like <span class=\"cite-tag\" data-invoice=\"PU-3018\" role=\"button\" tabindex=\"0\">PU-3018</span>)<br>"
        "• <em>\"What do we still owe?\"</em>"
    )
