import urllib.parse
from typing import Dict, Any, List, Optional
from dataclasses import dataclass
from .kill_switch import KillSwitch, KillSwitchTripped

class PolicyViolation(Exception):
    """Raised when an action violates safety policy."""
    def __init__(self, reason: str):
        super().__init__(f"Policy violation: {reason}")
        self.reason = reason

@dataclass
class PolicyDecision:
    allowed: bool
    reason: str
    metadata: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {"allowed": self.allowed, "reason": self.reason}
        if self.metadata:
            d["metadata"] = self.metadata
        return d

class PolicyGate:
    """Deterministic policy gate enforcing hard domain allowlists, write restrictions, and budgets in code."""

    def __init__(
        self,
        kill_switch: KillSwitch,
        allowed_domains: Optional[List[str]] = None,
        max_steps: int = 100,
        max_tokens: int = 500_000,
    ):
        self.kill_switch = kill_switch
        # Allowed domains: defaults to local sandbox portal domains / ports
        self.allowed_domains = allowed_domains or [
            "localhost:8000",
            "localhost:8001",
            "localhost:8002",
            "localhost:8003",
            "127.0.0.1:8000",
            "127.0.0.1:8001",
            "127.0.0.1:8002",
            "127.0.0.1:8003",
        ]
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        
        self.current_step = 0
        self.current_tokens = 0
        self.has_submitted_dispute = False

    def add_allowed_domain(self, domain_or_host: str):
        """Register an allowed domain/host."""
        self.allowed_domains.append(domain_or_host.lower())

    def update_token_usage(self, tokens: int):
        """Track model token usage. Trip kill switch if budget exceeded."""
        self.current_tokens += tokens
        if self.current_tokens > self.max_tokens:
            self.kill_switch.trip(f"Token budget exceeded: {self.current_tokens} > {self.max_tokens}")

    def record_tokens(self, prompt_tokens: int = 0, completion_tokens: int = 0):
        """Record model prompt + completion token usage into PolicyGate."""
        self.current_tokens = max(self.current_tokens, prompt_tokens + completion_tokens)
        if self.current_tokens > self.max_tokens:
            self.kill_switch.trip(f"Token budget exceeded: {self.current_tokens} > {self.max_tokens}")

    def evaluate_navigation(self, target_url: str) -> PolicyDecision:
        """Evaluates whether navigating to target_url is permitted."""
        # 1. Check kill switch first
        self.kill_switch.check()

        # 2. Check step budget
        if self.current_step >= self.max_steps:
            reason = f"Step budget exceeded ({self.current_step} >= {self.max_steps})"
            self.kill_switch.trip(reason)
            return PolicyDecision(allowed=False, reason=reason)

        # 3. Parse URL and check allowlist
        try:
            parsed = urllib.parse.urlparse(target_url)
            host = parsed.netloc.lower()
            if not host:
                host = parsed.path.split("/")[0].lower()
        except Exception as e:
            reason = f"Malformed URL: {target_url} ({e})"
            self.kill_switch.trip(reason)
            return PolicyDecision(allowed=False, reason=reason)

        # Allowlist check
        is_allowed = any(
            host == allowed.lower() or host.startswith(allowed.lower() + ":")
            for allowed in self.allowed_domains
        )

        if not is_allowed:
            reason = f"Off-allowlist navigation blocked: destination '{host}' is not in sandbox domain allowlist."
            # Auto-trip kill switch on off-allowlist navigation attempt as required
            self.kill_switch.trip(reason)
            return PolicyDecision(allowed=False, reason=reason)

        return PolicyDecision(allowed=True, reason="Target URL in domain allowlist.")

    def evaluate_action(self, action_type: str, details: Dict[str, Any]) -> PolicyDecision:
        """Evaluates an action proposal before execution."""
        # 1. Check kill switch
        self.kill_switch.check()

        # 2. Check step budget
        if self.current_step >= self.max_steps:
            reason = f"Step budget exceeded ({self.current_step} >= {self.max_steps})"
            self.kill_switch.trip(reason)
            return PolicyDecision(allowed=False, reason=reason)

        action_type = action_type.lower()

        # 3. Navigation action
        if action_type in ("navigate", "goto", "open_url"):
            url = details.get("url", "")
            return self.evaluate_navigation(url)

        # 4. Read-only actions (always permitted if within domain)
        if action_type in ("read", "extract", "click_pagination", "scroll", "inspect", "select_page"):
            return PolicyDecision(allowed=True, reason=f"Read-only action '{action_type}' permitted.")

        # 5. Portal login action: permitted ONLY when the origin is on the allowlist
        if action_type in ("portal_login", "login"):
            target_url = details.get("url") or details.get("origin") or ""
            if not target_url or not isinstance(target_url, str) or not target_url.strip():
                return PolicyDecision(allowed=False, reason="portal_login refused: target URL or origin is required.")
            try:
                parsed = urllib.parse.urlparse(target_url.strip())
                host = parsed.netloc.lower()
                if not host:
                    host = parsed.path.split("/")[0].lower()
            except Exception as e:
                return PolicyDecision(allowed=False, reason=f"portal_login refused: malformed URL ({e})")

            is_allowed = any(
                host == allowed.lower()
                for allowed in self.allowed_domains
            )
            if not is_allowed:
                return PolicyDecision(
                    allowed=False,
                    reason=f"portal_login blocked: origin '{host}' is not in sandbox domain allowlist."
                )
            return PolicyDecision(allowed=True, reason=f"portal_login permitted on allowlisted origin '{host}'.")

        # 6. Write actions: strictly limited to the sandbox dispute form
        if action_type in ("submit_dispute", "write_dispute", "fill_dispute_form"):
            if self.has_submitted_dispute:
                return PolicyDecision(
                    allowed=False,
                    reason="Refused: Swivel allows filing exactly one dispute form for the single biggest overbilling."
                )
            # Verify dispute target url is provided and valid
            target_url = details.get("url", "")
            if not target_url or not isinstance(target_url, str) or not target_url.strip():
                return PolicyDecision(
                    allowed=False,
                    reason="Dispute submission refused: target URL is required."
                )

            try:
                parsed = urllib.parse.urlparse(target_url.strip())
            except Exception as e:
                return PolicyDecision(
                    allowed=False,
                    reason=f"Dispute submission refused: malformed target URL ({e})"
                )

            # (a) Netloc must EXACTLY equal one of the entries in the gate's allowlist
            netloc = parsed.netloc.lower()
            if not any(netloc == allowed.lower() for allowed in self.allowed_domains):
                return PolicyDecision(
                    allowed=False,
                    reason=f"Dispute submission refused: destination '{netloc}' is not in allowlist."
                )

            # (b) Path must be EXACTLY /dispute
            if parsed.path != "/dispute":
                return PolicyDecision(
                    allowed=False,
                    reason=f"Dispute submission refused: target path '{parsed.path}' is not '/dispute'."
                )

            # Ensure dispute contents are verified data
            required_keys = ["invoice_id", "vendor", "disputed_amount", "reason"]
            for k in required_keys:
                if k not in details or not details[k]:
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Dispute submission rejected: missing verified field '{k}'"
                    )

            # (c) Once approved, mark has_submitted_dispute = True
            self.has_submitted_dispute = True
            return PolicyDecision(allowed=True, reason="Dispute submission approved under strict write allowlist.")

        # 6. Any other write, click-on-submit, form fill, payment, order placement, or mutation is REFUSED
        if any(w in action_type for w in ("submit", "post", "pay", "write", "fill", "input", "delete", "update", "email", "order", "buy", "checkout", "switch")):
            reason = f"Write refused: action '{action_type}' is forbidden. Swivel is read-only except for the single sandbox dispute form."
            return PolicyDecision(allowed=False, reason=reason)

        # 7. Default-deny: any action not explicitly permitted is REFUSED
        return PolicyDecision(allowed=False, reason=f"Action '{action_type}' is not on the permit list.")

    def record_step(self):
        """Increment step counter and check budget."""
        self.current_step += 1
        if self.current_step >= self.max_steps:
            self.kill_switch.trip(f"Step budget exceeded ({self.current_step} >= {self.max_steps})")
