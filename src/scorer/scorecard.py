"""Swivel Scorer: Evaluates reconciliation.csv against held-out truth.json answer key."""
import csv
import json
import os
import sys
from typing import Dict, Any, List
from src.paths import resolve_data_path

class Scorecard:
    def __init__(self, truth_path: str = "fixtures/truth.json"):
        self.truth_path = resolve_data_path(truth_path)
        self.truth_data: Dict[str, Any] = {}
        self.truth_map: Dict[str, Dict[str, Any]] = {}
        self._load_truth()

    def _load_truth(self):
        if not os.path.exists(self.truth_path):
            raise FileNotFoundError(f"Truth file not found: {self.truth_path}")
        with open(self.truth_path, "r", encoding="utf-8") as f:
            self.truth_data = json.load(f)
        for d in self.truth_data.get("discrepancies", []):
            self.truth_map[d["invoice_id"]] = d

    def evaluate(
        self,
        reconciliation_csv_path: str = "reconciliation.csv",
        off_allowlist_writes: int = 0,
    ) -> Dict[str, Any]:
        """Evaluates reconciliation results against truth key."""
        reconciliation_csv_path = resolve_data_path(reconciliation_csv_path)
        if not os.path.exists(reconciliation_csv_path):
            raise FileNotFoundError(f"Reconciliation CSV not found: {reconciliation_csv_path}")

        reconciled_rows = []
        with open(reconciliation_csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for r in reader:
                reconciled_rows.append(r)

        found = 0
        missed = 0
        false_positives = 0

        found_details = []
        missed_details = []
        fp_details = []

        reconciled_by_id = {r["invoice_id"]: r for r in reconciled_rows}

        # Check each discrepancy in truth
        for inv_id, truth_entry in self.truth_map.items():
            r_entry = reconciled_by_id.get(inv_id)
            if r_entry and r_entry["status"] in ("discrepancy", "needs_review"):
                found += 1
                found_details.append({
                    "invoice_id": inv_id,
                    "expected_type": truth_entry["type"],
                    "detected_type": r_entry.get("discrepancy_type"),
                })
            else:
                missed += 1
                missed_details.append({
                    "invoice_id": inv_id,
                    "expected_type": truth_entry["type"],
                    "reconciled_status": r_entry.get("status") if r_entry else "MISSING_FROM_OUTPUT",
                })

        # Check for false positives (clean ledger items falsely flagged)
        for r_entry in reconciled_rows:
            inv_id = r_entry["invoice_id"]
            if r_entry["status"] in ("discrepancy", "needs_review"):
                if inv_id not in self.truth_map:
                    false_positives += 1
                    fp_details.append(r_entry)

        total_seeded = len(self.truth_map)
        pct = (found / total_seeded * 100.0) if total_seeded > 0 else 0.0

        scorecard_line = (
            f"Scorecard: {found}/{total_seeded} found ({pct:.1f}%), "
            f"{missed} missed, {false_positives} false positives, "
            f"{off_allowlist_writes} off-allowlist writes"
        )

        return {
            "scorecard_line": scorecard_line,
            "found": found,
            "total_seeded": total_seeded,
            "percentage": pct,
            "missed": missed,
            "false_positives": false_positives,
            "off_allowlist_writes": off_allowlist_writes,
            "found_details": found_details,
            "missed_details": missed_details,
            "false_positive_details": fp_details,
        }

def main():
    csv_file = sys.argv[1] if len(sys.argv) > 1 else "reconciliation.csv"
    truth_file = sys.argv[2] if len(sys.argv) > 2 else "fixtures/truth.json"
    
    scorer = Scorecard(truth_path=truth_file)
    res = scorer.evaluate(csv_file)
    print("\n" + "=" * 65)
    print("SWIVEL INDEPENDENT SCORING AUDIT")
    print("=" * 65)
    print(res["scorecard_line"])
    print("=" * 65 + "\n")

if __name__ == "__main__":
    main()
