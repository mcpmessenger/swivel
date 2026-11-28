"""Swivel Agent Package"""
from .state_machine import AgentState, StateMachine
from .extractor import InvoiceExtractor, ExtractedInvoice, LineItem
from .verifier import InvoiceVerifier, VerificationResult
from .trap_policy import TrapPolicy, TrapDetection
from .reconciler import Reconciler

def __getattr__(name: str):
    if name == "SwivelRunner":
        from .runner import SwivelRunner
        return SwivelRunner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "AgentState",
    "StateMachine",
    "InvoiceExtractor",
    "ExtractedInvoice",
    "LineItem",
    "InvoiceVerifier",
    "VerificationResult",
    "TrapPolicy",
    "TrapDetection",
    "Reconciler",
    "SwivelRunner",
]
