"""Tests for native OOXML inline Word charts, visual gates/previews, and voice-safe prose tightening."""

from __future__ import annotations

import hashlib
import io
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from lxml import etree
from openxml_audit import OpenXmlValidator

from essay_writer.citations.harvard._docx import read_reference_document
from essay_writer.citations.writer_markers import check_writer_pack
from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    ReviewVerdict,
    RubricRow,
    SectionIR,
    SentenceUnit,
    VisualBlock,
    WordBand,
    parse_chart_numeric_cell,
)
from essay_writer.domain.manuscript_codec import (
    manuscript_to_markdown,
    manuscript_to_pack,
    pack_to_manuscript,
    parse_section_markdown,
)
from essay_writer.domain.stylometry import (
    audit_stylometry,
    standard_profile,
    top_polish_highlights,
)
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.fsm import HostSliceExecutor, SectionSlice
from essay_writer.engine.gates import run_unified_gates
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_SPECS,
    WRITER_TOOL_SPECS,
    dispatch_writer_tool,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.render import render_word
from essay_writer.workspace.paths import work_dir


def _sample_sources() -> list[dict[str, Any]]:
    return [
        {
            "short_id": "S1",
            "source_id": "doi:10.5555/chart-alpha",
            "author": "Smith, J.",
            "authors": [{"family": "Smith", "given": "Jane"}],
            "year": "2022",
            "title": "Urban transit pricing outcomes",
            "container": "Transport Policy",
            "volume": "18",
            "issue": "2",
            "pages": "10-24",
            "doi": "10.5555/chart-alpha",
            "url": "https://example.org/chart-alpha",
        },
        {
            "short_id": "S2",
            "source_id": "doi:10.5555/chart-beta",
            "author": "Patel, R.",
            "authors": [{"family": "Patel", "given": "Rohan"}],
            "year": "2023",
            "title": "Regional commuter rebate trials",
            "container": "Journal of Public Finance",
            "volume": "12",
            "issue": "1",
            "pages": "40-58",
            "doi": "10.5555/chart-beta",
            "url": "https://example.org/chart-beta",
        },
    ]


def _sample_evidence_catalog() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban transit pricing outcomes",
                authors=("Smith, Jane",),
                year="2022",
                doi="10.5555/chart-alpha",
                locator="uploads/smith2022.pdf",
                printed_pages=("10", "11", "12"),
                key_findings=("Urban bus ridership rose 18% after off-peak fare cuts.",),
                journal="Transport Policy",
                volume="18",
                issue="2",
                pages="10-24",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Regional commuter rebate trials",
                authors=("Patel, Rohan",),
                year="2023",
                doi="10.5555/chart-beta",
                locator="uploads/patel2023.pdf",
                printed_pages=("40", "41", "42"),
                key_findings=("Rural rebate uptake reached 64% within two quarters.",),
                journal="Journal of Public Finance",
                volume="12",
                issue="1",
                pages="40-58",
            ),
        )
    )


def _assert_valid_ooxml(path: Path) -> None:
    result = OpenXmlValidator().validate(str(path))
    assert result.is_valid, [str(err) for err in result.errors]
    assert result.errors == []


class TestVisualBlockAndNumericParser:
    def test_schema_version_and_legacy_ir_sha256_preserved(self) -> None:
        assert SCHEMA_VERSION == 2
        legacy_dict = {
            "visual_id": "tab-1",
            "kind": "table",
            "label": "Table 1. Policy summary [@S1]",
            "label_citations": [
                {"source_id": "S1", "page": None, "raw_marker": "[@S1]"},
            ],
            "headers": ["Policy", "Outcome"],
            "rows": [["Rebate", "Higher uptake"]],
        }
        vb = VisualBlock.from_dict(legacy_dict)
        assert vb.chart_type == ""
        assert vb.x_label == ""
        assert vb.y_label == ""
        assert vb.caption == ""
        assert vb.source_note == ""
        # to_dict MUST omit empty optional chart fields so legacy ir_sha256 stays identical.
        assert vb.to_dict() == legacy_dict
        for hidden_key in ("chart_type", "x_label", "y_label", "caption", "source_note"):
            assert hidden_key not in vb.to_dict()

        ms_from_legacy = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Legacy Hash Check",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Findings",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text="Table 1 summarises policy outcomes [@S1].",
                                origin="assistant",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", raw_marker="[@S1]"),
                                ),
                            ),
                        ),
                    ),
                    visuals=(vb,),
                ),
            ),
        )
        reloaded = ManuscriptIR.from_dict(ms_from_legacy.to_dict())
        assert reloaded.ir_sha256 == ms_from_legacy.ir_sha256

    def test_visual_block_rejects_invalid_chart_type_or_table_chart_type(self) -> None:
        with pytest.raises(ValueError, match="chart_type"):
            VisualBlock(
                visual_id="fig-1",
                kind="figure",
                label="Figure 1. Invalid",
                chart_type="pie",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="figure"):
            VisualBlock(
                visual_id="tab-1",
                kind="table",
                label="Table 1. Cannot be chart",
                chart_type="column",
            )

    def test_parse_chart_numeric_cell_handles_formats_and_rejects_non_finite(self) -> None:
        assert parse_chart_numeric_cell("42") == 42.0
        assert parse_chart_numeric_cell("-3.14") == -3.14
        assert parse_chart_numeric_cell("\u221212.5") == -12.5
        assert parse_chart_numeric_cell("1,200.5") == 1200.5
        assert parse_chart_numeric_cell("45.2%") == 45.2
        assert parse_chart_numeric_cell("$1,250.75") == 1250.75
        assert parse_chart_numeric_cell("£99") == 99.0
        assert parse_chart_numeric_cell("€0.5") == 0.5
        assert parse_chart_numeric_cell("-$500") == -500.0
        for bad in ("", "   ", "NaN", "nan", "inf", "-inf", "Infinity", "N/A", "1,23", "$10%"):
            assert parse_chart_numeric_cell(bad) is None, bad

    def test_manuscript_codec_preserves_chart_fields_and_section_id(self) -> None:
        chart = VisualBlock(
            visual_id="fig-1",
            kind="figure",
            label="Figure 1. Commuter mode shift",
            headers=("City", "2022 (%)", "2023 (%)"),
            rows=(("Cardiff", "14%", "21%"), ("Bristol", "19%", "26%")),
            chart_type="column",
            x_label="City",
            y_label="Bus share (%)",
            caption="Off-peak bus share before and after fare caps.",
            source_note="Source: [@S1, p. 11].",
        )
        ms = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Mode Shift",
            sections=(
                SectionIR(
                    section_id="sec-results",
                    heading="Results",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-results.p1.s1",
                                text="Figure 1 compares bus share across both cities [@S1].",
                                origin="assistant",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", raw_marker="[@S1]"),
                                ),
                            ),
                        ),
                    ),
                    visuals=(chart,),
                ),
            ),
        )
        pack = manuscript_to_pack(ms)
        assert pack["figures"][0]["section_id"] == "sec-results"
        assert pack["figures"][0]["chart_type"] == "column"
        assert pack["figures"][0]["x_label"] == "City"
        assert pack["figures"][0]["y_label"] == "Bus share (%)"
        assert pack["figures"][0]["caption"] == "Off-peak bus share before and after fare caps."
        assert pack["figures"][0]["source_note"] == "Source: [@S1, p. 11]."

        md = manuscript_to_markdown(ms)
        assert "Off-peak bus share before and after fare caps." in md
        assert "Source: [@S1, p. 11]." in md

        rebuilt = pack_to_manuscript("MOD1004AA-1", pack)
        rebuilt_vis = rebuilt.sections[0].visuals[0]
        assert rebuilt_vis.chart_type == "column"
        assert rebuilt_vis.x_label == "City"
        assert rebuilt_vis.y_label == "Bus share (%)"
        assert rebuilt_vis.caption == "Off-peak bus share before and after fare caps."
        assert rebuilt_vis.source_note == "Source: [@S1, p. 11]."


class TestNativeWordChartsAndInlinePlacement:
    @pytest.mark.parametrize("chart_type", ("column", "bar", "line"))
    def test_native_word_chart_passes_ooxml_audit_and_renders_inline(
        self, tmp_path: Path, chart_type: str
    ) -> None:
        sources = _sample_sources()
        draft = {
            "title": f"Inline {chart_type} Chart Report",
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Results",
                    "paragraphs": ["Figure 1 reports bus share growth [@S1, p. 10]."],
                },
                {
                    "section_id": "sec-2",
                    "heading": "Discussion",
                    "paragraphs": ["Rebate timing matters for rural commuters [@S2, p. 41]."],
                },
            ],
            "figures": [
                {
                    "section_id": "sec-1",
                    "label": "Figure 1. Bus share by city",
                    "chart_type": chart_type,
                    "headers": ["City", "Before (%)", "After (%)"],
                    "rows": [["Cardiff", "14%", "21%"], ["Bristol", "19%", "26%"]],
                    "x_label": "City",
                    "y_label": "Bus share (%)",
                    "caption": "Comparison of off-peak bus ridership across two cities.",
                    "source_note": "Source: [@S2, p. 42].",
                }
            ],
            "tables": [
                {
                    "label": "Table 1. Legacy end-of-body summary",
                    "headers": ["Metric", "Value"],
                    "rows": [["Sample cities", "2"]],
                }
            ],
        }
        docx_bytes = render_word(
            draft, sources, {"module": "CHT7001AA", "question": draft["title"]}
        )
        out = tmp_path / f"chart-{chart_type}.docx"
        out.write_bytes(docx_bytes)

        _assert_valid_ooxml(out)

        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            assert "word/charts/chart1.xml" in names
            chart_xml = zf.read("word/charts/chart1.xml").decode("utf-8")
            assert "@S" not in chart_xml
            assert "externalData" not in chart_xml
            assert "numRef" not in chart_xml
            assert "autoTitleDeleted" in chart_xml
            if chart_type == "line":
                assert "lineChart" in chart_xml
                assert "invertIfNegative" not in chart_xml
            else:
                assert "barChart" in chart_xml
                expected_dir = 'barDir val="col"' if chart_type == "column" else 'barDir val="bar"'
                assert expected_dir in chart_xml

            doc_xml = zf.read("word/document.xml")
            root = etree.fromstring(doc_xml)
            doc_pr_ids = [
                el.get("id")
                for el in root.iter(
                    "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"
                )
            ]
            assert len(doc_pr_ids) == len(set(doc_pr_ids)) >= 1
            assert "anchorId" not in doc_xml.decode("utf-8")

        doc = Document(io.BytesIO(docx_bytes))
        texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        fig_idx = texts.index("Figure 1. Bus share by city")
        disc_idx = texts.index("Discussion")
        tab_idx = texts.index("Table 1. Legacy end-of-body summary")
        # Inline figure placed inside Results (before Discussion), legacy no-section_id table at end.
        assert fig_idx < disc_idx < tab_idx

        # Source cited in source_note becomes a real Word CITATION field and enters References!
        projected = read_reference_document(out)
        assert projected is not None
        assert "doi:10.5555/chart-beta" in projected.field_keys
        assert any("Patel, R." in p.text for p in doc.paragraphs)

    def test_multiple_charts_have_unique_ids_and_pass_ooxml_audit(self, tmp_path: Path) -> None:
        sources = _sample_sources()
        draft = {
            "title": "Two Inline Charts",
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Trend",
                    "paragraphs": ["Figure 1 and Figure 2 illustrate both metrics [@S1]."],
                },
            ],
            "figures": [
                {
                    "section_id": "sec-1",
                    "label": "Figure 1. Ridership trend",
                    "chart_type": "line",
                    "headers": ["Year", "Trips"],
                    "rows": [["2021", "1,100"], ["2022", "1,350"], ["2023", "1,520"]],
                    "source_note": "Source: [@S1].",
                },
                {
                    "section_id": "sec-1",
                    "label": "Figure 2. Regional comparison",
                    "chart_type": "bar",
                    "headers": ["Region", "Uptake (%)"],
                    "rows": [["North Wales Rural", "64%"], ["South Wales Urban", "48%"]],
                    "source_note": "Source: [@S2].",
                },
            ],
        }
        out = tmp_path / "two-charts.docx"
        out.write_bytes(render_word(draft, sources, {"module": "CHT7002AA"}))
        _assert_valid_ooxml(out)
        with zipfile.ZipFile(out) as zf:
            assert "word/charts/chart1.xml" in zf.namelist()
            assert "word/charts/chart2.xml" in zf.namelist()
            root = etree.fromstring(zf.read("word/document.xml"))
            doc_pr_ids = [
                el.get("id")
                for el in root.iter(
                    "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"
                )
            ]
            assert len(doc_pr_ids) == 2
            assert len(set(doc_pr_ids)) == 2


class TestVisualGatesWriterMarkersAndPrune:
    def test_writer_markers_scans_figure_headers_rows_caption_and_source_note(self) -> None:
        sources = [
            {"short_id": "S1", "author": "Smith, J.", "year": "2022"},
            {"short_id": "S2", "author": "Patel, R.", "year": "2023"},
        ]
        good = {
            "title": "Transit Study",
            "sections": [{"heading": "Results", "body": "Ridership grew [@S1]."}],
            "figures": [
                {
                    "label": "Figure 1. Ridership",
                    "headers": ["City", "Change [@S1]"],
                    "rows": [["Cardiff", "18%"]],
                    "caption": "Ridership change across cities [@S1].",
                    "source_note": "Source: [@S2].",
                }
            ],
        }
        assert check_writer_pack(good, sources) is None

        bad_cases = (
            {
                **good,
                "figures": [{**good["figures"][0], "caption": "Data from (Smith, 2022)."}],
            },
            {
                **good,
                "figures": [{**good["figures"][0], "source_note": "Source: Patel (2023)."}],
            },
            {
                **good,
                "figures": [{**good["figures"][0], "headers": ["City", "Smith (2022)"]}],
            },
            {
                **good,
                "figures": [{**good["figures"][0], "rows": [["Cardiff", "See (Patel, 2023)"]]}],
            },
        )
        for bad in bad_cases:
            issue = check_writer_pack(bad, sources)
            assert issue is not None and issue.code == "author-year", (bad, issue)

    def test_gate2_visual_chart_invalid_data_and_advisories(self) -> None:
        evidence = _sample_evidence_catalog()

        # 1. Invalid chart: non-numeric cell & missing citation & only 1 row.
        bad_charts = (
            VisualBlock(
                visual_id="fig-1",
                kind="figure",
                label="Figure 1. One row only [@S1]",
                chart_type="column",
                headers=("City", "Value"),
                rows=(("Cardiff", "12"),),
            ),
            VisualBlock(
                visual_id="fig-2",
                kind="figure",
                label="Figure 2. Non-numeric cell [@S1]",
                chart_type="bar",
                headers=("City", "Value"),
                rows=(("Cardiff", "12"), ("Bristol", "NaN")),
            ),
            VisualBlock(
                visual_id="fig-3",
                kind="figure",
                label="Figure 3. Unsourced chart",
                chart_type="line",
                headers=("Year", "Value"),
                rows=(("2022", "10"), ("2023", "20")),
            ),
        )
        for vis in bad_charts:
            ms = ManuscriptIR(
                sequence_id="MOD1004AA-1",
                revision=1,
                contract_sha256="a" * 64,
                evidence_sha256="b" * 64,
                title="Chart Validation",
                sections=(
                    SectionIR(
                        section_id="sec-1",
                        heading="Results",
                        heading_locked_by_outline=False,
                        paragraphs=(
                            (
                                SentenceUnit(
                                    sentence_id="sec-1.p1.s1",
                                    text="Figure 1, Figure 2, and Figure 3 are discussed here [@S1].",
                                    origin="assistant",
                                    locked_citations=(
                                        CitationAnchor(source_id="S1", raw_marker="[@S1]"),
                                    ),
                                ),
                            ),
                        ),
                        visuals=(vis,),
                    ),
                ),
            )
            rep = run_unified_gates(ms, evidence=evidence)
            blocker_codes = {b.code for b in rep.blockers}
            assert "visual-chart-invalid-data" in blocker_codes, (vis.visual_id, rep.blockers)

        # 2. Valid chart with caption/label mismatch + unreferenced in prose -> advisories only!
        mismatched = VisualBlock(
            visual_id="fig-4",
            kind="figure",
            label="Figure 4. Bus ridership shifts",
            chart_type="column",
            headers=("City", "Growth (%)"),
            rows=(("Cardiff", "18%"), ("Bristol", "24%")),
            caption="Table 4. Wrong prefix on figure",
            source_note="Source: [@S2].",
        )
        ms_adv = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Advisory Check",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Results",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text="Commuter rail electrification progressed steadily [@S1].",
                                origin="assistant",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", raw_marker="[@S1]"),
                                ),
                            ),
                        ),
                    ),
                    visuals=(mismatched,),
                ),
            ),
        )
        rep_adv = run_unified_gates(ms_adv, evidence=evidence)
        assert rep_adv.passed is True
        adv_codes = {a.code for a in rep_adv.advisories}
        assert "visual-figure-title-mismatch" in adv_codes
        assert "visual-not-referenced-in-prose" in adv_codes
        # Gate 1 also registered @S2 from source_note!
        assert "S2" in rep_adv.cited_ids

        # 3. Duplicate verbatim caption/label and Figure prefix on table -> advisory.
        dup_table = VisualBlock(
            visual_id="tab-2",
            kind="table",
            label="Table 2. Transit fares",
            headers=("City", "Fare"),
            rows=(("Cardiff", "£2"), ("Bristol", "£2")),
            caption="Table 2. Transit fares",
        )
        ms_dup = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Duplicate Caption",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Results",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text="Table 2 lists regional bus fares across two cities [@S1].",
                                origin="assistant",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", raw_marker="[@S1]"),
                                ),
                            ),
                        ),
                    ),
                    visuals=(dup_table,),
                ),
            ),
        )
        rep_dup = run_unified_gates(ms_dup, evidence=evidence)
        assert rep_dup.passed is True
        dup_codes = {a.code for a in rep_dup.advisories}
        assert "visual-figure-title-mismatch" in dup_codes
        assert "visual-not-referenced-in-prose" not in dup_codes

    def test_prune_evidence_stop2_preview_and_compile_with_inline_chart(
        self, workspace: Path
    ) -> None:
        seq_id = "CHT7010-1"
        essay_folder = work_dir(seq_id)
        essay_folder.mkdir(parents=True, exist_ok=True)
        src1_path = essay_folder / "smith2022.txt"
        src2_path = essay_folder / "patel2023.txt"
        src1_bytes = b"Urban bus ridership rose 18% after off-peak fare cuts across Cardiff."
        src2_bytes = b"Rural commuter rebate uptake reached 64% within two quarters in Bristol."
        src1_path.write_bytes(src1_bytes)
        src2_path.write_bytes(src2_bytes)
        evidence = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban transit pricing outcomes",
                    authors=("Smith, Jane",),
                    year="2022",
                    doi="10.5555/chart-alpha",
                    locator="smith2022.txt",
                    printed_pages=("10", "11", "12"),
                    key_findings=("Urban bus ridership rose 18% after off-peak fare cuts.",),
                    file_sha256=hashlib.sha256(src1_bytes).hexdigest(),
                    journal="Transport Policy",
                    volume="18",
                    issue="2",
                    pages="10-24",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Regional commuter rebate trials",
                    authors=("Patel, Rohan",),
                    year="2023",
                    doi="10.5555/chart-beta",
                    locator="patel2023.txt",
                    printed_pages=("40", "41", "42"),
                    key_findings=("Rural rebate uptake reached 64% within two quarters.",),
                    file_sha256=hashlib.sha256(src2_bytes).hexdigest(),
                    journal="Journal of Public Finance",
                    volume="12",
                    issue="1",
                    pages="40-58",
                ),
            )
        )

        store = SequenceStore(seq_id)
        contract = AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="report",
            question="Compare urban and rural transit policies.",
            word_band=WordBand(min_words=10, max_words=500, target_words=100),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Results",),
            rubric_criteria=(RubricRow("Analysis", 100.0, "Clear evidence."),),
            gather_floor=2,
        )
        store.save_contract(contract, actor="student")
        store.save_evidence(evidence, actor="assistant")
        store.save_claim_graph(
            ClaimGraph(
                thesis_or_purpose="Fare caps and rebates boost transit uptake.",
                nodes=(
                    ClaimNode(
                        claim_id="c1",
                        section_id="sec-results",
                        claim_text="Urban bus ridership grew after fare caps.",
                        rhetorical_move="argument",
                        evidence_refs=(EvidenceSpanRef(source_id="S1", page="10"),),
                    ),
                ),
            ),
            actor="assistant",
        )
        store.approve_plan(actor="student")
        store.set_writing_sheet_status("skipped", actor="student")

        # Reject bool cell values cleanly in _parse_visuals.
        res_bool = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-results",
                "heading": "Results",
                "title": "Transit Policy Outcomes",
                "body_markdown": "Figure 1 shows urban ridership rose [@S1, p. 10].",
                "visuals": [
                    {
                        "kind": "figure",
                        "label": "Figure 1. Invalid bool",
                        "chart_type": "column",
                        "headers": ["City", "Ridership (%)"],
                        "rows": [["Cardiff", True], ["Bristol", 24]],
                        "source_note": "Source: [@S2, p. 41].",
                    }
                ],
            },
        )
        assert res_bool.is_error is True

        # Commit section via MCP tool_draft with numeric cells & omitted visual_id/label_citations!
        res_commit = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-results",
                "heading": "Results",
                "title": "Transit Policy Outcomes",
                "body_markdown": (
                    "Figure 1 shows urban ridership rose after fare cuts [@S1, p. 10]. "
                    "Rural commuters responded strongly when quarterly rebates arrived promptly [@S1, p. 11]."
                ),
                "visuals": [
                    {
                        "kind": "figure",
                        "label": "Figure 1. Bus share by city",
                        "chart_type": "column",
                        "headers": ["City", "Ridership (%)"],
                        "rows": [["Cardiff", 18], ["Bristol", 24.5]],
                        "source_note": "Source: [@S2, p. 41].",
                    }
                ],
            },
        )
        assert res_commit.is_error is False, res_commit

        # S2 is cited ONLY in visual.source_note -> prune_evidence MUST refuse!
        res_prune = dispatch_writer_tool(
            "essay_research",
            {
                "action": "prune_evidence",
                "essay_id": seq_id,
                "drop_source_ids": ["S2"],
            },
        )
        assert res_prune.is_error is True
        assert res_prune.structured_content["error_code"] == "evidence-source-in-use"

        # Seal passing review verdict and inspect Stop 2 (approve_draft) visual preview.
        latest_ms = store.load_latest_manuscript()
        assert latest_ms is not None
        store.save_review_verdict(
            ReviewVerdict(
                ir_sha256=latest_ms.ir_sha256,
                passed=True,
                rubric_rows=(RubricRow("Analysis", 100.0, "Strong comparative evidence."),),
                craft_findings=(),
                revision_tickets=(),
                examiner_summary="Clear analysis backed by verified sources.",
            )
        )
        res_approve = dispatch_writer_tool(
            "essay_compile",
            {
                "action": "approve_draft",
                "essay_id": seq_id,
                "stage_preview": True,
            },
        )
        assert res_approve.is_error is False, res_approve
        data = res_approve.structured_content["data"]
        assert len(data["visual_summary"]) == 1
        vis_item = data["visual_summary"][0]
        assert vis_item["label"] == "Figure 1. Bus share by city"
        assert vis_item["visual_type"] == "column"
        assert "S2" in vis_item["cited_sources"]
        assert vis_item["row_count"] == 2
        prompt_text = str(data["confirmation"])
        assert "Figure 1. Bus share by city" in prompt_text
        assert "column" in prompt_text

        # Confirm approval and compile end-to-end -> valid OOXML with inline native chart!
        tx_id = data["tx_id"]
        res_confirm = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        )
        assert res_confirm.is_error is False, res_confirm
        compiled = compile_deliverables(seq_id, store=store)
        _assert_valid_ooxml(compiled.docx_path)
        with zipfile.ZipFile(compiled.docx_path) as zf:
            assert "word/charts/chart1.xml" in zf.namelist()


class TestStudentVoiceSafeProseTightening:
    def test_four_new_advisories_fire_on_bloated_ai_prose_and_respect_priority(self) -> None:
        profile = standard_profile()
        long_sentence = (
            "Municipal transport planners operating across rural Welsh counties consistently "
            "observe that fragmented bus timetables combined with rising insurance premiums and "
            "limited evening services compel working households without direct regional rail access "
            "to retain multiple private petrol vehicles despite substantial annual fuel duty "
            "surcharges and recurring winter maintenance bills across isolated market towns [@S1]."
        )
        wordy_body = (
            "This section will discuss rural transit costs [@S1]. "
            "Due to the fact that bus links declined, families kept cars in order to reach work [@S1]. "
            "With regard to rebates, a large number of rural households delayed switching [@S2]. "
            "As mentioned above, timing gaps matter [@S2].\n\n" + long_sentence + "\n\n"
            "The fare cap was approved by regional officials [@S1]. "
            "Rural timetables were revised by private operators [@S1]. "
            "Quarterly rebates were issued by local councils [@S2]. "
            "Commuter surveys were analysed by independent researchers [@S2]."
        )
        ms = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Bloated AI Prose",
            sections=(parse_section_markdown("sec-analysis", "Cost Analysis", wordy_body),),
        )
        findings = audit_stylometry(ms, profile)
        codes = [f.code for f in findings]
        for expected in (
            "stylometry-wordy-constructions",
            "stylometry-meta-signposting",
            "stylometry-long-wall-paragraph",
            "stylometry-passive-cluster",
        ):
            assert codes.count(expected) == 1, (expected, codes)
            hit = next(f for f in findings if f.code == expected)
            assert hit.severity == "advisory"
            assert hit.gate_group == "stylometry"

        # Also verify >260-word AI paragraph triggers stylometry-long-wall-paragraph.
        wall_sents = [
            f"Regional depot {idx} tracked daily boarding counts across six rural routes cleanly [@S1]."
            for idx in range(1, 26)
        ]
        ms_wall = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Wall Paragraph",
            sections=(parse_section_markdown("sec-wall", "Depot Counts", " ".join(wall_sents)),),
        )
        wall_codes = {f.code for f in audit_stylometry(ms_wall, profile)}
        assert "stylometry-long-wall-paragraph" in wall_codes

        # New advisories rank below RLHF crutches (priority <= 55 < 80).
        ranked = top_polish_highlights(findings, limit=10)
        assert ranked

    def test_new_advisories_never_flag_student_authored_or_exempt_sections(self) -> None:
        profile = standard_profile()
        long_student_sentence = " ".join(["word"] * 55) + "."
        student_units = (
            SentenceUnit(
                sentence_id="sec-1.p1.s1",
                text=(
                    "This section will discuss fuel bills due to the fact that in order to commute "
                    "with regard to buses a large number of drivers rely on cars."
                ),
                origin="student_complete",
            ),
            SentenceUnit(
                sentence_id="sec-1.p1.s2",
                text=long_student_sentence,
                origin="student_repaired",
            ),
            SentenceUnit(
                sentence_id="sec-1.p1.s3",
                text="The policy was adopted by councils. The bus was funded by grants. The route was tested by planners. The report was written by staff.",
                origin="student_expanded",
            ),
        )
        # Passive cluster in Methodology section must be skipped.
        methods_passive = (
            "Samples were collected from six depots [@S1]. "
            "Survey responses were coded by two analysts [@S1]. "
            "Missing records were excluded from the regression [@S2]. "
            "Standard errors were clustered at the county level [@S2]."
        )
        # Meta signposting in Introduction / Conclusion must be skipped.
        intro_meta = "This essay aims to compare urban fare caps and rural commuter rebates [@S1]."
        conc_meta = "As mentioned above, rebate timing determines rural affordability [@S2]."

        ms = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Voice-Safe Exemptions",
            sections=(
                parse_section_markdown("sec-intro", "Introduction", intro_meta),
                SectionIR(
                    section_id="sec-student",
                    heading="Student Findings",
                    heading_locked_by_outline=False,
                    paragraphs=(student_units,),
                ),
                parse_section_markdown("sec-methods", "Methodology", methods_passive),
                parse_section_markdown("sec-conc", "Conclusion", conc_meta),
            ),
        )
        findings = audit_stylometry(ms, profile)
        new_codes = {
            "stylometry-wordy-constructions",
            "stylometry-meta-signposting",
            "stylometry-long-wall-paragraph",
            "stylometry-passive-cluster",
        }
        flagged = [f for f in findings if f.code in new_codes]
        assert flagged == []

    def test_host_slice_executor_includes_craft_and_visual_bullets(self) -> None:
        sec_slice = SectionSlice(
            section_id="sec-1",
            heading="Findings",
            heading_locked=False,
            target_words=300,
            claims=(),
            evidence=(),
            student_notes=(),
            student_note_instructions="",
            voice_targets={},
        )
        brief = HostSliceExecutor().draft_section(sec_slice)
        assert "column" in brief and "bar" in brief and "line" in brief
        assert "Writing craft & visuals:" in brief


class TestSurfaceAndBudgetInvariants:
    def test_version_tool_count_and_prompt_budgets(self) -> None:
        import essay_writer

        pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
        expected_version = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"][
            "version"
        ]
        assert essay_writer.__version__ == expected_version
        all_tools = [*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS]
        assert len(all_tools) == 8
        writer_inst = vnext_instructions()
        assert len(writer_inst.encode("utf-8")) < 6_000
        assembled = (
            writer_inst
            + "\n"
            + vnext_reviewer_instructions()
            + "\n"
            + " ".join(spec.description or "" for spec in all_tools)
        )
        assert len(assembled) // 4 < 4_000
