"""The citation report reads files and does not change them."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path

from docx import Document
from helpers import ESSAY, open_sequence
from test_source_floor import _DENY, _grams

from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state, save_state

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RUNS = FIXTURES / "runs"
BASE = FIXTURES / "citation-report"
_SPEC = importlib.util.spec_from_file_location(
    "citation_report", ROOT / "tools" / "citation_report.py"
)
citation_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(citation_report)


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


def _reviewed_copy(paragraphs: list[str]) -> tuple[str, Path]:
    essay_id = open_sequence()
    path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    _save_docx(path, paragraphs)
    digest = citation_report.file_sha256(path)
    state = load_state(essay_id)
    reviews = dict(state.get("reviews") or {})
    reviews["1"] = {"verdict": "FAIL", "word_sha256": digest}
    state["reviews"] = reviews
    save_state(essay_id, state)
    return essay_id, path


def test_a_word_file_reports_the_reference_list_and_the_stored_fingerprint(tmp_path, workspace):
    path = _word(tmp_path)
    digest = citation_report.file_sha256(path)
    report = citation_report.render(tmp_path)
    assert "sightings\tnone" not in report
    assert "sighting\t(Nobody, 2001)" in report
    assert "sighting\t(2020)" in report
    assert "sighting\t(1948)" in report
    assert "references-alphabetical\tno" in report
    assert "same-author-same-year-lacks-letter\tyes" in report
    assert "citation-without-entry\tnone" in report
    entry_lines = [
        line for line in report.splitlines() if line.startswith("entry-without-citation\t")
    ]
    assert entry_lines == [
        "entry-without-citation\tZed, A. (2018) 'Later title'.",
        "entry-without-citation\tJones, A. (2019) 'Other'.",
    ]
    assert f"file-fingerprint\t{digest}" in report
    assert "stored-review-fingerprint\tthis path cannot see a stored review" in report
    assert "stored-review-fingerprint\tabsent" not in report
    assert "fingerprint-match\tno" in report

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
    sequence = tmp_path / "versions" / "1"
    output = sequence / "output"
    _save_docx(output / "essay.docx", ["One corridor moved (Smith, 2020)."])
    (sequence / ".drafts").mkdir(parents=True)
    report = citation_report.render(output)
    assert "stored-review-fingerprint\tabsent" in report
    assert "fingerprint-match\tno" in report


def test_a_different_stored_fingerprint_is_shown(workspace):
    essay_id, path = _reviewed_copy(["One corridor moved (Smith, 2020)."])
    stored = citation_report._stored_review_word_hashes(work_dir(essay_id)).pop()
    _save_docx(path, ["One corridor moved (Smith, 2021)."])
    report = citation_report.render(path)
    assert f"file-fingerprint\t{citation_report.file_sha256(path)}" in report
    assert f"stored-review-fingerprint\t{stored}" in report
    assert "stored-review-fingerprint\tabsent" not in report
    assert "fingerprint-match\tno" in report


def test_reference_entries_are_not_reported_as_body_citations(tmp_path):
    """Reference lines are checked against body citations, and loose years are listed."""
    path = tmp_path / "essay.docx"
    _save_docx(
        path,
        [
            "The corridor moved (Smith, 2020) and cited [@S99].",
            "References",
            "Jones, A. (2019) 'Other'.",
            "Smith, J. (2020) 'First title'.",
            "Zed, A. (2018) 'Later title'.",
        ],
    )
    report = citation_report.render(path)
    assert "sighting\t(Smith, 2020)" in report
    assert "sightings\tnone" not in report
    assert not any(line.startswith("reads\t") for line in report.splitlines())
    assert "citation-without-entry\t[@S99]" in report
    entry_lines = [
        line for line in report.splitlines() if line.startswith("entry-without-citation\t")
    ]
    assert entry_lines == [
        "entry-without-citation\tJones, A. (2019) 'Other'.",
        "entry-without-citation\tZed, A. (2018) 'Later title'.",
    ]
    assert "entry-without-citation\tnone" not in report

    no_refs = tmp_path / "no-refs.docx"
    _save_docx(no_refs, ["The corridor moved (Smith, 2020)."])
    no_refs_report = citation_report.render(no_refs)
    assert "sighting\t(Smith, 2020)" in no_refs_report
    assert "sightings\tnone" not in no_refs_report
    assert "references-alphabetical\tabsent" in no_refs_report
    assert "same-author-same-year-lacks-letter\tabsent" in no_refs_report
    assert "entry-without-citation\tabsent" in no_refs_report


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
    sequence = tmp_path / "versions" / "1"
    path = sequence / "output" / "essay.docx"
    _save_docx(path, ["One corridor moved (Smith, 2020)."])
    word = "ab" * 32
    draft = sequence / ".drafts" / "essay_review"
    draft.mkdir(parents=True)
    (draft / "card.json").write_text(
        json.dumps(
            {
                "tool": "essay_review",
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
    assert citation_report._stored_review_word_hashes(sequence) == set()
    report = citation_report.render(path)
    assert word not in report
    assert "stored-review-fingerprint\tabsent" in report
    assert "fingerprint-match\tno" in report


def test_a_sibling_sequence_fingerprint_stays_on_its_own_file(workspace):
    """A module with two sequences reports each Word file from its own sequence."""
    first = open_sequence()
    second = open_sequence()
    sentences = {
        first: "One corridor moved (Smith, 2020).",
        second: "Another corridor moved (Jones, 2019).",
    }
    for essay_id, sentence in sentences.items():
        path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
        _save_docx(path, [sentence])
        digest = citation_report.file_sha256(path)
        state = load_state(essay_id)
        reviews = dict(state.get("reviews") or {})
        reviews["1"] = {"verdict": "FAIL", "word_sha256": digest}
        state["reviews"] = reviews
        save_state(essay_id, state)
        _save_docx(path, [f"{sentence} Revised."])
    own = {
        first: citation_report._stored_review_word_hashes(work_dir(first)).pop(),
        second: citation_report._stored_review_word_hashes(work_dir(second)).pop(),
    }
    report = citation_report.render(essay_dir(ESSAY))
    sections = {
        block.splitlines()[0]: block for block in report.strip().split("\n\n") if block.strip()
    }
    first_section = sections[f"file\tversions/1/output/{first}.docx"]
    second_section = sections[f"file\tversions/2/output/{second}.docx"]
    assert f"stored-review-fingerprint\t{own[first]}" in first_section
    assert own[second] not in first_section
    assert f"stored-review-fingerprint\t{own[second]}" in second_section
    assert own[first] not in second_section
    assert "fingerprint-match\tno" in first_section
    assert "fingerprint-match\tno" in second_section


def _add_citation_field(paragraph, instruction: str, visible: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    paragraph.add_run()._r.append(begin)
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = instruction
    paragraph.add_run()._r.append(instr)
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    paragraph.add_run()._r.append(separate)
    if visible:
        paragraph.add_run(visible)
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    paragraph.add_run()._r.append(end)


def test_loose_years_outside_markers_and_word_fields(tmp_path):
    """Loose bracketed years are printed outside markers and Word citation fields."""
    from essay_writer.word.render import render_word

    markers_only = tmp_path / "markers.md"
    markers_only.write_text(
        "Claim [@S1] and page [@S2, p. 12] plus @S3.\n",
        encoding="utf-8",
    )
    assert "sightings\tnone" in citation_report.render(markers_only)

    loose_md = tmp_path / "loose.md"
    loose_md.write_text(
        "Claim [@S1] in a date (1922) and a typed cite (Smith, 2020).\n",
        encoding="utf-8",
    )
    loose_report = citation_report.render(loose_md)
    assert "sightings\tnone" not in loose_report
    assert "sighting\t(1922)" in loose_report
    assert "sighting\t(Smith, 2020)" in loose_report
    assert not any(
        line.startswith(("reads\t", "blocks\t", "misses\t")) or "looked at" in line
        for line in loose_report.splitlines()
    )

    sources = [
        {
            "source_id": "src-1",
            "short_id": "S1",
            "author": "Ada Smith",
            "year": "2020",
            "title": "Rivers",
        }
    ]
    draft = {
        "title": "Basin Study",
        "sections": [
            {"heading": "Body", "paragraphs": ["Claim [@S1] and a historical note (1922)."]}
        ],
    }
    rendered = tmp_path / "rendered.docx"
    rendered.write_bytes(render_word(draft, sources, {"module": "MOD1004AA"}))
    word_report = citation_report.render(rendered)
    assert "sightings\tnone" not in word_report
    assert "sighting\t(1922)" in word_report
    assert "(Smith, 2020)" not in word_report
    assert "citation-without-entry\tnone" in word_report
    assert "entry-without-citation\tnone" in word_report


def test_uncited_reference_entries_and_disambiguation_letters(tmp_path):
    """Uncited reference lines are listed, and lettered citations match only their own line."""
    from essay_writer.word.render import render_word

    sources = [
        {
            "source_id": "src-1",
            "short_id": "S1",
            "author": "Ada Smith",
            "year": "2020",
            "title": "First",
        },
        {
            "source_id": "src-2",
            "short_id": "S2",
            "author": "Ben Jones",
            "year": "2019",
            "title": "Second",
        },
    ]
    draft = {
        "title": "Basin Study",
        "sections": [{"heading": "Body", "paragraphs": ["One claim [@S1]."]}],
    }
    rendered = tmp_path / "extra-ref.docx"
    rendered.write_bytes(render_word(draft, sources, {"module": "MOD1004AA"}))
    doc = Document(str(rendered))
    doc.add_paragraph("Ben Jones (2019) Second.")
    doc.save(rendered)

    report = citation_report.render(rendered)
    assert "entry-without-citation\tBen Jones (2019) Second." in report
    assert "entry-without-citation\tnone" not in report
    assert "citation-without-entry\tnone" in report

    lettered = tmp_path / "lettered.docx"
    _save_docx(
        lettered,
        [
            "Only one work is cited (Smith, 2020a).",
            "References",
            "Smith, J. (2020a) 'Apples'.",
            "Smith, J. (2020b) 'Bananas'.",
        ],
    )
    lettered_report = citation_report.render(lettered)
    assert [
        line for line in lettered_report.splitlines() if line.startswith("entry-without-citation\t")
    ] == ["entry-without-citation\tSmith, J. (2020b) 'Bananas'."]


def test_word_citation_fields_check_hidden_ids_against_references_and_sources(tmp_path):
    """Word citation fields report hidden ids that match no reference entry."""
    standalone = tmp_path / "standalone.docx"
    doc = Document()
    para = doc.add_paragraph("First ")
    _add_citation_field(para, ' CITATION "src-smith" \\p "" ', "(Smith, 2020)")
    para.add_run(" and missing ")
    _add_citation_field(para, ' CITATION "src-ghost" \\p "" ', "(Ghost, 2021)")
    para.add_run(" and multi ")
    _add_citation_field(
        para,
        ' CITATION "src-smith" \\p "" \\m "src-missing" \\p "" ',
        "(Smith, 2020; Missing, 2022)",
    )
    para.add_run(".")
    doc.add_paragraph("References")
    doc.add_paragraph("Smith, J. (2020) 'First study'.")
    doc.save(standalone)

    standalone_report = citation_report.render(standalone)
    assert "citation-without-entry\tsrc-ghost" in standalone_report
    assert "citation-without-entry\tsrc-missing" in standalone_report
    assert "citation-without-entry\tsrc-smith" not in standalone_report
    assert "entry-without-citation\tnone" in standalone_report

    no_refs = tmp_path / "no-refs-field.docx"
    doc_no_refs = Document()
    p_no_refs = doc_no_refs.add_paragraph("Claim ")
    _add_citation_field(p_no_refs, ' CITATION "src-ghost" \\p "" ', "(Ghost, 2021)")
    doc_no_refs.save(no_refs)
    no_refs_report = citation_report.render(no_refs)
    assert "citation-without-entry\tsrc-ghost" in no_refs_report
    assert "entry-without-citation\tabsent" in no_refs_report

    sequence = tmp_path / "versions" / "1"
    (sequence / ".drafts").mkdir(parents=True)
    (sequence / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "source_id": "src-smith",
                        "short_id": "S1",
                        "author": "Jane Smith",
                        "year": "2020",
                        "title": "First study",
                    },
                    {
                        "source_id": "src-jones",
                        "short_id": "S2",
                        "author": "Alan Jones",
                        "year": "2019",
                        "title": "Second study",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    seq_docx = sequence / "output" / "essay.docx"
    seq_docx.parent.mkdir(parents=True)
    seq_doc = Document()
    seq_para = seq_doc.add_paragraph("Fake visible ")
    _add_citation_field(seq_para, ' CITATION "S99" \\p "" ', "(Smith, 2020)")
    seq_para.add_run(" and unprinted entry ")
    _add_citation_field(seq_para, ' CITATION "S2" \\p "" ', "(Jones, 2019)")
    seq_para.add_run(".")
    seq_doc.add_paragraph("References")
    seq_doc.add_paragraph("Jane Smith (2020) First study.")
    seq_doc.save(seq_docx)

    seq_report = citation_report.render(seq_docx)
    assert "citation-without-entry\tS99" in seq_report
    assert "citation-without-entry\tS2" in seq_report
    assert "entry-without-citation\tJane Smith (2020) First study." in seq_report

    matched_docx = sequence / "output" / "matched.docx"
    matched_doc = Document()
    matched_para = matched_doc.add_paragraph("Matched field ")
    _add_citation_field(matched_para, ' CITATION "S1" \\p "" ', "(Smith, 2020)")
    matched_para.add_run(".")
    matched_doc.add_paragraph("References")
    matched_doc.add_paragraph("Jane Smith (2020) First study.")
    matched_doc.save(matched_docx)

    matched_report = citation_report.render(matched_docx)
    assert "citation-without-entry\tnone" in matched_report
    assert "entry-without-citation\tnone" in matched_report


def test_stored_word_hashes_read_from_sequence_db_readonly_and_legacy_state_json(tmp_path):
    """sequence.db compiled provenance hashes are read without mutating the folder; legacy state.json still works."""
    from essay_writer.store.sequence_db import SequenceStore

    seq_dir = tmp_path / "URB7090" / "versions" / "1"
    seq_dir.mkdir(parents=True)
    docx_path = seq_dir / "URB7090-final.docx"
    _save_docx(
        docx_path,
        [
            "Transit rebates lowered fares (Smith, 2020).",
            "References",
            "Smith, J. (2020) 'Transit rebates'.",
        ],
    )
    digest = citation_report.file_sha256(docx_path)

    db_path = seq_dir / "sequence.db"
    store = SequenceStore("URB7090-1", db_path=db_path)
    store.initialize()
    store.append_provenance(
        "compiled",
        actor="system",
        summary="Compiled final deliverables for URB7090",
        details={"docx_sha256": digest, "docx_file": docx_path.name},
    )
    lock_file = seq_dir / ".sequence.db.lock"
    if lock_file.exists():
        lock_file.unlink()

    before = _snapshot(seq_dir)
    hashes = citation_report._stored_review_word_hashes(seq_dir)
    assert hashes == {digest}
    report = citation_report.render(docx_path)
    assert f"stored-review-fingerprint\t{digest}" in report
    assert "fingerprint-match\tyes" in report
    assert not lock_file.exists()
    assert _snapshot(seq_dir) == before

    # Legacy folder without sequence.db continues to read state.json and never creates sequence.db.
    legacy_dir = tmp_path / "URB7091" / "versions" / "1"
    legacy_dir.mkdir(parents=True)
    legacy_docx = legacy_dir / "essay.docx"
    _save_docx(legacy_docx, ["Transit rebates lowered fares (Smith, 2020)."])
    legacy_digest = citation_report.file_sha256(legacy_docx)
    (legacy_dir / "state.json").write_text(
        json.dumps({"reviews": {"1": {"verdict": "PASS", "word_sha256": legacy_digest}}}),
        encoding="utf-8",
    )
    before_legacy = _snapshot(legacy_dir)
    assert citation_report._stored_review_word_hashes(legacy_dir) == {legacy_digest}
    assert not (legacy_dir / "sequence.db").exists()
    assert _snapshot(legacy_dir) == before_legacy
