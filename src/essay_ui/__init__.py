"""Standalone, stdlib-only MCP App view models and bundled UI resource loader."""

from __future__ import annotations

from essay_ui.resources import (
    MAX_UI_HTML_BYTES,
    OS_ROOT_SYMLINK_NAMES,
    UI_SOURCES_ENV_VAR,
    UI_SOURCES_MIME,
    UI_SOURCES_URI,
    load_sources_html,
    resolve_sources_html_override,
)
from essay_ui.sources_model import (
    SOURCES_VIEW_SCHEMA_VERSION,
    DecisionAuditLane,
    DecisionAuditSummary,
    EssayProjectOption,
    SourceCardView,
    SourceDecisionVerdicts,
    SourceDraftCitation,
    SourceReviewNote,
    SourcesCounts,
    SourceStatus,
    SourcesViewPayload,
    SourceUsageClaim,
    SourceUsageSection,
    SourceVerificationStatus,
    SupportsToDict,
    build_sources_view,
)

__all__ = [
    "MAX_UI_HTML_BYTES",
    "OS_ROOT_SYMLINK_NAMES",
    "SOURCES_VIEW_SCHEMA_VERSION",
    "UI_SOURCES_ENV_VAR",
    "UI_SOURCES_MIME",
    "UI_SOURCES_URI",
    "DecisionAuditLane",
    "DecisionAuditSummary",
    "EssayProjectOption",
    "SourceCardView",
    "SourceDecisionVerdicts",
    "SourceDraftCitation",
    "SourceReviewNote",
    "SourceStatus",
    "SourceUsageClaim",
    "SourceUsageSection",
    "SourceVerificationStatus",
    "SourcesCounts",
    "SourcesViewPayload",
    "SupportsToDict",
    "build_sources_view",
    "load_sources_html",
    "resolve_sources_html_override",
]
