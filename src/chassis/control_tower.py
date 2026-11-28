import os
import json
import threading
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Optional, Dict, Any
from .kill_switch import KillSwitch
from .policy_gate import PolicyGate
from .trace import AuditTrace

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Swivel Control Tower</title>
    <style>
        :root {
            --bg: #0A0A0B;
            --card: #131316;
            --text: #F4F4F5;
            --text-dim: #A1A1AA;
            --border: #26262B;
            --danger: #ef4444;
            --danger-hover: #dc2626;
            --success: #10b981;
            --warning: #f59e0b;
            --accent: #38bdf8;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }
        body { background: var(--bg); color: var(--text); padding: 24px; min-height: 100vh; }
        .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; }
        .title { font-size: 24px; font-weight: 700; letter-spacing: -0.5px; display: flex; align-items: center; gap: 12px; }
        .badge { font-size: 12px; padding: 4px 10px; border-radius: 9999px; text-transform: uppercase; font-weight: bold; }
        .badge-active { background: #064e3b; color: #34d399; border: 1px solid #059669; }
        .badge-stopped { background: #7f1d1d; color: #fca5a5; border: 1px solid #b91c1c; }
        .stop-btn {
            background: var(--danger);
            color: white;
            border: 1px solid #b91c1c;
            padding: 4px 10px;
            font-size: 12px;
            font-weight: bold;
            border-radius: 9999px;
            text-transform: uppercase;
            cursor: pointer;
            box-shadow: 0 2px 6px rgba(239, 68, 68, 0.3);
            transition: all 0.15s ease-in-out;
        }
        .stop-btn:hover { background: var(--danger-hover); }
        .stop-btn:active { transform: translateY(1px); }
        .stop-btn:disabled { opacity: 0.5; cursor: not-allowed; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; margin-bottom: 24px; }
        .card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 16px; }
        .card-label { font-size: 12px; color: var(--text-dim); text-transform: uppercase; margin-bottom: 8px; }
        .card-value { font-size: 24px; font-weight: bold; color: var(--accent); }
        .feed { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 16px; max-height: 400px; overflow-y: auto; }
        .feed-title { font-size: 14px; font-weight: bold; margin-bottom: 12px; display: flex; justify-content: space-between; }
        .event-item { font-size: 12px; border-bottom: 1px solid var(--border); padding: 8px 0; }
        .event-item:last-child { border-bottom: none; }
        .event-meta { color: var(--text-dim); display: flex; gap: 8px; }
        .event-allowed { color: var(--success); font-weight: bold; }
        .event-blocked { color: var(--danger); font-weight: bold; }
    </style>
</head>
<body>
    <div class="header">
        <div class="title">
            <img src="/logo.gif" alt="Swivel" style="height: 64px; width: 64px; display: block;" />
            <span>// CONTROL TOWER</span>
            <span id="run-status" class="badge badge-active">MONITORING</span>
        </div>
        <button id="btn-stop" class="stop-btn" onclick="tripStop()">STOP</button>
    </div>

    <div class="grid">
        <div class="card">
            <div class="card-label">Current State</div>
            <div id="stat-state" class="card-value">IDLE</div>
        </div>
        <div class="card">
            <div class="card-label">Step Count / Budget</div>
            <div id="stat-steps" class="card-value">0 / 100</div>
        </div>
        <div class="card">
            <div class="card-label">Token Consumption</div>
            <div id="stat-tokens" class="card-value">0 / 500k</div>
        </div>
        <div class="card">
            <div class="card-label">Active Portal URL</div>
            <div id="stat-url" class="card-value" style="font-size: 14px; word-break: break-all;">-</div>
        </div>
    </div>

    <div class="feed">
        <div class="feed-title">
            <span>TAMPER-EVIDENT AUDIT TRAIL STREAM</span>
            <span id="feed-hash" style="font-size: 11px; color: var(--text-dim);">Genesis Hash Active</span>
        </div>
        <div id="events-list">
            <div style="color: var(--text-dim); padding: 12px 0;">Awaiting agent steps...</div>
        </div>
    </div>

    <script>
        async function fetchStatus() {
            try {
                const res = await fetch('/api/status');
                if (!res.ok) return;
                const data = await res.json();
                
                document.getElementById('stat-state').innerText = data.state;
                document.getElementById('stat-steps').innerText = `${data.step} / ${data.max_steps}`;
                document.getElementById('stat-tokens').innerText = `${data.tokens.toLocaleString()} / ${(data.max_tokens / 1000).toFixed(0)}k`;
                document.getElementById('stat-url').innerText = data.current_url || 'N/A';
                
                const statusBadge = document.getElementById('run-status');
                const stopBtn = document.getElementById('btn-stop');
                if (data.is_tripped) {
                    statusBadge.innerText = 'TRIPPED: ' + (data.trip_reason || 'STOPPED');
                    statusBadge.className = 'badge badge-stopped';
                    stopBtn.disabled = true;
                    stopBtn.innerText = 'HALTED';
                } else {
                    statusBadge.innerText = data.state === 'COMPLETED' ? 'COMPLETED' : 'ACTIVE';
                    statusBadge.className = data.state === 'COMPLETED' ? 'badge badge-active' : 'badge badge-active';
                }

                if (data.events && data.events.length > 0) {
                    document.getElementById('feed-hash').innerText = 'Tip Hash: ' + data.events[data.events.length - 1].hash.substring(0, 16) + '...';
                    const listEl = document.getElementById('events-list');
                    listEl.innerHTML = data.events.slice().reverse().map(e => `
                        <div class="event-item">
                            <div class="event-meta">
                                <span>[Step ${e.step}]</span>
                                <span>[${e.state}]</span>
                                <span class="${e.policy_gate.allowed ? 'event-allowed' : 'event-blocked'}">
                                    GATE: ${e.policy_gate.allowed ? 'PASS' : 'BLOCKED'} (${e.policy_gate.reason})
                                </span>
                            </div>
                            <div style="margin-top: 4px; color: var(--text);"><strong>Action:</strong> ${JSON.stringify(e.action)}</div>
                            <div style="color: var(--text-dim); font-size: 11px;">SHA256: ${e.hash}</div>
                        </div>
                    `).join('');
                }
            } catch (e) {
                console.error("Poll error", e);
            }
        }

        async function tripStop() {
            if (confirm("Confirm immediate EMERGENCY STOP of Swivel agent?")) {
                await fetch('/api/stop', { method: 'POST' });
                fetchStatus();
            }
        }

        setInterval(fetchStatus, 500);
        fetchStatus();
    </script>
</body>
</html>
"""

class ControlTowerHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy HTTP server logs in console
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(DASHBOARD_HTML.encode("utf-8"))
        elif parsed.path == "/api/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            status_data = self.server.control_tower.get_status()
            self.wfile.write(json.dumps(status_data).encode("utf-8"))
        elif parsed.path in ("/logo.gif", "/swivel_logo_loop.gif", "/emblem.gif", "/swivel_emblem_loop.gif"):
            logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "swivel_emblem_loop.gif")
            if not os.path.exists(logo_path):
                logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "swivel_logo_loop.gif")
            if not os.path.exists(logo_path):
                logo_path = os.path.join(os.getcwd(), "src", "swivel_emblem_loop.gif")
            if not os.path.exists(logo_path):
                logo_path = os.path.join(os.getcwd(), "src", "swivel_logo_loop.gif")
            if os.path.exists(logo_path):
                self.send_response(200)
                self.send_header("Content-Type", "image/gif")
                self.send_header("Cache-Control", "no-cache")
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
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/stop":
            self.server.control_tower.trip_stop("Operator clicked EMERGENCY STOP on Control Tower")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "stopped", "message": "Kill switch tripped"}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

class ControlTower:
    """Embedded Control Tower monitoring server and operator UI."""

    def __init__(
        self,
        kill_switch: KillSwitch,
        policy_gate: PolicyGate,
        audit_trace: Optional[AuditTrace] = None,
        port: int = 8000,
        host: str = "127.0.0.1",
    ):
        self.kill_switch = kill_switch
        self.policy_gate = policy_gate
        self.audit_trace = audit_trace
        self.port = port
        self.host = host
        
        self.state = "IDLE"
        self.current_url = ""
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def trip_stop(self, reason: str = "Stopped via Control Tower"):
        self.kill_switch.trip(reason)

    def set_trace(self, audit_trace: AuditTrace):
        self.audit_trace = audit_trace

    def update_state(self, state: str, current_url: Optional[str] = None):
        self.state = state
        if current_url:
            self.current_url = current_url

    def update_tokens(self, tokens: int):
        """Update token count on policy gate / status readout."""
        self.policy_gate.current_tokens = max(self.policy_gate.current_tokens, tokens)

    def record_tokens(self, prompt_tokens: int = 0, completion_tokens: int = 0):
        """Record prompt + completion tokens into policy gate."""
        self.policy_gate.record_tokens(prompt_tokens, completion_tokens)

    def get_status(self) -> Dict[str, Any]:
        events = [e.to_dict() for e in self.audit_trace.events] if self.audit_trace else []
        return {
            "state": self.state,
            "step": self.policy_gate.current_step,
            "max_steps": self.policy_gate.max_steps,
            "tokens": self.policy_gate.current_tokens,
            "max_tokens": self.policy_gate.max_tokens,
            "current_url": self.current_url,
            "is_tripped": self.kill_switch.is_tripped,
            "trip_reason": self.kill_switch.trip_reason,
            "events": events[-20:],  # return last 20 events
        }

    def start(self):
        """Starts the control tower HTTP server in a background daemon thread."""
        self._server = HTTPServer((self.host, self.port), ControlTowerHandler)
        self._server.control_tower = self
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        """Stops the control tower server."""
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
