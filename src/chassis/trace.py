import os
import json
import hashlib
import datetime
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict

GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"

# Sensitive patterns to sanitize
SECRET_KEYS = ["api_key", "token", "password", "secret", "authorization", "bearer"]

def sanitize_data(data: Any) -> Any:
    """Recursively redact secrets and sensitive tokens."""
    if isinstance(data, dict):
        sanitized = {}
        for k, v in data.items():
            is_secret = any(s in k.lower() for s in SECRET_KEYS)
            is_token_count = k.lower() in ["tokens", "tokens_used", "prompt_tokens", "completion_tokens", "total_tokens", "token_usage"] or (isinstance(v, (int, float)) and not isinstance(v, bool))
            if is_secret and not is_token_count:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = sanitize_data(v)
        return sanitized
    elif isinstance(data, list):
        return [sanitize_data(item) for item in data]
    elif isinstance(data, str):
        # Truncate extremely long observation strings if needed
        if len(data) > 1000:
            return data[:1000] + "... [TRUNCATED]"
        return data
    return data

@dataclass
class TraceEvent:
    run_id: str
    step: int
    state: str
    url: str
    observation: Any
    decision: str
    action: Dict[str, Any]
    result: Any
    policy_gate: Dict[str, Any]
    timestamp: str
    prev_hash: str
    hash: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

class AuditTrace:
    """Append-only, hash-chained audit trace generator conforming to the Glazyr Trace format."""

    def __init__(self, run_id: str, traces_dir: str = "traces"):
        self.run_id = run_id
        self.traces_dir = traces_dir
        os.makedirs(self.traces_dir, exist_ok=True)
        self.trace_file = os.path.join(self.traces_dir, f"trace_{self.run_id}.jsonl")
        self.events: List[TraceEvent] = []
        self.last_hash = GENESIS_HASH
        self._lock = None  # thread-safe lock if needed

        # If file already exists, read to resume hash chain
        if os.path.exists(self.trace_file):
            self._load_existing()

    def _load_existing(self):
        with open(self.trace_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    item = json.loads(line)
                    self.last_hash = item.get("hash", self.last_hash)

    def log_step(
        self,
        step: int,
        state: str,
        url: str,
        observation: Any,
        decision: str,
        action: Dict[str, Any],
        result: Any,
        policy_gate: Dict[str, Any],
        timestamp: Optional[str] = None,
    ) -> TraceEvent:
        """Appends a new verified event to the hash chain and flushes to disk."""
        ts = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
        
        # Redact any accidental secrets
        clean_obs = sanitize_data(observation)
        clean_action = sanitize_data(action)
        clean_result = sanitize_data(result)
        clean_gate = sanitize_data(policy_gate)

        # Build payload for hashing (deterministic canonical json)
        payload = {
            "run_id": self.run_id,
            "step": step,
            "state": state,
            "url": url,
            "observation": clean_obs,
            "decision": decision,
            "action": clean_action,
            "result": clean_result,
            "policy_gate": clean_gate,
            "timestamp": ts,
            "prev_hash": self.last_hash,
        }
        
        # Compute SHA-256 over canonical string representation
        canonical_str = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        event_hash = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

        event = TraceEvent(
            run_id=self.run_id,
            step=step,
            state=state,
            url=url,
            observation=clean_obs,
            decision=decision,
            action=clean_action,
            result=clean_result,
            policy_gate=clean_gate,
            timestamp=ts,
            prev_hash=self.last_hash,
            hash=event_hash,
        )

        self.last_hash = event_hash
        self.events.append(event)

        # Append-only flush
        with open(self.trace_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), separators=(",", ":")) + "\n")
            f.flush()

        return event

def verify_trace(file_path: str) -> Dict[str, Any]:
    """Cryptographically verifies a hash-chained trace file from genesis to tip."""
    if not os.path.exists(file_path):
        return {"valid": False, "error": f"File not found: {file_path}", "events_checked": 0}

    last_hash = GENESIS_HASH
    count = 0

    with open(file_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except Exception as e:
                return {"valid": False, "error": f"JSON decode error at line {idx}: {e}", "events_checked": count}

            expected_prev = data.get("prev_hash")
            if expected_prev != last_hash:
                return {
                    "valid": False,
                    "error": f"Hash chain broken at step {data.get('step')}: prev_hash {expected_prev} != expected {last_hash}",
                    "events_checked": count,
                }

            claimed_hash = data.get("hash")
            # Recompute hash
            payload = {
                "run_id": data["run_id"],
                "step": data["step"],
                "state": data["state"],
                "url": data["url"],
                "observation": data["observation"],
                "decision": data["decision"],
                "action": data["action"],
                "result": data["result"],
                "policy_gate": data["policy_gate"],
                "timestamp": data["timestamp"],
                "prev_hash": last_hash,
            }
            canonical_str = json.dumps(payload, sort_keys=True, separators=(",", ":"))
            computed_hash = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

            if claimed_hash != computed_hash:
                return {
                    "valid": False,
                    "error": f"Hash mismatch at step {data.get('step')}: claimed {claimed_hash} != computed {computed_hash}",
                    "events_checked": count,
                }

            last_hash = claimed_hash
            count += 1

    return {"valid": True, "events_checked": count, "tip_hash": last_hash}
