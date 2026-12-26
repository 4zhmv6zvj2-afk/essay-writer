"""End-to-end integration tests for Australian Harvard (UNSW / ``harvard_au``) across Essay Writer."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from essay_writer.brief.assignment_gate import (
    detect_referencing_styles,
    referencing_style_notice,
)
from essay_writer.brief.brief_checks import brief_contradictions
from essay_writer.brief.programme import referencing_record
from essay_writer.citations.annotation_prose import prose_issues
from essay_writer.citations.camp_cite_adapter import (
    SUPPORTED_ESSAY_STYLE_NAMES,
    get_essay_style,
    normalize_essay_style,
    style_display_name,
)
from essay_writer.citations.writer_markers import (
    check_writer_text,
    is_reference_line,
    parse_secondary_citation_clause,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    SentenceUnit,
    WordBand,
    content_sha256,
)
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.word.render import count_rendered_word_breakdown, render_word_document


def _sample_contract(style: str = "harvard_au") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban housing policy in Sydney.",
        word_band=WordBand(min_words=1800, max_words=2200, target_words=2000),
        cover_spec=CoverSpec(
            required_fields=("Module code",),
            field_values=(("Module code", "ARTS2090"),),
        ),
        required_headings=("Introduction", "Analysis", "Conclusion"),
        rubric_criteria=(RubricRow("Critical analysis", 100.0, "Strong evaluation."),),
        gather_floor=4,
        referencing_style=style,  # type: ignore[arg-type]
    )


def _docx_paragraphs(docx_bytes: bytes) -> list[str]:
    doc = Document(io.BytesIO(docx_bytes))
    return [p.text for p in doc.paragraphs if p.text.strip()]


def _docx_runs_for_text(docx_bytes: bytes, substring: str) -> list[tuple[str, bool | None]]:
    doc = Document(io.BytesIO(docx_bytes))
    for para in doc.paragraphs:
        if substring in para.text:
            return [(run.text, run.italic) for run in para.runs if run.text]
    return []


class TestThreeStylePlumbing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("harvard_au", "harvard_au"),
            ("australian_harvard", "harvard_au"),
            ("au_harvard", "harvard_au"),
            ("harvard_australian", "harvard_au"),
            ("unsw_harvard", "harvard_au"),
            ("harvard_unsw", "harvard_au"),
            ("agps_harvard", "harvard_au"),
            ("harvard_agps", "harvard_au"),
            ("Harvard (Australian / UNSW)", "harvard_au"),
            ("harvard", "harvard_ctr"),
            ("harvard_ctr", "harvard_ctr"),
            ("apa7", "apa7"),
        ],
    )
    def test_ir_and_adapter_normalize_harvard_au_aliases(self, raw: str, expected: str) -> None:
        contract = _sample_contract(raw)
        assert contract.referencing_style == expected
        assert normalize_essay_style(raw) == expected
        payload = contract.to_dict()
        if expected == "harvard_ctr":
            assert "referencing_style" not in payload
        else:
            assert payload["referencing_style"] == expected
            reloaded = AssignmentContract.from_dict(payload)
            assert reloaded.referencing_style == expected
            assert reloaded.content_sha256() == contract.content_sha256()

    @pytest.mark.parametrize("rejected", ["uts_harvard", "usyd_harvard", "agps", "aglc"])
    def test_non_aliased_styles_are_rejected(self, rejected: str) -> None:
        with pytest.raises(ValueError, match="referencing_style"):
            _sample_contract(rejected)

    def test_adapter_exposes_three_styles(self) -> None:
        assert "harvard_au" in SUPPORTED_ESSAY_STYLE_NAMES
        assert style_display_name("harvard_au") == "Harvard (Australian / UNSW)"
        assert get_essay_style("harvard_au").metadata.display_name == "Harvard (Australian / UNSW)"

    def test_legacy_default_contract_hash_unchanged(self) -> None:
        raw = {
            "schema_version": 2,
            "brief_sha256": "a" * 64,
            "rubric_sha256": None,
            "genre": "essay",
            "question": "Evaluate urban transit resilience.",
            "word_band": {
                "min_words": 1800,
                "max_words": 2200,
                "target_words": 2000,
                "tolerance": 0.1,
                "exclude_in_text_citations": False,
            },
            "cover_spec": {
                "required_fields": ["Module code", "Word count"],
                "optional_fields": [],
                "title_required": True,
                "registration_required": False,
                "layout_justified": True,
                "anonymous_marking": False,
                "field_values": {},
            },
            "required_headings": ["Introduction", "Analysis", "Conclusion"],
            "rubric_criteria": [
                {
                    "criterion": "Critical analysis",
                    "weight_percent": 50.0,
                    "top_band_description": "Sustained critical engagement.",
                }
            ],
            "gather_floor": 6,
        }
        expected_sha = content_sha256(raw)
        loaded = AssignmentContract.from_dict(raw)
        assert loaded.referencing_style == "harvard_ctr"
        assert "referencing_style" not in loaded.to_dict()
        assert loaded.content_sha256() == expected_sha

    def test_programme_referencing_record_lists_harvard_au(self) -> None:
        rec = referencing_record()
        assert "harvard_au" in rec.get("supported_styles", [])  # type: ignore[operator]
        docs = rec.get("docs")
        assert isinstance(docs, dict)
        assert docs.get("harvard_au") == "docs/referencing-harvard-au.md"


class TestGuardedBriefDetection:
    @pytest.mark.parametrize(
        ("brief", "expected_style"),
        [
            # Rule 1: Explicit CTR / UK Harvard wins even on an AU cover sheet
            (
                "UNSW Sydney — ARTS2090 Assessment Brief\n"
                "Referencing: Use Cite Them Right Harvard referencing.\n",
                "harvard_ctr",
            ),
            (
                "University of Sydney\nReferencing style: Cite Them Right (12th ed.)\n",
                "harvard_ctr",
            ),
            (
                "Monash University\nReferencing: Use UK Harvard referencing.\n",
                "harvard_ctr",
            ),
            (
                "UNSW Sydney\nUse CTR Harvard throughout.\n",
                "harvard_ctr",
            ),
            # Rule 2: Explicit AU / AGPS / UNSW Harvard
            ("Referencing: Use Australian Harvard referencing.", "harvard_au"),
            ("Referencing: Follow AGPS Harvard guidelines.", "harvard_au"),
            ("Referencing: Use AGPS 6th edition author-date style.", "harvard_au"),
            ("Referencing: Use UNSW Harvard style.", "harvard_au"),
            ("Referencing: Follow UTS Harvard referencing.", "harvard_au"),
            # Rule 3: Bare Harvard + AU university cue in referencing/rubric/header context
            (
                "UNSW Sydney — Faculty of Arts\nARTS2090 Assessment 2\n"
                "Referencing: Use Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "University of New South Wales\nModule Brief\nUse Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "Referencing: Follow the University of Sydney Harvard guide.\n",
                "harvard_au",
            ),
            (
                "RMIT University — Course Assessment\nReferencing: Harvard.\n",
                "harvard_au",
            ),
            (
                "Swinburne University of Technology\nAssessment Rubric\nUse Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "University of South Australia\nReferencing: Harvard style.\n",
                "harvard_au",
            ),
            (
                "University of Adelaide\nReferencing: Use Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "University of Western Australia\nReferencing: Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "Flinders University\nMarking Criteria: Consistent Harvard referencing.\n",
                "harvard_au",
            ),
            (
                "Monash University\nReferencing: Use Harvard style.\n",
                "harvard_au",
            ),
            (
                "Australian National University\nReferencing: Harvard.\n",
                "harvard_au",
            ),
            (
                "University of Newcastle\nGuide: https://libguides.newcastle.edu.au/harvard\n"
                "Referencing: Use Harvard referencing.\n",
                "harvard_au",
            ),
            # Rule 4: Bare Harvard or UK/HK universities stay harvard_ctr
            ("Referencing: Use Harvard referencing.", "harvard_ctr"),
            ("University of Manchester\nReferencing: Use Harvard referencing.", "harvard_ctr"),
            ("HKU Business School\nReferencing: Use Harvard referencing.", "harvard_ctr"),
            ("CUHK\nReferencing: Harvard style.", "harvard_ctr"),
            ("PolyU\nReferencing: Harvard style.", "harvard_ctr"),
            ("UCL\nReferencing: Harvard style.", "harvard_ctr"),
        ],
    )
    def test_precedence_rules(self, brief: str, expected_style: str) -> None:
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == [expected_style]
        assert det["recommended_style"] == expected_style
        assert det["choice_required"] is False
        assert referencing_style_notice(brief) is None

    @pytest.mark.parametrize(
        "brief",
        [
            # Publisher names must NOT trigger AU detection
            (
                "Referencing: Use Harvard referencing.\n"
                "Core text published by Sydney University Press and UNSW Press.\n"
            ),
            (
                "Referencing: Use Harvard referencing.\n"
                "Published by University of Sydney Press and Monash University Publishing.\n"
            ),
            (
                "Referencing: Use Harvard referencing.\n"
                "See ANU ePRESS and University of Adelaide Press volumes.\n"
            ),
            # Reading list / References section must be ignored
            (
                "Referencing: Use Harvard referencing.\n\n"
                "Recommended Reading\n"
                "Karskens, G 1997, The Rocks, University of New South Wales, Sydney.\n"
                "Smith, JA 2020, 'Policy', University of Sydney, accessed 1 May 2024, "
                "<https://student.unsw.edu.au/guide>.\n"
            ),
            (
                "Referencing: Use Harvard referencing.\n\n"
                "Further reading:\n"
                "Monash University (2022) Annual Report. Melbourne: Monash University.\n"
            ),
            # Bare surnames / cities must NEVER trigger AU detection
            (
                "Question: Evaluate John Curtin's leadership in Sydney, Adelaide, Melbourne, "
                "and Flinders Street development.\nReferencing: Use Harvard referencing.\n"
            ),
            (
                "Question: Compare Alfred Deakin and Matthew Flinders.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
            # Retired / non-Harvard-teaching AU unis must NOT flip bare Harvard
            ("Deakin University\nReferencing: Use Harvard referencing.\n"),
            ("University of Melbourne\nReferencing: Use Harvard referencing.\n"),
            ("Curtin University\nReferencing: Use Harvard referencing.\n"),
            ("University of Technology Sydney (UTS)\nReferencing: Use Harvard referencing.\n"),
            # Ambiguous University of Newcastle without .edu.au stays harvard_ctr
            ("University of Newcastle\nReferencing: Use Harvard referencing.\n"),
            # Dual-region UK/HK + AU briefs refuse to flip to harvard_au
            ("Joint Programme: UCL and UNSW Sydney\nReferencing: Use Harvard referencing.\n"),
            ("Partnership: HKU and Monash University\nReferencing: Use Harvard referencing.\n"),
            # Case study / question prose mentioning an AU uni stays harvard_ctr
            (
                "Case study: A 2022 study at the University of Sydney examined urban heat.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
            (
                "Question: Critically evaluate research published by Monash University on grids.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
        ],
    )
    def test_hostile_negatives_stay_harvard_ctr(self, brief: str) -> None:
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["harvard_ctr"]
        assert det["recommended_style"] == "harvard_ctr"
        assert det["choice_required"] is False

    def test_unsw_cover_sheet_without_harvard_selects_no_style(self) -> None:
        brief = (
            "UNSW Sydney — Faculty of Business\n"
            "ECON1101 Assignment Brief\n"
            "Word count: 2,000 words.\n"
            "Question: Analyse monetary policy transmission.\n"
        )
        det = detect_referencing_styles(brief)
        assert det["detected_styles"] == []
        assert det["supported_styles"] == []
        assert det["choice_required"] is False

    def test_harvard_university_non_ref_guard(self) -> None:
        brief = "Harvard University published a working paper on climate risk. Use APA 7th."
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["apa7"]
        assert det["choice_required"] is False
        assert brief_contradictions(brief) == []

    @pytest.mark.parametrize(
        "brief",
        [
            "Do not use UNSW Harvard; use APA 7th.",
            "Do not use Cite Them Right Harvard; use APA 7th.",
            "Use APA 7th instead of Australian Harvard.",
            "Avoid AGPS Harvard and format in APA 7th.",
            "UNSW Harvard referencing is not accepted; use APA 7th.",
        ],
    )
    def test_unified_negation_and_no_false_contradiction(self, brief: str) -> None:
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["apa7"]
        assert det["choice_required"] is False
        assert brief_contradictions(brief) == []

    def test_aglc_is_unsupported_never_harvard_au(self) -> None:
        brief = "UNSW Sydney Law\nReferencing: Use AGLC4 referencing.\n"
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == []
        assert any("aglc" in item.casefold() for item in det["unsupported_styles"])
        notice = referencing_style_notice(brief)
        assert notice is not None
        assert "Harvard (Australian / UNSW)" in notice

    def test_mixed_harvard_or_apa_resolves_au_vs_uk_variant(self) -> None:
        au_brief = "UNSW Sydney\nReferencing: Use Harvard or APA 7th.\n"
        det_au = detect_referencing_styles(au_brief)
        assert det_au["choice_required"] is True
        assert det_au["supported_styles"] == ["harvard_au", "apa7"]
        assert det_au["supported_style_options"] == [
            {"style_id": "harvard_au", "display_name": "Harvard (Australian / UNSW)"},
            {"style_id": "apa7", "display_name": "APA 7th Edition"},
        ]

        uk_brief = "HKU\nReferencing: Use Harvard or APA 7th.\n"
        det_uk = detect_referencing_styles(uk_brief)
        assert det_uk["choice_required"] is True
        assert det_uk["supported_styles"] == ["harvard_ctr", "apa7"]
        assert det_uk["supported_style_options"] == [
            {"style_id": "harvard_ctr", "display_name": "Harvard (Cite Them Right, UK)"},
            {"style_id": "apa7", "display_name": "APA 7th Edition"},
        ]


class TestWriterMarkersAndAnnotationProse:
    @pytest.mark.parametrize(
        ("clause", "expected"),
        [
            ("Brown 1998, cited in Smith 2020", ("Brown", "1998", "Smith 2020")),
            (
                "Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35",
                ("Gibbs", "1981", "Bowden & Marton 1998, p. 35"),
            ),
            ("Brown, 1998, cited in @S1, p. 12", ("Brown", "1998", "@S1, p. 12")),
            ("ArtsNSW n.d.a, cited in Smith 2020", ("ArtsNSW", "n.d.a", "Smith 2020")),
        ],
    )
    def test_parse_secondary_citation_clause_comma_optional(
        self, clause: str, expected: tuple[str, str, str]
    ) -> None:
        assert parse_secondary_citation_clause(clause) == expected

    @pytest.mark.parametrize(
        "line",
        [
            "Smith, JA 2020, 'Urban housing reform', Journal of Urban Policy, vol. 12, no. 3, pp. 45-60, DOI:10.1234/utr.2020.",
            "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Melbourne.",
            "Hudson, W & Bolton, G (eds) 1997, Creating Australia, Allen & Unwin, Sydney.",
            "Australian Bureau of Statistics 2005, Year book Australia, Cat. no. 1301.0, ABS, Canberra.",
            "Gillard, J 2016, 'Policy update', Twitter post, 7 March, accessed 15 April 2016, <https://example.org/post>.",
            "Author, JA 2020, 'Housing markets', PhD thesis, UNSW Sydney.",
            "Example Org 2024, National strategy, Example Org, accessed 12 May 2024, <https://example.org/strategy>.",
        ],
    )
    def test_is_reference_line_and_gate1_catch_unsw_references(self, line: str) -> None:
        assert is_reference_line(line) is True
        issue = check_writer_text(line)
        assert issue is not None
        assert issue.code == "references-from-model"

    @pytest.mark.parametrize(
        "prose",
        [
            "In 2020, Australian cities expanded public transport networks.",
            "Australia 2020, however, saw rapid economic shifts across states.",
            "In Washington, DC 2020, policymakers met to review housing targets.",
        ],
    )
    def test_is_reference_line_does_not_false_positive_on_prose(self, prose: str) -> None:
        assert is_reference_line(prose) is False

    def test_annotation_prose_strips_no_comma_citation_and_rejects_unsw_cite_only(self) -> None:
        source = {
            "id": "S1",
            "author": "Smith, Jane",
            "year": "2020",
            "title": "Urban housing reform",
            "journal": "Journal of Urban Policy",
            "volume": "12",
            "issue": "3",
            "pages": "45-60",
            "doi": "10.1234/utr.2020",
        }
        cite_only = "(Smith 2020)"
        issues = prose_issues(
            "S1 annotation",
            source,
            "Urban housing reform examined zoning changes.",
            cite_only,
            annotation=True,
        )
        assert any(item["code"] == "annotation-prose" for item in issues)

        unsw_ref_only = (
            "Smith, J 2020, 'Urban housing reform', Journal of Urban Policy, "
            "vol. 12, no. 3, pp. 45-60, DOI:10.1234/utr.2020."
        )
        issues_ref = prose_issues(
            "S1 annotation",
            source,
            "Urban housing reform examined zoning changes.",
            unsw_ref_only,
            annotation=True,
            referencing_style="harvard_au",
        )
        assert any(item["code"] == "annotation-prose" for item in issues_ref)


class TestHarvardAuWordRenderAndV2Relink:
    def test_word_render_and_v2_relink_roundtrip(self, tmp_path: Path) -> None:
        sources: list[dict[str, Any]] = [
            {
                "source_id": "S1",
                "title": "Urban housing reform",
                "authors": ["Smith, Alan Kenneth"],
                "year": "1979",
                "journal": "Australian Urban Studies",
                "volume": "10",
                "issue": "2",
                "pages": "12-28",
                "doi": "10.1234/aus.1979",
                "source_type": "journal_article",
            },
            {
                "source_id": "S2",
                "title": "Regional transport systems",
                "authors": ["Smith, Brian"],
                "year": "1979",
                "journal": "Transport Review",
                "volume": "4",
                "issue": "1",
                "pages": "1-14",
                "doi": "10.1234/tr.1979",
                "source_type": "journal_article",
            },
            {
                "source_id": "S3",
                "title": "Year book Australia",
                "authors": ["Australian Bureau of Statistics"],
                "organisation_abbreviation": "ABS",
                "year": "2005",
                "report_number": "Cat. no. 1301.0",
                "publisher": "ABS",
                "place": "Canberra",
                "source_type": "report",
            },
            {
                "source_id": "S4",
                "title": "Arts funding overview",
                "authors": ["ArtsNSW"],
                "year": "",
                "url": "https://example.org/arts",
                "accessed": "10 May 2024",
                "source_type": "webpage",
            },
            {
                "source_id": "S5",
                "title": "Higher education learning",
                "authors": ["Bowden, John", "Marton, Ference"],
                "year": "1998",
                "publisher": "Kogan Page",
                "place": "London",
                "source_type": "book",
            },
        ]
        draft = {
            "title": "Sydney Housing Policy",
            "referencing_style": "harvard_au",
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        (
                            "Earlier evidence from Smith, A K [@S1, pp. 12-15] and "
                            "Smith, B [@S2] established the baseline."
                        ),
                        (
                            "National figures from [@S3] confirm growth, and later tables from "
                            "[@S3, p. 4] reinforce this trend."
                        ),
                        (
                            "Undated cultural data [@S4] and secondary theory "
                            "[Gibbs, 1981, cited in @S5, p. 35] frame the review."
                        ),
                    ],
                }
            ],
        }
        reqs = {
            "title": "Sydney Housing Policy",
            "referencing_style": "harvard_au",
        }

        docx_bytes, wc = render_word_document(draft, sources, reqs)
        assert wc == count_rendered_word_breakdown(draft, sources, reqs)[0]
        paras = _docx_paragraphs(docx_bytes)
        body_text = "\n".join(paras)

        # Zero doubled narrative author in harvard_au
        assert "Smith, A K (1979, pp. 12-15)" in body_text
        assert "Smith, A K (Smith" not in body_text
        assert "Smith, B (1979)" in body_text
        assert "Smith, B (Smith" not in body_text

        # UNSW group first-mention -> subsequent abbreviation
        assert "(Australian Bureau of Statistics 2005)" in body_text
        assert "(ABS 2005, p. 4)" in body_text

        # UNSW n.d. (never no date) and secondary citation without author-year comma
        assert "(ArtsNSW n.d.)" in body_text
        assert "no date" not in body_text
        assert "(Gibbs 1981, cited in Bowden & Marton 1998, p. 35)" in body_text

        # References rendered in UNSW format (unparenthesized year + comma, DOI:10.xxxx, <URL>)
        assert "Smith, AK 1979, 'Urban housing reform', Australian Urban Studies," in body_text
        assert "DOI:10.1234/aus.1979." in body_text
        assert (
            "ArtsNSW n.d., Arts funding overview, accessed 10 May 2024, <https://example.org/arts>."
            in body_text
        )

        # Verify Version 2 messy-edit re-link:
        # 1) Edit a Word CITATION field page range dash from "-" to en-dash "–" (must NOT discard @S1!)
        # 2) Add plain-text UNSW citations (inverted initials, group first-mention, n.d., secondary)
        # 3) Remove the "References" heading to test headingless UNSW reference stripping
        doc = Document(io.BytesIO(docx_bytes))
        for para in doc.paragraphs:
            for run in para.runs:
                if "12-15" in run.text:
                    run.text = run.text.replace("12-15", "12\u201315")
            if para.text.strip() == "References":
                para._element.getparent().remove(para._element)
                break
        # Insert a messy plain-text paragraph right after Introduction body paragraphs
        intro_insert = doc.paragraphs[2]
        extra = intro_insert.insert_paragraph_before(
            "Plain edits cite (Smith, A K 1979), Australian Bureau of Statistics (ABS 2005), "
            "(ArtsNSW n.d.), and (Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)."
        )
        assert extra is not None
        edited_path = tmp_path / "edited-v2.docx"
        doc.save(str(edited_path))

        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban housing reform",
                    authors=("Smith, Alan Kenneth",),
                    year="1979",
                    journal="Australian Urban Studies",
                    volume="10",
                    issue="2",
                    pages="12-28",
                    doi="10.1234/aus.1979",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Regional transport systems",
                    authors=("Smith, Brian",),
                    year="1979",
                    journal="Transport Review",
                    volume="4",
                    issue="1",
                    pages="1-14",
                    doi="10.1234/tr.1979",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="Year book Australia",
                    authors=("Australian Bureau of Statistics",),
                    organisation_abbreviation="ABS",
                    year="2005",
                    report_number="Cat. no. 1301.0",
                    publisher="ABS",
                    place="Canberra",
                    source_type="report",
                ),
                EvidenceRecord(
                    source_id="S4",
                    title="Arts funding overview",
                    authors=("ArtsNSW",),
                    year="",
                    url="https://example.org/arts",
                    accessed="10 May 2024",
                    source_type="webpage",
                ),
                EvidenceRecord(
                    source_id="S5",
                    title="Higher education learning",
                    authors=("Bowden, John", "Marton, Ference"),
                    year="1998",
                    publisher="Kogan Page",
                    place="London",
                    source_type="book",
                ),
            ),
        )
        contract = _sample_contract("harvard_au")
        parent = ManuscriptIR(
            sequence_id="ARTS2090-1",
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title="Sydney Housing Policy",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s-1",
                                text="Earlier evidence.",
                                origin="student_complete",
                            ),
                        ),
                    ),
                ),
            ),
        )
        result = import_edited_word_manuscript(
            edited_path,
            sequence_id="ARTS2090-2",
            parent_manuscript=parent,
            contract=contract,
            evidence=evidence,
            referencing_style="harvard_au",
        )
        imported_text = "\n".join(
            s.text for sec in result.manuscript.sections for para in sec.paragraphs for s in para
        )
        assert result.unrecognized_citations == ()
        # En-dash CITATION field preserved its @S1 link!
        assert "@S1, pp. 12-15" in imported_text or "@S1, pp. 12\u201315" in imported_text
        # Plain-text UNSW citations re-linked cleanly
        assert "[@S1]" in imported_text
        assert "@S3" in imported_text
        assert "[@S4]" in imported_text
        assert "[Gibbs, 1981, cited in @S5, p. 35]" in imported_text
        # Headingless UNSW reference lines were stripped and did not leak into body
        assert result.stripped_reference_lines >= 4
        assert "DOI:10.1234/aus.1979" not in imported_text
        assert "Kogan Page, London" not in imported_text

    def test_explicit_markdown_references_use_active_harvard_au_style(self) -> None:
        sources = [
            {
                "source_id": "S1",
                "title": "The Rocks: life in early Sydney",
                "authors": ["Karskens, Grace"],
                "year": "1997",
                "publisher": "Melbourne University Press",
                "place": "Melbourne",
                "source_type": "book",
            },
            {
                "source_id": "S2",
                "title": "Housing futures",
                "authors": ["Smith, Jane"],
                "year": "2020",
                "institution": "UNSW Sydney",
                "genre": "PhD thesis",
                "source_type": "thesis",
            },
        ]
        draft = {
            "title": "Explicit Refs",
            "referencing_style": "harvard_au",
            "sections": [{"heading": "Introduction", "paragraphs": ["Plain body text."]}],
            "references_markdown": [
                "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Melbourne.",
                "Smith, J 2020, 'Housing futures', PhD thesis, UNSW Sydney.",
            ],
        }
        docx_bytes, _ = render_word_document(
            draft,
            sources,
            {"title": "Explicit Refs", "referencing_style": "harvard_au"},
            strict_body_markers=False,
        )
        book_runs = _docx_runs_for_text(docx_bytes, "Karskens, G 1997")
        assert any(
            italic and "The Rocks: life in early Sydney" in text for text, italic in book_runs
        )
        thesis_runs = _docx_runs_for_text(docx_bytes, "Smith, J 2020")
        # UNSW thesis title stays roman (never wrongly italicized by CTR heuristics)
        assert thesis_runs
        assert not any(italic for _text, italic in thesis_runs)


class TestMcpIntakeAndCampCiteHarvardAu:
    def test_mcp_camp_cite_styles_generate_check_convert_harvard_au(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.mcp.tool_camp_cite import handle_camp_cite
        from essay_writer.workspace import paths as ws_paths

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)

        styles_res = handle_camp_cite({"action": "styles"})
        assert styles_res.structured_content["ok"] is True
        style_ids = {item["style_id"] for item in styles_res.structured_content["data"]["styles"]}
        assert {"harvard_ctr", "harvard_au", "apa7"} <= style_ids

        gen_res = handle_camp_cite(
            {
                "action": "generate",
                "style_id": "harvard_au",
                "sources": [
                    {
                        "source_type": "book",
                        "authors": ["Karskens, Grace"],
                        "year": "1997",
                        "title": "The Rocks: life in early Sydney",
                        "publisher": "Melbourne University Press",
                        "place": "Melbourne",
                    }
                ],
            }
        )
        assert gen_res.structured_content["ok"] is True
        assert gen_res.structured_content["data"]["style_id"] == "harvard_au"
        assert "Karskens, G 1997" in gen_res.structured_content["data"]["entries"][0]["text"]

        # Missing target_style error mentions harvard_au too
        with pytest.raises(ValueError, match="harvard_au"):
            handle_camp_cite({"action": "convert", "text": "Body (Smith 2020)."})

    def test_mcp_intake_read_brief_renders_dynamic_au_choice_options(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.mcp.tool_intake import handle_intake
        from essay_writer.workspace import paths as ws_paths

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)
        monkeypatch.setattr("essay_writer.mcp.tool_intake.work_dir", lambda eid: ws / eid)
        (ws / "ARTS2090-1").mkdir(parents=True)

        res = handle_intake(
            {
                "action": "read_brief",
                "essay_id": "ARTS2090-1",
                "brief_text": "UNSW Sydney\nReferencing: Use Harvard or APA 7th.\n",
            }
        )
        assert res.structured_content["ok"] is True
        summary = res.structured_content["summary"]
        assert "Harvard (Australian / UNSW)" in summary
        assert "APA 7th Edition" in summary
        assert "Harvard (Cite Them Right, UK)" not in summary
        det = res.structured_content["data"]["referencing_style_detection"]
        assert det["choice_required"] is True
        assert det["supported_style_options"] == [
            {"style_id": "harvard_au", "display_name": "Harvard (Australian / UNSW)"},
            {"style_id": "apa7", "display_name": "APA 7th Edition"},
        ]

    def test_mcp_intake_save_contract_switch_reports_word_count_and_rejects_bad_style(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.mcp.tool_intake import handle_intake
        from essay_writer.workspace import paths as ws_paths

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)
        monkeypatch.setattr("essay_writer.mcp.tool_intake.work_dir", lambda eid: ws / eid)

        res = handle_intake(
            {
                "action": "save_contract",
                "essay_id": "ARTS2090-1",
                "question": "Evaluate urban housing policy in Sydney.",
                "genre": "essay",
                "referencing_style": "harvard_au",
                "min_words": 1800,
                "max_words": 2200,
                "target_words": 2000,
                "required_headings": ["Introduction", "Analysis", "Conclusion"],
            }
        )
        assert res.structured_content["ok"] is True
        assert res.structured_content["data"]["referencing_style"] == "harvard_au"
        assert (
            res.structured_content["data"]["referencing_style_display_name"]
            == "Harvard (Australian / UNSW)"
        )

        # Unaliased bare 'agps' is cleanly rejected
        with pytest.raises(ValueError, match="referencing_style"):
            handle_intake(
                {
                    "action": "save_contract",
                    "essay_id": "ARTS2090-2",
                    "question": "Evaluate urban housing policy in Sydney.",
                    "genre": "essay",
                    "referencing_style": "agps",
                    "min_words": 1800,
                    "max_words": 2200,
                    "target_words": 2000,
                    "required_headings": ["Introduction"],
                }
            )


class TestAdditionalEdgeCasesAndSafety:
    def test_reading_list_followed_by_marking_criteria_still_detects_harvard_au(self) -> None:
        brief = (
            "Recommended Reading\n"
            "Smith, J 2020, 'Example', University of Manchester Press.\n\n"
            "## Marking Criteria\n"
            "Referencing: Use UNSW Harvard referencing throughout.\n"
        )
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["harvard_au"]
        assert det["recommended_style"] == "harvard_au"

    def test_brief_detection_linear_time_on_adversarial_inputs(self) -> None:
        import time

        adversarial = (
            "UNSW Sydney — Assessment Brief\n"
            + ("a." * 2000)
            + "com\n"
            + ("Harvard " + "x" * 200 + "\n") * 20
            + "Referencing: Use Harvard referencing.\n"
        )
        start = time.process_time()
        det = detect_referencing_styles(adversarial)
        elapsed = time.process_time() - start
        assert elapsed < 2.0
        assert det["supported_styles"] == ["harvard_au"]

    def test_narrative_author_strip_handles_and_vs_amp_and_org_abbreviations(self) -> None:
        sources = [
            {
                "source_id": "S1",
                "title": "Dual author study",
                "authors": ["Gerster, Robin", "Basset, Jan"],
                "year": "1987",
                "publisher": "Allen & Unwin",
                "place": "Sydney",
                "source_type": "book",
            },
            {
                "source_id": "S2",
                "title": "Year book Australia",
                "authors": ["Australian Bureau of Statistics"],
                "organisation_abbreviation": "ABS",
                "year": "2005",
                "publisher": "ABS",
                "place": "Canberra",
                "source_type": "report",
            },
        ]
        draft = {
            "title": "Narrative Strip Check",
            "referencing_style": "harvard_au",
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        "As Gerster and Basset [@S1, p. 12] argue, context matters.",
                        "First Australian Bureau of Statistics [@S2] reported growth, and later ABS [@S2, p. 9] updated figures.",
                    ],
                }
            ],
        }
        docx_bytes, _ = render_word_document(
            draft,
            sources,
            {"title": "Narrative Strip Check", "referencing_style": "harvard_au"},
        )
        text = "\n".join(_docx_paragraphs(docx_bytes))
        assert "Gerster and Basset (1987, p. 12)" in text
        assert "Gerster and Basset (Gerster" not in text
        assert "Australian Bureau of Statistics (2005)" in text
        assert "Australian Bureau of Statistics (Australian" not in text
        assert "ABS (2005, p. 9)" in text
        assert "ABS (ABS" not in text

    def test_essay_draft_download_annotation_uses_contract_harvard_au_style(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.store.sequence_db import SequenceStore
        from essay_writer.word.essay_draft import download_annotation
        from essay_writer.workspace import paths as ws_paths

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)
        store = SequenceStore("ARTS2090-1")
        store.save_contract(_sample_contract("harvard_au"), actor="student", summary="save au")

        out_docx = tmp_path / "annotation.docx"
        download_annotation(
            out_docx,
            [
                {
                    "id": "S1",
                    "author": "Karskens, Grace",
                    "year": "1997",
                    "title": "The Rocks: life in early Sydney",
                    "publisher": "Melbourne University Press",
                    "place": "Melbourne",
                    "source_type": "book",
                }
            ],
            essay_id="ARTS2090-1",
        )
        paras = _docx_paragraphs(out_docx.read_bytes())
        assert any(
            "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Melbourne."
            in p
            for p in paras
        )

    def test_word_import_stacked_initials_and_narrative_secondary_with_primary_locator(
        self, tmp_path: Path
    ) -> None:
        doc = Document()
        doc.add_heading("Introduction", level=1)
        doc.add_paragraph(
            "Earlier work (Smith, A K 1979) and Gibbs (1981, p. 39, cited in Bowden & Marton 1998, p. 35) agree."
        )
        path = tmp_path / "messy-stacked.docx"
        doc.save(str(path))

        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban housing reform",
                    authors=("Smith, AK",),
                    year="1979",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Regional transport",
                    authors=("Smith, B",),
                    year="1979",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="Higher education learning",
                    authors=("Bowden, John", "Marton, Ference"),
                    year="1998",
                    source_type="book",
                ),
            )
        )
        contract = _sample_contract("harvard_au")
        parent = ManuscriptIR(
            sequence_id="ARTS2090-1",
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title="Test",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s-1",
                                text="Draft.",
                                origin="student_complete",
                            ),
                        ),
                    ),
                ),
            ),
        )
        result = import_edited_word_manuscript(
            path,
            sequence_id="ARTS2090-2",
            parent_manuscript=parent,
            contract=contract,
            evidence=evidence,
            referencing_style="harvard_au",
        )
        imported = "\n".join(
            s.text for sec in result.manuscript.sections for para in sec.paragraphs for s in para
        )
        assert result.unrecognized_citations == ()
        assert "[@S1]" in imported
        assert "[Gibbs, 1981, p. 39, cited in @S3, p. 35]" in imported


class TestBriefDetectionAndComplexityRegressions:
    def test_brief_contradictions_ignores_reading_list_and_references_sections(self) -> None:
        brief = (
            "Referencing: Use Harvard referencing.\n"
            "References\n"
            "Smith, J 2020, The Harvard guide to APA style, Press, Sydney.\n"
        )
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["harvard_ctr"]
        assert brief_contradictions(brief) == []

    @pytest.mark.parametrize(
        "brief",
        [
            (
                "ASSESSMENT BRIEF\n"
                "Compare the University of Sydney and Harvard University in your answer.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
            (
                "ASSESSMENT BRIEF\n"
                "Discuss the role of the University of Sydney in urban policy.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
            (
                "ASSESSMENT BRIEF\n"
                "Analyse data from https://www.monash.edu.au/ to answer the question.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
            (
                "ASSESSMENT BRIEF\n"
                "The University of Sydney offers several urban planning degrees.\n"
                "Referencing: Use Harvard referencing.\n"
            ),
        ],
    )
    def test_au_cue_in_essay_prompt_prose_stays_harvard_ctr(self, brief: str) -> None:
        det = detect_referencing_styles(brief)
        assert det["supported_styles"] == ["harvard_ctr"]
        assert det["recommended_style"] == "harvard_ctr"

    def test_domain_and_line_guard_redos_stay_strictly_linear(self) -> None:
        import time

        dot_bomb = "a." * 8_000 + "com\nReferencing: Use Harvard referencing.\n"
        t0 = time.process_time()
        det_dot = detect_referencing_styles(dot_bomb)
        assert time.process_time() - t0 < 0.5
        assert det_dot["supported_styles"] == ["harvard_ctr"]

        unsw_sentence_bomb = (
            "UNSW. " * 10_000 + "case study\nReferencing: Use Harvard referencing.\n"
        )
        t1 = time.process_time()
        det_unsw = detect_referencing_styles(unsw_sentence_bomb)
        assert time.process_time() - t1 < 0.5
        assert det_unsw["supported_styles"] == ["harvard_ctr"]

        ucl_sentence_bomb = "UCL. " * 10_000 + "case study\nReferencing: Use Harvard referencing.\n"
        t2 = time.process_time()
        det_ucl = detect_referencing_styles(ucl_sentence_bomb)
        assert time.process_time() - t2 < 0.5
        assert det_ucl["supported_styles"] == ["harvard_ctr"]

    def test_research_forwards_contract_referencing_style_to_annotation_notes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.research import research as research_mod
        from essay_writer.store.sequence_db import SequenceStore
        from essay_writer.workspace import paths as ws_paths

        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)
        store = SequenceStore("ARTS2090-1")
        store.save_contract(_sample_contract("harvard_au"), actor="student", summary="save au")

        captured_styles: list[str | None] = []
        real_annotation_notes = research_mod.annotation_notes

        def spy_annotation_notes(*args: Any, **kwargs: Any) -> Any:
            captured_styles.append(kwargs.get("referencing_style"))
            return real_annotation_notes(*args, **kwargs)

        monkeypatch.setattr(research_mod, "annotation_notes", spy_annotation_notes)

        src_text = "Urban housing reform examined zoning changes across metropolitan Sydney."
        src_file = ws / "ARTS2090-1" / "uploads" / "karskens.txt"
        src_file.parent.mkdir(parents=True, exist_ok=True)
        src_file.write_text(src_text, encoding="utf-8")

        raw_sources = [
            {
                "id": "S1",
                "title": "The Rocks: life in early Sydney",
                "author": "Karskens, Grace",
                "year": "1997",
                "publisher": "Melbourne University Press",
                "place": "Melbourne",
                "source_type": "book",
                "locator": "ARTS2090-1/uploads/karskens.txt",
                "annotation": (
                    "Karskens, G 1997, The Rocks: life in early Sydney, "
                    "Melbourne University Press, Melbourne."
                ),
            }
        ]
        res = research_mod.essay_research_summary(
            "ARTS2090-1",
            topic="Sydney housing policy",
            step="preview",
            sources=raw_sources,
            claims=[{"source_id": "S1", "claim": "Urban housing reform examined zoning changes."}],
        )
        assert res.get("ok") is False
        assert captured_styles == ["harvard_au"]


class TestEssayWriterAuditRegressions:
    def test_render_narrative_nd_multi_org_disambig_and_oxford_comma(self, tmp_path: Path) -> None:
        sources = [
            {
                "source_id": "S1",
                "title": "Arts funding",
                "author": "ArtsNSW",
                "organisation": True,
                "year": "",
                "source_type": "webpage",
                "url": "https://example.org/arts",
                "accessed": "10 May 2024",
            },
            {
                "source_id": "S2",
                "title": "Year book 2005",
                "author": "Australian Bureau of Statistics",
                "organisation": True,
                "organisation_abbreviation": "ABS",
                "year": "2005",
                "source_type": "report",
            },
            {
                "source_id": "S3",
                "title": "Year book 2008",
                "author": "Australian Bureau of Statistics",
                "organisation": True,
                "organisation_abbreviation": "ABS",
                "year": "2008",
                "source_type": "report",
            },
            {
                "source_id": "S4",
                "title": "Urban study",
                "authors": ["Smith, A K"],
                "year": "2020",
                "source_type": "book",
                "publisher": "MUP",
                "place": "Melbourne",
            },
            {
                "source_id": "S5",
                "title": "Rural study",
                "authors": ["Smith, J R"],
                "year": "2020",
                "source_type": "book",
                "publisher": "MUP",
                "place": "Melbourne",
            },
            {
                "source_id": "S6",
                "title": "Team study",
                "authors": ["Larsen, A", "Green, B", "Withers, C"],
                "year": "2021",
                "source_type": "book",
                "publisher": "MUP",
                "place": "Melbourne",
            },
            {
                "source_id": "S7",
                "title": "Method review",
                "authors": ["O'Sullivan, M"],
                "year": "2024",
                "source_type": "book",
                "publisher": "MUP",
                "place": "Melbourne",
            },
            {
                "source_id": "S8",
                "title": "Privacy Act 1988",
                "jurisdiction": "AU",
                "year": "1988",
                "source_type": "legislation",
            },
        ]
        draft = {
            "title": "Test",
            "referencing_style": "harvard_au",
            "sections": [
                {
                    "heading": "Introduction",
                    "paragraphs": [
                        (
                            "First [@S2] sets the stage. ArtsNSW [@S1, p. 5] notes grants. "
                            "Australian Bureau of Statistics [@S2; @S3] tracks data. "
                            "A K Smith [@S4, p. 5] and J R Smith [@S5, p. 2] differ. "
                            "Larsen, Green, and Withers [@S6, p. 5] agree. "
                            "Secondary [Popper, 1959, p. 41, cited in @S7, p. 22] and law [@S8, s. 13] apply."
                        ),
                    ],
                }
            ],
        }
        docx_bytes, _ = render_word_document(
            draft,
            sources,
            {"title": "Test", "referencing_style": "harvard_au"},
        )
        text = "\n".join(_docx_paragraphs(docx_bytes))
        assert "ArtsNSW (n.d., p. 5)" in text
        assert "ArtsNSW (ArtsNSW" not in text
        assert "Australian Bureau of Statistics (2005, 2008)" in text
        assert "A K Smith (2020, p. 5)" in text
        assert "Larsen, Green, and Withers (2021, p. 5)" in text
        assert "(Popper 1959, p. 41, cited in O'Sullivan 2024, p. 22)" in text
        assert "(Privacy Act 1988 (Cth), s. 13)" in text

        # Version 2 round-trip re-links both primary locator and AU legislation cleanly
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S7",
                    title="Method review",
                    authors=("O'Sullivan, M",),
                    year="2024",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S8",
                    title="Privacy Act 1988",
                    authors=(),
                    jurisdiction="AU",
                    year="1988",
                    source_type="legislation",
                ),
            )
        )
        v2_doc = Document()
        v2_doc.add_heading("Introduction", level=1)
        v2_doc.add_paragraph(
            "Secondary (Popper 1959, p. 41, cited in O'Sullivan 2024, p. 22) and "
            "(Privacy Act 1988 (Cth), s. 13) plus (Privacy Act 1988 (Cth)) apply."
        )
        v2_path = tmp_path / "v2_plain.docx"
        v2_doc.save(str(v2_path))
        contract = _sample_contract("harvard_au")
        parent = ManuscriptIR(
            sequence_id="ARTS2090-1",
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title="Test",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="s-1",
                                text="Draft.",
                                origin="student_complete",
                            ),
                        ),
                    ),
                ),
            ),
        )
        imp = import_edited_word_manuscript(
            v2_path,
            sequence_id="ARTS2090-2",
            parent_manuscript=parent,
            contract=contract,
            evidence=evidence,
            referencing_style="harvard_au",
        )
        imported = "\n".join(
            s.text for sec in imp.manuscript.sections for para in sec.paragraphs for s in para
        )
        assert imp.unrecognized_citations == ()
        assert "[Popper, 1959, p. 41, cited in @S7, p. 22]" in imported
        assert "[@S8, s. 13]" in imported
        assert "[@S8]" in imported

    def test_writer_markers_media_in_press_list_of_refs_and_placeless_book(self) -> None:
        from essay_writer.citations.textutil import is_reference_heading
        from essay_writer.citations.writer_markers import _reference_hits

        assert is_reference_heading("List of References") is True
        assert _reference_hits("List of References\n")

        for ref_line in (
            "My Brilliant Career, 1979, motion picture, NSWFC, Sydney.",
            "Lingua Franca 2007, podcast radio programme, ABC, 12 May.",
            "Four Corners 2020, television program, ABC, Sydney, 12 May.",
            "Smith, A in press a, 'Urban housing', Journal of Policy, vol. 1.",
            "Smith, A forthcoming b, 'Urban housing', Journal of Policy, vol. 1.",
            "Smith, A 2020, Urban housing policy, Melbourne University Press.",
        ):
            assert is_reference_line(ref_line) is True, ref_line
            assert _reference_hits(ref_line), ref_line

        # Negative prose guard: ordinary sentence mentioning motion picture is not a reference line
        assert is_reference_line("In 1979, motion picture technology changed rapidly.") is False

        # Linear-time ReDoS regression guard on space-padded reference tail
        import time

        t0 = time.process_time()
        assert is_reference_line("Smith, A. (2020) Title," + " " * 20_000 + "X") is False
        elapsed_20k = time.process_time() - t0
        assert elapsed_20k < 0.5, f"is_reference_line took {elapsed_20k:.3f}s on 20k spaces"

        t_8k_start = time.process_time()
        assert is_reference_line("Smith, A. (2020) Title," + " " * 8_000 + "X") is False
        elapsed_8k = time.process_time() - t_8k_start
        t_16k_start = time.process_time()
        assert is_reference_line("Smith, A. (2020) Title," + " " * 16_000 + "X") is False
        elapsed_16k = time.process_time() - t_16k_start
        assert elapsed_16k < 0.5 and elapsed_16k <= max(elapsed_8k * 4.0, 0.1)

    def test_brief_detection_uq_negation_cover_cues_and_lse_negative_guard(self) -> None:
        # UQ + prose guard override in rubric context
        uq_brief = (
            "Referencing: Explain and discuss your evidence using University of Queensland "
            "Harvard referencing style.\n"
        )
        assert detect_referencing_styles(uq_brief)["recommended_style"] == "harvard_au"

        # Cover header cues (UNSW Business School + CRICOS) + LSE in body prose must NOT override!
        unsw_lse_brief = (
            "UNSW Business School\n"
            "CRICOS Provider Code 00098G\n"
            "Assessment Brief\n"
            "The LSE index rose by 12% in 2023.\n"
            "Referencing: Use Harvard referencing.\n"
        )
        assert detect_referencing_styles(unsw_lse_brief)["recommended_style"] == "harvard_au"

        # Hyphenated AGPS-Harvard & post-word Harvard referencing (Australian)
        assert (
            detect_referencing_styles("Referencing: Use AGPS-Harvard style.")["recommended_style"]
            == "harvard_au"
        )
        assert (
            detect_referencing_styles("Use Harvard referencing (Australian).")["recommended_style"]
            == "harvard_au"
        )

        # Trailing negation aligned in both detect_referencing_styles and brief_contradictions
        neg_briefs = (
            "Use APA 7th referencing. Harvard (UNSW) referencing style is not accepted.",
            "Use APA 7th referencing. Harvard (Australian / UNSW) must not be used.",
            "Use Australian Harvard. APA 7th referencing style should not be used.",
        )
        for nb in neg_briefs:
            assert brief_contradictions(nb) == [], nb
        assert detect_referencing_styles(neg_briefs[0])["supported_styles"] == ["apa7"]
        assert detect_referencing_styles(neg_briefs[1])["supported_styles"] == ["apa7"]
        assert detect_referencing_styles(neg_briefs[2])["supported_styles"] == ["harvard_au"]

    def test_annotation_prose_rejects_unsw_stubs_and_saved_sources_styles(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from essay_writer.citations.annotation_prose import prose_issues
        from essay_writer.research import saved_sources
        from essay_writer.workspace import paths as ws_paths

        src = {
            "author": "Smith, Jane",
            "year": "2020",
            "title": "Urban housing reform",
            "container": "Journal of Urban Policy",
            "volume": "12",
            "issue": "3",
            "doi": "10.1234/utr.2020",
        }
        for stub in (
            "Smith, JA 2020, 'Urban housing reform', Journal of Urban Policy, vol. 12, no. 3, DOI:10.1234/utr.2020.",
            "Example Org 2024, National strategy, accessed 12 May 2024, <https://example.org/strategy>.",
            "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Melbourne.",
        ):
            issues = prose_issues(
                "S1", src, "Urban housing reform examined zoning.", stub, annotation=True
            )
            assert issues and issues[0]["code"] == "annotation-prose", stub

        with_prose = (
            "Example Org 2024, National strategy, accessed 12 May 2024, <https://example.org/strategy>. "
            "This policy outlines national priorities and directly supports the evaluation section."
        )
        assert (
            prose_issues(
                "S1", src, "National priorities and policy evaluation.", with_prose, annotation=True
            )
            == []
        )

        # saved_sources style routing (harvard_au + apa7) and _note_support skipping UNSW ref line
        ws = tmp_path / "ws_saved"
        ws.mkdir()
        monkeypatch.setattr(ws_paths, "workspace_root", lambda: ws)
        monkeypatch.setattr(saved_sources, "workspace_root", lambda: ws)
        monkeypatch.setattr(saved_sources, "work_dir", lambda eid: ws / "Essay-writer" / eid)
        au_ref = saved_sources.full_reference(src, referencing_style="harvard_au")
        assert "Smith, J 2020," in au_ref
        assert "DOI:10.1234/utr.2020." in au_ref

        rev_dir = saved_sources.review_dir("ARTS2090")
        rev_dir.mkdir(parents=True, exist_ok=True)
        note_file = rev_dir / "p1.md"
        note_file.write_text(
            "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Melbourne.\n\n"
            "This book examines early colonial Sydney housing patterns.\n",
            encoding="utf-8",
        )
        rel_note = "Essay-writer/ARTS2090/output/reviews/p1.md"
        assert (
            saved_sources._note_support(rel_note, "ARTS2090")
            == "This book examines early colonial Sydney housing patterns."
        )

        received = saved_sources.receive_sources(
            "ARTS2090",
            [
                {
                    "id": "p1",
                    "author": "ArtsNSW",
                    "organisation": True,
                    "year": "",
                    "title": "Annual grants",
                    "url": "https://example.org/grants",
                    "accessed": "10 May 2024",
                }
            ],
            {"p1": rel_note},
            referencing_style="harvard_au",
        )
        assert received["entries"][0]["in_text"] == "(ArtsNSW n.d.)"
        assert "no date" not in received["entries"][0]["in_text"].casefold()
        list_txt = saved_sources.student_list_text("ARTS2090", referencing_style="harvard_au")
        assert "(ArtsNSW n.d.)" in list_txt
        assert "no date" not in list_txt.casefold()
        apa_txt = saved_sources.student_list_text("ARTS2090", referencing_style="apa7")
        assert "(ArtsNSW, n.d.)" in apa_txt
