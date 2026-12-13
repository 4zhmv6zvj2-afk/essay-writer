"""After stage 7 ask and edit, stages 8, 9, and 10 are separate runs.

One call does not run the later stages. A blocked independent review is
shown. Stage 10 writes the sequence Word file, refreshes that sequence's
-10 final from those bytes, and writes the Mac handoff folder when one is
configured. Documents/<project>-10/ is the fallback when Documents is mounted
and no handoff folder is configured.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief import brief_checks as essay_brief_checks
from essay_writer.brief import brief_io as essay_brief_io
from essay_writer.brief.cover_spec import (
    assignment_on_cover,
    cover_residue_line,
    real_title,
    stated_cover_values,
)
from essay_writer.citations import textutil as essay_textutil
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.stages.stage7 import comment_text, load_stage7
from essay_writer.student_voice import say
from essay_writer.word.word_log import (
    FIRST_DRAFT_READY,
    chat_leaks,
    mark_quiet,
    pack_sources,
    word_pack,
)
from essay_writer.word.word_log import (
    QUIET_STEP as QUIET_STEP,
)
from essay_writer.word.word_log import (
    quiet_word_step as quiet_word_step,
)
from essay_writer.workspace import user_place as essay_user_place
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes, replace_text
from essay_writer.workspace.paths import module_code, work_dir
from essay_writer.workspace.state import load_state
from essay_writer.workspace.user_place import (
    comments_place,
    final_place,
    master_word,
)

_LATE = frozenset({"7", "8", "9", "10"})


def next_run(essay_id: str, stage: str) -> dict[str, Any] | None:
    """The single following run. Never 8, 9, and 10 together."""
    if stage == "6":
        return None
    if stage == "7":
        return {"stage": "8", "run": "edit", "separate": True, "runs_in_this_step": 1}
    if stage == "8":
        return {"stage": "9", "run": "references", "separate": True, "runs_in_this_step": 1}
    if stage == "9":
        from essay_writer.word.review_state import final_review

        text, verdict = final_review(essay_id)
        if text:
            return {
                "stage": "9",
                "run": "review",
                "separate": True,
                "runs_in_this_step": 1,
                "blocked": True,
                "eqr": verdict,
            }
        return {
            "stage": "10",
            "run": "final",
            "separate": True,
            "runs_in_this_step": 1,
            "eqr": verdict,
        }
    return None


MISSING_FINAL_WORD = "The final Word file is missing."
STAGE6_OPEN = "Your draft is saved. Start the first read in this chat."
STAGE6_READ_LIST = prompt_text("chat/chat.md", "stage6_read_list")


def quiet_next(stage: str, *, blocked: bool, place: str) -> str | None:
    from essay_writer.stages.next_step import quiet_stage_line

    return quiet_stage_line(stage, blocked=blocked, place=place)


def stage5_chat_line(text: str, fallback: str) -> str:
    """Stage 5 chat. A Basics checklist dump is not the line a person hears."""
    if not isinstance(text, str) or not text.strip():
        return fallback
    if (
        chat_leaks(text)
        or "stage checklist" in text
        or "Basics checklist" in text
        or "Apply every line" in text
    ):
        return fallback
    return text.strip()


def _stage5_shown_line(essay_id: str, line: str) -> tuple[str, int | None]:
    """Ready line for a draft inside the band. A short or unreadable draft is not announced as finished."""
    from essay_writer.stages.stage_notes import note_look
    from essay_writer.word.draft_record import (
        draft_word_count,
        first_draft_below_minimum,
        first_draft_unreadable,
    )

    saved = note_look(essay_id, "5")
    if not isinstance(saved, str) or not saved.strip():
        return line, None
    broken = first_draft_unreadable(saved)
    if broken is not None:
        return str(broken.get("reason") or line), None
    blocked = first_draft_below_minimum(essay_id, saved)
    if blocked is not None:
        reason = str(blocked.get("reason") or line)
        counted = blocked.get("counted")
        return reason, counted if isinstance(counted, int) else None
    counted = draft_word_count(essay_id, saved)
    if counted is None:
        return line, None
    return f"{line} Word count: {counted}.", counted


def quiet_stage5(body: dict[str, Any], essay_id: str) -> dict[str, Any]:
    """Stage 5 speech. No save prompt. The finished draft is heard after Word exists."""

    word = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if body.get("stored") and word.is_file():
        line = stage5_chat_line(FIRST_DRAFT_READY, FIRST_DRAFT_READY)
    else:
        line = stage5_chat_line(STAGE6_OPEN, STAGE6_OPEN)
    line, counted = _stage5_shown_line(essay_id, line)
    if isinstance(counted, int):
        body["counted_words"] = counted
    quiet = mark_quiet(body, line, step="5", speak_next=False)
    from essay_writer.stages.next_step import write_stage_next

    write_stage_next(quiet, line)
    quiet["checklist_in_chat"] = False
    from essay_writer.student_turns import STAGE6_LEAD_IN

    quiet["read_lead"] = say(STAGE6_LEAD_IN)
    quiet["read_list"] = say(STAGE6_READ_LIST)
    from essay_writer.citations.citation_limits import speak_cite_ask

    return speak_cite_ask(quiet)


def _saved_pack(essay_id: str) -> dict[str, Any] | None:

    pack = load_state(essay_id).get("saved_pack")
    if isinstance(pack, dict):
        return pack
    return None


_STACK_MARK = re.compile(
    r"(?i)^(?:registration number|word count|counted words|stated word count)\s*:"
)


def _wrapped_draft(lines: list[str], cover: list[str]) -> bool:
    """True when a Draft section is an earlier Word file, not the essay."""
    known = {line.strip().casefold() for line in cover if line and line.strip()}
    for line in lines:
        folded = line.strip().casefold()
        if folded in {"draft", "references"} or folded in known:
            return True
        if _STACK_MARK.match(line.strip()):
            return True
    return False


def _split_named(lines: list[str], names: list[str]) -> list[dict[str, Any]] | None:
    """Split flattened paragraphs on the brief's part names, in that order."""
    lookup = {name.casefold(): name for name in names}
    present = {line.casefold() for line in lines}
    if any(name.casefold() not in present for name in names):
        return None
    buckets: dict[str, list[str]] = {name.casefold(): [] for name in names}
    current: str | None = None
    for line in lines:
        key = line.casefold()
        if key in lookup:
            current = key
            continue
        if current is None:
            continue
        buckets[current].append(line)
    return [{"heading": name, "lines": buckets[name.casefold()]} for name in names]


def _unwrap_draft(essay_id: str, lines: list[str], cover: list[str]) -> list[dict[str, Any]]:
    """Drop stacked covers and recover the essay sections inside a Draft wrap."""

    compared = list(cover)
    compared.extend(stated_cover_values(essay_brief_io.module_brief_text(essay_id)))
    kept = [line for line in lines if not cover_residue_line(line, compared)]
    record = essay_assignment_gate.read_assignment(essay_id)
    names: list[str] = []
    if record.get("lock") not in {None, "thesis", "purpose_and_scope"}:
        stored = record.get("named_entries")
        if isinstance(stored, list):
            names = [name.strip() for name in stored if isinstance(name, str) and name.strip()]
    if names:
        split = _split_named(kept, names)
        if split:
            return split
    if not kept:
        return []
    return [{"heading": kept[0], "lines": kept[1:]}]


_COUNTED_COVER = re.compile(r"(?i)^(?:word count|counted words):\s*(\d+)\s*$")
_REGISTRATION_COVER = re.compile(r"(?i)^registration number:\s*(.+)\s*$")


def _programme_cover_lines() -> set[str]:
    from essay_writer.brief.programme import PROGRAMME

    return {str(value).casefold() for value in PROGRAMME.values()}


def _hydrate_pack_from_docx_cover(
    essay_id: str, cover: list[str], pack: dict[str, Any]
) -> dict[str, Any]:
    """Carry cover values already printed on disk into the recovered pack."""

    programme = _programme_cover_lines()
    brief = essay_brief_io.module_brief_text(essay_id)
    brief_assignment = assignment_on_cover({}, {}, brief)
    out = dict(pack)
    assignment_lines: list[str] = []
    for line in cover:
        text = line.strip()
        if not text:
            continue
        if text.casefold() in programme or text == essay_id:
            continue
        match = _REGISTRATION_COVER.match(text)
        if match:
            out["registration_number"] = match.group(1).strip()
            continue
        if _COUNTED_COVER.match(text):
            continue
        if text.endswith(":") and not real_title(text.rstrip(":")):
            continue
        if real_title(text) and not cover_residue_line(text):
            assignment_lines.append(text)
    if assignment_lines and not real_title(out.get("assessment")):
        chosen = None
        if isinstance(brief_assignment, str) and brief_assignment.strip():
            wanted = brief_assignment.strip()
            for line in assignment_lines:
                if line.strip() == wanted:
                    chosen = wanted
                    break
        if chosen is None:
            for line in assignment_lines:
                if not cover_residue_line(line):
                    chosen = line.strip()
                    break
        if chosen is None:
            chosen = assignment_lines[0].strip()
        out["assessment"] = chosen
        if not real_title(out.get("title")):
            out["title"] = chosen
    return out


def _paragraph_text_style(paragraph, style_names=None) -> tuple[str, str]:
    from essay_writer.word.docx_primitives import paragraph_style_name

    text = paragraph.text.strip()
    style = paragraph_style_name(paragraph, style_names)
    return text, style


def _reference_lines_from_docx(document) -> list[str]:
    """Reference lines under the References heading, including table cells."""
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    from essay_writer.word.docx_primitives import docx_style_names

    style_names = docx_style_names(document)
    lines: list[str] = []
    current = False

    def add(text: str) -> None:
        if text and (not lines or lines[-1] != text):
            lines.append(text)

    def consume(paragraph) -> bool:
        nonlocal current
        text, style = _paragraph_text_style(paragraph, style_names)
        heading = style.startswith("Heading")
        if heading and text.casefold() == "references":
            current = True
            return False
        if not current:
            return False
        if heading and text:
            return True
        add(text)
        return False

    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            if consume(Paragraph(child, document)):
                break
            continue
        if child.tag != qn("w:tbl") or not current:
            continue
        from essay_writer.word.docx_primitives import MAX_DOCX_TABLE_CELLS, iter_table_tc_elements

        table = Table(child, document)
        stop = False
        for tc in iter_table_tc_elements(table, max_cells=MAX_DOCX_TABLE_CELLS):
            for paragraph_el in tc.findall(qn("w:p")):
                if consume(Paragraph(paragraph_el, document)):
                    stop = True
                    break
            if stop:
                break
        if stop:
            break
    return lines


def _reference_lines_in_docx(path: Path) -> int:
    from essay_writer.word.docx_primitives import DOCX_OPEN_ERRORS, open_docx_safe

    try:
        document = open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return 0
    return len(_reference_lines_from_docx(document))


def _build_pack_from_paragraphs(
    essay_id: str,
    paragraphs: list[tuple[str, str]],
) -> dict[str, Any] | None:
    """Build an essay pack from ``(text, style_name)`` paragraph pairs."""
    cover: list[str] = []
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_text, style in paragraphs:
        text = raw_text.strip()
        if style.startswith("Heading") and text:
            current = {"heading": text, "lines": []}
            sections.append(current)
            continue
        if current is None:
            if text:
                cover.append(text)
            continue
        if text:
            current["lines"].append(text)
    content = [item for item in sections if item["heading"].casefold() != "references"]
    if content and all(item["heading"].casefold() == "draft" for item in content):
        lines: list[str] = []
        for item in content:
            lines.extend(item["lines"])
        if len(content) > 1 or _wrapped_draft(lines, cover):
            content = _unwrap_draft(essay_id, lines, cover)
    elif not content:
        if _wrapped_draft(cover, []):
            content = _unwrap_draft(essay_id, cover, [])
            # Those paragraphs are the essay. A cover marker may stay.
            cover = [line for line in cover if cover_residue_line(line)]
        elif cover:
            content = [{"heading": cover[0], "lines": cover[1:]}]
            # A heading-less file is the essay. Do not treat its paragraphs as a cover.
            cover = [line for line in cover if cover_residue_line(line)]
    packed: list[dict[str, str]] = []
    for item in content:
        heading = str(item.get("heading") or "").strip()
        if not heading or heading.casefold() == "references":
            continue
        lines_raw = item.get("lines")
        body_lines: list[object] = lines_raw if isinstance(lines_raw, list) else []
        body = "\n".join(
            line.strip() for line in body_lines if isinstance(line, str) and line.strip()
        )
        packed.append({"heading": heading, "body": body})
    if not packed:
        return None
    pack: dict[str, Any] = {
        "essay_id": essay_id,
        "title": "Draft",
        "sections": packed,
        "referencing": "harvard",
    }
    return _hydrate_pack_from_docx_cover(essay_id, cover, pack)


def _saved_sources_for_citation_fields(essay_id: str) -> list[dict[str, Any]]:
    from essay_writer.research.saved_sources import all_gathered, list_written, load_citation_list

    listed = load_citation_list(essay_id).get("entries") or []
    if list_written(essay_id) or listed:
        return [dict(item) for item in listed if isinstance(item, dict)]
    return all_gathered(essay_id)


def _pack_from_citation_fields(
    essay_id: str,
    source: Path,
    *,
    document: Any | None = None,
    reference_lines: list[str] | None = None,
) -> tuple[dict[str, Any], list[str], list[str], str] | None:
    """Recover an essay pack through ``read_citation_fields``."""
    from essay_writer.word.docx_primitives import (
        DOCX_OPEN_ERRORS,
        docx_style_names,
        open_docx_safe,
        paragraph_style_name,
    )
    from essay_writer.word.word import read_citation_fields

    if document is None:
        try:
            document = open_docx_safe(source)
        except DOCX_OPEN_ERRORS:
            return None
    style_names = docx_style_names(document)
    saved_sources = _saved_sources_for_citation_fields(essay_id)
    field_read = read_citation_fields(document, saved_sources)
    has_fields = bool(field_read.matched or field_read.unmatched)
    recovered_path = "read_citation_fields" if has_fields else "read_paragraphs"
    paragraphs = [
        (
            text,
            paragraph_style_name(paragraph, style_names),
        )
        for paragraph, text in zip(document.paragraphs, field_read.paragraphs, strict=False)
    ]
    pack = _build_pack_from_paragraphs(essay_id, paragraphs)
    if pack is None:
        return None
    plain_citations = [item.text for item in field_read.plain_citations]
    unmatched_fields = [item.source_id for item in field_read.unmatched]
    matched_ids = {sid for item in field_read.matched for sid in item.source_ids}
    matched_sources: list[dict[str, Any]] = []
    for row in saved_sources:
        canon = str(row.get("source_id") or row.get("id") or row.get("short_id") or "").strip()
        if canon and canon in matched_ids:
            copied = dict(row)
            if not copied.get("id"):
                copied["id"] = canon
            matched_sources.append(copied)
    ref_lines = (
        list(reference_lines)
        if reference_lines is not None
        else _reference_lines_from_docx(document)
    )
    pack["recovered_from_docx"] = True
    pack["sources"] = matched_sources
    if ref_lines:
        pack["references_markdown"] = "\n".join(ref_lines)
    pack = word_pack(essay_id, pack)
    if _host_accepted_length(essay_id):
        pack["word_count_acknowledged"] = True
    pack["plain_citations"] = plain_citations
    pack["unmatched_fields"] = unmatched_fields
    return pack, plain_citations, unmatched_fields, recovered_path


def _student_final_destination(essay_id: str, *, documents: Path | None = None) -> Path | None:
    """The student's <module>-final.docx path when a student folder is mounted."""
    root = essay_user_place.documents_root(documents)
    if root is None:
        return None
    project = module_code(essay_id)
    leaf = f"{project}-final.docx"
    from essay_writer.install.first_run import sequence_mac_deliverables_dir

    seq_mac = sequence_mac_deliverables_dir(essay_id)
    if seq_mac is not None:
        return seq_mac / leaf
    if root.is_dir():
        return root / f"{project}-10" / leaf
    return None


def copy_final_word(
    essay_id: str,
    source: Path | str,
    *,
    documents: Path | None = None,
) -> dict[str, Any]:
    """Copy a reviewed Word file byte-for-byte only when its hash matches stored review."""
    from essay_writer.word.review_state import (
        essay_record_fingerprint,
        stored_review_record_hash,
        stored_review_word_hashes,
    )
    from essay_writer.workspace.fingerprint import file_sha256

    source_path = Path(source)
    if not source_path.is_file():
        return {
            "ok": False,
            "copied": False,
            "sequence_written": False,
            "reason": "missing-source",
        }
    folder = work_dir(essay_id)
    data = source_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest not in stored_review_word_hashes(folder):
        return {
            "ok": False,
            "copied": False,
            "sequence_written": False,
            "reason": "hash-mismatch",
        }
    stored_record = stored_review_record_hash(folder, digest)
    if stored_record is not None and essay_record_fingerprint(folder) != stored_record:
        return {
            "ok": False,
            "copied": False,
            "sequence_written": False,
            "reason": "record-mismatch",
        }
    project = module_code(essay_id)
    sequence_final = folder / "output" / f"{project}-10" / f"{project}-final.docx"
    student_final = _student_final_destination(essay_id, documents=documents)
    destinations = [sequence_final]
    if student_final is not None:
        destinations.append(student_final)
    for dest in destinations:
        refuse_repo_write(dest)
    for dest in destinations:
        dest.parent.mkdir(parents=True, exist_ok=True)
        replace_bytes(dest, data)
    if student_final is not None:
        from essay_writer.install.quarantine import clear_mac_quarantine

        clear_mac_quarantine(student_final)
    dest_hashes = {dest: (file_sha256(dest) if dest.is_file() else "") for dest in destinations}
    if any(dest_hash != digest for dest_hash in dest_hashes.values()):
        return {
            "ok": False,
            "sequence_written": dest_hashes.get(sequence_final) == digest,
            "copied": False,
            "sequence_final": str(sequence_final),
            "student_final": str(student_final) if student_final is not None else "",
            "sha256": digest,
            "reason": "copy-hash-mismatch",
        }
    return {
        "ok": True,
        "sequence_written": True,
        "copied": student_final is not None,
        "sequence_final": str(sequence_final),
        "student_final": str(student_final) if student_final is not None else "",
        "sha256": digest,
    }


def _unmounted_documents(body: dict[str, Any]) -> None:
    body["reason"] = "mac-not-mounted"
    body["copied"] = False
    body["findings_place"] = ""
    body["findings_file"] = {
        "wrote": False,
        "place": "",
        "reason": "mac-not-mounted",
        "refused": "documents",
        "ok": False,
    }


def _footer_stop(body: dict[str, Any], *, refused: str, reason: str) -> dict[str, Any]:
    body["ok"] = False
    body["copied"] = False
    body["sequence_written"] = False
    body["refused"] = refused
    body["reason"] = reason
    return body


def _stage10_mark_path(source: Path) -> Path:
    return source.with_name(".stage10-copied.json")


def _mounted_final_docx(essay_id: str) -> Path | None:
    """The copied final Word file when Documents is mounted for this sequence."""
    project = module_code(essay_id)
    leaf = f"{project}-final.docx"
    from essay_writer.install.first_run import sequence_mac_deliverables_dir

    folder = sequence_mac_deliverables_dir(essay_id)
    if folder is not None:
        return folder / leaf
    root = essay_user_place.documents_root()
    if root is not None and root.is_dir():
        return root / f"{project}-10" / leaf
    return None


def _recorded_copy_present(source: Path, record: dict[str, Any]) -> bool:
    """True when the copied final named by this stage 10 record is still on disk."""
    place = record.get("place")
    if isinstance(place, str) and place.strip() and Path(place).expanduser().is_file():
        return True
    mounted = _mounted_final_docx(source.stem)
    return mounted is not None and mounted.is_file()


def missing_stored_final_word(essay_id: str) -> bool:
    """True when stage 10 recorded a copied final and that file is gone."""
    import json

    source = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    mark = _stage10_mark_path(source)
    if not mark.is_file():
        return False
    try:
        record = json.loads(mark.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(record, dict) or record.get("copied") is not True:
        return False
    return not _recorded_copy_present(source, record)


def _stop_missing_final_word(body: dict[str, Any]) -> None:
    """Say the final Word file is missing. This does not write it again."""
    body["ok"] = False
    body["refused"] = "word"
    body["reason"] = MISSING_FINAL_WORD
    body["place"] = ""
    body["final_word"] = {
        "ok": False,
        "copied": False,
        "place": "",
        "reason": MISSING_FINAL_WORD,
    }


def _stage10_pack_sha(pack: dict[str, Any]) -> str:
    import hashlib
    import json

    raw = json.dumps(pack, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _remember_stage10(
    source: Path,
    pack: dict[str, Any],
    body: dict[str, Any],
    *,
    source_sha256: str | None = None,
) -> None:
    import json

    from essay_writer.workspace.fingerprint import file_sha256

    digest = (
        source_sha256
        if isinstance(source_sha256, str) and source_sha256
        else (file_sha256(source) if source.is_file() else "")
    )
    record = {
        "pack_sha256": _stage10_pack_sha(pack),
        "source_sha256": digest,
        "copied": body.get("copied") is True,
        "place": body.get("place") or "",
        "comments_place": body.get("comments_place") or "",
        "findings_place": body.get("findings_place") or "",
        "sequence_written": body.get("sequence_written") is True,
        "reason": body.get("reason") if isinstance(body.get("reason"), str) else "",
    }
    path = _stage10_mark_path(source)
    replace_text(path, json.dumps(record) + "\n", mkdir=True)


def _reuse_stage10(
    source: Path,
    pack: dict[str, Any],
    body: dict[str, Any],
    *,
    source_sha256: str | None = None,
) -> dict[str, Any] | None:
    """Return the previous stage 10 result when this pack was already written.

    A recorded copy whose file is gone stops here. The Word file is not written again.
    """
    import json

    mark = _stage10_mark_path(source)
    if not source.is_file() or not mark.is_file():
        return None
    try:
        record = json.loads(mark.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(record, dict) or record.get("pack_sha256") != _stage10_pack_sha(pack):
        return None
    recorded_source = record.get("source_sha256")
    if isinstance(recorded_source, str) and recorded_source:
        actual_sha = source_sha256
        if not (isinstance(actual_sha, str) and actual_sha):
            from essay_writer.workspace.fingerprint import file_sha256

            actual_sha = file_sha256(source)
        if actual_sha != recorded_source:
            return None
    if record.get("sequence_written") is not True:
        return None
    if record.get("copied") is True and not _recorded_copy_present(source, record):
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["reused"] = False
        body["reason"] = MISSING_FINAL_WORD
        body["place"] = ""
        body["comments_place"] = ""
        body["findings_place"] = ""
        return body
    remembered = record.get("reason") if isinstance(record.get("reason"), str) else ""
    body["ok"] = True
    body["copied"] = record.get("copied") is True
    body["sequence_written"] = True
    body["reused"] = True
    body["reason"] = remembered
    body["place"] = record.get("place") or body.get("place") or ""
    body["comments_place"] = record.get("comments_place") or ""
    body["findings_place"] = record.get("findings_place") or ""
    project = module_code(source.stem)
    sequence_final = source.parent / f"{project}-10" / f"{project}-final.docx"
    if sequence_final.is_file():
        from essay_writer.word.essay_draft import attach_word_chat

        attach_word_chat(body, sequence_final)
    return body


def _stage10_body(
    *,
    project: str,
    source: Path,
    place: str,
    notes: str,
) -> dict[str, Any]:
    """The reply body before any pack or Word work starts."""
    return {
        "ok": True,
        "copied": False,
        "place": place,
        "comments_place": notes,
        "findings_place": "",
        "final_name": f"{project}-final.docx",
        "first_draft_name": source.name,
        "sequence_written": False,
    }


def _read_stage10_source(source: Path) -> tuple[Any | None, list[str], str]:
    """Open an unmodified sequence Word file once for reference lines and sha256."""
    if not source.is_file():
        return None, [], ""
    from essay_writer.word.docx_primitives import DOCX_OPEN_ERRORS, open_docx_safe
    from essay_writer.workspace.fingerprint import file_sha256

    source_sha256 = file_sha256(source)
    try:
        document = open_docx_safe(source)
    except DOCX_OPEN_ERRORS:
        return None, [], source_sha256
    return document, _reference_lines_from_docx(document), source_sha256


def _load_stage10_pack(
    essay_id: str,
    source: Path,
    body: dict[str, Any],
    *,
    source_doc: Any | None = None,
    source_ref_lines: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str, str, int]:
    """Finish reads the saved draft when it is present, otherwise the working Word file.

    The saved draft is the stored pack. The working Word file is the sequence
    document. Both are input to the same one build. A missing pair is filled
    later from the saved final first draft.
    """
    saved_pack = _saved_pack(essay_id)
    if isinstance(saved_pack, dict):
        sections = saved_pack.get("sections")
        if not isinstance(sections, list) or not sections:
            saved_pack = None
    pack_path = "saved_pack" if saved_pack is not None else "missing"
    pack = saved_pack
    existing_ref_lines = (
        len(source_ref_lines)
        if source_ref_lines is not None
        else (_reference_lines_in_docx(source) if source.is_file() else 0)
    )
    if pack is None and source.is_file():
        field_recovery = _pack_from_citation_fields(
            essay_id,
            source,
            document=source_doc,
            reference_lines=source_ref_lines,
        )
        if field_recovery is not None:
            pack, plain_citations, unmatched_fields, pack_path = field_recovery
            body["plain_citations"] = plain_citations
            body["unmatched_fields"] = unmatched_fields
    saved_pack_state = "present" if saved_pack is not None else "null"
    body["pack_path"] = pack_path
    body["saved_pack_state"] = saved_pack_state
    return pack, pack_path, saved_pack_state, existing_ref_lines


def _saved_draft_parts(text: str) -> tuple[str, list[str]]:
    """Printed essay body, and the lines under a reference heading.

    The heading and those lines are left out of the body. Text after the list
    stays. The word count still uses the whole saved draft.
    """
    body: list[str] = []
    lines: list[str] = []
    in_list = False
    for raw in text.splitlines():
        cleaned = raw.strip()
        if essay_textutil.is_reference_heading(cleaned):
            in_list = True
            lines = []
            continue
        if in_list:
            if not cleaned:
                continue
            if cleaned.startswith("#"):
                in_list = False
                body.append(raw)
                continue
            lines.append(cleaned)
            continue
        body.append(raw)
    return "\n".join(body).strip(), lines


def _reference_lines_in_text(text: str) -> list[str]:
    """Lines under a reference heading in saved draft text."""
    return _saved_draft_parts(text)[1]


def _draft_reference_lines(essay_id: str, text: str) -> list[str]:
    """Reference lines for a saved draft that has no Word pack yet.

    A written saved sources supplies the lines when it has one for each
    in-text citation. Otherwise the lines already under References in the
    saved draft are used. Gathered sources are the fallback only when the
    draft has no reference lines and the list has not been written.
    Nothing is invented.
    """
    from essay_writer.citations.cite_open import apply_opened_citation
    from essay_writer.citations.harvard import format_reference
    from essay_writer.citations.writer_markers import marker_ids
    from essay_writer.research.saved_sources import entry_for_short_id, list_written

    lines: list[str] = []
    seen: set[str] = set()

    def keep(line: object) -> None:
        if not isinstance(line, str):
            return
        cleaned = line.strip()
        if not cleaned or cleaned in seen:
            return
        seen.add(cleaned)
        lines.append(cleaned)

    written = list_written(essay_id)
    if written:
        for short_id in marker_ids(text):
            entry = entry_for_short_id(essay_id, short_id)
            if entry is not None:
                keep(entry.get("reference"))
        if lines:
            return lines
        return []
    for source in pack_sources(essay_id, {"essay_id": essay_id}):
        keep(format_reference(apply_opened_citation(source, essay_id)).text)
    return lines


def _pack_accepts_length(pack: object) -> bool:
    return isinstance(pack, dict) and pack.get("word_count_acknowledged") is True


def _host_accepted_length(essay_id: str) -> bool:
    """Whether the host already accepted this length on a pack sent to validate.

    A stored pack carries that field on the pack. A pack built from the saved
    final draft reads the same field from the latest pack the host sent through
    essay_draft_validate, including a call that did not store. This tool does
    not set the field and does not store it.
    """
    from essay_writer.diagnostics.pack_backup import durable_pack
    from essay_writer.word.validate import TOOL as VALIDATE_TOOL
    from essay_writer.workspace.confirm import latest_draft

    record = latest_draft(essay_id, VALIDATE_TOOL, include_consumed=True)
    if isinstance(record, dict):
        payload = record.get("payload")
        pack = payload.get("pack") if isinstance(payload, dict) else None
        return _pack_accepts_length(pack)
    return _pack_accepts_length(durable_pack(essay_id))


def _pack_from_saved_draft(essay_id: str) -> dict[str, Any] | None:
    """The saved final first draft, when no pack and no essay Word file exist yet.

    The last step writes that draft into the sequence. A missing Documents
    folder is not a reason to skip it. word.py calls back into this module,
    so the draft reader stays local to this function.
    """
    from essay_writer.word.saved_draft import saved_first_draft_text

    text = saved_first_draft_text(essay_id)
    if not isinstance(text, str) or not text.strip():
        return None
    pack: dict[str, Any] = {
        "essay_id": essay_id,
        "referencing": "harvard",
        "sections": [{"heading": "Draft", "body": text.strip()}],
    }
    lines = _draft_reference_lines(essay_id, text)
    if lines:
        pack["references_markdown"] = "\n".join(lines)
    if _host_accepted_length(essay_id):
        pack["word_count_acknowledged"] = True
    return pack


def _missing_stage10_pack(
    essay_id: str,
    body: dict[str, Any],
    *,
    saved_pack_state: str,
) -> dict[str, Any]:
    """The saved draft and a usable pack are both absent.

    A missing Documents folder does not replace this reason.
    """
    body["ok"] = False
    body["reason"] = "The saved draft Word file is not there yet."
    from essay_writer.diagnostics.debug_log import log_word_step

    log_word_step(
        "write_stage10",
        essay_id,
        stage="10",
        saved_pack=saved_pack_state,
        refused="missing-pack",
        reason=body["reason"],
    )
    return body


def _log_stage10_word(
    essay_id: str,
    pack: dict[str, Any],
    *,
    saved_pack_state: str,
    cover: list[Any] | None,
    sources_count: int,
    refs_count: int,
    **extra: Any,
) -> None:
    """One record for every stage 10 Word stop and success."""
    from essay_writer.diagnostics.debug_log import log_word_step, pack_log_title

    log_word_step(
        "write_stage10",
        essay_id,
        stage="10",
        saved_pack=saved_pack_state,
        title=pack_log_title(pack),
        cover=cover,
        sources_count=sources_count,
        refs_count=refs_count,
        **extra,
    )


def _stage10_manifest(
    essay_id: str,
    *,
    body: dict[str, Any],
    pack: dict[str, Any],
    pack_path: str,
    saved_pack_state: str,
    existing_ref_lines: int,
    source_ref_lines: list[str] | None = None,
    source_sha256: str = "",
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Manifest the pack and refuse a recovery that would drop references."""
    from essay_writer.word.word import word_manifest

    pack, report = word_manifest(essay_id, pack, product_log=False)
    refs_count = len(report.get("references") or [])
    sources_count = len(report.get("sources") or [])
    cover = report.get("cover") if isinstance(report.get("cover"), list) else []
    if (
        pack_path in {"pack_from_docx", "read_citation_fields", "read_paragraphs"}
        and existing_ref_lines > 0
        and refs_count == 0
    ):
        reason = (
            "The sequence Word file already lists references, but recovery from that file "
            "would write an empty References section. Restore saved_pack or confirm research first."
        )
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused="word-recovery",
            reason=reason,
        )
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = "word-recovery"
        body["reason"] = reason
        body["references"] = report.get("references") or []
        body["cover"] = cover
        body["sources"] = report.get("sources") or []
        return None, body
    return (
        {
            "pack": pack,
            "report": report,
            "pack_path": pack_path,
            "saved_pack_state": saved_pack_state,
            "refs_count": refs_count,
            "sources_count": sources_count,
            "cover": cover,
            "source_ref_lines": source_ref_lines,
            "source_sha256": source_sha256,
        },
        None,
    )


def _docx_reference_words(
    source: Path,
    *,
    exclude_citations: bool,
    reference_lines: list[str] | None = None,
) -> int:
    """Count words printed in the existing sequence Word file's References section."""
    if reference_lines is not None:
        lines = reference_lines
    else:
        from essay_writer.word.docx_primitives import DOCX_OPEN_ERRORS, open_docx_safe

        try:
            document = open_docx_safe(source)
        except DOCX_OPEN_ERRORS:
            return 0
        lines = _reference_lines_from_docx(document)
    if not lines:
        return 0
    return essay_textutil.count_words("\n".join(lines), exclude_citations=exclude_citations)


def _recovered_word_count_reason(
    essay_id: str,
    source: Path,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    reference_lines: list[str] | None = None,
) -> str | None:
    """Word-count stop for a pack recovered from source, including its reference-line words."""
    raw_count = report.get("word_count")
    if not isinstance(raw_count, dict):
        return None
    counted = raw_count.get("counted")
    low = raw_count.get("low")
    high = raw_count.get("high")
    if not isinstance(counted, int) or not isinstance(low, int) or not isinstance(high, int):
        return None
    from essay_writer.word.draft_record import evaluate_word_band

    rules = essay_brief_checks.word_rules_for(essay_id, pack)
    exclude_cites = bool(rules.get("exclude_in_text_citations"))
    total = counted + _docx_reference_words(
        source,
        exclude_citations=exclude_cites,
        reference_lines=reference_lines,
    )
    verdict = evaluate_word_band(
        {"min": low, "max": high, "exclude_in_text_citations": exclude_cites},
        counted=total,
        essay_id=essay_id,
        exclude_citations=exclude_cites,
    )
    if verdict.passed:
        return None
    return verdict.validate_reason


def _stage10_gate(
    essay_id: str,
    *,
    source: Path,
    body: dict[str, Any],
    prepared: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The contract, word-count, reference, and repeat-run gates."""
    from essay_writer.word.validate import word_contract_refusal

    pack = dict(prepared["pack"])
    pack_id = pack.get("essay_id")
    if (
        isinstance(pack_id, str)
        and pack_id.strip()
        and pack_id.strip() not in {essay_id, module_code(essay_id)}
    ):
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = "cross-essay"
        body["reason"] = f"The saved draft belongs to {pack_id.strip()}, not {essay_id}."
        return None, body
    pack["essay_id"] = essay_id
    prepared["pack"] = pack
    report = prepared["report"]
    saved_pack_state = prepared["saved_pack_state"]
    refs_count = prepared["refs_count"]
    sources_count = prepared["sources_count"]
    cover = prepared["cover"]
    source_ref_lines = prepared.get("source_ref_lines")
    source_sha256 = prepared.get("source_sha256")
    blocked = word_contract_refusal(essay_id, pack, report)
    if blocked:
        body["ok"] = False
        body["copied"] = False
        body["refused"] = blocked.get("refused")
        body["reason"] = blocked.get("reason") or ""
        body["missing_fields"] = blocked.get("missing_fields")
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused=str(blocked.get("refused") or "refused"),
            reason=str(blocked.get("reason") or ""),
        )
        return None, body
    if pack.get("word_count_acknowledged") is not True:
        reason: str | None = None
        if prepared.get("pack_path") in {
            "pack_from_docx",
            "read_citation_fields",
            "read_paragraphs",
        }:
            reason = _recovered_word_count_reason(
                essay_id,
                source,
                pack,
                report,
                reference_lines=source_ref_lines if isinstance(source_ref_lines, list) else None,
            )
        else:
            blockers = report.get("blockers")
            if isinstance(blockers, list):
                for item in blockers:
                    if not isinstance(item, dict) or item.get("code") != "word-count":
                        continue
                    reason = str(item.get("reason") or "")
                    break
        if reason is not None:
            _log_stage10_word(
                essay_id,
                pack,
                saved_pack_state=saved_pack_state,
                cover=cover,
                sources_count=sources_count,
                refs_count=refs_count,
                refused="word-count",
                reason=reason,
            )
            body["ok"] = False
            body["copied"] = False
            body["sequence_written"] = False
            body["refused"] = "word-count"
            body["reason"] = reason
            return None, body
    from essay_writer.word.reference_gates import stage10_reference_block

    blocked_refs = stage10_reference_block(
        report.get("sources") or [],
        pack,
        list(report.get("sections") or []),
        essay_id=essay_id,
    )
    if blocked_refs:
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = blocked_refs.get("refused")
        body["reason"] = blocked_refs.get("reason") or ""
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused=str(blocked_refs.get("refused") or "empty-references"),
            reason=str(blocked_refs.get("reason") or ""),
        )
        return None, body
    reused = _reuse_stage10(
        source,
        pack,
        body,
        source_sha256=source_sha256 if isinstance(source_sha256, str) else None,
    )
    if reused is not None:
        return None, reused
    return prepared, None


def _report_for_saved_draft_write(report: dict[str, Any]) -> dict[str, Any]:
    """Print the saved draft without a second copy of its reference list."""
    sections = report.get("sections")
    if not isinstance(sections, list):
        return report
    printed: list[object] = []
    for section in sections:
        if not isinstance(section, dict):
            printed.append(section)
            continue
        body = section.get("body")
        if not isinstance(body, str):
            printed.append(section)
            continue
        row = dict(section)
        row["body"] = _saved_draft_parts(body)[0]
        printed.append(row)
    updated = dict(report)
    updated["sections"] = printed
    return updated


def _write_stage10_sequence(
    essay_id: str,
    *,
    source: Path,
    body: dict[str, Any],
    prepared: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Check the existing sequence Word file without rebuilding or replacing it.

    A failed check leaves the existing file byte-for-byte unchanged.
    """
    from essay_writer.word.word import empty_footer_refusal

    pack = prepared["pack"]
    report = prepared["report"]
    saved_pack_state = prepared["saved_pack_state"]
    refs_count = prepared["refs_count"]
    sources_count = prepared["sources_count"]
    cover = prepared["cover"]
    if not source.is_file():
        reason = "The saved draft Word file is not there yet."
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused="missing-source",
            reason=reason,
        )
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = "missing-source"
        body["reason"] = reason
        return None, body
    empty = empty_footer_refusal(source)
    if empty:
        return None, _footer_stop(
            body,
            refused=str(empty.get("refused") or "footer"),
            reason=str(empty.get("reason") or ""),
        )
    cached_ref_lines = prepared.get("source_ref_lines")
    ref_line_count = (
        len(cached_ref_lines)
        if isinstance(cached_ref_lines, list)
        else _reference_lines_in_docx(source)
    )
    if ref_line_count == 0:
        reason = (
            "The References section has no entries. Add reference lines before this step can close."
        )
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=0,
            refused="empty-references",
            reason=reason,
        )
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = "empty-references"
        body["reason"] = reason
        return None, body
    from essay_writer.research.saved_sources import reviewer_sources
    from essay_writer.word.reference_gates import check_writer_references

    report_sources = list(report.get("sources") or [])
    saved_list = reviewer_sources(essay_id) if report_sources else None
    stage10_sources = (
        [dict(item) for item in saved_list if isinstance(item, dict)]
        if saved_list is not None
        else report_sources
    )
    blocked_harvard = check_writer_references(
        essay_id,
        source,
        sources=stage10_sources,
    )
    if blocked_harvard:
        reason = str(blocked_harvard.get("reason") or "")
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused="harvard-references",
            reason=reason,
        )
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = "harvard-references"
        body["reason"] = reason
        body["misses"] = blocked_harvard.get("misses") or []
        body["checked"] = True
        body["handbook"] = blocked_harvard.get("handbook") or ""
        return None, body
    body["harvard_references"] = {
        "checked": True,
        "ok": True,
        "handbook": "docs/referencing-harvard.md",
    }
    return prepared, None


def _deliver_stage10(
    essay_id: str,
    *,
    project: str,
    root: Path | None,
    source: Path,
    written: dict[str, Any],
    body: dict[str, Any],
    documents: Path | None = None,
) -> dict[str, Any]:
    """Deliver the reviewed sequence Word file via copy_final_word, then place notes."""
    pack = written["pack"]
    report = written["report"]
    saved_pack_state = written["saved_pack_state"]
    refs_count = written["refs_count"]
    sources_count = written["sources_count"]
    cover = written["cover"]
    copied = (
        copy_final_word(essay_id, source)
        if documents is None
        else copy_final_word(essay_id, source, documents=documents)
    )
    if copied.get("ok") is not True:
        reason_code = str(copied.get("reason") or "hash-mismatch")
        if reason_code == "hash-mismatch":
            reason = "The sequence Word file does not match the reviewed Word hash."
        elif reason_code == "missing-source":
            reason = "The saved draft Word file is not there yet."
        else:
            reason = reason_code
        _log_stage10_word(
            essay_id,
            pack,
            saved_pack_state=saved_pack_state,
            cover=cover,
            sources_count=sources_count,
            refs_count=refs_count,
            refused=reason_code,
            reason=reason,
        )
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["refused"] = reason_code
        body["reason"] = reason
        return body
    sequence_final = Path(
        str(
            copied.get("sequence_final")
            or (source.parent / f"{project}-10" / f"{project}-final.docx")
        )
    )
    from essay_writer.word.essay_draft import attach_word_chat

    attach_word_chat(body, sequence_final)
    body["sequence_written"] = True
    _log_stage10_word(
        essay_id,
        pack,
        saved_pack_state=saved_pack_state,
        cover=cover,
        sources_count=sources_count,
        refs_count=refs_count,
        output_path=source,
    )
    body["references"] = report.get("references") or []
    body["cover"] = cover
    body["sources"] = report.get("sources") or []
    if root is None:
        _unmounted_documents(body)
        body["ok"] = True
        body["sequence_written"] = True
        return body
    from essay_writer.install.first_run import (
        ensure_sequence_mac_folder,
        sequence_mac_deliverables_dir,
    )

    seq_mac = sequence_mac_deliverables_dir(essay_id)
    if seq_mac is not None:
        ensure_sequence_mac_folder(essay_id)
        folder = seq_mac
    elif not root.is_dir():
        _unmounted_documents(body)
        body["ok"] = True
        body["sequence_written"] = True
        return body
    else:
        folder = root / f"{project}-10"
    folder.mkdir(parents=True, exist_ok=True)
    comments = folder / f"{project}-comments.docx"
    from essay_writer.word.review import place_findings_note

    note = place_findings_note(essay_id, documents=root)
    body["findings_file"] = note
    if note.get("wrote"):
        body["findings_place"] = note.get("place") or ""
    _write_comments(essay_id, comments)
    from essay_writer.install.quarantine import clear_mac_quarantine

    clear_mac_quarantine(comments)
    if note.get("wrote"):
        clear_mac_quarantine(root / project / f"{project}-findings.docx")
    body["copied"] = True
    body["reason"] = ""
    body["sequence_written"] = True
    return body


def _remember_stage10_result(
    essay_id: str,
    source: Path,
    pack: dict[str, Any],
    body: dict[str, Any],
    *,
    source_sha256: str | None = None,
) -> dict[str, Any]:
    """Record the delivered pack, then point the ML event log at the new file."""
    _remember_stage10(source, pack, body, source_sha256=source_sha256)
    from essay_writer.diagnostics.operator_event import note_stage10_sha

    note_stage10_sha(essay_id)
    return body


def write_stage10(essay_id: str, *, documents: Path | None = None) -> dict[str, Any]:
    """Check the existing sequence Word file, then deliver it through copy_final_word.

    Page-number and reference checks run on the existing sequence Word file
    without rebuilding or replacing it. On a passing check, copy_final_word
    copies those bytes to output/<module>-10/<module>-final.docx and to the
    student's folder when the stored review hash matches and that folder is on
    this computer.
    A failed check or hash mismatch leaves the existing files unchanged. A
    successful delivery is remembered whether or not the student folder is here.
    """
    project = module_code(essay_id)
    place = final_place(essay_id)
    notes = comments_place(essay_id)
    root = essay_user_place.documents_root(documents)
    source = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    body = _stage10_body(project=project, source=source, place=place, notes=notes)
    from essay_writer.research.min_sources import draft_block

    waiting = draft_block(essay_id)
    if waiting:
        body["ok"] = False
        body["copied"] = False
        body["sequence_written"] = False
        body["reason"] = waiting
        return body
    source_doc, source_ref_lines, source_sha256 = _read_stage10_source(source)
    pack, pack_path, saved_pack_state, existing_ref_lines = _load_stage10_pack(
        essay_id,
        source,
        body,
        source_doc=source_doc,
        source_ref_lines=source_ref_lines,
    )
    if pack is None:
        drafted = _pack_from_saved_draft(essay_id)
        if drafted is not None:
            pack = drafted
            pack_path = "saved_draft"
            body["pack_path"] = pack_path
    if pack is None:
        return _missing_stage10_pack(
            essay_id,
            body,
            saved_pack_state=saved_pack_state,
        )
    prepared, stopped = _stage10_manifest(
        essay_id,
        body=body,
        pack=pack,
        pack_path=pack_path,
        saved_pack_state=saved_pack_state,
        existing_ref_lines=existing_ref_lines,
        source_ref_lines=source_ref_lines,
        source_sha256=source_sha256,
    )
    if prepared is None:
        if stopped is None:
            raise RuntimeError("stage 10 manifest stopped without a reply")
        return stopped
    prepared, stopped = _stage10_gate(
        essay_id,
        source=source,
        body=body,
        prepared=prepared,
    )
    if prepared is None:
        if stopped is None:
            raise RuntimeError("stage 10 gate stopped without a reply")
        return stopped
    written, stopped = _write_stage10_sequence(
        essay_id,
        source=source,
        body=body,
        prepared=prepared,
    )
    if written is None:
        if stopped is None:
            raise RuntimeError("stage 10 write stopped without a reply")
        return stopped
    body = _deliver_stage10(
        essay_id,
        project=project,
        root=root,
        source=source,
        written=written,
        body=body,
        documents=documents,
    )
    if body.get("ok") is True and body.get("sequence_written") is True:
        return _remember_stage10_result(
            essay_id,
            source,
            written["pack"],
            body,
            source_sha256=source_sha256,
        )
    return body


_COMMENT_SECTION_HEADINGS = frozenset(
    {
        "overall judgement",
        "claim checks",
        "top band",
        "questions",
        "answers",
        "sentences whose claim or limit changed",
        "editing notes",
    }
)
_COMMENT_BULLET = re.compile(r"^[ \t]*[-*•][ \t]+(\S.*)$")
_COMMENT_RULE = re.compile(r"^[-*•\s]+$")


def _comment_bullet_text(line: str) -> str | None:
    match = _COMMENT_BULLET.match(line)
    if match is None:
        return None
    item = match.group(1).strip()
    if not item or _COMMENT_RULE.fullmatch(item):
        return None
    return item


def _append_comment_block(document: Any, text: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from essay_writer.word.docx_primitives import HASH_HEADING, add_heading, font, paragraph

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if HASH_HEADING.match(stripped):
            add_heading(document, stripped, level=1, clean=False)
            continue
        if stripped.rstrip(":").casefold() in _COMMENT_SECTION_HEADINGS:
            add_heading(document, stripped, level=2, clean=False)
            continue
        bullet_text = _comment_bullet_text(raw_line)
        if bullet_text is not None:
            bpara = document.add_paragraph(style="List Bullet")
            bpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
            bpara.paragraph_format.line_spacing = 1.5
            run = bpara.add_run(bullet_text)
            font(run, 12)
            continue
        paragraph(document, stripped, clean=False)


def _write_comments(essay_id: str, path: Path) -> None:
    from docx import Document

    from essay_writer.word.docx_primitives import (
        WORD_TITLE_LIMIT,
        document_title,
        save_docx,
        style_document,
    )
    from essay_writer.word.review import student_findings_text
    from essay_writer.word.review_state import eqr_record, eqr_verdict

    document = Document()
    style_document(document)
    stored = eqr_record(essay_id, "9") or {}
    findings_raw = stored.get("findings")
    findings = findings_raw if isinstance(findings_raw, str) else ""
    if stored.get("word_opened") and findings.strip():
        review = student_findings_text(findings).strip()
    else:
        verdict = eqr_verdict(essay_id, "9")
        if verdict == "PASS":
            review = "The independent review recorded a pass."
        elif verdict == "FAIL":
            review = "The independent review recorded a fail."
        else:
            review = "The independent review is not recorded."
    record = load_stage7(essay_id)
    notes = comment_text(record)
    opening = review if len(review) > WORD_TITLE_LIMIT else ""
    document.core_properties.title = document_title(path.stem, opening=opening, fallback=path.stem)
    for paragraph_text in (review, notes):
        if not paragraph_text.strip():
            continue
        _append_comment_block(document, paragraph_text)
    save_docx(path, document)


def stage6_fields(essay_id: str, *, master: str | None, named_folder: str | None) -> dict[str, Any]:
    report = master_word(essay_id, master=master, named_folder=named_folder)
    return {
        "place": report["place"],
        "master_ask": report["master_ask"],
        "choices": report["choices"],
        "expected_draft": report["expected"],
        "block_confirm": report["block_confirm"],
    }


def stage7_fields(essay_id: str) -> dict[str, Any]:
    record = load_stage7(essay_id)
    return {
        "questions": record.get("questions") or [],
        "draft_read": bool(record.get("asked")),
        "file_work": "chat",
        "delta": record.get("delta") or [],
    }


def front_office_stage9(essay_id: str) -> dict[str, object]:
    """Thin stop before the final Word. Read the submit-file pass. Do not mark again."""
    from essay_writer.word.review_state import submit_pass_unlocked

    report = submit_pass_unlocked(essay_id)
    unlocked = report.get("unlocked") is True
    return {
        "stopped": not unlocked,
        "remarked": False,
        "freeflow": False,
        "gap_fill": False,
        "eqr": report.get("eqr") or "missing",
        "reason": report.get("reason") or "",
    }


def finish_stage_reply(
    body: dict[str, Any],
    essay_id: str,
    stage: str,
) -> dict[str, Any]:
    """One stage only. Quiet mid steps on late stages. Stage 10 names the final Word.

    A stored stage 10 reply does not write that Word file again. A missing copy
    stops and says so. Documents left unmounted stay on the unmounted reply.
    """

    body["executed_runs"] = [stage] if body.get("stored") else []
    if stage == "9":
        stop = front_office_stage9(essay_id)
        body["remarked"] = False
        body["freeflow"] = False
        body["gap_fill"] = False
        body["fo_stop"] = stop["stopped"]
        body["submit_pass"] = stop.get("reason") or ""
    if stage == "7":
        for key, value in stage7_fields(essay_id).items():
            body.setdefault(key, value)
    if stage == "6":
        body.pop("next_run", None)
    if body.get("stored") and stage in {"7", "8", "9"}:
        run = next_run(essay_id, stage)
        if run:
            body["next_run"] = run
            blocked = bool(run.get("blocked"))
            if blocked:
                body["blocked"] = True
                body["eqr"] = run.get("eqr") or "missing"
    blocked_text: str | None = None
    if stage == "10" and body.get("stored"):
        final = body.get("final_word")
        source = work_dir(essay_id) / "output" / f"{essay_id}.docx"
        missing_copy = (
            not isinstance(final, dict)
            or "copied" not in final
            or (isinstance(final, dict) and final.get("reason") == MISSING_FINAL_WORD)
            or (
                isinstance(final, dict)
                and final.get("copied") is True
                and not _recorded_copy_present(source, final)
            )
        )
        if missing_copy:
            _stop_missing_final_word(body)
        elif isinstance(final, dict) and final.get("reason") == "mac-not-mounted":
            final = dict(final)
            final.pop("sequence_written", None)
            final_delivery = final.pop("delivery", None)
            final["place"] = ""
            final["comments_place"] = ""
            final["delivery"] = "chat"
            body["place"] = ""
            body["final_word"] = final
            if isinstance(final_delivery, dict):
                body["delivery"] = dict(final_delivery)
        elif isinstance(final, dict):
            from essay_writer.word.essay_draft import chat_word_metadata

            final = dict(final)
            final.pop("sequence_written", None)
            final_delivery = final.pop("delivery", None)
            delivery = (
                dict(final_delivery)
                if isinstance(final_delivery, dict)
                else (dict(body["delivery"]) if isinstance(body.get("delivery"), dict) else None)
            )
            if isinstance(delivery, dict):
                word_chat = delivery.get("word")
                if isinstance(word_chat, dict) and "docx_base64" in word_chat:
                    final["chat_docx"] = dict(word_chat)
                    delivery["word"] = chat_word_metadata(word_chat)
                body["delivery"] = delivery
            body["place"] = final["place"]
            body["final_word"] = final
    elif stage == "10" and not body.get("stored"):
        from essay_writer.word.review_state import final_review

        blocked_text, verdict = final_review(essay_id)
        if blocked_text:
            body["blocked"] = True
            body["eqr"] = verdict
    from essay_writer.stages.next_step import apply_finished_stage_next

    apply_finished_stage_next(
        body,
        essay_id,
        stage,
        place=final_place(essay_id),
        blocked_text=blocked_text,
    )
    from essay_writer.citations.citation_limits import in_line, speak_cite_ask

    speak_cite_ask(body)
    in_line(body, "student_outline_line")
    return body


def _say_written_conclusion(body: dict[str, Any], essay_id: str) -> None:
    """Kept for call compatibility; conclusion chat sentences are no longer emitted."""
    del body, essay_id
