"""Read/write engine projection and actions for the in-app Writing Sheet tab.

Strictly free of MCP, server, and ``sqlite3`` imports: reads open
``SequenceStore.open_readonly`` inside ``run_readonly_safe``, and writes
validate essay IDs, symlinks, archive state, plan approval, and input bounds
before opening a writable ``SequenceStore``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from essay_ui import (
    WritingSheetPoint,
    WritingSheetSourceRef,
    WritingSheetStatus,
    WritingSheetViewPayload,
    build_writing_sheet_view,
)
from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    EvidenceCatalog,
    ManuscriptIR,
    SectionIR,
    StudentSeedNote,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.domain.stylometry_cleaning import classify_student_seed
from essay_writer.engine.fsm import (
    allocate_target_words,
    apply_micro_writing_sheet,
    resolve_section_heading,
    seed_note_matches_section,
    skip_micro_writing_sheet,
)
from essay_writer.engine.ui_sources import (
    DiscoveredProject,
    discover_projects_readonly,
    fast_db_phase,
    pick_default_project,
    project_title,
    validate_explicit_essay_id,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
    run_readonly_safe,
)
from essay_writer.workspace.paths import (
    SEQUENCE_ID,
    is_archived,
    refuse_absolute_symlink_chain,
    work_dir,
)
from essay_writer.workspace.ui_language import load_ui_language
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile

MAX_UI_WRITING_SHEET_POINTS: Final[int] = 12
MAX_UI_NOTE_CHARS: Final[int] = 8_000
MAX_UI_TOTAL_NOTE_CHARS: Final[int] = 32_000
MAX_UI_REASON_CHARS: Final[int] = 500
MAX_UI_SECTION_ID_CHARS: Final[int] = 128
_MAX_GOAL_CHARS: Final[int] = 280
_MAX_EXCERPT_CHARS: Final[int] = 500
_MAX_SOURCES_PER_POINT: Final[int] = 8

_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
_INTRO_CONCLUSION_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "intro",
        "introduction",
        "abstract",
        "conclusion",
        "conclusions",
        "summary",
        "references",
        "bibliography",
        "appendix",
    }
)


class WritingSheetActionError(Exception):
    """Typed plain-language refusal raised by Writing Sheet engine actions."""

    def __init__(
        self,
        code: str,
        message: str,
        next_step: str,
        *,
        essay_id: str | None = None,
        phase: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.essay_id = essay_id
        self.phase = phase
        self.data = dict(data) if data is not None else None


@dataclass(frozen=True)
class WritingSheetState:
    """Projected Writing Sheet state plus concise summary metadata."""

    payload: WritingSheetViewPayload
    payload_dict: dict[str, Any]
    summary: str
    active_essay_id: str | None
    phase: str


@dataclass(frozen=True)
class _WritingSheetSnapshot:
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    claim_graph: ClaimGraph | None
    manuscript: ManuscriptIR | None
    plan_approved: bool
    version_archived: bool
    writing_sheet_status: WritingSheetStatus
    phase: str


def _has_forbidden_single_line_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _has_forbidden_multiline_chars(text: str) -> bool:
    for ch in text:
        if ch in ("\n", "\r", "\t"):
            continue
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _scrub_opt(text: str) -> str:
    return scrub(text) if text else ""


def _is_intro_or_conclusion(section_id: str, heading: str) -> bool:
    tokens = {
        tok
        for raw in (section_id, heading)
        for tok in raw.lower().replace("-", " ").replace("_", " ").split()
        if tok
    }
    return bool(tokens & _INTRO_CONCLUSION_SLUGS)


def _exact_note_matches_section(note: StudentSeedNote, section_id: str, heading: str) -> bool:
    if note.section_id == section_id:
        return True
    folded = note.section_id.strip().casefold()
    if folded in {"general", "unassigned"}:
        return False
    return seed_note_matches_section(note, section_id, heading)


def _build_section_goal(claims: Sequence[ClaimNode], *, use_localized: bool = False) -> str:
    parts: list[str] = []
    for claim in claims:
        raw_text = (
            claim.claim_text_localized
            if use_localized and claim.claim_text_localized.strip()
            else claim.claim_text
        )
        cleaned = " ".join(_scrub_opt(raw_text).split()).strip()
        if not cleaned:
            continue
        if cleaned[-1] not in ".!?。！？":
            cleaned = f"{cleaned}."
        parts.append(cleaned)
        if len(parts) >= 2:
            break
    joined = " ".join(parts)
    if len(joined) > _MAX_GOAL_CHARS:
        return f"{joined[: _MAX_GOAL_CHARS - 1].rstrip()}…"
    return joined


def _build_section_sources(
    claims: Sequence[ClaimNode],
    evidence: EvidenceCatalog | None,
    *,
    use_localized: bool = False,
) -> tuple[WritingSheetSourceRef, ...]:
    out: list[WritingSheetSourceRef] = []
    seen: set[str] = set()
    for claim in claims:
        for ref in claim.evidence_refs:
            sid = ref.source_id.strip()
            if not sid or sid in seen:
                continue
            rec = evidence.get(sid) if evidence is not None else None
            if rec is not None and rec.retracted:
                continue
            seen.add(sid)
            short_cite = _scrub_opt(short_citation_for_record(rec, sid))
            if rec is not None:
                raw_title = (
                    rec.translated_title
                    if use_localized and rec.translated_title.strip()
                    else rec.title
                )
                title = _scrub_opt(raw_title)
                summary = (
                    _scrub_opt(rec.summary_localized.strip())
                    if use_localized and rec.summary_localized.strip()
                    else ""
                )
            else:
                title = ""
                summary = ""
            page_raw = ref.page or (
                rec.printed_pages[0] if rec is not None and rec.printed_pages else None
            )
            page = _scrub_opt(page_raw) if isinstance(page_raw, str) and page_raw.strip() else None
            excerpt_raw = ""
            if ref.quote_or_fact.strip():
                excerpt_raw = ref.quote_or_fact.strip()
            elif rec is not None and rec.quotes:
                excerpt_raw = rec.quotes[0].strip()
            elif rec is not None and rec.key_findings:
                excerpt_raw = rec.key_findings[0].strip()
            excerpt = _scrub_opt(excerpt_raw)
            if len(excerpt) > _MAX_EXCERPT_CHARS:
                excerpt = f"{excerpt[: _MAX_EXCERPT_CHARS - 1].rstrip()}…"
            out.append(
                WritingSheetSourceRef(
                    source_id=sid,
                    short_citation=short_cite or sid,
                    title=title,
                    page=page or None,
                    excerpt=excerpt,
                    summary=summary,
                )
            )
            if len(out) >= _MAX_SOURCES_PER_POINT:
                return tuple(out)
    return tuple(out)


def _select_point_sections(
    planned_ids: Sequence[str],
    *,
    claim_graph: ClaimGraph,
    contract: AssignmentContract | None,
    existing_by_id: Mapping[str, SectionIR],
    seed_notes: Sequence[StudentSeedNote],
    recommended: int,
) -> list[str]:
    if len(planned_ids) <= recommended:
        return list(planned_ids)

    claim_counts = Counter(node.section_id for node in claim_graph.nodes if node.section_id)
    headings = {
        sid: resolve_section_heading(
            sid,
            existing_section=existing_by_id.get(sid),
            planned_ids=planned_ids,
            contract=contract,
        )[0]
        for sid in planned_ids
    }
    order_idx = {sid: idx for idx, sid in enumerate(planned_ids)}

    ranked = sorted(
        planned_ids,
        key=lambda sid: (
            -claim_counts.get(sid, 0),
            1 if _is_intro_or_conclusion(sid, headings[sid]) else 0,
            order_idx[sid],
        ),
    )
    chosen = set(ranked[:recommended])
    for sid in planned_ids:
        if any(_exact_note_matches_section(note, sid, headings[sid]) for note in seed_notes):
            chosen.add(sid)
    return [sid for sid in planned_ids if sid in chosen]


def _empty_writing_sheet_state(
    *,
    active_essay_id: str | None = None,
    essay_title: str = "",
    phase: str = "",
    read_only: bool = False,
    plan_approved: bool = False,
    writing_sheet_status: WritingSheetStatus = "pending",
    target_words: int | None = None,
    has_draft: bool = False,
    empty_reason: str | None = None,
    summary: str | None = None,
) -> WritingSheetState:
    ui_lang = load_ui_language()
    payload = build_writing_sheet_view(
        ui_language=ui_lang,
        active_essay_id=active_essay_id,
        essay_title=_scrub_opt(essay_title),
        phase=phase,
        read_only=read_only,
        plan_approved=plan_approved,
        writing_sheet_status=writing_sheet_status,
        target_words=target_words,
        has_draft=has_draft,
        points=(),
        empty_reason=empty_reason,
    )
    resolved_summary = summary or payload.empty_reason or "Writing sheet is ready."
    return WritingSheetState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=resolved_summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )


def _read_snapshot(seq_id: str, db_file: Path) -> _WritingSheetSnapshot:
    if db_file.is_symlink():
        raise OSError("sequence.db cannot be a symlink.")
    refuse_absolute_symlink_chain(db_file)
    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)

    def _read() -> _WritingSheetSnapshot:
        with ro_store._readonly_snapshot():
            contract = ro_store.load_contract()
            evidence = ro_store.load_evidence()
            claim_graph = ro_store.load_claim_graph()
            manuscript = ro_store.load_latest_manuscript()
            version_archived = ro_store.is_version_archived()
            plan_approved = ro_store.is_plan_approved()
            ws_status = ro_store.get_writing_sheet_status()
            phase = fast_db_phase(
                ro_store,
                version_archived=version_archived,
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                plan_approved=plan_approved,
            )
            return _WritingSheetSnapshot(
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                plan_approved=plan_approved,
                version_archived=version_archived,
                writing_sheet_status=ws_status,
                phase=phase,
            )

    return run_readonly_safe(_read)


def load_writing_sheet_state(*, essay_id: str | None = None) -> WritingSheetState:
    """Load the read-only Writing Sheet view state for an explicit or default essay."""
    projects = discover_projects_readonly()
    selected: DiscoveredProject | None

    if essay_id is not None:
        req_id = validate_explicit_essay_id(essay_id)
        selected = next((p for p in projects if p.option.essay_id == req_id), None)
        if selected is None:
            return _empty_writing_sheet_state(
                active_essay_id=None,
                empty_reason=f"No readable essay project found for {req_id}.",
                summary=f"No readable essay project found for {req_id}.",
            )
        if selected.is_legacy or selected.db_file is None:
            reason = "This project uses a previous version format and is read-only."
            return _empty_writing_sheet_state(
                active_essay_id=req_id,
                read_only=True,
                empty_reason=reason,
                summary=f"{req_id} uses a previous version format and is read-only.",
            )
    else:
        selected = pick_default_project(projects)
        if selected is None or selected.db_file is None:
            return _empty_writing_sheet_state(
                empty_reason="No essay projects found yet.",
                summary="No essay projects found yet.",
            )

    seq_id = selected.option.essay_id
    try:
        snapshot = _read_snapshot(seq_id, selected.db_file)
    except (OSError, ValueError):
        reason = f"Could not read saved data for {seq_id}."
        return _empty_writing_sheet_state(
            active_essay_id=None,
            read_only=True,
            empty_reason=reason,
            summary=reason,
        )

    contract = snapshot.contract
    claim_graph = snapshot.claim_graph
    evidence = snapshot.evidence
    manuscript = snapshot.manuscript
    read_only = bool(selected.is_effectively_archived or snapshot.version_archived)
    target_words = contract.word_band.target_words if contract is not None else None
    has_draft = bool(manuscript is not None and any(sec.paragraphs for sec in manuscript.sections))
    title = project_title(manuscript, contract)

    if (
        not snapshot.plan_approved
        or contract is None
        or claim_graph is None
        or not claim_graph.nodes
    ):
        reason = "Approve your essay plan first to unlock your guided writing sheet."
        return _empty_writing_sheet_state(
            active_essay_id=seq_id,
            essay_title=title,
            phase=snapshot.phase,
            read_only=read_only,
            plan_approved=False,
            writing_sheet_status=snapshot.writing_sheet_status,
            target_words=target_words,
            has_draft=has_draft,
            empty_reason=reason,
            summary=reason,
        )

    recommended = recommended_writing_sheet_points(contract.word_band.target_words)
    planned_ids = tuple(
        dict.fromkeys(node.section_id for node in claim_graph.nodes if node.section_id)
    )
    existing_by_id = (
        {sec.section_id: sec for sec in manuscript.sections} if manuscript is not None else {}
    )
    seed_notes = manuscript.seed_notes if manuscript is not None else ()

    selected_ids = _select_point_sections(
        planned_ids,
        claim_graph=claim_graph,
        contract=contract,
        existing_by_id=existing_by_id,
        seed_notes=seed_notes,
        recommended=recommended,
    )

    claims_by_section: dict[str, list[ClaimNode]] = {}
    for node in claim_graph.nodes:
        if node.section_id:
            claims_by_section.setdefault(node.section_id, []).append(node)

    ui_lang = load_ui_language()
    use_localized = ui_lang.strip().lower() not in {"", "en"}
    title = (
        contract.title_localized.strip()
        if use_localized and contract is not None and contract.title_localized.strip()
        else project_title(manuscript, contract)
    )

    points: list[WritingSheetPoint] = []
    for sec_id in selected_ids:
        english_heading, _locked = resolve_section_heading(
            sec_id,
            existing_section=existing_by_id.get(sec_id),
            planned_ids=planned_ids,
            contract=contract,
        )
        sec_target = allocate_target_words(sec_id, claim_graph=claim_graph, contract=contract)
        sec_claims = claims_by_section.get(sec_id, [])
        loc_heading = ""
        if use_localized:
            loc_heading = next(
                (c.heading_localized.strip() for c in sec_claims if c.heading_localized.strip()),
                "",
            )
        display_heading = loc_heading or english_heading
        heading_subtitle = (
            _scrub_opt(english_heading) if loc_heading and loc_heading != english_heading else ""
        )
        goal = _build_section_goal(sec_claims, use_localized=use_localized)
        sources = _build_section_sources(sec_claims, evidence, use_localized=use_localized)
        matched_notes = [
            note
            for note in seed_notes
            if _exact_note_matches_section(note, sec_id, english_heading)
        ]
        note_text = "\n".join(
            _scrub_opt(note.raw_text).strip() for note in matched_notes if note.raw_text.strip()
        )
        points.append(
            WritingSheetPoint(
                section_id=sec_id,
                heading=_scrub_opt(display_heading) or sec_id,
                heading_subtitle=heading_subtitle,
                target_words=sec_target,
                goal=goal,
                sources=sources,
                note_text=note_text,
                word_count=0,
            )
        )

    payload = build_writing_sheet_view(
        ui_language=ui_lang,
        active_essay_id=seq_id,
        essay_title=_scrub_opt(title),
        phase=snapshot.phase,
        read_only=read_only,
        plan_approved=True,
        writing_sheet_status=snapshot.writing_sheet_status,
        recommended_points=recommended,
        target_words=target_words,
        has_draft=has_draft,
        saved_note_count=len(seed_notes),
        points=points,
        empty_reason=None,
    )
    summary = (
        f"Loaded writing sheet for {seq_id} "
        f"({len(payload.points)} point(s), status: {payload.writing_sheet_status})."
    )
    return WritingSheetState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )


def _validate_writable_essay(
    essay_id: object,
) -> tuple[str, Path, SequenceStore, _WritingSheetSnapshot]:
    if not isinstance(essay_id, str) or _has_forbidden_single_line_chars(essay_id):
        raise WritingSheetActionError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    if any(ch in essay_id for ch in ("/", "\\")) or ".." in essay_id:
        raise WritingSheetActionError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    cleaned = essay_id.strip()
    if not cleaned or not SEQUENCE_ID.fullmatch(cleaned):
        raise WritingSheetActionError(
            "invalid-input",
            "Use a valid versioned essay ID such as URB7010-1.",
            "Choose a versioned essay project ID such as URB7010-1 and try again.",
        )

    seq_folder = work_dir(cleaned)
    try:
        refuse_absolute_symlink_chain(seq_folder)
    except OSError as exc:
        raise WritingSheetActionError(
            "invalid-input",
            "This essay folder could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if seq_folder.is_symlink() or not seq_folder.is_dir():
        raise WritingSheetActionError(
            "not-found",
            f"Essay project {cleaned} was not found.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    db_file = seq_folder / SEQUENCE_DB_NAME
    try:
        refuse_absolute_symlink_chain(db_file)
    except OSError as exc:
        raise WritingSheetActionError(
            "invalid-input",
            "This essay database path could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if db_file.is_symlink():
        raise WritingSheetActionError(
            "invalid-input",
            "This essay database path cannot be a symlink.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        )

    if is_legacy_readonly_folder(seq_folder):
        raise WritingSheetActionError(
            "legacy-format-readonly",
            "This project uses a previous version format and is read-only.",
            "Create a new essay version to edit your Writing Sheet.",
            essay_id=cleaned,
        )

    if not db_file.is_file():
        raise WritingSheetActionError(
            "not-found",
            f"No saved database was found for {cleaned}.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    module_id = cleaned.rsplit("-", 1)[0]
    if is_archived(module_id):
        raise WritingSheetActionError(
            "module-archived",
            "This module is archived and read-only.",
            "Unarchive the module or start a new essay project to make changes.",
            essay_id=cleaned,
        )

    try:
        snapshot = _read_snapshot(cleaned, db_file)
    except (OSError, ValueError) as exc:
        raise WritingSheetActionError(
            "not-found",
            f"Could not read saved data for {cleaned}.",
            "Refresh the essay list and try again.",
            essay_id=cleaned,
        ) from exc

    if snapshot.version_archived:
        raise WritingSheetActionError(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            "Start a new version if you want to edit your Writing Sheet.",
            essay_id=cleaned,
            phase=snapshot.phase,
        )

    if (
        not snapshot.plan_approved
        or snapshot.contract is None
        or snapshot.claim_graph is None
        or not snapshot.claim_graph.nodes
    ):
        raise WritingSheetActionError(
            "plan-approval-required",
            "Approve your essay plan first to unlock your guided writing sheet.",
            "Review and approve your essay plan in chat, then return to this tab.",
            essay_id=cleaned,
            phase=snapshot.phase,
        )

    store = SequenceStore(cleaned, db_path=db_file)
    return cleaned, db_file, store, snapshot


def _validate_notes_input(
    notes: object,
    *,
    allowed_sections: set[str],
    essay_id: str,
    phase: str,
) -> list[tuple[str, str]]:
    if isinstance(notes, (str, bytes)) or not isinstance(notes, Sequence):
        raise WritingSheetActionError(
            "invalid-input",
            "Writing sheet notes must be a list of section notes.",
            "Try saving your notes again.",
            essay_id=essay_id,
            phase=phase,
        )
    if len(notes) > MAX_UI_WRITING_SHEET_POINTS:
        raise WritingSheetActionError(
            "invalid-input",
            f"Too many writing sheet sections were submitted (max {MAX_UI_WRITING_SHEET_POINTS}).",
            "Keep your notes within the shown essay points and try again.",
            essay_id=essay_id,
            phase=phase,
        )

    validated: list[tuple[str, str]] = []
    seen_sections: set[str] = set()
    total_chars = 0
    for item in notes:
        if not isinstance(item, Mapping):
            raise WritingSheetActionError(
                "invalid-input",
                "Each writing sheet note must include a section ID and text.",
                "Try saving your notes again.",
                essay_id=essay_id,
                phase=phase,
            )
        raw_sid = item.get("section_id")
        raw_text = item.get("text")
        if (
            not isinstance(raw_sid, str)
            or not raw_sid.strip()
            or len(raw_sid) > MAX_UI_SECTION_ID_CHARS
            or _has_forbidden_single_line_chars(raw_sid)
        ):
            raise WritingSheetActionError(
                "invalid-input",
                "A writing sheet section ID was invalid.",
                "Refresh the Writing Sheet tab and try again.",
                essay_id=essay_id,
                phase=phase,
            )
        sec_id = raw_sid.strip()
        if sec_id in seen_sections:
            raise WritingSheetActionError(
                "invalid-input",
                f"Duplicate writing sheet section submitted: {sec_id}.",
                "Refresh the Writing Sheet tab and try again.",
                essay_id=essay_id,
                phase=phase,
            )
        if sec_id not in allowed_sections:
            raise WritingSheetActionError(
                "invalid-input",
                f"Section {sec_id} is not part of this essay plan.",
                "Refresh the Writing Sheet tab to match your approved plan.",
                essay_id=essay_id,
                phase=phase,
            )
        if (
            not isinstance(raw_text, str)
            or len(raw_text) > MAX_UI_NOTE_CHARS
            or _has_forbidden_multiline_chars(raw_text)
        ):
            raise WritingSheetActionError(
                "invalid-input",
                "A note contains invalid characters or exceeds the length limit.",
                f"Keep each note under {MAX_UI_NOTE_CHARS:,} characters of plain text.",
                essay_id=essay_id,
                phase=phase,
            )
        total_chars += len(raw_text)
        if total_chars > MAX_UI_TOTAL_NOTE_CHARS:
            raise WritingSheetActionError(
                "invalid-input",
                "Your combined notes exceed the maximum allowed size.",
                f"Keep total notes under {MAX_UI_TOTAL_NOTE_CHARS:,} characters.",
                essay_id=essay_id,
                phase=phase,
            )
        seen_sections.add(sec_id)
        validated.append((sec_id, raw_text))
    return validated


def _parse_seed_notes(validated_notes: Sequence[tuple[str, str]]) -> list[StudentSeedNote]:
    parsed: list[StudentSeedNote] = []
    for sec_id, raw_text in validated_notes:
        normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in normalized.splitlines() if line.strip()]
        for idx, line in enumerate(lines, start=1):
            anchors = extract_citation_anchors(line)
            citation_ids = tuple(dict.fromkeys(anchor.source_id for anchor in anchors))
            kind = classify_student_seed(line)
            parsed.append(
                StudentSeedNote(
                    note_id=f"{sec_id}.note-{idx}",
                    section_id=sec_id,
                    kind=kind,
                    raw_text=line,
                    citation_ids=citation_ids,
                )
            )
    return parsed


def save_writing_sheet_notes(
    *,
    essay_id: str,
    notes: Sequence[Mapping[str, Any]],
    autosave: bool = False,
) -> WritingSheetState:
    """Validate and save student notes from the Writing Sheet tab."""
    cleaned_id, _db_file, store, snapshot = _validate_writable_essay(essay_id)
    if snapshot.claim_graph is None:
        raise WritingSheetActionError(
            "plan-approval-required",
            "Approve your essay plan first to unlock your guided writing sheet.",
            "Review and approve your essay plan in chat, then return to this tab.",
            essay_id=cleaned_id,
            phase=snapshot.phase,
        )
    allowed_sections = {node.section_id for node in snapshot.claim_graph.nodes if node.section_id}
    if snapshot.manuscript is not None:
        allowed_sections.update(
            sec.section_id for sec in snapshot.manuscript.sections if sec.section_id
        )
        allowed_sections.update(
            note.section_id for note in snapshot.manuscript.seed_notes if note.section_id
        )

    validated_notes = _validate_notes_input(
        notes,
        allowed_sections=allowed_sections,
        essay_id=cleaned_id,
        phase=snapshot.phase,
    )
    submitted_sections = {sec_id for sec_id, _text in validated_notes}
    parsed_notes = _parse_seed_notes(validated_notes)

    try:
        if not parsed_notes:
            if not autosave:
                raise WritingSheetActionError(
                    "invalid-input",
                    "Write at least one short note before saving, or choose Skip to start drafting from your plan.",
                    "Add a sentence or bullet point to any card, or click Skip.",
                    essay_id=cleaned_id,
                    phase=snapshot.phase,
                )
            latest = snapshot.manuscript
            if (
                latest is not None
                and latest.sections == ()
                and latest.seed_notes
                and all(note.section_id in submitted_sections for note in latest.seed_notes)
            ):
                store.clear_pre_draft_writing_sheet_notes(actor="student")
            return load_writing_sheet_state(essay_id=cleaned_id)

        apply_micro_writing_sheet(
            store,
            parsed_notes,
            baseline_profile=load_saved_stylometric_profile(),
            actor="student",
            replace_sections=submitted_sections,
            coalesce_pre_draft=autosave,
        )
    except PermissionError as exc:
        raise WritingSheetActionError(
            "version-archived-readonly",
            "This essay version is read-only and cannot be edited.",
            "Start a new version if you want to update your Writing Sheet.",
            essay_id=cleaned_id,
            phase=snapshot.phase,
        ) from exc

    return load_writing_sheet_state(essay_id=cleaned_id)


def validate_skip_writing_sheet(
    *,
    essay_id: object,
    reason: object = "",
) -> tuple[str, SequenceStore, str, str]:
    """Validate essay state and reason for skipping the Writing Sheet without writing."""
    cleaned_id, _db_file, store, snapshot = _validate_writable_essay(essay_id)
    if (
        not isinstance(reason, str)
        or len(reason) > MAX_UI_REASON_CHARS
        or _has_forbidden_single_line_chars(reason)
    ):
        raise WritingSheetActionError(
            "invalid-input",
            "Skip reason contains invalid characters or exceeds the length limit.",
            f"Keep the reason under {MAX_UI_REASON_CHARS} characters of plain text.",
            essay_id=cleaned_id,
            phase=snapshot.phase,
        )
    return cleaned_id, store, snapshot.phase, reason.strip()


def skip_writing_sheet(*, essay_id: str, reason: str = "") -> WritingSheetState:
    """Explicitly skip the Writing Sheet without creating synthetic student notes."""
    cleaned_id, store, phase, clean_reason = validate_skip_writing_sheet(
        essay_id=essay_id, reason=reason
    )
    try:
        skip_micro_writing_sheet(store, actor="student", reason=clean_reason)
    except PermissionError as exc:
        raise WritingSheetActionError(
            "version-archived-readonly",
            "This essay version is read-only and cannot be edited.",
            "Start a new version if you want to update your Writing Sheet.",
            essay_id=cleaned_id,
            phase=phase,
        ) from exc
    return load_writing_sheet_state(essay_id=cleaned_id)
