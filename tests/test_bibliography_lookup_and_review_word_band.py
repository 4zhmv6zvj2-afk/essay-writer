"""Tests for PDF lookup backfill in bibliography_sources and cover stripping in _body_for_word_band."""

from __future__ import annotations

import json

from essay_writer.install.setup import essay_setup
from essay_writer.research.saved_sources import load_citation_list
from essay_writer.word.essay_draft import bibliography_sources, ship_4b
from essay_writer.word.review import _body_for_word_band
from essay_writer.workspace.intake import essay_intake
from essay_writer.workspace.paths import bind_workspace_root
from essay_writer.workspace.projects import essay_sequence_new


def test_bibliography_sources_fills_author_and_year_from_pdf_files(monkeypatch, tmp_path):
    try:
        run = tmp_path / "run"
        run.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(
            "essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud"
        )
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(run))
        loose = run / "loose"
        loose.mkdir(parents=True, exist_ok=True)
        (loose / "brief.md").write_text(
            "Module: TEST1001AA\n"
            "Assessment: essay, 2000 words (plus or minus 10%).\n"
            "Question: Whose interests count?\n",
            encoding="utf-8",
        )
        essay_setup(
            step="preview",
            app_path=str(run),
            kb1_path=str(run / "KB1"),
            acknowledge_skipped_searches=True,
        )
        essay_setup(
            step="save",
            app_path=str(run),
            kb1_path=str(run / "KB1"),
            acknowledge_skipped_searches=True,
        )
        essay_intake("brief.md", step="preview", module="TEST1001AA", create=True)
        essay_intake("brief.md", step="save", module="TEST1001AA", create=True)
        ver_prev = essay_sequence_new("TEST1001AA", step="preview")
        seq = essay_sequence_new(
            "TEST1001AA", step="save", previewFingerprint=ver_prev["previewFingerprint"]
        )["essay_id"]

        pdf_rel = "uploads/TEST1001AA/10.1000_example.pdf"
        pdf_path = run / pdf_rel
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4\n%fake\n")

        work = run / "Essay-writer" / "TEST1001AA" / "versions" / "1"
        (work / "download-run.json").write_text(
            json.dumps(
                {
                    "papers": [
                        {
                            "url": "https://example.org/paper.pdf",
                            "path": pdf_rel,
                            "bucket": "paper",
                            "doi": "10.1000/example",
                            "title": "Long Water Governance Paper Title That Inflates Word Count",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (work / "search-results.json").write_text(
            json.dumps(
                {
                    "pdf_files": [
                        {
                            "locator": pdf_rel,
                            "author": "Jane Doe and John Smith",
                            "year": "2021",
                            "title": "Long Water Governance Paper Title That Inflates Word Count",
                            "doi": "10.1000/example",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

        rows = bibliography_sources(seq)
        assert len(rows) == 1
        assert rows[0]["author"] == "Jane Doe and John Smith"
        assert rows[0]["year"] == "2021"

        ship_4b(seq, rows, None)
        listed = load_citation_list(seq)["entries"]
        assert len(listed) == 1
        assert listed[0]["author"] == "Jane Doe and John Smith"
        assert listed[0]["year"] == "2021"
        assert len(listed[0]["authors"]) == 2
        assert listed[0]["in_text"] == "(Doe and Smith, 2021)"
    finally:
        bind_workspace_root(None)


def test_body_for_word_band_strips_cover_title_before_word_count():
    opened_with_cover = (
        "How can a named supply chain integrate sustainability for competitive advantage\n"
        "Word count: 4388\n"
        "SYN6004AA-1\n"
        "First paragraph of the body text.\n"
        "Second paragraph with detail.\n"
        "References\n"
        "Doe, J. (2021) Reference line.\n"
    )
    assert _body_for_word_band(opened_with_cover) == (
        "SYN6004AA-1\nFirst paragraph of the body text.\nSecond paragraph with detail."
    )

    body_only = "First paragraph without cover.\nSecond paragraph.\nReferences\nRef line.\n"
    assert _body_for_word_band(body_only) == ("First paragraph without cover.\nSecond paragraph.")
