"""Read-only Independent Review verdict store and opened-Word reader.

Sits cleanly below ``word/word.py``, ``word/review.py``, ``stages/``, and
``workspace/`` so querying Stage 6/9 verdicts or inspecting saved Word copies
never loads the Reviewer Seat tool or cycles back into ``word/word.py``.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, TypedDict, cast

from docx.oxml.ns import qn

from essay_writer.brief.basics_opening import standard_opening
from essay_writer.brief.cover_spec import cover_residue_line
from essay_writer.citations.writer_markers import has_markers
from essay_writer.model_contract import (
    ContractRefusal,
    findings_shape_clears,
    parse_draft_tie,
    parse_findings,
)
from essay_writer.word import saved_draft
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
)
from essay_writer.workspace.fingerprint import digest, file_sha256
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state
from essay_writer.workspace.user_place import finished_word_copies

TOOL = "essay_review"
_COVER_WORD_COUNT = re.compile(r"(?i)^(?:word count|counted words)\s*:\s*\d+\s*$")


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


def finished_word_path(essay_id: str) -> Path:
    """The Word file the student receives for this sequence, when it has been saved."""
    return work_dir(essay_id) / "output" / f"{essay_id}.docx"


def submit_word_path(essay_id: str) -> Path:
    """The sequence Word file a later pass has to match."""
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
    """Body-prose text for word-band checks (with and without Word CITATION fields)."""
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


def read_docx_report(path: Path) -> OpenedDocxRead:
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
        read = read_docx_report(copy_path)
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


def read_submit_word(essay_id: str) -> OpenedDocxRead:
    """Open the submit Word file and say whether it already has citations."""
    read = read_docx_report(submit_word_path(essay_id))
    text_raw = read.get("text")
    text = text_raw if isinstance(text_raw, str) else ""
    read["citations"] = bool(has_markers(text) or read.get("has_citation_fields"))
    return read


def findings_note_clears(findings: object, essay_id: str | None = None) -> bool:
    """A pass clears Word only when the note opens on the shared standard line."""
    expected_opening: str | None = None
    if isinstance(essay_id, str) and essay_id.strip():
        expected_opening = standard_opening(essay_id)
    return findings_shape_clears(findings, expected_opening)


def _locked(reason: str, eqr: str = "missing") -> SubmitUnlockReport:
    return {
        "unlocked": False,
        "reason": reason,
        "eqr": eqr,
        "remarked": False,
        "freeflow": False,
        "gap_fill": False,
    }


def essay_record_fingerprint(folder: Path) -> str:
    """One SHA-256 fingerprint of work-folder draft.json and sources.json."""
    parts: dict[str, str] = {}
    for name in ("draft.json", "sources.json"):
        path = folder / name
        parts[name] = file_sha256(path) if path.is_file() else "absent"
    return digest(parts)


def eqr_record(essay_id: str, stage: str) -> EqrStageRecord | None:
    state = load_state(essay_id)
    record = (state.get("eqr") or {}).get(stage)
    if not isinstance(record, dict) or record.get("seat") != "reviewer":
        return None
    return cast(EqrStageRecord, record)


def submit_pass_unlocked(essay_id: str) -> SubmitUnlockReport:
    """Whether a stage 9 pass clears the current submit Word file."""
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
    """One read of the stage 9 review. The message is empty when it passed."""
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


def eqr_verdict(essay_id: str, stage: str) -> str | None:
    record = eqr_record(essay_id, stage)
    if record is None:
        return None
    verdict = record.get("verdict")
    if verdict not in {"PASS", "FAIL"}:
        return None
    if verdict == "PASS":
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
                    tied = parse_draft_tie(
                        saved_draft.saved_first_draft_text(essay_id), record.get("draft_text")
                    )
                    if isinstance(tied, ContractRefusal):
                        return None
            else:
                draft_text = record.get("draft_text")
                if not isinstance(draft_text, str) or not draft_text.strip():
                    return None
                tied = parse_draft_tie(saved_draft.saved_first_draft_text(essay_id), draft_text)
                if isinstance(tied, ContractRefusal):
                    return None
    return verdict


def _review_word(fingerprint: object) -> str | None:
    if not isinstance(fingerprint, dict) or fingerprint.get("seat") != "reviewer":
        return None
    word = fingerprint.get("word")
    if isinstance(word, str) and word not in {"", "absent"}:
        return word
    return None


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
