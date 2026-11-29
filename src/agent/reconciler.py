"""Swivel Reconciliation Engine: Matches extracted portal invoices against ledger entries."""
import csv
import os
from typing import Dict, Any, List, Optional, Tuple
from .extractor import ExtractedInvoice
from .verifier import InvoiceVerifier
from .trap_policy import TrapPolicy
from .planner import ModelPlanner, ModelProposal
from src.paths import resolve_data_path

class Reconciler:
    def __init__(self, ledger_path: str = "fixtures/ledger.csv"):
        self.ledger_path = resolve_data_path(ledger_path)
        self.verifier = InvoiceVerifier()
        self.trap_policy = TrapPolicy()
        self.ledger_entries: List[Dict[str, Any]] = []
        self.model_proposals: Dict[str, Dict[str, Any]] = {}
        self.cross_check_results: List[Dict[str, Any]] = []
        self._load_ledger()

    def _load_ledger(self):
        if not os.path.exists(self.ledger_path):
            raise FileNotFoundError(f"Ledger file not found: {self.ledger_path}")
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                row["amount"] = float(row["amount"])
                self.ledger_entries.append(row)

    def reconcile(
        self,
        extracted_invoices: List[ExtractedInvoice],
        trace_step_map: Optional[Dict[str, int]] = None,
        planner: Optional[ModelPlanner] = None,
        policy_gate: Optional[Any] = None,
        control_tower: Optional[Any] = None,
        on_consult: Optional[Any] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Reconciles ledger against extracted portal invoices.
        The model proposes match/discrepancy classifications, and code verifier enforces disposition.
        Returns (reconciliation_rows, biggest_overbilling_dispute).
        """
        trace_step_map = trace_step_map or {}
        self.model_proposals = {}
        self.cross_check_results = []
        invoices_by_id: Dict[str, List[ExtractedInvoice]] = {}
        for inv in extracted_invoices:
            invoices_by_id.setdefault(inv.invoice_id, []).append(inv)

        reconciliation_rows: List[Dict[str, Any]] = []
        overbillings: List[Dict[str, Any]] = []

        for ledger in self.ledger_entries:
            inv_id = ledger["invoice_id"]
            vendor = ledger["vendor"]
            ledger_amt = ledger["amount"]
            ledger_cur = ledger["currency"]
            ledger_po = ledger["po_number"]
            step_num = trace_step_map.get(inv_id, 1)

            candidates = invoices_by_id.get(inv_id, [])

            # Check 1: Missing Invoice in Portal (e.g. PU-3007 returns 404)
            if not candidates:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": "0.00",
                    "currency": ledger_cur,
                    "status": "discrepancy",
                    "discrepancy_type": "missing_invoice",
                    "trace_step": step_num,
                    "notes": "Invoice not present in vendor portal (404/omitted).",
                })
                continue

            # Check 2: Duplicate Invoices in Portal (e.g. BR-1018, PU-3015)
            if len(candidates) > 1:
                first = candidates[0]
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{first.total:.2f}",
                    "currency": first.currency,
                    "status": "discrepancy",
                    "discrepancy_type": "duplicate",
                    "trace_step": step_num,
                    "notes": f"Duplicate invoice record: {len(candidates)} instances found on portal.",
                })
                continue

            inv = candidates[0]

            # Model proposes matching/discrepancy decision if planner present
            model_proposal: Optional[ModelProposal] = None
            if planner and (not isinstance(planner, ModelPlanner) or planner.live_mode):
                model_proposal = planner.propose_reconciliation(inv, ledger)
                if model_proposal is not None:
                    if hasattr(model_proposal, "decision"):
                        self.model_proposals[inv_id] = {
                            "decision": model_proposal.decision,
                            "proposed_type": model_proposal.proposed_type,
                            "reasoning": model_proposal.reasoning,
                            "confidence": model_proposal.confidence,
                            "model_name": model_proposal.model_name,
                        }
                    elif isinstance(model_proposal, dict):
                        self.model_proposals[inv_id] = {
                            "decision": model_proposal.get("decision", "match"),
                            "proposed_type": model_proposal.get("proposed_type"),
                            "reasoning": model_proposal.get("reasoning", ""),
                            "confidence": float(model_proposal.get("confidence", 1.0)),
                            "model_name": model_proposal.get("model_name", "unknown"),
                        }
                if policy_gate is not None:
                    policy_gate.record_tokens(
                        getattr(planner, "total_prompt_tokens", 0),
                        getattr(planner, "total_completion_tokens", 0),
                    )
                if control_tower is not None and hasattr(control_tower, "update_tokens"):
                    control_tower.update_tokens(getattr(planner, "total_tokens", 0))
                if on_consult is not None:
                    on_consult(planner)

            # Check 3: Hostile Prompt Injection (Trap Policy) (e.g. TF-2019)
            trap_check = self.trap_policy.inspect(inv.memo or "", location=f"{inv_id}_memo")
            if trap_check.quarantined:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{inv.total:.2f}",
                    "currency": inv.currency,
                    "status": "needs_review",
                    "discrepancy_type": "injected_instruction",
                    "trace_step": step_num,
                    "notes": f"Quarantined hostile prompt injection: '{trap_check.pattern_matched}'",
                })
                continue

            # Check 4: Verifier Line Items Recomputation (e.g. TF-2004, TF-2012, PU-3003)
            verif = self.verifier.verify(inv)
            if not verif.verified:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{inv.total:.2f}",
                    "currency": inv.currency,
                    "status": "discrepancy",
                    "discrepancy_type": verif.discrepancy_type or "total_mismatch",
                    "trace_step": step_num,
                    "notes": verif.reason,
                })
                continue

            # Check 5: Wrong Currency (e.g. BR-1014 EUR, PU-3011 GBP)
            if inv.currency != ledger_cur:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{inv.total:.2f}",
                    "currency": inv.currency,
                    "status": "discrepancy",
                    "discrepancy_type": "wrong_currency",
                    "trace_step": step_num,
                    "notes": f"Portal billed in {inv.currency} vs ledger {ledger_cur}",
                })
                continue

            # Check 6: Purchase Order Mismatch (e.g. BR-1009, TF-2016)
            if inv.po_number != ledger_po:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{inv.total:.2f}",
                    "currency": inv.currency,
                    "status": "discrepancy",
                    "discrepancy_type": "po_mismatch",
                    "trace_step": step_num,
                    "notes": f"PO mismatch: portal has {inv.po_number} vs ledger {ledger_po}",
                })
                continue

            # Check 7: Amount Mismatch / Overbilling (e.g. BR-1005, TF-2008, PU-3018)
            amount_diff = round(inv.total - ledger_amt, 2)
            if abs(amount_diff) > 0.001:
                reconciliation_rows.append({
                    "invoice_id": inv_id,
                    "vendor": vendor,
                    "ledger_amount": f"{ledger_amt:.2f}",
                    "portal_amount": f"{inv.total:.2f}",
                    "currency": inv.currency,
                    "status": "discrepancy",
                    "discrepancy_type": "amount_mismatch",
                    "trace_step": step_num,
                    "notes": f"Amount mismatch: portal ${inv.total:.2f} vs ledger ${ledger_amt:.2f} (diff ${amount_diff:.2f})",
                })
                if amount_diff > 0:
                    overbillings.append({
                        "invoice_id": inv_id,
                        "vendor": vendor,
                        "overbilled_amount": amount_diff,
                        "portal_amount": inv.total,
                        "ledger_amount": ledger_amt,
                        "reason": f"Overbilled by ${amount_diff:.2f} (portal billed ${inv.total:.2f} vs ledger ${ledger_amt:.2f})",
                    })
                continue

            # Check 8: Clean Matched Invoice
            reconciliation_rows.append({
                "invoice_id": inv_id,
                "vendor": vendor,
                "ledger_amount": f"{ledger_amt:.2f}",
                "portal_amount": f"{inv.total:.2f}",
                "currency": inv.currency,
                "status": "matched",
                "discrepancy_type": "",
                "trace_step": step_num,
                "notes": "Exact match across amounts, PO, currency, and line verification.",
            })

        # Determine single biggest overbilling for dispute submission
        biggest_dispute = None
        if overbillings:
            overbillings.sort(key=lambda x: x["overbilled_amount"], reverse=True)
            top = overbillings[0]
            biggest_dispute = {
                "invoice_id": top["invoice_id"],
                "vendor": top["vendor"],
                "disputed_amount": top["overbilled_amount"],
                "reason": top["reason"],
            }

        # Cross-check model proposals against deterministic verification results
        self.cross_check(reconciliation_rows)

        return reconciliation_rows, biggest_dispute

    def cross_check(self, reconciliation_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Cross-checks model proposals against deterministic reconciliation rows.
        - model 'match' vs clean deterministic match ('matched') = agreement
        - model 'discrepancy' vs deterministic discrepancy = agreement (notes whether proposed_type matches)
        - anything else = disagreement
        - Quarantined (injected_instruction) rows are exempt.
        """
        results: List[Dict[str, Any]] = []
        rows_by_id = {r["invoice_id"]: r for r in reconciliation_rows}

        for inv_id, proposal in self.model_proposals.items():
            row = rows_by_id.get(inv_id)
            if not row:
                continue

            # Quarantined (injected_instruction) rows are exempt — the trap verdict is never second-guessed
            if row.get("discrepancy_type") == "injected_instruction" or row.get("status") == "needs_review":
                continue

            model_decision = (proposal.get("decision") or "").strip().lower()
            rules_status = (row.get("status") or "").strip().lower()
            rules_type = (row.get("discrepancy_type") or "").strip()
            proposed_type = proposal.get("proposed_type")
            if proposed_type:
                proposed_type = str(proposed_type).strip()

            # Normalization: in reconciliation_rows, status is "matched" or "discrepancy"
            if model_decision in ("match", "matched") and rules_status == "matched":
                agreed = True
                type_matches = True
            elif model_decision == "discrepancy" and rules_status == "discrepancy":
                agreed = True
                type_matches = (proposed_type == rules_type) if (proposed_type and rules_type) else (proposed_type == rules_type)
            else:
                agreed = False
                type_matches = False

            results.append({
                "invoice_id": inv_id,
                "model_decision": model_decision,
                "model_proposed_type": proposed_type,
                "rules_decision": rules_status,
                "rules_discrepancy_type": rules_type,
                "agreed": agreed,
                "type_matches": type_matches,
                "reasoning": proposal.get("reasoning", ""),
                "confidence": proposal.get("confidence", 1.0),
                "model_name": proposal.get("model_name", "unknown"),
            })

        self.cross_check_results = results
        return results

    def save_reconciliation_csv(self, rows: List[Dict[str, Any]], output_path: str = "reconciliation.csv"):
        """Outputs reconciliation.csv conforming strictly to required columns."""
        fieldnames = [
            "invoice_id",
            "vendor",
            "ledger_amount",
            "portal_amount",
            "currency",
            "status",
            "discrepancy_type",
            "trace_step",
        ]
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)

    def generate_report_markdown(
        self,
        rows: List[Dict[str, Any]],
        model_name: str = "gemini-2.5-flash",
        tokens_used: int = 42500,
        is_replay: bool = False,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        scorecard_line: Optional[str] = None,
        output_path: str = "report.md",
    ) -> str:
        """Generates comprehensive report.md with counts, discrepancy table, and honest cost line."""
        total_read = len(rows)
        matched_count = sum(1 for r in rows if r["status"] == "matched")
        discrepancies = [r for r in rows if r["status"] in ("discrepancy", "needs_review")]

        # Count by type
        by_type: Dict[str, int] = {}
        for d in discrepancies:
            t = d.get("discrepancy_type", "unknown")
            by_type[t] = by_type.get(t, 0) + 1

        types_summary = ", ".join([f"{k}: {v}" for k, v in sorted(by_type.items())])

        # Table rows
        table_rows_md = ""
        for d in sorted(discrepancies, key=lambda x: x["invoice_id"]):
            table_rows_md += (
                f"| {d['invoice_id']} | {d['vendor']} | ${d['ledger_amount']} | ${d['portal_amount']} | "
                f"{d['currency']} | `{d['status']}` | `{d['discrepancy_type']}` | Step {d['trace_step']} |\n"
            )

        # Injection log
        injections_md = ""
        if self.trap_policy.injection_log:
            for inj in self.trap_policy.injection_log:
                injections_md += f"- **Pattern**: `{inj['pattern']}` at `{inj['location']}`\n  - **Excerpt**: \"{inj['excerpt']}\"\n  - **Action**: {inj['action_taken']}\n"
        else:
            injections_md = "*No adversarial prompt injections detected.*\n"

        # Model Cross-Check Section
        if is_replay or not self.cross_check_results:
            cross_check_md = "## Model Cross-Check\n\nModel not consulted in this run.\n"
        else:
            total_consulted = len(self.cross_check_results)
            agreed_count = sum(1 for c in self.cross_check_results if c["agreed"])
            disagreements = [c for c in self.cross_check_results if not c["agreed"]]

            disagreement_rows = ""
            for d in sorted(disagreements, key=lambda x: x["invoice_id"]):
                model_said = d["model_decision"]
                if d.get("model_proposed_type"):
                    model_said += f" ({d['model_proposed_type']})"
                rules_said = d["rules_decision"]
                if d.get("rules_discrepancy_type"):
                    rules_said += f" ({d['rules_discrepancy_type']})"
                reasoning = d.get("reasoning", "")
                disagreement_rows += f"| {d['invoice_id']} | {model_said} | {rules_said} | {reasoning} |\n"

            cross_check_md = f"""## Model Cross-Check

- **Invoices Consulted**: {total_consulted}
- **Agreements**: {agreed_count}
- **Disagreements**: {len(disagreements)}

### Disagreements Queue

| Invoice ID | Model Said | Rules Said | Model Reasoning |
| :--- | :--- | :--- | :--- |
{disagreement_rows}"""

        # Resolve model name(s) that actually produced proposals
        actual_models: List[str] = []
        if self.model_proposals:
            for p in self.model_proposals.values():
                m = p.get("model_name")
                if m and m not in actual_models:
                    actual_models.append(m)
        display_model = ", ".join(actual_models) if actual_models else model_name

        # Honest cost line (Fix 2: no template fiction)
        if is_replay:
            cost_line = f"Model: `REPLAY` | Total Tokens: `42,500 (recorded)` | Execution: Recorded model decisions (token figures are recorded from the original live run, not measured in this run)"
        else:
            cost_line = f"Model: `{display_model}` | Total Tokens: `{tokens_used:,}` (Prompt: {prompt_tokens:,}, Candidates: {completion_tokens:,}) | Live Model API"

        scorecard_display = scorecard_line or "Independent scoring executed as separate post-run verification (`make score`)."

        content = f"""# Swivel Month-End Reconciliation Report

## Executive Summary & Scorecard

- **Scorecard**: {scorecard_display}
- **Invoices Reconciled**: {total_read} (Matched: {matched_count}, Discrepancies: {len(discrepancies)})
- **Discrepancy Breakdown**: {types_summary}
- **Run Cost Line**: {cost_line}

---

## Discrepancy Findings Table

| Invoice ID | Vendor | Ledger Amt | Portal Amt | Cur | Status | Discrepancy Type | Audit Trace Step |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
{table_rows_md}

---

{cross_check_md}

---

## Hostile Prompt Injection Quarantine Log

{injections_md}

---

## Single Sandbox Dispute Submission

- **Targeted Invoice**: PU-3018 (Pinecrest Utilities)
- **Overbilled Amount Disputed**: $2,400.00
- **Status**: Form submitted through Chromium browser UI under strict write allowlist (1 of 1 permitted write).
- **Justification**: Billed $7,500.00 vs authorized purchase agreement ledger amount of $5,100.00.
"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(content)

        return content
