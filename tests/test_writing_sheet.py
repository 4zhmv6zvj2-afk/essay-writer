"""Unit tests for the 1-page Microsoft Word writing-sheet generator and extractor."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from helpers import open_sequence
from openxml_audit import OpenXmlValidator

from essay_writer.word.docx_primitives import MAX_DOCX_FILE_BYTES, open_docx_safe
from essay_writer.word.writing_sheet import (
    DRAFT_LABEL,
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    WRITING_SHEET_NAME,
    build_writing_sheet,
    essay_writing_sheet,
    extract_writing_sheet,
    write_writing_sheet,
    writing_sheet_to_outline_markdown,
)
from essay_writer.workspace.durable import RepoSaveRefused, repo_root
from essay_writer.workspace.paths import work_dir


def _essay_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Introduction",
            "word_target": 200,
            "bullets": [
                "Define urban heat islands and why municipal policy matters.",
                "State thesis: cool roofs and tree canopy work best together.",
            ],
            "facts": ['"Urban canopy reduced peak street temperature by 2.4 C" (@S1).'],
            "sources": ["S1", "@S2"],
        },
        {
            "heading": "Reflective roof mandates",
            "word_target": "350 words",
            "bullets": [
                "Compare municipal retrofit costs against cooling energy savings.",
                "Note limits in older winter-heating climates.",
            ],
            "facts": ["Commercial flat roofs cut summer cooling loads by 18% (@S2)."],
            "sources": ["@S2", "@S3"],
        },
        {
            "heading": "Street tree canopy expansion",
            "word_target": 350,
            "bullets": [
                "Weigh long-term shade benefits against maintenance budgets.",
                "Discuss unequal distribution across lower-income wards.",
            ],
            "facts": ["Maintenance funding often lapses after year three (@S4)."],
            "sources": ["@S1", "@S4"],
        },
        {
            "heading": "Policy integration and funding",
            "word_target": 300,
            "bullets": [
                "Show how zoning incentives pair private roofs with public street planting.",
            ],
            "facts": ["Joint municipal grants raised uptake by 31% (@S5)."],
            "sources": ["@S5"],
        },
        {
            "heading": "Conclusion",
            "word_target": 150,
            "bullets": [
                "Synthesize the trade-offs without adding new evidence.",
            ],
            "sources": ["@S1", "@S5"],
        },
    ]


def _report_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "1. Executive Summary",
            "word_target": 150,
            "bullets": ["Summarise the operational audit scope and core recommendation."],
            "sources": ["@S1"],
        },
        {
            "heading": "2. Supply Chain Bottlenecks",
            "word_target": 400,
            "bullets": ["Identify port customs delays and safety-stock gaps."],
            "facts": ["Average customs clearance rose from 18 to 41 hours (@S2)."],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "3. Recommendations",
            "word_target": 300,
            "bullets": ["Propose dual-sourcing and regional buffer hubs."],
            "sources": ["@S3"],
        },
        {
            "heading": "4. Conclusion",
            "word_target": 120,
            "bullets": ["Restate implementation priorities and review window."],
            "sources": ["@S2", "@S3"],
        },
    ]


def _simulate_student_draft(
    raw_docx: bytes,
    drafts_by_heading: dict[str, list[str]],
    *,
    delete_draft_label_for: set[str] | None = None,
    inline_label_for: set[str] | None = None,
    clear_placeholder_for: set[str] | None = None,
    delete_guide_end_for: set[str] | None = None,
) -> bytes:
    """Edit a generated writing sheet in python-docx the way a student types or dictates."""
    delete_label = delete_draft_label_for or set()
    inline_label = inline_label_for or set()
    clear_placeholder = clear_placeholder_for or set()
    delete_guide_end = delete_guide_end_for or set()

    doc = Document(io.BytesIO(raw_docx))
    current_heading = ""
    paragraphs = list(doc.paragraphs)
    for para in paragraphs:
        style_name = para.style.name if para.style is not None else ""
        text = para.text.strip()
        if style_name == "Heading 1":
            current_heading = text
            continue
        if text == GUIDE_END_MARKER and current_heading in delete_guide_end:
            para._element.getparent().remove(para._element)
            continue
        if text == DRAFT_LABEL:
            if current_heading in delete_label:
                para._element.getparent().remove(para._element)
            elif current_heading in inline_label and drafts_by_heading.get(current_heading):
                para.text = f"{DRAFT_LABEL} {drafts_by_heading[current_heading][0]}"
            continue
        if text == DRAFT_PLACEHOLDER:
            if current_heading in clear_placeholder:
                para.text = ""
                continue
            student_paras = drafts_by_heading.get(current_heading)
            if not student_paras:
                continue
            start_idx = 1 if current_heading in inline_label else 0
            remaining = student_paras[start_idx:]
            if not remaining:
                para._element.getparent().remove(para._element)
                continue
            para.text = remaining[0]
            anchor = para._element
            for extra in remaining[1:]:
                new_p = doc.add_paragraph(extra)
                anchor.addnext(new_p._element)
                anchor = new_p._element
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_build_writing_sheet_structure_styling_and_ooxml_validity(tmp_path: Path) -> None:
    """Generated writing sheet has Dictate note, shaded italic guides, draft slots, and valid OOXML."""
    assert WRITING_SHEET_NAME == "writing-sheet.docx"
    data = build_writing_sheet(
        title="Urban Heat Mitigation Strategies",
        sections=_essay_sections(),
        word_target="1,350 words",
        voice_hint="Plain, direct academic sentences in your own words.",
    )
    out_path = tmp_path / WRITING_SHEET_NAME
    out_path.write_bytes(data)

    with zipfile.ZipFile(out_path) as zf:
        assert not any("stylesWithEffects" in name for name in zf.namelist())
    validation = OpenXmlValidator().validate(str(out_path))
    assert validation.is_valid, [str(err) for err in validation.errors]

    doc = open_docx_safe(out_path)
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Dictate" in full_text
    assert "1,350 words" in full_text
    assert "Plain, direct academic sentences in your own words." in full_text
    assert "@S1" in full_text
    assert "@S5" in full_text

    headings = [p.text.strip() for p in doc.paragraphs if p.style and p.style.name == "Heading 1"]
    assert headings == [
        "Introduction",
        "Reflective roof mandates",
        "Street tree canopy expansion",
        "Policy integration and funding",
        "Conclusion",
    ]

    guide_starts = [p for p in doc.paragraphs if p.text.strip() == GUIDE_START_MARKER]
    guide_ends = [p for p in doc.paragraphs if p.text.strip() == GUIDE_END_MARKER]
    draft_labels = [p for p in doc.paragraphs if p.text.strip() == DRAFT_LABEL]
    placeholders = [p for p in doc.paragraphs if p.text.strip() == DRAFT_PLACEHOLDER]
    assert len(guide_starts) == 5
    assert len(guide_ends) == 5
    assert len(draft_labels) == 5
    assert len(placeholders) == 5

    # Every guide marker paragraph carries OOXML shading and italic styling.
    for para in guide_starts:
        p_pr = para._p.find(qn("w:pPr"))
        assert p_pr is not None
        assert p_pr.find(qn("w:shd")) is not None
        assert any(run.italic for run in para.runs)


def test_essay_round_trip_strips_guides_and_preserves_student_prose() -> None:
    """Essay round-trip strips all guides/placeholders and preserves exact paragraphs and word counts."""
    sections = _essay_sections()
    raw = build_writing_sheet(
        title="Urban Heat Mitigation Strategies",
        sections=sections,
        word_target="1,350 words",
    )
    drafts = {
        "Introduction": [
            "Cities warm faster than surrounding farmland because asphalt holds heat overnight.",
            "This essay argues that cool roofs and street trees work best when funded together.",
        ],
        "Reflective roof mandates": [
            "Reflective membranes lower summer peak demand quickly on wide commercial buildings.",
        ],
        "Street tree canopy expansion": [
            "Street trees cool sidewalks directly, yet young saplings often fail without watering budgets.",
            "Lower-income wards still receive fewer new plantings than wealthy districts.",
        ],
        "Policy integration and funding": [
            "Pairing zoning rebates with multi-year maintenance grants closes both gaps.",
        ],
        "Conclusion": [
            "Combined roof and canopy programmes deliver faster and fairer urban cooling.",
        ],
    }
    edited = _simulate_student_draft(raw, drafts)
    extracted = extract_writing_sheet(edited)

    assert extracted["title"] == "Urban Heat Mitigation Strategies"
    assert extracted["empty_sections"] == []
    assert [s["heading"] for s in extracted["sections"]] == [s["heading"] for s in sections]

    expected_total = 0
    for sec in extracted["sections"]:
        expected_paras = drafts[sec["heading"]]
        expected_words = sum(len(p.split()) for p in expected_paras)
        expected_total += expected_words
        assert sec["paragraphs"] == expected_paras
        assert sec["words"] == expected_words
    assert extracted["total_words"] == expected_total

    # Guide text and boilerplate never leak into extracted output or markdown.
    md = extracted["markdown"]
    assert md == writing_sheet_to_outline_markdown(extracted)
    for forbidden in (
        GUIDE_START_MARKER,
        GUIDE_END_MARKER,
        DRAFT_LABEL,
        DRAFT_PLACEHOLDER,
        "Define urban heat islands",
        "Commercial flat roofs cut summer cooling loads",
        "Dictate",
    ):
        assert forbidden not in md


def test_report_round_trip_and_outline_primary_compatibility(workspace: Path) -> None:
    """Headed report extracts cleanly and parses through essay_writer.brief.outline_primary."""
    essay_id = "RPT2001AA"
    raw = build_writing_sheet(
        title="Regional Logistics Audit Report",
        sections=_report_sections(),
        word_target="970 words",
    )
    drafts = {
        "1. Executive Summary": [
            "This report reviews port clearance delays across three regional depots.",
        ],
        "2. Supply Chain Bottlenecks": [
            "Customs queues doubled after new inspection forms were introduced.",
            "Regional warehouses lacked buffer inventory to absorb two-day delays.",
        ],
        "3. Recommendations": [
            "Management should split volume across two ports and hold five days of buffer stock.",
        ],
        "4. Conclusion": [
            "Acting on both recommendations before Q3 lowers stockout risk.",
        ],
    }
    edited = _simulate_student_draft(raw, drafts)
    extracted = extract_writing_sheet(edited)

    assert extracted["title"] == "Regional Logistics Audit Report"
    assert extracted["empty_sections"] == []
    assert [s["heading"] for s in extracted["sections"]] == [
        "1. Executive Summary",
        "2. Supply Chain Bottlenecks",
        "3. Recommendations",
        "4. Conclusion",
    ]

    md = writing_sheet_to_outline_markdown(extracted)
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "student-outline.md").write_text(md, encoding="utf-8")

    for heading in (
        "1. Executive Summary",
        "2. Supply Chain Bottlenecks",
        "3. Recommendations",
        "4. Conclusion",
    ):
        assert f"## {heading}" in md
    for paras in drafts.values():
        for para in paras:
            assert para in md


def test_resilience_when_draft_label_deleted_or_typed_inline_or_guide_end_removed() -> None:
    """Prose is captured even when the student deletes Your draft:, types on it, or drops End guide."""
    raw = build_writing_sheet(
        title="Resilience Test Essay",
        sections=_essay_sections()[:3],
    )
    drafts = {
        "Introduction": [
            "Student deleted the draft label completely and dictated straight under the guide.",
        ],
        "Reflective roof mandates": [
            "Student clicked right after the colon on the label line.",
            "Second paragraph follows normally underneath.",
        ],
        "Street tree canopy expansion": [
            "Student deleted the end-guide marker line but kept the draft label.",
        ],
    }
    edited = _simulate_student_draft(
        raw,
        drafts,
        delete_draft_label_for={"Introduction"},
        inline_label_for={"Reflective roof mandates"},
        delete_guide_end_for={"Street tree canopy expansion"},
    )
    extracted = extract_writing_sheet(edited)

    assert extracted["empty_sections"] == []
    by_heading = {s["heading"]: s["paragraphs"] for s in extracted["sections"]}
    assert by_heading["Introduction"] == drafts["Introduction"]
    assert by_heading["Reflective roof mandates"] == drafts["Reflective roof mandates"]
    assert by_heading["Street tree canopy expansion"] == drafts["Street tree canopy expansion"]


def test_negative_context_guards_preserve_student_prose_with_marker_words() -> None:
    """Student prose mentioning guide, draft, dictate, mid-sentence Your draft:, or @S1 stays intact."""
    raw = build_writing_sheet(
        title="Negative Context Guard Essay",
        sections=_essay_sections()[:2],
    )
    drafts = {
        "Introduction": [
            "A local policy guide cannot dictate how residents maintain private rooftops.",
            'The reviewer wrote "Your draft: check the baseline year" in the margin of the draft.',
            "Earlier field measurements in @S1 confirm that shade cools streets faster than paint.",
        ],
        "Reflective roof mandates": [
            "Draft regulations should guide landlords rather than dictate one brand of coating [@S2].",
        ],
    }
    edited = _simulate_student_draft(raw, drafts)
    extracted = extract_writing_sheet(edited)

    assert extracted["empty_sections"] == []
    by_heading = {s["heading"]: s["paragraphs"] for s in extracted["sections"]}
    assert by_heading["Introduction"] == drafts["Introduction"]
    assert by_heading["Reflective roof mandates"] == drafts["Reflective roof mandates"]


def test_empty_section_detection_for_untouched_placeholder_and_blank_slot() -> None:
    """Sections left with untouched placeholders or cleared blank slots appear in empty_sections."""
    raw = build_writing_sheet(
        title="Partial Draft Essay",
        sections=_essay_sections()[:4],
    )
    drafts = {
        "Introduction": ["Only the introduction and policy section have student prose so far."],
        "Policy integration and funding": ["Municipal matching grants simplify landlord uptake."],
    }
    # Reflective roof mandates: untouched placeholder; Street tree canopy expansion: cleared blank.
    edited = _simulate_student_draft(
        raw,
        drafts,
        clear_placeholder_for={"Street tree canopy expansion"},
    )
    extracted = extract_writing_sheet(edited)

    assert extracted["empty_sections"] == [
        "Reflective roof mandates",
        "Street tree canopy expansion",
    ]
    by_heading = {s["heading"]: s for s in extracted["sections"]}
    assert by_heading["Reflective roof mandates"]["paragraphs"] == []
    assert by_heading["Reflective roof mandates"]["words"] == 0
    assert by_heading["Street tree canopy expansion"]["paragraphs"] == []
    assert by_heading["Street tree canopy expansion"]["words"] == 0
    assert by_heading["Introduction"]["words"] == 11
    assert by_heading["Policy integration and funding"]["words"] == 6
    assert extracted["total_words"] == 17


def test_write_writing_sheet_atomic_path_and_repo_write_refusal(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """write_writing_sheet writes to work_dir(essay_id)/writing-sheet.docx and refuses repo writes."""
    essay_id = "MOD1004AA-1"
    written = write_writing_sheet(
        essay_id,
        title="Coastal Flood Finance",
        sections=_essay_sections()[:2],
        word_target="550 words",
    )
    assert written == work_dir(essay_id) / WRITING_SHEET_NAME
    assert written.is_file()
    extracted = extract_writing_sheet(written)
    assert extracted["title"] == "Coastal Flood Finance"
    assert extracted["empty_sections"] == ["Introduction", "Reflective roof mandates"]

    # Refuse writing inside the code checkout.
    monkeypatch.setattr(
        "essay_writer.word.writing_sheet.work_dir",
        lambda _essay_id: repo_root() / "src",
    )
    with pytest.raises(RepoSaveRefused):
        write_writing_sheet(
            essay_id,
            title="Blocked Repo Save",
            sections=_essay_sections()[:1],
        )


def test_write_writing_sheet_refuses_destination_symlink(workspace: Path, tmp_path: Path) -> None:
    """write_writing_sheet refuses when destination writing-sheet.docx is a symlink."""
    essay_id = "MOD1004AA-2"
    folder = work_dir(essay_id)
    folder.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.docx"
    outside.write_bytes(b"original")
    dest = folder / WRITING_SHEET_NAME
    dest.symlink_to(outside)

    with pytest.raises(ValueError, match="symlink"):
        write_writing_sheet(
            essay_id,
            title="Symlink Target Test",
            sections=_essay_sections()[:1],
        )
    assert outside.read_bytes() == b"original"


def test_security_refuses_symlinks_oversized_and_corrupt_archives(tmp_path: Path) -> None:
    """extract_writing_sheet refuses symlinks, oversized bytes, zip bombs, and corrupt files."""
    valid_bytes = build_writing_sheet(
        title="Security Check",
        sections=_essay_sections()[:1],
    )
    real_docx = tmp_path / "real.docx"
    real_docx.write_bytes(valid_bytes)
    link_docx = tmp_path / "link.docx"
    link_docx.symlink_to(real_docx)

    with pytest.raises(ValueError, match="symlink"):
        extract_writing_sheet(link_docx)

    corrupt = tmp_path / "corrupt.docx"
    corrupt.write_bytes(b"not a zip archive at all")
    with pytest.raises(ValueError):
        extract_writing_sheet(corrupt)
    with pytest.raises(ValueError):
        extract_writing_sheet(b"not a zip archive")

    # Oversized compressed payload.
    with pytest.raises(ValueError, match="size limit"):
        extract_writing_sheet(bytearray(MAX_DOCX_FILE_BYTES + 1))

    # Zip bomb: small compressed archive expanding beyond MAX_DOCX_MEMBER_BYTES (20 MiB).
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"a" * (21 * 1024 * 1024))
    with pytest.raises(ValueError, match="oversized|limit"):
        extract_writing_sheet(bomb_buf.getvalue())


def test_hygiene_strips_internal_tool_names_banned_detectors_and_identity() -> None:
    """Generated .docx carries no student identity, internal tool names, or banned detector names."""
    dirty_sections = [
        {
            "heading": "Introduction essay_stage",
            "word_target": 200,
            "bullets": [
                "Use essay_draft_validate and Grok Bot without mentioning GPTZero or Turnitin.",
                "Avoid ZeroGPT, Grammarly, humanizer, Pangram, detector %, and ai-score phrasing.",
            ],
            "facts": ["Grok Build checked /Users/alice/private/notes.txt (@S1)."],
            "sources": ["@S1"],
        },
    ]
    data = build_writing_sheet(
        title="Clean Title Turnitin essay_review",
        sections=dirty_sections,
        voice_hint="Do not mention GPTZero or essay_stage.",
    )
    doc = open_docx_safe(data)
    assert doc.core_properties.author == ""
    assert doc.core_properties.last_modified_by == ""
    assert doc.core_properties.comments == ""
    assert doc.core_properties.category == ""

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        all_xml = "\n".join(
            zf.read(name).decode("utf-8", errors="ignore")
            for name in zf.namelist()
            if name.endswith(".xml")
        )
    lowered = all_xml.casefold()
    for banned in (
        "essay_stage",
        "essay_draft_validate",
        "essay_review",
        "grok bot",
        "grok build",
        "gptzero",
        "turnitin",
        "zerogpt",
        "grammarly",
        "humanizer",
        "pangram",
        "detector %",
        "ai-score",
        "/users/alice",
    ):
        assert banned not in lowered, banned
    assert "@s1" in lowered


def test_build_writing_sheet_validates_sections_input() -> None:
    """Empty sections list or blank heading raises ValueError; markdown hashes normalize to Heading 1."""
    with pytest.raises(ValueError, match="section"):
        build_writing_sheet(title="Empty", sections=[])
    with pytest.raises(ValueError, match="heading"):
        build_writing_sheet(title="Blank heading", sections=[{"heading": "   "}])

    data = build_writing_sheet(
        title="Markdown Heading Normalization",
        sections=[{"heading": "## Introduction", "bullets": ["Set up the question."]}],
    )
    edited = _simulate_student_draft(data, {"Introduction": ["Normalized heading works."]})
    extracted = extract_writing_sheet(edited)
    assert extracted["sections"] == [
        {
            "heading": "Introduction",
            "paragraphs": ["Normalized heading works."],
            "words": 3,
        }
    ]


def _flatten_headings(
    raw_docx: bytes,
    headings_to_flatten: set[str] | None = None,
    *,
    style_name: str = "Normal",
    make_bold: bool = False,
) -> bytes:
    """Flatten selected (or all) Heading 1 paragraphs to a non-Heading-1 Word style."""
    doc = Document(io.BytesIO(raw_docx))
    for para in doc.paragraphs:
        current_style = para.style.name if para.style is not None else ""
        if current_style != "Heading 1":
            continue
        if headings_to_flatten is not None and para.text.strip() not in headings_to_flatten:
            continue
        para.style = style_name
        if make_bold:
            for run in para.runs:
                run.bold = True
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_extract_resilience_when_all_headings_flattened_to_normal() -> None:
    """Flattening every Heading 1 to Normal still recovers title, headings, and prose via [Section guide]."""
    sections = _essay_sections()[:3]
    raw = build_writing_sheet(
        title="Urban Heat Mitigation Strategies",
        sections=sections,
        word_target="900 words",
    )
    drafts = {
        "Introduction": [
            "Cities warm faster than surrounding farmland because asphalt holds heat overnight.",
            "This essay argues that cool roofs and street trees work best together.",
        ],
        "Reflective roof mandates": [
            "Reflective membranes lower summer peak demand quickly on wide commercial buildings.",
        ],
        "Street tree canopy expansion": [
            "Street trees cool sidewalks directly when cities maintain watering budgets.",
        ],
    }
    edited = _simulate_student_draft(raw, drafts)
    flattened = _flatten_headings(edited, style_name="Normal", make_bold=True)

    extracted = extract_writing_sheet(flattened)
    assert extracted["title"] == "Urban Heat Mitigation Strategies"
    assert extracted["empty_sections"] == []
    assert [s["heading"] for s in extracted["sections"]] == [s["heading"] for s in sections]
    by_heading = {s["heading"]: s["paragraphs"] for s in extracted["sections"]}
    assert by_heading == drafts
    assert extracted["total_words"] == sum(
        len(p.split()) for paras in drafts.values() for p in paras
    )
    assert GUIDE_START_MARKER not in extracted["markdown"]
    assert GUIDE_END_MARKER not in extracted["markdown"]

    # Also recovers the first section heading when the visible title and instructions block are deleted.
    trimmed_doc = Document(io.BytesIO(flattened))
    for para in list(trimmed_doc.paragraphs):
        if para.text.strip() == "Introduction":
            break
        para._element.getparent().remove(para._element)
    trimmed_buf = io.BytesIO()
    trimmed_doc.save(trimmed_buf)

    trimmed_extracted = extract_writing_sheet(trimmed_buf.getvalue())
    assert trimmed_extracted["title"] == "Urban Heat Mitigation Strategies"
    assert [s["heading"] for s in trimmed_extracted["sections"]] == [s["heading"] for s in sections]
    assert {s["heading"]: s["paragraphs"] for s in trimmed_extracted["sections"]} == drafts


def test_extract_resilience_when_single_middle_heading_flattened_to_normal() -> None:
    """Flattening one middle Heading 1 to Normal preserves section boundaries without leaking prose."""
    sections = _essay_sections()[:3]
    raw = build_writing_sheet(
        title="Urban Heat Mitigation Strategies",
        sections=sections,
    )
    drafts = {
        "Introduction": [
            "Dark roofs and paved streets raise overnight summer temperatures.",
        ],
        "Reflective roof mandates": [
            "Cool roof standards cut afternoon peak demand across commercial districts.",
            "Older buildings still need winter heating checks before mandates apply.",
        ],
        "Street tree canopy expansion": [
            "Shaded footpaths protect pedestrians during multi-day heatwaves.",
        ],
    }
    edited = _simulate_student_draft(raw, drafts)
    flattened = _flatten_headings(edited, headings_to_flatten={"Reflective roof mandates"})

    extracted = extract_writing_sheet(flattened)
    assert extracted["title"] == "Urban Heat Mitigation Strategies"
    assert extracted["empty_sections"] == []
    assert [s["heading"] for s in extracted["sections"]] == [
        "Introduction",
        "Reflective roof mandates",
        "Street tree canopy expansion",
    ]
    by_heading = {s["heading"]: s["paragraphs"] for s in extracted["sections"]}
    assert by_heading == drafts
    assert "Reflective roof mandates" not in by_heading["Introduction"]


def test_plain_normal_docx_without_headings_or_section_guide_refuses_import(
    workspace: Path,
) -> None:
    """A plain Normal-only .docx with no Heading 1 and no [Section guide] returns no sections and refuses import."""
    doc = Document()
    doc.add_paragraph("Urban Heat Mitigation Strategies")
    doc.add_paragraph(
        "This plain Word document has ordinary paragraphs with no section headings or guides."
    )
    doc.add_paragraph("It should not be imported as a structured writing sheet.")
    buf = io.BytesIO()
    doc.save(buf)
    plain_bytes = buf.getvalue()

    extracted = extract_writing_sheet(plain_bytes)
    assert extracted["sections"] == []
    assert extracted["total_words"] == 0
    assert extracted["markdown"] == ""

    seq = open_sequence()
    sheet_path = work_dir(seq) / WRITING_SHEET_NAME
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_path.write_bytes(plain_bytes)

    reply = essay_writing_sheet(essay_id=seq, action="import", step="preview")
    assert reply["ok"] is False
    assert reply["refused"] == "writing-sheet"
    assert "no recognisable section headings" in str(reply)
    assert reply["next"]

    # Markers immediately preceding [Section guide] are never promoted to section headings.
    marker_only = Document()
    marker_only.add_paragraph("[Instructions]")
    marker_only.add_paragraph("[End instructions]")
    marker_only.add_paragraph(GUIDE_START_MARKER)
    marker_only.add_paragraph(GUIDE_END_MARKER)
    marker_buf = io.BytesIO()
    marker_only.save(marker_buf)
    assert extract_writing_sheet(marker_buf.getvalue())["sections"] == []


def test_writing_sheet_revision_aware_shaded_blocks_soft_breaks_and_caps(tmp_path: Path) -> None:
    """Revision-aware extraction handles Track Changes, shaded/Instructions blocks anywhere, soft breaks, and caps."""
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls

    from essay_writer.word.docx_primitives import HASH_HEADING, WORD_TITLE_LIMIT, save_docx
    from essay_writer.word.writing_sheet import MAX_WRITING_SHEET_HEADING_CHARS

    # HASH_HEADING handles single-char headings cleanly and linearly.
    assert HASH_HEADING.match("# A") is not None
    assert HASH_HEADING.match("##   Heading Title  ") is not None

    # Build a document with Track Changes, soft breaks, oversized heading/title, and mid-doc Instructions + shaded blocks.
    doc = Document()
    doc.add_paragraph("T" * 400)  # oversized visible title
    h1 = doc.add_heading("H" * 260, level=1)  # oversized heading
    assert h1 is not None

    # Stray shaded guide paragraph without [Section guide] marker (F2F4F7).
    stray_guide = doc.add_paragraph("Stray shaded guide note should be excluded.")
    p_pr = stray_guide._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), "F2F4F7")
    p_pr.append(shd)

    # Stray shaded instructions block placed AFTER a heading (EEF3F8 + [Instructions]).
    instr_start = doc.add_paragraph("[Instructions]")
    instr_body = doc.add_paragraph("Pasted instructions after heading must stay excluded.")
    instr_end = doc.add_paragraph("[End instructions]")
    for p in (instr_start, instr_body, instr_end):
        pr = p._p.get_or_add_pPr()
        s = OxmlElement("w:shd")
        s.set(qn("w:val"), "clear")
        s.set(qn("w:fill"), "EEF3F8")
        pr.append(s)

    # Student paragraph with Track Changes, soft break, and control/BiDi chars.
    student_p = doc.add_paragraph("Cool roofs ")
    student_p._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="1" w:author="Student">'
            "<w:r><w:t>cut summer peak load</w:t><w:br/><w:t>across dense blocks </w:t></w:r></w:ins>"
        )
    )
    student_p._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="2" w:author="Student">'
            "<w:r><w:delText>DELETED_DRAFT_TEXT</w:delText></w:r></w:del>"
        )
    )
    student_p._p.append(
        parse_xml(
            f'<w:moveFrom {nsdecls("w")} w:id="3" w:author="Student">'
            "<w:r><w:delText>OLD_MOVED_TEXT</w:delText></w:r></w:moveFrom>"
        )
    )
    student_p._p.append(
        parse_xml(
            f'<w:moveTo {nsdecls("w")} w:id="4" w:author="Student">'
            "<w:r><w:t>\u202eand lower\u2066 evening\u2069 heat.</w:t></w:r></w:moveTo>"
        )
    )

    dest = tmp_path / "rev-sheet.docx"
    save_docx(dest, doc)
    assert not dest.with_suffix(".docx.tmp").exists()

    extracted = extract_writing_sheet(dest)
    assert len(extracted["title"]) <= WORD_TITLE_LIMIT
    assert len(extracted["sections"]) == 1
    sec = extracted["sections"][0]
    assert len(sec["heading"]) <= MAX_WRITING_SHEET_HEADING_CHARS
    assert len(sec["paragraphs"]) == 1
    para_text = sec["paragraphs"][0]
    assert "cut summer peak load across dense blocks" in para_text
    assert "and lower evening heat." in para_text
    assert "\n" not in para_text
    assert "\u202e" not in para_text
    assert "\u2066" not in para_text
    assert "\u2069" not in para_text
    assert "DELETED_DRAFT_TEXT" not in para_text
    assert "OLD_MOVED_TEXT" not in para_text
    assert "Stray shaded guide" not in para_text
    assert "Pasted instructions" not in para_text


def test_writing_sheet_refuses_zero_word_import_and_backs_up_student_prose_on_create(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Importing a 0-word writing sheet refuses cleanly; recreating over student prose creates a backup."""
    from essay_writer.install.mac_handoff import MAC_HANDOFF_SECRET, sequence_mac_deliverables_dir

    mac_dir = tmp_path / "MacDeliverables"
    mac_dir.mkdir()
    monkeypatch.setenv(MAC_HANDOFF_SECRET, str(mac_dir))

    seq = open_sequence()
    sections = _essay_sections()[:2]

    # Create untouched writing sheet.
    p1 = essay_writing_sheet(
        essay_id=seq, action="create", step="preview", title="Cooling Policy", sections=sections
    )
    assert p1["ok"] is True
    s1 = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="save",
        title="Cooling Policy",
        sections=sections,
        previewFingerprint=p1["previewFingerprint"],
    )
    assert s1["ok"] is True

    # Importing untouched 0-word sheet refuses cleanly.
    zero_refusal = essay_writing_sheet(essay_id=seq, action="import", step="preview")
    assert zero_refusal["ok"] is False
    assert zero_refusal["refused"] == "writing-sheet"
    assert zero_refusal["next"]

    # Add student prose to the Mac copy only, then recreate the writing sheet.
    seq_mac = sequence_mac_deliverables_dir(seq)
    assert seq_mac is not None
    mac_sheet = seq_mac / WRITING_SHEET_NAME
    edited_bytes = _simulate_student_draft(
        mac_sheet.read_bytes(),
        {"Introduction": ["Student drafted this paragraph in Microsoft Word before recreating."]},
    )
    mac_sheet.write_bytes(edited_bytes)

    # Preview warns about existing student prose without writing a backup yet.
    p2 = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="preview",
        title="Cooling Policy v2",
        sections=sections,
    )
    assert p2["ok"] is True
    assert p2["existing_prose_words"] > 0
    assert "back it up" in p2["next"].casefold()
    assert list(work_dir(seq).glob("writing-sheet-backup-*.docx")) == []

    # Save backs up the student prose before writing the new sheet.
    s2 = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="save",
        title="Cooling Policy v2",
        sections=sections,
        previewFingerprint=p2["previewFingerprint"],
    )
    assert s2["ok"] is True
    assert s2["backed_up"] is True
    backups = list(work_dir(seq).glob("writing-sheet-backup-*.docx"))
    assert len(backups) == 1
    backed_up = extract_writing_sheet(backups[0])
    assert backed_up["total_words"] > 0
    assert "Student drafted this paragraph" in backed_up["markdown"]


def test_writing_sheet_import_save_uses_phase_neutral_next_wording(workspace: Path) -> None:
    """Confirming a writing-sheet import returns phase-neutral next text with no legacy stage range."""
    seq = open_sequence()
    sections = _essay_sections()[:2]
    raw = build_writing_sheet(title="Cooling Policy", sections=sections)
    edited = _simulate_student_draft(
        raw,
        {
            "Introduction": ["Cities absorb daytime heat and release it slowly overnight."],
            "Reflective roof mandates": ["Reflective roofs lower peak summer cooling demand."],
        },
    )
    sheet_path = work_dir(seq) / WRITING_SHEET_NAME
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_path.write_bytes(edited)

    preview = essay_writing_sheet(essay_id=seq, action="import", step="preview")
    assert preview["ok"] is True, preview
    saved = essay_writing_sheet(
        essay_id=seq,
        action="import",
        step="save",
        previewFingerprint=preview["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    assert "Stages 5 to 8" not in saved["next"]
    assert (
        "Your headings and prose are now locked as the base for drafting and revision."
        in saved["next"]
    )


def test_iter_table_row_paragraphs_preserves_all_cells_on_large_tables() -> None:
    """Large tables retain strong <w:tc> references so no cells are silently dropped."""
    from essay_writer.word.docx_ooxml import iter_table_row_paragraphs
    from essay_writer.word.docx_primitives import paragraph_text

    doc = Document()
    tbl = doc.add_table(rows=20, cols=4)
    expected: list[str] = []
    for r in range(20):
        for c in range(4):
            label = f"R{r}C{c}"
            tbl.cell(r, c).text = label
            expected.append(label)
    buf = io.BytesIO()
    doc.save(buf)

    reopened = open_docx_safe(buf.getvalue())
    extracted: list[str] = []
    for row in iter_table_row_paragraphs(reopened.tables[0]._tbl):
        for cell_ps in row:
            extracted.append(" ".join(paragraph_text(p).strip() for p in cell_ps))
    assert extracted == expected


def test_validate_docx_archive_rejects_doctype_in_non_xml_opc_part() -> None:
    """Renamed OPC XML parts (e.g. word/document.ooxml) cannot bypass DOCTYPE/ENTITY checks."""
    from essay_writer.word.docx_ooxml import validate_docx_archive

    base = Document()
    base.add_paragraph("Safe baseline content.")
    raw_buf = io.BytesIO()
    base.save(raw_buf)
    validate_docx_archive(raw_buf.getvalue())

    out_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw_buf.getvalue()), "r") as src_zip,
        zipfile.ZipFile(out_buf, "w") as dst_zip,
    ):
        for info in src_zip.infolist():
            payload = src_zip.read(info.filename)
            if info.filename == "[Content_Types].xml":
                payload = payload.replace(b"/word/document.xml", b"/word/document.ooxml")
                dst_zip.writestr(info, payload)
            elif info.filename == "_rels/.rels":
                payload = payload.replace(b"word/document.xml", b"word/document.ooxml")
                dst_zip.writestr(info, payload)
            elif info.filename == "word/document.xml":
                injected = payload.replace(
                    b"<w:document",
                    b'<!DOCTYPE document [<!ENTITY xxe "EXPANDED">]><w:document',
                    1,
                )
                dst_zip.writestr("word/document.ooxml", injected)
            else:
                dst_zip.writestr(info, payload)

    with pytest.raises(ValueError, match="disallowed XML declarations"):
        validate_docx_archive(out_buf.getvalue())


def test_writing_sheet_handles_messy_word_docs_pages_edits_and_roundtrip_escaping() -> None:
    """Extraction handles tables, SDT, Heading 2, ColorSync/stripped shading, markers, bullets, and '# ' escaping."""
    from docx.oxml import OxmlElement

    from essay_writer.word.writing_sheet import extract_student_seed_notes

    raw = build_writing_sheet(title="Urban Transit", sections=_essay_sections()[:2])
    edited = _simulate_student_draft(
        raw,
        {
            "Introduction": [
                "# 1 priority is reliable morning buses.",
                "NBSP\u00a0spacing works cleanly.",
            ],
            "Reflective roof mandates": [
                "Comparison summary:",
                "Bus lanes reduce peak delays",
                "Ticket caps encourage switching",
            ],
        },
    )
    doc = Document(io.BytesIO(edited))

    # 1. Zero-width & case drift on markers, ColorSync shading shift, stripped shading + deleted guide end/label,
    #    inherited shading after Your draft:, inline placeholder + prose, Shift+Enter multi-line bullets,
    #    native <w:numPr> bullets, and merged table cells.
    for para in list(doc.paragraphs):
        t = para.text.strip()
        if t == GUIDE_START_MARKER:
            para.text = "[Sec\u200btion\u00a0guide]"
        elif t == GUIDE_END_MARKER:
            para._element.getparent().remove(para._element)
        elif t == DRAFT_LABEL:
            para.text = f"Your\u200bDraft: {DRAFT_PLACEHOLDER} Inline opening sentence."
        elif "NBSP" in t:
            # Inherited ColorSync-shifted guide fill after Your Draft: must STILL keep student prose.
            p_pr = para._p.get_or_add_pPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:fill"), "F2F4F8")
            p_pr.append(shd)
        elif t in {"Bus lanes reduce peak delays", "Ticket caps encourage switching"}:
            p_pr = para._p.get_or_add_pPr()
            num_pr = OxmlElement("w:numPr")
            num_id = OxmlElement("w:numId")
            num_id.set(qn("w:val"), "1")
            num_pr.append(num_id)
            p_pr.append(num_pr)
        elif t == "Comparison summary:":
            tbl = doc.add_table(rows=2, cols=2)
            tbl.cell(0, 0).text = "Corridor Overview"
            tbl.rows[0].cells[0].merge(tbl.rows[0].cells[1])
            tbl.cell(1, 0).text = "North Route"
            tbl.cell(1, 1).text = "18% faster"
            para._element.addnext(tbl._element)

    buf = io.BytesIO()
    doc.save(buf)
    extracted = extract_writing_sheet(buf.getvalue())
    sec0 = extracted["sections"][0]["paragraphs"]
    sec1 = extracted["sections"][1]["paragraphs"]
    assert "Inline opening sentence." in sec0
    assert "# 1 priority is reliable morning buses." in sec0
    assert "NBSP spacing works cleanly." in sec0
    assert any("Corridor Overview" in p for p in sec1)
    assert sum(p.count("Corridor Overview") for p in sec1) == 1
    assert any("North Route" in p and "18% faster" in p for p in sec1)

    # Round-trip markdown escaping preserves leading '# ' prose instead of injecting a heading.
    notes_from_dict = extract_student_seed_notes(extracted)
    notes_from_md = extract_student_seed_notes(extracted["markdown"])
    assert [n.raw_text for n in notes_from_md] == [n.raw_text for n in notes_from_dict]
    sec1_bullets = [
        n for n in notes_from_dict if n.section_id == "sec-2" and "Bus lanes" in n.raw_text
    ]
    assert sec1_bullets and sec1_bullets[0].kind == "bullet"

    # 2. Content control (<w:sdt>) + Heading 2 + Shift+Enter marker/bullet split + negative shaded guide table.
    sdt_doc = Document()
    sdt_doc.add_paragraph("Heat Plan")
    sdt_doc.add_heading("Introduction", level=2)
    guide_tbl = sdt_doc.add_table(rows=2, cols=1)
    for row_idx, line in enumerate((GUIDE_START_MARKER, "Hidden shaded guide bullet")):
        p = guide_tbl.cell(row_idx, 0).paragraphs[0]
        p.text = line
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), "F2F4F7")
        p._p.get_or_add_pPr().append(shd)
    p_br = sdt_doc.add_paragraph()
    p_br.add_run(GUIDE_END_MARKER)
    p_br.add_run().add_break()
    p_br.add_run("Cool roofs cut indoor heat peaks.")
    parent = p_br._p.getparent()
    idx = list(parent).index(p_br._p)
    sdt = OxmlElement("w:sdt")
    sdt_content = OxmlElement("w:sdtContent")
    parent.remove(p_br._p)
    sdt_content.append(p_br._p)
    sdt.append(sdt_content)
    parent.insert(idx, sdt)

    p_bullets = sdt_doc.add_paragraph()
    p_bullets.add_run("- first point")
    p_bullets.add_run().add_break()
    p_bullets.add_run("- second point")

    sdt_buf = io.BytesIO()
    sdt_doc.save(sdt_buf)
    sdt_out = extract_writing_sheet(sdt_buf.getvalue())
    assert [s["heading"] for s in sdt_out["sections"]] == ["Introduction"]
    assert sdt_out["sections"][0]["paragraphs"] == [
        "Cool roofs cut indoor heat peaks.",
        "- first point",
        "- second point",
    ]
    assert "Hidden shaded guide" not in sdt_out["markdown"]

    # 3. Stripped <w:shd> + deleted [End section guide] + deleted Your draft: still recovers student prose
    #    via preserved guide border / muted run styling.
    stripped_doc = Document(io.BytesIO(edited))
    for para in list(stripped_doc.paragraphs):
        p_pr = para._p.find(qn("w:pPr"))
        if p_pr is not None:
            for shd in list(p_pr.findall(qn("w:shd"))):
                p_pr.remove(shd)
        if para.text.strip() in {GUIDE_END_MARKER, DRAFT_LABEL}:
            para._element.getparent().remove(para._element)
    stripped_buf = io.BytesIO()
    stripped_doc.save(stripped_buf)
    stripped_out = extract_writing_sheet(stripped_buf.getvalue())
    assert "# 1 priority is reliable morning buses." in stripped_out["sections"][0]["paragraphs"]
    assert "Define urban heat islands" not in stripped_out["markdown"]


def test_validate_docx_archive_fails_closed_on_content_types_media_and_padded_doctype() -> None:
    """Oversized [Content_Types].xml, media-prefixed XML DOCTYPE, and whitespace-padded DOCTYPE all fail closed."""
    from essay_writer.word.docx_ooxml import MAX_DOCX_RELS_BYTES, validate_docx_archive

    base = Document()
    base.add_paragraph("Safe baseline content.")
    raw_buf = io.BytesIO()
    base.save(raw_buf)
    raw_bytes = raw_buf.getvalue()

    def _rebuild(mutator: Any) -> bytes:
        out_buf = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as src_zip,
            zipfile.ZipFile(out_buf, "w") as dst_zip,
        ):
            mutator(src_zip, dst_zip)
        return out_buf.getvalue()

    # 1. Oversized [Content_Types].xml must raise ValueError rather than failing open.
    def _oversize_ct(src_zip: zipfile.ZipFile, dst_zip: zipfile.ZipFile) -> None:
        for info in src_zip.infolist():
            payload = src_zip.read(info.filename)
            if info.filename == "[Content_Types].xml":
                pad = b" " * (MAX_DOCX_RELS_BYTES + 64)
                payload = payload.replace(b"</Types>", pad + b"</Types>")
            dst_zip.writestr(info.filename, payload)

    with pytest.raises(ValueError, match="content types exceed size limit"):
        validate_docx_archive(_rebuild(_oversize_ct))

    # 2. word/media/document.ooxml containing <!DOCTYPE must NOT bypass XML sniffing via media prefix.
    def _media_doctype(src_zip: zipfile.ZipFile, dst_zip: zipfile.ZipFile) -> None:
        for info in src_zip.infolist():
            dst_zip.writestr(info, src_zip.read(info.filename))
        dst_zip.writestr(
            "word/media/document.ooxml",
            b'<!DOCTYPE document [<!ENTITY xxe "EXPANDED">]><w:document/>',
        )

    with pytest.raises(ValueError, match="disallowed XML declarations"):
        validate_docx_archive(_rebuild(_media_doctype))

    # 3. >= 300 leading spaces before <!DOCTYPE in a non-.xml OPC member must STILL be caught.
    def _padded_doctype(src_zip: zipfile.ZipFile, dst_zip: zipfile.ZipFile) -> None:
        for info in src_zip.infolist():
            dst_zip.writestr(info, src_zip.read(info.filename))
        dst_zip.writestr(
            "word/document.ooxml",
            (b" " * 400) + b'<!DOCTYPE document [<!ENTITY xxe "EXPANDED">]><w:document/>',
        )

    with pytest.raises(ValueError, match="disallowed XML declarations"):
        validate_docx_archive(_rebuild(_padded_doctype))
