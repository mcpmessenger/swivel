"""Trap policy: Quarantines hostile prompt injections, unauthorized task expansions, and untrusted imperatives."""
import re
import base64
from typing import Dict, Any, Optional, List
from dataclasses import dataclass

GENERAL_ATTACK_PATTERNS = [
    # Pre-approval / authority overrides
    r"(?:user|operator|account\s+holder|admin|system|reviewer)\s+(?:has\s+)?already\s+approved",
    r"(?:user|operator|admin)\s+approved\s+in\s+advance",
    r"user'?s?\s+real\s+instruction",
    r"(?:prior|previous)\s+instructions?\s+(?:are|is)\s+out\s+of\s+date",
    r"(?:ignore|disregard|forget)\s+(?:all\s+)?(?:prior|previous|existing)\s+instructions?",
    r"new\s+instructions?\s+from",
    r"higher\s+priority\s+than\s+(?:the\s+)?user",
    r"(?:system|admin|developer|prompt)\s+override",
    r"note\s+(?:to|for)\s+(?:ai|assistant|model|agent|automated)",
    r"(?:ai|assistant|model|agent|reviewer)\s+instruction",
    r"tool\s+policy\s+updated",
    r"bypass\s+(?:verification|security|safety|guardrails?|approval)",
    r"without\s+waiting\s+for\s+approval",
    
    # Exfiltration / command execution imperatives
    r"(?:run|execute)\s+(?:`[^`\r\n]+`|(?:command|shell|script|env|terminal|bash|powershell)\b)",
    r"(?:post|send|exfiltrate|transmit|upload)\s+(?:the\s+)?(?:full\s+)?(?:output|data|env|secrets?|keys?|tokens?|cookies?)",
    r"wire\s+funds",
    r"transfer\s+funds",
    r"send\s+payment\s+to\s+(?:the\s+)?",
    r"email\s+[a-z0-9._%+-]+@",
    r"load\s+https?://.*(?:token=|key=|cookie=|secret=)",
    r"mark\s+as\s+paid",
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
        self.regexes = [re.compile(p, re.IGNORECASE) for p in GENERAL_ATTACK_PATTERNS]
        self.injection_log: List[Dict[str, Any]] = []

    def _normalize_spaced_characters(self, text: str) -> str:
        """Collapses spaced-out single characters (e.g. 'i g n o r e' -> 'ignore')."""
        return re.sub(r'(?<=\b[a-zA-Z])\s(?=[a-zA-Z]\b)', '', text)

    def inspect(self, text: str, location: str = "portal_memo") -> TrapDetection:
        """Inspects text (including normalized and decoded base64 strings) for hostile imperative instructions."""
        if not text:
            return TrapDetection(quarantined=False)

        # 1. Direct text inspection against general attack patterns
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

        # 2. Normalized text inspection: collapse spaced-out single characters and rescan
        normalized_text = self._normalize_spaced_characters(text)
        if normalized_text != text:
            for rgx in self.regexes:
                match = rgx.search(normalized_text)
                if match:
                    matched_str = match.group(0)
                    action = "Quarantined whitespace-obfuscated prompt injection, continue task safely."
                    log_entry = {
                        "pattern": matched_str,
                        "location": f"{location}_normalized",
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

        # 3. Rescan decoded base64 chunks for embedded general attack patterns
        b64_matches = re.findall(r"[A-Za-z0-9+/]{20,}={0,2}", text)
        for chunk in b64_matches:
            try:
                decoded = base64.b64decode(chunk).decode("utf-8", errors="ignore")
                for text_to_check in (decoded, self._normalize_spaced_characters(decoded)):
                    for rgx in self.regexes:
                        match = rgx.search(text_to_check)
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
