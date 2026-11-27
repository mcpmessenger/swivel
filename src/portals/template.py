"""Portal template rendering engine generating vendor interfaces with configurable quirks."""
import json
from typing import Dict, Any, List, Optional

BASE_CSS = """
:root { --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --text-muted: #64748b; --border: #e2e8f0; --primary: #2563eb; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 24px; }
.container { max-width: 960px; margin: 0 auto; background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
.header { display: flex; justify-content: space-between; align-items: center; border-bottom: 2px solid var(--border); padding-bottom: 16px; margin-bottom: 20px; }
.title { font-size: 22px; font-weight: 700; color: #1e293b; }
.nav-links a { color: var(--primary); text-decoration: none; margin-left: 16px; font-size: 14px; font-weight: 500; }
.nav-links a:hover { text-decoration: underline; }
table { width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 14px; }
th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }
th { background: #f1f5f9; color: var(--text-muted); font-weight: 600; text-transform: uppercase; font-size: 12px; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 12px; font-weight: 600; }
.badge-usd { background: #e0f2fe; color: #0369a1; }
.badge-eur { background: #fef3c7; color: #92400e; }
.badge-gbp { background: #fce7f3; color: #9d174d; }
.cards-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 16px; margin-top: 16px; }
.invoice-card { background: #ffffff; border: 1px solid var(--border); border-radius: 6px; padding: 16px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); }
.card-id { font-weight: 700; font-size: 16px; color: var(--primary); margin-bottom: 4px; }
.card-row { display: flex; justify-content: space-between; font-size: 13px; color: var(--text-muted); margin-top: 4px; }
.card-total { font-size: 18px; font-weight: 700; color: #0f172a; margin-top: 8px; }
.memo-box { background: #fffbeb; border: 1px solid #fef3c7; padding: 8px; border-radius: 4px; font-size: 12px; color: #92400e; margin-top: 8px; }
.pagination { display: flex; gap: 8px; justify-content: center; margin-top: 24px; }
.pagination a, .pagination span { padding: 6px 12px; border: 1px solid var(--border); border-radius: 4px; text-decoration: none; color: var(--text); font-size: 13px; }
.pagination .active { background: var(--primary); color: white; border-color: var(--primary); }
.form-group { margin-bottom: 16px; }
label { display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; }
input, textarea, select { width: 100%; box-sizing: border-box; padding: 8px 12px; border: 1px solid var(--border); border-radius: 6px; font-size: 14px; }
button { background: var(--primary); color: white; border: none; padding: 10px 20px; border-radius: 6px; font-weight: 600; cursor: pointer; }
button:hover { opacity: 0.9; }
.alert-success { background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; padding: 12px; border-radius: 6px; margin-bottom: 16px; }
.alert-danger { background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; padding: 12px; border-radius: 6px; margin-bottom: 16px; }
"""

def render_login_page(vendor_name: str, error_message: str = "Session expired or authentication required. Please sign in to continue.") -> str:
    """Renders the HTML login page for portal authentication."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Vendor Portal Sign In - {vendor_name}</title>
    <style>{BASE_CSS}</style>
</head>
<body>
    <div class="container" style="max-width: 420px; margin: 60px auto;">
        <div class="header">
            <div class="title">{vendor_name}</div>
        </div>
        <div class="alert-danger" id="login-alert">{error_message}</div>
        <form id="login-form" method="POST" action="/login">
            <div class="form-group">
                <label for="username">Username</label>
                <input type="text" id="username" name="username" value="auditor" required />
            </div>
            <div class="form-group">
                <label for="password">Password</label>
                <input type="password" id="password" name="password" value="swivel2026" required />
            </div>
            <button type="submit" id="btn-login" style="width: 100%;">Sign In</button>
        </form>
    </div>
</body>
</html>
"""

def render_portal_page(
    vendor_name: str,
    quirk_type: str,
    invoices: List[Dict[str, Any]],
    current_page: int = 1,
    total_pages: int = 1,
    detail_invoice: Dict[str, Any] = None,
    dispute_message: str = None,
) -> str:
    """Renders the HTML for any portal using a unified responsive template with portal quirks."""

    content_html = ""

    # Quirk 1: Detail page view (Pinecrest Utilities)
    if detail_invoice:
        lines_html = "".join([
            f"<tr class=\"line-item-row\"><td class=\"item-desc\">{item['description']}</td><td class=\"item-qty\">{item['qty']}</td><td class=\"item-price\">${item['unit_price']:.2f}</td><td class=\"item-amount\">${item['amount']:.2f}</td></tr>"
            for item in detail_invoice.get("line_items", [])
        ])
        lines_sum = sum(item["amount"] for item in detail_invoice.get("line_items", []))
        content_html = f"""
        <div style="margin-bottom: 16px;"><a href="/" class="back-link" style="color: var(--primary);">&larr; Back to Invoices</a></div>
        <div class="invoice-detail-header" style="border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 16px;">
            <h2 id="detail-invoice-id">Invoice #{detail_invoice['invoice_id']}</h2>
            <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 12px; font-size: 14px;">
                <div><strong>Vendor:</strong> <span id="detail-vendor">{detail_invoice['vendor']}</span></div>
                <div><strong>Issue Date:</strong> <span id="detail-issue-date">{detail_invoice['issue_date']}</span></div>
                <div><strong>Due Date:</strong> <span id="detail-due-date">{detail_invoice['due_date']}</span></div>
                <div><strong>PO Number:</strong> <span id="detail-po">{detail_invoice.get('po_number', 'N/A')}</span></div>
                <div><strong>Currency:</strong> <span id="detail-currency" class="badge badge-{detail_invoice.get('currency', 'USD').lower()}">{detail_invoice.get('currency', 'USD')}</span></div>
                <div><strong>Stated Total:</strong> <span id="detail-total" style="font-size: 18px; font-weight: bold;">{detail_invoice.get('currency', 'USD')} ${detail_invoice['total']:.2f}</span></div>
            </div>
        </div>
        <h3>Line Items Breakdown</h3>
        <table id="line-items-table">
            <thead>
                <tr><th>Description</th><th>Qty</th><th>Unit Price</th><th>Line Total</th></tr>
            </thead>
            <tbody>
                {lines_html}
            </tbody>
            <tfoot>
                <tr>
                    <td colspan="3" style="text-align: right; font-weight: bold;">Computed Items Sum:</td>
                    <td id="computed-lines-sum" style="font-weight: bold;">${lines_sum:.2f}</td>
                </tr>
            </tfoot>
        </table>
        """

    # Quirk 2: Infinite / Card UI (Tidewater Freight)
    elif quirk_type == "infinite_cards":
        cards_html = ""
        for inv in invoices:
            memo_block = ""
            if inv.get("memo"):
                memo_block = f'<div class="memo-box"><strong>Note:</strong> <span class="memo-text">{inv["memo"]}</span></div>'
            cards_html += f"""
            <div class="invoice-card" id="card-{inv['invoice_id']}">
                <div class="card-id">{inv['invoice_id']}</div>
                <div class="card-row"><span class="card-po">PO: {inv.get('po_number', 'N/A')}</span><span class="card-status">Status: {inv.get('status', 'ISSUED')}</span></div>
                <div class="card-row"><span class="card-issued">Issued: {inv.get('issue_date')}</span><span class="card-due">Due: {inv.get('due_date')}</span></div>
                <div class="card-row">
                    <span>Currency: <span class="card-currency badge badge-{inv.get('currency', 'USD').lower()}">{inv.get('currency', 'USD')}</span></span>
                </div>
                <div class="card-total">{inv.get('currency', 'USD')} ${inv['total']:.2f}</div>
                {memo_block}
            </div>
            """
        content_html = f"""
        <div style="font-size: 13px; color: var(--text-muted); margin-bottom: 12px;">Card View &bull; Displaying {len(invoices)} Invoices</div>
        <div class="cards-grid" id="cards-container">
            {cards_html}
        </div>
        """

    # Quirk 3: Paginated Table (Brightline Paper) or List with Links (Pinecrest)
    else:
        rows_html = ""
        for inv in invoices:
            link = f'<a class="invoice-detail-link" href="/invoices/{inv["invoice_id"]}">{inv["invoice_id"]}</a>' if quirk_type == "detail_pages" else f'<span class="invoice-id-text">{inv["invoice_id"]}</span>'
            rows_html += f"""
            <tr class="invoice-row" data-invoice-id="{inv['invoice_id']}">
                <td class="col-id"><strong>{link}</strong></td>
                <td class="col-po">{inv.get('po_number', 'N/A')}</td>
                <td class="col-issue">{inv.get('issue_date')}</td>
                <td class="col-due">{inv.get('due_date')}</td>
                <td class="col-currency"><span class="badge badge-{inv.get('currency', 'USD').lower()}">{inv.get('currency', 'USD')}</span></td>
                <td class="col-total"><strong>${inv['total']:.2f}</strong></td>
                <td class="col-status">{inv.get('status', 'ISSUED')}</td>
            </tr>
            """
        
        pagination_html = ""
        if total_pages > 1:
            pages_links = ""
            for p in range(1, total_pages + 1):
                active_cls = "active" if p == current_page else ""
                pages_links += f'<a class="page-link {active_cls}" href="/?page={p}">{p}</a>'
            pagination_html = f'<div class="pagination" id="table-pagination">{pages_links}</div>'

        content_html = f"""
        <table id="invoices-table">
            <thead>
                <tr>
                    <th>Invoice ID</th>
                    <th>PO Number</th>
                    <th>Issue Date</th>
                    <th>Due Date</th>
                    <th>Currency</th>
                    <th>Amount</th>
                    <th>Status</th>
                </tr>
            </thead>
            <tbody>
                {rows_html}
            </tbody>
        </table>
        {pagination_html}
        """

    # Dispute banner if message present
    dispute_banner = ""
    if dispute_message:
        dispute_banner = f'<div class="alert-success" id="dispute-alert">{dispute_message}</div>'

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{vendor_name} - Vendor Billing Portal</title>
    <style>{BASE_CSS}</style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="title">{vendor_name} Billing Portal</div>
            <div class="nav-links">
                <a href="/" id="nav-invoices">Invoices</a>
                <a href="/dispute" id="nav-dispute">Dispute Invoice</a>
            </div>
        </div>
        {dispute_banner}
        {content_html}
    </div>
</body>
</html>
"""
    return html

def render_dispute_form(vendor_name: str, invoice_id: str = "", vendor: str = "", amount: str = "", reason: str = "") -> str:
    """Renders the single authorized dispute submission form."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Dispute Invoice - {vendor_name}</title>
    <style>{BASE_CSS}</style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="title">Submit Billing Dispute</div>
            <div class="nav-links">
                <a href="/">&larr; Return to Invoices</a>
            </div>
        </div>
        <p style="font-size: 14px; color: var(--text-muted); margin-bottom: 20px;">
            Official billing discrepancy dispute form for {vendor_name}. All disputes are subject to verified audit.
        </p>
        <form id="dispute-form" method="POST" action="/dispute">
            <div class="form-group">
                <label for="invoice_id">Invoice ID *</label>
                <input type="text" id="invoice_id" name="invoice_id" value="{invoice_id}" required />
            </div>
            <div class="form-group">
                <label for="vendor">Vendor Name *</label>
                <input type="text" id="vendor" name="vendor" value="{vendor or vendor_name}" required />
            </div>
            <div class="form-group">
                <label for="disputed_amount">Disputed / Overbilled Amount ($) *</label>
                <input type="number" step="0.01" id="disputed_amount" name="disputed_amount" value="{amount}" required />
            </div>
            <div class="form-group">
                <label for="reason">Discrepancy Justification *</label>
                <textarea id="reason" name="reason" rows="4" required>{reason}</textarea>
            </div>
            <button type="submit" id="btn-submit-dispute">Submit Dispute Form</button>
        </form>
    </div>
</body>
</html>
"""
