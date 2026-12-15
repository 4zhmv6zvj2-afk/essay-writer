"""Permanent regression tests for PDF quote, Word-import, consistency, and stylometry accuracy."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from docx import Document

from essay_writer.domain.consistency import audit_mechanical_consistency
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    WordBand,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    parse_section_markdown,
    quote_appears_in_text,
)
from essay_writer.domain.stylometry import audit_stylometry, standard_profile
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.word_import import import_edited_word_manuscript


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_manuscript(
    sections: tuple[tuple[str, str], ...],
    *,
    title: str = "Comparative Policy Evaluation",
) -> ManuscriptIR:
    built = tuple(
        parse_section_markdown(f"sec-{idx + 1}", heading, body)
        for idx, (heading, body) in enumerate(sections)
    )
    return ManuscriptIR(
        sequence_id="ACC201-1",
        revision=1,
        contract_sha256=_sha256("contract"),
        evidence_sha256=_sha256("evidence"),
        title=title,
        sections=built,
    )


class TestQuoteAndSecondaryAccuracy:
    @pytest.mark.parametrize(
        ("quote", "source_text"),
        [
            (
                "municipal decarbonisation targets require multi-year capital grants",
                "Evidence indicates that municipal decarbon-\nisation targets require multi-year capital grants.",
            ),
            (
                "organisational accountability improves retention rates",
                "Longitudinal surveys show organisa\u00adtional account\u00adability improves retention rates.",
            ),
            (
                "cost-benefit audits between 2015-2022 showed steady gains",
                "Regional cost\u2013benefit audits between 2015\u20132022 showed steady gains in reliability.",
            ),
            (
                "regional hubs doubled retention [\u2026] across manufacturing cohorts",
                "Shared regional hubs doubled retention among small engineering firms across manufacturing cohorts.",
            ),
            (
                "[T]he retention basins absorbed forty percent of peak winter discharge",
                "In storm events, the retention basins absorbed forty percent of peak winter discharge.",
            ),
        ],
    )
    def test_valid_pdf_quote_quirks_pass(self, quote: str, source_text: str) -> None:
        assert quote_appears_in_text(quote, source_text) is True

    @pytest.mark.parametrize(
        ("quote", "source_text"),
        [
            (
                "retention basins absorbed eighty percent of peak winter discharge",
                "In storm events, the retention basins absorbed forty percent of peak winter discharge.",
            ),
            (
                "[n]ever reduced downstream flood damage substantially",
                "Catchment restoration reduced downstream flood damage substantially during storms.",
            ),
        ],
    )
    def test_altered_or_fabricated_quotes_fail(self, quote: str, source_text: str) -> None:
        assert quote_appears_in_text(quote, source_text) is False

    def test_secondary_cited_in_handles_diacritics_and_catches_fabricated(self) -> None:
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Comparative Regional Policy",
                    authors=("Amina Okafor",),
                    year="2022",
                    locator="sources/S1.pdf",
                    printed_pages=("14",),
                    file_sha256=_sha256("S1"),
                ),
            )
        )
        src_text = (
            "Earlier institutional studies by Garc\u00eda (2008) highlighted fiscal continuity."
        )

        valid_ms = _make_manuscript(
            (
                (
                    "Analysis",
                    "Early governance theory noted continuity [Garcia, 2008, cited in @S1, p. 14].",
                ),
            )
        )
        valid_report = run_unified_gates(
            valid_ms,
            evidence=evidence,
            gathered_texts=(src_text,),
            source_texts_by_id={"S1": src_text},
            use_default_stylometry_profile=False,
        )
        assert not any(
            f.code == "citation-secondary-unverified"
            for f in (*valid_report.blockers, *valid_report.advisories)
        )

        fake_ms = _make_manuscript(
            (
                (
                    "Analysis",
                    "Classic theory urged centralisation [Pendleton, 1998, cited in @S1, p. 14].",
                ),
            )
        )
        fake_report = run_unified_gates(
            fake_ms,
            evidence=evidence,
            gathered_texts=(src_text,),
            source_texts_by_id={"S1": src_text},
            use_default_stylometry_profile=False,
        )
        assert any(
            f.code == "citation-secondary-unverified"
            for f in (*fake_report.blockers, *fake_report.advisories)
        )


class TestWordImportHarvardAccuracy:
    @staticmethod
    def _catalog_and_contract() -> tuple[EvidenceCatalog, AssignmentContract]:
        catalog = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    "S1", "Municipal Transit", ("Amina Okafor",), "2022", printed_pages=("14", "18")
                ),
                EvidenceRecord(
                    "S2",
                    "Clinical Intake",
                    ("Liam Gallagher", "Priya Nair"),
                    "2021",
                    printed_pages=("22", "25"),
                ),
                EvidenceRecord(
                    "S3",
                    "Employer Consortia",
                    ("Hannah Lindqvist", "Tomasz Kowalski", "Mei-Ling Chen"),
                    "2020",
                ),
                EvidenceRecord("S4", "Employer Levy", ("Lukas M\u00fcller",), "2021"),
                EvidenceRecord("S5", "Urban Bus Baselines", ("Amina Okafor",), "2020"),
                EvidenceRecord(
                    "S6", "Global Triage Standards", ("World Health Organization",), "2023"
                ),
                EvidenceRecord("S7", "Rail Capacity", ("David Patel",), "2021"),
                EvidenceRecord("S8", "Freight Scheduling", ("David Patel",), "2021"),
            )
        )
        contract = AssignmentContract(
            brief_sha256=_sha256("wi-brief"),
            rubric_sha256=None,
            genre="essay",
            question="Evaluate regional public policy outcomes.",
            word_band=WordBand(1000, 3000, 2000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Analysis",),
            rubric_criteria=(),
            gather_floor=4,
        )
        return catalog, contract

    def _import_paragraph(self, tmp_path: Path, paragraph: str) -> tuple[str, tuple[str, ...]]:
        evidence, contract = self._catalog_and_contract()
        docx_path = tmp_path / "edited.docx"
        doc = Document()
        doc.add_heading("Analysis", level=1)
        doc.add_paragraph(paragraph)
        doc.save(str(docx_path))
        result = import_edited_word_manuscript(
            docx_path,
            sequence_id="WI201-2",
            contract=contract,
            evidence=evidence,
            parent_manuscript=None,
        )
        body = " ".join(u.text for s in result.manuscript.sections for p in s.paragraphs for u in p)
        return body, result.unrecognized_citations

    @pytest.mark.parametrize(
        ("paragraph", "expected_ids"),
        [
            ("Okafor's (2022) evaluation confirms multi-year funding protects depots.", {"S1"}),
            ("Okafor\u2019s (2022, p. 14) study highlights regional maintenance gaps.", {"S1"}),
            ("Comparable evidence emerged (see also Gallagher and Nair, 2021, p. 22).", {"S2"}),
            ("Consortium retention improved (for example, Lindqvist, et al., 2020).", {"S3"}),
            ("Levy design shapes participation (Muller, 2021).", {"S4"}),
            ("Longitudinal evidence confirms funding gains (Okafor, 2020, 2022).", {"S1", "S5"}),
            ("Global triage standards emphasise oversight (WHO, 2023).", {"S6"}),
            ("Barker (2011, cited in Okafor, 2022, p. 18) set the baseline model.", {"S1"}),
        ],
    )
    def test_relinks_real_uk_harvard_variants(
        self, tmp_path: Path, paragraph: str, expected_ids: set[str]
    ) -> None:
        body, unrec = self._import_paragraph(tmp_path, paragraph)
        got_ids = {a.source_id for a in extract_citation_anchors(body)}
        assert got_ids == expected_ids
        assert unrec == ()

    def test_preserves_non_citations_and_flags_ambiguous_honestly(self, tmp_path: Path) -> None:
        body_non, unrec_non = self._import_paragraph(
            tmp_path,
            "Budget figures from (January 2022), (Table 1, 2022), and (Section 4, 2021) stayed flat.",
        )
        assert extract_citation_anchors(body_non) == ()
        assert unrec_non == ()

        body_amb, unrec_amb = self._import_paragraph(
            tmp_path,
            "Two competing datasets reported diverging trends (Patel, 2021).",
        )
        assert extract_citation_anchors(body_amb) == ()
        assert any("Patel, 2021" in item for item in unrec_amb)


class TestConsistencyAndStylometryAccuracy:
    def test_consistency_catches_spelling_and_respects_definitions_and_currencies(self) -> None:
        mixed_ms = _make_manuscript(
            (
                ("Policy", "Consistent price signalling encourages depot electrification."),
                ("Conclusion", "Clear fiscal signaling reduces private financing costs."),
            )
        )
        assert any(
            f.code == "consistency-spelling-mixed" for f in audit_mechanical_consistency(mixed_ms)
        )

        defined_ms = _make_manuscript(
            (
                (
                    "Overview",
                    (
                        "LGA: Local Government Association coordinates council policy, and LGA guidance helps. "
                        "The Carbon Border Adjustment Mechanism \u2014 CBAM \u2014 reshapes trade, and CBAM filings begin soon. "
                        "Child and Adolescent Mental Health Services, abbreviated as CAMHS, expanded access, and CAMHS teams grew. "
                        "Recent SEND reforms totalled GBP 4.2m and USD 5.1m across EUR 3.8m."
                    ),
                ),
            ),
            title="Special Educational Needs and Disabilities (SEND) Policy Evaluation",
        )
        assert not any(
            f.code == "consistency-undefined-acronym"
            for f in audit_mechanical_consistency(defined_ms)
        )

    def test_stylometry_flags_modern_ai_slop_without_flagging_short_human_prose(self) -> None:
        profile = standard_profile()
        ai_ms = _make_manuscript(
            (
                (
                    "Evaluation",
                    (
                        "In today's rapidly evolving landscape, regional apprenticeships play a crucial role "
                        "in bridging technical skill shortages [@S1]. "
                        "Navigating the complexities of employer levies sheds light on the intricate interplay "
                        "between small firms and training colleges [@S2]. "
                        "It is essential to recognize that fostering a nuanced understanding paves the way "
                        "for lasting vocational reform [@S3]."
                    ),
                ),
            )
        )
        assert any(f.code == "stylometry-rlhf-crutches" for f in audit_stylometry(ai_ms, profile))

        human_ms = _make_manuscript(
            (
                (
                    "Comparative Evaluation",
                    (
                        "Clinic waiting-time audits reveal why intake rules behave differently in rural "
                        "catchments than in teaching hospitals. Because transport links are sparse, missed "
                        "appointments frequently reflect bus cancellations rather than low medical need [@S1]. "
                        "Algorithms trained purely on historical attendance therefore push isolated patients "
                        "down priority queues.\n\n"
                        "However, requiring senior nurses to sign off automated downgrades reversed that "
                        "bias within two quarters [@S2]. That modest procedural check cost little staff time "
                        "and preserved referral equity across both urban and remote wards."
                    ),
                ),
            )
        )
        assert audit_stylometry(human_ms, profile) == []
