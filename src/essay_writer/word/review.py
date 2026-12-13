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
import json
import re
from pathlib import Path
from typing import Any, TypedDict, cast

from docx import Document
from docx.oxml.ns import qn

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import (
    BAND_RANGE,
    BAND_RANK,
    assignment_gate,
    assignment_requirements,
    covers_words,
    gate_content_words,
    mark_scheme_text,
    numeric_band,
)
from essay_writer.brief.cover_spec import (
    cover_field_rows,
    cover_lines_from_field_rows,
    cover_residue_line,
    cover_stored_title,
)
from essay_writer.citations.cite_open import read_gathered_text
from essay_writer.citations.textutil import count_words
from essay_writer.citations.writer_markers import has_markers
from essay_writer.diagnostics.build_status import begin_mid_build, complete_job
from essay_writer.install.first_run import copy_deliverable_to_mac
from essay_writer.model_contract import (
    CLAIM_CHECKS,
    NORTH_STAR,
    ContractRefusal,
    findings_shape_clears,
    parse_draft_tie,
    parse_findings,
    parse_verdict,
)
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.student_voice import say
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    WORD_TITLE_LIMIT,
    add_heading,
    document_title,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
    save_docx,
    style_document,
)
from essay_writer.word.docx_primitives import (
    paragraph as add_paragraph,
)
from essay_writer.word.draft_record import evaluate_word_band
from essay_writer.word.reference_gates import clear_review_references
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
from essay_writer.workspace.fingerprint import digest, file_sha256
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import module_code, sequence_write_error, work_dir
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state, state_lock
from essay_writer.workspace.user_place import (
    FINDINGS_UNMOUNTED,
    documents_root,
    findings_place,
    finished_word_copies,
)

TOOL = "essay_review"
STAGES = frozenset({"6", "9"})
FIRST_DRAFT_WORD_LINE = "The first-draft Word file is saved from the draft that was reviewed."
_WORD_NOT_SAVED = "The finished Word file is not saved yet."

HIGHEST_BAND = prompt_text("reviewer/review.md", "highest_band")

# Stage prompt for the independent review. No house labels.
REVIEW_PROMPT = prompt_text("reviewer/review.md", "review_prompt")
BOTH_PLACES = prompt_text("reviewer/review.md", "both_places")

# Operator briefing. The stage prompt is REVIEW_PROMPT. This tail is not that prompt.
REVIEW_INSTRUCTIONS = (
    REVIEW_PROMPT
    + "\nEssay Bot may relay your verdict to the user. Grok Build does not own this chat."
)


class CopyShaEntry(TypedDict):
    """Role and SHA-256 digest for one opened Word copy."""

    role: str
    sha256: str | None


class _OpenedDocxReadRequired(TypedDict):
    exists: bool
    opened: bool
    text: str
    paragraphs: int
    sha256: str | None
    excerpt: str
    unreadable: bool
    has_citation_fields: bool


class OpenedDocxRead(_OpenedDocxReadRequired, total=False):
    """Result of opening one Word file (with optional citation check)."""

    citations: bool
    word_band_text: str
    word_band_text_no_citations: str


class OpenedWordCopy(TypedDict, total=False):
    """One opened copy (student or Documents) of the finished Word file."""

    role: str
    place: str
    text: str
    paragraphs: int
    sha256: str | None
    excerpt: str
    has_citation_fields: bool
    word_band_text: str
    word_band_text_no_citations: str


class _OpenedWordReportRequired(TypedDict):
    exists: bool
    opened: bool
    text: str
    paragraphs: int
    sha256: str | None
    excerpt: str
    places: list[str]
    copies: list[OpenedWordCopy]
    has_citation_fields: bool


class OpenedWordReport(_OpenedWordReportRequired, total=False):
    """Combined result of opening the student and Documents Word copies."""

    unreadable: bool
    copies_sha256: list[CopyShaEntry]
    word_band_text: str
    word_band_text_no_citations: str


class SubmitUnlockReport(TypedDict):
    """Whether a stored stage 9 pass unlocks the current submit Word file."""

    unlocked: bool
    reason: str
    eqr: str
    remarked: bool
    freeflow: bool
    gap_fill: bool


class EqrStageRecord(TypedDict, total=False):
    """Stored independent-review record for one review stage (6 or 9)."""

    verdict: str
    seat: str
    stage: str
    at: str
    word_opened: bool
    submit_sha256: str
    findings: str
    findings_place: str
    opened_places: list[str]
    draft_text: str
    record_sha256: str
    top_band: dict[str, object]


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


def finished_word_path(essay_id: str) -> Path:
    """The Word file the student receives for this sequence, when it has been saved."""
    return work_dir(essay_id) / "output" / f"{essay_id}.docx"


def _has_citation_fields(document: Any) -> bool:
    """True when any paragraph carries a Word CITATION field."""
    for paragraph in document.paragraphs:
        in_field = False
        instr: list[str] = []
        for run in paragraph._p.findall(qn("w:r")):
            fc = run.find(qn("w:fldChar"))
            if fc is not None:
                kind = fc.get(qn("w:fldCharType"))
                if kind == "begin":
                    in_field = True
                    instr = []
                elif kind in {"separate", "end"}:
                    if in_field and "CITATION" in "".join(instr):
                        return True
                    in_field = False
            elif in_field:
                el = run.find(qn("w:instrText"))
                if el is not None and el.text:
                    instr.append(el.text)
    return False


def _paragraph_visible_text(p_el: Any, *, exclude_citation_fields: bool = False) -> str:
    """Visible paragraph text omitting deleted runs, field codes, and nested text-box paragraphs."""
    w_t = qn("w:t")
    w_p = qn("w:p")
    w_tab = qn("w:tab")
    w_br = qn("w:br")
    w_cr = qn("w:cr")
    w_fld_char = qn("w:fldChar")
    w_fld_simple = qn("w:fldSimple")
    w_instr = qn("w:instrText")
    skip_tags = frozenset({qn("w:del"), qn("w:delText"), w_instr})
    chunks: list[str] = []

    if not exclude_citation_fields:

        def _walk(node: Any) -> None:
            tag = getattr(node, "tag", None)
            if tag in skip_tags or (tag == w_p and node is not p_el):
                return
            if tag == w_t:
                if node.text:
                    chunks.append(node.text)
                return
            if tag in (w_tab, w_br, w_cr):
                chunks.append("\t" if tag == w_tab else "\n")
                return
            for child in node:
                _walk(child)

        _walk(p_el)
        return "".join(chunks).strip()

    depth = 0
    in_result = False
    instr_parts: list[str] = []
    result_parts: list[str] = []

    def _walk_no_cite(node: Any) -> None:
        nonlocal depth, in_result
        tag = getattr(node, "tag", None)
        if tag in {qn("w:del"), qn("w:delText")} or (tag == w_p and node is not p_el):
            return
        if tag == w_fld_simple:
            instr = str(node.get(qn("w:instr")) or "")
            if "CITATION" in instr.upper():
                if depth == 0:
                    chunks.append(" ")
                return
            for child in node:
                _walk_no_cite(child)
            return
        if tag == w_fld_char:
            kind = node.get(qn("w:fldCharType"))
            if kind == "begin":
                if depth == 0:
                    instr_parts.clear()
                    result_parts.clear()
                    in_result = False
                depth += 1
            elif kind == "separate" and depth == 1:
                in_result = True
            elif kind == "end" and depth > 0:
                depth -= 1
                if depth == 0:
                    if "CITATION" in "".join(instr_parts).upper():
                        chunks.append(" ")
                    else:
                        chunks.extend(result_parts)
                    instr_parts.clear()
                    result_parts.clear()
                    in_result = False
            return
        if tag == w_instr:
            if depth == 1 and not in_result and node.text:
                instr_parts.append(node.text)
            return
        if tag == w_t:
            if node.text:
                if depth > 0:
                    if in_result:
                        result_parts.append(node.text)
                else:
                    chunks.append(node.text)
            return
        if tag in (w_tab, w_br, w_cr):
            piece = "\t" if tag == w_tab else "\n"
            if depth > 0:
                if in_result:
                    result_parts.append(piece)
            else:
                chunks.append(piece)
            return
        for child in node:
            _walk_no_cite(child)

    _walk_no_cite(p_el)
    if depth > 0 and result_parts and "CITATION" not in "".join(instr_parts).upper():
        chunks.extend(result_parts)
    return "".join(chunks).strip()


def _is_page_break_paragraph(p_el: Any) -> bool:
    """True when a paragraph is an empty cover page break (w:br w:type='page')."""
    if _paragraph_visible_text(p_el):
        return False
    w_br = qn("w:br")
    w_type = qn("w:type")
    return any(br.get(w_type) == "page" for br in p_el.iter(w_br))


def _docx_word_band_texts(document: Any) -> tuple[str, str]:
    """Body-prose text for word-band checks (with and without Word CITATION fields).

    Cover lines (before the cover page break or up through Word count: N),
    Heading-styled paragraphs, tables, and the References section stay out so
    Stage 9 matches render_word and pre-Word gates.
    """
    style_names = docx_style_names(document)
    paras = list(document.paragraphs)
    start = 0
    non_empty_seen = 0
    for idx, para in enumerate(paras):
        if _is_page_break_paragraph(para._p):
            start = idx + 1
            break
        visible = _paragraph_visible_text(para._p)
        if not visible:
            continue
        style_name = paragraph_style_name(para, style_names)
        if style_name.startswith("Heading") or visible.casefold() == "references":
            break
        non_empty_seen += 1
        if non_empty_seen >= 25:
            break
    if start == 0:
        non_empty_idx = 0
        for idx, para in enumerate(paras):
            visible = _paragraph_visible_text(para._p)
            if not visible:
                continue
            if _COVER_WORD_COUNT.match(visible):
                start = idx + 1
                break
            non_empty_idx += 1
            if non_empty_idx >= 10:
                break

    with_cites: list[str] = []
    without_cites: list[str] = []
    for para in paras[start:]:
        visible = _paragraph_visible_text(para._p)
        if not visible:
            continue
        if visible.casefold() == "references":
            break
        style_name = paragraph_style_name(para, style_names)
        if style_name.startswith("Heading"):
            continue
        if cover_residue_line(visible):
            continue
        with_cites.append(visible)
        no_cite = _paragraph_visible_text(para._p, exclude_citation_fields=True)
        if no_cite:
            without_cites.append(no_cite)
    return "\n".join(with_cites), "\n".join(without_cites)


def _read_docx(path: Path) -> OpenedDocxRead:
    """Open one Word file. A missing file is not invented."""
    if not path.is_file():
        return {
            "exists": False,
            "opened": False,
            "text": "",
            "paragraphs": 0,
            "sha256": None,
            "excerpt": "",
            "unreadable": False,
            "has_citation_fields": False,
        }
    try:
        document = open_docx_safe(path)
        body = document.element.body
        texts: list[str] = []
        total_chars = 0
        w_p = qn("w:p")
        for p_el in body.iter(w_p):
            visible = _paragraph_visible_text(p_el)
            if not visible:
                continue
            remaining = MAX_DOCX_TEXT_CHARS - total_chars
            if remaining <= 0:
                break
            piece = visible[:remaining]
            texts.append(piece)
            total_chars += len(piece)
        has_fields = _has_citation_fields(document)
        word_band_text, word_band_text_no_citations = _docx_word_band_texts(document)
    except DOCX_OPEN_ERRORS:
        return {
            "exists": True,
            "opened": False,
            "text": "",
            "paragraphs": 0,
            "sha256": None,
            "excerpt": "",
            "unreadable": True,
            "has_citation_fields": False,
        }
    return {
        "exists": True,
        "opened": True,
        "text": "\n".join(texts),
        "paragraphs": len(texts),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "excerpt": texts[0][:240] if texts else "",
        "unreadable": False,
        "has_citation_fields": has_fields,
        "word_band_text": word_band_text,
        "word_band_text_no_citations": word_band_text_no_citations,
    }


def open_finished_word(essay_id: str, *, documents: Path | None = None) -> OpenedWordReport:
    """Open the Word file the student receives, and the Documents copy when it exists."""
    absent: OpenedWordReport = {
        "exists": False,
        "opened": False,
        "text": "",
        "paragraphs": 0,
        "sha256": None,
        "excerpt": "",
        "places": [],
        "copies": [],
        "has_citation_fields": False,
    }
    copies = finished_word_copies(essay_id, documents=documents)
    if not copies:
        return absent
    opened_copies: list[OpenedWordCopy] = []
    for copy in copies:
        copy_path = copy["path"]
        role = copy["role"]
        place = copy["place"]
        if (
            not isinstance(copy_path, Path)
            or not isinstance(role, str)
            or not isinstance(place, str)
        ):
            continue
        read = _read_docx(copy_path)
        if read.get("unreadable"):
            return {
                "exists": True,
                "opened": False,
                "text": "",
                "paragraphs": 0,
                "sha256": None,
                "excerpt": "",
                "unreadable": True,
                "places": [],
                "copies": [],
                "has_citation_fields": False,
            }
        if not read.get("opened"):
            continue
        entry: OpenedWordCopy = {
            "role": role,
            "place": place,
            "text": read["text"],
            "paragraphs": read["paragraphs"],
            "sha256": read["sha256"],
            "excerpt": read["excerpt"],
            "has_citation_fields": bool(read.get("has_citation_fields")),
        }
        if isinstance(read.get("word_band_text"), str):
            entry["word_band_text"] = read["word_band_text"]
        if isinstance(read.get("word_band_text_no_citations"), str):
            entry["word_band_text_no_citations"] = read["word_band_text_no_citations"]
        opened_copies.append(entry)
    if not opened_copies:
        return absent
    primary = next((item for item in opened_copies if item["role"] == "student"), opened_copies[0])
    report: OpenedWordReport = {
        "exists": True,
        "opened": True,
        "text": primary["text"],
        "paragraphs": primary["paragraphs"],
        "sha256": primary["sha256"],
        "excerpt": primary["excerpt"],
        "unreadable": False,
        "places": [item["place"] for item in opened_copies],
        "copies": opened_copies,
        "copies_sha256": [
            {"role": item["role"], "sha256": item["sha256"]} for item in opened_copies
        ],
        "has_citation_fields": bool(primary.get("has_citation_fields")),
    }
    if isinstance(primary.get("word_band_text"), str):
        report["word_band_text"] = primary["word_band_text"]
    if isinstance(primary.get("word_band_text_no_citations"), str):
        report["word_band_text_no_citations"] = primary["word_band_text_no_citations"]
    return report


def _body_without_references(text: str) -> str:
    """Opened body text before the reference list.

    A reference list reproduces gathered metadata by design; it is not copied
    prose. The claim check scans only the body so a bibliography line cannot be
    reported as an unquoted gathered sentence.
    """
    kept: list[str] = []
    for line in text.splitlines():
        if line.strip().casefold() == "references":
            break
        kept.append(line)
    return "\n".join(kept)


def claim_check_opened(essay_id: str, text: str) -> dict[str, Any]:
    """Compare the opened Word text with gathered files already stored. No new look-up."""
    if not text.strip():
        return {"ran": False, "matches": []}
    from essay_writer.word.gates import unquoted_exact

    gathered: list[str] = []
    pdfs: list[str] = []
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
                gathered.append(read_gathered_text(path, essay_id))
            except (OSError, ValueError):
                continue
            if path.suffix.lower() == ".pdf":
                pdfs.append(path.name)
    if not gathered:
        return {"ran": False, "matches": [], "pdfs": pdfs}
    return {
        "ran": True,
        "matches": unquoted_exact(_body_without_references(text), gathered),
        "pdfs": pdfs,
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
    from essay_writer.brief.basics_opening import basics_pass_lines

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
    if claim.get("ran"):
        if claim.get("matches"):
            lines.append("A gathered sentence appears in the Word file without quotation marks.")
        else:
            lines.append("No unquoted gathered sentence was found in the opened Word file.")
    return with_opened_places("\n".join(lines), opened)


def findings_note_clears(findings: object, essay_id: str | None = None) -> bool:
    """A pass clears Word only when the note opens on the shared standard line.

    With an assignment id, that line is standard_opening for this record:
    How to score high and the printed column for a diary table, what the
    mark scheme scores for an essay or a report, and the no-scheme line
    when there is none. A later type uses that same function. The format
    line, the assignment line, and the claim checks stay required.
    A one-line verdict, or a pass with no findings note, does not clear.
    """
    expected_opening: str | None = None
    if isinstance(essay_id, str) and essay_id.strip():
        from essay_writer.brief.basics_opening import standard_opening

        expected_opening = standard_opening(essay_id)
    return findings_shape_clears(findings, expected_opening)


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
    from essay_writer.word.draft_length import student_review_text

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
    from essay_writer.word.essay_draft import chat_docx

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


def submit_word_path(essay_id: str) -> Path:
    """The sequence Word file a later pass has to match."""
    return work_dir(essay_id) / "output" / f"{essay_id}.docx"


def read_submit_word(essay_id: str) -> OpenedDocxRead:
    """Open the submit Word file and say whether it already has citations."""
    read = _read_docx(submit_word_path(essay_id))
    text_raw = read.get("text")
    text = text_raw if isinstance(text_raw, str) else ""
    read["citations"] = bool(has_markers(text) or read.get("has_citation_fields"))
    return read


def _locked(reason: str, eqr: str = "missing") -> SubmitUnlockReport:
    return {
        "unlocked": False,
        "reason": reason,
        "eqr": eqr,
        "remarked": False,
        "freeflow": False,
        "gap_fill": False,
    }


def submit_pass_unlocked(essay_id: str) -> SubmitUnlockReport:
    """Whether a stage 9 pass clears the current submit Word file.

    A pass with no file, or a pass whose file hash no longer matches, does not
    clear. Citations have to be on that file. This does not mark again.
    """
    record = eqr_record(essay_id, "9")
    if not isinstance(record, dict):
        return _locked("missing")
    verdict = record.get("verdict")
    if verdict == "FAIL":
        return _locked("fail", "FAIL")
    if verdict != "PASS":
        return _locked("missing")
    if not findings_note_clears(record.get("findings"), essay_id):
        return _locked("missing")
    stored = record.get("submit_sha256")
    if record.get("word_opened") is not True or not isinstance(stored, str) or not stored:
        return _locked("false")
    current = read_submit_word(essay_id)
    if current.get("opened") is not True or current.get("sha256") != stored:
        return _locked("stale")
    if current.get("citations") is not True:
        return _locked("citations")
    stored_record = record.get("record_sha256")
    if isinstance(stored_record, str) and stored_record:
        if essay_record_fingerprint(work_dir(essay_id)) != stored_record:
            return _locked("record-changed")
    return {
        "unlocked": True,
        "reason": "pass",
        "eqr": "PASS",
        "remarked": False,
        "freeflow": False,
        "gap_fill": False,
    }


def _submit_file_has_no_citations(essay_id: str) -> bool:
    opened = read_submit_word(essay_id)
    return opened.get("opened") is True and opened.get("citations") is not True


def final_review(essay_id: str) -> tuple[str | None, str]:
    """One read of the stage 9 review. The message is empty when it passed.

    The pass is the submit-file unlock. This read does not mark again.
    """
    report = submit_pass_unlocked(essay_id)
    if report.get("unlocked") is True:
        return None, "PASS"
    if report.get("reason") == "fail":
        return (
            "The independent review did not pass. That block is shown before the final Word.",
            "FAIL",
        )
    if report.get("reason") == "citations" or _submit_file_has_no_citations(essay_id):
        return (
            "The Word file has no citations. That block is shown before the final Word.",
            "citations",
        )
    return (
        "The independent review is still open. That block is shown before the final Word.",
        "missing",
    )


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


_COVER_WORD_COUNT = re.compile(r"(?i)^(?:word count|counted words)\s*:\s*\d+\s*$")


def _body_for_word_band(text: str) -> str:
    """Opened body for a word-count ask. Cover lines and the reference list stay out."""
    non_empty = [line.strip() for line in text.splitlines() if line.strip()]
    start = 0
    for idx, line in enumerate(non_empty[:10]):
        if _COVER_WORD_COUNT.match(line):
            start = idx + 1
            break
    kept: list[str] = []
    for stripped in non_empty[start:]:
        if stripped.casefold() == "references":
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
    raw_band = assignment_requirements(essay_id).get("word_band")
    band = dict(raw_band) if isinstance(raw_band, dict) else {}
    low = band.get("min")
    high = band.get("max")
    if not isinstance(low, int) or not isinstance(high, int):
        return None
    saved_pack = load_state(essay_id).get("saved_pack")
    if isinstance(saved_pack, dict) and saved_pack.get("word_count_acknowledged") is True:
        return None
    exclude_cites = bool(band.get("exclude_in_text_citations"))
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
        draft_path = work_dir(essay_id) / "draft.json"
        if draft_path.is_file():
            try:
                draft_obj = json.loads(draft_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                draft_obj = None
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
        (idx for idx, line in enumerate(non_empty[:10]) if _COVER_WORD_COUNT.match(line)),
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


def eqr_record(essay_id: str, stage: str) -> EqrStageRecord | None:
    state = load_state(essay_id)
    record = (state.get("eqr") or {}).get(stage)
    if not isinstance(record, dict) or record.get("seat") != "reviewer":
        return None
    return cast(EqrStageRecord, record)


def eqr_verdict(essay_id: str, stage: str) -> str | None:
    record = eqr_record(essay_id, stage)
    if record is None:
        return None
    verdict = record.get("verdict")
    if verdict not in {"PASS", "FAIL"}:
        return None
    if verdict == "PASS":
        from essay_writer.brief.basics_opening import standard_opening

        expected_opening = (
            standard_opening(essay_id) if isinstance(essay_id, str) and essay_id.strip() else None
        )
        if isinstance(parse_findings(record.get("findings"), expected_opening), ContractRefusal):
            return None
        if stage == "9" and submit_pass_unlocked(essay_id).get("unlocked") is not True:
            return None
        if stage == "6":
            if record.get("word_opened") is True:
                stored_sha = record.get("submit_sha256")
                if not isinstance(stored_sha, str) or not stored_sha:
                    return None
                current = read_submit_word(essay_id)
                if current.get("opened") is not True or current.get("sha256") != stored_sha:
                    return None
                if "draft_text" in record:
                    from essay_writer.word.word import saved_first_draft_text

                    tied = parse_draft_tie(
                        saved_first_draft_text(essay_id), record.get("draft_text")
                    )
                    if isinstance(tied, ContractRefusal):
                        return None
            else:
                from essay_writer.word.word import saved_first_draft_text

                draft_text = record.get("draft_text")
                if not isinstance(draft_text, str) or not draft_text.strip():
                    return None
                tied = parse_draft_tie(saved_first_draft_text(essay_id), draft_text)
                if isinstance(tied, ContractRefusal):
                    return None
    return verdict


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
            from essay_writer.word.word import saved_first_draft_text

            candidate_look = saved_first_draft_text(essay_id)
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
        from essay_writer.word.word import saved_first_draft_text

        saved_look = saved_first_draft_text(essay_id)
    claim_text = opened.get("text") or ""
    if isinstance(saved_look, str) and not opened.get("opened"):
        claim_text = saved_look
    claim = claim_check_opened(essay_id, claim_text)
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
    from essay_writer.word.word import intact_saved_first_draft

    if opened.get("opened"):
        judged = judged_word
    elif isinstance(saved_look, str) and intact_saved_first_draft(essay_id) is not None:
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
        sources_file = work_dir(essay_id) / "sources.json"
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
    from essay_writer.word.word import intact_saved_first_draft, write_first_draft_word

    saved_draft = intact_saved_first_draft(essay_id)
    if not isinstance(saved_draft, str) or not saved_draft.strip():
        return refuse(
            "review",
            "The saved draft is not intact. Ask me to show this step again.",
            next="Save an intact first draft first, then ask me to show this review step again.",
        )
    written = write_first_draft_word(essay_id)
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
    from essay_writer.word.essay_draft import chat_word_metadata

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
    phase = phase_refusal(step)
    if phase:
        return phase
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
        state = load_state(essay_id)
        eqr = state.get("eqr")
        if isinstance(eqr, dict) and isinstance(eqr.get("9"), dict):
            eqr["9"]["findings"] = text
            eqr["9"]["findings_place"] = written.get("place") or ""
            eqr["9"]["opened_places"] = list(opened.get("places") or [])
            state["eqr"] = eqr
            save_state(essay_id, state)
    return written


def _review_word(fingerprint: object) -> str | None:
    if not isinstance(fingerprint, dict) or fingerprint.get("seat") != "reviewer":
        return None
    word = fingerprint.get("word")
    if isinstance(word, str) and word not in {"", "absent"}:
        return word
    return None


def essay_record_fingerprint(folder: Path) -> str:
    """One SHA-256 fingerprint of work-folder draft.json and sources.json."""
    parts: dict[str, str] = {}
    for name in ("draft.json", "sources.json"):
        path = folder / name
        parts[name] = file_sha256(path) if path.is_file() else "absent"
    return digest(parts)


def stored_review_record_hash(folder: Path, word_sha256: str) -> str | None:
    """Stored draft and sources fingerprint for a stage 9 pass matching word_sha256."""
    state_path = folder / "state.json"
    if not state_path.is_file():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(state, dict):
        return None
    eqr = state.get("eqr")
    if not isinstance(eqr, dict):
        return None
    record = eqr.get("9")
    if not isinstance(record, dict) or record.get("seat") != "reviewer":
        return None
    if record.get("verdict") != "PASS" or record.get("submit_sha256") != word_sha256:
        return None
    stored = record.get("record_sha256")
    if isinstance(stored, str) and stored:
        return stored
    return None


def stored_review_word_hashes(folder: Path) -> set[str]:
    """Word hashes stored for the independent review on this sequence."""
    found: set[str] = set()
    drafts = folder / ".drafts" / TOOL
    if not drafts.is_dir():
        return found
    for path in drafts.glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        word = _review_word(record.get("fingerprint"))
        if word is not None:
            found.add(word)
    return found
