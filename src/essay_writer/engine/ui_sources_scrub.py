"""Local-path redaction and Unicode hygiene helpers for Companion UI Sources projections."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from essay_ui import EssayProjectOption
from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.ir import (
    DEFAULT_SOURCE_ORIGIN,
    DEFAULT_TITLE_CASING,
    VALID_SOURCE_ORIGINS,
    VALID_TITLE_CASINGS,
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
)
from essay_writer.engine.ui_access import strip_forbidden_unicode_chars
from essay_writer.store.sequence_codecs import (
    MAX_TUTOR_AUTHOR_CHARS,
    MAX_TUTOR_COMMENT_CHARS,
    MAX_TUTOR_COMMENTS,
    MAX_TUTOR_DATE_CHARS,
    MAX_TUTOR_EXCERPT_CHARS,
    MAX_TUTOR_HEADING_CHARS,
    filter_displayable_tutor_comments,
)
from essay_writer.student_voice import scrub_local_paths_preserving_urls

MAX_CITATION_DIAGNOSTICS_PER_SOURCE: Final[int] = 20
MAX_MISSING_FIELDS_PER_SOURCE: Final[int] = 20
_VALID_CITATION_VERDICTS: Final[frozenset[str]] = frozenset(
    {"ready", "needs_input", "refused", "manual_unverified"}
)
_VALID_DIAG_SEVERITIES: Final[frozenset[str]] = frozenset({"error", "warning", "info"})


def scrub_ui_text(text: str, *, allow_multiline_ws: bool = False) -> str:
    """Strip forbidden Unicode/control chars before redacting local paths and secrets."""
    if not text:
        return ""
    return scrub(strip_forbidden_unicode_chars(text, allow_multiline_ws=allow_multiline_ws))


def _scrub_fields(
    item: Mapping[str, Any],
    fields: Sequence[str],
    *,
    allow_multiline_ws: bool = False,
) -> dict[str, Any]:
    out = dict(item)
    for field in fields:
        if isinstance(out.get(field), str):
            out[field] = scrub_ui_text(out[field], allow_multiline_ws=allow_multiline_ws)
    return out


def _scrub_str_list(items: Any, *, allow_multiline_ws: bool = False) -> list[str]:
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return []
    return [
        scrub_ui_text(item, allow_multiline_ws=allow_multiline_ws)
        for item in items
        if isinstance(item, str)
    ]


def scrub_string_map(
    mapping: Mapping[str, str], *, allow_multiline_ws: bool = False
) -> dict[str, str]:
    return {
        k: scrub_ui_text(v, allow_multiline_ws=allow_multiline_ws) if isinstance(v, str) else ""
        for k, v in mapping.items()
    }


def scrub_title_casing_advisories_map(
    mapping: Mapping[str, Sequence[str]],
) -> dict[str, tuple[str, ...]]:
    """Scrub every title-casing advisory string and drop empty entries."""
    out: dict[str, tuple[str, ...]] = {}
    for source_id, items in mapping.items():
        cleaned = tuple(text for item in _scrub_str_list(items) if (text := item.strip()))
        out[source_id] = cleaned
    return out


def _scrub_citation_diagnostic(item: Any) -> dict[str, str] | None:
    if not isinstance(item, Mapping):
        return None
    code = scrub_ui_text(str(item.get("code") or "")).strip()[:64]
    raw_sev = scrub_ui_text(str(item.get("severity") or "")).strip().casefold()
    sev = raw_sev if raw_sev in _VALID_DIAG_SEVERITIES else "warning"
    message = scrub_ui_text(str(item.get("message") or ""), allow_multiline_ws=True).strip()[:400]
    if not code and not message:
        return None
    return {
        "code": code,
        "severity": sev,
        "message": message or code,
        "location": scrub_ui_text(str(item.get("location") or "")).strip()[:120],
        "source_id": scrub_ui_text(str(item.get("source_id") or "")).strip()[:64],
        "suggestion": scrub_ui_text(
            str(item.get("suggestion") or ""), allow_multiline_ws=True
        ).strip()[:400],
    }


def _scrub_manual_citation(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, Mapping):
        return None
    in_text = " ".join(scrub_ui_text(str(raw.get("in_text") or "")).split()).strip()[:200]
    raw_ref = strip_forbidden_unicode_chars(
        str(raw.get("reference_text") or ""), allow_multiline_ws=True
    )
    ref_text = (
        scrub_local_paths_preserving_urls(raw_ref)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()[:2000]
    )
    if not in_text or not ref_text:
        return None
    return {"in_text": in_text, "reference_text": ref_text}


def _scrub_single_citation_meta(raw: Mapping[str, Any]) -> dict[str, Any]:
    style_id = scrub_ui_text(str(raw.get("citation_style_id") or "")).strip()[:64]
    rule_id = scrub_ui_text(str(raw.get("citation_section_rule_id") or "")).strip()[:64]
    raw_verdict = scrub_ui_text(str(raw.get("citation_verdict") or "")).strip().casefold()
    verdict = raw_verdict if raw_verdict in _VALID_CITATION_VERDICTS else ""
    raw_origin = scrub_ui_text(str(raw.get("source_origin") or "")).strip().casefold()
    origin = raw_origin if raw_origin in VALID_SOURCE_ORIGINS else DEFAULT_SOURCE_ORIGIN
    missing = [
        text[:64]
        for item in _scrub_str_list(raw.get("missing_fields"))[:MAX_MISSING_FIELDS_PER_SOURCE]
        if (text := item.strip())
    ]
    diags_out: list[dict[str, str]] = []
    raw_diags = raw.get("citation_diagnostics")
    if isinstance(raw_diags, Sequence) and not isinstance(raw_diags, (str, bytes)):
        for item in raw_diags:
            if len(diags_out) >= MAX_CITATION_DIAGNOSTICS_PER_SOURCE:
                break
            cleaned_diag = _scrub_citation_diagnostic(item)
            if cleaned_diag is not None:
                diags_out.append(cleaned_diag)
    return {
        "citation_style_id": style_id,
        "citation_section_rule_id": rule_id,
        "citation_verdict": verdict,
        "source_origin": origin,
        "missing_fields": missing,
        "citation_diagnostics": diags_out,
        "manual_citation": _scrub_manual_citation(raw.get("manual_citation")),
    }


def scrub_citation_meta_map(
    mapping: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Scrub and cap per-source citation guardrail metadata for Companion UI delivery."""
    return {
        source_id: _scrub_single_citation_meta(raw)
        for source_id, raw in mapping.items()
        if isinstance(raw, Mapping)
    }


def scrub_project_options(
    projects: Sequence[EssayProjectOption],
) -> tuple[EssayProjectOption, ...]:
    return tuple(
        replace(
            opt,
            title=scrub_ui_text(opt.title),
            status_label=scrub_ui_text(opt.status_label),
        )
        for opt in projects
    )


def scrub_contract_dict(contract: AssignmentContract | None) -> dict[str, Any] | None:
    if contract is None:
        return None
    return _scrub_fields(contract.to_dict(), ("question", "title_localized", "question_localized"))


def scrub_evidence_dict(evidence: EvidenceCatalog | None) -> dict[str, Any] | None:
    if evidence is None:
        return None
    raw = evidence.to_dict()
    records_out: list[dict[str, Any]] = []
    for rec in raw.get("records", ()):
        if not isinstance(rec, Mapping):
            continue
        item = _scrub_fields(
            rec,
            ("title", "year", "doi", "journal", "locator", "translated_title"),
        )
        if isinstance(item.get("summary_localized"), str):
            item["summary_localized"] = scrub_ui_text(
                item["summary_localized"], allow_multiline_ws=True
            )
        item["authors"] = _scrub_str_list(item.get("authors"))
        item["printed_pages"] = _scrub_str_list(item.get("printed_pages"))
        item["key_findings"] = _scrub_str_list(item.get("key_findings"), allow_multiline_ws=True)
        item["quotes"] = _scrub_str_list(item.get("quotes"), allow_multiline_ws=True)
        if "title_casing" in item:
            raw_casing = item["title_casing"]
            cleaned_casing = raw_casing.strip() if isinstance(raw_casing, str) else ""
            item["title_casing"] = (
                cleaned_casing if cleaned_casing in VALID_TITLE_CASINGS else DEFAULT_TITLE_CASING
            )
        if "source_origin" in item:
            raw_origin = item["source_origin"]
            cleaned_origin = raw_origin.strip().casefold() if isinstance(raw_origin, str) else ""
            item["source_origin"] = (
                cleaned_origin if cleaned_origin in VALID_SOURCE_ORIGINS else DEFAULT_SOURCE_ORIGIN
            )
        records_out.append(item)
    raw["records"] = records_out
    return raw


def scrub_claim_graph_dict(claim_graph: ClaimGraph | None) -> dict[str, Any] | None:
    if claim_graph is None:
        return None
    raw = _scrub_fields(claim_graph.to_dict(), ("thesis_or_purpose",), allow_multiline_ws=True)
    nodes_out: list[dict[str, Any]] = []
    for raw_node in raw.get("nodes", ()):
        if not isinstance(raw_node, Mapping):
            continue
        node = _scrub_fields(
            raw_node,
            ("rhetorical_move", "heading_localized"),
        )
        for field in ("claim_text", "claim_text_localized"):
            if isinstance(node.get(field), str):
                node[field] = scrub_ui_text(node[field], allow_multiline_ws=True)
        refs_out: list[dict[str, Any]] = []
        for raw_ref in node.get("evidence_refs", ()):
            if not isinstance(raw_ref, Mapping):
                continue
            ref = _scrub_fields(raw_ref, ("page",))
            if isinstance(ref.get("quote_or_fact"), str):
                ref["quote_or_fact"] = scrub_ui_text(ref["quote_or_fact"], allow_multiline_ws=True)
            refs_out.append(ref)
        node["evidence_refs"] = refs_out
        nodes_out.append(node)
    raw["nodes"] = nodes_out
    return raw


def scrub_manuscript_dict(manuscript: ManuscriptIR | None) -> dict[str, Any] | None:
    if manuscript is None:
        return None
    raw = _scrub_fields(manuscript.to_dict(), ("title",))
    raw["ir_sha256"] = manuscript.ir_sha256
    sections_out: list[dict[str, Any]] = []
    for raw_sec in raw.get("sections", ()):
        if not isinstance(raw_sec, Mapping):
            continue
        sec = _scrub_fields(raw_sec, ("heading",))
        paras_out: list[list[dict[str, Any]]] = []
        for raw_para in sec.get("paragraphs", ()):
            if not isinstance(raw_para, Sequence) or isinstance(raw_para, (str, bytes)):
                continue
            units_out: list[dict[str, Any]] = []
            for raw_unit in raw_para:
                if not isinstance(raw_unit, Mapping):
                    continue
                unit = _scrub_fields(raw_unit, ("text",), allow_multiline_ws=True)
                unit["locked_citations"] = [
                    _scrub_fields(a, ("page",))
                    for a in unit.get("locked_citations", ())
                    if isinstance(a, Mapping)
                ]
                units_out.append(unit)
            paras_out.append(units_out)
        sec["paragraphs"] = paras_out
        visuals_out: list[dict[str, Any]] = []
        for raw_vis in sec.get("visuals", ()):
            if not isinstance(raw_vis, Mapping):
                continue
            vis = _scrub_fields(
                raw_vis, ("caption", "label", "source_note"), allow_multiline_ws=True
            )
            vis["label_citations"] = [
                _scrub_fields(a, ("page",))
                for a in vis.get("label_citations", ())
                if isinstance(a, Mapping)
            ]
            visuals_out.append(vis)
        sec["visuals"] = visuals_out
        sections_out.append(sec)
    raw["sections"] = sections_out
    return raw


def scrub_provenance_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for ev in events:
        item = _scrub_fields(ev, ("summary", "created_at"))
        raw_details = item.get("details")
        if isinstance(raw_details, Mapping):
            item["details"] = _scrub_fields(raw_details, ("section_id",))
        cleaned.append(item)
    return cleaned


def scrub_revision_dicts(revisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for rev in revisions:
        item = _scrub_fields(rev, ("title", "created_at"))
        item["sections"] = [
            _scrub_fields(s, ("section_id", "heading"))
            for s in item.get("sections", ())
            if isinstance(s, Mapping)
        ]
        item["student_revision_log"] = [
            _scrub_fields(d, ("section_id", "summary"))
            for d in item.get("student_revision_log", ())
            if isinstance(d, Mapping)
        ]
        cleaned.append(item)
    return cleaned


def scrub_verdict_dict(verdict: Mapping[str, Any]) -> dict[str, Any]:
    out = _scrub_fields(verdict, ("examiner_summary", "created_at"), allow_multiline_ws=True)
    out["revision_tickets"] = [
        _scrub_fields(
            t,
            ("section_id", "reason", "excerpt", "suggested_action", "student_response"),
            allow_multiline_ws=True,
        )
        for t in out.get("revision_tickets", ())
        if isinstance(t, Mapping)
    ]
    out["craft_findings"] = [
        _scrub_fields(
            f,
            ("section_id", "message", "excerpt", "remediation"),
            allow_multiline_ws=True,
        )
        for f in out.get("craft_findings", ())
        if isinstance(f, Mapping)
    ]
    out["claim_support_notes"] = [
        _scrub_fields(
            n,
            ("section_id", "essay_claim", "source_says", "suggested_fix"),
            allow_multiline_ws=True,
        )
        for n in out.get("claim_support_notes", ())
        if isinstance(n, Mapping)
    ]
    return out


def scrub_tutor_comments(comments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Filter to displayable top-level unresolved comments, redact local paths/secrets, and bound sizes."""
    out: list[dict[str, Any]] = []
    for item in filter_displayable_tutor_comments(comments):
        if len(out) >= MAX_TUTOR_COMMENTS:
            break
        comment_text = scrub_ui_text(
            str(item.get("comment_text") or ""), allow_multiline_ws=True
        ).strip()[:MAX_TUTOR_COMMENT_CHARS]
        if not comment_text:
            continue
        idx = len(out) + 1
        comment_id = (
            scrub_ui_text(str(item.get("comment_id") or "")).strip()[:64] or f"tutor-comment-{idx}"
        )
        author = (
            scrub_ui_text(str(item.get("author") or "")).strip()[:MAX_TUTOR_AUTHOR_CHARS] or "Tutor"
        )
        raw_date = item.get("date")
        date_val = (
            scrub_ui_text(raw_date).strip()[:MAX_TUTOR_DATE_CHARS] or None
            if isinstance(raw_date, str)
            else None
        )
        out.append(
            {
                "comment_id": comment_id,
                "author": author,
                "date": date_val,
                "comment_text": comment_text,
                "quoted_excerpt": scrub_ui_text(str(item.get("quoted_excerpt") or "")).strip()[
                    :MAX_TUTOR_EXCERPT_CHARS
                ],
                "section_heading": scrub_ui_text(str(item.get("section_heading") or "")).strip()[
                    :MAX_TUTOR_HEADING_CHARS
                ],
                "resolved": False,
            }
        )
    return out


STUDENT_DELIVERABLE_KEYS: Final[tuple[tuple[str, str], ...]] = (
    ("docx_path", "Final essay (.docx)"),
    ("findings_path", "Review findings (.docx)"),
    ("comments_path", "Comments copy (.docx)"),
    ("track_changes_path", "Tracked changes (.docx)"),
)


def format_sources_state_summary(
    seq_id: str, total: int, cited: int, planned: int, unused: int
) -> str:
    return (
        f"Loaded {total} source(s) for {seq_id} "
        f"({cited} cited, {planned} planned, {unused} unused)."
    )
