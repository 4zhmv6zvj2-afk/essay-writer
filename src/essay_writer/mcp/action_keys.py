"""Per-action argument allowlists and runtime schema checks for vNext MCP tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from essay_writer.mcp.common import error_result
from essay_writer.mcp.schemas import (
    REVIEWER_TOOL_SPECS,
    WRITER_APP_TOOL_NAMES,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_SPECS,
)
from essay_writer.mcp.ui_schema_check import (
    format_unexpected_keys,
    validate_ui_action_keys,
    validate_ui_schema_node,
)
from essay_writer.mcp.wire_guards import reject_wire_db_path

INTERNAL_DEFERRED_KEYS: Final[frozenset[str]] = frozenset({"db_path"})

_ESSAY_PROJECT_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_project", "list"): frozenset({"action", "essay_id", "module", "view"}),
    ("essay_project", "create"): frozenset(
        {"action", "module", "number", "file_path", "source_path", "brief_text"}
    ),
    ("essay_project", "resume"): frozenset({"action", "essay_id"}),
    ("essay_project", "clone"): frozenset(
        {
            "action",
            "essay_id",
            "module",
            "parent",
            "version",
            "start_stage",
            "fresh_start",
            "file_path",
            "source_path",
            "reopen_archived_module",
            "stage_preview",
            "step",
        }
    ),
    ("essay_project", "archive"): frozenset({"action", "module"}),
    ("essay_project", "unarchive"): frozenset({"action", "module"}),
    ("essay_project", "delete"): frozenset(
        {"action", "essay_id", "module", "version", "where", "localPaths"}
    ),
    ("essay_project", "export"): frozenset({"action", "essay_id", "archive_path", "step"}),
    ("essay_project", "import"): frozenset({"action", "essay_id", "archive_path", "step"}),
}

_ESSAY_INTAKE_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_intake", "read_brief"): frozenset({"action", "essay_id", "brief_text"}),
    ("essay_intake", "save_contract"): frozenset(
        {
            "action",
            "essay_id",
            "contract",
            "question",
            "question_localized",
            "title_localized",
            "genre",
            "referencing_style",
            "min_words",
            "max_words",
            "target_words",
            "tolerance",
            "exclude_in_text_citations",
            "required_headings",
            "rubric_criteria",
            "cover_fields",
            "cover_field_values",
            "cover_spec",
            "layout_justified",
            "anonymous_marking",
            "registration_required",
            "gather_floor",
        }
    ),
    ("essay_intake", "voice_profile_read"): frozenset({"action", "essay_id"}),
    ("essay_intake", "voice_profile_save"): frozenset(
        {
            "action",
            "essay_id",
            "profile",
            "sample_paths",
            "source_labels",
            "sample_text",
            "preset",
            "mode",
            "save_global",
        }
    ),
    ("essay_intake", "voice_profile_clear"): frozenset({"action", "essay_id", "step"}),
    ("essay_intake", "upload_file"): frozenset(
        {
            "action",
            "essay_id",
            "name",
            "source_path",
            "file_path",
            "module",
            "step",
            "create",
            "rollForward",
            "parent",
            "version",
            "start_stage",
            "reopen_archived_module",
            "stage_preview",
            "reading",
        }
    ),
}

_ESSAY_RESEARCH_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_research", "search"): frozenset(
        {
            "action",
            "essay_id",
            "query",
            "question",
            "backfill_abstracts",
            "smallerQuestions",
            "target_words",
            "gather_floor",
            "step",
        }
    ),
    ("essay_research", "download_remaining"): frozenset(
        {"action", "essay_id", "candidate_papers", "step"}
    ),
    ("essay_research", "check_pdfs"): frozenset({"action", "essay_id", "candidate_papers"}),
    ("essay_research", "open_source"): frozenset(
        {"action", "essay_id", "locator", "source_id", "source_path", "doi", "offset", "max_chars"}
    ),
    ("essay_research", "snowball"): frozenset(
        {"action", "essay_id", "seed_dois", "source_ids", "max_prior", "max_later"}
    ),
    ("essay_research", "summarize"): frozenset({"action", "essay_id", "topic", "step"}),
    ("essay_research", "critical_review"): frozenset({"action", "essay_id", "topic", "step"}),
    ("essay_research", "save_evidence"): frozenset({"action", "essay_id", "evidence", "records"}),
    ("essay_research", "add_pdf"): frozenset(
        {
            "action",
            "essay_id",
            "source_path",
            "locator",
            "author",
            "year",
            "title",
            "doi",
            "source_type",
            "publisher",
            "container_title",
            "title_casing",
            "source_origin",
            "volume",
            "issue",
            "pages",
            "article_number",
            "edition",
            "place",
            "institution",
            "report_number",
            "conference_name",
            "conference_location",
            "conference_date",
            "archive",
            "archive_id",
            "version",
            "url",
            "accessed",
            "published_date",
            "subtitle",
            "editors",
            "translators",
        }
    ),
    ("essay_research", "prune_evidence"): frozenset({"action", "essay_id", "drop_source_ids"}),
    ("essay_research", "save_claim_graph"): frozenset(
        {"action", "essay_id", "claim_graph", "thesis_or_purpose", "nodes", "section_guides"}
    ),
    ("essay_research", "approve_plan"): frozenset(
        {"action", "essay_id", "step", "stage_preview", "skip_writing_sheet"}
    ),
    ("essay_research", "lint_claim_graph"): frozenset(
        {"action", "essay_id", "claim_graph", "thesis_or_purpose", "nodes"}
    ),
}

_ESSAY_DRAFT_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_draft", "writing_sheet_create"): frozenset(
        {
            "action",
            "essay_id",
            "title",
            "sections",
            "word_target",
            "voice_hint",
            "copy_to_documents",
        }
    ),
    ("essay_draft", "writing_sheet_import"): frozenset(
        {"action", "essay_id", "seed_notes", "markdown", "sections", "source_path"}
    ),
    ("essay_draft", "writing_sheet_skip"): frozenset(
        {"action", "essay_id", "reason", "stage_preview", "step"}
    ),
    ("essay_draft", "next_section"): frozenset({"action", "essay_id", "section_id"}),
    ("essay_draft", "commit_section"): frozenset(
        {
            "action",
            "essay_id",
            "section_id",
            "heading",
            "body_markdown",
            "actor",
            "heading_locked",
            "visuals",
            "title",
            "summary",
            "word_count_acknowledged",
            "stage_preview",
            "step",
        }
    ),
    ("essay_draft", "confirm_action"): frozenset(
        {"action", "essay_id", "tx_id", "note", "reason", "start_stage"}
    ),
    ("essay_draft", "discard_action"): frozenset({"action", "essay_id", "tx_id", "note"}),
    ("essay_draft", "acknowledge_word_count"): frozenset({"action", "essay_id"}),
    ("essay_draft", "gates"): frozenset({"action", "essay_id", "word_count_acknowledged"}),
    ("essay_draft", "trim_check"): frozenset({"action", "essay_id", "section_id", "body_markdown"}),
}

_ESSAY_COMPILE_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_compile", "preview"): frozenset({"action", "essay_id"}),
    ("essay_compile", "approve_draft"): frozenset(
        {"action", "essay_id", "ir_sha256", "stage_preview", "step"}
    ),
    ("essay_compile", "compile"): frozenset(
        {"action", "essay_id", "output_dir", "copy_to_documents", "documents_dir"}
    ),
    ("essay_compile", "track_changes"): frozenset(
        {
            "action",
            "essay_id",
            "from_version",
            "to_version",
            "output_dir",
            "copy_to_documents",
            "documents_dir",
        }
    ),
}

_ESSAY_SYSTEM_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_system", "health"): frozenset({"action", "essay_id"}),
    ("essay_system", "setup"): frozenset(
        {
            "action",
            "step",
            "app_path",
            "kb1_path",
            "consensus_api_key",
            "unpaywall_email",
            "openalex_api_key",
            "acknowledge_skipped_searches",
            "consensus_plan",
        }
    ),
    ("essay_system", "update"): frozenset(
        {"action", "mode", "confirm", "force", "verify_signature"}
    ),
    ("essay_system", "backups"): frozenset({"action", "essay_id", "mode", "snapshot", "reason"}),
    ("essay_system", "support_bundle"): frozenset({"action", "essay_id", "output_path"}),
    ("essay_system", "copy_to_documents"): frozenset(
        {"action", "essay_id", "source_path", "documents_dir"}
    ),
    ("essay_system", "set_language"): frozenset({"action", "essay_id", "ui_language"}),
}

_CAMP_CITE_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("camp_cite", "styles"): frozenset({"action"}),
    ("camp_cite", "generate"): frozenset(
        {
            "action",
            "style_id",
            "sources",
            "allow_online_lookup",
            "output_docx",
            "overwrite",
            "list_all_authors_in_refs",
            "strict_accessed_date",
            "force_accessed_with_doi",
        }
    ),
    ("camp_cite", "check"): frozenset(
        {"action", "style_id", "sources", "file_path", "text", "body", "references"}
    ),
    ("camp_cite", "extract_pdf"): frozenset({"action", "file_path", "allow_online_lookup"}),
    ("camp_cite", "convert"): frozenset(
        {
            "action",
            "target_style",
            "style_id",
            "source_style",
            "allow_online_lookup",
            "allow_flatten_fields",
            "output_docx",
            "overwrite",
            "file_path",
            "text",
            "body",
            "references",
        }
    ),
}

_ESSAY_REVIEW_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("essay_review", "inspect"): frozenset({"action", "essay_id"}),
    ("essay_review", "record_verdict"): frozenset(
        {
            "action",
            "essay_id",
            "ir_sha256",
            "passed",
            "rubric_rows",
            "claim_support_notes",
            "examiner_summary",
            "craft_findings",
            "revision_tickets",
        }
    ),
}

ACTION_ALLOWED_KEYS: Final[dict[tuple[str, str], frozenset[str]]] = {
    **_ESSAY_PROJECT_KEYS,
    **_ESSAY_INTAKE_KEYS,
    **_ESSAY_RESEARCH_KEYS,
    **_ESSAY_DRAFT_KEYS,
    **_ESSAY_COMPILE_KEYS,
    **_ESSAY_SYSTEM_KEYS,
    **_CAMP_CITE_KEYS,
    **_ESSAY_REVIEW_KEYS,
}

_MAIN_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    spec.name for spec in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)
)
_UNKNOWN_ACTION_ESSAY_ID_TOOLS: Final[frozenset[str]] = frozenset(
    {"essay_research", "essay_draft", "essay_compile", "essay_review"}
)

_UI_TOOL_SCHEMAS: Final[dict[str, Mapping[str, Any]]] = {
    spec.name: spec.input_schema for spec in WRITER_APP_TOOL_SPECS
}


def _invalid_input(tool_name: str, action: str, message: str) -> types.CallToolResult:
    return error_result(tool_name, action or "unknown", "invalid-input", message)


def reject_unknown_tool_args(
    tool_name: str,
    arguments: Any,
    *,
    ignore_keys: frozenset[str] = frozenset(),
) -> types.CallToolResult | None:
    """Reject unknown keys on main tools and enforce runtime schemas on ``essay_ui_*`` tools."""
    if arguments is None:
        args: Mapping[str, Any] = {}
    elif isinstance(arguments, Mapping):
        args = arguments
    else:
        return _invalid_input(tool_name, "unknown", "Tool arguments must be an object.")

    if tool_name == "essay_research" and not args:
        return None

    raw_action = args.get("action")
    action = raw_action if isinstance(raw_action, str) else ""

    if tool_name in _MAIN_TOOL_NAMES:
        if "action" in args and (
            not isinstance(raw_action, str) or raw_action != raw_action.strip()
        ):
            return _invalid_input(
                tool_name,
                "unknown",
                "Parameter 'action' must be a trimmed string.",
            )
        allowed = ACTION_ALLOWED_KEYS.get((tool_name, action))
        if allowed is None:
            allowed = (
                frozenset({"action", "essay_id"})
                if tool_name in _UNKNOWN_ACTION_ESSAY_ID_TOOLS
                else frozenset({"action"})
            )
        unknown = sorted(str(k) for k in args if k not in allowed and k not in ignore_keys)
        if unknown:
            scope = (
                f"{tool_name}({action})"
                if (tool_name, action) in ACTION_ALLOWED_KEYS
                else tool_name
            )
            return _invalid_input(
                tool_name,
                action,
                f"Unexpected parameter(s) for {scope}: {format_unexpected_keys(unknown)}.",
            )
        return None

    if tool_name in WRITER_APP_TOOL_NAMES:
        ui_schema = _UI_TOOL_SCHEMAS[tool_name]
        ui_err = validate_ui_schema_node(args, ui_schema, "", ignore_keys=ignore_keys)
        if ui_err is None:
            ui_err = validate_ui_action_keys(tool_name, args, ignore_keys=ignore_keys)
        if ui_err is not None:
            return _invalid_input(tool_name, action, ui_err)
    return None


def reject_wire_or_schema_args(
    tool_name: str,
    arguments: Mapping[str, Any] | None,
) -> types.CallToolResult | None:
    """Enforce ``db_path`` wire guard first, then per-action and UI runtime schema checks."""
    db_refused = reject_wire_db_path(tool_name, arguments)
    if db_refused is not None:
        return db_refused
    return reject_unknown_tool_args(tool_name, arguments)
