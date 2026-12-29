"""Read-only MCP resource definitions for the writer and isolated reviewer servers."""

from __future__ import annotations

from typing import Final

from mcp import types
from mcp.shared.exceptions import MCPError

from essay_ui import UI_SOURCES_MIME, UI_SOURCES_URI, load_sources_html
from essay_writer.mcp.schemas import vnext_reviewer_rules

REVIEWER_RULES_URI: Final[str] = "essay-writer://reviewer/rules"
REVIEWER_RULES_MIME: Final[str] = "text/plain; charset=utf-8"


def list_writer_resources() -> types.ListResourcesResult:
    """Return read-only MCP resources exposed by the writer server."""
    return types.ListResourcesResult(
        resources=[
            types.Resource(
                uri=UI_SOURCES_URI,
                name="Essay Writer",
                title="Essay Writer",
                description=(
                    "Companion view for essay progress, citations & sources, writing sheet, and draft review."
                ),
                mime_type=UI_SOURCES_MIME,
                _meta={"ui": {"prefersBorder": False}},
            )
        ]
    )


def read_writer_resource(uri: str) -> types.ReadResourceResult:
    """Read a writer server resource by URI, refusing unknown URIs cleanly."""
    if uri != UI_SOURCES_URI:
        raise MCPError(-32002, "Resource not found.")
    try:
        html = load_sources_html()
    except (ValueError, OSError):
        raise MCPError(
            types.INTERNAL_ERROR,
            "Essay Writer UI resource is unavailable.",
        ) from None
    return types.ReadResourceResult(
        contents=[
            types.TextResourceContents(
                uri=UI_SOURCES_URI,
                mime_type=UI_SOURCES_MIME,
                text=html,
                _meta={"ui": {"prefersBorder": False}},
            )
        ]
    )


def list_reviewer_resources() -> types.ListResourcesResult:
    """Return read-only MCP resources exposed by the isolated reviewer server."""
    return types.ListResourcesResult(
        resources=[
            types.Resource(
                uri=REVIEWER_RULES_URI,
                name="Reviewer Rules",
                title="Reviewer Rules",
                description=(
                    "Pure independent review standards for claim-support checks, rubric feedback, "
                    "and natural voice without tool-calling steps."
                ),
                mime_type=REVIEWER_RULES_MIME,
            )
        ]
    )


def read_reviewer_resource(uri: str) -> types.ReadResourceResult:
    """Read a reviewer server resource by URI, refusing unknown URIs cleanly."""
    if uri != REVIEWER_RULES_URI:
        raise MCPError(-32002, "Resource not found.")
    return types.ReadResourceResult(
        contents=[
            types.TextResourceContents(
                uri=REVIEWER_RULES_URI,
                mime_type=REVIEWER_RULES_MIME,
                text=vnext_reviewer_rules(),
            )
        ]
    )
