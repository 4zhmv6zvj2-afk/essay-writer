"""Regression tests for Stage 9/10 citation consistency, corporate authors, cover/layout, debug preview, and validation."""

from __future__ import annotations

import io
import json
from pathlib import Path

from docx import Document

from essay_writer.brief.brief_checks import brief_contradictions
from essay_writer.brief.cover_spec import custom_cover_value, layout_spec, title_page_spec
from essay_writer.citations.harvard import HarvardCatalog, ReferenceDocument
from essay_writer.diagnostics import operator_event
from essay_writer.research.sources import is_organisation_name, structured_authors
from essay_writer.server import HANDLERS
from essay_writer.word.draft_from_review import stored_critical_reviews
from essay_writer.word.draft_record import prepare_draft
from essay_writer.word.reference_gates import check_writer_references
from essay_writer.word.validate import pack_assignment_text
from essay_writer.word.word import render_word
from essay_writer.workspace.paths import essay_dir, uploads_dir, work_dir


def in_text(markers: list[dict], sources: list[dict]) -> str:
    return HarvardCatalog.from_sources(sources).cite(markers)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [
        entry.text
        for entry in HarvardCatalog.from_sources(sources, cited_ids=cited_ids).reference_entries()
    ]


def test_unicode_hyphen_given_names_match_between_writer_and_checker() -> None:
    wen_author = (
        "Yizhuo Wen and Emily C. O’Donnell and Lulu Song and Tengwen Long "
        "and José Lobo and Wei‐Qiang Chen and Faith Ka Shun Chan"
    )
    source = {
        "source_id": "doi:10.1016/j.landurbplan.2026.105665",
        "short_id": "S1",
        "author": wen_author,
        "authors": structured_authors(wen_author),
        "year": "2026",
        "title": "Urban metabolism as a pathway to advance Nature-based Solutions",
        "container": "Landscape and Urban Planning",
        "volume": "272",
        "article_number": "105665",
        "doi": "10.1016/j.landurbplan.2026.105665",
    }
    catalog = HarvardCatalog.from_sources(
        [source], cited_ids=["doi:10.1016/j.landurbplan.2026.105665"]
    )
    entries = catalog.reference_entries()
    rendered = entries[0].text
    assert "Chen, W.-Q." in rendered
    assert catalog.verify(ReferenceDocument.from_entries(entries)).ok is True

    draft = {
        "title": "Urban Metabolism",
        "sections": [{"heading": "Body", "paragraphs": ["Metabolic diagnostics help [@S1]."]}],
    }
    docx_bytes = render_word(draft, [source], {"module_code": "ENV5004AA"})
    doc = Document(io.BytesIO(docx_bytes))
    assert any("Chen, W.-Q." in p.text for p in doc.paragraphs)


def test_corporate_author_world_bank_not_split_as_person() -> None:
    assert is_organisation_name("World Bank") is True
    assert is_organisation_name("World Health Organization") is True
    assert is_organisation_name("Jane Smith") is False
    assert is_organisation_name("Charles Madden Brackenbury") is False

    authors = structured_authors("World Bank")
    assert authors == [{"organisation": "World Bank"}]

    source = {
        "source_id": "doi:10.1596/36507",
        "short_id": "S1",
        "author": "World Bank",
        "authors": authors,
        "year": "2021",
        "title": "A Catalogue of Nature-Based Solutions for Urban Resilience",
        "container": "World Bank, Washington, DC eBooks",
        "doi": "10.1596/36507",
    }
    assert in_text([{"source_id": "doi:10.1596/36507", "form": "parenthetical"}], [source]) == (
        "(World Bank, 2021)"
    )
    catalog = HarvardCatalog.from_sources([source], cited_ids=["doi:10.1596/36507"])
    entries = catalog.reference_entries()
    ref = entries[0].text
    assert ref.startswith("World Bank (2021)")
    assert "Bank, W." not in ref
    assert catalog.verify(ReferenceDocument.from_entries(entries)).ok is True


def _minimal_pdf(pages: list[str]) -> bytes:
    """Minimal valid uncompressed PDF with one text stream per page."""
    objects: list[bytes] = []
    kids: list[str] = []
    # 1: Catalog, 2: Pages, 3: Font
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(b"")  # placeholder for 2 0 obj
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    next_id = 4
    for text in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        kids.append(f"{page_id} 0 R")
        lines = [
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            for line in text.splitlines()
        ]
        stream = "BT /F1 12 Tf 72 720 Td " + " T* ".join(f"({line}) Tj" for line in lines) + " ET"
        stream_bytes = stream.encode("latin-1")
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode(
                "latin-1"
            )
        )
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )
    objects[1] = (
        f"2 0 obj\n<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>\nendobj\n".encode(
            "latin-1"
        )
    )
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(out)


def test_isolated_four_digit_article_number_promoted_for_opened_pdf(
    workspace, tmp_path: Path
) -> None:
    up = uploads_dir("ENV5004AA")
    up.mkdir(parents=True, exist_ok=True)
    pdf_path = up / "article7108.pdf"
    pdf_path.write_bytes(
        _minimal_pdf(
            [
                "Nature Communications 2024\nGreen spaces provide urban cooling.\n1",
                "Methods and results continue.\n2",
            ]
        )
    )
    source = {
        "source_id": "doi:10.1038/s41467-024-51355-0",
        "short_id": "S1",
        "locator": "uploads/ENV5004AA/article7108.pdf",
        "author": "Yuxiang Li and Chi Xu",
        "authors": structured_authors("Yuxiang Li and Chi Xu"),
        "year": "2024",
        "title": "Green spaces provide urban cooling",
        "container": "Nature Communications",
        "volume": "15",
        "issue": "1",
        "pages": "7108",
        "doi": "10.1038/s41467-024-51355-0",
    }
    sources_path = work_dir("ENV5004AA-1") / "sources.json"
    sources_path.parent.mkdir(parents=True, exist_ok=True)
    sources_path.write_text(
        json.dumps({"written": True, "entries": [source]}, indent=2),
        encoding="utf-8",
    )
    draft = {
        "title": "Urban Cooling",
        "sections": [{"heading": "Body", "paragraphs": ["Green spaces cool cities [@S1]."]}],
    }
    prepared = prepare_draft(draft, essay_id="ENV5004AA-1").require_renderable()
    opened = prepared.sources[0]
    assert opened.get("pages") is None
    assert opened.get("article_number") == "7108"
    assert opened.get("year") == "2024"

    docx_path = tmp_path / "out.docx"
    docx_path.write_bytes(render_word(draft, list(prepared.sources), {"module_code": "ENV5004AA"}))
    blocked = check_writer_references("ENV5004AA-1", docx_path, sources=[source])
    assert blocked is None, blocked


def test_debug_preview_does_not_create_phantom_sequence_folder(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    folder = essay_dir("ENV5004AA")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: essay\nQuestion: How do urban trees mitigate heat?\n",
        encoding="utf-8",
    )

    prev = HANDLERS["essay_version_new"]("ENV5004AA", step="preview")
    assert prev["ok"] is True
    seq_id = str(prev["essay_id"])
    operator_event.emit(
        {
            "t": "",
            "tool": "essay_version_new",
            "phase": "preview",
            "essay_id": seq_id,
            "ok": True,
        }
    )
    assert not work_dir(seq_id).exists()

    saved = HANDLERS["essay_version_new"](
        "ENV5004AA", step="save", previewFingerprint=prev["previewFingerprint"]
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True


def test_brief_layout_cover_and_rubric_percentage_contradiction() -> None:
    brief = (
        "Programme: MSc Environmental Policy\n"
        "Weighting: 50% of module mark.\n"
        "Formatting: Arial 12pt, 1.5 line spacing, justified text, page numbers in the lower right corner. "
        "Cover page must include the title, programme, module code, and word count. "
        "Do not include your name or student number.\n"
        "| Criterion | Fail (<50%) | Distinction (70–100%) |\n"
    )
    assert layout_spec(brief) == {"page_number": "right", "justify": True}
    tp = title_page_spec(brief)
    assert tp["registration"] is False
    assert "registration" not in tp["fields"]
    assert tp["name"] == "forbidden"
    assert "module_code" in tp["fields"]
    assert "word_count" in tp["fields"]

    assert brief_contradictions(brief) == []
    assert brief_contradictions("Worth 50% of the module and also 100% of the module.") == [
        "The brief states both 50% and 100%."
    ]

    pack = {"title": "Urban Heat", "programme": "MSc Environmental Policy", "target_band": "70–100"}
    assert custom_cover_value("Title", pack) == "Urban Heat"
    assert custom_cover_value("Programme", pack) == "MSc Environmental Policy"
    assert "70–100" in pack_assignment_text(pack)


def test_stored_critical_reviews_recovers_canonical_source_id(workspace) -> None:
    rev_dir = work_dir("ENV5004AA-1") / "output" / "reviews"
    rev_dir.mkdir(parents=True, exist_ok=True)
    (rev_dir / "doi-10.3390-su16124955.md").write_text(
        "# Critical Review\nBody.\n", encoding="utf-8"
    )
    (rev_dir / "doi-10.3390-su16124955.record.json").write_text(
        json.dumps({"source_id": "doi:10.3390/su16124955"}),
        encoding="utf-8",
    )
    rows = stored_critical_reviews("ENV5004AA-1")
    assert len(rows) == 1
    assert rows[0]["paper_id"] == "doi:10.3390/su16124955"
