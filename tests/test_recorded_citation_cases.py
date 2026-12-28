"""Checks on the two recorded drafts.

Copy checks confirm one recorded edit, opened abstracts print no page, and
product code does not repeat the briefs. Behaviour checks cover a page
citation, an invented page citation, a place name with a year, two works by
one author in one year, and a draft over the citation cap. The citation
report is part of those behaviour checks so the current result is visible.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
from pathlib import Path

import pytest
from docx import Document
from helpers import docx_citation_fields, harvard_reference_entries, recorded_marker_draft

from essay_writer.citations.textutil import count_words
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.domain.ir import (
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.gates import run_unified_gates
from essay_writer.research.min_sources import cap_for_words
from essay_writer.research.saved_sources import _source_lookup, stored_authors
from essay_writer.word.render import render_word

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
CASES = ROOT / "tests" / "fixtures" / "citation-cases"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")
_PAGE_BRIEF = "synth-mark-brief-v1"
_NOT_REQUIRED = "No in-text citations, so the reference list is not required yet."
_REF_LINE = re.compile(r"^(.+) \((\d{4})\) '([^']+)'")
_SPEC = importlib.util.spec_from_file_location(
    "recorded_citation_report", ROOT / "tools" / "citation_report.py"
)
citation_report = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(citation_report)


def _note(brief: str, name: str) -> dict[str, str]:
    path = CASES / brief / name
    data: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        key, value = line.split(": ", 1)
        data[key] = value
    return data


def _module(brief: str) -> str:
    root = RUNS / brief / "Essay-writer"
    names = sorted(
        path.name for path in root.iterdir() if path.is_dir() and (path / "brief.md").is_file()
    )
    assert len(names) == 1
    return names[0]


def _essay_id(brief: str) -> str:
    return f"{_module(brief)}-1"


def _recorded(brief: str, relative: str) -> Path:
    path = RUNS / brief / relative
    assert path.is_file(), path
    return path


def _one_paragraph(text: str, needle: str) -> str:
    parts = [part.strip() for part in text.split("\n\n") if needle in part]
    assert len(parts) == 1
    assert parts[0].count(needle) == 1
    return parts[0]


def _changed_paragraph(brief: str, stem: str) -> str:
    note = _note(brief, f"{stem}-change.txt")
    recorded = _recorded(brief, note["recorded"]).read_text(encoding="utf-8")
    paragraph = _one_paragraph(recorded, note["old"])
    changed = paragraph.replace(note["old"], note["new"], 1)
    copy = (CASES / brief / f"{stem}.txt").read_text(encoding="utf-8").strip()
    assert changed == copy
    assert changed != paragraph
    return changed


def _mount(workspace: Path, brief: str) -> None:
    source = RUNS / brief
    for name in ("Essay-writer", "uploads"):
        shutil.copytree(source / name, workspace / name, dirs_exist_ok=True)


def _gates(essay_id: str, body: str, sources: list[dict[str, object]]) -> dict:
    records: list[EvidenceRecord] = []
    for index, src in enumerate(sources, start=1):
        sid = str(src.get("short_id") or f"S{index}")
        raw_pages = src.get("printed_pages")
        pages = tuple(str(p) for p in raw_pages) if isinstance(raw_pages, list) else ()
        records.append(
            EvidenceRecord(
                source_id=sid,
                title=str(src.get("title") or "Recorded source"),
                authors=(str(src.get("author") or "Author, A."),),
                year=str(src.get("year") or "2020"),
                printed_pages=pages,
                file_sha256="a" * 64,
            )
        )
    catalog = EvidenceCatalog(records=tuple(records))
    section = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=body,
        heading_locked=False,
    )
    ir = ManuscriptIR(
        sequence_id=essay_id,
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Recorded draft",
        sections=(section,),
    )
    report = run_unified_gates(ir, evidence=catalog)
    cite_blockers = [f for f in report.blockers if f.gate_group == "citation"]
    cite_reason = "; ".join(f"{f.code}: {f.message}" for f in cite_blockers)
    return {
        "citations": {"passed": len(cite_blockers) == 0, "reason": cite_reason},
        "references": {"passed": len(cite_blockers) == 0, "reason": cite_reason},
    }


def _text_report(folder: Path, name: str, text: str) -> str:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return citation_report.render(path)


def _word_report(folder: Path, body: str, lines: list[str]) -> str:
    path = folder / "citation-case.docx"
    document = Document()
    for paragraph in body.split("\n\n"):
        if paragraph.strip():
            document.add_paragraph(paragraph.strip())
    document.add_paragraph("References")
    for line in lines:
        if line.strip():
            document.add_paragraph(line.strip())
    document.save(path)
    return citation_report.render(path)


def _page_is_recorded(brief: str, note: dict[str, str]) -> None:
    page = note["page"]
    sidecar = json.loads(_recorded(brief, note["sidecar"]).read_text(encoding="utf-8"))
    assert page in sidecar["printed_pages"]
    draft = _recorded(brief, note["recorded"]).read_text(encoding="utf-8")
    assert f"pp. 1-{page}" in draft


def _saeed_source(brief: str) -> dict[str, object]:
    data = json.loads(
        _recorded(brief, f"Essay-writer/{_module(brief)}/versions/1/citation-list.json").read_text(
            encoding="utf-8"
        )
    )
    return next(
        entry for entry in data["entries"] if entry.get("in_text") == "(Saeed and Kersten, 2019)"
    )


def _first_family(author: str) -> str:
    lead = re.split(r"\s+and\s+", author, maxsplit=1, flags=re.IGNORECASE)[0]
    lead = lead.split(",")[0].strip()
    words = lead.split()
    return words[-1].casefold() if words else ""


def _reference_sources(text: str) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    section = text.split("\nReferences\n", 1)[1]
    for line in section.splitlines():
        match = _REF_LINE.match(line.strip())
        if match is None:
            continue
        author, year, title = match.groups()
        sources.append({"author": author, "year": year, "title": title})
    assert len(sources) >= 2
    return sources


def _shared_authors(
    receiver: dict[str, object], donor: dict[str, object]
) -> list[dict[str, str]] | None:
    """The stored author list that goes with the changed display author.

    The renderer letters a list from the structured authors first and the
    display string second. A recorded entry that already carries a non-empty
    list keeps it through a save, so the changed entry takes the donor's list
    and both entries reach the same lettering key. An entry saved without a
    list, or with an empty one, keeps what it has: the display string is its
    key, as stored, and no authors are invented for it.
    """
    stored: list[list[object]] = []
    for side in (receiver, donor):
        records = side.get("authors")
        if not isinstance(records, list) or not records:
            return None
        stored.append(records)
    copied: list[dict[str, str]] = []
    for record in stored[1]:
        if not isinstance(record, dict):
            return None
        copied.append({str(key): str(value) for key, value in record.items()})
    return copied


def _same_year_sources(brief: str) -> tuple[list[dict[str, object]], list[dict[str, object]], str]:
    note = _note(brief, "same-year-change.txt")
    if note["recorded"].endswith(".json"):
        data = json.loads(_recorded(brief, note["recorded"]).read_text(encoding="utf-8"))
        before = [dict(entry) for entry in data["entries"]]
        draft = _recorded(brief, note["draft"]).read_text(encoding="utf-8")
    else:
        draft = _recorded(brief, note["recorded"]).read_text(encoding="utf-8")
        before = _reference_sources(draft)
    families = [_first_family(str(source.get("author") or "")) for source in before]
    assert all(families)
    assert len(families) == len(set(families))

    def selected(source: dict[str, object]) -> bool:
        if "source_id" in note:
            return source.get("source_id") == note["source_id"]
        return source.get("title") == note["title"]

    changed = 0
    after: list[dict[str, object]] = []
    receiver: dict[str, object] | None = None
    for source in before:
        copied = dict(source)
        if selected(source):
            assert source.get(note["field"]) == note["old"]
            copied[note["field"]] = note["new"]
            receiver = source
            changed += 1
        after.append(copied)
    assert changed == 1
    assert receiver is not None
    donors = [source for source in before if source.get("author") == note["new"]]
    assert len(donors) == 1
    assert donors[0].get("year") == receiver.get("year")
    shared = _shared_authors(receiver, donors[0])
    if shared is not None:
        after_item = next(item for item in after if selected(item))
        after_item["authors"] = shared
    folded = draft.casefold()
    assert _first_family(note["old"]) in folded
    assert _first_family(note["new"]) in folded
    return before, after, draft.split("\nReferences\n", 1)[0]


def _over(brief: str, text: str) -> bool:
    distinct = len(set(marker_ids(_replace_over_cap_cites(brief, text))))
    cap = cap_for_words(count_words(text, exclude_citations=False))
    return cap is not None and distinct > cap


def _cap_paragraph(brief: str) -> str:
    note = _note(brief, "over-cap-change.txt")
    recorded = _recorded(brief, note["recorded"]).read_text(encoding="utf-8")
    return _one_paragraph(recorded, note["start"])


def _repeated(brief: str, paragraph: str) -> str:
    count = 1
    while _over(brief, "\n\n".join([paragraph] * (count + 1))):
        count += 1
        assert count < 20
    text = "\n\n".join([paragraph] * count)
    assert _over(brief, text)
    assert not _over(brief, "\n\n".join([paragraph] * (count + 1)))
    return text


def test_page_form_copy_is_one_recorded_change() -> None:
    note = _note(_PAGE_BRIEF, "page-form-change.txt")
    _page_is_recorded(_PAGE_BRIEF, note)
    _changed_paragraph(_PAGE_BRIEF, "page-form")


def test_invented_page_copy_is_one_recorded_change() -> None:
    note = _note(_PAGE_BRIEF, "invented-page-change.txt")
    _page_is_recorded(_PAGE_BRIEF, note)
    _changed_paragraph(_PAGE_BRIEF, "invented-page")
    draft = _recorded(_PAGE_BRIEF, note["recorded"]).read_text(encoding="utf-8")
    saved = _recorded(
        _PAGE_BRIEF, f"Essay-writer/{_module(_PAGE_BRIEF)}/versions/1/citation-list.json"
    ).read_text(encoding="utf-8")
    assert note["name"] not in draft
    assert note["name"] not in saved


@pytest.mark.parametrize("brief", BRIEFS)
def test_place_name_copy_is_one_recorded_change(brief: str) -> None:
    note = _note(brief, "place-name-change.txt")
    brief_text = _recorded(brief, f"Essay-writer/{_module(brief)}/brief.md").read_text(
        encoding="utf-8"
    )
    assert note["name"] in brief_text
    _changed_paragraph(brief, "place-name")


@pytest.mark.parametrize("brief", BRIEFS)
def test_same_year_change_is_one_recorded_change(brief: str) -> None:
    before, after, _draft = _same_year_sources(brief)
    assert before != after
    assert sum(left != right for left, right in zip(before, after, strict=True)) == 1


def _same_year_pair(brief: str) -> tuple[dict[str, object], dict[str, object]]:
    note = _note(brief, "same-year-change.txt")
    _before, after, _draft = _same_year_sources(brief)
    receiver = next(
        row
        for row in after
        if row.get("source_id") == note.get("source_id") or row.get("title") == note.get("title")
    )
    donor = next(row for row in after if row is not receiver and row.get("author") == note["new"])
    return receiver, donor


def _share_lettering_author(left: dict[str, object], right: dict[str, object]) -> bool:
    pair = [
        {**left, "source_id": "left", "year": "2020", "title": "Alpha"},
        {**right, "source_id": "right", "year": "2020", "title": "Beta"},
    ]
    years = [entry.year_display for entry in harvard_reference_entries(pair)]
    return years == ["2020a", "2020b"]


def test_changed_entry_shares_the_donor_lettering_authors() -> None:
    """A structured citation list plants the donor's stored authors on the changed entry."""
    receiver, donor = _same_year_pair("synth-mark-brief-v1")
    assert isinstance(donor.get("authors"), list) and donor["authors"]
    assert receiver["authors"] == donor["authors"]
    assert _share_lettering_author(receiver, donor)
    assert receiver.get("year") == donor.get("year")


def test_markdown_list_entries_keep_their_display_author_key() -> None:
    """The markdown path carries no authors list, so the display string is not rewritten."""
    note = _note("okavango-brief-v1", "same-year-change.txt")
    receiver, donor = _same_year_pair("okavango-brief-v1")
    assert "authors" not in receiver and "authors" not in donor
    assert _share_lettering_author(receiver, {"author": note["new"]})
    assert _share_lettering_author(receiver, donor)


def test_an_empty_author_list_is_left_alone() -> None:
    """An empty list is not finished, so no authors are planted on it."""
    donor = {"author": "Schmidt, J.C.", "year": "2019", "title": "River", "authors": []}
    empty = {
        "author": "Grigg, N.S.",
        "year": "2019",
        "title": "Colorado River Basin",
        "authors": [],
    }
    assert _shared_authors(empty, donor) is None
    bare = {"author": "Grigg, N.S.", "year": "2019", "title": "Colorado River Basin"}
    assert _shared_authors(bare, donor) is None


def test_shared_authors_survive_the_list_save_door() -> None:
    """The planted list is the list a save would keep for that entry."""
    receiver, donor = _same_year_pair("synth-mark-brief-v1")
    shared = _shared_authors(receiver, donor)
    assert shared is not None
    planted = {**receiver, "authors": shared}
    kept = stored_authors(planted, _source_lookup(planted))
    assert kept == planted["authors"]
    assert kept is not donor["authors"]


@pytest.mark.parametrize("brief", BRIEFS)
def test_over_cap_copy_repeats_one_recorded_paragraph(brief: str) -> None:
    paragraph = _cap_paragraph(brief)
    expected = _repeated(brief, paragraph)
    copy = (CASES / brief / "over-cap.txt").read_text(encoding="utf-8").strip()
    assert copy == expected
    assert copy.split("\n\n")[0] == paragraph


def test_okavango_opened_abstracts_print_no_page() -> None:
    brief = "okavango-brief-v1"
    draft = _recorded(brief, f"Essay-writer/{_module(brief)}/versions/1/tracking/9.md").read_text(
        encoding="utf-8"
    )
    uploads = RUNS / brief / "uploads" / _module(brief)
    found: list[Path] = []
    for line in draft.split("\nReferences\n", 1)[1].splitlines():
        if "doi:" not in line:
            continue
        doi = line.split("doi:", 1)[1].strip().rstrip(".")
        slug = re.sub(r"[^a-z0-9]+", "-", doi.lower()).strip("-")
        matches = [path for path in uploads.glob("abstract-*.md") if slug in path.name]
        assert len(matches) == 1
        found.append(matches[0])
    assert len(found) >= 8
    for path in found:
        text = path.read_text(encoding="utf-8")
        assert re.search(r"\bpp?\.\s*\d", text) is None


def test_product_code_does_not_repeat_the_briefs() -> None:
    phrases = (
        "Okavango Delta",
        "Lloyd's List",
        "Whose interests count when a river's water is allocated?",
        "How can a named supply chain integrate sustainability for competitive advantage",
    )
    briefs = "\n".join(path.read_text(encoding="utf-8") for path in RUNS.rglob("brief.md"))
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "src").rglob("*.py") if path.is_file()
    )
    for phrase in phrases:
        assert phrase in briefs
        assert phrase not in source


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _minimal_pdf(pages: list[str]) -> bytes:
    objects: dict[int, bytes] = {}
    kids: list[str] = []
    next_id = 3
    for text in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        stream = f"BT /F1 12 Tf 72 720 Td ({_escape_pdf_text(text)}) Tj ET".encode()
        objects[content_id] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        objects[page_id] = f"<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>".encode()
        kids.append(f"{page_id} 0 R")
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    chunks = [b"%PDF-1.4\n"]
    for number in sorted(objects):
        chunks.append(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _plant_saeed_pdf(workspace: Path, printed_pages: list[str]) -> Path:
    entry = _saeed_source(_PAGE_BRIEF)
    target = workspace / str(entry["locator"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_minimal_pdf(printed_pages))
    return target


def _replace_over_cap_cites(brief: str, text: str) -> str:
    if brief == "okavango-brief-v1":
        return text.replace(
            "(Truong, 2019; Grigg, 2023; Lawless, Garcia and White, 2024; Debaere et al., 2024; Colby, Hansen and Sorensen, 2025)",
            "[@S1; @S2; @S3; @S4; @S5]",
        )
    replacements = (
        ("Saeed and Kersten (2019)", "@S1"),
        ("Siems, Seuring and Schilling (2022)", "@S2"),
        ("Türkay, Saraçoğlu and Arslan (2016)", "@S3"),
        ("Karcıoğlu and Öztürk (2022)", "@S4"),
        ("Ivanov (2020)", "@S5"),
        ("Ruiz-Benítez and López (2026)", "@S6"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    return text


def _marker_over_cap_text(brief: str) -> str:
    text = (CASES / brief / "over-cap.txt").read_text(encoding="utf-8").strip()
    return _replace_over_cap_cites(brief, text)


def test_a_page_citation_is_read_and_the_reference_list_is_required(tmp_path, workspace) -> None:
    _mount(workspace, _PAGE_BRIEF)
    sidecar = json.loads(
        _recorded(_PAGE_BRIEF, "papers/10.3390_su11041137.pdf.json").read_text(encoding="utf-8")
    )
    printed_pages = [str(p) for p in sidecar["printed_pages"]]
    _plant_saeed_pdf(workspace, printed_pages)
    saeed = dict(_saeed_source(_PAGE_BRIEF), printed_pages=printed_pages)
    raw = _changed_paragraph(_PAGE_BRIEF, "page-form")
    marker_text = raw.replace("(Saeed and Kersten, 2019, p. 23)", "[@S1, p. 23]")
    report = _text_report(tmp_path, "page-form.md", marker_text)
    gates = _gates(_essay_id(_PAGE_BRIEF), marker_text, [saeed])
    detail = report + "\n" + gates["references"]["reason"] + "\n" + gates["citations"]["reason"]
    assert "No source markers in the body." not in gates["references"]["reason"], detail
    assert gates["references"]["reason"] != _NOT_REQUIRED, detail
    assert gates["references"]["passed"] is True, detail
    assert gates["citations"]["passed"] is True, detail


def test_an_invented_page_citation_is_refused(tmp_path, workspace) -> None:
    _mount(workspace, _PAGE_BRIEF)
    sidecar = json.loads(
        _recorded(_PAGE_BRIEF, "papers/10.3390_su11041137.pdf.json").read_text(encoding="utf-8")
    )
    printed_pages = [str(p) for p in sidecar["printed_pages"]]
    _plant_saeed_pdf(workspace, printed_pages)
    saeed = dict(_saeed_source(_PAGE_BRIEF), printed_pages=printed_pages)
    raw = _changed_paragraph(_PAGE_BRIEF, "invented-page")
    unknown_marker = raw.replace("(Quill, 2019, p. 23)", "[@S99, p. 23]")
    report_unknown = _text_report(tmp_path, "invented-page-unknown.md", unknown_marker)
    gates_unknown = _gates(_essay_id(_PAGE_BRIEF), unknown_marker, [saeed])
    reason_unknown = gates_unknown["citations"]["reason"]
    detail_unknown = report_unknown + "\n" + reason_unknown
    assert gates_unknown["citations"]["passed"] is False, detail_unknown
    assert "S99" in reason_unknown, detail_unknown

    unprinted_marker = raw.replace("(Quill, 2019, p. 23)", "[@S1, p. 999]")
    report_unprinted = _text_report(tmp_path, "invented-page-unprinted.md", unprinted_marker)
    gates_unprinted = _gates(_essay_id(_PAGE_BRIEF), unprinted_marker, [saeed])
    reason_unprinted = gates_unprinted["citations"]["reason"]
    detail_unprinted = report_unprinted + "\n" + reason_unprinted
    assert gates_unprinted["citations"]["passed"] is False, detail_unprinted
    assert "999" in reason_unprinted, detail_unprinted


@pytest.mark.parametrize("brief", BRIEFS)
def test_a_place_name_with_a_year_is_not_refused(tmp_path, workspace, brief: str) -> None:
    _mount(workspace, brief)
    text = _changed_paragraph(brief, "place-name")
    report = _text_report(tmp_path, "place-name.md", text)
    gates = _gates(_essay_id(brief), text, [])
    detail = report + "\n" + gates["citations"]["reason"]
    assert gates["citations"]["passed"] is True, detail


@pytest.mark.parametrize("brief", BRIEFS)
def test_same_author_same_year_sources_are_lettered(tmp_path, brief: str) -> None:
    _before, sources, _body = _same_year_sources(brief)
    prepared_sources = []
    for index, source in enumerate(sources, start=1):
        row = dict(source)
        if not row.get("short_id"):
            row["short_id"] = f"S{index}"
        if not row.get("source_id"):
            row["source_id"] = str(row.get("title") or f"{brief}-{index}")
        prepared_sources.append(row)

    draft = recorded_marker_draft(brief)
    data = render_word(draft, prepared_sources, {"module": _module(brief)})
    docx_path = tmp_path / f"{brief}-same-year.docx"
    docx_path.write_bytes(data)

    doc = Document(io.BytesIO(data))
    paragraphs = list(doc.paragraphs)
    ref_index = next(i for i, p in enumerate(paragraphs) if p.text.strip() == "References")
    lines = [p.text.strip() for p in paragraphs[ref_index + 1 :] if p.text.strip()]

    reordered_doc = Document(
        io.BytesIO(render_word(draft, list(reversed(prepared_sources)), {"module": _module(brief)}))
    )
    reordered_paras = list(reordered_doc.paragraphs)
    reordered_ref_index = next(
        i for i, p in enumerate(reordered_paras) if p.text.strip() == "References"
    )
    reordered_lines = [
        p.text.strip() for p in reordered_paras[reordered_ref_index + 1 :] if p.text.strip()
    ]
    assert reordered_lines == lines

    swapped_sections = [
        {**sec, "paragraphs": list(reversed(sec["paragraphs"]))}
        for sec in reversed(draft["sections"])
    ]
    swapped_doc = Document(
        io.BytesIO(
            render_word(
                {**draft, "sections": swapped_sections},
                prepared_sources,
                {"module": _module(brief)},
            )
        )
    )
    swapped_paras = list(swapped_doc.paragraphs)
    swapped_ref_index = next(
        i for i, p in enumerate(swapped_paras) if p.text.strip() == "References"
    )
    swapped_lines = [
        p.text.strip() for p in swapped_paras[swapped_ref_index + 1 :] if p.text.strip()
    ]

    report = citation_report.render(docx_path)
    note = _note(brief, "same-year-change.txt")
    paired = [source for source in prepared_sources if source.get("author") == note["new"]]
    assert len(paired) == 2
    year = str(paired[0]["year"])
    paired_titles = {str(source["title"]).casefold() for source in paired}
    non_paired_orig = [
        line for line in lines if not any(title in line.casefold() for title in paired_titles)
    ]
    non_paired_swap = [
        line
        for line in swapped_lines
        if not any(title in line.casefold() for title in paired_titles)
    ]
    assert non_paired_swap == non_paired_orig
    assert {
        line.replace(f"({year}a)", f"({year})").replace(f"({year}b)", f"({year})")
        for line in swapped_lines
    } == {
        line.replace(f"({year}a)", f"({year})").replace(f"({year}b)", f"({year})") for line in lines
    }
    seen_letters: set[str] = set()
    indexes: list[int] = []
    for source in paired:
        title = str(source["title"])
        matches = [line for line in lines if title.casefold() in line.casefold()]
        assert len(matches) == 1, report
        for letter in ("a", "b"):
            if f"({year}{letter})" in matches[0]:
                seen_letters.add(letter)
        indexes.append(
            next(index for index, line in enumerate(lines) if title.casefold() in line.casefold())
        )
    assert seen_letters == {"a", "b"}, report
    assert sorted(indexes) == [min(indexes), min(indexes) + 1], report
    visibles = [field["visible"] for field in docx_citation_fields(docx_path)]
    assert any(f"{year}a" in visible for visible in visibles), visibles
    assert any(f"{year}b" in visible for visible in visibles), visibles
    assert "sightings\tnone" in report
    assert "references-alphabetical\tyes" in report
    assert "same-author-same-year-lacks-letter\tno" in report
    assert "citation-without-entry\tnone" in report
    assert "entry-without-citation\tnone" in report
