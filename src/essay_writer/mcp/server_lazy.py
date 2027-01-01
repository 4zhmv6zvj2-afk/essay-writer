"""Lazy symbol loaders for ``essay_writer.mcp.server_vnext``.

Defers heavy writer-only modules (``pypdfium2``, ``python-docx``, ``lxml``,
``research.*``, ``install.*``, ``engine.*``, and ``tool_*`` handlers) until first
dispatch or explicit attribute lookup while keeping all imports static (zero
dynamic import calls).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def _load_confirm_mw() -> Any:
    import essay_writer.mcp.confirm_mw as mod

    return mod


def _load_compile_deliverables() -> Any:
    from essay_writer.engine.compiler import compile_deliverables

    return compile_deliverables


def _load_resume_status() -> Any:
    from essay_writer.engine.fsm import resume_status

    return resume_status


def _load_research_providers() -> Any:
    from essay_writer.engine.research_ops import ResearchProviders

    return ResearchProviders


def _load_essay_setup() -> Any:
    from essay_writer.install.setup import essay_setup

    return essay_setup


def _load_apply_update() -> Any:
    from essay_writer.install.update import apply_update

    return apply_update


def _load_check_update() -> Any:
    from essay_writer.install.update import check_update

    return check_update


def _load_internal_deferred_keys() -> Any:
    from essay_writer.mcp.action_keys import INTERNAL_DEFERRED_KEYS

    return INTERNAL_DEFERRED_KEYS


def _load_reject_unknown_tool_args() -> Any:
    from essay_writer.mcp.action_keys import reject_unknown_tool_args

    return reject_unknown_tool_args


def _load_reject_wire_or_schema_args() -> Any:
    from essay_writer.mcp.action_keys import reject_wire_or_schema_args

    return reject_wire_or_schema_args


def _load_error_result() -> Any:
    from essay_writer.mcp.common import error_result

    return error_result


def _load_exception_result() -> Any:
    from essay_writer.mcp.common import exception_result

    return exception_result


def _load_make_result() -> Any:
    from essay_writer.mcp.common import make_result

    return make_result


def _load_optional_str() -> Any:
    from essay_writer.mcp.common import optional_str

    return optional_str


def _load_sanitize_student_text() -> Any:
    from essay_writer.mcp.common import sanitize_student_text

    return sanitize_student_text


def _load_store_for() -> Any:
    from essay_writer.mcp.common import store_for

    return store_for


def _load_handle_camp_cite() -> Any:
    from essay_writer.mcp.tool_camp_cite import handle_camp_cite

    return handle_camp_cite


def _load_handle_compile() -> Any:
    from essay_writer.mcp.tool_compile import handle_compile

    return handle_compile


def _load_handle_draft() -> Any:
    from essay_writer.mcp.tool_draft import handle_draft

    return handle_draft


def _load_handle_intake() -> Any:
    from essay_writer.mcp.tool_intake import handle_intake

    return handle_intake


def _load_handle_project() -> Any:
    from essay_writer.mcp.tool_project import handle_project

    return handle_project


def _load_handle_research() -> Any:
    from essay_writer.mcp.tool_research import handle_research

    return handle_research


def _load_handle_review() -> Any:
    from essay_writer.mcp.tool_review import handle_review

    return handle_review


def _load_handle_system() -> Any:
    from essay_writer.mcp.tool_system import handle_system

    return handle_system


def _load_handle_ui_delete_archived() -> Any:
    from essay_writer.mcp.tool_ui_delete_archived import handle_ui_delete_archived

    return handle_ui_delete_archived


def _load_handle_ui_draft_edit_sentence() -> Any:
    from essay_writer.mcp.tool_ui_draft import handle_ui_draft_edit_sentence

    return handle_ui_draft_edit_sentence


def _load_handle_ui_draft_save_section() -> Any:
    from essay_writer.mcp.tool_ui_draft import handle_ui_draft_save_section

    return handle_ui_draft_save_section


def _load_handle_ui_draft_state() -> Any:
    from essay_writer.mcp.tool_ui_draft import handle_ui_draft_state

    return handle_ui_draft_state


def _load_dispatch_ui_sources_tool() -> Any:
    from essay_writer.mcp.tool_ui_sources import dispatch_ui_sources_tool

    return dispatch_ui_sources_tool


def _load_handle_ui_writing_sheet() -> Any:
    from essay_writer.mcp.tool_ui_writing_sheet import handle_ui_writing_sheet

    return handle_ui_writing_sheet


def _load_resolve_staged_tx() -> Any:
    from essay_writer.mcp.transactions import resolve_staged_tx

    return resolve_staged_tx


def _load_safe_mark_chat_fallback() -> Any:
    from essay_writer.mcp.tx_fallback import safe_mark_chat_fallback

    return safe_mark_chat_fallback


def _load_safe_record_dispatch_chat_fallback() -> Any:
    from essay_writer.mcp.tx_fallback import safe_record_dispatch_chat_fallback

    return safe_record_dispatch_chat_fallback


def _load_essay_download_leftovers() -> Any:
    from essay_writer.research.downloads import essay_download_leftovers

    return essay_download_leftovers


def _load_essay_research_full() -> Any:
    from essay_writer.research.research import essay_research_full

    return essay_research_full


def _load_essay_research_summary() -> Any:
    from essay_writer.research.research import essay_research_summary

    return essay_research_summary


def _load_check_two_registry_existence() -> Any:
    from essay_writer.research.resolvers import check_two_registry_existence

    return check_two_registry_existence


def _load_essay_dig() -> Any:
    from essay_writer.research.search import essay_dig

    return essay_dig


def _load_openalex_snowball() -> Any:
    from essay_writer.research.snowball import openalex_snowball

    return openalex_snowball


def _load_essay_handoff() -> Any:
    from essay_writer.workspace.sequence_handoff import essay_handoff

    return essay_handoff


def _load_normalize_version_target() -> Any:
    from essay_writer.workspace.vnext_projects import normalize_version_target

    return normalize_version_target


def _load_essay_project_delete() -> Any:
    from essay_writer.workspace.vnext_projects import vnext_project_delete

    return vnext_project_delete


def _load_upload_unassigned_file() -> Any:
    from essay_writer.workspace.vnext_projects import vnext_upload_unassigned

    return vnext_upload_unassigned


def _load_essay_voice_profile() -> Any:
    from essay_writer.workspace.voice_profile import essay_voice_profile

    return essay_voice_profile


_LAZY_LOADERS: dict[str, Callable[[], Any]] = {
    "confirm_mw": _load_confirm_mw,
    "compile_deliverables": _load_compile_deliverables,
    "resume_status": _load_resume_status,
    "ResearchProviders": _load_research_providers,
    "essay_setup": _load_essay_setup,
    "apply_update": _load_apply_update,
    "check_update": _load_check_update,
    "INTERNAL_DEFERRED_KEYS": _load_internal_deferred_keys,
    "reject_unknown_tool_args": _load_reject_unknown_tool_args,
    "reject_wire_or_schema_args": _load_reject_wire_or_schema_args,
    "error_result": _load_error_result,
    "exception_result": _load_exception_result,
    "make_result": _load_make_result,
    "optional_str": _load_optional_str,
    "sanitize_student_text": _load_sanitize_student_text,
    "store_for": _load_store_for,
    "handle_camp_cite": _load_handle_camp_cite,
    "handle_compile": _load_handle_compile,
    "handle_draft": _load_handle_draft,
    "handle_intake": _load_handle_intake,
    "handle_project": _load_handle_project,
    "handle_research": _load_handle_research,
    "handle_review": _load_handle_review,
    "handle_system": _load_handle_system,
    "handle_ui_delete_archived": _load_handle_ui_delete_archived,
    "handle_ui_draft_edit_sentence": _load_handle_ui_draft_edit_sentence,
    "handle_ui_draft_save_section": _load_handle_ui_draft_save_section,
    "handle_ui_draft_state": _load_handle_ui_draft_state,
    "dispatch_ui_sources_tool": _load_dispatch_ui_sources_tool,
    "handle_ui_writing_sheet": _load_handle_ui_writing_sheet,
    "resolve_staged_tx": _load_resolve_staged_tx,
    "safe_mark_chat_fallback": _load_safe_mark_chat_fallback,
    "safe_record_dispatch_chat_fallback": _load_safe_record_dispatch_chat_fallback,
    "essay_download_leftovers": _load_essay_download_leftovers,
    "essay_research_full": _load_essay_research_full,
    "essay_research_summary": _load_essay_research_summary,
    "check_two_registry_existence": _load_check_two_registry_existence,
    "essay_dig": _load_essay_dig,
    "openalex_snowball": _load_openalex_snowball,
    "essay_handoff": _load_essay_handoff,
    "normalize_version_target": _load_normalize_version_target,
    "essay_project_delete": _load_essay_project_delete,
    "upload_unassigned_file": _load_upload_unassigned_file,
    "essay_voice_profile": _load_essay_voice_profile,
}


def resolve_server_vnext_symbol(name: str) -> Any:
    """Resolve one lazy ``server_vnext`` symbol or raise ``AttributeError``."""
    loader = _LAZY_LOADERS.get(name)
    if loader is None:
        raise AttributeError(f"module 'essay_writer.mcp.server_vnext' has no attribute {name!r}")
    return loader()
