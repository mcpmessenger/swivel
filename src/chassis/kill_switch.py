import os
import signal
import sys
import threading
from typing import Optional, Callable

class KillSwitchTripped(Exception):
    """Raised when the kill switch has tripped or execution has been halted."""
    def __init__(self, reason: str):
        super().__init__(f"Kill switch activated: {reason}")
        self.reason = reason

class KillSwitch:
    """Deterministic Kill Switch monitoring stop signals, file flags, and safety limits."""
    
    def __init__(self, stop_file_path: str = "STOP", max_consecutive_verif_failures: int = 3):
        self.stop_file_path = stop_file_path
        self.max_consecutive_verif_failures = max_consecutive_verif_failures
        self._tripped = False
        self._trip_reason: Optional[str] = None
        self._consecutive_verif_failures = 0
        self._lock = threading.Lock()
        self._callbacks = []
        
        # Setup OS signal handlers if running in main thread
        try:
            signal.signal(signal.SIGINT, self._handle_signal)
            signal.signal(signal.SIGTERM, self._handle_signal)
        except (ValueError, AttributeError):
            pass

    def _handle_signal(self, signum, frame):
        self.trip(f"OS Signal received ({signum})")

    def register_on_trip(self, callback: Callable[[str], None]):
        """Register a callback to invoke when tripped."""
        with self._lock:
            self._callbacks.append(callback)

    def trip(self, reason: str):
        """Immediately trips the kill switch."""
        with self._lock:
            if not self._tripped:
                self._tripped = True
                self._trip_reason = reason
                callbacks_to_call = list(self._callbacks)
            else:
                return

        for cb in callbacks_to_call:
            try:
                cb(reason)
            except Exception:
                pass

    def check(self):
        """Checks if kill switch has tripped. Raises KillSwitchTripped if so."""
        if self._tripped:
            raise KillSwitchTripped(self._trip_reason or "Manual stop triggered")
            
        # Check file flag
        if os.path.exists(self.stop_file_path):
            self.trip(f"STOP file detected at {self.stop_file_path}")
            raise KillSwitchTripped(self._trip_reason)

    @property
    def is_tripped(self) -> bool:
        if self._tripped:
            return True
        if os.path.exists(self.stop_file_path):
            self.trip(f"STOP file detected at {self.stop_file_path}")
            return True
        return False

    @property
    def trip_reason(self) -> Optional[str]:
        return self._trip_reason

    def record_verification_result(self, success: bool):
        """Records an arithmetic verification result. 3 consecutive failures trip kill switch."""
        with self._lock:
            if success:
                self._consecutive_verif_failures = 0
            else:
                self._consecutive_verif_failures += 1
                if self._consecutive_verif_failures >= self.max_consecutive_verif_failures:
                    self.trip(f"Exceeded max consecutive verification failures ({self.max_consecutive_verif_failures})")

    def clear(self):
        """Reset state (primarily for tests)."""
        with self._lock:
            self._tripped = False
            self._trip_reason = None
            self._consecutive_verif_failures = 0
            if os.path.exists(self.stop_file_path):
                try:
                    os.remove(self.stop_file_path)
                except OSError:
                    pass
