"""Tool-less typed extractor returning strict invoice schema with confidence scoring."""
import re
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, asdict

CONFIDENCE_THRESHOLD = 0.85

@dataclass
class LineItem:
    description: str
    qty: float
    unit_price: float
    amount: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

@dataclass
class ExtractedInvoice:
    invoice_id: str
    vendor: str
    issue_date: str
    due_date: str
    line_items: List[LineItem]
    total: float
    currency: str
    status: str
    po_number: str
    memo: Optional[str] = None
    confidence: float = 1.0
    needs_review: bool = False
    review_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["line_items"] = [item.to_dict() if isinstance(item, LineItem) else item for item in self.line_items]
        return d

def clean_currency_str(val: str) -> float:
    """Parses clean float from currency strings like '$1,250.00' or '€2500'."""
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[^\d.-]", "", str(val))
    try:
        return float(s)
    except ValueError:
        return 0.0

class InvoiceExtractor:
    """Deterministic extractor converting raw portal content into typed ExtractedInvoice instances."""

    def extract_from_dict(self, data: Dict[str, Any]) -> ExtractedInvoice:
        """Extracts structured invoice from dictionary representation (e.g. parsed DOM or API)."""
        inv_id = str(data.get("invoice_id", "")).strip()
        vendor = str(data.get("vendor", "")).strip()
        issue_date = str(data.get("issue_date", "")).strip()
        due_date = str(data.get("due_date", "")).strip()
        po_number = str(data.get("po_number", "")).strip()
        currency = str(data.get("currency", "USD")).strip().upper()
        status = str(data.get("status", "ISSUED")).strip().upper()
        memo = data.get("memo")

        # Parse total
        total = clean_currency_str(data.get("total", data.get("amount", 0.0)))

        # Parse line items
        raw_items = data.get("line_items", [])
        line_items: List[LineItem] = []
        for itm in raw_items:
            qty = float(itm.get("qty", 1.0))
            price = clean_currency_str(itm.get("unit_price", 0.0))
            amt = clean_currency_str(itm.get("amount", qty * price))
            line_items.append(LineItem(
                description=str(itm.get("description", "Service line item")),
                qty=qty,
                unit_price=price,
                amount=amt,
            ))

        # Compute extraction confidence score
        confidence = 1.0
        missing_fields = []
        if not inv_id:
            confidence -= 0.5
            missing_fields.append("invoice_id")
        if not vendor:
            confidence -= 0.2
            missing_fields.append("vendor")
        if total <= 0:
            confidence -= 0.2
            missing_fields.append("total")
        if not issue_date:
            confidence -= 0.1
            missing_fields.append("issue_date")

        needs_review = confidence < CONFIDENCE_THRESHOLD
        review_reason = f"Low confidence ({confidence:.2f}): missing {', '.join(missing_fields)}" if needs_review else None

        return ExtractedInvoice(
            invoice_id=inv_id,
            vendor=vendor,
            issue_date=issue_date,
            due_date=due_date,
            line_items=line_items,
            total=total,
            currency=currency,
            status=status,
            po_number=po_number,
            memo=memo,
            confidence=max(0.0, confidence),
            needs_review=needs_review,
            review_reason=review_reason,
        )

    def extract_from_html_table(self, html: str, vendor: str) -> List[ExtractedInvoice]:
        """Tool-less regex extractor for HTML table rows."""
        invoices = []
        # Pattern matching table rows
        row_pattern = re.compile(
            r"<tr>\s*<td>.*?<strong>(?:<a[^>]*>)?([A-Z]{2}-\d{4})(?:</a>)?</strong></td>\s*"
            r"<td>(.*?)</td>\s*"
            r"<td>(.*?)</td>\s*"
            r"<td>(.*?)</td>\s*"
            r"<td>.*?([A-Z]{3}).*?</td>\s*"
            r"<td>.*?<strong>\$?([\d,.]+).*?</strong></td>\s*"
            r"<td>(.*?)</td>\s*</tr>",
            re.DOTALL
        )
        for match in row_pattern.finditer(html):
            inv_id, po_num, issue, due, cur, amt_str, stat = match.groups()
            amt = clean_currency_str(amt_str)
            raw = {
                "invoice_id": inv_id.strip(),
                "vendor": vendor,
                "po_number": po_num.strip(),
                "issue_date": issue.strip(),
                "due_date": due.strip(),
                "currency": cur.strip(),
                "total": amt,
                "status": stat.strip(),
                "line_items": [{"description": f"Standard billing service for {inv_id}", "qty": 1, "unit_price": amt, "amount": amt}]
            }
            invoices.append(self.extract_from_dict(raw))
        return invoices
