"""Style configuration for Cite Them Right Harvard Referencing."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

HANDBOOK_NAME = "docs/referencing-harvard.md"
_STYLE = files("essay_writer.runtime").joinpath("cite-them-right.json")


def load_style() -> dict[str, Any]:
    """Edition, source, and the labels that differ between universities."""
    loaded = json.loads(_STYLE.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("The citation style file is not an object.")
    return loaded
