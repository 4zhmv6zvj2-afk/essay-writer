"""Direct unit tests for essay_writer.engine.gate_render_bridge."""

from __future__ import annotations

from essay_writer.domain.ir import (
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    SectionIR,
    SentenceUnit,
    VisualBlock,
)
from essay_writer.engine import gate_render_bridge as bridge
from essay_writer.engine import gates


def _make_section(
    section_id: str = "s1",
    heading: str = "Findings",
    paragraphs: tuple[tuple[SentenceUnit, ...], ...] | None = None,
    visuals: tuple[VisualBlock, ...] = (),
) -> SectionIR:
    if paragraphs is None:
        paragraphs = (
            (
                SentenceUnit(
                    sentence_id=f"{section_id}-u1",
                    text="Empirical results show a clear trend across cohorts [@S1].",
                    origin="assistant",
                ),
            ),
        )
    return SectionIR(
        section_id=section_id,
        heading=heading,
        heading_locked_by_outline=False,
        paragraphs=paragraphs,
        visuals=visuals,
    )


def _make_manuscript(
    sections: tuple[SectionIR, ...],
    *,
    title: str = "Sample Study",
    sequence_id: str = "seq-1",
) -> ManuscriptIR:
    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title=title,
        sections=sections,
    )


def _make_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Cohort Outcomes",
                authors=("Smith, Alice", "Jones, Bob"),
                year="2024",
                doi="10.1000/example",
                journal="Journal of Examples",
                volume="12",
                issue="3",
                pages="10-22",
                printed_pages=("10", "11"),
                source_type="journal_article",
                editors=("Taylor, Pat",),
                translators=("Ng, Lee",),
                published_date="2024-05-01",
                container_title_short="J. Ex.",
                subtitle="A Longitudinal Study",
                article_number="e100",
                publisher="Example Press",
                place="London",
                institution="Example Institute",
                edition="2nd",
                genre="Research article",
                report_number="R-42",
                organisation_abbreviation="EI",
                is_dynamic_web=True,
                url="https://example.org/paper",
                accessed="2026-01-15",
                isbn="978-0-00-000000-0",
                issn="1234-5678",
                pmid="12345678",
                arxiv_id="2401.00001",
                version="v2",
                archive="Example Archive",
                original_date="2020",
                original_title="Earlier Outcomes",
                short_title="Outcomes",
                handle="1234/5678",
                descriptors=("cohorts", "policy"),
                translated_title="Cohort Outcomes EN",
                part_label="Part II",
                jurisdiction="UK",
                legal_citation="[2024] EX 1",
                court="Example Court",
                archive_id="ARC-9",
                conference_name="Example Conf",
                conference_location="Oxford",
                conference_date="2024-04",
                other_contributors=(("Kim, Sam", "curator"),),
                locator="p. 10",
                retracted=True,
            ),
        )
    )


def test_gates_reexports_bridge_identity() -> None:
    assert gates.pack_to_render_draft is bridge.pack_to_render_draft
    assert gates.evidence_to_word_sources is bridge.evidence_to_word_sources
    assert gates.count_manuscript_words is bridge.count_manuscript_words
    assert gates.count_manuscript_word_breakdown is bridge.count_manuscript_word_breakdown
    assert gates.blocked_cover_field_keys is bridge.blocked_cover_field_keys
    assert gates._validate_visual_grid is bridge.validate_visual_grid
    assert gates._WORD_RE is bridge.WORD_RE
    assert gates._EMAIL_RE is bridge.EMAIL_RE


def test_pack_to_render_draft_sections_and_visuals() -> None:
    table = VisualBlock(
        visual_id="t1",
        kind="table",
        label="Table 1: Cohort summary",
        headers=("Cohort", "Score"),
        rows=(("A", "10"),),
    )
    fig = VisualBlock(
        visual_id="f1",
        kind="figure",
        label="Figure 1: Trend [@S1]",
        chart_type="bar",
        headers=("Year", "Rate"),
        rows=(("2023", "1.5"), ("2024", "2.5")),
    )
    sec = _make_section(
        section_id="sec-a",
        heading="Results",
        paragraphs=(
            (SentenceUnit(sentence_id="u1", text="First paragraph.", origin="assistant"),),
            (SentenceUnit(sentence_id="u2", text="Second paragraph.", origin="assistant"),),
        ),
        visuals=(table, fig),
    )
    ms = _make_manuscript((sec,), title="", sequence_id="seq-fallback")

    draft = bridge.pack_to_render_draft(ms, referencing_style="apa7")

    assert draft["title"] == "seq-fallback"
    assert draft["referencing_style"] == "apa7"
    assert draft["sections"] == [
        {
            "heading": "Results",
            "paragraphs": ["First paragraph.", "Second paragraph."],
            "section_id": "sec-a",
        }
    ]
    assert draft["tables"]
    assert draft["figures"]


def test_evidence_to_word_sources_none_and_rich_record() -> None:
    assert bridge.evidence_to_word_sources(None) == []

    rows = bridge.evidence_to_word_sources(_make_evidence())
    assert len(rows) == 1
    row = rows[0]
    assert row["short_id"] == "S1"
    assert row["id"] == "S1"
    assert row["source_id"] == "S1"
    assert row["author"] == "Smith, Alice; Jones, Bob"
    assert row["authors"] == ["Smith, Alice", "Jones, Bob"]
    assert row["container"] == "Journal of Examples"
    assert row["number"] == "R-42"
    assert row["type"] == "journal_article"
    assert row["is_dynamic_web"] is True
    assert row["retracted"] is True
    assert row["other_contributors"] == [{"name": "Kim, Sam", "role": "curator"}]
    assert row["printed_pages"] == ["10", "11"]


def test_count_manuscript_word_breakdown_and_words() -> None:
    empty_ms = _make_manuscript(())
    assert bridge.count_manuscript_word_breakdown(empty_ms) == (0, {})
    assert bridge.count_manuscript_words(empty_ms) == 0

    ev = _make_evidence()
    ms = _make_manuscript(
        (
            _make_section(section_id="s1", heading="One"),
            _make_section(
                section_id="s2",
                heading="Two",
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s2-u1",
                            text="Four plain body words.",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        )
    )
    total_incl, breakdown_incl = bridge.count_manuscript_word_breakdown(
        ms, evidence=ev, exclude_in_text_citations=False
    )
    total_excl, breakdown_excl = bridge.count_manuscript_word_breakdown(
        ms, evidence=ev, exclude_in_text_citations=True
    )

    assert total_incl == bridge.count_manuscript_words(
        ms, evidence=ev, exclude_in_text_citations=False
    )
    assert total_incl == sum(breakdown_incl.values())
    assert total_excl == sum(breakdown_excl.values())
    assert total_excl < total_incl
    assert breakdown_excl["s2"] == 4


def test_validate_visual_grid_empty_and_mismatched_table_rows() -> None:
    empty_table = VisualBlock(visual_id="t-empty", kind="table", label="Table 1: Empty summary")
    sec_empty = _make_section(visuals=(empty_table,))
    empty_findings = bridge.validate_visual_grid(sec_empty, empty_table)
    assert [f.code for f in empty_findings] == ["contract-invalid-visual-grid"]

    bad_table = VisualBlock(
        visual_id="t-bad",
        kind="table",
        label="Table 2: Mismatched",
        headers=("Metric", "Value"),
        rows=(("Alpha", "1"), ("Beta", "2")),
    )
    object.__setattr__(bad_table, "rows", (("Alpha", "1"), ("Beta",)))
    sec_bad = _make_section(
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="u1",
                    text="See Table 2 for metric values.",
                    origin="assistant",
                ),
            ),
        ),
        visuals=(bad_table,),
    )
    bad_findings = bridge.validate_visual_grid(sec_bad, bad_table)
    assert [f.code for f in bad_findings] == ["contract-invalid-visual-grid"]
    assert "row 2 has 1 columns, expected 2" in bad_findings[0].message


def test_validate_visual_grid_chart_errors_and_caption_mismatches() -> None:
    bad_chart = VisualBlock(
        visual_id="c1",
        kind="figure",
        label="Figure 1: Quarterly trend",
        chart_type="bar",
        headers=("OnlyCategory",),
        rows=(("Q1",),),
        caption="Table 1: Wrong prefix",
    )
    sec = _make_section(
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="u1",
                    text="Unrelated discussion text.",
                    origin="assistant",
                ),
            ),
        ),
        visuals=(bad_chart,),
    )
    codes = {f.code for f in bridge.validate_visual_grid(sec, bad_chart)}
    assert "visual-chart-invalid-data" in codes
    assert "visual-figure-title-mismatch" in codes
    assert "visual-not-referenced-in-prose" in codes

    dup_table = VisualBlock(
        visual_id="t-dup",
        kind="table",
        label="Table 1: Summary.",
        headers=("A", "B"),
        rows=(("x", "1"),),
        caption="Table 1: Summary",
    )
    sec_dup = _make_section(
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="u1",
                    text="Table 1 summarises the cohort.",
                    origin="assistant",
                ),
            ),
        ),
        visuals=(dup_table,),
    )
    dup_findings = bridge.validate_visual_grid(sec_dup, dup_table)
    assert [f.code for f in dup_findings] == ["visual-figure-title-mismatch"]
    assert "duplicates the visual label" in dup_findings[0].message


def test_validate_visual_grid_bad_chart_numeric_cell() -> None:
    chart = VisualBlock(
        visual_id="c2",
        kind="figure",
        label="Figure 2: Adoption [@S1]",
        chart_type="line",
        headers=("Year", "Share"),
        rows=(("2023", "10"), ("2024", "n/a")),
    )
    sec = _make_section(
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="u1",
                    text="Figure 2 shows adoption over time.",
                    origin="assistant",
                ),
            ),
        ),
        visuals=(chart,),
    )
    findings = bridge.validate_visual_grid(sec, chart)
    assert [f.code for f in findings] == ["visual-chart-invalid-data"]
    assert "finite numeric values" in findings[0].message


def test_normalize_cover_key_and_blocked_cover_field_keys() -> None:
    assert bridge.normalize_cover_key("  Student_Name: ") == "student name"
    assert bridge.normalize_cover_key("Email-Address") == "email address"

    non_anon = CoverSpec(
        required_fields=(),
        anonymous_marking=False,
        field_values=(("Student Name", "Alice Example"),),
    )
    assert bridge.blocked_cover_field_keys(non_anon) == []

    anon = CoverSpec(
        required_fields=(),
        anonymous_marking=True,
        registration_required=False,
        field_values=(
            ("Student_Name", "Alice Example"),
            ("Contact", "student@example.com"),
            ("Email-Address", "not-empty"),
            ("Student ID", "123456"),
            ("Module Code", "CS101"),
            ("Author", "   "),
        ),
    )
    assert bridge.blocked_cover_field_keys(anon) == [
        "Contact",
        "Email-Address",
        "Student ID",
        "Student_Name",
    ]

    reg_allowed = CoverSpec(
        required_fields=(),
        anonymous_marking=True,
        registration_required=True,
        field_values=(("Student ID", "123456"), ("Module Code", "CS101")),
    )
    assert bridge.blocked_cover_field_keys(reg_allowed) == []
