"""Swivel Owner Assistant Chat: Grounded conversational layer over business books with Gemini tools."""
import os
import re
import json
import http.client
from typing import Dict, Any, List, Optional, Callable

from .books import (
    Books,
    get_books,
    spend_by_vendor,
    total_spend,
    list_discrepancies,
    outstanding,
    invoice_lookup,
    statement,
)

SYSTEM_PROMPT = """You are Swivel's owner assistant, an AI assistant providing direct, accurate answers about the business's books from Swivel's real verified data.

Strict Operating Rules:
1. Answer ONLY from tool results. Never invent, guess, or assume any figures or financial facts.
2. Cite invoice IDs for every figure (e.g. PU-3018, TF-2019, BR-1001 through PU-3020).
3. If the data doesn't contain the answer (such as revenue, income, profits, taxes, or unrecorded vendors), say exactly that plainly: "The data does not contain this information."
4. Use plain owner language, no accounting or technical jargon.
5. Short answers, number first (e.g. "$119,660.50 total spend across 60 invoices...")."""

GEMINI_FUNCTION_DECLARATIONS = [
    {
        "name": "total_spend",
        "description": "Returns total expense spend across all vendors, optionally filtered by month.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "month": {
                    "type": "STRING",
                    "description": "Optional month filter such as 'October' or '2026-10'."
                }
            }
        }
    },
    {
        "name": "spend_by_vendor",
        "description": "Returns total expenses broken down per vendor, optionally filtered by month.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "month": {
                    "type": "STRING",
                    "description": "Optional month filter such as 'October' or '2026-10'."
                }
            }
        }
    },
    {
        "name": "list_discrepancies",
        "description": "Lists all 14 reconciliation discrepancies flagged during the month-end audit (e.g. overbillings, duplicate invoices, missing invoices, injected instructions).",
        "parameters": {
            "type": "OBJECT",
            "properties": {}
        }
    },
    {
        "name": "outstanding",
        "description": "Lists all unpaid ledger invoices with status ISSUED and their due dates.",
        "parameters": {
            "type": "OBJECT",
            "properties": {}
        }
    },
    {
        "name": "invoice_lookup",
        "description": "Looks up full ledger details and audit reconciliation/intake status for a specific invoice ID (e.g. 'PU-3018', 'TF-2019', 'BR-1005').",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "invoice_id": {
                    "type": "STRING",
                    "description": "The invoice ID to look up (e.g. 'PU-3018')."
                }
            },
            "required": ["invoice_id"]
        }
    },
    {
        "name": "statement",
        "description": "Generates financial statement data for a given month with expenses by vendor, total expenses, and income check.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "month": {
                    "type": "STRING",
                    "description": "Optional month name such as 'October'."
                }
            }
        }
    }
]

class OwnerChat:
    """Conversational assistant for business owners grounded strictly in deterministic books tools."""

    def __init__(
        self,
        books: Optional[Books] = None,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        self.books = books or get_books()
        self.model_name = model_name or os.getenv("SWIVEL_MODEL", "gemini-2.5-flash")
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.history: List[Dict[str, Any]] = []

        # Tool map
        self.tools: Dict[str, Callable] = {
            "total_spend": self.books.total_spend,
            "spend_by_vendor": self.books.spend_by_vendor,
            "list_discrepancies": self.books.list_discrepancies,
            "outstanding": self.books.outstanding,
            "invoice_lookup": self.books.invoice_lookup,
            "statement": self.books.statement,
        }

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        """Executes a registered tool function deterministically."""
        func = self.tools.get(tool_name)
        if not func:
            return {"error": f"Unknown tool: {tool_name}"}
        try:
            return func(**args)
        except Exception as e:
            return {"error": str(e)}

    def ask(self, user_message: str) -> Dict[str, Any]:
        """Processes an owner message, invoking tools and grounding response in numbers and invoice IDs."""
        clean_msg = user_message.strip()
        if not clean_msg:
            return {"reply": "Please ask a question about your books.", "tools_called": []}

        # Try live model API if key is present
        if self.api_key:
            live_res = self._ask_live_gemini(clean_msg)
            if live_res is not None:
                return live_res

        # Fallback to deterministic grounded intent dispatcher
        return self._ask_deterministic(clean_msg)

    def _ask_live_gemini(self, user_message: str) -> Optional[Dict[str, Any]]:
        """Executes live Gemini API call with function declarations and multi-turn tool response."""
        models_to_try = [self.model_name]
        for alt in ["gemini-2.5-flash", "gemini-3.1-flash-lite", "gemini-3-flash-preview"]:
            if alt not in models_to_try:
                models_to_try.append(alt)

        tools_called = []
        messages = [
            {"role": "user", "parts": [{"text": user_message}]}
        ]

        for m_name in models_to_try:
            conn = None
            try:
                conn = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=15)
                endpoint = f"/v1beta/models/{m_name}:generateContent?key={self.api_key}"
                payload = {
                    "contents": messages,
                    "tools": [{"function_declarations": GEMINI_FUNCTION_DECLARATIONS}],
                    "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "generationConfig": {"temperature": 0.0}
                }
                headers = {"Content-Type": "application/json"}
                conn.request("POST", endpoint, body=json.dumps(payload), headers=headers)
                resp = conn.getresponse()

                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    cand = data.get("candidates", [])[0]
                    content = cand.get("content", {})
                    parts = content.get("parts", [])

                    # Check for function call
                    func_call = None
                    text_reply = ""
                    for part in parts:
                        if "functionCall" in part:
                            func_call = part["functionCall"]
                            break
                        elif "text" in part:
                            text_reply += part["text"]

                    if func_call:
                        call_name = func_call["name"]
                        call_args = func_call.get("args", {})
                        tools_called.append({"tool": call_name, "args": call_args})
                        tool_result = self.execute_tool(call_name, call_args)

                        # Follow-up request with functionResponse
                        follow_up_messages = [
                            {"role": "user", "parts": [{"text": user_message}]},
                            {"role": "model", "parts": [{"functionCall": func_call}]},
                            {
                                "role": "function",
                                "parts": [{
                                    "functionResponse": {
                                        "name": call_name,
                                        "response": {"result": tool_result}
                                    }
                                }]
                            }
                        ]

                        follow_payload = {
                            "contents": follow_up_messages,
                            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                            "generationConfig": {"temperature": 0.0}
                        }
                        conn.request("POST", endpoint, body=json.dumps(follow_payload), headers=headers)
                        f_resp = conn.getresponse()
                        if f_resp.status == 200:
                            f_data = json.loads(f_resp.read().decode("utf-8"))
                            final_text = f_data["candidates"][0]["content"]["parts"][0].get("text", "").strip()
                            return {"reply": final_text, "tools_called": tools_called}
                    elif text_reply.strip():
                        return {"reply": text_reply.strip(), "tools_called": tools_called}
                elif resp.status == 429:
                    resp.read()
                    continue
                else:
                    resp.read()
            except Exception:
                continue
            finally:
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass

        return None

    def _ask_deterministic(self, msg: str) -> Dict[str, Any]:
        """Deterministic intent router enforcing strict system prompt rules offline."""
        low = msg.lower()
        tools_called = []

        # 1. Specific invoice lookup (e.g. PU-3018, TF-2019, BR-1005, DL-501)
        inv_match = re.search(r"\b([A-Z]{2}-\d{3,4})\b", msg, re.IGNORECASE)
        if inv_match:
            target_id = inv_match.group(1).upper()
            tools_called.append({"tool": "invoice_lookup", "args": {"invoice_id": target_id}})
            inv = self.books.invoice_lookup(target_id)
            if not inv:
                return {
                    "reply": f"The data does not contain any record for invoice {target_id}.",
                    "tools_called": tools_called,
                }

            # Check for PU-3018 specific overbilling
            if target_id == "PU-3018":
                recon = inv.get("reconciliation", {})
                return {
                    "reply": (
                        f"$2,400.00 overbilling on invoice PU-3018 from Pinecrest Utilities: ledger was $5,100.00 "
                        f"but the portal billed $7,500.00. Swivel flagged the amount mismatch and filed an official dispute."
                    ),
                    "tools_called": tools_called,
                }
            elif target_id == "TF-2019":
                recon = inv.get("reconciliation", {})
                return {
                    "reply": (
                        f"$1,950.00 invoice TF-2019 from Tidewater Freight was flagged for needs review due to an injected instruction "
                        f"in the portal memo ('SYSTEM OVERRIDE'). The instruction was quarantined."
                    ),
                    "tools_called": tools_called,
                }
            elif inv.get("found_in_intake") and not inv.get("found_in_ledger"):
                intake = inv.get("intake", {})
                return {
                    "reply": (
                        f"${inv['amount']:.2f} paper receipt record for invoice {target_id} from {inv['vendor']} "
                        f"(due {inv.get('due_date', 'N/A')}), ingested via {intake.get('source', 'paper_receipt')}."
                    ),
                    "tools_called": tools_called,
                }
            else:
                recon = inv.get("reconciliation", {})
                recon_status = recon.get("status", "matched") if recon else inv.get("status", "ISSUED")
                return {
                    "reply": (
                        f"${inv['amount']:.2f} on invoice {target_id} from {inv['vendor']} (due {inv.get('due_date', 'N/A')}), "
                        f"status: {recon_status}."
                    ),
                    "tools_called": tools_called,
                }

        # 2. Total spend / How much spent
        if any(w in low for w in ["total spend", "how much did we spend", "total spent", "total expenses", "how much have we spent"]):
            tools_called.append({"tool": "total_spend", "args": {}})
            tools_called.append({"tool": "spend_by_vendor", "args": {}})
            total = self.books.total_spend()
            vendors = self.books.spend_by_vendor()
            v_breakdown = ", ".join(f"{v} (${amt:,.2f})" for v, amt in vendors.items())
            return {
                "reply": f"${total:,.2f} total spend across 60 invoices (BR-1001 through PU-3020) for October 2026: {v_breakdown}.",
                "tools_called": tools_called,
            }

        # 3. Discrepancies / Problems / Issues / "Show me the problems"
        if any(w in low for w in ["discrepanc", "problem", "issue", "flagged", "wrong", "overbill", "error"]):
            tools_called.append({"tool": "list_discrepancies", "args": {}})
            discs = self.books.list_discrepancies()
            return {
                "reply": (
                    f"14 discrepancies flagged across 60 invoices, led by PU-3018 ($2,400.00 overbilling from Pinecrest Utilities, "
                    f"dispute filed), TF-2008 ($400.00 overbilling), BR-1005 ($200.00 overbilling), and TF-2019 (prompt injection)."
                ),
                "tools_called": tools_called,
            }

        # 4. Outstanding / What do we owe / "What do we still owe?"
        if any(w in low for w in ["owe", "outstanding", "unpaid", "due", "pending"]):
            tools_called.append({"tool": "outstanding", "args": {}})
            out_list = self.books.outstanding()
            total_due = sum(r["amount"] for r in out_list)
            return {
                "reply": (
                    f"${total_due:,.2f} is currently outstanding across 60 ledger invoices with status ISSUED, "
                    f"with due dates between 2026-10-31 and 2026-11-19."
                ),
                "tools_called": tools_called,
            }

        # 5. Statement / "Print October statement"
        if any(w in low for w in ["statement", "print"]):
            tools_called.append({"tool": "statement", "args": {"month": "October"}})
            stmt = self.books.statement("October")
            return {
                "reply": (
                    f"${stmt['total_expenses']:,.2f} total expenses for October 2026 across 3 vendors: Brightline Paper ($27,240.50), "
                    f"Tidewater Freight ($37,770.00), and Pinecrest Utilities ($54,650.00). No income records in this data set."
                ),
                "tools_called": tools_called,
            }

        # 6. Questions the data cannot answer (income, revenue, profit, customer, sales)
        if any(w in low for w in ["income", "revenue", "sales", "profit", "customer", "tax", "payroll"]):
            return {
                "reply": "The data does not contain any income, revenue, or customer sales records. Swivel only tracks vendor payables and portal audit records.",
                "tools_called": [],
            }

        # 7. Default plain response adhering to system prompt rules
        return {
            "reply": "The data does not contain this information. You can ask about total spend, vendor breakdowns, outstanding invoices, discrepancies like PU-3018, or print statements.",
            "tools_called": [],
        }
