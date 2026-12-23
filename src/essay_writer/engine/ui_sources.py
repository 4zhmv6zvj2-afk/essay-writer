"""Read-only Sources & Citations view projection for the MCP App companion view.

Strictly free of MCP, server, and ``sqlite3`` imports: every database read goes
through ``SequenceStore.open_readonly`` wrapped in ``store.sequence_db.run_readonly_safe``,
and every PDF URI is verified through ``engine.evidence_verify.resolve_verified_pdf_uri``.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from essay_ui import (
    EssayProjectOption,
    SourcesViewPayload,
    build_activity_view,
    build_sources_view,
)
from essay_writer.citations.camp_cite_adapter import (
    format_reference_for_style,
    style_display_name,
)
from essay_writer.decisions.provenance_store import (
    summarize_decision_audit_provenance,
    summarize_decision_check_details,
    summarize_decision_source_verdicts,
)
from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.evidence_verify import (
    load_verified_pdf_ui_page_maps,
    resolve_verified_pdf_uri,
)
from essay_writer.engine.gates import count_manuscript_words
from essay_writer.engine.ui_delete_archived import (
    ArchivedTrashError,
    compute_archived_trash_plan,
    desktop_trash_supported,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    SETUP_DIRNAME,
    is_archived,
    is_link,
    refuse_absolute_symlink_chain,
    validate_windows_safe_segment,
    workspace_root,
)
from essay_writer.workspace.ui_language import load_ui_language

_DEFAULT_STYLE = "harvard_ctr"
MAX_UI_PROJECTS = 100
MAX_UI_SOURCES = 500
MAX_ACTIVITY_PROVENANCE_EVENTS = 200
MAX_ACTIVITY_REVISIONS = 40
MAX_ACTIVITY_VERDICTS = 40
_OOXML_ZIP_MAGIC = b"PK\x03\x04"
_MAX_DELIVERABLE_BYTES = 100 * 1024 * 1024
_READ_CHUNK_BYTES = 65536
_STUDENT_DELIVERABLE_KEYS: tuple[tuple[str, str], ...] = (
    ("docx_path", "Final essay (.docx)"),
    ("findings_path", "Review findings (.docx)"),
    ("comments_path", "Comments copy (.docx)"),
    ("track_changes_path", "Tracked changes (.docx)"),
)
_BIDI_CONTROL_CHARS: frozenset[str] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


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
class DiscoveredProject:
    option: EssayProjectOption
    is_current: bool
    is_effectively_archived: bool
    mtime_ns: int
    db_file: Path


_DiscoveredProject = DiscoveredProject


def _parse_version_dirname(name: str) -> int | None:
    if not name or not name.isascii() or not name.isdigit() or name.startswith("0"):
        return None
    num = int(name)
    return num if num >= 1 else None


def validate_explicit_essay_id(raw: str) -> str:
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


_validate_explicit_essay_id = validate_explicit_essay_id


def fast_db_phase(
    ro_store: SequenceStore,
    *,
    version_archived: bool,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    claim_graph: ClaimGraph | None,
    manuscript: ManuscriptIR | None,
    plan_approved: bool | None = None,
    draft_approved: bool | None = None,
    is_compiled: bool | None = None,
) -> str:
    """Derive a fast DB-only phase string without PDF extraction or gate evaluation."""
    if version_archived:
        return "COMPLETE"
    if contract is None or ro_store.is_contract_reopen_required():
        return "INGEST_CONTRACT"
    resolved_plan_approved = ro_store.is_plan_approved() if plan_approved is None else plan_approved
    if evidence is None or claim_graph is None or not resolved_plan_approved:
        return "EVIDENCE_GRAPH"
    if ro_store.is_drafting_reopen_required() or manuscript is None:
        return "MICRO_SHEET_AND_DRAFTING"
    planned_ids = {node.section_id for node in claim_graph.nodes if node.section_id}
    drafted_ids = {sec.section_id for sec in manuscript.sections if sec.section_id}
    if planned_ids and any(sid not in drafted_ids for sid in planned_ids):
        return "MICRO_SHEET_AND_DRAFTING"
    if not planned_ids and not drafted_ids:
        return "MICRO_SHEET_AND_DRAFTING"
    resolved_compiled = (
        ro_store.is_compiled_for(manuscript.ir_sha256) if is_compiled is None else is_compiled
    )
    if resolved_compiled:
        return "COMPLETE"
    resolved_draft_approved = (
        ro_store.is_draft_approved_for_compile(manuscript.ir_sha256)
        if draft_approved is None
        else draft_approved
    )
    if resolved_draft_approved:
        return "COMPILE"
    return "VERIFY_AND_REVISE"


_fast_db_phase = fast_db_phase


def project_title(manuscript: ManuscriptIR | None, contract: AssignmentContract | None) -> str:
    if manuscript is not None and manuscript.title.strip():
        return manuscript.title.strip()
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return ""


_project_title = project_title


@dataclass(frozen=True)
class _CandidateEntry:
    seq_id: str
    module: str
    mod_archived: bool
    is_current: bool
    mtime_ns: int
    db_file: Path


def discover_projects_readonly() -> list[DiscoveredProject]:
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
        if is_link(mod_dir) or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        mod_archived = is_archived(mod_dir.name, folder=mod_dir)

        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not is_link(versions_dir):
            numbered: list[tuple[int, Path]] = []
            try:
                version_children = list(versions_dir.iterdir())
            except OSError:
                version_children = []
            for child in version_children:
                if is_link(child) or not child.is_dir():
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
                if db_file.is_file() and not is_link(db_file):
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
                        )
                    )
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)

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

        ro_store = SequenceStore.open_readonly(cand.seq_id, db_path=cand.db_file)
        try:

            def _read_meta(
                s: SequenceStore = ro_store,
            ) -> tuple[bool, str, AssignmentContract | None, ManuscriptIR | None]:
                with s._readonly_snapshot():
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


def pick_default_project(projects: list[DiscoveredProject]) -> DiscoveredProject | None:
    candidates = [p for p in projects if p.is_current]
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


_discover_projects_readonly = discover_projects_readonly
_pick_default_project = pick_default_project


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


def _count_cited_sources(manuscript: ManuscriptIR) -> int:
    seen: set[str] = set()
    for sec in manuscript.sections:
        for para in sec.paragraphs:
            for unit in para:
                for anchor in unit.locked_citations:
                    if anchor.source_id:
                        seen.add(anchor.source_id)
                for anchor in extract_citation_anchors(unit.text):
                    if anchor.source_id:
                        seen.add(anchor.source_id)
        for vis in sec.visuals:
            for anchor in vis.label_citations:
                if anchor.source_id:
                    seen.add(anchor.source_id)
            for txt in (vis.label, vis.caption, vis.source_note):
                if txt:
                    for anchor in extract_citation_anchors(txt):
                        if anchor.source_id:
                            seen.add(anchor.source_id)
    return len(seen)


def _build_compiled_ai_declaration(
    seq_id: str,
    snapshot: _SelectedSnapshot,
    *,
    referencing_style: str,
) -> dict[str, Any] | None:
    if not snapshot.is_compiled or snapshot.manuscript is None:
        return None
    contract = snapshot.contract
    manuscript = snapshot.manuscript
    evidence = snapshot.evidence
    verdict = snapshot.verdict
    exclude_cites = contract.word_band.exclude_in_text_citations if contract is not None else False
    body_words = count_manuscript_words(
        manuscript,
        evidence=evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_cites,
    )
    raw_question = (
        contract.question
        if contract is not None and contract.question.strip()
        else manuscript.title
    )
    review_passed = bool(
        verdict is not None and verdict.passed and verdict.ir_sha256 == manuscript.ir_sha256
    )
    decl = build_ai_use_declaration(
        essay_id=seq_id,
        question=scrub(raw_question),
        genre=contract.genre if contract is not None else "essay",
        body_words=body_words,
        verified_source_count=len(evidence.active_records()) if evidence is not None else 0,
        cited_source_count=_count_cited_sources(manuscript),
        student_seed_count=len(manuscript.seed_notes),
        provenance_events=snapshot.provenance_events,
        review_passed=review_passed,
        student_approved=bool(snapshot.draft_approved or snapshot.is_compiled),
    )
    decl["essay_id"] = scrub(str(decl.get("essay_id", "")))
    decl["question"] = scrub(str(decl.get("question", "")))
    decl["statement"] = scrub(str(decl.get("statement", "")))
    return decl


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


def _has_control_or_bidi(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _open_confined_regular_fd_non_dirfd(seq_abs: Path, rel_parts: tuple[str, ...]) -> int | None:
    """Windows non-``dir_fd`` safe open checking every component for symlinks/junctions."""
    try:
        refuse_absolute_symlink_chain(seq_abs)
        if is_link(seq_abs) or not seq_abs.is_dir():
            return None
        cur = seq_abs
        for segment in rel_parts[:-1]:
            cur = cur / segment
            if is_link(cur) or not cur.is_dir():
                return None
        leaf = cur / rel_parts[-1]
        if is_link(leaf):
            return None
        st = leaf.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None
        seq_resolved = seq_abs.resolve()
        leaf_resolved = leaf.resolve(strict=True)
        if not leaf_resolved.is_relative_to(seq_resolved):
            return None
        leaf_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(leaf, leaf_flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        refuse_absolute_symlink_chain(leaf)
        if (
            is_link(leaf)
            or not leaf.resolve(strict=True).is_relative_to(seq_resolved)
            or not stat.S_ISREG(fst.st_mode)
            or not os.path.samestat(st, fst)
        ):
            os.close(fd)
            return None
    except OSError:
        os.close(fd)
        return None
    return fd


def _open_confined_regular_fd(seq_abs: Path, rel_parts: tuple[str, ...]) -> int | None:
    """Walk ``rel_parts`` from ``seq_abs`` with ``O_DIRECTORY | O_NOFOLLOW`` (or safe fallback)."""
    if not rel_parts or any(not p or p in (".", "..") or p.startswith(".") for p in rel_parts):
        return None
    try:
        for part in rel_parts:
            validate_windows_safe_segment(part)
    except ValueError:
        return None
    if not hasattr(os, "O_DIRECTORY"):
        return _open_confined_regular_fd_non_dirfd(seq_abs, rel_parts)
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    leaf_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        dfd = os.open(seq_abs, dir_flags)
    except OSError:
        return None
    try:
        for segment in rel_parts[:-1]:
            next_fd = os.open(segment, dir_flags, dir_fd=dfd)
            os.close(dfd)
            dfd = next_fd
        return os.open(rel_parts[-1], leaf_flags, dir_fd=dfd)
    except OSError:
        return None
    finally:
        os.close(dfd)


def _hash_and_check_zip_fd(fd: int, expected_sha256: str) -> bool:
    """Verify non-empty regular file, OOXML ZIP magic, and SHA-256 directly on an open fd."""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > _MAX_DELIVERABLE_BYTES:
            return False
        hasher = hashlib.sha256()
        total = 0
        head = b""
        while True:
            chunk = os.read(fd, _READ_CHUNK_BYTES)
            if not chunk:
                break
            if len(head) < 4:
                head += chunk[: 4 - len(head)]
            total += len(chunk)
            if total > _MAX_DELIVERABLE_BYTES:
                return False
            hasher.update(chunk)
        if total <= 0 or head != _OOXML_ZIP_MAGIC:
            return False
        return hmac.compare_digest(hasher.hexdigest().lower(), expected_sha256.lower())
    except OSError:
        return False


def _resolve_verified_deliverables(
    seq_dir: Path,
    raw_deliverables: Mapping[str, str],
    expected_hashes: Mapping[str, str] | None = None,
) -> list[dict[str, str | None]]:
    """Return student-facing ``.docx`` deliverables with verified ``file_uri`` or ``None``."""
    seq_abs = seq_dir if seq_dir.is_absolute() else Path(os.path.abspath(seq_dir))
    seq_dir_ok = False
    seq_resolved: Path | None = None
    try:
        refuse_absolute_symlink_chain(seq_abs)
        if not is_link(seq_abs) and seq_abs.is_dir():
            seq_resolved = seq_abs.resolve()
            seq_dir_ok = True
    except OSError:
        seq_dir_ok = False

    hashes_map = expected_hashes or {}
    out: list[dict[str, str | None]] = []

    for key, label in _STUDENT_DELIVERABLE_KEYS:
        raw = raw_deliverables.get(key)
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or _has_control_or_bidi(cleaned):
            continue
        normalized_parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
        if not normalized_parts or any(p == ".." or p.startswith(".") for p in normalized_parts):
            continue
        basename = normalized_parts[-1]
        if not basename or basename.lower() == ".docx" or not basename.lower().endswith(".docx"):
            continue

        file_uri: str | None = None
        expected_sha = hashes_map.get(basename, "").strip().lower()
        if seq_dir_ok and seq_resolved is not None and len(expected_sha) == 64:
            try:
                raw_path = Path(cleaned)
                abs_path = (
                    raw_path
                    if raw_path.is_absolute()
                    else Path(os.path.abspath(seq_abs / raw_path))
                )
                if abs_path.is_relative_to(seq_abs):
                    rel_parts = abs_path.relative_to(seq_abs).parts
                    fd = _open_confined_regular_fd(seq_abs, rel_parts)
                    if fd is not None:
                        try:
                            if _hash_and_check_zip_fd(fd, expected_sha):
                                candidate = seq_resolved.joinpath(*rel_parts)
                                if candidate.is_relative_to(seq_resolved):
                                    file_uri = candidate.as_uri()
                        finally:
                            os.close(fd)
            except (OSError, ValueError):
                file_uri = None

        out.append(
            {
                "key": key,
                "label": label,
                "filename": basename,
                "file_uri": file_uri,
            }
        )
    return out


def _scrub_text(value: Any) -> Any:
    return scrub(value) if isinstance(value, str) else value


def _scrub_provenance_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for ev in events:
        item = dict(ev)
        item["summary"] = _scrub_text(item.get("summary", ""))
        if isinstance(item.get("created_at"), str):
            item["created_at"] = scrub(item["created_at"])
        raw_details = item.get("details")
        if isinstance(raw_details, Mapping):
            details = dict(raw_details)
            if isinstance(details.get("section_id"), str):
                details["section_id"] = scrub(details["section_id"])
            item["details"] = details
        cleaned.append(item)
    return cleaned


def _scrub_revision_dicts(revisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for rev in revisions:
        item = dict(rev)
        if isinstance(item.get("title"), str):
            item["title"] = scrub(item["title"])
        if isinstance(item.get("created_at"), str):
            item["created_at"] = scrub(item["created_at"])
        sections_out: list[dict[str, Any]] = []
        for raw_sec in item.get("sections", ()):
            if not isinstance(raw_sec, Mapping):
                continue
            sec = dict(raw_sec)
            if isinstance(sec.get("section_id"), str):
                sec["section_id"] = scrub(sec["section_id"])
            if isinstance(sec.get("heading"), str):
                sec["heading"] = scrub(sec["heading"])
            sections_out.append(sec)
        item["sections"] = sections_out
        diffs_out: list[dict[str, Any]] = []
        for raw_diff in item.get("student_revision_log", ()):
            if not isinstance(raw_diff, Mapping):
                continue
            diff = dict(raw_diff)
            if isinstance(diff.get("section_id"), str):
                diff["section_id"] = scrub(diff["section_id"])
            if isinstance(diff.get("summary"), str):
                diff["summary"] = scrub(diff["summary"])
            diffs_out.append(diff)
        item["student_revision_log"] = diffs_out
        cleaned.append(item)
    return cleaned


def _scrub_verdict_dict(verdict: dict[str, Any]) -> dict[str, Any]:
    out = dict(verdict)
    out["examiner_summary"] = _scrub_text(out.get("examiner_summary", ""))
    if isinstance(out.get("created_at"), str):
        out["created_at"] = scrub(out["created_at"])
    tickets_out: list[dict[str, Any]] = []
    for raw in out.get("revision_tickets", ()):
        if not isinstance(raw, Mapping):
            continue
        t = dict(raw)
        for field in ("section_id", "reason", "excerpt", "suggested_action", "student_response"):
            if isinstance(t.get(field), str):
                t[field] = scrub(t[field])
        tickets_out.append(t)
    out["revision_tickets"] = tickets_out

    findings_out: list[dict[str, Any]] = []
    for raw in out.get("craft_findings", ()):
        if not isinstance(raw, Mapping):
            continue
        f = dict(raw)
        for field in ("section_id", "message", "excerpt", "remediation"):
            if isinstance(f.get(field), str):
                f[field] = scrub(f[field])
        findings_out.append(f)
    out["craft_findings"] = findings_out

    notes_out: list[dict[str, Any]] = []
    for raw in out.get("claim_support_notes", ()):
        if not isinstance(raw, Mapping):
            continue
        n = dict(raw)
        for field in ("section_id", "essay_claim", "source_says", "suggested_fix"):
            if isinstance(n.get(field), str):
                n[field] = scrub(n[field])
        notes_out.append(n)
    out["claim_support_notes"] = notes_out
    return out


@dataclass(frozen=True)
class _SelectedSnapshot:
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    claim_graph: ClaimGraph | None
    manuscript: ManuscriptIR | None
    verdict: ReviewVerdict | None
    phase: str
    version_archived: bool
    provenance_events: list[dict[str, Any]]
    revisions: list[dict[str, Any]]
    review_verdicts: list[ReviewVerdict]
    plan_approved: bool
    draft_approved: bool
    is_compiled: bool
    raw_deliverables: dict[str, str]
    deliverable_hashes: dict[str, str]


def _build_decision_checks_dict(
    details: Mapping[str, Any] | None,
    *,
    sources_payload: SourcesViewPayload,
    claim_graph: ClaimGraph | None,
    manuscript: ManuscriptIR | None,
) -> dict[str, Any]:
    """Join Decision AI check IDs/counts against scrubbed essay text and PDF quotes."""
    short_by_sid = {s.source_id: s.short_citation for s in sources_payload.sources}
    first_quote_by_sid = {
        s.source_id: (s.quotes[0] if s.quotes else (s.key_findings[0] if s.key_findings else ""))
        for s in sources_payload.sources
    }
    section_headings: dict[str, str] = {}
    sentence_text_by_key: dict[tuple[str, str], str] = {}
    if manuscript is not None:
        for sec in manuscript.sections:
            section_headings[sec.section_id] = sec.heading
            for para in sec.paragraphs:
                for unit in para:
                    sentence_text_by_key[(sec.section_id, unit.sentence_id)] = unit.text

    claim_lookup: dict[tuple[str, str], tuple[str, str, str]] = {}
    if claim_graph is not None:
        for node in claim_graph.nodes:
            sec_lbl = section_headings.get(node.section_id, "")
            for ref in node.evidence_refs:
                claim_lookup[(node.claim_id, ref.source_id)] = (
                    node.claim_text,
                    ref.quote_or_fact,
                    sec_lbl,
                )

    audit = sources_payload.decision_ai_audit
    used_local_backup = bool(audit is not None and audit.fallback_to_local_count > 0)
    verified_pdf_count = sum(1 for s in sources_payload.sources if s.pdf_file_uri is not None)
    quote_count = sum(len(s.quotes) for s in sources_payload.sources)

    out: dict[str, Any] = {
        "papers_ranked": None,
        "plan_check": None,
        "claim_check": None,
        "pdf_page_check": None,
        "used_local_backup": used_local_backup,
        "verified_pdf_count": verified_pdf_count,
        "cited_count": sources_payload.counts.cited,
        "quote_count": quote_count,
        "missing_pdf_count": sources_payload.counts.missing_pdf,
        "retracted_count": sources_payload.counts.retracted,
    }
    if details is None:
        return out

    out["papers_ranked"] = details.get("papers_ranked")

    raw_plan = details.get("plan_items")
    plan_items: list[dict[str, str]] = []
    if isinstance(raw_plan, (list, tuple)):
        for entry in raw_plan:
            if not isinstance(entry, Mapping):
                continue
            cid = str(entry.get("claim_id", "")).strip()
            sid = str(entry.get("source_id", "")).strip()
            label = str(entry.get("label", "")).strip()
            claim_text, quote, sec_lbl = claim_lookup.get((cid, sid), ("", "", ""))
            if not quote:
                quote = first_quote_by_sid.get(sid, "")
            src_lbl = short_by_sid.get(sid, f"@{sid}" if sid else "")
            plan_items.append(
                {
                    "label": label,
                    "source_label": scrub(src_lbl) if src_lbl else "",
                    "claim_text": scrub(claim_text) if claim_text else "",
                    "source_quote": scrub(quote) if quote else "",
                    "section_label": scrub(sec_lbl) if sec_lbl else "",
                }
            )
    if plan_items:
        out["plan_check"] = {"items": plan_items, "checked_count": len(plan_items)}

    raw_draft = details.get("draft_items")
    text_items: list[dict[str, str]] = []
    visual_items: list[dict[str, str]] = []
    if isinstance(raw_draft, (list, tuple)):
        for entry in raw_draft:
            if not isinstance(entry, Mapping):
                continue
            sec_id = str(entry.get("section_id", "")).strip()
            sent_id = str(entry.get("sentence_id", "")).strip()
            verdict = str(entry.get("verdict", "")).strip()
            lane = str(entry.get("lane", "text")).strip()
            raw_sids = entry.get("source_ids")
            sids = (
                [str(s).strip() for s in raw_sids if str(s).strip()]
                if isinstance(raw_sids, (list, tuple))
                else []
            )
            draft_text = sentence_text_by_key.get((sec_id, sent_id), "")
            sec_lbl = section_headings.get(sec_id, "")
            first_sid = sids[0] if sids else ""
            src_lbl = ", ".join(short_by_sid.get(s, f"@{s}") for s in sids[:2])
            quote = first_quote_by_sid.get(first_sid, "") if first_sid else ""
            item_dict = {
                "verdict": verdict,
                "source_label": scrub(src_lbl) if src_lbl else "",
                "claim_text": scrub(draft_text) if draft_text else "",
                "source_quote": scrub(quote) if quote else "",
                "section_label": scrub(sec_lbl) if sec_lbl else "",
            }
            if lane == "visual":
                visual_items.append(item_dict)
            else:
                text_items.append(item_dict)

    cached_text_counts = details.get("cached_text_counts")
    if text_items:
        out["claim_check"] = {"items": text_items, "checked_count": len(text_items)}
    elif isinstance(cached_text_counts, Mapping) and cached_text_counts:
        out["claim_check"] = {"counts": dict(cached_text_counts)}

    cached_visual_counts = details.get("cached_visual_counts")
    if visual_items:
        out["pdf_page_check"] = {"items": visual_items, "checked_count": len(visual_items)}
    elif isinstance(cached_visual_counts, Mapping) and cached_visual_counts:
        out["pdf_page_check"] = {"counts": dict(cached_visual_counts)}

    return out


def _empty_state(
    *,
    projects: list[_DiscoveredProject],
    active_essay_id: str | None = None,
    read_only: bool = False,
    empty_reason: str | None = None,
    summary: str | None = None,
) -> SourcesViewState:
    project_options = tuple(p.option for p in projects)
    ui_lang = load_ui_language()
    empty_activity = build_activity_view(ui_language=ui_lang)
    base_payload = build_sources_view(
        projects=project_options,
        active_essay_id=active_essay_id,
        read_only=read_only,
        activity=empty_activity,
        ui_language=ui_lang,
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
            activity=empty_activity,
            ui_language=base_payload.ui_language,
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
) -> _SelectedSnapshot:
    if is_link(db_file):
        raise OSError("sequence.db cannot be a symlink.")
    refuse_absolute_symlink_chain(db_file)
    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)

    def _read() -> _SelectedSnapshot:
        with ro_store._readonly_snapshot():
            contract = ro_store.load_contract()
            evidence = ro_store.load_evidence()
            claim_graph = ro_store.load_claim_graph()
            manuscript = ro_store.load_latest_manuscript()
            version_archived = ro_store.is_version_archived()
            provenance_events = ro_store.list_provenance_tail(MAX_ACTIVITY_PROVENANCE_EVENTS)
            rev_rows = ro_store.list_manuscript_revisions(tail_limit=MAX_ACTIVITY_REVISIONS)
            revisions: list[dict[str, Any]] = []
            for rev_num, rev_sha, rev_ts in rev_rows:
                rev_ms = ro_store.load_manuscript_revision(rev_num)
                if rev_ms is not None:
                    rev_dict = rev_ms.to_dict()
                    rev_dict["created_at"] = rev_ts
                    revisions.append(rev_dict)
                else:
                    revisions.append(
                        {
                            "revision": rev_num,
                            "ir_sha256": rev_sha,
                            "created_at": rev_ts,
                            "sections": [],
                            "student_revision_log": [],
                        }
                    )
            review_verdicts = ro_store.list_review_verdicts(tail_limit=MAX_ACTIVITY_VERDICTS)
            verdict = review_verdicts[-1] if review_verdicts else None
            plan_approved = ro_store.is_plan_approved()
            if manuscript is not None:
                draft_approved = ro_store.is_draft_approved_for_compile(manuscript.ir_sha256)
                is_compiled = ro_store.is_compiled_for(manuscript.ir_sha256)
                raw_deliverables = (
                    ro_store.load_compiled_deliverables(manuscript.ir_sha256) if is_compiled else {}
                )
                deliverable_hashes = (
                    ro_store.load_compiled_deliverable_hashes(manuscript.ir_sha256)
                    if is_compiled
                    else {}
                )
            else:
                draft_approved = False
                is_compiled = False
                raw_deliverables = {}
                deliverable_hashes = {}
            phase = _fast_db_phase(
                ro_store,
                version_archived=version_archived,
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                plan_approved=plan_approved,
                draft_approved=draft_approved,
                is_compiled=is_compiled,
            )
            return _SelectedSnapshot(
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                verdict=verdict,
                phase=phase,
                version_archived=version_archived,
                provenance_events=provenance_events,
                revisions=revisions,
                review_verdicts=review_verdicts,
                plan_approved=plan_approved,
                draft_approved=draft_approved,
                is_compiled=is_compiled,
                raw_deliverables=raw_deliverables,
                deliverable_hashes=deliverable_hashes,
            )

    return run_readonly_safe(_read)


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
    else:
        selected = _pick_default_project(projects)
        if selected is None:
            return _empty_state(projects=projects)

    seq_id = selected.option.essay_id
    try:
        snapshot = _read_selected_snapshot(seq_id, selected.db_file)
    except (OSError, ValueError):
        reason = f"Could not read saved data for {seq_id}."
        return _empty_state(
            projects=projects,
            active_essay_id=None,
            read_only=True,
            empty_reason=reason,
            summary=reason,
        )

    contract = snapshot.contract
    evidence = snapshot.evidence
    claim_graph = snapshot.claim_graph
    manuscript = snapshot.manuscript
    verdict = snapshot.verdict
    phase = snapshot.phase
    version_archived = snapshot.version_archived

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
    pdf_page_index_maps, pdf_total_pages = load_verified_pdf_ui_page_maps(
        seq_id,
        capped_evidence,
    )
    ai_use_declaration = _build_compiled_ai_declaration(
        seq_id,
        snapshot,
        referencing_style=raw_style,
    )
    try:
        decision_ai_audit = summarize_decision_audit_provenance(selected.db_file.parent)
    except (OSError, ValueError, RecursionError):
        decision_ai_audit = None
    decision_verdicts: dict[str, dict[str, int]] | None = None
    if manuscript is not None and manuscript.ir_sha256:
        try:
            decision_verdicts = summarize_decision_source_verdicts(
                selected.db_file.parent,
                ir_sha256=manuscript.ir_sha256,
            )
        except (OSError, ValueError, RecursionError):
            decision_verdicts = None
    verified_deliverables = (
        _resolve_verified_deliverables(
            selected.db_file.parent,
            snapshot.raw_deliverables,
            expected_hashes=snapshot.deliverable_hashes,
        )
        if snapshot.is_compiled
        else []
    )
    try:
        raw_check_details = summarize_decision_check_details(
            selected.db_file.parent,
            ir_sha256=manuscript.ir_sha256 if manuscript is not None else "",
        )
    except (OSError, ValueError, RecursionError):
        raw_check_details = None
    ui_lang = load_ui_language()
    use_localized = ui_lang.strip().lower() not in {"", "en"}
    scrubbed_evidence = (
        EvidenceCatalog(
            records=tuple(
                replace(
                    rec,
                    translated_title=(scrub(rec.translated_title) if rec.translated_title else ""),
                    summary_localized=(
                        scrub(rec.summary_localized) if rec.summary_localized else ""
                    ),
                )
                for rec in capped_evidence.records
            )
        )
        if capped_evidence is not None and use_localized
        else capped_evidence
    )
    scrubbed_contract = (
        replace(
            contract,
            title_localized=scrub(contract.title_localized) if contract.title_localized else "",
            question_localized=(
                scrub(contract.question_localized) if contract.question_localized else ""
            ),
        )
        if contract is not None and use_localized
        else contract
    )
    scrubbed_claim_graph = (
        ClaimGraph(
            thesis_or_purpose=claim_graph.thesis_or_purpose,
            nodes=tuple(
                replace(
                    node,
                    claim_text_localized=(
                        scrub(node.claim_text_localized) if node.claim_text_localized else ""
                    ),
                    heading_localized=(
                        scrub(node.heading_localized) if node.heading_localized else ""
                    ),
                )
                for node in claim_graph.nodes
            ),
        )
        if claim_graph is not None and use_localized
        else claim_graph
    )
    short_citations_by_id = (
        {
            rec.source_id: short_citation_for_record(rec, rec.source_id)
            for rec in scrubbed_evidence.records
        }
        if scrubbed_evidence is not None
        else {}
    )
    base_payload = build_sources_view(
        contract=scrubbed_contract,
        evidence=scrubbed_evidence,
        claim_graph=scrubbed_claim_graph,
        manuscript=manuscript,
        review_verdict=verdict,
        projects=tuple(p.option for p in projects),
        formatted_references_by_id=formatted_refs,
        short_citations_by_id=short_citations_by_id,
        pdf_file_uris_by_id=pdf_uris,
        missing_pdf_ids=missing_ids,
        pdf_page_index_maps_by_id=pdf_page_index_maps,
        pdf_total_pages_by_id=pdf_total_pages,
        active_essay_id=seq_id,
        phase=phase,
        referencing_style=raw_style,
        referencing_style_label=style_label,
        read_only=bool(selected.is_effectively_archived or version_archived),
        decision_ai_audit=decision_ai_audit,
        decision_verdicts_by_id=decision_verdicts,
        ui_language=ui_lang,
        ai_use_declaration=ai_use_declaration,
    )
    decision_checks_dict = _build_decision_checks_dict(
        raw_check_details,
        sources_payload=base_payload,
        claim_graph=claim_graph,
        manuscript=manuscript,
    )
    activity = build_activity_view(
        phase=phase,
        latest_ir_sha256=manuscript.ir_sha256 if manuscript is not None else "",
        revisions=_scrub_revision_dicts(snapshot.revisions),
        review_verdicts=[_scrub_verdict_dict(rv.to_dict()) for rv in snapshot.review_verdicts],
        provenance_events=_scrub_provenance_events(snapshot.provenance_events),
        plan_approved=snapshot.plan_approved,
        draft_approved=snapshot.draft_approved,
        is_compiled=snapshot.is_compiled,
        deliverables=verified_deliverables,
        ui_language=ui_lang,
        decision_checks=decision_checks_dict,
    )
    can_trash_archived = False
    trash_scope = ""
    trash_state_sha256 = ""
    if (selected.is_effectively_archived or version_archived) and desktop_trash_supported():
        try:
            trash_plan = compute_archived_trash_plan(seq_id)
            can_trash_archived = True
            trash_scope = trash_plan.scope
            trash_state_sha256 = trash_plan.state_sha256
        except (ArchivedTrashError, OSError, ValueError):
            can_trash_archived = False
            trash_scope = ""
            trash_state_sha256 = ""
    payload = replace(
        base_payload,
        activity=activity,
        can_trash_archived=can_trash_archived,
        trash_scope=trash_scope,
        trash_state_sha256=trash_state_sha256,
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
        if not is_link(selected.db_file):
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
