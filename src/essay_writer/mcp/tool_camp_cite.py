"""Standalone Camp Cite MCP tool handler (no essay project or confirm gate required)."""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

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
    require_str,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import resolvers
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.paths import (
    confine,
    refuse_absolute_symlink_chain,
    refuse_internal_volume,
    refuse_symlink_chain,
    validate_upload_source_path,
    workspace_root,
)

MAX_CAMP_CITE_SOURCES: Final[int] = 100
MAX_ONLINE_LOOKUPS: Final[int] = 30
CAMP_CITE_OUTPUT_DIRNAME: Final[str] = "camp-cite"
_MAX_QUERY_TITLE_CHARS: Final[int] = 300
_MAX_QUERY_AUTHOR_CHARS: Final[int] = 120


class _EssayWriterMetadataResolver:
    """Opt-in MetadataResolver backed by Essay Writer's free public registries.

    Sends ONLY bibliographic identifiers or short title/author/year metadata —
    never student prose — and enforces a strict per-call outbound lookup cap.
    """

    def __init__(self, *, max_lookups: int = MAX_ONLINE_LOOKUPS) -> None:
        self._max_lookups = max(0, int(max_lookups))
        self.lookups_used = 0
        self.budget_exhausted = False

    def _consume_budget(self) -> bool:
        if self.lookups_used >= self._max_lookups:
            self.budget_exhausted = True
            return False
        self.lookups_used += 1
        return True

    def resolve_doi(self, doi: str) -> SourceCard | None:
        cleaned = doi.strip()
        if not cleaned or not self._consume_budget():
            return None
        record = resolvers.crossref_doi_lookup(cleaned)
        source_tag = FieldProvenance.CROSSREF
        if record is None:
            if not self._consume_budget():
                return None
            record = resolvers.doi_org_lookup(cleaned)
        if not isinstance(record, Mapping) or not record:
            return None
        return _record_to_resolved_card(record, source_tag)

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        clean_title = " ".join(title.strip().split())[:_MAX_QUERY_TITLE_CHARS]
        clean_author = " ".join(author.strip().split())[:_MAX_QUERY_AUTHOR_CHARS]
        if not clean_title or not self._consume_budget():
            return ()
        record = resolvers.crossref_lookup(
            clean_title,
            year=year,
            author=clean_author or None,
        )
        source_tag = FieldProvenance.CROSSREF
        if record is None:
            if not self._consume_budget():
                return ()
            record = resolvers.openalex_lookup(
                clean_title,
                year=year,
                author=clean_author or None,
            )
            source_tag = FieldProvenance.OPENALEX
        if not isinstance(record, Mapping) or not record:
            return ()
        return (_record_to_resolved_card(record, source_tag),)


def _record_to_resolved_card(record: Mapping[str, Any], prov_tag: FieldProvenance) -> SourceCard:
    card = source_mapping_to_card(record, source_id="resolved")
    has_date = any(
        isinstance(record.get(k), (str, int))
        and not isinstance(record.get(k), bool)
        and str(record.get(k)).strip()
        for k in ("published_date", "year", "date")
    )
    if not has_date:
        card = replace(card, published_date=None)
    return _tag_resolved_provenance(card, prov_tag)


def _tag_resolved_provenance(card: SourceCard, prov_tag: FieldProvenance) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    for key, present in (
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("translators", bool(card.translators)),
        ("other_contributors", bool(card.other_contributors)),
        ("published_date", card.published_date is not None),
        ("title", bool(card.title.strip())),
        ("subtitle", bool(card.subtitle.strip())),
        ("short_title", bool(card.short_title.strip())),
        ("translated_title", bool(card.translated_title.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("container_title_short", bool(card.container_title_short.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("pages", bool(card.pages.strip())),
        ("article_number", bool(card.article_number.strip())),
        ("edition", bool(card.edition.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("institution", bool(card.institution.strip())),
        ("handle", bool(card.handle.strip())),
        ("part_label", bool(card.part_label.strip())),
        ("jurisdiction", bool(card.jurisdiction.strip())),
        ("legal_citation", bool(card.legal_citation.strip())),
        ("court", bool(card.court.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
    ):
        if present and key not in prov:
            prov[key] = prov_tag
    return replace(card, field_provenance=prov)


def _validate_sources_arg(
    raw_sources: object,
    *,
    required: bool,
) -> tuple[list[Any], str | None]:
    if raw_sources is None and not required:
        return [], None
    if not isinstance(raw_sources, list):
        if required:
            return [], "Please provide a non-empty 'sources' list to generate references."
        return (
            [],
            "The 'sources' argument must be a list of bibliographic source objects or strings.",
        )
    if required and not raw_sources:
        return [], "Please provide a non-empty 'sources' list to generate references."
    if len(raw_sources) > MAX_CAMP_CITE_SOURCES:
        verb = "processed" if required else "supplied"
        return [], f"At most {MAX_CAMP_CITE_SOURCES} sources can be {verb} in a single call."
    for idx, item in enumerate(raw_sources):
        if isinstance(item, str):
            if not item.strip():
                return [], f"Source entry #{idx + 1} cannot be empty."
        elif not isinstance(item, (Mapping, SourceCard)):
            return (
                [],
                f"Source entry #{idx + 1} must be a non-empty string (DOI, URL, or title) "
                "or a bibliographic source object.",
            )
    return raw_sources, None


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


def _camp_cite_output_root() -> Path:
    return workspace_root() / CAMP_CITE_OUTPUT_DIRNAME


def _validate_camp_cite_output_path(raw: str) -> Path:
    """Strictly confine ``output_docx`` writes to ``<workspace>/camp-cite/``."""
    cleaned = raw.strip()
    if not cleaned or "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError("That output path is not valid.")
    normalized = cleaned.replace("\\", "/")
    if any(part == ".." for part in normalized.split("/")):
        raise ValueError("Parent directory traversal ('..') is not allowed in output paths.")

    allowed_root = _camp_cite_output_root()
    refuse_absolute_symlink_chain(allowed_root)

    is_relative = not (
        normalized.startswith("/") or normalized.startswith("~") or Path(cleaned).is_absolute()
    )
    if is_relative:
        parts = [part for part in normalized.split("/") if part not in ("", ".")]
        if not parts:
            raise ValueError("That output path is not valid.")
        if any(part.startswith(".") for part in parts):
            raise ValueError("Hidden dot-files or dot-directories cannot be used as output paths.")
        raw_rel_target = allowed_root.joinpath(*parts)
        refuse_symlink_chain(raw_rel_target, allowed_root)
        target = confine(allowed_root, normalized)
        if target.suffix.casefold() != ".docx":
            raise ValueError("The output file path must end with .docx.")
        refuse_absolute_symlink_chain(target)
        refuse_repo_write(target)
        return target

    candidate = Path(cleaned).expanduser()
    if candidate.suffix.casefold() != ".docx":
        raise ValueError("The output file path must end with .docx.")
    if refuse_internal_volume(candidate):
        raise ValueError("Files cannot be saved on protected volumes.")
    refuse_absolute_symlink_chain(candidate)
    refuse_repo_write(candidate)
    if candidate.name.startswith("."):
        raise ValueError("Hidden dot-files cannot be used as output paths.")

    allowed_resolved = allowed_root.resolve()
    resolved_target = candidate.parent.resolve() / candidate.name
    if resolved_target == allowed_resolved or not resolved_target.is_relative_to(allowed_resolved):
        raise ValueError(
            "Standalone Camp Cite Word files can only be saved inside your workspace's camp-cite/ folder."
        )
    rel_parts = resolved_target.relative_to(allowed_resolved).parts
    if any(part.startswith(".") for part in rel_parts if part not in {"", "."}):
        raise ValueError("Hidden dot-directories cannot be used as output paths.")
    return resolved_target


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


def _serialize_convert_report(report: camp_cite.ConvertReport) -> dict[str, Any]:
    return {
        "source_style_id": report.source_style_id,
        "target_style_id": report.target_style_id,
        "verdict": report.verdict,
        "summary": report.summary,
        "prose_words_changed": report.prose_words_changed,
        "citations_converted": report.citations_converted,
        "citations_unchanged_for_review": report.citations_unchanged_for_review,
        "references_converted": report.references_converted,
        "references_unchanged_for_review": report.references_unchanged_for_review,
        "fields_enriched_online": report.fields_enriched_online,
        "citations_updated": report.citations_updated,
        "items_left_unchanged": report.items_left_unchanged,
        "before_you_submit": list(report.before_you_submit),
        "preview_examples": [
            {"before": before, "after": after} for before, after in report.preview_examples
        ],
        "converted_text": report.converted_text,
        "output_docx": report.output_docx,
        "used_online_lookup": report.used_online_lookup,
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


def _safe_output_stem(raw_stem: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", raw_stem.strip()).strip(".-_")
    return (cleaned[:80] or "converted").strip(".-_") or "converted"


def _finalize_auto_convert_output(
    staging_path: Path,
    *,
    stem: str,
    target_style_id: str,
    review_copy: bool,
) -> Path:
    suffix_tag = f"-{target_style_id}-review-copy" if review_copy else f"-{target_style_id}"
    safe_stem = _safe_output_stem(stem)
    for counter in range(1, 10_000):
        name = (
            f"{safe_stem}{suffix_tag}.docx"
            if counter == 1
            else f"{safe_stem}{suffix_tag}-{counter}.docx"
        )
        candidate = _validate_camp_cite_output_path(name)
        try:
            os.link(staging_path, candidate)
        except FileExistsError:
            continue
        try:
            os.unlink(staging_path)
        except OSError:
            pass
        return candidate
    raise ValueError("Could not allocate a unique output filename inside camp-cite/.")


def handle_camp_cite(args: Mapping[str, Any]) -> Any:
    """Handle standalone ``camp_cite`` MCP calls (``styles``, ``generate``, ``check``, ``convert``)."""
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
        raw_sources, sources_err = _validate_sources_arg(args.get("sources"), required=True)
        if sources_err is not None:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=sources_err,
            )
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
        except ValueError as exc:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=str(exc),
            )
        except KeyError as exc:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=str(exc),
            )

        payload = _serialize_generate_result(gen_result)
        if resolver is not None and resolver.budget_exhausted:
            payload["warnings"] = [
                *payload["warnings"],
                (
                    f"Online lookup limit reached ({MAX_ONLINE_LOOKUPS} per call); "
                    "remaining sources were formatted using supplied fields only."
                ),
            ]
        if gen_result.used_online_lookup:
            payload["untrusted"] = True
            payload["untrusted_notice"] = UNTRUSTED_FENCE

        return make_result(
            tool="camp_cite",
            action=action,
            ok=True,
            summary=gen_result.summary,
            data=payload,
        )

    if action == "check":
        style_id = optional_str(args, "style_id") or optional_str(args, "style") or "harvard_ctr"
        raw_file = optional_str(args, "file_path")
        raw_text = optional_str(args, "text")
        raw_body = optional_str(args, "body")
        raw_refs = optional_str(args, "references")

        target: Path | TextDraftInput
        if raw_file:
            target = _validate_camp_cite_input_path(raw_file)
        elif raw_body is not None or raw_refs is not None:
            target = TextDraftInput(body=raw_body or "", references=raw_refs or "")
        elif raw_text:
            # Always wrap pasted text in TextDraftInput so it can never be treated as a file path.
            target = TextDraftInput(body=raw_text)
        else:
            raise ValueError(
                "Please provide a 'file_path' (.docx) or 'text' / 'body' and 'references' to check."
            )

        sources_seq, sources_err = _validate_sources_arg(args.get("sources"), required=False)
        if sources_err is not None:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=sources_err,
            )
        try:
            report = camp_cite.check(
                target,
                style_id=style_id,
                sources=sources_seq,
            )
        except ValueError as exc:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=str(exc),
            )
        except KeyError as exc:
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=str(exc),
            )

        serialized = _serialize_check_report(report)
        serialized["untrusted"] = True
        serialized["untrusted_notice"] = UNTRUSTED_FENCE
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

    if action == "convert":
        target_style = (
            optional_str(args, "target_style")
            or optional_str(args, "style_id")
            or optional_str(args, "style")
        )
        if not target_style:
            raise ValueError(
                "Please provide 'target_style' ('harvard_ctr', 'harvard_au', or 'apa7') to convert."
            )
        source_style = optional_str(args, "source_style") or "auto"
        allow_online = coerce_bool(args.get("allow_online_lookup"), default=False)
        allow_flatten = coerce_bool(args.get("allow_flatten_fields"), default=False)
        overwrite = coerce_bool(args.get("overwrite"), default=False)

        raw_file = optional_str(args, "file_path")
        raw_text = optional_str(args, "text")
        raw_body = optional_str(args, "body")
        raw_refs = optional_str(args, "references")

        conv_target: Path | TextDraftInput
        if raw_file:
            conv_target = _validate_camp_cite_input_path(raw_file)
        elif raw_body is not None or raw_refs is not None:
            conv_target = TextDraftInput(body=raw_body or "", references=raw_refs or "")
        elif raw_text:
            # Always wrap pasted text in TextDraftInput so it can never be treated as a file path.
            conv_target = TextDraftInput(body=raw_text)
        else:
            raise ValueError(
                "Please provide a 'file_path' (.docx) or 'text' / 'body' and 'references' to convert."
            )

        raw_output_docx = optional_str(args, "output_docx")
        explicit_out: Path | None = (
            _validate_camp_cite_output_path(raw_output_docx) if raw_output_docx else None
        )
        auto_stage: Path | None = None
        if explicit_out is None and isinstance(conv_target, Path):
            stage_name = (
                f"staging-{_safe_output_stem(conv_target.stem)}-{secrets.token_hex(6)}.docx"
            )
            auto_stage = _validate_camp_cite_output_path(stage_name)

        resolver = _EssayWriterMetadataResolver() if allow_online else None
        out_arg = explicit_out if explicit_out is not None else auto_stage
        try:
            conv_report = camp_cite.convert(
                conv_target,
                target_style=target_style,
                source_style=source_style,
                output_docx=out_arg,
                resolver=resolver,
                overwrite=overwrite if explicit_out is not None else False,
                allow_flatten_fields=allow_flatten,
            )
            if (
                auto_stage is not None
                and conv_report.verdict in {"ready", "needs_input"}
                and auto_stage.is_file()
                and isinstance(conv_target, Path)
            ):
                final_out = _finalize_auto_convert_output(
                    auto_stage,
                    stem=conv_target.stem,
                    target_style_id=conv_report.target_style_id,
                    review_copy=(conv_report.verdict == "needs_input"),
                )
                conv_report = replace(
                    conv_report,
                    output_docx=str(final_out),
                    output_path=str(final_out),
                )
        finally:
            if auto_stage is not None and auto_stage.exists():
                try:
                    auto_stage.unlink()
                except OSError:
                    pass

        conv_payload = _serialize_convert_report(conv_report)
        if resolver is not None and resolver.budget_exhausted:
            conv_payload["before_you_submit"] = [
                *conv_payload["before_you_submit"],
                (
                    f"Online lookup limit reached ({MAX_ONLINE_LOOKUPS} per call); "
                    "remaining missing fields were left blank for your review."
                ),
            ]
        conv_payload["untrusted"] = True
        conv_payload["untrusted_notice"] = UNTRUSTED_FENCE

        if conv_report.verdict == "refused":
            first_issue = conv_report.issues[0] if conv_report.issues else None
            return make_result(
                tool="camp_cite",
                action=action,
                ok=False,
                error_code=first_issue.code if first_issue else "convert-refused",
                summary=first_issue.message if first_issue else conv_report.summary,
                next_step=first_issue.suggestion if first_issue else None,
                data=conv_payload,
            )

        return make_result(
            tool="camp_cite",
            action=action,
            ok=True,
            summary=conv_report.summary,
            data=conv_payload,
        )

    return make_result(
        tool="camp_cite",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            f"Unknown camp_cite action '{action}'. Use 'styles', 'generate', 'check', or 'convert'."
        ),
    )
