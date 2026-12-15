"""Standalone Camp Cite MCP tool handler (no essay project or confirm gate required)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import camp_cite
from camp_cite import (
    DocxRefusalError,
    FieldProvenance,
    SourceCard,
    TextDraftInput,
)
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card
from essay_writer.mcp.common import (
    coerce_bool,
    make_result,
    optional_str,
    refuse_absolute_symlink_chain,
    require_str,
    validate_upload_source_path,
)
from essay_writer.research import resolvers
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.paths import refuse_internal_volume, workspace_root

_MAX_QUERY_TITLE_CHARS = 300
_MAX_QUERY_AUTHOR_CHARS = 120


class _EssayWriterMetadataResolver:
    """Opt-in MetadataResolver backed by Essay Writer's free public registries.

    Sends ONLY bibliographic identifiers or short title/author/year metadata —
    never student prose.
    """

    def resolve_doi(self, doi: str) -> SourceCard | None:
        cleaned = doi.strip()
        if not cleaned:
            return None
        record = resolvers.crossref_doi_lookup(cleaned)
        source_tag = FieldProvenance.CROSSREF
        if record is None:
            record = resolvers.doi_org_lookup(cleaned)
        if not isinstance(record, Mapping) or not record:
            return None
        card = source_mapping_to_card(record, source_id="resolved")
        return _tag_resolved_provenance(card, source_tag)

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        clean_title = " ".join(title.strip().split())[:_MAX_QUERY_TITLE_CHARS]
        clean_author = " ".join(author.strip().split())[:_MAX_QUERY_AUTHOR_CHARS]
        if not clean_title:
            return ()
        record = resolvers.crossref_lookup(
            clean_title,
            year=year,
            author=clean_author or None,
        )
        source_tag = FieldProvenance.CROSSREF
        if record is None:
            record = resolvers.openalex_lookup(
                clean_title,
                year=year,
                author=clean_author or None,
            )
            source_tag = FieldProvenance.OPENALEX
        if not isinstance(record, Mapping) or not record:
            return ()
        card = source_mapping_to_card(record, source_id="resolved")
        return (_tag_resolved_provenance(card, source_tag),)


def _tag_resolved_provenance(card: SourceCard, prov_tag: FieldProvenance) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    for key, present in (
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("published_date", card.published_date is not None),
        ("title", bool(card.title.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("pages", bool(card.pages.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
    ):
        if present and key not in prov:
            prov[key] = prov_tag
    return replace(card, field_provenance=prov)


def _reject_unsafe_raw_path(raw: str, *, label: str) -> Path:
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise ValueError(f"That {label} path is not valid.")
    normalized = raw.replace("\\", "/")
    if any(part == ".." for part in normalized.split("/")):
        raise ValueError(f"Parent directory traversal ('..') is not allowed in {label} paths.")
    return Path(raw).expanduser()


def _validate_camp_cite_input_path(raw: str) -> Path:
    path = _reject_unsafe_raw_path(raw, label="file")
    if refuse_internal_volume(path):
        raise ValueError("Files on protected volumes cannot be checked here.")
    refuse_absolute_symlink_chain(path)
    return validate_upload_source_path(path)


def _validate_camp_cite_output_path(raw: str) -> Path:
    path = _reject_unsafe_raw_path(raw, label="output")
    if path.suffix.casefold() != ".docx":
        raise ValueError("The output file path must end with .docx.")
    if refuse_internal_volume(path):
        raise ValueError("Files cannot be saved on protected volumes.")
    refuse_absolute_symlink_chain(path)
    refuse_repo_write(path)
    if path.name.startswith("."):
        raise ValueError("Hidden dot-files cannot be used as output paths.")

    resolved_parent = path.parent.resolve()
    try:
        ew_home = (Path.home() / ".essay-writer").resolve()
        if resolved_parent == ew_home or resolved_parent.is_relative_to(ew_home):
            raise ValueError("Files cannot be saved inside internal Essay Writer settings.")
    except OSError:
        pass

    ws_resolved = workspace_root().resolve()
    in_ws = resolved_parent == ws_resolved or resolved_parent.is_relative_to(ws_resolved)
    parts_to_check = (
        resolved_parent.relative_to(ws_resolved).parts if in_ws else resolved_parent.parts
    )
    if any(part.startswith(".") for part in parts_to_check if part not in {"", "."}):
        raise ValueError("Hidden dot-directories cannot be used as output paths.")

    return path


def _serialize_runs(runs: tuple[camp_cite.TextRun, ...]) -> list[dict[str, Any]]:
    return [
        {
            "text": r.text,
            "italic": r.italic,
            "bold": r.bold,
            "superscript": r.superscript,
            "small_caps": r.small_caps,
        }
        for r in runs
    ]


def _serialize_generate_result(res: camp_cite.GenerateResult) -> dict[str, Any]:
    return {
        "style_id": res.style_id,
        "style_display_name": res.style_display_name,
        "heading": res.heading,
        "layout": {
            "heading_alignment": res.layout.heading_alignment,
            "heading_bold": res.layout.heading_bold,
            "line_spacing": res.layout.line_spacing,
            "page_break_before": res.layout.page_break_before,
            "hanging_indent_inches": res.layout.hanging_indent_inches,
            "space_after_pt": res.layout.space_after_pt,
        },
        "entries": [
            {
                "source_id": entry.source_id,
                "text": entry.text,
                "runs": _serialize_runs(entry.runs),
                "year_display": entry.year_display,
            }
            for entry in res.entries
        ],
        "citations": [
            {
                "source_id": item.source_id,
                "parenthetical": item.parenthetical,
                "narrative": item.narrative,
                "reference_text": item.reference.text,
                "field_provenance": dict(item.field_provenance),
                "missing_fields": list(item.missing_fields),
            }
            for item in res.citations
        ],
        "before_you_submit": list(res.before_you_submit),
        "warnings": list(res.warnings),
        "output_docx": res.output_docx,
        "used_online_lookup": res.used_online_lookup,
    }


def _serialize_check_report(report: camp_cite.CheckReport) -> dict[str, Any]:
    return {
        "style_id": report.style_id,
        "verdict": report.verdict,
        "summary": report.summary,
        "issues": [
            {
                "code": issue.code,
                "severity": issue.severity,
                "message": issue.message,
                "location": issue.location,
                "source_id": issue.source_id,
                "suggestion": issue.suggestion,
            }
            for issue in report.issues
        ],
        "coverage": {
            "body_paragraphs_scanned": report.coverage.body_paragraphs_scanned,
            "tables_scanned": report.coverage.tables_scanned,
            "references_scanned": report.coverage.references_scanned,
            "footnotes_scanned": report.coverage.footnotes_scanned,
            "text_boxes_skipped": report.coverage.text_boxes_skipped,
            "citation_manager_fields_detected": report.coverage.citation_manager_fields_detected,
            "pdf_page_checks_run": report.coverage.pdf_page_checks_run,
            "notes": list(report.coverage.notes),
        },
    }


def handle_camp_cite(args: Mapping[str, Any]) -> Any:
    """Handle standalone ``camp_cite`` MCP calls (``styles``, ``generate``, ``check``)."""
    action = require_str(args, "action", "an action")

    if action == "styles":
        styles_payload: list[dict[str, Any]] = [
            {
                "style_id": meta.style_id,
                "display_name": meta.display_name,
                "family": meta.family,
                "aliases": list(meta.aliases),
                "default_heading": meta.default_heading,
                "edition": meta.edition,
            }
            for meta in camp_cite.list_styles()
        ]
        names = ", ".join(str(item["display_name"]) for item in styles_payload)
        return make_result(
            tool="camp_cite",
            action=action,
            ok=True,
            summary=f"Camp Cite supports {len(styles_payload)} referencing styles: {names}.",
            data={"styles": styles_payload},
        )

    if action == "generate":
        style_id = optional_str(args, "style_id") or optional_str(args, "style") or "harvard_ctr"
        raw_sources = args.get("sources")
        if not isinstance(raw_sources, list) or not raw_sources:
            raise ValueError("Please provide a non-empty 'sources' list to generate references.")
        allow_online = coerce_bool(args.get("allow_online_lookup"), default=False)
        overwrite = coerce_bool(args.get("overwrite"), default=False)
        raw_output_docx = optional_str(args, "output_docx")
        validated_out: Path | None = (
            _validate_camp_cite_output_path(raw_output_docx) if raw_output_docx else None
        )
        resolver = _EssayWriterMetadataResolver() if allow_online else None
        try:
            gen_result = camp_cite.generate(
                raw_sources,
                style_id=style_id,
                resolver=resolver,
                output_docx=validated_out,
                overwrite=overwrite,
            )
        except DocxRefusalError as exc:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code=exc.code,
                summary=exc.reason,
                next_step=exc.next_step,
            )
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

        return make_result(
            tool="camp_cite",
            action=action,
            ok=True,
            summary=gen_result.summary,
            data=_serialize_generate_result(gen_result),
        )

    if action == "check":
        style_id = optional_str(args, "style_id") or optional_str(args, "style") or "harvard_ctr"
        raw_file = optional_str(args, "file_path")
        raw_text = optional_str(args, "text")
        raw_body = optional_str(args, "body")
        raw_refs = optional_str(args, "references")

        target: Path | str | TextDraftInput
        if raw_file:
            target = _validate_camp_cite_input_path(raw_file)
        elif raw_body is not None or raw_refs is not None:
            target = TextDraftInput(body=raw_body or "", references=raw_refs or "")
        elif raw_text:
            target = raw_text
        else:
            raise ValueError(
                "Please provide a 'file_path' (.docx) or 'text' / 'body' and 'references' to check."
            )

        raw_sources = args.get("sources")
        sources_seq = raw_sources if isinstance(raw_sources, list) else ()
        try:
            report = camp_cite.check(
                target,
                style_id=style_id,
                sources=sources_seq,
            )
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

        serialized = _serialize_check_report(report)
        if report.verdict == "refused":
            first_issue = report.issues[0] if report.issues else None
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code=first_issue.code if first_issue else "check-refused",
                summary=first_issue.message if first_issue else report.summary,
                next_step=first_issue.suggestion if first_issue else None,
                data=serialized,
            )

        return make_result(
            tool="camp_cite",
            action=action,
            ok=True,
            summary=report.summary,
            data=serialized,
        )

    return make_result(
        tool="camp_cite",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=f"Unknown camp_cite action '{action}'. Use 'styles', 'generate', or 'check'.",
    )
