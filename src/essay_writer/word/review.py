"""Independent review. One review interface.

Stage 6 is the first Word path. Stage 9 reviews the opened Word file before stage 10.
Only seat=reviewer can store a pass or fail verdict. When a mark scheme is present,
a pass aims at the highest band. That rule is HIGHEST_BAND, applied by assignment_gate
before a verdict is stored. Stage 9 also marks the top-band table cells for argument,
evidence, and critical thinking. Format and citations stay with the writer. A pass is
refused when the opened Word file misses a word band, a cover field, or a diary heading
already parsed from the brief, the marking table, or the diary.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from docx import Document

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import (
    BAND_RANGE,
    BAND_RANK,
    assignment_gate,
    assignment_requirements,
    cover_field_rows,
    cover_lines_from_field_rows,
    covers_words,
    gate_content_words,
    mark_scheme_text,
    numeric_band,
)
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.brief.cover_spec import cover_residue_line, cover_stored_title
from essay_writer.citations.cite_open import open_for_citation, read_gathered_text
from essay_writer.citations.textutil import count_words, is_reference_heading
from essay_writer.citations.writer_markers import has_markers
from essay_writer.diagnostics.build_status import begin_mid_build, complete_job
from essay_writer.domain.ir import ManuscriptIR, ReviewVerdict, RubricRow
from essay_writer.domain.manuscript_codec import pack_to_manuscript, parse_section_markdown
from essay_writer.domain.stylometry import audit_stylometry, standard_profile
from essay_writer.install.first_run import copy_deliverable_to_mac
from essay_writer.model_contract import (
    CLAIM_CHECKS,
    NORTH_STAR,
    ContractRefusal,
    parse_verdict,
)
from essay_writer.prompt_content import REVIEW_PROMPT
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.saved_sources import sources_path
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.student_voice import say
from essay_writer.word import saved_draft as _saved_draft
from essay_writer.word import word as _word_mod
from essay_writer.word.docx_primitives import (
    COVER_WORD_COUNT_RE,
    WORD_TITLE_LIMIT,
    add_heading,
    document_title,
    save_docx,
    style_document,
)
from essay_writer.word.docx_primitives import (
    paragraph as add_paragraph,
)
from essay_writer.word.draft_length import student_review_text
from essay_writer.word.draft_record import (
    band_edges,
    evaluate_word_band,
    exclude_citations_from_requirements,
)
from essay_writer.word.essay_draft import chat_docx, chat_word_metadata
from essay_writer.word.gates import unquoted_exact
from essay_writer.word.reference_gates import clear_review_references
from essay_writer.word.review_state import (
    TOOL,
    CopyShaEntry,
    EqrStageRecord,
    OpenedDocxRead,
    OpenedWordCopy,
    OpenedWordReport,
    SubmitUnlockReport,
    eqr_record,
    eqr_verdict,
    essay_record_fingerprint,
    final_review,
    findings_note_clears,
    finished_word_path,
    open_finished_word,
    read_submit_word,
    stored_review_record_hash,
    stored_review_word_hashes,
    submit_pass_unlocked,
    submit_word_path,
)
from essay_writer.workspace.confirm import (
    PERSON_BLOCK,
    PREVIEW,
    SAVE,
    WRITER_CLEARS_LEFT,
    confirm_ready,
    consume_draft,
    now,
    phase_refusal,
    refuse,
    save_draft,
    writer_clears_left,
)
from essay_writer.workspace.durable import RepoSaveRefused, repo_save_refused
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    module_code,
    sequence_number,
    sequence_write_error,
    work_dir,
)
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state, state_lock
from essay_writer.workspace.user_place import (
    FINDINGS_UNMOUNTED,
    documents_root,
    findings_place,
)
from essay_writer.workspace.voice_profile import load_stylometric_profile

STAGES = frozenset({"6", "9"})
FIRST_DRAFT_WORD_LINE = "The first-draft Word file is saved from the draft that was reviewed."
_WORD_NOT_SAVED = "The finished Word file is not saved yet."

HIGHEST_BAND = prompt_text("reviewer/review.md", "highest_band")

BOTH_PLACES = prompt_text("reviewer/review.md", "both_places")

# Operator briefing. The stage prompt is REVIEW_PROMPT. This tail is not that prompt.
REVIEW_INSTRUCTIONS = (
    REVIEW_PROMPT
    + "\nEssay Bot may relay your verdict to the user. Grok Build does not own this chat."
)

__all__ = [
    "BOTH_PLACES",
    "CLAIM_CHECKS",
    "CopyShaEntry",
    "EqrStageRecord",
    "FIRST_DRAFT_WORD_LINE",
    "HIGHEST_BAND",
    "NORTH_STAR",
    "OpenedDocxRead",
    "OpenedWordCopy",
    "OpenedWordReport",
    "PERSON_BLOCK",
    "REVIEW_INSTRUCTIONS",
    "REVIEW_PROMPT",
    "STAGES",
    "SubmitUnlockReport",
    "TOOL",
    "WRITER_CLEARS_LEFT",
    "answers_assignment_question",
    "build_findings",
    "claim_check_opened",
    "engagement_misses",
    "eqr_record",
    "eqr_verdict",
    "essay_record_fingerprint",
    "essay_review",
    "final_review",
    "findings_note_clears",
    "finished_word_path",
    "mark_top_band_rows",
    "open_finished_word",
    "opened_word_gate",
    "place_findings_note",
    "read_submit_word",
    "read_top_band_rows",
    "stage6_scope",
    "stored_review_record_hash",
    "stored_review_word_hashes",
    "student_findings_text",
    "submit_pass_unlocked",
    "submit_word_path",
    "with_opened_places",
    "with_top_band_marks",
    "write_findings_note",
    "writer_clears_left",
]


def _body_without_references(text: str) -> str:
    """Opened body text before the reference list.

    A reference list reproduces gathered metadata by design; it is not copied
    prose. The claim check scans only the body so a bibliography line cannot be
    reported as an unquoted gathered sentence.
    """
    kept: list[str] = []
    for line in text.splitlines():
        if is_reference_heading(line):
            break
        kept.append(line)
    return "\n".join(kept)


def claim_check_opened(essay_id: str, text: str) -> dict[str, Any]:
    """Compare the opened Word text with gathered files already stored. No new look-up."""
    if not text.strip():
        return {"ran": False, "matches": [], "pdfs": [], "unreadable": []}

    gathered: list[str] = []
    pdfs: list[str] = []
    unreadable: list[str] = []
    seen_paths: set[Path] = set()
    state = load_state(essay_id)
    research = state.get("research") if isinstance(state.get("research"), dict) else {}
    for depth in ("summary", "full"):
        record = research.get(depth) if isinstance(research, dict) else None
        sources = record.get("sources") if isinstance(record, dict) else None
        if not isinstance(sources, list):
            continue
        for source in sources:
            if not isinstance(source, dict):
                continue
            locator = source.get("locator") or source.get("path")
            if not isinstance(locator, str) or not locator.strip():
                continue
            path = research_file(essay_id, locator.strip())
            if path is None or not path.is_file():
                continue
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            try:
                extracted = read_gathered_text(path, essay_id)
            except (OSError, ValueError):
                unreadable.append(path.name)
                continue
            if (
                path.suffix.lower() == ".pdf"
                and not extracted.strip()
                and open_for_citation(path, essay_id).unquoted
            ):
                unreadable.append(path.name)
                continue
            gathered.append(extracted)
            if path.suffix.lower() == ".pdf":
                pdfs.append(path.name)
    if not gathered:
        return {"ran": False, "matches": [], "pdfs": pdfs, "unreadable": unreadable}
    return {
        "ran": True,
        "matches": unquoted_exact(_body_without_references(text), gathered),
        "pdfs": pdfs,
        "unreadable": unreadable,
    }


def _draft_does_assignment(record: dict[str, Any], opened_text: str) -> str:
    question = record.get("question") if isinstance(record.get("question"), str) else ""
    if not opened_text.strip():
        if question:
            return (
                "The draft is not saved, so it does not do the assignment yet. "
                f"Question: {question}"
            )
        return "The draft is not saved, so it does not do the assignment yet."
    does = True
    named = record.get("format") if isinstance(record.get("format"), str) else ""
    if named and named not in opened_text.casefold():
        does = False
    if question and not covers_words(opened_text, gate_content_words(question)):
        does = False
    if question:
        if does:
            return f"The draft does the assignment. Question: {question}"
        return f"The draft does not do the assignment. Question: {question}"
    if named and does:
        return "The draft does the assignment."
    if named:
        return "The draft does not do the assignment."
    return "No assignment question is on the brief, so the draft is not judged against one."


def build_findings(essay_id: str, opened: OpenedWordReport, claim: dict[str, Any]) -> str:
    """Overall judgement first, then claim checks against opened PDFs."""

    record = essay_assignment_gate.read_assignment(essay_id)
    scores, format_line, _question_line = basics_pass_lines(essay_id)
    lines: list[str] = [
        NORTH_STAR,
        scores,
        format_line,
        _draft_does_assignment(record, opened.get("text") or ""),
        "",
        CLAIM_CHECKS,
        "Independent review.",
        "Claim checks against the opened PDFs.",
    ]
    copies_raw = opened.get("copies")
    copies: list[OpenedWordCopy] = copies_raw if isinstance(copies_raw, list) else []
    student_opened = any(
        isinstance(item, dict) and item.get("role") == "student" for item in copies
    )
    if opened.get("opened") and (student_opened or not copies):
        lines.append(f"Opened the saved Word file ({opened['paragraphs']} paragraphs).")
        if opened.get("excerpt"):
            lines.append(str(opened["excerpt"]))
    elif opened.get("unreadable"):
        lines.append("The saved Word file could not be opened.")
    elif not opened.get("opened"):
        lines.append("The finished Word file is not saved yet.")
    for name in claim.get("pdfs") or []:
        lines.append(f"Opened PDF {name}.")
    if claim.get("unreadable"):
        names = ", ".join(str(name) for name in claim["unreadable"])
        lines.append(f"A gathered file could not be read: {names}.")
    if claim.get("ran"):
        if claim.get("matches"):
            lines.append("A gathered sentence appears in the Word file without quotation marks.")
        else:
            lines.append("No unquoted gathered sentence was found in the opened Word file.")
    return with_opened_places("\n".join(lines), opened)


def with_opened_places(findings: str, opened: OpenedWordReport) -> str:
    """Name each opened place. When the draft was copied, say both were opened."""
    copies_raw = opened.get("copies")
    copies: list[OpenedWordCopy] = copies_raw if isinstance(copies_raw, list) else []
    documents = [
        item
        for item in copies
        if isinstance(item, dict) and item.get("role") == "documents" and item.get("place")
    ]
    roles = {item.get("role") for item in copies if isinstance(item, dict)}
    if not documents:
        return findings
    extras: list[str] = []
    for item in documents:
        place = str(item["place"])
        line = f"Opened {place}."
        if line not in findings:
            extras.append(line)
        excerpt = item.get("excerpt") if isinstance(item.get("excerpt"), str) else ""
        if excerpt and excerpt not in findings:
            extras.append(excerpt)
    if "student" in roles and "documents" in roles and BOTH_PLACES not in findings:
        extras.append(BOTH_PLACES)
    if not extras:
        return findings
    lines = findings.splitlines()
    insert_at = len(lines)
    for index, line in enumerate(lines):
        if line.startswith("Opened the saved Word file"):
            insert_at = index + 1
            break
    excerpt = opened.get("excerpt") if isinstance(opened.get("excerpt"), str) else ""
    if excerpt and insert_at < len(lines) and lines[insert_at] == excerpt:
        insert_at += 1
    for offset, extra in enumerate(extras):
        lines.insert(insert_at + offset, extra)
    return "\n".join(lines)


def _findings_refused(
    *, chat_docx: dict[str, Any] | None = None, mac_copy: dict[str, Any] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ok": False,
        "wrote": False,
        "place": "",
        "reason": "mac-not-mounted",
        "refused": "documents",
        "delivery": "chat",
    }
    if chat_docx is not None:
        body["chat_docx"] = chat_docx
    if mac_copy is not None:
        body["mac_copy"] = mac_copy
    return body


_HOUSE_HEADING = re.compile(r"(?i)\bnorth[-\s]star(?:\s+judgement)?\b")


def student_findings_text(findings: str) -> str:
    """Wording for a findings Word file a student would open.

    The section heading is Overall judgement. The model-metadata line and a
    line that is only the structural marker are removed. A quoted model name
    stays. The stored note keeps the marker. A house heading is renamed.
    """

    cleaned = student_review_text(findings if isinstance(findings, str) else "")
    kept: list[str] = []
    for line in cleaned.splitlines():
        renamed = _HOUSE_HEADING.sub("Overall judgement", line)
        renamed = renamed.replace("Overall judgement judgement", "Overall judgement")
        kept.append(renamed)
    return "\n".join(kept)


def _save_findings_docx(path: Path, findings: str) -> None:
    path = Path(path)
    document = Document()
    style_document(document)
    add_heading(document, "Findings", level=1)
    shown = student_findings_text(findings)
    opening = ""
    for line in shown.splitlines():
        flat = " ".join(line.split())
        if len(flat) > WORD_TITLE_LIMIT:
            opening = flat
            break
    document.core_properties.title = document_title(path.stem, opening=opening, fallback=path.stem)
    for line in shown.splitlines():
        if not line.strip():
            continue
        if line.strip() in {NORTH_STAR, CLAIM_CHECKS, "Overall judgement"}:
            add_heading(document, line.strip(), level=2)
            continue
        add_paragraph(document, line.strip(), clean=False)
    save_docx(path, document)


def write_findings_note(
    essay_id: str, findings: str, *, documents: Path | None = None
) -> dict[str, Any]:
    """Write the findings Word file for chat, Mac, and Documents when mounted.

    The sequence copy under output/ is always written, and the Mac handoff
    also places that file in the sequence folder with the final Word. The
    project folder under the mounted root is written when that root is
    visible. The chat names the project folder.
    """

    project = module_code(essay_id)
    place = findings_place(essay_id, documents=documents)
    filename = f"{project}-findings.docx"
    sequence_path = work_dir(essay_id) / "output" / filename
    _save_findings_docx(sequence_path, findings)
    chat = chat_docx(sequence_path)
    mac_copy = copy_deliverable_to_mac(sequence_path)
    root = documents_root(documents)
    if root is None or (root.exists() and not root.is_dir()):
        return _findings_refused(chat_docx=chat, mac_copy=mac_copy)
    folder = root / project
    folder.mkdir(parents=True, exist_ok=True)
    documents_path = folder / filename
    _save_findings_docx(documents_path, findings)
    if mac_copy.get("copied") is not True:
        mac_copy = copy_deliverable_to_mac(sequence_path)
    return {
        "ok": True,
        "wrote": True,
        "place": place,
        "reason": "",
        "chat_docx": chat,
        "mac_copy": mac_copy,
    }


def stage6_scope() -> dict[str, Any]:
    """Stage 6 judges the assignment question. Format, rewrite, and gap-fill stay off."""
    return {
        "judges": "answers-the-question",
        "format": False,
        "freeflow": False,
        "gap_fill": False,
    }


def answers_assignment_question(essay_id: str, text: str) -> bool:
    """True when the opened text answers the assignment question.

    No question on the brief leaves this check quiet. The named shape is not read.
    """
    record = essay_assignment_gate.read_assignment(essay_id)
    question_raw = record.get("question")
    question = question_raw if isinstance(question_raw, str) else ""
    if not question.strip():
        return True
    body_text = text if isinstance(text, str) else ""
    return covers_words(body_text, gate_content_words(question))


_ROW_ORDER = ("argument", "evidence", "critical thinking")
_SKIP_ORDER = ("format", "citations")
_ROW_MATCH = (
    ("critical thinking", re.compile(r"(?i)\bcritical\s+thinking\b")),
    ("evidence", re.compile(r"(?i)\bevidence\b")),
    ("argument", re.compile(r"(?i)\barguments?\b")),
)
_WRITER_OWNED = (
    ("format", re.compile(r"(?i)\b(?:formats?|formatting|presentation|layout)\b")),
    ("citations", re.compile(r"(?i)\b(?:citations?|referenc\w*|harvard)\b")),
)


def _clean_cell(cell: str) -> str:
    text = cell.strip().strip("*").strip()
    return re.sub(r"\s+", " ", text)


def _table_rows(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.count("|") >= 2:
            cells = [_clean_cell(cell) for cell in stripped.strip("|").split("|")]
            current.append(cells)
            continue
        if current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _rule_row(cells: list[str]) -> bool:
    if not cells:
        return False
    return all(not cell or set(cell) <= set("-: ") for cell in cells)


def _header_score(cell: str) -> float:
    """Highest band written in one header cell. A name that is not a band scores nothing."""
    label = cell.strip()
    if not label:
        return -1.0
    parsed = numeric_band(label)
    if parsed:
        return parsed[0]
    best = -1.0
    numbers = BAND_RANGE.search(label)
    if numbers:
        best = float(max(int(numbers.group(1)), int(numbers.group(2))))
    folded = label.casefold()
    for name, score in sorted(BAND_RANK.items(), key=lambda item: len(item[0]), reverse=True):
        if name in folded:
            best = max(best, float(score))
            break
    return best


def _row_name(criterion: str) -> str | None:
    for name, pattern in _ROW_MATCH:
        if pattern.search(criterion):
            return name
    return None


def _writer_owned(criterion: str) -> list[str]:
    return [name for name, pattern in _WRITER_OWNED if pattern.search(criterion)]


def _top_column(header: list[str]) -> tuple[int, str] | None:
    best_score = -1.0
    best_index: int | None = None
    for index in range(1, len(header)):
        score = _header_score(header[index])
        if score < 0:
            continue
        if best_index is None or score >= best_score:
            best_score = score
            best_index = index
    if best_index is None:
        return None
    return best_index, header[best_index]


def read_top_band_rows(scheme: str) -> dict[str, Any]:
    """Top-band cells for argument, evidence, and critical thinking.

    Format and citation rows are skipped. A row the table does not print
    is not invented. A table with no band column is not given a band.
    """
    found: dict[str, dict[str, str]] = {}
    skipped: set[str] = set()
    if not isinstance(scheme, str) or not scheme.strip():
        return {"rows": [], "skipped": []}
    for table in _table_rows(scheme):
        body = [cells for cells in table if not _rule_row(cells)]
        if len(body) < 2:
            continue
        picked = _top_column(body[0])
        if picked is None:
            continue
        index, band = picked
        for cells in body[1:]:
            if not cells or not cells[0]:
                continue
            owned = _writer_owned(cells[0])
            if owned:
                skipped.update(owned)
                continue
            name = _row_name(cells[0])
            if name is None or name in found:
                continue
            descriptor = cells[index] if index < len(cells) else ""
            if _rule_row([descriptor]):
                descriptor = ""
            found[name] = {"row": name, "band": band, "descriptor": descriptor}
    return {
        "rows": [found[name] for name in _ROW_ORDER if name in found],
        "skipped": [name for name in _SKIP_ORDER if name in skipped],
    }


def _descriptor_met(text: str, descriptor: str) -> bool:
    """True when the opened text uses the descriptor's own words."""
    words = gate_content_words(descriptor)
    if not words:
        return False
    return covers_words(text if isinstance(text, str) else "", words)


def mark_top_band_rows(essay_id: str, text: str) -> dict[str, Any]:
    """Mark the top-band table rows. Format and citations stay unmarked.

    A scheme with none of those rows does not invent them, and it does not
    block. This does not rewrite the draft.
    """
    found = read_top_band_rows(mark_scheme_text(essay_id))
    rows: list[dict[str, Any]] = []
    missed: list[str] = []
    for item in found["rows"]:
        met = _descriptor_met(text, item["descriptor"])
        rows.append({**item, "met": met})
        if not met:
            missed.append(item["row"])
    return {
        "marked": bool(rows),
        "top_band": not missed,
        "rows": rows,
        "missed": missed,
        "skipped": list(found["skipped"]),
        "format": False,
        "citations": False,
    }


def with_top_band_marks(findings: str, mark: dict[str, Any] | None) -> str:
    """Append the top-band rows under the findings note. A quiet scheme adds nothing."""
    if not isinstance(mark, dict) or mark.get("marked") is not True:
        return findings
    rows = mark.get("rows")
    if not isinstance(rows, list) or not rows:
        return findings
    lines = [findings.rstrip(), "", "Top band"]
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("row") or "").strip()
        if not name:
            continue
        label = name[:1].upper() + name[1:]
        band = str(row.get("band") or "").strip()
        descriptor = str(row.get("descriptor") or "").strip()
        state = "Met." if row.get("met") is True else "Not met."
        lines.append(f"{label} ({band}): {descriptor}. {state}")
    return "\n".join(lines)


_COVER_ALSO = {
    "word count": ("word count", "counted words"),
    "counted words": ("counted words", "word count"),
    "registration number": (
        "registration number",
        "registration no",
        "student number",
        "student id",
    ),
    "module title": ("module title",),
    "module code": ("module code",),
    "assignment title": ("assignment title",),
    "name": ("name",),
}


def _norm_phrase(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _phrase_in(folded: str, phrase: str) -> bool:
    needle = phrase.casefold().strip()
    if not needle:
        return False
    if " " in needle:
        return needle in folded
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", folded) is not None


def _cover_line_shown(folded: str, line: str) -> bool:
    """True when this parsed cover line, or the same ask in other words, is in the file."""
    wanted = line.strip()
    if not wanted:
        return True
    if wanted.casefold() in folded:
        return True
    label = wanted[:-1].strip() if wanted.endswith(":") else wanted
    phrases = _COVER_ALSO.get(label.casefold(), (label,))
    return any(_phrase_in(folded, phrase) for phrase in phrases)


def _body_for_word_band(text: str) -> str:
    """Opened body for a word-count ask. Cover lines and the reference list stay out."""
    non_empty = [line.strip() for line in text.splitlines() if line.strip()]
    start = 0
    for idx, line in enumerate(non_empty[:10]):
        if COVER_WORD_COUNT_RE.match(line):
            start = idx + 1
            break
    kept: list[str] = []
    for stripped in non_empty[start:]:
        if is_reference_heading(stripped):
            break
        if cover_residue_line(stripped):
            continue
        kept.append(stripped)
    return "\n".join(kept)


def _missed_word_band(
    essay_id: str,
    text: str,
    *,
    body_text: str | None = None,
    body_text_no_citations: str | None = None,
) -> dict[str, Any] | None:
    """The parsed word band when the opened body sits outside it. No band is added."""
    reqs = assignment_requirements(essay_id)
    raw_band = reqs.get("word_band")
    band = dict(raw_band) if isinstance(raw_band, dict) else {}
    low, high = band_edges(band, default_tolerance=0.10)
    if low is None or high is None:
        return None
    saved_pack = load_state(essay_id).get("saved_pack")
    if isinstance(saved_pack, dict) and saved_pack.get("word_count_acknowledged") is True:
        return None
    exclude_cites = exclude_citations_from_requirements(reqs, band)
    if exclude_cites and body_text_no_citations is not None:
        source_body = body_text_no_citations
    elif not exclude_cites and body_text is not None:
        source_body = body_text
    else:
        source_body = _body_for_word_band(text)
    counted = count_words(
        source_body,
        exclude_citations=exclude_cites,
    )
    verdict = evaluate_word_band(
        band,
        counted=counted,
        essay_id=essay_id,
        text=text,
        exclude_citations=exclude_cites,
        default_tolerance=0.10,
    )
    if verdict.passed:
        return None
    return {"min": low, "max": high, "counted": counted}


def _stored_cover_context(essay_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Non-sensitive cover fields from saved_pack or draft.json for Stage 9 cover matching."""
    saved_pack = load_state(essay_id).get("saved_pack")
    cover_pack: dict[str, Any] = {}
    stored_title = ""
    if isinstance(saved_pack, dict):
        for key in ("module_title", "title_page_fields", "programme"):
            if key in saved_pack:
                cover_pack[key] = saved_pack[key]
        real_title = cover_stored_title(saved_pack.get("title"))
        if real_title:
            stored_title = real_title
            cover_pack["title"] = real_title
        else:
            real_assessment = cover_stored_title(saved_pack.get("assessment"))
            if real_assessment:
                stored_title = real_assessment
                cover_pack["assessment"] = real_assessment
    if not stored_title:
        draft_obj = _saved_draft.load_draft_json(essay_id)
        if isinstance(draft_obj, dict):
            real_title = cover_stored_title(draft_obj.get("title"))
            if real_title:
                stored_title = real_title
                cover_pack["title"] = real_title
    return cover_pack, {"title": stored_title, "word_count": {}}


def _has_cover_title_line(text: str, module_id: str) -> bool:
    """True when the opened cover carries a real title line before Word count: N."""
    non_empty = [line.strip() for line in text.splitlines() if line.strip()]
    wc_idx = next(
        (idx for idx, line in enumerate(non_empty[:10]) if COVER_WORD_COUNT_RE.match(line)),
        None,
    )
    if wc_idx is None:
        return False
    mod_cf = module_id.casefold()
    for line in non_empty[:wc_idx]:
        if cover_residue_line(line):
            continue
        if mod_cf and line.casefold() == mod_cf:
            continue
        if len(line.split()) >= 2:
            return True
    return False


def _missed_cover_fields(essay_id: str, text: str) -> list[str]:
    """Cover lines the title-page parse already asks for and the file does not show."""
    record = essay_assignment_gate.read_assignment(essay_id)
    if record.get("active") is not True or record.get("mapped") is False:
        return []
    spec = record.get("title_page")
    if not isinstance(spec, dict):
        return []
    fields = spec.get("fields") if isinstance(spec.get("fields"), list) else []
    labels = spec.get("labels") if isinstance(spec.get("labels"), list) else []
    if (
        not fields
        and not labels
        and spec.get("registration") is not True
        and spec.get("name") != "required"
        and spec.get("programme") is not True
    ):
        return []
    cover_pack, cover_report = _stored_cover_context(essay_id)
    rows = [
        row
        for row in cover_field_rows(essay_id, cover_pack, cover_report, essay=False)
        if row.key != "sequence_id"
    ]
    lines = cover_lines_from_field_rows(essay_id, cover_pack, rows)
    raw_text = text if isinstance(text, str) else ""
    folded = raw_text.casefold()
    mod_id = str(record.get("module_code") or module_code(essay_id) or "")
    missed: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if not isinstance(line, str) or not line.strip():
            continue
        if _cover_line_shown(folded, line):
            continue
        if line.strip().casefold() == "assignment title:" and _has_cover_title_line(
            raw_text, mod_id
        ):
            continue
        label = line.strip()
        if label.endswith(":"):
            label = label[:-1].strip()
        key = label.casefold()
        if not label or key in seen:
            continue
        seen.add(key)
        missed.append(label)
    return missed


def _missed_diary_headings(essay_id: str, text: str) -> list[str]:
    """Diary headings the brief named and the opened file does not show.

    Essay and report parts are not turned into headings here. A count of
    entries with no names does not invent Entry 1.
    """
    record = essay_assignment_gate.read_assignment(essay_id)
    if record.get("writing_type") != "diary" and record.get("lock") != "entries":
        return []
    stored = record.get("named_entries")
    if not isinstance(stored, list):
        return []
    folded = _norm_phrase(text if isinstance(text, str) else "")
    missed: list[str] = []
    for name in stored:
        if not isinstance(name, str) or not name.strip():
            continue
        if _norm_phrase(name) not in folded:
            missed.append(name.strip())
    return missed


def engagement_misses(
    essay_id: str,
    text: str,
    *,
    body_text: str | None = None,
    body_text_no_citations: str | None = None,
) -> dict[str, Any]:
    """Parsed engagement asks the opened Word text does not meet.

    Word band, cover fields, and diary headings come from the parsers the
    brief, the marking table, and the diary already use. An empty result
    means those documents did not record that ask.
    """
    submitted = text if isinstance(text, str) else ""
    missed: dict[str, Any] = {}
    band = _missed_word_band(
        essay_id,
        submitted,
        body_text=body_text,
        body_text_no_citations=body_text_no_citations,
    )
    if band:
        missed["word_band"] = band
    covers = _missed_cover_fields(essay_id, submitted)
    if covers:
        missed["cover_fields"] = covers
    headings = _missed_diary_headings(essay_id, submitted)
    if headings:
        missed["diary_headings"] = headings
    return missed


def _engagement_reason(missed: dict[str, Any]) -> str:
    parts: list[str] = []
    band = missed.get("word_band")
    if isinstance(band, dict):
        parts.append(
            "The opened Word file is outside the word band "
            f"({band.get('counted')} counted, {band.get('min')}–{band.get('max')})."
        )
    covers = missed.get("cover_fields")
    if isinstance(covers, list) and covers:
        parts.append(
            "The opened Word file is missing cover fields the brief asked for: "
            + ", ".join(str(item) for item in covers)
            + "."
        )
    headings = missed.get("diary_headings")
    if isinstance(headings, list) and headings:
        parts.append(
            "The opened Word file is missing headings the brief asked for: "
            + ", ".join(str(item) for item in headings)
            + "."
        )
    if parts:
        return " ".join(parts)
    return "The opened Word file misses an engagement ask."


def opened_word_gate(
    essay_id: str,
    text: str,
    *,
    body_text: str | None = None,
    body_text_no_citations: str | None = None,
) -> dict[str, Any] | None:
    """Refuse a pass when the opened Word text misses the requirement list.

    This is the same assignment_gate check the writer save uses, plus the
    engagement asks already parsed for a word band, cover fields, and diary
    headings. Daily use returns None. The assignment requirements check is not a substitute
    for the opened file. Grok Bot and Grok Build call this same function.
    """
    report = assignment_gate(essay_id, text, seat="eqr")
    if report.get("ok") is not True:
        return refuse(
            "assignment-gate",
            str(report.get("reason") or ""),
            next=str(
                report.get("next")
                or "Fix the assignment details noted above, then run the independent review again."
            ),
            assignment=report,
        )
    missed = engagement_misses(
        essay_id,
        text if isinstance(text, str) else "",
        body_text=body_text,
        body_text_no_citations=body_text_no_citations,
    )
    if not missed:
        return None
    return refuse(
        "engagement",
        _engagement_reason(missed),
        next="Address each feedback point in the draft, then run the independent review again.",
        engagement=missed,
    )


def _validate_review_request(
    essay_id: str,
    stage: str,
    verdict: str,
    seat: str,
) -> str | dict[str, object]:
    if seat != "reviewer":
        return refuse(
            "seat",
            PERSON_BLOCK,
            next="Wait for the independent review to record its verdict.",
            wrote=False,
            writer_clears_left=writer_clears_left(),
        )
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then run the independent review again.",
        )
    if stage not in STAGES:
        return refuse(
            "review",
            "The independent review stage is 6 (first Word) or 9 (final Word).",
            next="Send stage 6 or stage 9.",
        )
    parsed_verdict = parse_verdict(verdict)
    if isinstance(parsed_verdict, ContractRefusal):
        return refuse(
            "review",
            parsed_verdict.reason,
            next="Send a valid review verdict, then try again.",
        )
    return parsed_verdict.verdict


def _open_review_subject(
    essay_id: str,
    stage: str,
    verdict: str,
) -> tuple[OpenedWordReport, str | None, dict[str, Any]] | dict[str, object]:
    saved_look = None
    skip_stale_clone_word = False
    if stage == "6":
        state = load_state(essay_id)
        word_map = state.get("word")
        has_own_word = isinstance(word_map, dict) and any(
            isinstance(v, dict) and not v.get("inherited") for v in word_map.values()
        )
        if state.get("branched_from") and not has_own_word:
            candidate_look = _saved_draft.saved_first_draft_text(essay_id)
            if isinstance(candidate_look, str) and candidate_look.strip():
                saved_look = candidate_look
                skip_stale_clone_word = True
    if skip_stale_clone_word:
        opened: OpenedWordReport = {
            "exists": False,
            "opened": False,
            "unreadable": False,
            "text": "",
            "paragraphs": 0,
            "sha256": None,
            "excerpt": "",
            "places": [],
            "copies": [],
            "has_citation_fields": False,
        }
    else:
        opened = open_finished_word(essay_id)
    if opened.get("unreadable"):
        return refuse(
            "review",
            "The saved Word file could not be opened. Nothing was recorded.",
            next="Ask me to open the saved Word file again.",
        )
    if opened.get("exists") and not opened.get("opened"):
        return refuse(
            "review",
            "The finished Word file is saved and was not opened. Nothing was recorded.",
            next="Ask me to open the finished Word file.",
        )
    if stage == "6" and not opened.get("opened") and saved_look is None:
        saved_look = _saved_draft.saved_first_draft_text(essay_id)
    claim_text = opened.get("text") or ""
    if isinstance(saved_look, str) and not opened.get("opened"):
        claim_text = saved_look
    claim = claim_check_opened(essay_id, claim_text)
    if verdict == "PASS" and claim.get("unreadable"):
        names = ", ".join(str(name) for name in claim["unreadable"])
        return refuse(
            "review",
            f"A gathered file could not be read: {names}. Nothing was recorded.",
            next="Upload a readable copy of that source file, then try the independent review again.",
            unreadable=list(claim["unreadable"]),
        )
    if verdict == "PASS" and claim.get("matches"):
        where = "saved Word file" if opened.get("opened") else "saved draft"
        return refuse(
            "review",
            f"A gathered sentence appears in the {where} without quotation marks. Nothing was recorded.",
            next=(
                "Put copied source wording in quotation marks or paraphrase it, "
                "then run the independent review again."
            ),
            matches=claim["matches"],
        )
    return opened, saved_look, claim


def _check_stage9_word_gate(
    essay_id: str,
    opened: OpenedWordReport,
    judged_word: str,
) -> dict[str, object] | None:
    if opened.get("opened") is not True:
        return refuse(
            "review",
            "References and citations checks the opened Word file. Nothing was recorded.",
            next="Save the Word file with citations first, then run the independent review again.",
        )
    raw_body = opened.get("word_band_text")
    raw_no_cites = opened.get("word_band_text_no_citations")
    return opened_word_gate(
        essay_id,
        judged_word,
        body_text=raw_body if isinstance(raw_body, str) else None,
        body_text_no_citations=raw_no_cites if isinstance(raw_no_cites, str) else None,
    )


def _check_stage6_question_gate(
    essay_id: str,
    opened: OpenedWordReport,
    judged_word: str,
    saved_look: str | None,
) -> dict[str, object] | None:
    if opened.get("opened"):
        judged = judged_word
    elif (
        isinstance(saved_look, str) and _saved_draft.intact_saved_first_draft(essay_id) is not None
    ):
        judged = saved_look
    else:
        return refuse(
            "review",
            "The saved draft is not intact. Ask me to show this step again.",
            next="Save an intact draft first, then ask me to show this review step again.",
        )
    if not answers_assignment_question(essay_id, judged):
        return refuse(
            "review",
            "Only a draft that answers the assignment question can pass this check. Nothing was recorded.",
            next="Revise the draft so it directly answers the assignment question, then run the independent review again.",
        )
    return None


def _check_stage9_top_band_and_citations(
    opened: OpenedWordReport,
    opened_text: str,
    top_band: dict[str, Any],
) -> dict[str, object] | None:
    if top_band.get("marked") and top_band.get("top_band") is not True:
        missed = ", ".join(str(item) for item in top_band.get("missed") or [])
        return refuse(
            "review",
            f"The review marks the top band for {missed}. Nothing was recorded.",
            next=(
                "Address the missed top-band criteria in the draft, "
                "then run the independent review again."
            ),
            top_band=top_band,
        )
    if not has_markers(opened_text) and not opened.get("has_citation_fields"):
        return refuse(
            "review",
            "The opened Word file has no citations. Nothing was recorded.",
            top_band=top_band,
            next="Add the citations, then ask for this check again.",
        )
    return None


def _build_review_envelope(
    *,
    essay_id: str,
    stage: str,
    verdict: str,
    step: str | None,
    constitution: str | None,
    opened: OpenedWordReport,
    saved_look: str | None,
    claim: dict[str, Any],
    top_band: dict[str, Any] | None,
) -> tuple[str, str, dict[str, Any], dict[str, Any], dict[str, object]]:
    findings_opened: OpenedWordReport = opened
    if isinstance(saved_look, str) and not opened.get("opened"):
        findings_opened = opened.copy()
        findings_opened["text"] = saved_look
    findings = build_findings(essay_id, findings_opened, claim)
    if top_band is not None:
        findings = with_top_band_marks(findings, top_band)
    record_sha256 = (
        essay_record_fingerprint(work_dir(essay_id)) if stage == "9" and verdict == "PASS" else ""
    )
    payload: dict[str, Any] = {
        "essay_id": essay_id,
        "stage": stage,
        "verdict": verdict,
        "seat": "reviewer",
    }
    fingerprint: dict[str, Any] = {
        "stage": stage,
        "verdict": verdict,
        "seat": "reviewer",
        "word": opened.get("sha256") or "absent",
        "copies": list(opened.get("copies_sha256") or []),
        "places": list(opened.get("places") or []),
    }
    if stage == "6":
        sources_file = sources_path(essay_id)
        fingerprint["saved_draft"] = (
            hashlib.sha256(saved_look.encode("utf-8")).hexdigest()
            if isinstance(saved_look, str)
            else "absent"
        )
        fingerprint["sources"] = file_sha256(sources_file) if sources_file.is_file() else "absent"
    if record_sha256:
        fingerprint["record"] = record_sha256
    if constitution is not None:
        payload["constitution"] = constitution
        fingerprint["constitution"] = constitution
    body: dict[str, object] = {
        "ok": True,
        "essay_id": essay_id,
        "stage": stage,
        "verdict": verdict,
        "seat": "reviewer",
        "step": step,
        "wrote": False,
        "stored": False,
        "word_opened": bool(opened.get("opened")),
        "findings": findings,
    }
    if top_band is not None:
        body["top_band"] = top_band
    return findings, record_sha256, payload, fingerprint, body


def _review_preview_reply(
    essay_id: str,
    stage: str,
    verdict: str,
    opened: OpenedWordReport,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    body: dict[str, object],
) -> dict[str, object]:
    body["digest"] = save_draft(essay_id, TOOL, payload, fingerprint)
    body["status"] = begin_mid_build(essay_id, "work")
    body["mid_started"] = True
    if opened.get("opened"):
        body["next"] = say(
            f"The review opened the saved Word file. Say yes to record {verdict} for stage {stage}."
        )
    else:
        body["next"] = say(
            "Independent review only. The finished Word file is not saved yet. "
            f"Say yes to record {verdict} for stage {stage}."
        )
    return body


def _write_stage6_first_draft_word(
    essay_id: str,
    findings: str,
    body: dict[str, object],
) -> tuple[str, dict[str, object], str] | dict[str, object]:

    saved_draft = _saved_draft.intact_saved_first_draft(essay_id)
    if not isinstance(saved_draft, str) or not saved_draft.strip():
        return refuse(
            "review",
            "The saved draft is not intact. Ask me to show this step again.",
            next="Save an intact first draft first, then ask me to show this review step again.",
        )
    written = _word_mod.write_first_draft_word(essay_id)
    if written.get("wrote") is not True:
        reason = written.get("reason")
        if reason == "already-saved":
            reason = "The first-draft Word file is already saved. Ask me to show the review again."
        elif not isinstance(reason, str) or not reason or reason == "not-intact":
            reason = "The saved draft is not intact. Ask me to show this step again."
        return refuse(
            "review",
            reason,
            next="Check the saved draft and first-draft Word file, then ask me to show the review again.",
            first_draft_word=written,
        )
    updated = findings.replace(_WORD_NOT_SAVED, FIRST_DRAFT_WORD_LINE, 1)
    if updated != findings:
        findings = updated
        body["findings"] = findings
    return saved_draft, written, findings


def _store_review_record(
    *,
    essay_id: str,
    stage: str,
    verdict: str,
    opened: OpenedWordReport,
    findings: str,
    findings_file: dict[str, Any],
    draft_text: str | None,
    record_sha256: str,
    top_band: dict[str, Any] | None,
) -> None:
    with state_lock(essay_id):
        state = load_state(essay_id)
        eqr = state.get("eqr")
        if not isinstance(eqr, dict):
            eqr = {}
        stage_record: EqrStageRecord = {
            "verdict": verdict,
            "seat": "reviewer",
            "stage": stage,
            "at": now(),
            "word_opened": bool(opened.get("opened")),
            "submit_sha256": (opened.get("sha256") or "") if opened.get("opened") else "",
            "findings": findings,
            "findings_place": findings_file.get("place") or "",
            "opened_places": list(opened.get("places") or []),
        }
        if isinstance(draft_text, str):
            stage_record["draft_text"] = draft_text
        if record_sha256:
            stage_record["record_sha256"] = record_sha256
        if top_band is not None:
            stage_record["top_band"] = top_band
        eqr[stage] = stage_record
        state["eqr"] = eqr
        save_state(essay_id, state)


def findings_delivery_next(
    filename: str,
    *,
    unmounted: bool,
    next_line: str | None = None,
) -> str:
    """Name the findings Word file in chat after a review save."""
    if unmounted:
        lead = (
            f"The review opened the saved Word file. "
            f"{filename} is attached in this chat. "
            "The Mac folder is not on this computer, so the findings stay on this sequence."
        )
    else:
        lead = f"The review opened the saved Word file. {filename} is attached in this chat."
    if isinstance(next_line, str) and next_line.strip():
        return f"{lead} {next_line.strip()}"
    return lead


def _finalize_review_save_body(
    essay_id: str,
    opened: OpenedWordReport,
    findings_file: dict[str, Any],
    first_draft_word: dict[str, object] | None,
    ready: dict[str, Any],
    body: dict[str, object],
) -> dict[str, object]:

    body["wrote"] = True
    body["stored"] = True
    chat_docx = findings_file.get("chat_docx")
    if isinstance(chat_docx, dict):
        body["delivery"] = {"findings": chat_docx}
        compact_findings = dict(findings_file)
        compact_findings["chat_docx"] = chat_word_metadata(chat_docx)
        body["findings_file"] = compact_findings
    else:
        body["findings_file"] = findings_file
    body["digest"] = ready["digest"]
    body["status"] = complete_job(essay_id)
    filename = f"{module_code(essay_id)}-findings.docx"
    if opened.get("opened") and isinstance(chat_docx, dict):
        unmounted = findings_file.get("reason") == "mac-not-mounted"
        tail = None
        if not unmounted:
            places = [place for place in (opened.get("places") or []) if isinstance(place, str)]
            if len(places) >= 2:
                tail = f"Opened from both places at {places[-1]}."
        body["next"] = say(findings_delivery_next(filename, unmounted=unmounted, next_line=tail))
    elif opened.get("opened") and findings_file.get("reason") == "mac-not-mounted":
        body["next"] = say(FINDINGS_UNMOUNTED)
    elif opened.get("opened"):
        places = [place for place in (opened.get("places") or []) if isinstance(place, str)]
        if len(places) >= 2:
            body["next"] = say(
                f"The review opened the saved Word file and {places[-1]}. Opened from both places."
            )
        else:
            body["next"] = say("The review opened the saved Word file.")
    elif isinstance(first_draft_word, dict):
        body["first_draft_word"] = {
            "wrote": True,
            "path": first_draft_word.get("path") or "",
            "counted_words": first_draft_word.get("counted_words"),
        }
        body["next"] = say(FIRST_DRAFT_WORD_LINE)
    return body


def _sync_review_verdict_to_sequence_db(
    *,
    essay_id: str,
    stage: str,
    verdict: str,
    opened: Mapping[str, Any],
    top_band: Mapping[str, Any] | None,
) -> None:
    """Persist a typed ReviewVerdict (sealed to ManuscriptIR ir_sha256) into sequence.db."""
    if not isinstance(essay_id, str) or sequence_number(essay_id) is None:
        return
    try:
        folder = work_dir(essay_id)
    except ValueError:
        return
    if not folder.is_dir() or repo_save_refused(folder):
        return
    try:
        store = SequenceStore(essay_id)
        manuscript = store.load_latest_manuscript() if store.exists() else None
        if manuscript is None:
            state = load_state(essay_id)
            saved_pack = state.get("saved_pack")
            if isinstance(saved_pack, Mapping) and isinstance(saved_pack.get("sections"), list):
                manuscript = pack_to_manuscript(essay_id, saved_pack)
                manuscript = store.save_manuscript(
                    manuscript,
                    actor="system",
                    summary=f"Captured saved_pack before Stage {stage} review verdict",
                )
            else:
                opened_text = opened.get("text")
                if isinstance(opened_text, str) and opened_text.strip():
                    sec = parse_section_markdown("sec-1", "Draft", opened_text)
                    manuscript = ManuscriptIR(
                        sequence_id=essay_id,
                        revision=1,
                        contract_sha256="",
                        evidence_sha256="",
                        title=essay_id,
                        sections=(sec,),
                    )
                    manuscript = store.save_manuscript(
                        manuscript,
                        actor="system",
                        summary=f"Captured opened draft before Stage {stage} review verdict",
                    )
        if manuscript is None:
            return

        try:
            stylo_profile = load_stylometric_profile()
        except (ValueError, OSError, RepoSaveRefused):
            stylo_profile = standard_profile()
        craft_findings = tuple(audit_stylometry(manuscript, stylo_profile))

        rubric_rows: list[RubricRow] = []
        if isinstance(top_band, Mapping):
            raw_rows = top_band.get("rows")
            if isinstance(raw_rows, list):
                for item in raw_rows:
                    if not isinstance(item, Mapping):
                        continue
                    crit = str(item.get("criterion") or item.get("name") or "").strip()
                    if not crit:
                        continue
                    raw_weight = item.get("weight_percent", item.get("weight", 0.0))
                    weight = (
                        float(raw_weight)
                        if isinstance(raw_weight, (int, float))
                        and not isinstance(raw_weight, bool)
                        and 0.0 <= float(raw_weight) <= 100.0
                        else 0.0
                    )
                    desc = str(item.get("top_band") or item.get("description") or "").strip()
                    rubric_rows.append(
                        RubricRow(
                            criterion=crit,
                            weight_percent=weight,
                            top_band_description=desc,
                        )
                    )

        typed_verdict = ReviewVerdict(
            ir_sha256=manuscript.ir_sha256,
            passed=(verdict == "PASS"),
            rubric_rows=tuple(rubric_rows),
            craft_findings=craft_findings,
            revision_tickets=(),
            reviewer_seat="reviewer",
            created_at=now(),
        )
        store.save_review_verdict(
            typed_verdict,
            actor="reviewer",
            summary=f"Stage {stage} independent review verdict: {verdict}",
        )
    except (ValueError, TypeError, OSError, RepoSaveRefused, RuntimeError):
        return


def _commit_review_save(
    *,
    essay_id: str,
    stage: str,
    verdict: str,
    opened: OpenedWordReport,
    findings: str,
    record_sha256: str,
    top_band: dict[str, Any] | None,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    body: dict[str, object],
) -> dict[str, object]:
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    draft_text: str | None = None
    first_draft_word: dict[str, object] | None = None
    if verdict == "PASS" and stage == "6" and not opened.get("opened"):
        stage6_written = _write_stage6_first_draft_word(essay_id, findings, body)
        if isinstance(stage6_written, dict):
            return stage6_written
        draft_text, first_draft_word, findings = stage6_written
    findings_file: dict[str, Any] = {"wrote": False, "place": "", "reason": ""}
    if opened.get("opened"):
        findings_file = write_findings_note(essay_id, findings)
    _store_review_record(
        essay_id=essay_id,
        stage=stage,
        verdict=verdict,
        opened=opened,
        findings=findings,
        findings_file=findings_file,
        draft_text=draft_text,
        record_sha256=record_sha256,
        top_band=top_band,
    )
    _sync_review_verdict_to_sequence_db(
        essay_id=essay_id,
        stage=stage,
        verdict=verdict,
        opened=opened,
        top_band=top_band,
    )
    consume_draft(essay_id, TOOL, payload)
    return _finalize_review_save_body(
        essay_id, opened, findings_file, first_draft_word, ready, body
    )


@guard_damaged_records
def essay_review(
    essay_id: str,
    stage: str,
    verdict: str,
    step: str | None = None,
    seat: str = "reviewer",
    constitution: str | None = None,
) -> dict[str, object]:
    """Draft an independent review verdict. Confirm stores it. The writer seat is refused."""
    validated = _validate_review_request(essay_id, stage, verdict, seat)
    if isinstance(validated, dict):
        return validated
    verdict = validated
    phase = phase_refusal(step)
    if phase:
        return phase
    subject = _open_review_subject(essay_id, stage, verdict)
    if isinstance(subject, dict):
        return subject
    opened, saved_look, claim = subject
    judged_word = (
        opened.get("text") if opened.get("opened") and isinstance(opened.get("text"), str) else ""
    )
    if verdict == "PASS" and stage == "9":
        blocked = _check_stage9_word_gate(essay_id, opened, judged_word)
        if blocked:
            return blocked
    if verdict == "PASS" and stage == "6":
        blocked = _check_stage6_question_gate(essay_id, opened, judged_word, saved_look)
        if blocked:
            return blocked
    top_band = None
    if verdict == "PASS" and stage == "9":
        top_band = mark_top_band_rows(essay_id, judged_word)
        blocked = _check_stage9_top_band_and_citations(opened, judged_word, top_band)
        if blocked:
            return blocked
    if verdict == "PASS" and opened.get("opened") is True:
        reviewed = clear_review_references(
            essay_id,
            finished_word_path(essay_id),
            seat="reviewer",
        )
        if reviewed.get("cleared") is not True:
            return reviewed
    findings, record_sha256, payload, fingerprint, body = _build_review_envelope(
        essay_id=essay_id,
        stage=stage,
        verdict=verdict,
        step=step,
        constitution=constitution,
        opened=opened,
        saved_look=saved_look,
        claim=claim,
        top_band=top_band,
    )
    if step == PREVIEW:
        return _review_preview_reply(essay_id, stage, verdict, opened, payload, fingerprint, body)
    return _commit_review_save(
        essay_id=essay_id,
        stage=stage,
        verdict=verdict,
        opened=opened,
        findings=findings,
        record_sha256=record_sha256,
        top_band=top_band,
        payload=payload,
        fingerprint=fingerprint,
        body=body,
    )


def place_findings_note(essay_id: str, *, documents: Path | None = None) -> dict[str, object]:
    """Write the stored full findings note into Documents/<project>/.

    This does not record a new verdict. A one-line pass is not a findings file.
    """
    record = eqr_record(essay_id, "9")
    findings = record.get("findings") if isinstance(record, dict) else ""
    if not isinstance(findings, str) or not findings_note_clears(findings, essay_id):
        return {
            "ok": False,
            "wrote": False,
            "place": "",
            "reason": "no-findings-note",
            "refused": "findings",
        }
    opened = open_finished_word(essay_id, documents=documents)
    text = with_opened_places(findings, opened)
    written = write_findings_note(essay_id, text, documents=documents)
    if written.get("wrote") and isinstance(record, dict) and text != findings:
        with state_lock(essay_id):
            state = load_state(essay_id)
            eqr = state.get("eqr")
            if isinstance(eqr, dict) and isinstance(eqr.get("9"), dict):
                eqr["9"]["findings"] = text
                eqr["9"]["findings_place"] = written.get("place") or ""
                eqr["9"]["opened_places"] = list(opened.get("places") or [])
                state["eqr"] = eqr
                save_state(essay_id, state)
    return written
