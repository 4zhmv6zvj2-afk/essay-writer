"""Style configuration facade for Cite Them Right Harvard Referencing."""

from __future__ import annotations

from camp_cite.styles.harvard_ctr import load_style

HANDBOOK_NAME = "docs/referencing-harvard.md"

__all__ = ["HANDBOOK_NAME", "load_style"]
