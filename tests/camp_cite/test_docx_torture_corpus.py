"""Style-agnostic messy ``.docx`` torture corpus tests for check, convert, and Word import."""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest
from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import (
    SourceCard,
    check,
    convert,
    list_styles,
    read_docx,
    source_card_to_mapping,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    RubricRow,
    WordBand,
)
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.word.docx_ooxml import W_NS, validate_docx_archive
from essay_writer.word.render import render_word
from tests.fixtures.camp_cite.docx_corpus import (
    BuiltCorpusDocx,
    build_case_docx,
    load_corpus_manifest,
)

ALL_STYLE_IDS: tuple[str, ...] = tuple(
    meta.style_id for meta in list_styles() if meta.capabilities.supports_convert
)
ALL_STYLE_PAIRS: tuple[tuple[str, str], ...] = tuple(
    (src, tgt) for src in ALL_STYLE_IDS for tgt in ALL_STYLE_IDS if src != tgt
)

_SOURCES_BY_ID, _RAW_CASES = load_corpus_manifest()
_CASE_IDS: tuple[str, ...] = tuple(str(c["id"]) for c in _RAW_CASES)
_CASES_BY_ID: dict[str, dict[str, Any]] = {str(c["id"]): c for c in _RAW_CASES}
_CONVERT_ELIGIBLE_IDS: tuple[str, ...] = tuple(
    str(c["id"]) for c in _RAW_CASES if c["expected"].get("convert_eligible")
)
_CONVERT_REFUSAL_IDS: tuple[str, ...] = tuple(
    str(c["id"]) for c in _RAW_CASES if c["expected"].get("expected_convert_refusal")
)
_RELINK_ELIGIBLE_IDS: tuple[str, ...] = tuple(
    str(c["id"]) for c in _RAW_CASES if c["expected"].get("relink_eligible")
)


def _assert_ooxml_valid(path: Path, *, allow_legacy_smarttag: bool = False) -> None:
    raw = path.read_bytes()
    validate_docx_archive(raw)
    result = OpenXmlValidator().validate(str(path))
    if result.is_valid:
        return
    if allow_legacy_smarttag:
        non_smarttag = [str(e) for e in result.errors if "smartTag" not in str(e)]
        assert not non_smarttag, non_smarttag
        return
    assert result.is_valid, [str(e) for e in result.errors]


def _extract_all_visible_text(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    return "\n".join("".join(p.itertext()) for p in root.findall(f".//{{{W_NS}}}p"))


def _cards_to_evidence_and_word_sources(
    cards: tuple[SourceCard, ...],
) -> tuple[EvidenceCatalog, list[dict[str, Any]]]:
    records: list[EvidenceRecord] = []
    word_sources: list[dict[str, Any]] = []
    for idx, card in enumerate(cards, start=1):
        sid = f"S{idx}"
        author_strings: list[str] = []
        org_abbr: str | None = None
        for author in card.authors:
            if author.is_organisation:
                author_strings.append(author.literal or author.family)
                if author.organisation_abbreviation:
                    org_abbr = author.organisation_abbreviation
            elif author.given:
                author_strings.append(f"{author.family}, {author.given}")
            else:
                author_strings.append(author.family or author.literal)
        year_str = (
            str(card.published_date.year)
            if (card.published_date and card.published_date.year is not None)
            else "n.d."
        )
        records.append(
            EvidenceRecord(
                source_id=sid,
                title=card.title,
                authors=tuple(author_strings),
                year=year_str,
                doi=card.doi or None,
                locator=f"uploads/CORPUS/{sid.lower()}.pdf",
                printed_pages=("1", "14", "15", "18", "22", "44", "55"),
                quotes=(),
                key_findings=("Empirical policy evidence.",),
                retracted=False,
                file_sha256=f"{idx:064x}",
                journal=card.container_title or None,
                volume=card.volume or None,
                issue=card.issue or None,
                pages=card.pages or None,
                publisher=card.publisher or None,
                place=card.publisher_place or None,
                url=card.url or None,
                source_type=card.source_type.value,
                organisation_abbreviation=org_abbr or "",
            )
        )
        row = source_card_to_mapping(card)
        row["short_id"] = sid
        row["source_id"] = sid
        word_sources.append(row)
    return EvidenceCatalog(records=tuple(records)), word_sources


def _make_contract(style_id: str) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transport resilience and adaptation finance.",
        word_band=WordBand(min_words=10, max_words=2000, target_words=200),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Policy Review",),
        rubric_criteria=(RubricRow("Analysis", 100.0, "Strong."),),
        gather_floor=2,
        referencing_style=style_id,  # type: ignore[arg-type]
    )


@pytest.fixture(scope="module")
def built_corpus(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[tuple[str, str], BuiltCorpusDocx]:
    out_dir = tmp_path_factory.mktemp("docx_torture_corpus")
    built: dict[tuple[str, str], BuiltCorpusDocx] = {}
    for style_id in ALL_STYLE_IDS:
        for case_spec in _RAW_CASES:
            item = build_case_docx(
                case_spec,
                style_id=style_id,
                sources_by_id=_SOURCES_BY_ID,
                output_dir=out_dir,
            )
            built[(style_id, item.case_id)] = item
    return built


def test_corpus_manifest_covers_required_count_and_categories() -> None:
    assert len(_RAW_CASES) == 48
    assert len(ALL_STYLE_IDS) >= 3
    categories = {str(c["category"]) for c in _RAW_CASES}
    required_categories = {
        "zotero_complex_fields",
        "mendeley_fields",
        "endnote_and_fldsimple_fields",
        "word_native_citation_fields",
        "bookmarks_splitting_citations",
        "smarttags_and_hyperlinks",
        "unicode_spaces_quotes_dashes",
        "soft_line_breaks",
        "split_styled_runs",
        "tables_with_citations",
        "mixed_citation_styles",
        "supervisor_comments",
        "rich_citation_forms",
    }
    assert required_categories.issubset(categories)


@pytest.mark.parametrize("style_id", ALL_STYLE_IDS)
def test_corpus_check_all_styles(
    built_corpus: dict[tuple[str, str], BuiltCorpusDocx],
    style_id: str,
) -> None:
    assert _CASE_IDS
    for case_id in _CASE_IDS:
        built = built_corpus[(style_id, case_id)]
        expected = built.expected
        allow_smarttag = expected.get("ooxml_strict_input") is False
        _assert_ooxml_valid(built.path, allow_legacy_smarttag=allow_smarttag)

        snap = read_docx(built.path)
        assert len(snap.reference_paragraphs) == expected["references"], (style_id, case_id)

        exp_managers = tuple(sorted(expected.get("third_party_managers", ())))
        if exp_managers:
            assert snap.third_party_citation_fields == exp_managers, (style_id, case_id)
        else:
            assert snap.third_party_citation_fields == (), (style_id, case_id)

        exp_native = int(expected.get("native_fields", 0))
        assert snap.native_word_citation_fields == exp_native, (style_id, case_id)

        exp_comments = int(expected.get("comments", 0))
        assert snap.comment_count == exp_comments, (style_id, case_id)

        if expected.get("field_mismatch"):
            assert len(snap.field_visible_mismatches) >= 1, (style_id, case_id)
        else:
            assert snap.field_visible_mismatches == (), (style_id, case_id)

        report = check(built.path, style_id=style_id)
        assert report.verdict != "refused", (style_id, case_id, report.issues)
        assert report.coverage.references_scanned == expected["references"], (style_id, case_id)

        issue_codes = {i.code for i in report.issues}
        if expected.get("field_mismatch"):
            assert "citation-field-mismatch" in issue_codes, (style_id, case_id, report.issues)
        if expected.get("expected_convert_refusal") != "mixed-source-style" and not expected.get(
            "field_mismatch"
        ):
            assert "missing-from-references" not in issue_codes, (style_id, case_id, report.issues)
            assert "uncited-reference" not in issue_codes, (style_id, case_id, report.issues)
        if expected.get("expected_convert_refusal") == "mixed-source-style":
            assert report.verdict == "needs_input", (style_id, case_id, report.issues)


@pytest.mark.parametrize(("source_style", "target_style"), ALL_STYLE_PAIRS)
def test_corpus_pairwise_convert_all_directions(
    built_corpus: dict[tuple[str, str], BuiltCorpusDocx],
    tmp_path: Path,
    source_style: str,
    target_style: str,
) -> None:
    assert _CONVERT_ELIGIBLE_IDS
    for case_id in _CONVERT_ELIGIBLE_IDS:
        built = built_corpus[(source_style, case_id)]
        expected = built.expected
        orig_bytes = built.path.read_bytes()

        out_path = tmp_path / f"{source_style}_to_{target_style}__{case_id}.docx"
        report = convert(
            built.path,
            target_style=target_style,
            source_style=source_style,
            output_docx=out_path,
            allow_flatten_fields=bool(expected.get("requires_flatten_fields")),
        )
        assert built.path.read_bytes() == orig_bytes
        assert report.verdict != "refused", (source_style, target_style, case_id, report.issues)
        assert report.prose_words_changed == 0, (
            source_style,
            target_style,
            case_id,
            report.summary,
        )
        assert out_path.exists()

        accounted_cites = report.citations_converted + report.citations_unchanged_for_review
        assert accounted_cites == expected["citations"], (
            source_style,
            target_style,
            case_id,
            report.citations_converted,
            report.citations_unchanged_for_review,
            report.issues,
        )
        accounted_refs = report.references_converted + report.references_unchanged_for_review
        assert accounted_refs == expected["references"], (
            source_style,
            target_style,
            case_id,
            report.references_converted,
            report.references_unchanged_for_review,
            report.issues,
        )
        if expected.get("field_mismatch"):
            assert any(i.code == "citation-field-mismatch" for i in report.issues), (
                source_style,
                target_style,
                case_id,
            )
        elif case_id not in {
            "smarttag_splitting_citation",
            "hyperlink_splitting_citation_and_ref_urls",
        }:
            assert report.citations_converted == expected["citations"], (
                source_style,
                target_style,
                case_id,
                report.issues,
            )

        allow_smarttag = expected.get("ooxml_strict_input") is False
        _assert_ooxml_valid(out_path, allow_legacy_smarttag=allow_smarttag)

        out_snap = read_docx(out_path)
        if expected.get("requires_flatten_fields"):
            assert out_snap.third_party_citation_fields == (), (
                source_style,
                target_style,
                case_id,
            )
        if expected.get("preserve_table"):
            assert out_snap.coverage.tables_scanned >= 1, (source_style, target_style, case_id)

        all_text = _extract_all_visible_text(out_path)
        if expected.get("preserve_appendix_text"):
            assert expected["preserve_appendix_text"] in all_text, (
                source_style,
                target_style,
                case_id,
            )
        if expected.get("preserve_quoted_verbatim"):
            for snippet in built.quoted_verbatim_snippets:
                assert snippet in all_text, (source_style, target_style, case_id, snippet)

        recheck = check(out_path, style_id=target_style)
        assert recheck.verdict != "refused", (source_style, target_style, case_id)
        assert recheck.coverage.references_scanned == expected["references"], (
            source_style,
            target_style,
            case_id,
        )


@pytest.mark.parametrize(("source_style", "target_style"), ALL_STYLE_PAIRS)
def test_corpus_convert_refusals_all_directions(
    built_corpus: dict[tuple[str, str], BuiltCorpusDocx],
    tmp_path: Path,
    source_style: str,
    target_style: str,
) -> None:
    assert _CONVERT_REFUSAL_IDS
    for case_id in _CONVERT_REFUSAL_IDS:
        built = built_corpus[(source_style, case_id)]
        out_path = tmp_path / f"{source_style}_to_{target_style}__{case_id}.docx"
        report = convert(
            built.path,
            target_style=target_style,
            source_style="auto",
            output_docx=out_path,
        )
        assert report.verdict == "refused", (source_style, target_style, case_id, report.summary)
        assert report.issues[0].code == built.expected["expected_convert_refusal"], (
            source_style,
            target_style,
            case_id,
        )
        assert not out_path.exists()

    for case_id in _CONVERT_ELIGIBLE_IDS:
        built = built_corpus[(source_style, case_id)]
        if not built.expected.get("requires_flatten_fields"):
            continue
        refused_out = tmp_path / f"{source_style}_to_{target_style}__{case_id}__refused.docx"
        refused = convert(
            built.path,
            target_style=target_style,
            source_style=source_style,
            output_docx=refused_out,
            allow_flatten_fields=False,
        )
        assert refused.verdict == "refused", (source_style, target_style, case_id)
        assert refused.issues[0].code == "citation-manager-fields-refused"
        assert not refused_out.exists()


@pytest.mark.parametrize("style_id", ALL_STYLE_IDS)
def test_corpus_word_import_relink_and_recompile_all_styles(
    built_corpus: dict[tuple[str, str], BuiltCorpusDocx],
    tmp_path: Path,
    style_id: str,
) -> None:
    relink_cases = [built_corpus[(style_id, cid)] for cid in _RELINK_ELIGIBLE_IDS]
    assert relink_cases
    unique_cards = tuple(
        {card.source_id: card for b in relink_cases for card in b.source_cards}.values()
    )
    catalog, word_sources = _cards_to_evidence_and_word_sources(unique_cards)
    contract = _make_contract(style_id)

    sections: list[dict[str, Any]] = []
    for built in relink_cases:
        expected = built.expected
        imported = import_edited_word_manuscript(
            built.path,
            sequence_id=f"CORPUS-{style_id}-{built.case_id}",
            contract=contract,
            evidence=catalog,
            parent_manuscript=None,
            referencing_style=style_id,
        )

        expected_items = int(expected.get("relink_citation_items", expected["citations"]))
        accounted = imported.relinked_citations + len(imported.unrecognized_citations)
        assert accounted == expected_items, (
            style_id,
            built.case_id,
            imported.relinked_citations,
            imported.unrecognized_citations,
            [
                " ".join(u.text for u in p)
                for s in imported.manuscript.sections
                for p in s.paragraphs
            ],
        )
        assert imported.relinked_citations == expected_items, (
            style_id,
            built.case_id,
            imported.unrecognized_citations,
            [
                " ".join(u.text for u in p)
                for s in imported.manuscript.sections
                for p in s.paragraphs
            ],
        )
        assert len(imported.tutor_comments) == int(expected.get("comments", 0)), (
            style_id,
            built.case_id,
        )
        for sec in imported.manuscript.sections:
            sections.append(
                {
                    "heading": f"{built.case_id}: {sec.heading}",
                    "paragraphs": [" ".join(u.text for u in para) for para in sec.paragraphs],
                }
            )

    draft = {
        "title": f"Recompiled Messy Corpus ({style_id})",
        "sections": sections,
        "referencing_style": style_id,
    }
    requirements = {
        "module": "CORPUS101",
        "question": contract.question,
        "referencing_style": style_id,
    }
    recompiled_bytes = render_word(draft, word_sources, requirements)
    recompiled_path = tmp_path / f"recompiled_{style_id}_all_cases.docx"
    recompiled_path.write_bytes(recompiled_bytes)
    _assert_ooxml_valid(recompiled_path)


@pytest.mark.parametrize("style_id", ALL_STYLE_IDS)
def test_word_import_accounts_for_relinked_plus_unmatched_on_messy_draft(
    tmp_path: Path,
    style_id: str,
) -> None:
    case_spec = {
        "id": "messy_relink_with_unmatched",
        "category": "supervisor_comments",
        "source_ids": ["s_smith", "s_patel"],
        "body": [
            {
                "kind": "paragraph",
                "segments": [
                    {"type": "text", "text": "Verified pricing evidence "},
                    {
                        "type": "cite",
                        "form": "parenthetical",
                        "items": [{"source_id": "s_smith", "locator": "p. 14"}],
                        "mutation": {
                            "kind": "comment_split",
                            "comment_id": "41",
                            "author": "Dr. Supervisor",
                            "text": "Verify page number.",
                        },
                    },
                    {"type": "text", "text": " and bookmarked adaptation finance "},
                    {
                        "type": "cite",
                        "form": "parenthetical",
                        "items": [{"source_id": "s_patel"}],
                        "mutation": {"kind": "bookmark_split", "mode": "mid_surname"},
                    },
                    {"type": "soft_break"},
                    {"type": "text", "text": "Unverified student addition (Unlisted, 2024)."},
                ],
            }
        ],
        "expected": {"citations": 2, "references": 2, "comments": 1},
    }
    built = build_case_docx(
        case_spec,
        style_id=style_id,
        sources_by_id=_SOURCES_BY_ID,
        output_dir=tmp_path,
    )
    catalog, word_sources = _cards_to_evidence_and_word_sources(built.source_cards)
    contract = _make_contract(style_id)

    imported = import_edited_word_manuscript(
        built.path,
        sequence_id=f"CORPUS-UNMATCHED-{style_id}",
        contract=contract,
        evidence=catalog,
        parent_manuscript=None,
        referencing_style=style_id,
    )
    assert imported.relinked_citations == 2
    assert len(imported.unrecognized_citations) == 1
    assert "Unlisted" in imported.unrecognized_citations[0]
    assert imported.relinked_citations + len(imported.unrecognized_citations) == 3
    assert len(imported.tutor_comments) == 1

    draft = {
        "title": imported.manuscript.title,
        "sections": [
            {
                "heading": sec.heading,
                "paragraphs": [" ".join(u.text for u in p) for p in sec.paragraphs],
            }
            for sec in imported.manuscript.sections
        ],
        "referencing_style": style_id,
    }
    recompiled_bytes = render_word(
        draft,
        word_sources,
        {"module": "CORPUS101", "question": contract.question, "referencing_style": style_id},
    )
    out_path = tmp_path / f"recompiled_unmatched_{style_id}.docx"
    out_path.write_bytes(recompiled_bytes)
    _assert_ooxml_valid(out_path)


@pytest.mark.parametrize(
    ("style_id", "expected_code", "ref_line"),
    [
        (
            "apa7",
            "intext-missing-comma-in-apa",
            "Patel, R. (2022). Flood adaptation finance. Academic Press.",
        ),
        (
            "harvard_ctr",
            "intext-missing-comma-in-harvard",
            "Patel, R. (2022) Flood adaptation finance. Academic Press.",
        ),
    ],
)
def test_missing_author_year_comma_detected_with_legal_negative_guard(
    style_id: str,
    expected_code: str,
    ref_line: str,
) -> None:
    draft = (
        "Space-separated citation omits the required comma (Patel 2022). "
        "Statutory and case citations remain exempt (Equality Act 2010) and (Donoghue v Stevenson 1932).\n\n"
        "References\n"
        f"{ref_line}\n"
        "Equality Act 2010.\n"
        "Donoghue v Stevenson (1932) AC 562."
    )
    report = check(draft, style_id=style_id)
    comma_issues = [i for i in report.issues if i.code == expected_code]
    assert len(comma_issues) == 1
    assert "(Patel 2022)" in comma_issues[0].message


def test_convert_preserves_page_break_and_outer_soft_break_in_docx(tmp_path: Path) -> None:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    p = doc.add_paragraph()
    p.add_run("First line cites pricing (Smith & Jones, 2023).")
    br_soft = OxmlElement("w:r")
    br_soft.append(OxmlElement("w:br"))
    p._p.append(br_soft)
    p.add_run("Second line cites finance (Patel, 2022).")
    p_pb = doc.add_paragraph()
    r_pb = OxmlElement("w:r")
    br_page = OxmlElement("w:br")
    br_page.set(qn("w:type"), "page")
    r_pb.append(br_page)
    t_pb = OxmlElement("w:t")
    t_pb.text = "After page break (Patel, 2022)."
    r_pb.append(t_pb)
    p_pb._p.append(r_pb)
    p_col = doc.add_paragraph()
    r_col = OxmlElement("w:r")
    br_col = OxmlElement("w:br")
    br_col.set(qn("w:type"), "column")
    r_col.append(br_col)
    t_col = OxmlElement("w:t")
    t_col.text = "After column break (Smith & Jones, 2023)."
    r_col.append(t_col)
    p_col._p.append(r_col)
    doc.add_heading("References", level=1)
    r1 = doc.add_paragraph()
    r1.add_run("Patel, R. (2022). ")
    r1.add_run("Flood adaptation finance").italic = True
    r1.add_run(". Academic Press.")
    r2 = doc.add_paragraph()
    r2.add_run("Smith, A., & Jones, B. (2023). Urban pricing. ")
    r2.add_run("Transport Policy").italic = True
    r2.add_run(", 128(2), 12\u201328.")

    src = tmp_path / "breaks_src.docx"
    dst = tmp_path / "breaks_dst.docx"
    doc.save(str(src))

    report = convert(src, target_style="harvard_ctr", source_style="apa7", output_docx=dst)
    assert report.verdict != "refused"
    assert report.citations_converted + report.citations_unchanged_for_review == 4
    _assert_ooxml_valid(dst)

    with zipfile.ZipFile(dst, "r") as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    brs = root.findall(f".//{{{W_NS}}}br")
    assert any(b.get(f"{{{W_NS}}}type") == "page" for b in brs)
    assert any(b.get(f"{{{W_NS}}}type") == "column" for b in brs)
    assert any(b.get(f"{{{W_NS}}}type") is None for b in brs)


def test_iter_body_block_elements_respects_sdt_depth_cap() -> None:
    from camp_cite._docx_runs import iter_body_block_elements

    def _nested_sdt_body(depth: int) -> Any:
        body = etree.Element(f"{{{W_NS}}}body")
        cur = body
        for _ in range(depth):
            sdt = etree.SubElement(cur, f"{{{W_NS}}}sdt")
            cur = etree.SubElement(sdt, f"{{{W_NS}}}sdtContent")
        p = etree.SubElement(cur, f"{{{W_NS}}}p")
        r = etree.SubElement(p, f"{{{W_NS}}}r")
        t = etree.SubElement(r, f"{{{W_NS}}}t")
        t.text = "leaf"
        return body

    at_cap = iter_body_block_elements(_nested_sdt_body(16))
    assert len(at_cap) == 1
    assert "".join(at_cap[0].itertext()) == "leaf"

    assert iter_body_block_elements(_nested_sdt_body(17)) == []
    assert iter_body_block_elements(_nested_sdt_body(1500)) == []


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice soffice not installed")
@pytest.mark.parametrize("style_id", ALL_STYLE_IDS)
def test_soffice_headless_pdf_smoke_check(
    built_corpus: dict[tuple[str, str], BuiltCorpusDocx],
    tmp_path: Path,
    style_id: str,
) -> None:
    target_style = next(sid for sid in ALL_STYLE_IDS if sid != style_id)
    built = built_corpus[(style_id, "zotero_complex_cluster")]
    converted = tmp_path / f"soffice_{style_id}_to_{target_style}.docx"
    report = convert(
        built.path,
        target_style=target_style,
        source_style=style_id,
        output_docx=converted,
        allow_flatten_fields=True,
    )
    assert report.verdict != "refused"
    proc = subprocess.run(
        ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp_path), str(converted)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    pdf_path = converted.with_suffix(".pdf")
    assert pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF-")
