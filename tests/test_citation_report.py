"""The citation report reads files and does not change them."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

from docx import Document

from essay_writer.textutil import CitationRecord, citation_records, cite_sightings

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
        draft = folder / ".drafts" / "essay.review"
        draft.mkdir(parents=True)
        record = {
            "tool": "essay.review",
            "fingerprint": {
                "stage": "6",
                "verdict": "PASS",
                "seat": "reviewer",
                "word": stored,
                "places": [],
            },
        }
        (draft / "card.json").write_text(json.dumps(record), encoding="utf-8")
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
    assert "stored-review-fingerprint\tabsent" in report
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
