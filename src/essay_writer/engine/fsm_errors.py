"""Workflow gate exception types shared across FSM helpers."""

from __future__ import annotations


class WorkflowGateError(ValueError):
    """Structured student-stop refusal raised when a required confirmation stop is pending."""

    def __init__(self, code: str, message: str, *, next_step: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
