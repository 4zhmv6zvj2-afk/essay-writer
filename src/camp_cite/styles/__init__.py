"""Style plugin subpackage for Camp Cite."""

from __future__ import annotations

from camp_cite.styles.base import (
    BaseStylePlugin,
    DetectionReferenceLine,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    ReferenceAuthorYearSplit,
    StyleDetectionScore,
    StyleDetectionSignals,
    StylePlugin,
)

__all__ = [
    "BaseStylePlugin",
    "DetectionReferenceLine",
    "ExtractedCitationInfo",
    "InTextCheckContext",
    "ParsedReferenceInfo",
    "ReferenceAuthorYearSplit",
    "StyleDetectionScore",
    "StyleDetectionSignals",
    "StylePlugin",
]
