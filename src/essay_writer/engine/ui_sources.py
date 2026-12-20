"""Read-only Sources & Citations view projection for the MCP App companion view.

Strictly free of MCP, server, and ``sqlite3`` imports: every database read goes
through ``SequenceStore.open_readonly`` wrapped in ``store.sequence_db.run_readonly_safe``,
and every PDF URI is verified through ``engine.evidence_verify.resolve_verified_pdf_uri``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_ui import EssayProjectOption, SourcesViewPayload, build_sources_view
from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    style_display_name,
)
from essay_writer.decisions.provenance_store import (
    summarize_decision_audit_provenance,
    summarize_decision_source_verdicts,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.engine.evidence_verify import resolve_verified_pdf_uri
from essay_writer.engine.fsm import compute_phase
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
    run_readonly_safe,
)
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    SETUP_DIRNAME,
    is_archived,
    refuse_absolute_symlink_chain,
    workspace_root,
)

_DEFAULT_STYLE = "harvard_ctr"
MAX_UI_PROJECTS = 100
MAX_UI_SOURCES = 500


@dataclass(frozen=True)
class SourcesViewState:
    """Projected read-only Sources & Citations state plus concise summary metadata."""

    payload: SourcesViewPayload
    payload_dict: dict[str, Any]
    summary: str
    active_essay_id: str | None
    phase: str
    source_count: int
    project_count: int


@dataclass(frozen=True)
class _DiscoveredProject:
    option: EssayProjectOption
    is_current: bool
    is_effectively_archived: bool
    mtime_ns: int
    db_file: Path | None
    is_legacy: bool


def _parse_version_dirname(name: str) -> int | None:
    if not name or not name.isascii() or not name.isdigit() or name.startswith("0"):
        return None
    num = int(name)
    return num if num >= 1 else None


def _validate_explicit_essay_id(raw: str) -> str:
    if not isinstance(raw, str) or any(ch in raw for ch in ("\x00", "\n", "\r", "/", "\\")):
        raise ValueError("Use a valid essay ID such as URB7010-1.")
    cleaned = raw.strip()
    if (
        not cleaned
        or ".." in cleaned
        or not (SEQUENCE_ID.fullmatch(cleaned) or ESSAY_ID.fullmatch(cleaned))
    ):
        raise ValueError("Use a valid essay ID such as URB7010-1.")
    return cleaned


def _fast_db_phase(
    ro_store: SequenceStore,
    *,
    version_archived: bool,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    claim_graph: ClaimGraph | None,
    manuscript: ManuscriptIR | None,
) -> str:
    """Derive a fast DB-only phase string without PDF extraction or gate evaluation."""
    if version_archived:
        return "COMPLETE"
    if contract is None or ro_store.is_contract_reopen_required():
        return "INGEST_CONTRACT"
    if evidence is None or claim_graph is None or not ro_store.is_plan_approved():
        return "EVIDENCE_GRAPH"
    if ro_store.is_drafting_reopen_required() or manuscript is None:
        return "MICRO_SHEET_AND_DRAFTING"
    planned_ids = {node.section_id for node in claim_graph.nodes if node.section_id}
    drafted_ids = {sec.section_id for sec in manuscript.sections if sec.section_id}
    if planned_ids and any(sid not in drafted_ids for sid in planned_ids):
        return "MICRO_SHEET_AND_DRAFTING"
    if not planned_ids and not drafted_ids:
        return "MICRO_SHEET_AND_DRAFTING"
    if ro_store.is_compiled_for(manuscript.ir_sha256):
        return "COMPLETE"
    if ro_store.is_draft_approved_for_compile(manuscript.ir_sha256):
        return "COMPILE"
    return "VERIFY_AND_REVISE"


def _project_title(manuscript: ManuscriptIR | None, contract: AssignmentContract | None) -> str:
    if manuscript is not None and manuscript.title.strip():
        return manuscript.title.strip()
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return ""


@dataclass(frozen=True)
class _CandidateEntry:
    seq_id: str
    module: str
    mod_archived: bool
    is_current: bool
    mtime_ns: int
    db_file: Path | None
    is_legacy: bool


def _discover_projects_readonly() -> list[_DiscoveredProject]:
    essay_root = workspace_root() / SETUP_DIRNAME
    try:
        refuse_absolute_symlink_chain(essay_root)
    except OSError:
        return []
    if not essay_root.is_dir():
        return []

    candidates: list[_CandidateEntry] = []
    seen_ids: set[str] = set()
    seen_realpaths: set[Path] = set()

    try:
        mod_dirs = sorted(essay_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    for mod_dir in mod_dirs:
        if mod_dir.is_symlink() or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        mod_archived = is_archived(mod_dir.name, folder=mod_dir)
        found_versions = False

        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not versions_dir.is_symlink():
            numbered: list[tuple[int, Path]] = []
            try:
                version_children = list(versions_dir.iterdir())
            except OSError:
                version_children = []
            for child in version_children:
                if child.is_symlink() or not child.is_dir():
                    continue
                ver_num = _parse_version_dirname(child.name)
                if ver_num is None:
                    continue
                numbered.append((ver_num, child))
            numbered.sort(key=lambda item: (item[0], item[1].name))

            for ver_num, child in numbered:
                seq_id = f"{mod_dir.name}-{ver_num}"
                try:
                    resolved_child = child.resolve()
                except OSError:
                    continue
                if seq_id in seen_ids or resolved_child in seen_realpaths:
                    continue

                db_file = child / SEQUENCE_DB_NAME
                if db_file.is_file() and not db_file.is_symlink():
                    try:
                        refuse_absolute_symlink_chain(db_file)
                        mtime_ns = db_file.stat().st_mtime_ns
                    except OSError:
                        continue
                    candidates.append(
                        _CandidateEntry(
                            seq_id=seq_id,
                            module=mod_dir.name,
                            mod_archived=mod_archived,
                            is_current=True,
                            mtime_ns=mtime_ns,
                            db_file=db_file,
                            is_legacy=False,
                        )
                    )
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)
                    found_versions = True
                elif is_legacy_readonly_folder(child):
                    candidates.append(
                        _CandidateEntry(
                            seq_id=seq_id,
                            module=mod_dir.name,
                            mod_archived=True,
                            is_current=False,
                            mtime_ns=0,
                            db_file=None,
                            is_legacy=True,
                        )
                    )
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)
                    found_versions = True

        if not found_versions and is_legacy_readonly_folder(mod_dir):
            try:
                resolved_mod = mod_dir.resolve()
            except OSError:
                continue
            if mod_dir.name not in seen_ids and resolved_mod not in seen_realpaths:
                candidates.append(
                    _CandidateEntry(
                        seq_id=mod_dir.name,
                        module=mod_dir.name,
                        mod_archived=True,
                        is_current=False,
                        mtime_ns=0,
                        db_file=None,
                        is_legacy=True,
                    )
                )
                seen_ids.add(mod_dir.name)
                seen_realpaths.add(resolved_mod)

    candidates.sort(
        key=lambda item: (
            0 if item.is_current and not item.mod_archived else (1 if item.is_current else 2),
            -item.mtime_ns if item.is_current else 0,
            item.seq_id,
        )
    )

    found: list[_DiscoveredProject] = []
    for cand in candidates:
        if len(found) >= MAX_UI_PROJECTS:
            break
        if cand.is_legacy or cand.db_file is None:
            option = EssayProjectOption(
                essay_id=cand.seq_id,
                module=cand.module,
                title="",
                phase="",
                version_archived=False,
                status_label="Previous version (read-only)",
                read_only=True,
            )
            found.append(
                _DiscoveredProject(
                    option=option,
                    is_current=False,
                    is_effectively_archived=True,
                    mtime_ns=0,
                    db_file=None,
                    is_legacy=True,
                )
            )
            continue

        ro_store = SequenceStore.open_readonly(cand.seq_id, db_path=cand.db_file)
        try:

            def _read_meta(
                s: SequenceStore = ro_store,
            ) -> tuple[bool, str, AssignmentContract | None, ManuscriptIR | None]:
                version_archived = s.is_version_archived()
                contract = s.load_contract()
                evidence = s.load_evidence()
                claim_graph = s.load_claim_graph()
                ms = s.load_latest_manuscript()
                fast_phase = _fast_db_phase(
                    s,
                    version_archived=version_archived,
                    contract=contract,
                    evidence=evidence,
                    claim_graph=claim_graph,
                    manuscript=ms,
                )
                return version_archived, fast_phase, contract, ms

            version_archived, phase, contract, ms = run_readonly_safe(_read_meta)
        except (OSError, ValueError):
            continue
        effectively_archived = bool(cand.mod_archived or version_archived)
        option = EssayProjectOption(
            essay_id=cand.seq_id,
            module=cand.module,
            title=_project_title(ms, contract),
            phase=phase,
            version_archived=bool(version_archived),
            status_label=("Completed (archived)" if effectively_archived else "Current"),
            read_only=effectively_archived,
        )
        found.append(
            _DiscoveredProject(
                option=option,
                is_current=True,
                is_effectively_archived=effectively_archived,
                mtime_ns=cand.mtime_ns,
                db_file=cand.db_file,
                is_legacy=False,
            )
        )

    found.sort(
        key=lambda item: (
            0
            if item.is_current and not item.is_effectively_archived
            else (1 if item.is_current else 2),
            -item.mtime_ns if item.is_current else 0,
            item.option.essay_id,
        )
    )
    return found


def _pick_default_project(projects: list[_DiscoveredProject]) -> _DiscoveredProject | None:
    candidates = [p for p in projects if p.is_current and p.db_file is not None]
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            1 if item.is_effectively_archived else 0,
            -item.mtime_ns,
            item.option.essay_id,
        )
    )
    return candidates[0]


def _format_sources_references(
    evidence: EvidenceCatalog | None,
    referencing_style: str,
) -> dict[str, str]:
    if evidence is None:
        return {}
    formatted: dict[str, str] = {}
    for rec in evidence.records:
        try:
            text, _runs = format_reference_for_style(
                rec.to_dict(),
                referencing_style=referencing_style,
            )
            formatted[rec.source_id] = text.strip()
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = ""
    return formatted


def _resolve_sources_pdfs(
    essay_id: str,
    evidence: EvidenceCatalog | None,
) -> tuple[dict[str, str], set[str]]:
    if evidence is None:
        return {}, set()
    pdf_uris: dict[str, str] = {}
    missing_ids: set[str] = set()
    for rec in evidence.records:
        uri, missing = resolve_verified_pdf_uri(
            essay_id,
            rec.locator,
            source_id=rec.source_id,
        )
        if uri is not None:
            pdf_uris[rec.source_id] = uri
        if missing:
            missing_ids.add(rec.source_id)
    return pdf_uris, missing_ids


def _empty_state(
    *,
    projects: list[_DiscoveredProject],
    active_essay_id: str | None = None,
    read_only: bool = False,
    empty_reason: str | None = None,
    summary: str | None = None,
) -> SourcesViewState:
    project_options = tuple(p.option for p in projects)
    base_payload = build_sources_view(
        projects=project_options,
        active_essay_id=active_essay_id,
        read_only=read_only,
    )
    payload_dict = base_payload.to_dict()
    if empty_reason is not None:
        payload_dict["empty_reason"] = empty_reason
        payload = SourcesViewPayload(
            schema_version=base_payload.schema_version,
            active_essay_id=base_payload.active_essay_id,
            essay_title=base_payload.essay_title,
            essay_question=base_payload.essay_question,
            phase=base_payload.phase,
            referencing_style=base_payload.referencing_style,
            referencing_style_label=base_payload.referencing_style_label,
            read_only=base_payload.read_only,
            review_passed=base_payload.review_passed,
            review_is_current=base_payload.review_is_current,
            projects=base_payload.projects,
            counts=base_payload.counts,
            sources=base_payload.sources,
            empty_reason=empty_reason,
        )
    else:
        payload = base_payload
    resolved_summary = summary or payload.empty_reason or "No sources found."
    return SourcesViewState(
        payload=payload,
        payload_dict=payload_dict,
        summary=resolved_summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
        source_count=0,
        project_count=len(project_options),
    )


def _read_selected_snapshot(
    seq_id: str,
    db_file: Path,
) -> tuple[
    AssignmentContract | None,
    EvidenceCatalog | None,
    ClaimGraph | None,
    ManuscriptIR | None,
    ReviewVerdict | None,
    str,
    bool,
]:
    if db_file.is_symlink():
        raise OSError("sequence.db cannot be a symlink.")
    refuse_absolute_symlink_chain(db_file)
    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)
    return run_readonly_safe(
        lambda: (
            ro_store.load_contract(),
            ro_store.load_evidence(),
            ro_store.load_claim_graph(),
            ro_store.load_latest_manuscript(),
            ro_store.load_latest_review_verdict(),
            compute_phase(ro_store).value,
            ro_store.is_version_archived(),
        )
    )


def load_sources_view_state(*, essay_id: str | None = None) -> SourcesViewState:
    """Load the read-only Sources & Citations view state for an explicit or default essay."""
    projects = _discover_projects_readonly()
    selected: _DiscoveredProject | None

    if essay_id is not None:
        req_id = _validate_explicit_essay_id(essay_id)
        selected = next((p for p in projects if p.option.essay_id == req_id), None)
        if selected is None:
            return _empty_state(
                projects=projects,
                active_essay_id=None,
                empty_reason=f"No readable essay project found for {req_id}.",
                summary=f"No readable essay project found for {req_id}.",
            )
        if selected.is_legacy or selected.db_file is None:
            reason = "This project uses a previous version format and is read-only."
            return _empty_state(
                projects=projects,
                active_essay_id=req_id,
                read_only=True,
                empty_reason=reason,
                summary=f"{req_id} uses a previous version format and is read-only.",
            )
    else:
        selected = _pick_default_project(projects)
        if selected is None or selected.db_file is None:
            return _empty_state(projects=projects)

    seq_id = selected.option.essay_id
    try:
        (
            contract,
            evidence,
            claim_graph,
            manuscript,
            verdict,
            phase,
            version_archived,
        ) = _read_selected_snapshot(seq_id, selected.db_file)
    except (OSError, ValueError):
        reason = f"Could not read saved data for {seq_id}."
        return _empty_state(
            projects=projects,
            active_essay_id=None,
            read_only=True,
            empty_reason=reason,
            summary=reason,
        )

    raw_style = (
        contract.referencing_style.strip()
        if contract is not None and contract.referencing_style.strip()
        else _DEFAULT_STYLE
    )
    try:
        style_label = style_display_name(raw_style)
    except ValueError:
        style_label = raw_style

    capped_evidence = (
        EvidenceCatalog(records=evidence.records[:MAX_UI_SOURCES])
        if evidence is not None and len(evidence.records) > MAX_UI_SOURCES
        else evidence
    )
    formatted_refs = _format_sources_references(capped_evidence, raw_style)
    pdf_uris, missing_ids = _resolve_sources_pdfs(seq_id, capped_evidence)
    try:
        decision_ai_audit = summarize_decision_audit_provenance(selected.db_file.parent)
    except (OSError, ValueError):
        decision_ai_audit = None
    decision_verdicts: dict[str, dict[str, int]] | None = None
    if manuscript is not None and manuscript.ir_sha256:
        try:
            decision_verdicts = summarize_decision_source_verdicts(
                selected.db_file.parent,
                ir_sha256=manuscript.ir_sha256,
            )
        except (OSError, ValueError):
            decision_verdicts = None
    payload = build_sources_view(
        contract=contract,
        evidence=capped_evidence,
        claim_graph=claim_graph,
        manuscript=manuscript,
        review_verdict=verdict,
        projects=tuple(p.option for p in projects),
        formatted_references_by_id=formatted_refs,
        pdf_file_uris_by_id=pdf_uris,
        missing_pdf_ids=missing_ids,
        active_essay_id=seq_id,
        phase=phase,
        referencing_style=raw_style,
        referencing_style_label=style_label,
        read_only=bool(selected.is_effectively_archived or version_archived),
        decision_ai_audit=decision_ai_audit,
        decision_verdicts_by_id=decision_verdicts,
    )
    source_count = payload.counts.total
    summary = (
        f"Loaded {source_count} source(s) for {seq_id} "
        f"({payload.counts.cited} cited, {payload.counts.planned} planned, "
        f"{payload.counts.unused} unused)."
    )
    return SourcesViewState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
        source_count=source_count,
        project_count=len(projects),
    )


def build_sources_entrypoint_summary() -> dict[str, Any]:
    """Return a compact, zero-write summary for ``essay_research({})`` entrypoint launches."""
    projects = _discover_projects_readonly()
    selected = _pick_default_project(projects)
    if selected is None or selected.db_file is None:
        return {
            "entrypoint": "sources",
            "active_essay_id": None,
            "phase": "",
            "source_count": 0,
            "project_count": len(projects),
        }

    seq_id = selected.option.essay_id
    source_count = 0
    phase = selected.option.phase
    try:
        if not selected.db_file.is_symlink():
            refuse_absolute_symlink_chain(selected.db_file)
            ro_store = SequenceStore.open_readonly(seq_id, db_path=selected.db_file)
            evidence = run_readonly_safe(ro_store.load_evidence)
            source_count = len(evidence.records) if evidence is not None else 0
    except (OSError, ValueError):
        source_count = 0

    return {
        "entrypoint": "sources",
        "active_essay_id": seq_id,
        "phase": phase,
        "source_count": source_count,
        "project_count": len(projects),
    }
