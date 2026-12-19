"""Shared test helpers for decision client transport and rerank suites."""

from __future__ import annotations

import json
from typing import Any

import pytest

from essay_writer.research import safe_url


def _enable_live_rerank(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "1")


def _resp(payload: dict[str, Any], status: int = 200) -> safe_url.Response:
    return safe_url.Response(
        status, {"Content-Type": "application/json"}, json.dumps(payload).encode()
    )
