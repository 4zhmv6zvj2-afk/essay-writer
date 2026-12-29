"""Pure, zero-I/O University AI-Use Declaration builder for essay-writer.

Generates a concise, plain-English, copy-pasteable AI-use acknowledgement
statement and structured verification facts for chat delivery only. Never
embedded into compiled student ``.docx`` deliverables.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

_GENRE_LABELS: Final[dict[str, str]] = {
    "essay": "essay",
    "report": "report",
    "reflective_diary": "reflective diary",
}

_STAGE_EVENT_MAP: Final[tuple[tuple[str, frozenset[str]], ...]] = (
    (
        "assignment_planning",
        frozenset({"contract_saved", "claim_graph_saved", "plan_approved"}),
    ),
    ("source_verification", frozenset({"evidence_saved"})),
    ("voice_anchoring", frozenset({"writing_sheet_imported"})),
    ("drafting_assistance", frozenset({"manuscript_saved"})),
    ("independent_review_and_checks", frozenset({"review_verdict_saved"})),
    ("formatting_and_compilation", frozenset({"compiled"})),
)


def _clean_single_line(text: str) -> str:
    return " ".join(text.strip().split())


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _build_citation_sentence(pdf_clause: str, cited_clause: str, unverified_count: int) -> str:
    if unverified_count <= 0:
        return (
            f"All cited sources were opened locally ({pdf_clause}, {cited_clause}), "
            "and zero unverified citations were exported."
        )
    manual_clause = (
        "1 citation entered manually and not checked"
        if unverified_count == 1
        else f"{unverified_count} citations entered manually and not checked"
    )
    return (
        f"All cited sources were opened locally ({pdf_clause}, {cited_clause}), "
        f"with {manual_clause}."
    )


def build_ai_use_declaration(
    *,
    essay_id: str,
    question: str,
    genre: str,
    body_words: int,
    verified_source_count: int,
    cited_source_count: int,
    student_seed_count: int,
    provenance_events: Sequence[Mapping[str, Any]],
    review_passed: bool,
    student_approved: bool,
    unverified_citations_exported: int = 0,
) -> dict[str, Any]:
    """Build a deterministic, chat-only University AI-Use Acknowledgement Statement.

    Parameters are coerced defensively into non-negative counts and clean plain
    English so the resulting statement can be pasted directly into a university
    course's AI-disclosure box without exposing internal hashes, file paths, or jargon.
    """
    clean_essay_id = _clean_single_line(str(essay_id or ""))
    clean_question = _clean_single_line(str(question or ""))
    norm_genre = str(genre or "essay").strip().casefold()
    work_label = _GENRE_LABELS.get(norm_genre, "essay")

    words = max(0, int(body_words))
    opened_pdfs = max(0, int(verified_source_count))
    cited_sources = max(0, int(cited_source_count))
    seed_notes = max(0, int(student_seed_count))
    unverified_count = max(0, int(unverified_citations_exported))

    last_rf_idx = -1
    for idx, ev in enumerate(provenance_events):
        if isinstance(ev, Mapping):
            raw_type = ev.get("event_type")
            if isinstance(raw_type, str) and raw_type.strip() == "rolled_forward":
                last_rf_idx = idx
    scoped_events = provenance_events[last_rf_idx + 1 :] if last_rf_idx >= 0 else provenance_events

    event_types: set[str] = set()
    for ev in scoped_events:
        if isinstance(ev, Mapping):
            raw_type = ev.get("event_type")
            if isinstance(raw_type, str) and raw_type.strip():
                event_types.add(raw_type.strip())

    stages_assisted: list[str] = []
    for stage_name, trigger_events in _STAGE_EVENT_MAP:
        triggered = bool(event_types & trigger_events)
        if not triggered:
            if stage_name == "source_verification" and opened_pdfs > 0:
                triggered = True
            elif stage_name == "voice_anchoring" and seed_notes > 0:
                triggered = True
            elif stage_name == "drafting_assistance" and words > 0:
                triggered = True
            elif stage_name == "independent_review_and_checks" and review_passed:
                triggered = True
        if triggered:
            stages_assisted.append(stage_name)

    checkpoints_approved: list[str] = []
    if "plan_approved" in event_types:
        checkpoints_approved.append("plan_approved")
    if "writing_sheet_imported" in event_types:
        checkpoints_approved.append("writing_sheet_imported")
    elif "writing_sheet_skipped" in event_types:
        checkpoints_approved.append("writing_sheet_skipped")
    if review_passed:
        checkpoints_approved.append("independent_review_passed")
    if student_approved:
        checkpoints_approved.append("final_draft_approved")

    word_clause = f" ({_plural(words, 'word', 'words')})" if words > 0 else ""
    pdf_clause = _plural(opened_pdfs, "verified PDF", "verified PDFs")
    cited_clause = f"{cited_sources} cited"

    citation_sentence = _build_citation_sentence(pdf_clause, cited_clause, unverified_count)

    sentences: list[str] = [
        (
            f"I used Essay Writer, a local academic planning and verification assistant, "
            f"while preparing this {work_label}{word_clause} to organize sources, verify "
            f"quotations and page numbers against opened local PDFs, and run pre-submission "
            f"structural and consistency checks."
        ),
        citation_sentence,
    ]

    if seed_notes > 0:
        sentences.append(
            f"My own writing notes ({_plural(seed_notes, 'point', 'points')}) guided "
            f"the structure and voice of the draft."
        )

    if student_approved:
        sentences.append(
            f"I reviewed and approved the {work_label} plan and final draft before export, "
            f"and I take full scholarly responsibility for the submitted work."
        )
    else:
        sentences.append(
            "Final student review and approval remain required before submission, "
            "and I take full scholarly responsibility for the submitted work."
        )

    statement = " ".join(sentences)

    return {
        "essay_id": clean_essay_id,
        "question": clean_question,
        "genre": norm_genre if norm_genre in _GENRE_LABELS else "essay",
        "body_words": words,
        "statement": statement,
        "stages_assisted": stages_assisted,
        "opened_pdf_count": opened_pdfs,
        "cited_source_count": cited_sources,
        "checkpoints_approved": checkpoints_approved,
        "student_voice_notes_used": seed_notes,
        "review_passed": bool(review_passed),
        "student_approved": bool(student_approved),
        "unverified_citations_exported": unverified_count,
    }
