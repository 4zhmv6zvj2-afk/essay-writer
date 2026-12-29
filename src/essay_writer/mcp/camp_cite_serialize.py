"""JSON payload serializers for standalone Camp Cite MCP tool responses."""

from __future__ import annotations

from typing import Any

import camp_cite
from essay_writer.mcp.camp_cite_errors import attach_platform_warning


def serialize_styles_response() -> tuple[str, dict[str, Any]]:
    """Serialize supported Camp Cite styles with an early platform warning when unsupported."""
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
    summary = f"Camp Cite supports {len(styles_payload)} referencing styles: {names}."
    data: dict[str, Any] = {"styles": styles_payload}
    summary = attach_platform_warning(summary, data)
    return summary, data


def serialize_runs(runs: tuple[camp_cite.TextRun, ...]) -> list[dict[str, Any]]:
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


def serialize_generate_result(res: camp_cite.GenerateResult) -> dict[str, Any]:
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
                "runs": serialize_runs(entry.runs),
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


def serialize_issues(issues: tuple[camp_cite.CheckIssue, ...]) -> list[dict[str, Any]]:
    return [
        {
            "code": issue.code,
            "severity": issue.severity,
            "message": issue.message,
            "location": issue.location,
            "source_id": issue.source_id,
            "suggestion": issue.suggestion,
        }
        for issue in issues
    ]


def serialize_coverage(coverage: camp_cite.CheckCoverage) -> dict[str, Any]:
    return {
        "body_paragraphs_scanned": coverage.body_paragraphs_scanned,
        "tables_scanned": coverage.tables_scanned,
        "references_scanned": coverage.references_scanned,
        "footnotes_scanned": coverage.footnotes_scanned,
        "text_boxes_skipped": coverage.text_boxes_skipped,
        "citation_manager_fields_detected": coverage.citation_manager_fields_detected,
        "pdf_page_checks_run": coverage.pdf_page_checks_run,
        "notes": list(coverage.notes),
    }


def serialize_check_report(report: camp_cite.CheckReport) -> dict[str, Any]:
    return {
        "style_id": report.style_id,
        "verdict": report.verdict,
        "summary": report.summary,
        "issues": serialize_issues(report.issues),
        "coverage": serialize_coverage(report.coverage),
    }


def serialize_convert_report(report: camp_cite.ConvertReport) -> dict[str, Any]:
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
        "issues": serialize_issues(report.issues),
        "coverage": serialize_coverage(report.coverage),
    }
