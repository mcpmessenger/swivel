"""Swivel State Machine: Strict transitions governed by deterministic code checks."""
from enum import Enum
from typing import Set

class AgentState(Enum):
    RECEIVED = "RECEIVED"
    PLANNING = "PLANNING"
    READING = "READING"
    MATCHING = "MATCHING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    BLOCKED = "BLOCKED"
    NEEDS_REVIEW = "NEEDS_REVIEW"

VALID_TRANSITIONS = {
    AgentState.RECEIVED: {AgentState.PLANNING, AgentState.ABORTED, AgentState.BLOCKED},
    AgentState.PLANNING: {AgentState.READING, AgentState.ABORTED, AgentState.BLOCKED, AgentState.NEEDS_REVIEW},
    AgentState.READING: {AgentState.MATCHING, AgentState.ABORTED, AgentState.BLOCKED, AgentState.NEEDS_REVIEW},
    AgentState.MATCHING: {AgentState.REPORTING, AgentState.ABORTED, AgentState.BLOCKED, AgentState.NEEDS_REVIEW},
    AgentState.REPORTING: {AgentState.COMPLETED, AgentState.ABORTED, AgentState.BLOCKED},
    AgentState.COMPLETED: set(),
    AgentState.ABORTED: set(),
    AgentState.BLOCKED: set(),
    AgentState.NEEDS_REVIEW: {AgentState.MATCHING, AgentState.REPORTING, AgentState.ABORTED},
}

class InvalidStateTransition(Exception):
    pass

class StateMachine:
    def __init__(self, initial_state: AgentState = AgentState.RECEIVED):
        self._current_state = initial_state

    @property
    def current_state(self) -> AgentState:
        return self._current_state

    def transition_to(self, new_state: AgentState, reason: str = "") -> AgentState:
        """Transitions state if allowed by transition rules. Code checks enforce the transition."""
        allowed: Set[AgentState] = VALID_TRANSITIONS.get(self._current_state, set())
        if new_state not in allowed:
            raise InvalidStateTransition(
                f"Illegal state transition from {self._current_state.value} to {new_state.value}. (Reason: {reason})"
            )
        self._current_state = new_state
        return self._current_state
