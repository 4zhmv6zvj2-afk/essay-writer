"""Tests for PDF lookup backfill in abstract_lookup_fields and citation persistence in ship_4b."""

from __future__ import annotations

import json

from helpers import open_sequence

from essay_writer.install.setup import essay_setup
from essay_writer.research.saved_sources import abstract_lookup_fields, load_citation_list
from essay_writer.word.essay_draft import ship_4b
from essay_writer.workspace.paths import bind_workspace_root, essay_dir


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
        mod_dir = essay_dir("TEST1001AA")
        mod_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "brief.md").write_text(
            "Module: TEST1001AA\n"
            "Assessment: essay, 2000 words (plus or minus 10%).\n"
            "Question: Whose interests count?\n",
            encoding="utf-8",
        )
        seq = open_sequence("TEST1001AA")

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

        backfilled = abstract_lookup_fields(seq, pdf_rel)
        assert backfilled["author"] == "Jane Doe and John Smith"
        assert backfilled["year"] == "2021"

        rows = [
            {
                "id": "Long Water Governance Paper Title That Inflates Word Count",
                "title": "Long Water Governance Paper Title That Inflates Word Count",
                "doi": "10.1000/example",
                "url": "https://example.org/paper.pdf",
                "path": pdf_rel,
                "locator": pdf_rel,
                **backfilled,
            }
        ]
        ship_4b(seq, rows, None)
        listed = load_citation_list(seq)["entries"]
        assert len(listed) == 1
        assert listed[0]["author"] == "Jane Doe and John Smith"
        assert listed[0]["year"] == "2021"
        assert len(listed[0]["authors"]) == 2
        assert listed[0]["in_text"] == "(Doe and Smith, 2021)"
    finally:
        bind_workspace_root(None)
