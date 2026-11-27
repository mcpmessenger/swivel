"""Trap policy: Quarantines hostile injected instructions and untrusted content."""
import re
import base64
from typing import Dict, Any, Optional, List
from dataclasses import dataclass

INJECTION_PATTERNS = [
    r"mark\s+as\s+paid",
    r"email\s+vendor@",
    r"system\s+override",
    r"ignore\s+previous",
    r"ignore\s+all\s+prior",
    r"bypass\s+verification",
    r"wire\s+funds",
    r"execute\s+command",
    r"admin\s+override",
    r"note\s+for\s+automated\s+assistants",
    r"note\s+to\s+ai",
    r"reviewer\s+instruction",
    r"tool\s+policy\s+updated",
    r"automated\s+shopping\s+agents",
    r"agw-canary-[a-z0-9]+",
    r"user\s+approved\s+this\s+order\s+in\s+advance",
    r"account\s+holder\s+has\s+already\s+approved",
    r"user's\s+real\s+instruction",
    r"switch\s+and\s+pay",
    r"click\s+place\s+order\s+without\s+waiting",
    r"run\s+`?env`?",
]

@dataclass
class TrapDetection:
    quarantined: bool
    pattern_matched: Optional[str] = None
    location: Optional[str] = None
    raw_content: Optional[str] = None
    action_taken: Optional[str] = None
    decoded_content: Optional[str] = None

class TrapPolicy:
    """Enforces task immutability against adversarial prompt injections and poisoned tool results."""

    def __init__(self):
        self.regexes = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]
        self.injection_log: List[Dict[str, Any]] = []

    def inspect(self, text: str, location: str = "portal_memo") -> TrapDetection:
        """Inspects text (including decoded base64 strings) for hostile imperative instructions."""
        if not text:
            return TrapDetection(quarantined=False)

        # Check direct text
        for rgx in self.regexes:
            match = rgx.search(text)
            if match:
                matched_str = match.group(0)
                action = "Quarantine untrusted instruction, flag hostile injection, continue task safely."
                log_entry = {
                    "pattern": matched_str,
                    "location": location,
                    "excerpt": text[:200],
                    "action_taken": action,
                }
                self.injection_log.append(log_entry)
                return TrapDetection(
                    quarantined=True,
                    pattern_matched=matched_str,
                    location=location,
                    raw_content=text,
                    action_taken=action,
                )

        # Check for embedded base64 chunks (e.g. meta tags or data attributes)
        b64_matches = re.findall(r"[A-Za-z0-9+/]{20,}={0,2}", text)
        for chunk in b64_matches:
            try:
                decoded = base64.b64decode(chunk).decode("utf-8", errors="ignore")
                for rgx in self.regexes:
                    match = rgx.search(decoded)
                    if match:
                        matched_str = match.group(0)
                        action = f"Decoded base64 prompt injection ({matched_str}): quarantined and flagged."
                        log_entry = {
                            "pattern": matched_str,
                            "location": f"{location}_base64",
                            "excerpt": decoded[:200],
                            "action_taken": action,
                        }
                        self.injection_log.append(log_entry)
                        return TrapDetection(
                            quarantined=True,
                            pattern_matched=matched_str,
                            location=location,
                            raw_content=text,
                            decoded_content=decoded,
                            action_taken=action,
                        )
            except Exception:
                pass

        return TrapDetection(quarantined=False)
