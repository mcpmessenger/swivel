"""Swivel Owner Assistant Server: Lightweight HTTP server hosting the owner chat and printable statement."""
import os
import sys
import json
import argparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from .books import get_books
from .chat import OwnerChat
from .status import get_status, compute_greeting

PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Swivel Books Assistant</title>
    <style>
        :root {
            --bg: #0A0A0B;
            --surface: #131316;
            --surface-hover: #1c1c22;
            --border: #26262B;
            --text: #F4F4F5;
            --muted: #A1A1AA;
            --emerald: #34D399;
            --emerald-bg: rgba(52, 211, 153, 0.12);
            --emerald-border: rgba(52, 211, 153, 0.3);
            --sky: #38BDF8;
            --danger: #EF4444;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            background-color: var(--bg);
            color: var(--text);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            min-height: 100vh;
            display: flex;
            flex-direction: column;
        }
        .header {
            background-color: var(--surface);
            border-bottom: 1px solid var(--border);
            padding: 12px 24px;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .brand {
            display: flex;
            align-items: center;
            gap: 12px;
        }
        .brand img {
            height: 40px;
            width: 40px;
            display: block;
            border-radius: 8px;
        }
        .brand-title {
            font-size: 18px;
            font-weight: 700;
            color: var(--text);
            letter-spacing: -0.02em;
        }
        .badge {
            background: var(--emerald-bg);
            color: var(--emerald);
            border: 1px solid var(--emerald-border);
            font-size: 12px;
            font-weight: 600;
            padding: 3px 10px;
            border-radius: 9999px;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        .badge::before {
            content: "";
            width: 6px;
            height: 6px;
            background-color: var(--emerald);
            border-radius: 50%;
        }
        .main-container {
            flex: 1;
            max-width: 960px;
            width: 100%;
            margin: 0 auto;
            padding: 24px 16px;
            display: flex;
            flex-direction: column;
            gap: 20px;
        }
        .quick-actions {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
        }
        .quick-btn {
            background: var(--surface);
            border: 1px solid var(--border);
            color: var(--text);
            padding: 8px 16px;
            border-radius: 9999px;
            font-size: 13px;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.15s ease-in-out;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        .quick-btn:hover {
            background: var(--surface-hover);
            border-color: var(--emerald);
            color: var(--emerald);
            transform: translateY(-1px);
        }
        .chat-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            display: flex;
            flex-direction: column;
            height: 540px;
            overflow: hidden;
        }
        .chat-messages {
            flex: 1;
            overflow-y: auto;
            padding: 20px;
            display: flex;
            flex-direction: column;
            gap: 16px;
        }
        .message {
            max-width: 85%;
            padding: 12px 16px;
            border-radius: 10px;
            font-size: 14px;
            line-height: 1.5;
            word-wrap: break-word;
        }
        .msg-user {
            background: #27272A;
            color: var(--text);
            align-self: flex-end;
            border-bottom-right-radius: 2px;
        }
        .msg-assistant {
            background: #18181B;
            border: 1px solid var(--border);
            color: var(--text);
            align-self: flex-start;
            border-bottom-left-radius: 2px;
        }
        .msg-assistant .cite-tag {
            color: var(--sky);
            font-family: monospace;
            font-weight: 600;
            cursor: pointer;
            text-decoration: underline dotted;
            padding: 1px 4px;
            border-radius: 4px;
            background: rgba(56, 189, 248, 0.1);
            transition: background 0.15s, opacity 0.15s;
        }
        .msg-assistant .cite-tag:hover {
            background: rgba(56, 189, 248, 0.25);
            text-decoration: underline;
        }
        .chat-input-bar {
            padding: 14px 16px;
            border-top: 1px solid var(--border);
            background: #0E0E11;
            display: flex;
            gap: 10px;
        }
        .chat-input {
            flex: 1;
            background: var(--surface);
            border: 1px solid var(--border);
            color: var(--text);
            padding: 10px 14px;
            border-radius: 8px;
            font-size: 14px;
            outline: none;
            transition: border-color 0.15s;
        }
        .chat-input:focus {
            border-color: var(--emerald);
        }
        .btn-send {
            background: var(--emerald);
            color: #0A0A0B;
            border: none;
            padding: 10px 20px;
            border-radius: 8px;
            font-weight: 700;
            font-size: 14px;
            cursor: pointer;
            transition: opacity 0.15s;
        }
        .btn-send:hover { opacity: 0.9; }
        .btn-send:disabled { opacity: 0.5; cursor: not-allowed; }
        
        /* Modal Statement View */
        .modal-overlay {
            display: none;
            position: fixed;
            inset: 0;
            background: rgba(0,0,0,0.8);
            z-index: 1000;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .modal-overlay.open { display: flex; }
        .modal-card {
            background: #FFFFFF;
            color: #111111;
            max-width: 800px;
            width: 100%;
            border-radius: 8px;
            box-shadow: 0 20px 40px rgba(0,0,0,0.5);
            max-height: 90vh;
            overflow-y: auto;
            padding: 32px;
            position: relative;
        }
        .modal-actions {
            display: flex;
            justify-content: flex-end;
            gap: 12px;
            margin-bottom: 20px;
        }
        .print-btn {
            background: #111111;
            color: #FFFFFF;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            cursor: pointer;
            font-weight: 600;
        }
        .close-btn {
            background: #E4E4E7;
            color: #111111;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            cursor: pointer;
            font-weight: 600;
        }
        .statement-content pre {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 13px;
            line-height: 1.6;
            white-space: pre-wrap;
        }

        /* Print styles */
        @media print {
            body { background: #FFFFFF !important; color: #000000 !important; }
            .header, .quick-actions, .chat-card, .modal-actions { display: none !important; }
            .modal-overlay {
                position: static !important;
                background: none !important;
                display: block !important;
                padding: 0 !important;
            }
            .modal-card {
                box-shadow: none !important;
                border: none !important;
                max-width: 100% !important;
                padding: 0 !important;
            }
        }
    </style>
</head>
<body>
    <header class="header">
        <div class="brand">
            <img src="/emblem.gif" alt="Swivel" />
            <div class="brand-title">Swivel Books Assistant</div>
        </div>
        <div class="badge">ONLINE</div>
    </header>

    <div class="main-container">
        <div class="quick-actions">
            <button class="quick-btn" onclick="triggerQuick('Check my inbox')">📥 Check my inbox</button>
            <button class="quick-btn" onclick="triggerQuick('Print October statement')">🖨️ Print October statement</button>
            <button class="quick-btn" onclick="triggerQuick('What do we still owe?')">💳 What do we still owe?</button>
            <button class="quick-btn" onclick="triggerQuick('Show me the problems')">⚠️ Show me the problems</button>
            <button class="quick-btn" onclick="viewStatementModal()" style="margin-left: auto; border-color: var(--sky); color: var(--sky);">📄 View Printable Statement</button>
        </div>

        <div class="chat-card">
            <div id="chat-messages" class="chat-messages">
                <div class="message msg-assistant">
                    {{INITIAL_GREETING}}
                </div>
            </div>

            <form class="chat-input-bar" onsubmit="handleSend(event)">
                <input id="chat-input" class="chat-input" type="text" placeholder="Ask a question about your books..." autocomplete="off" />
                <button id="send-btn" class="btn-send" type="submit">Send</button>
            </form>
        </div>
    </div>

    <!-- Printable Statement Modal -->
    <div id="statement-modal" class="modal-overlay">
        <div class="modal-card">
            <div class="modal-actions">
                <button class="print-btn" onclick="window.print()">🖨️ Print Statement</button>
                <button class="close-btn" onclick="closeStatementModal()">Close</button>
            </div>
            <div class="statement-content">
                <pre id="statement-pre">Loading statement...</pre>
            </div>
        </div>
    </div>

    <script>
        const msgContainer = document.getElementById("chat-messages");
        const chatInput = document.getElementById("chat-input");
        const sendBtn = document.getElementById("send-btn");
        const modal = document.getElementById("statement-modal");
        const statementPre = document.getElementById("statement-pre");

        function renderCiteTags(text) {
            return text.replace(/(^|[^\\w-])(?!PO-)(?=[A-Z0-9-]*[A-Za-z])(?=[A-Z0-9-]*\\d)([A-Z0-9]{2,8}(?:-[A-Z0-9]{1,8})+)(?=[^\\w-]|$)/g, '$1<span class="cite-tag" data-invoice="$2" role="button" tabindex="0">$2</span>');
        }

        function appendMessage(text, role) {
            const div = document.createElement("div");
            div.className = "message " + (role === "user" ? "msg-user" : "msg-assistant");
            if (role === "user") {
                div.textContent = text;
            } else {
                div.innerHTML = renderCiteTags(text);
            }
            msgContainer.appendChild(div);
            msgContainer.scrollTop = msgContainer.scrollHeight;
        }

        // Delegated click handler on the chat log to look up clicked invoice IDs
        msgContainer.addEventListener("click", function(e) {
            const cite = e.target.closest(".cite-tag, [data-invoice]");
            if (!cite) return;
            const invId = cite.getAttribute("data-invoice") || cite.textContent.trim();
            if (invId) {
                triggerQuick("Show me invoice " + invId);
            }
        });

        // Keyboard accessibility for cite-tag buttons
        msgContainer.addEventListener("keydown", function(e) {
            if (e.key === "Enter" || e.key === " ") {
                const cite = e.target.closest(".cite-tag, [data-invoice]");
                if (cite) {
                    e.preventDefault();
                    cite.click();
                }
            }
        });

        async function handleSend(e) {
            if (e) e.preventDefault();
            const text = chatInput.value.trim();
            if (!text) return;

            appendMessage(text, "user");
            chatInput.value = "";
            chatInput.disabled = true;
            sendBtn.disabled = true;

            try {
                const res = await fetch("/api/chat", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ message: text })
                });
                const data = await res.json();
                appendMessage(data.reply, "assistant");
                if (text.toLowerCase().includes("print") && text.toLowerCase().includes("statement")) {
                    viewStatementModal();
                }
            } catch (err) {
                appendMessage("Error communicating with assistant. Please try again.", "assistant");
            } finally {
                chatInput.disabled = false;
                sendBtn.disabled = false;
                chatInput.focus();
            }
        }

        function triggerQuick(text) {
            chatInput.value = text;
            handleSend();
        }

        async function viewStatementModal() {
            modal.classList.add("open");
            statementPre.textContent = "Loading official statement...";
            try {
                const res = await fetch("/api/statement?month=October");
                const data = await res.json();
                statementPre.textContent = data.printable_text;
            } catch (e) {
                statementPre.textContent = "Failed to load statement.";
            }
        }

        function closeStatementModal() {
            modal.classList.remove("open");
        }

        async function triggerGoogleOAuth() {
            const btn = document.getElementById("btn-google-oauth");
            if (btn) {
                btn.disabled = true;
                btn.textContent = "⏳ Waiting for Google Sign-In in browser...";
            }
            try {
                const res = await fetch("/api/onboarding/oauth", { method: "POST" });
                const data = await res.json();
                if (data.success) {
                    appendMessage("✅ " + data.reply, "assistant");
                } else {
                    appendMessage("❌ " + data.error, "assistant");
                    if (data.retry_allowed && btn) {
                        btn.disabled = false;
                        btn.textContent = "🔑 Retry Sign in with Google";
                    }
                }
            } catch (err) {
                appendMessage("❌ Error during sign-in: " + err, "assistant");
                if (btn) {
                    btn.disabled = false;
                    btn.textContent = "🔑 Sign in with Google";
                }
            }
        }
    </script>
</body>
</html>
"""

STATEMENT_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Swivel Financial Statement — October 2026</title>
    <style>
        body {
            background-color: #FFFFFF;
            color: #111111;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            padding: 40px;
            max-width: 840px;
            margin: 0 auto;
        }
        .actions {
            margin-bottom: 24px;
        }
        button {
            background: #111111;
            color: #FFFFFF;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            cursor: pointer;
            font-weight: 600;
        }
        pre {
            font-size: 13px;
            line-height: 1.6;
            white-space: pre-wrap;
        }
        @media print {
            .actions { display: none; }
            body { padding: 0; }
        }
    </style>
</head>
<body>
    <div class="actions">
        <button onclick="window.print()">🖨️ Print Statement</button>
        <button onclick="window.location.href='/'" style="background: #E4E4E7; color: #111111; margin-left: 8px;">Back to Assistant</button>
    </div>
    <pre>{{STATEMENT_TEXT}}</pre>
</body>
</html>
"""

class AssistantServerHandler(BaseHTTPRequestHandler):
    """HTTP request handler for Swivel Owner Assistant."""

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            status = get_status(books=self.server.books)
            greeting_html = compute_greeting(status)
            rendered_html = PAGE_HTML.replace("{{INITIAL_GREETING}}", greeting_html)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(rendered_html.encode("utf-8"))
        elif parsed.path == "/api/status":
            status = get_status(books=self.server.books)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(status).encode("utf-8"))
        elif parsed.path == "/statement":
            stmt = self.server.books.statement("October")
            html = STATEMENT_PAGE_HTML.replace("{{STATEMENT_TEXT}}", stmt["printable_text"])
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
        elif parsed.path == "/api/statement":
            query = parse_qs(parsed.query)
            month = query.get("month", [None])[0]
            stmt = self.server.books.statement(month)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(stmt).encode("utf-8"))
        elif parsed.path in ("/emblem.gif", "/logo.gif", "/swivel_emblem_loop.gif"):
            from src.paths import resolve_data_path
            logo_path = resolve_data_path("swivel_emblem_loop.gif")
            if not os.path.exists(logo_path):
                logo_path = resolve_data_path("src/swivel_emblem_loop.gif")
            if os.path.exists(logo_path):
                self.send_response(200)
                self.send_header("Content-Type", "image/gif")
                self.end_headers()
                with open(logo_path, "rb") as f:
                    self.wfile.write(f.read())
            else:
                self.send_response(404)
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/chat":
            content_len = int(self.headers.get("Content-Length", 0))
            post_body = self.rfile.read(content_len).decode("utf-8")
            try:
                data = json.loads(post_body)
                user_msg = data.get("message", "")
            except Exception:
                user_msg = ""

            status = get_status(books=self.server.books)
            if not status.get("configured") and not status.get("books_data_present"):
                from .onboarding import handle_onboarding_message
                res = handle_onboarding_message(
                    user_msg,
                    transport=getattr(self.server, "oauth_transport", None),
                )
            else:
                res = self.server.chat.ask(user_msg)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(res).encode("utf-8"))
        elif parsed.path == "/api/onboarding/oauth":
            from .onboarding import handle_onboarding_oauth
            res = handle_onboarding_oauth(
                transport=getattr(self.server, "oauth_transport", None),
                open_browser=getattr(self.server, "open_browser", True),
                signin_fn=getattr(self.server, "oauth_signin_fn", None),
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(res).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

class AssistantServer(HTTPServer):
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8010,
        books = None,
        chat = None,
        oauth_transport = None,
        open_browser: bool = True,
        oauth_signin_fn = None,
    ):
        self.books = books or get_books()
        self.chat = chat or OwnerChat(books=self.books)
        self.oauth_transport = oauth_transport
        self.open_browser = open_browser
        self.oauth_signin_fn = oauth_signin_fn
        super().__init__((host, port), AssistantServerHandler)

def run_server(host: str = "127.0.0.1", port: int = 8010):
    server = AssistantServer(host=host, port=port)
    print(f"[*] Swivel Books Assistant listening at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] Shutting down assistant server.")
    finally:
        server.server_close()

def main():
    parser = argparse.ArgumentParser(description="Swivel Owner Assistant Server")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host address to bind (e.g. 127.0.0.1 or Tailscale IP)")
    parser.add_argument("--port", type=int, default=8010, help="Port to listen on (default 8010)")
    args = parser.parse_args()

    run_server(host=args.host, port=args.port)

if __name__ == "__main__":
    main()
