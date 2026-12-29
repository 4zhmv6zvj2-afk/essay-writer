"""MCP adapter helper for ``essay_research(action='add_pdf')``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.add_pdf import add_verified_pdf_source
from essay_writer.engine.add_pdf_fields import extract_extra_pdf_fields
from essay_writer.engine.research_ops import ResearchProviders
from essay_writer.mcp.common import (
    default_next_step_for_code,
    error_result,
    make_result,
    optional_str,
    store_for,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import ArchivedSequenceError
from essay_writer.workspace.paths import module_code


def handle_add_pdf_action(
    *,
    seq_id: str,
    args: Mapping[str, Any],
    providers: ResearchProviders,
) -> types.CallToolResult:
    """Validate MCP args, persist a verified PDF with confirmed fields, and format the reply."""
    raw_author = args.get("author")
    if raw_author is not None and not isinstance(raw_author, (str, list, tuple)):
        raise ValueError("author must be a string or list of author strings.")
    raw_year = args.get("year")
    if raw_year is not None and (
        isinstance(raw_year, bool) or not isinstance(raw_year, (str, int))
    ):
        raise ValueError("year must be a 4-digit year string or integer.")
    store = store_for(seq_id, args)
    try:
        added = add_verified_pdf_source(
            store,
            source_path=optional_str(args, "source_path"),
            locator=optional_str(args, "locator"),
            author=raw_author,
            year=raw_year,
            title=optional_str(args, "title"),
            doi=optional_str(args, "doi"),
            source_type=optional_str(args, "source_type"),
            publisher=optional_str(args, "publisher"),
            container_title=optional_str(args, "container_title"),
            extra_fields=extract_extra_pdf_fields(args),
            providers=providers,
        )
    except ArchivedSequenceError as exc:
        code = exc.code or "version-archived-readonly"
        if code == "module-archived":
            try:
                mod = module_code(seq_id)
                next_step = f"Unarchive {mod} first, or reopen it to start a new version."
            except ValueError:
                next_step = default_next_step_for_code(code)
        else:
            next_step = default_next_step_for_code(code)
        return error_result(
            "essay_research",
            "add_pdf",
            code,
            str(exc),
            next_step=next_step,
            essay_id=seq_id,
        )

    if added.duplicate:
        summary = (
            f"Source @{added.source_id} ({added.locator}) is already saved for {seq_id}; "
            "no duplicate was added."
        )
    else:
        summary = f"Added and verified @{added.source_id} ({added.locator}) for {seq_id}."
    if added.retracted:
        summary += (
            " Warning: this source is flagged as retracted in public registries "
            "and cannot be cited."
        )
    if added.needs_metadata:
        summary += (
            " Author or publication year could not be confirmed automatically; "
            "please verify the bibliographic details."
        )
    if added.seal_invalidated:
        summary += (
            " Your previous review sign-off was cleared so the updated source list "
            "can be checked before export."
        )
    payload_data = added.to_dict()
    payload_data["untrusted"] = True
    payload_data["untrusted_notice"] = UNTRUSTED_FENCE
    return make_result(
        tool="essay_research",
        action="add_pdf",
        ok=True,
        summary=summary,
        essay_id=seq_id,
        phase=added.phase,
        data=payload_data,
    )
