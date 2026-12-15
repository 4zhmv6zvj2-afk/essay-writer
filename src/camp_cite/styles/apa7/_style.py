"""Bundled style configuration for APA 7th Edition."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

_STYLE = files("camp_cite.styles.apa7").joinpath("style.json")
_BASE_STYLE: dict[str, Any] | None = None


def load_style() -> dict[str, Any]:
    """Load and return a shallow copy of the bundled APA 7th style configuration."""
    global _BASE_STYLE
    if _BASE_STYLE is None:
        loaded = json.loads(_STYLE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("The APA 7th citation style file is not an object.")
        _BASE_STYLE = loaded
    return dict(_BASE_STYLE)
