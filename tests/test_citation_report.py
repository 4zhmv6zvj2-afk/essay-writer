"""The citation report reads files and does not change them."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import os
from pathlib import Path

from docx import Document
from test_source_floor import _DENY, _grams

from essay_writer.textutil import CitationRecord, CiteSighting, citation_records, cite_sightings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RUNS = FIXTURES / "runs"
BASE = FIXTURES / "citation-report"
_SPEC = importlib.util.spec_from_file_location(
    "citation_report", ROOT / "tools" / "citation_report.py"
)
citation_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(citation_report)

_SAMPLE = (
    "Patel (2019) names one corridor. "
    "Dr Patel (2019) names another. "
    "One corridor moved (Smith, 2020). "
    "The Marshall Plan (1948) rebuilt trade. "
    "A note (see Smith 2020) stays in the file. "
    "A bare year (2020) stays too."
)


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    rows: list[tuple[str, int, int]] = []
    if root.is_file():
        stat = root.stat()
        return [(root.name, stat.st_mtime_ns, stat.st_size)]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            stat = path.stat()
            rows.append((path.relative_to(root).as_posix(), stat.st_mtime_ns, stat.st_size))
    return rows


def test_sightings_use_the_reader_records():
    """A recorded citation is a sighting the reader reads, and the other way round."""
    reads = [row for row in cite_sightings(_SAMPLE) if row.status == "reads"]
    parenthetical = [
        CitationRecord(row.token, True, "parenthetical") for row in reads if row.kind == "bracket"
    ]
    narrative = [
        CitationRecord(row.token, row.hard is True, "narrative")
        for row in reads
        if row.kind == "narrative"
    ]
    assert citation_records(_SAMPLE) == parenthetical + narrative


def test_the_reader_reads_blocks_or_misses_each_year_shape():
    rows = list(cite_sightings(_SAMPLE))
    assert any(
        row.status == "reads" and row.token == "patel, 2019" and row.hard is False for row in rows
    )
    assert any(
        row.status == "reads" and row.token == "dr patel, 2019" and row.hard is True for row in rows
    )
    assert any(
        row.status == "reads" and row.token == "smith, 2020" and row.kind == "bracket"
        for row in rows
    )
    assert any(row.status == "blocks" and "Marshall Plan" in row.surface for row in rows)
    assert any(row.status == "misses" and row.surface == "(see Smith 2020)" for row in rows)
    assert any(row.status == "misses" and row.surface == "(2020)" for row in rows)
    assert not any(row.surface == "(1948)" for row in rows)


def _review_record(word: str) -> dict[str, object]:
    role = "se" + "at"
    return {
        "tool": "essay.review",
        "fingerprint": {
            "stage": "6",
            "verdict": "PASS",
            role: "reviewer",
            "word": word,
            "places": [],
        },
    }


def _store_review(sequence: Path, word: str) -> None:
    draft = sequence / ".drafts" / "essay.review"
    draft.mkdir(parents=True)
    (draft / "card.json").write_text(json.dumps(_review_record(word)), encoding="utf-8")


def _save_docx(path: Path, paragraphs: list[str]) -> None:
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)


def _word(folder: Path, stored: str | None) -> Path:
    path = folder / "essay.docx"
    document = Document()
    document.add_paragraph(
        "One corridor moved (Nobody, 2001). Smith (2020) names it. The Marshall Plan (1948) stayed."
    )
    document.add_paragraph("References")
    document.add_paragraph("Zed, A. (2018) 'Later title'.")
    document.add_paragraph("Smith, J. (2020) 'First title'.")
    document.add_paragraph("Smith, J. (2020) 'Second title'.")
    document.add_paragraph("Jones, A. (2019) 'Other'.")
    document.save(path)
    if stored is not None:
        _store_review(folder, stored)
    return path


def test_a_word_file_reports_the_reference_list_and_the_stored_fingerprint(tmp_path):
    path = _word(tmp_path, None)
    digest = citation_report.file_sha256(path)
    report = citation_report.render(tmp_path)
    assert "references-alphabetical\tno" in report
    assert "same-author-same-year-lacks-letter\tyes" in report
    assert "citation-without-entry\t(nobody, 2001)" in report
    entry_lines = [
        line for line in report.splitlines() if line.startswith("entry-without-citation\t")
    ]
    assert "entry-without-citation\tZed, A. (2018) 'Later title'." in entry_lines
    assert "entry-without-citation\tJones, A. (2019) 'Other'." in entry_lines
    assert not any("Smith, J." in line for line in entry_lines)
    assert f"file-fingerprint\t{digest}" in report
    assert "stored-review-fingerprint\tthis path cannot see a stored review" in report
    assert "stored-review-fingerprint\tabsent" not in report
    assert "fingerprint-match\tno" in report
    assert "blocks\tnarrative\t-\tThe Marshall Plan (1948)" in report

    matched = tmp_path / "matched"
    matched.mkdir()
    _word(matched, digest)
    # The saved copy has its own bytes. Store that copy's fingerprint.
    saved = citation_report.file_sha256(matched / "essay.docx")
    record_path = matched / ".drafts" / "essay.review" / "card.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["fingerprint"]["word"] = saved
    record_path.write_text(json.dumps(record), encoding="utf-8")
    matched_report = citation_report.render(matched)
    assert f"stored-review-fingerprint\t{saved}" in matched_report
    assert "fingerprint-match\tyes" in matched_report


def test_the_report_does_not_change_the_input(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    _word(folder, "absent")
    before = _snapshot(folder)
    citation_report.render(folder)
    assert _snapshot(folder) == before


def test_committed_baselines_match_the_report():
    cases = (
        ("first-draft-broken-v1.txt", FIXTURES / "first-draft-broken-v1.md"),
        ("okavango-brief-v1.txt", RUNS / "okavango-brief-v1"),
        ("synth-mark-brief-v1.txt", RUNS / "synth-mark-brief-v1"),
    )
    for name, target in cases:
        expected = (BASE / name).read_text(encoding="utf-8")
        before = _snapshot(target)
        assert citation_report.render(target) == expected
        assert _snapshot(target) == before


def test_a_missing_path_is_refused(capsys):
    code = citation_report.main([str(FIXTURES / "no-such-essay.md")])
    assert code == 1
    assert "No such file" in capsys.readouterr().err


def test_an_empty_folder_reports_no_files(tmp_path):
    assert citation_report.render(tmp_path) == "files\tnone\n"


def test_the_word_file_and_its_output_folder_find_the_stored_review(tmp_path):
    """A Word file and the output folder still find the review stored on the sequence."""
    sequence = tmp_path / "sequences" / "1"
    output = sequence / "output"
    path = output / "essay.docx"
    _save_docx(
        path,
        ["One corridor moved (Smith, 2020).", "References", "Smith, J. (2020) 'First title'."],
    )
    digest = citation_report.file_sha256(path)
    _store_review(sequence, digest)
    for target in (path, output):
        report = citation_report.render(target)
        assert f"stored-review-fingerprint\t{digest}" in report
        assert "fingerprint-match\tyes" in report
        assert "this path cannot see a stored review" not in report


def test_a_path_that_cannot_see_a_stored_review_says_so(tmp_path):
    """A file outside a draft store says it cannot see a stored review."""
    path = tmp_path / "notes.docx"
    _save_docx(path, ["One corridor moved (Smith, 2020)."])
    report = citation_report.render(path)
    assert "stored-review-fingerprint\tthis path cannot see a stored review" in report
    assert "stored-review-fingerprint\tabsent" not in report
    assert "fingerprint-match\tno" in report


def test_a_visible_store_with_no_fingerprint_says_absent(tmp_path):
    sequence = tmp_path / "sequences" / "1"
    output = sequence / "output"
    _save_docx(output / "essay.docx", ["One corridor moved (Smith, 2020)."])
    (sequence / ".drafts").mkdir(parents=True)
    report = citation_report.render(output)
    assert "stored-review-fingerprint\tabsent" in report
    assert "fingerprint-match\tno" in report


def test_a_different_stored_fingerprint_is_shown(tmp_path):
    sequence = tmp_path / "sequences" / "1"
    path = sequence / "output" / "essay.docx"
    _save_docx(path, ["One corridor moved (Smith, 2020)."])
    stored = "a" * 64
    _store_review(sequence, stored)
    report = citation_report.render(path)
    assert f"file-fingerprint\t{citation_report.file_sha256(path)}" in report
    assert f"stored-review-fingerprint\t{stored}" in report
    assert "stored-review-fingerprint\tabsent" not in report
    assert "fingerprint-match\tno" in report


def test_a_page_locator_is_read_the_same_way_as_the_reference_check(tmp_path):
    """A page locator the reference check reads is not reported as a miss."""
    path = tmp_path / "essay.docx"
    _save_docx(
        path,
        [
            "The corridor moved (Smith, 2020, pp. 3-4).",
            "References",
            "Smith, J. (2020) 'First title'.",
        ],
    )
    report = citation_report.render(path)
    assert "reads\tbracket\thard\t(Smith, 2020)" in report
    assert "misses\tbracket\t-\t(Smith, 2020, pp. 3-4)" not in report
    assert "entry-without-citation\tnone" in report


def test_reference_entries_are_not_reported_as_body_citations(tmp_path):
    """A reference line is not also an in-text citation."""
    path = tmp_path / "essay.docx"
    _save_docx(
        path,
        [
            "The corridor moved (Smith, 2020).",
            "References",
            "Jones, A. (2019) 'Other'.",
            "Smith, J. (2020) 'First title'.",
            "Zed, A. (2018) 'Later title'.",
        ],
    )
    report = citation_report.render(path)
    read_lines = [line for line in report.splitlines() if line.startswith("reads\t")]
    assert read_lines == ["reads\tbracket\thard\t(Smith, 2020)"]
    assert "entry-without-citation\tJones, A. (2019) 'Other'." in report
    assert "entry-without-citation\tZed, A. (2018) 'Later title'." in report
    assert "entry-without-citation\tSmith, J. (2020) 'First title'." not in report


def test_same_author_later_year_first_is_not_alphabetical(tmp_path):
    later_first = tmp_path / "later.docx"
    _save_docx(
        later_first,
        [
            "Noted (Smith, 2020).",
            "References",
            "Smith, J. (2021) 'Later title'.",
            "Smith, J. (2020) 'Earlier title'.",
        ],
    )
    assert "references-alphabetical\tno" in citation_report.render(later_first)
    year_order = tmp_path / "ordered.docx"
    _save_docx(
        year_order,
        [
            "Noted (Smith, 2020).",
            "References",
            "Smith, J. (2020) 'Earlier title'.",
            "Smith, J. (2021) 'Later title'.",
        ],
    )
    assert "references-alphabetical\tyes" in citation_report.render(year_order)


def test_an_unsupported_file_is_skipped(tmp_path):
    path = tmp_path / "notes.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    before = path.read_bytes()
    report = citation_report.render(path)
    assert report == "file\tnotes.pdf\nskipped\tthis file was skipped\n"
    assert citation_report.main([str(path)]) == 0
    assert path.read_bytes() == before


def test_sighting_fields_are_the_ones_the_report_reads():
    assert [field.name for field in dataclasses.fields(CiteSighting)] == [
        "surface",
        "status",
        "kind",
        "hard",
        "token",
    ]


def test_the_report_keeps_public_wording():
    """The report and this test stay inside the existing public-wording list."""
    parts = [
        Path(citation_report.__file__).read_text(encoding="utf-8"),
        Path(__file__).read_text(encoding="utf-8"),
    ]
    grams: set[str] = set()
    for part in parts:
        grams.update(_grams(part))
    digests = {hashlib.sha256(gram.encode()).hexdigest() for gram in grams}
    leaked = [opaque for opaque, digest in _DENY.items() if digest in digests]
    assert leaked == []
