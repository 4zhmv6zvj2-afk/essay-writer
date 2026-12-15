"""Bundled style configuration for UK Cite Them Right Harvard Referencing."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

_STYLE = files("camp_cite.styles.harvard_ctr").joinpath("style.json")
_BASE_STYLE: dict[str, Any] | None = None


def load_style() -> dict[str, Any]:
    """Edition, source, and the labels for Cite Them Right Harvard."""
    global _BASE_STYLE
    if _BASE_STYLE is None:
        loaded = json.loads(_STYLE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("The citation style file is not an object.")
        _BASE_STYLE = loaded
    return dict(_BASE_STYLE)
