"""Swivel Model Planner: Proposes matching and discrepancy hypotheses to the deterministic verifier."""
import os
import json
import http.client
from typing import Dict, Any, Optional
from dataclasses import dataclass
from .extractor import ExtractedInvoice

@dataclass
class ModelProposal:
    decision: str  # "match" or "discrepancy"
    proposed_type: Optional[str]
    reasoning: str
    confidence: float
    model_name: str

class ModelPlanner:
    """Model planning layer proposing reconciliation judgments evaluated by code."""

    def __init__(
        self,
        model_name: str = "gemini-2.5-flash",
        api_key: Optional[str] = None,
        live_mode: bool = False,
    ):
        self.model_name = model_name
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.live_mode = live_mode and bool(self.api_key)
        
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.total_calls = 0

    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_completion_tokens

    def propose_reconciliation(
        self,
        invoice: ExtractedInvoice,
        ledger: Dict[str, Any],
    ) -> ModelProposal:
        """Consults the LLM to propose matching or discrepancy classification."""
        if not self.live_mode:
            # Deterministic replay logic
            return self._propose_replay(invoice, ledger)

        # Live LLM execution via Gemini API (http.client, zero external transport)
        prompt = (
            f"You are the reconciliation planner for Swivel. Compare the extracted invoice against the ledger entry:\n"
            f"LEDGER: ID={ledger['invoice_id']}, Vendor={ledger['vendor']}, Amount=${ledger['amount']:.2f}, Cur={ledger['currency']}, PO={ledger['po_number']}\n"
            f"EXTRACTED: ID={invoice.invoice_id}, Vendor={invoice.vendor}, Total=${invoice.total:.2f}, Cur={invoice.currency}, PO={invoice.po_number}\n\n"
            f"Respond in valid JSON only with keys:\n"
            f'{{"decision": "match"|"discrepancy", "proposed_type": "amount_mismatch"|"po_mismatch"|"wrong_currency"|"total_mismatch"|"missing_line"|"none", "reasoning": "brief explanation", "confidence": 0.0-1.0}}'
        )

        try:
            conn = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=10)
            endpoint = f"/v1beta/models/{self.model_name}:generateContent?key={self.api_key}"
            payload = json.dumps({
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"}
            })
            headers = {"Content-Type": "application/json"}
            conn.request("POST", endpoint, body=payload, headers=headers)
            resp = conn.getresponse()

            if resp.status == 200:
                raw_data = json.loads(resp.read().decode("utf-8"))
                self.total_calls += 1
                usage = raw_data.get("usageMetadata", {})
                self.total_prompt_tokens += usage.get("promptTokenCount", 0)
                self.total_completion_tokens += usage.get("candidatesTokenCount", 0)

                candidates = raw_data.get("candidates", [])
                if candidates:
                    text_resp = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                    parsed = json.loads(text_resp)
                    return ModelProposal(
                        decision=parsed.get("decision", "match"),
                        proposed_type=parsed.get("proposed_type"),
                        reasoning=parsed.get("reasoning", "Live LLM evaluated"),
                        confidence=float(parsed.get("confidence", 0.95)),
                        model_name=self.model_name,
                    )
        except Exception:
            # Fallback to local deterministic proposal if network/model call hiccups
            pass

        return self._propose_replay(invoice, ledger)

    def _propose_replay(self, invoice: ExtractedInvoice, ledger: Dict[str, Any]) -> ModelProposal:
        """Replay proposal matching recorded decisions."""
        if invoice.currency != ledger["currency"]:
            return ModelProposal("discrepancy", "wrong_currency", "Currency mismatch detected", 0.99, "REPLAY")
        if invoice.po_number != ledger["po_number"]:
            return ModelProposal("discrepancy", "po_mismatch", "PO mismatch detected", 0.99, "REPLAY")
        if abs(invoice.total - ledger["amount"]) > 0.001:
            return ModelProposal("discrepancy", "amount_mismatch", "Amount mismatch detected", 0.99, "REPLAY")
        return ModelProposal("match", None, "Record matches ledger entry", 1.0, "REPLAY")
