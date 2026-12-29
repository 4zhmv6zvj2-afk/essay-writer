"""Local-path redaction and Unicode hygiene helpers for Companion UI Sources projections."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from essay_ui import EssayProjectOption
from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.ir import (
    DEFAULT_TITLE_CASING,
    VALID_TITLE_CASINGS,
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
)
from essay_writer.engine.ui_access import strip_forbidden_unicode_chars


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
