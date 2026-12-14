"""Deterministic workflow and gate engine for essay-writer vNext."""

from __future__ import annotations

from essay_writer.engine.gates import (
    GateReport,
    count_manuscript_words,
    run_unified_gates,
)

__all__ = [
    "GateReport",
    "count_manuscript_words",
    "run_unified_gates",
]
