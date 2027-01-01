"""Lightweight read-only project discovery summary for Companion UI.

Operates on active SQLite connections provided by ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
Avoids deserializing full ``EvidenceCatalog``, ``ManuscriptIR``, or
``ReviewVerdict`` payloads when listing workspace projects.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import AssignmentContract, ClaimGraph
from essay_writer.store.sequence_db_manual_citations import manual_digest_matches_tx

_SUMMARY_META_KEYS: tuple[str, ...] = (
    _codecs.VERSION_ARCHIVED_META_KEY,
    _codecs.VERSION_ARCHIVED_REASON_META_KEY,
    _codecs.CONTRACT_REOPEN_REQUIRED_META_KEY,
    _codecs.DRAFTING_REOPEN_REQUIRED_META_KEY,
    _codecs.PLAN_APPROVED_META_KEY,
    _codecs.DRAFT_APPROVED_META_KEY,
    _codecs.COMPILED_IR_META_KEY,
)


@dataclass(frozen=True)
class ProjectOptionSummary:
    """Lightweight read-only projection for Companion UI project discovery."""

    version_archived: bool = False
    version_archived_reason: _codecs.VersionArchiveReason | None = None
    title: str = ""
    has_contract: bool = False
    contract_reopen_required: bool = False
    has_evidence: bool = False
    has_claim_graph: bool = False
    plan_approved: bool = False
    drafting_reopen_required: bool = False
    has_manuscript: bool = False
    all_sections_drafted: bool = False
    review_passed: bool = False
    draft_approved_for_compile: bool = False
    compiled: bool = False

    @property
    def is_compiled_archived(self) -> bool:
        return self.version_archived and self.version_archived_reason != "superseded"


def _read_summary_meta(conn: Any) -> dict[str, str]:
    placeholders = ", ".join("?" for _ in _SUMMARY_META_KEYS)
    rows = conn.execute(
        f"SELECT key, value FROM meta WHERE key IN ({placeholders})",  # noqa: S608
        _SUMMARY_META_KEYS,
    ).fetchall()
    return {str(k): str(v) for k, v in rows}


def _clean_extracted_str(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _drafted_section_ids_from_raw_manuscript(raw_payload_json: str) -> set[str]:
    parsed = json.loads(raw_payload_json)
    if not isinstance(parsed, dict):
        raise ValueError("Manuscript payload must be a JSON object.")
    raw_sections = parsed.get("sections")
    if not isinstance(raw_sections, list):
        return set()
    drafted: set[str] = set()
    for sec in raw_sections:
        if not isinstance(sec, dict):
            continue
        sid = sec.get("section_id")
        if not isinstance(sid, str) or not sid:
            continue
        paragraphs = sec.get("paragraphs")
        if not isinstance(paragraphs, list):
            continue
        has_prose = False
        for para in paragraphs:
            if not isinstance(para, list):
                continue
            for unit in para:
                if isinstance(unit, dict):
                    txt = unit.get("text")
                    if isinstance(txt, str) and txt.strip():
                        has_prose = True
                        break
            if has_prose:
                break
        if has_prose:
            drafted.add(sid)
    return drafted


def _is_review_passing_lightweight(conn: Any, ir_sha256: str) -> bool:
    row = conn.execute(
        """
        SELECT passed,
               json_extract(payload_json, '$.passed'),
               COALESCE(json_extract(payload_json, '$.reviewer_seat'), 'reviewer'),
               json_type(payload_json, '$.reviewer_seat'),
               json_extract(payload_json, '$.ir_sha256')
        FROM review_verdicts
        WHERE ir_sha256 = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (ir_sha256,),
    ).fetchone()
    if row is None or int(row[0]) != 1:
        return False
    seat_type = row[3]
    if seat_type not in (None, "text"):
        return False
    if not bool(row[1]) or str(row[2]) != "reviewer" or str(row[4] or "") != ir_sha256:
        return False
    return manual_digest_matches_tx(conn, _codecs.REVIEW_MANUAL_CITATIONS_DIGEST_KEY)


def _check_plan_approved_and_planned_ids(
    conn: Any,
    stored_plan_sha: str,
    cg_json: str,
) -> tuple[bool, tuple[str, ...]]:
    if not stored_plan_sha:
        return False, ()
    c_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["contracts"]).fetchone()
    if c_row is None:
        return False, ()
    contract = AssignmentContract.from_dict(json.loads(c_row[0]))
    claim_graph = ClaimGraph.from_dict(json.loads(cg_json))
    if stored_plan_sha != _codecs.compute_plan_sha256(contract, claim_graph):
        return False, ()
    planned = tuple(dict.fromkeys(node.section_id for node in claim_graph.nodes))
    return True, planned


def _load_post_plan_flags(
    conn: Any,
    meta: dict[str, str],
    ms_ir_sha: str,
    planned_ids: tuple[str, ...],
) -> tuple[bool, bool, bool, bool]:
    ms_payload_row = conn.execute(
        "SELECT payload_json FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    drafted_ids = (
        _drafted_section_ids_from_raw_manuscript(ms_payload_row[0])
        if ms_payload_row is not None
        else set()
    )
    all_sections_drafted = (
        not any(sid not in drafted_ids for sid in planned_ids) if planned_ids else bool(drafted_ids)
    )
    if not all_sections_drafted:
        return False, False, False, False
    review_passed = _is_review_passing_lightweight(conn, ms_ir_sha)
    draft_approved = meta.get(
        _codecs.DRAFT_APPROVED_META_KEY
    ) == ms_ir_sha and manual_digest_matches_tx(conn, _codecs.DRAFT_APPROVED_MANUAL_DIGEST_KEY)
    compiled = meta.get(_codecs.COMPILED_IR_META_KEY) == ms_ir_sha
    return True, review_passed, draft_approved, compiled


class SequenceSummaryMixin(_ops.StoreSessionBase):
    """Lightweight read-only project-option summary for Companion UI discovery."""

    def load_project_option_summary(self) -> ProjectOptionSummary:
        """Read project archive flags, title, and phase inputs without hydrating large IR tables."""
        with self._read_conn() as conn:
            if conn is None:
                return ProjectOptionSummary()

            meta = _read_summary_meta(conn)
            version_archived = meta.get(_codecs.VERSION_ARCHIVED_META_KEY) == "1"
            version_archived_reason: _codecs.VersionArchiveReason | None = (
                _ops.normalize_archive_reason(meta.get(_codecs.VERSION_ARCHIVED_REASON_META_KEY))
                if version_archived
                else None
            )

            ms_row = conn.execute(
                "SELECT ir_sha256, json_extract(payload_json, '$.title') "
                "FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            ms_ir_sha = str(ms_row[0]) if ms_row is not None else ""
            ms_title = _clean_extracted_str(ms_row[1]) if ms_row is not None else ""

            contract_row = conn.execute(
                "SELECT json_extract(payload_json, '$.question') FROM contracts WHERE id = 1"
            ).fetchone()
            has_contract = contract_row is not None
            contract_question = (
                _clean_extracted_str(contract_row[0]) if contract_row is not None else ""
            )
            title = ms_title or contract_question

            if version_archived and version_archived_reason != "superseded":
                return ProjectOptionSummary(
                    version_archived=True,
                    version_archived_reason=version_archived_reason,
                    title=title,
                    has_contract=has_contract,
                    has_manuscript=bool(ms_ir_sha),
                )

            contract_reopen_required = meta.get(_codecs.CONTRACT_REOPEN_REQUIRED_META_KEY) == "1"
            if not has_contract or contract_reopen_required:
                return ProjectOptionSummary(
                    version_archived=version_archived,
                    version_archived_reason=version_archived_reason,
                    title=title,
                    has_contract=has_contract,
                    contract_reopen_required=contract_reopen_required,
                    has_manuscript=bool(ms_ir_sha),
                )

            has_evidence = (
                conn.execute("SELECT 1 FROM evidence_catalogs WHERE id = 1").fetchone() is not None
            )
            cg_row = conn.execute(_ops.SINGLETON_PAYLOAD_SQL["claim_graphs"]).fetchone()
            has_claim_graph = cg_row is not None
            plan_approved, planned_ids = (
                _check_plan_approved_and_planned_ids(
                    conn,
                    meta.get(_codecs.PLAN_APPROVED_META_KEY, ""),
                    cg_row[0],
                )
                if has_evidence and cg_row is not None
                else (False, ())
            )
            drafting_reopen_required = meta.get(_codecs.DRAFTING_REOPEN_REQUIRED_META_KEY) == "1"

            if plan_approved and not drafting_reopen_required and ms_ir_sha:
                all_sections_drafted, review_passed, draft_approved, compiled = (
                    _load_post_plan_flags(conn, meta, ms_ir_sha, planned_ids)
                )
            else:
                all_sections_drafted = False
                review_passed = False
                draft_approved = False
                compiled = False

            return ProjectOptionSummary(
                version_archived=version_archived,
                version_archived_reason=version_archived_reason,
                title=title,
                has_contract=has_contract,
                contract_reopen_required=contract_reopen_required,
                has_evidence=has_evidence,
                has_claim_graph=has_claim_graph,
                plan_approved=plan_approved,
                drafting_reopen_required=drafting_reopen_required,
                has_manuscript=bool(ms_ir_sha),
                all_sections_drafted=all_sections_drafted,
                review_passed=review_passed,
                draft_approved_for_compile=draft_approved,
                compiled=compiled,
            )
