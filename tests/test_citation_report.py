"""The citation report reads files and does not change them."""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import json
import os
from pathlib import Path

from docx import Document
from test_source_floor import _DENY, _grams

from essay_writer.paths import essay_dir, work_dir
from essay_writer.projects import essay_sequence_new
from essay_writer.review import essay_review, stored_review_word_hashes
from essay_writer.textutil import CitationRecord, CiteSighting, citation_records, cite_sightings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RUNS = FIXTURES / "runs"
BASE = FIXTURES / "citation-report"
_MODULE = "MOD1004AA"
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


def _save_docx(path: Path, paragraphs: list[str]) -> None:
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)


def _word(folder: Path) -> Path:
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
    return path


def _open_sequence() -> str:
    essay_sequence_new(_MODULE, "draft")
    opened = essay_sequence_new(_MODULE, "confirm")
    assert opened.get("ok") is True
    return opened["sequence_id"]


def _reviewed_copy(paragraphs: list[str]) -> tuple[str, Path]:
    essay_id = _open_sequence()
    path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    _save_docx(path, paragraphs)
    reviewed = essay_review(essay_id, "6", "FAIL", "draft")
    assert reviewed.get("ok") is True
    return essay_id, path


def test_a_word_file_reports_the_reference_list_and_the_stored_fingerprint(tmp_path, workspace):
    path = _word(tmp_path)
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

    _, copied = _reviewed_copy(
        [
            "One corridor moved (Nobody, 2001). Smith (2020) names it. "
            "The Marshall Plan (1948) stayed."
        ]
    )
    saved = citation_report.file_sha256(copied)
    matched_report = citation_report.render(copied)
    assert f"stored-review-fingerprint\t{saved}" in matched_report
    assert "fingerprint-match\tyes" in matched_report


def test_the_report_does_not_change_the_input(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    _word(folder)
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


def test_the_word_file_and_its_output_folder_find_the_stored_review(workspace):
    """A Word file and the output folder still find the review stored on the sequence."""
    _, path = _reviewed_copy(
        ["One corridor moved (Smith, 2020).", "References", "Smith, J. (2020) 'First title'."]
    )
    output = path.parent
    digest = citation_report.file_sha256(path)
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


def test_a_different_stored_fingerprint_is_shown(workspace):
    essay_id, path = _reviewed_copy(["One corridor moved (Smith, 2020)."])
    stored = stored_review_word_hashes(work_dir(essay_id)).pop()
    _save_docx(path, ["One corridor moved (Smith, 2021)."])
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
            "A later note (Smith, 2020, p. 3).",
            "References",
            "Smith, J. (2020) 'First title'.",
        ],
    )
    report = citation_report.render(path)
    assert "reads\tbracket\thard\t(Smith, 2020)" in report
    assert "misses\tbracket\t-\t(Smith, 2020, pp. 3-4)" not in report
    assert "misses\tbracket\t-\t(Smith, 2020, p. 3)" not in report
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


def _folded_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                return None
            parts.append(value.value)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _folded_text(node.left)
        right = _folded_text(node.right)
        if left is None or right is None:
            return None
        return left + right
    return None


def _public_wording_grams(*texts: str) -> set[str]:
    grams: set[str] = set()
    for text in texts:
        grams.update(_grams(text))
        for node in ast.walk(ast.parse(text)):
            folded = _folded_text(node)
            if folded:
                grams.update(_grams(folded))
    return grams


def test_the_report_keeps_public_wording():
    """The report and this test stay inside the existing public-wording list."""
    grams = _public_wording_grams(
        Path(citation_report.__file__).read_text(encoding="utf-8"),
        Path(__file__).read_text(encoding="utf-8"),
    )
    for value in vars(citation_report).values():
        if isinstance(value, str):
            grams.update(_grams(value))
    digests = {hashlib.sha256(gram.encode()).hexdigest() for gram in grams}
    leaked = [opaque for opaque, digest in _DENY.items() if digest in digests]
    assert leaked == []


def test_a_role_marker_is_not_a_stored_review(tmp_path):
    """A card that only names a role is not an independent review."""
    sequence = tmp_path / "sequences" / "1"
    path = sequence / "output" / "essay.docx"
    _save_docx(path, ["One corridor moved (Smith, 2020)."])
    word = "ab" * 32
    draft = sequence / ".drafts" / "essay.review"
    draft.mkdir(parents=True)
    (draft / "card.json").write_text(
        json.dumps(
            {
                "tool": "essay.review",
                "fingerprint": {
                    "stage": "6",
                    "verdict": "PASS",
                    "role": "reviewer",
                    "word": word,
                    "places": [],
                },
            }
        ),
        encoding="utf-8",
    )
    assert stored_review_word_hashes(sequence) == set()
    report = citation_report.render(path)
    assert word not in report
    assert "stored-review-fingerprint\tabsent" in report
    assert "fingerprint-match\tno" in report


def test_a_sibling_sequence_fingerprint_stays_on_its_own_file(workspace):
    """A module with two sequences reports each Word file from its own sequence."""
    first = _open_sequence()
    second = _open_sequence()
    sentences = {
        first: "One corridor moved (Smith, 2020).",
        second: "Another corridor moved (Jones, 2019).",
    }
    for essay_id, sentence in sentences.items():
        path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
        _save_docx(path, [sentence])
        stored = essay_review(essay_id, "6", "FAIL", "draft")
        assert stored.get("ok") is True
        _save_docx(path, [f"{sentence} Revised."])
    own = {
        first: stored_review_word_hashes(work_dir(first)).pop(),
        second: stored_review_word_hashes(work_dir(second)).pop(),
    }
    report = citation_report.render(essay_dir(_MODULE))
    sections = {
        block.splitlines()[0]: block for block in report.strip().split("\n\n") if block.strip()
    }
    first_section = sections[f"file\tsequences/1/output/{first}.docx"]
    second_section = sections[f"file\tsequences/2/output/{second}.docx"]
    assert f"stored-review-fingerprint\t{own[first]}" in first_section
    assert own[second] not in first_section
    assert f"stored-review-fingerprint\t{own[second]}" in second_section
    assert own[first] not in second_section
    assert "fingerprint-match\tno" in first_section
    assert "fingerprint-match\tno" in second_section
