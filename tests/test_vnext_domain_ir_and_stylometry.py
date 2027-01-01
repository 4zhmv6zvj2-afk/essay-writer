"""Comprehensive tests for vNext PR 1: pure domain IR, stylometry, and manuscript codec."""

from __future__ import annotations

import re
from dataclasses import fields, replace
from pathlib import Path

import pytest

from essay_writer.domain import (
    SCHEMA_VERSION,
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ManuscriptIR,
    PendingAction,
    ReviewVerdict,
    RevisionDiff,
    RevisionTicket,
    RubricRow,
    SectionIR,
    SentenceUnit,
    StudentSeedNote,
    VisualBlock,
    WordBand,
    audit_student_voice_preservation,
    audit_stylometry,
    blend_profiles,
    canonical_json,
    classify_student_seed,
    compute_stylometric_profile,
    content_sha256,
    esl_plain_profile,
    extract_citation_anchors,
    lint_claim_graph,
    manuscript_to_markdown,
    manuscript_to_pack,
    pack_to_manuscript,
    parse_section_markdown,
    recommended_writing_sheet_points,
    split_sentences,
    standard_profile,
    top_polish_highlights,
)


def _sample_manuscript(*, title: str = "Carbon Pricing and Rural Mobility") -> ManuscriptIR:
    sec = SectionIR(
        section_id="sec-1",
        heading="Distributional Effects",
        heading_locked_by_outline=True,
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="sec-1.p1.s1",
                    text="Fuel taxes raise daily commuting costs in rural counties [@S1, p. 14].",
                    origin="assistant",
                    locked_citations=(
                        CitationAnchor(source_id="S1", page="14", raw_marker="[@S1, p. 14]"),
                    ),
                ),
            ),
        ),
        visuals=(
            VisualBlock(
                visual_id="table-1",
                kind="table",
                label="Table 1. Rural fuel cost share by income quintile [@S1, p. 18]",
                label_citations=(
                    CitationAnchor(source_id="S1", page="18", raw_marker="[@S1, p. 18]"),
                ),
                headers=("Quintile", "Fuel Share"),
                rows=(("Lowest", "9.4%"), ("Highest", "3.1%")),
            ),
        ),
    )
    seed = StudentSeedNote(
        note_id="note-1",
        section_id="sec-1",
        kind="rough_sentence",
        raw_text="The policy make people pay more for petrol [@S1]",
        citation_ids=("S1",),
    )
    diff = RevisionDiff(
        revision=1,
        section_id="sec-1",
        actor="student",
        summary="Approved initial rural mobility note.",
        timestamp_utc="2026-12-14T10:00:00Z",
    )
    return ManuscriptIR(
        sequence_id="MOD1004AA-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title=title,
        sections=(sec,),
        rejected_source_ids=("S9",),
        seed_notes=(seed,),
        student_revision_log=(diff,),
    )


class TestDomainIRModels:
    def test_all_ir_models_round_trip_and_canonical_hash(self) -> None:
        word_band = WordBand(
            min_words=1800,
            max_words=2200,
            target_words=2000,
            tolerance=0.1,
            exclude_in_text_citations=True,
        )
        assert WordBand.from_dict(word_band.to_dict()) == word_band

        cover = CoverSpec(
            required_fields=("Module Code", "Student Number"),
            optional_fields=("Word Count",),
            title_required=True,
            registration_required=True,
            layout_justified=True,
        )
        assert CoverSpec.from_dict(cover.to_dict()) == cover

        rubric_row = RubricRow(
            criterion="Critical Evaluation",
            weight_percent=40.0,
            top_band_description="Synthesizes competing empirical evidence with precision.",
        )
        assert RubricRow.from_dict(rubric_row.to_dict()) == rubric_row

        contract = AssignmentContract(
            brief_sha256="1" * 64,
            rubric_sha256="2" * 64,
            genre="essay",
            question="Assess the distributional effects of carbon taxes on rural households.",
            word_band=word_band,
            cover_spec=cover,
            required_headings=("Introduction", "Analysis", "Conclusion"),
            rubric_criteria=(rubric_row,),
            gather_floor=16,
        )
        assert contract.schema_version == SCHEMA_VERSION == 2
        assert AssignmentContract.from_dict(contract.to_dict()) == contract
        assert contract.content_sha256() == content_sha256(contract.to_dict())

        profile = standard_profile()
        assert type(profile).from_dict(profile.to_dict()) == profile

        span = EvidenceSpanRef(source_id="S1", page="14", quote_or_fact="Fuel share rose 2.1%.")
        assert EvidenceSpanRef.from_dict(span.to_dict()) == span

        rec1 = EvidenceRecord(
            source_id="S1",
            title="Carbon Pricing in Rural Transport",
            authors=("Smith, A.", "Patel, R."),
            year="2024",
            doi="10.1000/example.1",
            locator="uploads/smith2024.pdf",
            printed_pages=("14", "18"),
            quotes=("Rural households spent twice the urban share on fuel.",),
            key_findings=("Rebates offset regressive impacts when paid per adult.",),
            retracted=False,
        )
        rec2 = EvidenceRecord(
            source_id="S2",
            title="Retracted Note",
            authors=("Doe, J.",),
            year="2023",
            retracted=True,
        )
        catalog = EvidenceCatalog(records=(rec1, rec2))
        assert EvidenceCatalog.from_dict(catalog.to_dict()) == catalog
        assert "S1" in catalog
        assert "S99" not in catalog
        assert catalog.get("S1") == rec1
        assert catalog.by_id("S2") == rec2
        assert catalog.source_ids() == ("S1", "S2")
        assert catalog.active_records() == (rec1,)

        node = ClaimNode(
            claim_id="C1",
            section_id="sec-1",
            claim_text="Unrebated fuel taxes hit low-income rural commuters hardest.",
            rhetorical_move="argument",
            evidence_refs=(span,),
            student_note="Mention bus shortage in rural towns.",
        )
        graph = ClaimGraph(
            thesis_or_purpose="Carbon taxes require targeted rebates to stay equitable.",
            nodes=(node,),
        )
        assert ClaimGraph.from_dict(graph.to_dict()) == graph

        manuscript = _sample_manuscript()
        assert len(manuscript.ir_sha256) == 64
        assert ManuscriptIR.from_dict(manuscript.to_dict()) == manuscript
        assert manuscript.content_sha256() == manuscript.ir_sha256

        finding = GateFinding(
            code="stylometry-rlhf-crutches",
            severity="advisory",
            gate_group="stylometry",
            message="RLHF cliché detected.",
            section_id="sec-1",
            sentence_id="sec-1.p1.s1",
            excerpt="pivotal",
            remediation="Use plain wording.",
        )
        assert GateFinding.from_dict(finding.to_dict()) == finding

        ticket = RevisionTicket(
            ticket_id="T1",
            section_id="sec-1",
            sentence_id="sec-1.p1.s1",
            reason="Tighten wording",
            excerpt="Fuel taxes raise daily commuting costs.",
            suggested_action="Keep concise.",
            status="open",
            student_response=None,
        )
        assert RevisionTicket.from_dict(ticket.to_dict()) == ticket

        verdict = ReviewVerdict(
            ir_sha256=manuscript.ir_sha256,
            passed=True,
            rubric_rows=(rubric_row,),
            craft_findings=(finding,),
            revision_tickets=(ticket,),
            reviewer_seat="reviewer",
            created_at="2026-12-14T11:00:00Z",
        )
        assert ReviewVerdict.from_dict(verdict.to_dict()) == verdict

        pending = PendingAction(
            tx_id="tx-001",
            action="commit_section",
            summary="Save Distributional Effects draft",
            diff_preview="+ 1 paragraph",
            base_ir_sha256=manuscript.ir_sha256,
            payload={"section_id": "sec-1", "nested": {"counts": [1, 2]}},
            created_at="2026-12-14T11:05:00Z",
        )
        assert PendingAction.from_dict(pending.to_dict()) == pending
        assert pending.payload["section_id"] == "sec-1"

    def test_manuscript_ir_hash_is_deterministic_and_tamper_evident(self) -> None:
        m1 = _sample_manuscript(title="Title A")
        m2 = _sample_manuscript(title="Title A")
        m3 = _sample_manuscript(title="Title B")
        assert m1.ir_sha256 == m2.ir_sha256
        assert m1.ir_sha256 != m3.ir_sha256
        assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1})

        tampered = m1.to_dict()
        tampered["title"] = "Silent Edit"
        with pytest.raises(ValueError, match="ir_sha256 mismatch"):
            ManuscriptIR.from_dict(tampered)

        rehashed = replace(m1, title="Updated Title", ir_sha256="")
        assert rehashed.ir_sha256 != m1.ir_sha256

    def test_pending_action_forbids_time_based_expiry(self) -> None:
        field_names = {f.name for f in fields(PendingAction)}
        assert "expires_at" not in field_names
        with pytest.raises(ValueError, match="expires_at"):
            PendingAction.from_dict(
                {
                    "tx_id": "tx-1",
                    "action": "save",
                    "summary": "Save",
                    "diff_preview": "",
                    "base_ir_sha256": "",
                    "payload": {},
                    "created_at": "2026-12-14T12:00:00Z",
                    "expires_at": "2026-12-15T12:00:00Z",
                }
            )

    def test_strict_runtime_validation_rejects_bad_inputs(self) -> None:
        with pytest.raises(ValueError, match="source_id"):
            EvidenceSpanRef(source_id="S0")
        with pytest.raises(ValueError, match="source_id"):
            CitationAnchor(source_id="source-1")
        with pytest.raises(ValueError, match="genre"):
            AssignmentContract(
                brief_sha256="a" * 64,
                rubric_sha256=None,
                genre="blog",  # type: ignore[arg-type]
                question="Question?",
                word_band=WordBand(1000, 1500, 1200),
                cover_spec=CoverSpec(required_fields=()),
                required_headings=(),
                rubric_criteria=(),
                gather_floor=8,
            )
        with pytest.raises(ValueError, match="reviewer_seat"):
            ReviewVerdict(
                ir_sha256="a" * 64,
                passed=True,
                rubric_rows=(),
                craft_findings=(),
                revision_tickets=(),
                reviewer_seat="writer",
            )
        with pytest.raises(ValueError, match="expected 2"):
            VisualBlock(
                visual_id="t1",
                kind="table",
                label="Table 1. Mismatch",
                headers=("A", "B"),
                rows=(("only-one",),),
            )
        with pytest.raises(ValueError, match="min_words"):
            WordBand(min_words=2000, max_words=1500, target_words=1800)


class TestClaimGraphLinter:
    def test_flags_paper_stacking_template_symmetry_and_unreferenced_claims(self) -> None:
        graph = ClaimGraph(
            thesis_or_purpose="Rebates determine public acceptance of carbon taxes.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Study one reports higher rural fuel bills.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S1", "4"),),
                ),
                ClaimNode(
                    claim_id="C2",
                    section_id="sec-1",
                    claim_text="Study two reports bus coverage gaps.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S2", "9"),),
                ),
                ClaimNode(
                    claim_id="C3",
                    section_id="sec-1",
                    claim_text="Study three reports rebate uptake.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S3", "12"),),
                ),
                ClaimNode(
                    claim_id="C4",
                    section_id="sec-2",
                    claim_text="Unsupported analytical synthesis.",
                    rhetorical_move="synthesis",
                    evidence_refs=(),
                ),
            ),
        )
        findings = lint_claim_graph(graph)
        codes = {f.code for f in findings}
        assert "claim-graph-paper-stacking" in codes
        assert "claim-graph-template-symmetry" in codes
        assert "claim-graph-unreferenced-claim" in codes
        unreferenced = [f for f in findings if f.code == "claim-graph-unreferenced-claim"]
        assert unreferenced[0].severity == "blocker"

    def test_clean_synthesized_asymmetric_graph_passes_with_zero_findings(self) -> None:
        graph = ClaimGraph(
            thesis_or_purpose="Targeted rebates offset rural regressivity better than exemptions.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Cross-regional surveys confirm higher rural fuel shares.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef("S1", "4"), EvidenceSpanRef("S2", "8")),
                ),
                ClaimNode(
                    claim_id="C2",
                    section_id="sec-1",
                    claim_text="However, household survey models understate carpooling shifts.",
                    rhetorical_move="method_critique",
                    evidence_refs=(EvidenceSpanRef("S3", "15"),),
                ),
                ClaimNode(
                    claim_id="C3",
                    section_id="sec-2",
                    claim_text="Rural Welsh council bus trials illustrate alternative policy levers.",
                    rhetorical_move="case_analysis",
                    evidence_refs=(),
                ),
                ClaimNode(
                    claim_id="C4",
                    section_id="sec-2",
                    claim_text="Combining direct rebates with transit funding balances both aims.",
                    rhetorical_move="synthesis",
                    evidence_refs=(EvidenceSpanRef("S1", "21"), EvidenceSpanRef("S3", "19")),
                ),
            ),
        )
        assert lint_claim_graph(graph) == []


class TestWritingSheetScalingAndSeedClassifier:
    @pytest.mark.parametrize(
        ("words", "expected"),
        [
            (500, 2),
            (1500, 2),
            (1501, 3),
            (3500, 3),
            (3501, 4),
            (5500, 4),
            (5501, 5),
            (7500, 5),
            (7501, 6),
            (12000, 6),
        ],
    )
    def test_recommended_writing_sheet_points_table(self, words: int, expected: int) -> None:
        assert recommended_writing_sheet_points(words) == expected

    def test_recommended_writing_sheet_points_rejects_invalid_values(self) -> None:
        with pytest.raises(ValueError):
            recommended_writing_sheet_points(0)
        with pytest.raises(ValueError):
            recommended_writing_sheet_points(-100)
        with pytest.raises(ValueError):
            recommended_writing_sheet_points(True)  # type: ignore[arg-type]

    def test_classify_student_seed(self) -> None:
        assert classify_student_seed("- carbon tax hits rural drivers [@S2]") == "bullet"
        assert classify_student_seed("carbon tax -> rural fuel bills up") == "bullet"
        assert classify_student_seed("High rural fuel costs and poor bus links") == "bullet"
        assert (
            classify_student_seed(
                "The policy make people pay more so many rural family cannot afford fuel"
            )
            == "rough_sentence"
        )
        assert (
            classify_student_seed("the rebate helps low income households pay for fuel.")
            == "rough_sentence"
        )
        assert (
            classify_student_seed(
                "The policy makes people pay more, so many rural families cannot afford fuel [@S2]."
            )
            == "complete_sentence"
        )


class TestStylometricProfiling:
    def test_esl_plain_vs_ornate_prose_and_blending(self) -> None:
        esl_sample = (
            "Rural drivers pay more for petrol each week [@S1]. "
            "Buses run only twice a day in many small towns. "
            "So families keep older cars and spend more money on fuel. "
            "Contact student@example.com for survey notes."
        )
        ornate_sample = (
            "Consequently, the institutionalization of decarbonization mechanisms produces "
            "disproportionate distributional vulnerability across peripheral populations "
            "whenever compensatory fiscal redistribution remains administratively fragmented [@S1]. "
            "Moreover, the infrastructural conceptualization of metropolitan electrification "
            "systematically marginalizes agricultural communities whose operationalization of "
            "daily mobility presupposes substantial vehicular dependency [@S2]."
        )

        esl_prof = compute_stylometric_profile(
            [esl_sample], mode="student_samples", sample_hashes=("h1",)
        )
        ornate_prof = compute_stylometric_profile(
            [ornate_sample], mode="student_samples", sample_hashes=("h2",)
        )

        assert ornate_prof.nominalization_rate > esl_prof.nominalization_rate
        assert ornate_prof.long_word_rate > esl_prof.long_word_rate
        assert ornate_prof.sentence_len_mean > esl_prof.sentence_len_mean
        assert ornate_prof.clause_depth_mean > esl_prof.clause_depth_mean
        assert "student@example.com" not in " ".join(esl_prof.scrubbed_excerpts)
        assert "[redacted-email]" in " ".join(esl_prof.scrubbed_excerpts)

        sheet_prof = compute_stylometric_profile(
            ["@S1 argues that rural drivers need cash rebates right away."],
            mode="writing_sheet",
            sample_hashes=("h3",),
        )
        assert sheet_prof.integral_citation_ratio == 1.0

        blended = blend_profiles(esl_prof, sheet_prof, sheet_weight=0.5)
        assert blended.mode == "combined"
        assert blended.sample_hashes == ("h1", "h3")
        assert blended.nominalization_rate == pytest.approx(
            (esl_prof.nominalization_rate + sheet_prof.nominalization_rate) / 2, abs=0.01
        )


class TestStylometryAuditAndNegativeContext:
    def test_detects_all_five_stylometric_cluster_signals(self) -> None:
        profile = esl_plain_profile()

        # 1. Nominalization spike cluster
        nom_body = (
            "The institutionalization of decarbonization mechanisms accelerates the fragmentation "
            "of infrastructural modernization and intensifies distributional vulnerability [@S1]. "
            "Administrative rationalization and fiscal centralization constrain regional "
            "diversification while exacerbating socioeconomic polarization across municipalities [@S2]. "
            "Subsequent operationalization of regulatory standardization reveals organizational "
            "discontinuation and accountability deterioration throughout implementation [@S3]."
        )
        # 2. Uniform cadence (6 sentences all exactly 16 words)
        cadence_sents = [
            "Local councils collect household fuel bills each winter to track regional energy costs across rural wards [@S1].",
            "Regional planners review monthly diesel receipts each spring to measure farm transport spending across coastal towns [@S2].",
            "National auditors inspect yearly rebate claims each autumn to verify direct payment delivery across border counties [@S3].",
            "County officers record weekly transit fares each summer to compare rural travel budgets across valley routes [@S1].",
            "Energy boards publish annual heating rates each winter to evaluate household relief schemes across upland farms [@S2].",
            "Transit panels check hourly shuttle counts each autumn to assess commuter service access across market towns [@S3].",
        ]
        # 3. RLHF crutches outside quotes
        rlhf_body = (
            "Furthermore, this pivotal reform underscores the multifaceted tapestry of climate policy "
            "— balancing rural budgets — while serving as a testament to state ambition [@S1]. "
            "Moreover, it is worth noting that it could perhaps be argued that carbon taxes "
            "not only cut emissions but also reshape transport [@S2]."
        )
        # 4. Opener symmetry (3 paragraphs starting identically)
        opener_body = (
            "In addition, rural counties rely heavily on diesel vans [@S1].\n\n"
            "In addition, bus routes rarely connect small farms to clinics [@S2].\n\n"
            "In addition, electric charging points remain scarce outside cities [@S3]."
        )
        # 5. Unsourced analytical filler (>160 words, 0 citations, generic filler)
        filler_body = (
            "In recent years, energy policy has become a complex and important issue across modern society. "
            "Many people recognize that climate rules play a key role in shaping various outcomes today. "
            "Overall, numerous challenges arise whenever governments adjust rules in a broad economic landscape. "
            "It is clear that a wide range of factors affect how communities respond in this context. "
            "Broadly speaking, significant shifts in public habits depend on various social and financial trends. "
            "Generally, these complex dynamics have become crucial for leaders trying to manage overall change. "
            "In recent years, modern society has faced numerous important questions about fairness and growth. "
            "Many people agree that local conditions play a vital role across a wide range of regions. "
            "Overall, it is clear that essential policy debates remain complex in today's changing landscape. "
            "Broadly, significant adjustments take time because various groups experience different daily pressures. "
            "Generally, these numerous challenges highlight why leaders consider broad social impact carefully. "
            "In this context, various communities continue to adapt to significant changes across modern society today. "
            "Overall, a wide range of factors will remain crucial as complex policy choices unfold globally."
        )

        manuscript = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Test Stylometry Signals",
            sections=(
                parse_section_markdown("sec-nom", "Nominalizations", nom_body),
                parse_section_markdown("sec-cad", "Cadence", " ".join(cadence_sents)),
                parse_section_markdown("sec-rlhf", "Crutches", rlhf_body),
                parse_section_markdown("sec-open", "Openers", opener_body),
                parse_section_markdown("sec-fill", "Policy Analysis", filler_body),
            ),
        )

        findings = audit_stylometry(manuscript, profile, window_words=150)
        codes = {f.code for f in findings}
        assert "stylometry-nominalization-cluster" in codes
        assert "stylometry-uniform-cadence" in codes
        assert "stylometry-rlhf-crutches" in codes
        assert "stylometry-opener-symmetry" in codes
        assert "stylometry-unsourced-filler" in codes

        highlights = top_polish_highlights(findings, limit=3)
        assert len(highlights) == 3
        assert highlights[0].code == "stylometry-rlhf-crutches"

    def test_negative_context_quotes_and_clean_human_prose_pass_cleanly(self) -> None:
        """Per CODING_STANDARDS.md §2: quoted AI-like words and natural human prose must NOT trigger."""
        profile = standard_profile()
        clean_body = (
            'Smith wrote, "Furthermore, this pivotal reform underscores a multifaceted tapestry" [@S1, p. 12]. '
            '"Moreover, it is worth noting that rural transit serves as a testament to local resilience" [@S2, p. 7]. '
            "Still, raw household bills tell a plainer story. "
            "Families in Powys spent 9.4% of weekly income on petrol after the 2022 duty rise, "
            "whereas urban drivers in Cardiff spent 3.1% [@S1, p. 18]. "
            "Why did the gap stay so wide? "
            "Hourly bus links vanished on four rural routes during the same winter, leaving shift workers "
            "with no practical way to drop a second car [@S2, p. 9; @S3, p. 4].\n\n"
            "Direct rebates change that math quickly. "
            "When British Columbia returned revenue per adult, low-income rural homes came out ahead by "
            "year two [@S3, p. 11]. "
            "Critics still point out that quarterly cheques lag behind weekly pump prices, "
            "a timing friction that hurts cash-constrained tenants [@S2, p. 14]."
        )
        # Also test that an Introduction section with varied-length unsourced overview prose
        # does NOT trigger stylometry-unsourced-filler.
        intro_overview = (
            "Carbon taxes spark sharp debate. "
            "In recent years, energy policy has become a complex and important issue across modern society, "
            "especially where rural drivers lack reliable public buses or rail lines. "
            "Many people see high pump prices every week. "
            "Overall, numerous challenges arise whenever governments adjust fuel rules across regions with very "
            "different household incomes, road distances, and heating systems. "
            "Fairness matters just as much as emissions. "
            "It is clear that a wide range of factors affect how communities respond in this context, "
            "from farm freight bills to winter commuting costs. "
            "This essay tests that trade-off directly. "
            "Broadly speaking, significant shifts in household budgets depend on whether tax revenue returns "
            "to families quickly through per-adult cheques or disappears into general funds. "
            "Timing shapes public trust. "
            "Generally, these complex dynamics have become crucial for leaders trying to manage overall change "
            "without pushing low-income rural towns into deeper transport hardship across the next decade. "
            "The sections below weigh UK and Canadian data side by side."
        )

        manuscript = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Clean Academic Prose",
            sections=(
                parse_section_markdown("sec-intro", "Introduction", intro_overview),
                parse_section_markdown("sec-body", "Rural Fuel Costs", clean_body),
            ),
        )
        findings = audit_stylometry(manuscript, profile)
        assert findings == []


class TestStudentVoicePreservation:
    def test_clean_esl_grammar_repair_passes_with_zero_findings(self) -> None:
        profile = esl_plain_profile()
        raw_seed = "The policy make people pay more, so many rural family cannot afford fuel [@S2]."
        repaired = (
            "The policy makes people pay more, so many rural families cannot afford fuel [@S2]."
        )

        manuscript = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="ESL Repair Pass",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Rural Impact",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text=repaired,
                                origin="student_repaired",
                                locked_citations=(
                                    CitationAnchor(source_id="S2", page=None, raw_marker="[@S2]"),
                                ),
                                source_note_id="note-1",
                                source_note_text=raw_seed,
                            ),
                        ),
                    ),
                ),
            ),
            seed_notes=(
                StudentSeedNote(
                    note_id="note-1",
                    section_id="sec-1",
                    kind="rough_sentence",
                    raw_text=raw_seed,
                    citation_ids=("S2",),
                ),
            ),
        )
        assert audit_student_voice_preservation(manuscript, profile) == []

    def test_ornate_rlhf_inflation_triggers_voice_register_inflation(self) -> None:
        profile = esl_plain_profile()
        raw_seed = "The policy make people pay more [@S2]"
        inflated = (
            "Consequently, the implementation of fiscal carbon instruments disproportionately "
            "exacerbates socioeconomic vulnerability across rural populations [@S2]."
        )

        manuscript = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Register Inflation Fail",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Rural Impact",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text=inflated,
                                origin="student_expanded",
                                locked_citations=(
                                    CitationAnchor(source_id="S2", page=None, raw_marker="[@S2]"),
                                ),
                                source_note_id="note-1",
                                source_note_text=raw_seed,
                            ),
                        ),
                    ),
                ),
            ),
            seed_notes=(
                StudentSeedNote(
                    note_id="note-1",
                    section_id="sec-1",
                    kind="rough_sentence",
                    raw_text=raw_seed,
                    citation_ids=("S2",),
                ),
            ),
        )
        findings = audit_student_voice_preservation(manuscript, profile)
        codes = {f.code for f in findings}
        assert "voice-register-inflation" in codes

    def test_dropped_citation_and_overwritten_complete_sentence_flagged(self) -> None:
        profile = standard_profile()
        manuscript = ManuscriptIR(
            sequence_id="MOD1004AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Dropped Citation and Overwrite",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Analysis",
                    heading_locked_by_outline=False,
                    paragraphs=(
                        (
                            SentenceUnit(
                                sentence_id="sec-1.p1.s1",
                                text="Rural fuel bills climbed quickly during winter [@S1].",
                                origin="assistant",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", page=None, raw_marker="[@S1]"),
                                ),
                            ),
                            SentenceUnit(
                                sentence_id="sec-1.p1.s2",
                                text=(
                                    "Public transit subsidies can offset rising commuter fuel costs "
                                    "across small regional municipalities [@S1]."
                                ),
                                origin="student_complete",
                                locked_citations=(
                                    CitationAnchor(source_id="S1", page=None, raw_marker="[@S1]"),
                                ),
                                source_note_id="note-complete",
                                source_note_text="Bus funding helps small towns cope with fuel prices.",
                            ),
                        ),
                    ),
                ),
            ),
            seed_notes=(
                StudentSeedNote(
                    note_id="note-cite",
                    section_id="sec-1",
                    kind="bullet",
                    raw_text="- rural fuel bills climbed in winter [@S2]",
                    citation_ids=("S2",),
                ),
                StudentSeedNote(
                    note_id="note-complete",
                    section_id="sec-1",
                    kind="complete_sentence",
                    raw_text="Bus funding helps small towns cope with fuel prices.",
                    citation_ids=(),
                ),
            ),
        )
        findings = audit_student_voice_preservation(manuscript, profile)
        codes = {f.code for f in findings}
        assert "voice-seed-dropped" in codes
        assert "voice-complete-overwritten" in codes


class TestManuscriptCodec:
    def test_split_sentences_preserves_abbreviations_decimals_and_citations(self) -> None:
        text = (
            "As Dr. Smith et al. showed in Fig. 2 (e.g. rural routes), costs rose 3.14% "
            "per quarter [@S1, p. 14; @S2, pp. 20-22]. "
            "However, @S3 noted lower diesel taxes in U.K. towns. "
            "Did rebates close the gap?"
        )
        sents = split_sentences(text)
        assert len(sents) == 3
        assert "Dr. Smith et al." in sents[0]
        assert "Fig. 2 (e.g. rural routes)" in sents[0]
        assert "3.14%" in sents[0]
        assert "[@S1, p. 14; @S2, pp. 20-22]." in sents[0]
        assert "However, @S3 noted lower diesel taxes in U.K. towns." == sents[1]
        assert sents[2] == "Did rebates close the gap?"

        anchors = extract_citation_anchors(text)
        assert [(a.source_id, a.page) for a in anchors] == [
            ("S1", "14"),
            ("S2", "20-22"),
            ("S3", None),
        ]

    def test_parse_section_markdown_links_seeds_and_quotes(self) -> None:
        seed = StudentSeedNote(
            note_id="n1",
            section_id="sec-1",
            kind="rough_sentence",
            raw_text="The policy make rural drivers pay more for petrol [@S1]",
            citation_ids=("S1",),
        )
        body = (
            "The policy makes rural drivers pay more for petrol [@S1, p. 14]. "
            '"Rural commuters spent double the urban share" [@S2, p. 7].'
        )
        sec = parse_section_markdown(
            "sec-1",
            "Rural Effects",
            body,
            heading_locked=True,
            seed_notes=(seed,),
        )
        assert len(sec.paragraphs) == 1
        s1, s2 = sec.paragraphs[0]
        assert s1.origin == "student_repaired"
        assert s1.source_note_id == "n1"
        assert s1.source_note_text == seed.raw_text
        assert s1.locked_citations[0].source_id == "S1"
        assert s1.locked_citations[0].page == "14"
        assert s2.origin == "quote"
        assert s2.locked_citations[0].source_id == "S2"

    def test_pack_round_trip_and_markdown_rendering(self) -> None:
        pack = {
            "title": "Carbon Pricing and Rural Mobility",
            "sections": [
                {
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "heading_locked_by_outline": True,
                    "body": "Carbon taxes shift fuel demand [@S1, p. 5].\n\nRural towns face steeper trips [@S2].",
                },
                {
                    "section_id": "sec-2",
                    "heading": "Evidence",
                    "body": "Dr. Patel et al. found a 3.5% gap [@S2, pp. 11-12].",
                },
            ],
            "tables": [
                {
                    "visual_id": "table-1",
                    "section_id": "sec-2",
                    "label": "Table 1. Fuel cost share by region [@S2, p. 12]",
                    "headers": ["Region", "Share"],
                    "rows": [["Rural", "9.4%"], ["Urban", "3.1%"]],
                }
            ],
            "figures": [
                {
                    "visual_id": "fig-1",
                    "after_section": "Introduction",
                    "title": "Weekly commuting miles [@S1, p. 6]",
                    "number": 1,
                }
            ],
            "rejected_source_ids": ["S9"],
        }

        ir = pack_to_manuscript(
            "MOD1004AA-1",
            pack,
            contract_sha256="c" * 64,
            evidence_sha256="e" * 64,
            revision=2,
        )
        assert ir.title == "Carbon Pricing and Rural Mobility"
        assert ir.rejected_source_ids == ("S9",)
        assert len(ir.sections) == 2
        assert len(ir.sections[0].visuals) == 1
        assert ir.sections[0].visuals[0].kind == "figure"
        assert ir.sections[0].visuals[0].label_citations[0].source_id == "S1"
        assert ir.sections[0].visuals[0].label_citations[0].page == "6"
        assert len(ir.sections[1].visuals) == 1
        assert ir.sections[1].visuals[0].label_citations[0].source_id == "S2"

        rendered_md = manuscript_to_markdown(ir)
        assert "# Carbon Pricing and Rural Mobility" in rendered_md
        assert "## Introduction" in rendered_md
        assert "**Table 1. Fuel cost share by region [@S2, p. 12]**" in rendered_md
        assert "| Region | Share |" in rendered_md

        round_tripped_pack = manuscript_to_pack(ir)
        ir_again = pack_to_manuscript(
            "MOD1004AA-1",
            round_tripped_pack,
            contract_sha256="c" * 64,
            evidence_sha256="e" * 64,
            revision=2,
        )
        assert ir_again == ir
        assert ir_again.ir_sha256 == ir.ir_sha256

    def test_pack_to_manuscript_visual_coercion_seed_notes_and_round_trip(self) -> None:
        pack = {
            "assessment": "Fallback Assessment Title",
            "sections": [
                {
                    "section_id": "sec-intro",
                    "heading": "Introduction",
                    "body": "Public transit pricing alters peak mode share [@S1, p. 4].",
                    "visuals": [
                        {
                            "visual_id": "tbl-inline",
                            "kind": "invalid_kind",
                            "headers": ["Metric", "Value"],
                            "rows": [["Bus share", "24%"]],
                            "caption": "Baseline corridor summary.",
                            "source_note": "Source: [@S1, p. 4].",
                        }
                    ],
                },
                {
                    "section_id": "sec-results",
                    "heading": "Results",
                    "body": "Ridership rose after off-peak caps [@S2, p. 9].",
                },
            ],
            "tables": [
                {
                    "visual_id": "tbl-inline",
                    "section_id": "sec-intro",
                    "label": "Duplicate Should Be Skipped",
                },
                {
                    "visual_id": "tbl-extra",
                    "after_section": "results",
                    "label": "Table 2. Fare revenue by zone",
                    "label_citations": [{"source_id": "S2", "page": "9"}],
                    "headers": ["Zone", "Revenue"],
                    "rows": [["Outer", "1.2M"]],
                    "caption": "Annual fare revenue.",
                    "source_note": "Source: [@S2, p. 9].",
                },
            ],
            "figures": [
                {
                    "visual_id": "fig-chart",
                    "kind": "not_a_real_kind",
                    "title": "Off-peak ridership trend [@S2, p. 10]",
                    "number": 3,
                    "chart_type": "line",
                    "x_label": "Quarter",
                    "y_label": "Trips (k)",
                    "headers": ["Quarter", "Trips"],
                    "rows": [["Q1", "110"], ["Q2", "134"]],
                    "caption": "Quarterly trip growth.",
                    "source_note": "Source: [@S2, p. 10].",
                }
            ],
            "seed_notes": [
                {
                    "note_id": "seed-1",
                    "section_id": "sec-results",
                    "kind": "rough_sentence",
                    "raw_text": "Outer town buses gained evening riders [@S2].",
                    "citation_ids": ["S2"],
                }
            ],
        }

        ir = pack_to_manuscript("MOD2001-1", pack, revision=3)
        assert ir.title == "Fallback Assessment Title"
        assert len(ir.seed_notes) == 1
        assert ir.seed_notes[0].note_id == "seed-1"
        assert ir.seed_notes[0].section_id == "sec-results"
        assert ir.seed_notes[0].citation_ids == ("S2",)

        override_seed = StudentSeedNote(
            note_id="seed-override",
            section_id="sec-intro",
            kind="rough_sentence",
            raw_text="Public transit pricing alters peak mode share [@S1, p. 4].",
            citation_ids=("S1",),
        )
        ir_override = pack_to_manuscript("MOD2001-1", pack, revision=3, seed_notes=(override_seed,))
        assert ir_override.seed_notes == (override_seed,)
        assert ir_override.sections[0].paragraphs[0][0].source_note_id == "seed-override"

        intro_visuals = ir.sections[0].visuals
        assert len(intro_visuals) == 1
        assert intro_visuals[0].visual_id == "tbl-inline"
        assert intro_visuals[0].kind == "table"
        assert intro_visuals[0].label == "Table 1"
        assert intro_visuals[0].caption == "Baseline corridor summary."
        assert intro_visuals[0].source_note == "Source: [@S1, p. 4]."

        results_visuals = ir.sections[1].visuals
        assert [v.visual_id for v in results_visuals] == ["tbl-extra", "fig-chart"]
        assert results_visuals[0].label_citations == (CitationAnchor(source_id="S2", page="9"),)
        chart = results_visuals[1]
        assert chart.kind == "figure"
        assert chart.label == "Figure 3. Off-peak ridership trend [@S2, p. 10]"
        assert chart.chart_type == "line"
        assert chart.x_label == "Quarter"
        assert chart.y_label == "Trips (k)"
        assert chart.label_citations == (
            CitationAnchor(source_id="S2", page="10", raw_marker="[@S2, p. 10]"),
        )

        round_tripped = pack_to_manuscript("MOD2001-1", manuscript_to_pack(ir), revision=3)
        assert round_tripped == ir
        assert round_tripped.ir_sha256 == ir.ir_sha256

        empty_sec_ir = pack_to_manuscript(
            "MOD2001-2",
            {"title": "Visual Only", "figures": [{"title": "Standalone", "number": 1}]},
        )
        assert len(empty_sec_ir.sections) == 1
        assert empty_sec_ir.sections[0].section_id == "sec-1"
        assert empty_sec_ir.sections[0].visuals[0].label == "Figure 1. Standalone"


class TestEvidenceAndCoverExtensions:
    def test_evidence_record_harvard_metadata_roundtrip_and_backward_compat(self) -> None:
        full_rec = EvidenceRecord(
            source_id="S1",
            title="Urban Congestion Pricing in Practice",
            authors=("Smith, J.", "Patel, R."),
            year="2023",
            doi="10.1000/example.1",
            locator="sources/smith-2023.pdf",
            printed_pages=("12", "13", "14"),
            quotes=("Peak traffic fell across central junctions.",),
            key_findings=("Cordon pricing lowered peak volume.",),
            retracted=False,
            file_sha256="a" * 64,
            journal="Transport Policy",
            volume="128",
            issue="2",
            pages="12-14",
            publisher="Elsevier",
            place="London",
            edition="2nd",
            url="https://example.org/smith-2023",
            accessed="12 May 2026",
            source_type="journal_article",
        )
        assert EvidenceRecord.from_dict(full_rec.to_dict()) == full_rec
        assert hash(full_rec) == hash(EvidenceRecord.from_dict(full_rec.to_dict()))

        # Older persisted dicts omitting the new optional fields deserialize cleanly.
        legacy_dict = {
            "source_id": "S2",
            "title": "Legacy Source Record",
            "authors": ["Jones, A."],
            "year": "2022",
            "doi": None,
            "locator": "sources/jones.pdf",
            "printed_pages": ["4"],
            "quotes": [],
            "key_findings": [],
            "retracted": False,
        }
        restored = EvidenceRecord.from_dict(legacy_dict)
        assert restored.file_sha256 == ""
        assert restored.journal is None
        assert restored.url is None

        # Invalid file_sha256 rejected.
        with pytest.raises(ValueError, match="file_sha256"):
            EvidenceRecord(
                source_id="S3",
                title="Bad Hash",
                authors=("Lee, K.",),
                year="2024",
                file_sha256="not-a-hex-digest",
            )

    def test_cover_spec_anonymous_marking_and_field_values_roundtrip(self) -> None:
        cover = CoverSpec(
            required_fields=("Module Code", "Title"),
            optional_fields=("Tutor",),
            title_required=True,
            registration_required=True,
            layout_justified=True,
            anonymous_marking=True,
            field_values=(("Title", "Urban Mobility"), ("Module Code", "URB7010")),
        )
        # Normalized sorted tuple stays frozen and hashable.
        assert cover.field_values == (("Module Code", "URB7010"), ("Title", "Urban Mobility"))
        assert cover.field_values_map()["Module Code"] == "URB7010"
        dumped = cover.to_dict()
        assert dumped["anonymous_marking"] is True
        assert dumped["field_values"] == {"Module Code": "URB7010", "Title": "Urban Mobility"}
        assert CoverSpec.from_dict(dumped) == cover
        assert hash(cover) == hash(CoverSpec.from_dict(dumped))

        # Older dicts omitting anonymous_marking and field_values deserialize cleanly.
        legacy = {
            "required_fields": ["Module"],
            "optional_fields": [],
            "title_required": True,
            "registration_required": False,
            "layout_justified": True,
        }
        restored = CoverSpec.from_dict(legacy)
        assert restored.anonymous_marking is False
        assert restored.field_values == ()


_PRIVATE_DETECTOR_KPI_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"<\s*\d{1,2}\s*%\s*(?:practical\s+)?(?:ai\s+)?detector", re.IGNORECASE),
    re.compile(r"\bpractical\s+detector\b", re.IGNORECASE),
    re.compile(r"\bdetector\s+(?:ceiling|target|score\s+target|threshold)\b", re.IGNORECASE),
    re.compile(r"\b(?:ai\s+)?detector\s*(?:<=|<|under|below)\s*\d{1,2}\s*%", re.IGNORECASE),
)


def _find_private_detector_kpi_hits(text: str) -> list[str]:
    hits: list[str] = []
    for pat in _PRIVATE_DETECTOR_KPI_PATTERNS:
        for match in pat.finditer(text):
            hits.append(match.group(0))
    return hits


@pytest.mark.contract
def test_public_repo_files_contain_no_private_detector_score_targets() -> None:
    """Public source and docs must never contain private detector-score percentages or ceilings."""
    # Positive catcher proof: planted KPI strings must be caught.
    assert _find_private_detector_kpi_hits("Calibrated for <20% practical detector ceiling") != []
    assert _find_private_detector_kpi_hits("target detector ceiling under 15%") != []
    assert _find_private_detector_kpi_hits("AI detector < 20% score") != []
    # Negative proof: plain scholarship wording passes cleanly.
    assert (
        _find_private_detector_kpi_hits("These checks keep claims honest; not a detector score.")
        == []
    )

    repo_root = Path(__file__).resolve().parents[1]
    scan_paths: list[Path] = []
    for rel_dir in ("src", "docs"):
        base = repo_root / rel_dir
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file() and path.suffix.lower() in {".py", ".md", ".txt", ".rst"}:
                    scan_paths.append(path)
    for rel_file in ("ARCHITECTURE.md", "GLOSSARY.md", "README.md"):
        candidate = repo_root / rel_file
        if candidate.is_file():
            scan_paths.append(candidate)

    offenders: list[tuple[str, list[str]]] = []
    for path in scan_paths:
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits = _find_private_detector_kpi_hits(text)
        if hits:
            offenders.append((path.relative_to(repo_root).as_posix(), hits))
    assert offenders == [], f"Private detector-score KPI found in public files: {offenders}"


def test_stylometry_calibration_strips_bib_tables_citations_and_preserves_plain_prose() -> None:
    """Calibration strips trailing references (raw or scrubbed), tables, diary headings, and inline citations."""
    from essay_writer.workspace.voice_profile import scrub_voice_sample

    body = (
        "Public buses keep small towns connected when trains stop running. "
        "Drivers know local passengers and wait an extra minute at rural stops. "
        "Because tickets stay simple, older residents ride without stress. "
        "Clear timetables matter far more than flashy mobile apps."
    )
    bib = (
        "\n\nReferences\n\n"
        "Anderson, K. L., & Kowalski, M. P. (2021). Institutionalization of metropolitan "
        "electrification infrastructure and intergovernmental fiscal equalization. "
        "Transportation Research Part A, 148, 212-239.\n"
        "Bhattacharya, R., Lindqvist, S., & Okafor, C. (2022). Multi-jurisdictional "
        "decarbonization governance and operationalization constraints. Energy Policy, 164, 112890.\n"
    )
    table = (
        "\n\n| Corridor | Implementation Cost | Punctuality Improvement |\n"
        "| --- | --- | --- |\n"
        "| North Line | 1.2M | 14.2% |\n"
        "| South Line | 1.8M | 16.5% |\n"
    )
    clean_p = compute_stylometric_profile([body])
    bib_p = compute_stylometric_profile([body + bib])
    scrubbed_bib_p = compute_stylometric_profile([scrub_voice_sample(body + bib)])
    table_p = compute_stylometric_profile([body + table])
    cited_body = body.replace(
        "at rural stops.",
        "at rural stops (Smith et al., 2021; Jones & Patel, 2022).",
    )
    cited_p = compute_stylometric_profile([cited_body])

    for prof in (bib_p, scrubbed_bib_p, table_p, cited_p):
        assert abs(prof.nominalization_rate - clean_p.nominalization_rate) <= 1.0
        assert abs(prof.long_word_rate - clean_p.long_word_rate) <= 1.5
        assert abs(prof.sentence_len_mean - clean_p.sentence_len_mean) <= 1.5
    assert abs(cited_p.clause_depth_mean - clean_p.clause_depth_mean) <= 0.25

    # Prose merely mentioning "references" must NOT be truncated.
    prose_with_word = (
        "The author checked three references before submitting the report. "
        "Every chapter stayed clear and concise."
    )
    ref_word_p = compute_stylometric_profile([prose_with_word])
    assert ref_word_p.sentence_len_mean > 0


def test_seed_classifier_plain_english_and_gate4_guards_with_negative_controls() -> None:
    """Seed classifier, em-dash chain detection, domain allowlist, student_complete, and concluding headings."""
    # Positive: clean natural English (plural 'many people', 'that have/are/were', 'data show', UK single quote).
    for good in (
        "Many people use public buses every morning.",
        "Buses save rural commuters money each month.",
        "City clinics provide free health checks.",
        "The policies that have cut emissions remain popular.",
        "The data show higher costs in rural areas.",
        "Carbon taxes penalise rural commuters who rely on cars.",
        "Central banks control inflation through interest rates.",
        "Smith notes that ‘the policy fails.’",
    ):
        assert classify_student_seed(good) == "complete_sentence", good

    # Negative: genuine ESL grammar errors and verbless bullets still classify accurately.
    assert (
        classify_student_seed("The policy make people pay more for bus tickets.")
        == "rough_sentence"
    )
    assert classify_student_seed("Many family has no car in rural towns.") == "rough_sentence"
    assert classify_student_seed("High rural fuel costs and poor bus links") == "bullet"

    # Negative: 4 sentences each with 1 em-dash MUST trigger stylometry-rlhf-crutches (no None bypass).
    em_dash_units = tuple(
        SentenceUnit(
            sentence_id=f"sec-1.p1.s{i}",
            text=f"Municipal planners adjusted corridor {i} — cutting morning delays across busy junctions.",
            origin="assistant",
        )
        for i in range(1, 5)
    )
    em_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Em-dash Test",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(em_dash_units,),
            ),
        ),
    )
    assert any(
        f.code == "stylometry-rlhf-crutches"
        for f in audit_stylometry(em_ms, standard_profile(), window_words=150)
    )

    # Positive: concrete economics nouns under esl_plain_profile do NOT falsely trigger nominalization cluster;
    # Negative: heavy abstract nominalizations STILL trigger.
    plain_econ = (
        "Higher inflation raises food bills for households while weak employment cuts wage growth. "
        "Public investment and fair regulation help local institutions sustain competition and governance. "
        "Lower unemployment supports steady consumption and stable tax revenue across smaller regions."
    )
    plain_econ_sec = parse_section_markdown("sec-1", "Economics", plain_econ)
    plain_econ_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Plain Economics",
        sections=(plain_econ_sec,),
    )
    assert not any(
        f.code == "stylometry-nominalization-cluster"
        for f in audit_stylometry(plain_econ_ms, esl_plain_profile(), window_words=150)
    )

    heavy_nom = (
        "The institutionalization of decarbonization mechanisms accelerates infrastructural "
        "fragmentation and intensifies distributional vulnerability across peripheral municipalities. "
        "Administrative rationalization and fiscal centralization constrain regional diversification "
        "while exacerbating socioeconomic polarization and accountability deterioration. "
        "Subsequent operationalization of regulatory standardization reveals organizational "
        "discontinuation and implementation fragility across local agencies."
    )
    heavy_nom_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Heavy Nominalizations",
        sections=(parse_section_markdown("sec-1", "Economics", heavy_nom),),
    )
    assert any(
        f.code == "stylometry-nominalization-cluster"
        for f in audit_stylometry(heavy_nom_ms, esl_plain_profile(), window_words=150)
    )

    # Positive vs negative: student_complete prose is protected from cadence & RLHF crutches,
    # whereas identical assistant prose triggers both.
    cadence_sents = (
        "Furthermore, rural buses help older people reach town clinics on time each week.",
        "Many families in small villages share one old car for daily work trips.",
        "When bus fares drop, young workers can accept jobs in nearby market towns.",
        "Local drivers also know which stops have poor lighting after dark in winter.",
        "Small councils often struggle to fund evening routes when passenger counts fall low.",
        "In conclusion, steady public funding keeps basic rural transit alive for everyone.",
    )
    student_cadence_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Rural Transit",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Rural Bus Access",
                heading_locked_by_outline=False,
                paragraphs=(
                    tuple(
                        SentenceUnit(
                            sentence_id=f"sec-1.p1.s{i}", text=s, origin="student_complete"
                        )
                        for i, s in enumerate(cadence_sents, start=1)
                    ),
                ),
            ),
        ),
    )
    assert audit_stylometry(student_cadence_ms, esl_plain_profile()) == []

    ai_cadence_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Rural Transit",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Rural Bus Access",
                heading_locked_by_outline=False,
                paragraphs=(
                    tuple(
                        SentenceUnit(sentence_id=f"sec-1.p1.s{i}", text=s, origin="assistant")
                        for i, s in enumerate(cadence_sents, start=1)
                    ),
                ),
            ),
        ),
    )
    ai_cadence_codes = {f.code for f in audit_stylometry(ai_cadence_ms, esl_plain_profile())}
    assert {"stylometry-uniform-cadence", "stylometry-rlhf-crutches"} <= ai_cadence_codes

    # Positive: Concluding Remarks allows "In conclusion" + mild transition and "as noted earlier";
    # Negative: body section flags meta-signpost and "In conclusion" + "Furthermore";
    # Negative: real AI clichés inside Concluding Remarks STILL trigger stylometry-rlhf-crutches.
    conc_sec = parse_section_markdown(
        "sec-2",
        "Concluding Remarks",
        (
            "In conclusion, cool roofs reduce heat peaks rapidly across housing blocks. "
            "As noted earlier, shaded bus shelters protect waiting commuters during afternoon heatwaves. "
            "Furthermore, municipal teams gain steady resilience by pairing both steps."
        ),
    )
    conc_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Heat Policy",
        sections=(conc_sec,),
    )
    conc_codes = {f.code for f in audit_stylometry(conc_ms, standard_profile())}
    assert "stylometry-meta-signposting" not in conc_codes
    assert "stylometry-rlhf-crutches" not in conc_codes

    slop_conc_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Heat Policy",
        sections=(
            parse_section_markdown(
                "sec-2",
                "Concluding Remarks",
                "In conclusion, this pivotal reform underscores a multifaceted rich tapestry of cooling.",
            ),
        ),
    )
    assert any(
        f.code == "stylometry-rlhf-crutches"
        for f in audit_stylometry(slop_conc_ms, standard_profile())
    )

    body_signpost_sec = parse_section_markdown(
        "sec-3",
        "Empirical Findings",
        (
            "As noted earlier, shaded bus shelters protect waiting commuters during afternoon heatwaves. "
            "Furthermore, cool roofs lower top-floor heat. In conclusion, costs remain modest."
        ),
    )
    body_signpost_ms = ManuscriptIR(
        sequence_id="MOD3002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Heat Policy",
        sections=(body_signpost_sec,),
    )
    body_codes = {f.code for f in audit_stylometry(body_signpost_ms, standard_profile())}
    assert {"stylometry-meta-signposting", "stylometry-rlhf-crutches"} <= body_codes

    # Base/plural present SVO verbs classify as complete_sentence, and diary headings/bullets calibrate cleanly.
    for svo in (
        "Municipal depots supply rural clinics with vaccines.",
        "Local teams deliver fresh meals each week.",
        "Public grants cover evening route deficits.",
    ):
        assert classify_student_seed(svo) == "complete_sentence", svo

    diary_prose = (
        "I shadowed the triage nurse during morning intake. "
        "The ward moved fast, and I worried about slowing the team down. "
        "Later my mentor showed me how short handovers prevent missed allergies."
    )
    diary_raw = (
        "Week 1: 14 October - Ward Placement\n\n"
        "- Observed morning handover\n"
        "- Checked triage forms\n\n"
        f"{diary_prose}"
    )
    p_clean = compute_stylometric_profile([diary_prose])
    p_diary = compute_stylometric_profile([diary_raw])
    assert abs(p_diary.sentence_len_mean - p_clean.sentence_len_mean) <= 1.0
    assert abs(p_diary.sentence_len_std - p_clean.sentence_len_std) <= 1.0

    # Linear-time ReDoS regression guard on heading & table separator regexes.
    import time

    t0 = time.process_time()
    _ = compute_stylometric_profile(
        ["references" + (" " * 50_000) + "x\n" + "---|---" + (" " * 50_000) + "x"]
    )
    assert time.process_time() - t0 < 2.0


def test_standard_vs_esl_profiles_and_legacy_standard_refresh() -> None:
    from essay_writer.domain.ir import StylometricProfile
    from essay_writer.domain.stylometry_clarity import refresh_legacy_standard_profile
    from essay_writer.domain.stylometry_rules import (
        LEGACY_STANDARD_METRICS,
        STANDARD_PROFILE_METRICS,
    )

    std = standard_profile()
    esl = esl_plain_profile()

    assert (
        std.sentence_len_mean,
        std.sentence_len_std,
        std.clause_depth_mean,
        std.nominalization_rate,
        std.discourse_marker_rate,
        std.passive_voice_ratio,
        std.integral_citation_ratio,
        std.long_word_rate,
    ) == STANDARD_PROFILE_METRICS
    assert STANDARD_PROFILE_METRICS == (17.5, 7.0, 1.5, 4.2, 22.0, 0.16, 0.4, 7.5)
    assert LEGACY_STANDARD_METRICS == (19.5, 6.8, 1.8, 5.5, 28.0, 0.22, 0.4, 9.0)
    assert (
        esl.sentence_len_mean,
        esl.sentence_len_std,
        esl.clause_depth_mean,
        esl.nominalization_rate,
        esl.discourse_marker_rate,
        esl.passive_voice_ratio,
        esl.integral_citation_ratio,
        esl.long_word_rate,
    ) == (15.0, 5.5, 1.2, 3.0, 18.0, 0.12, 0.35, 5.0)
    assert std.sentence_len_mean > esl.sentence_len_mean
    assert std.sentence_len_std > esl.sentence_len_std

    legacy_cjk = StylometricProfile(
        mode="standard",
        sample_hashes=("deadbeef12345678",),
        sentence_len_mean=19.5,
        sentence_len_std=6.8,
        clause_depth_mean=1.8,
        nominalization_rate=5.5,
        discourse_marker_rate=28.0,
        passive_voice_ratio=0.22,
        integral_citation_ratio=0.4,
        long_word_rate=9.0,
        scrubbed_excerpts=("香港公屋輪候時間較長",),
    )
    upgraded = refresh_legacy_standard_profile(legacy_cjk)
    assert upgraded.mode == "standard"
    assert upgraded.sample_hashes == ("deadbeef12345678",)
    assert upgraded.scrubbed_excerpts == ("香港公屋輪候時間較長",)
    assert upgraded.sentence_len_mean == 17.5
    assert upgraded.sentence_len_std == 7.0
    assert upgraded.clause_depth_mean == 1.5
    assert upgraded.nominalization_rate == 4.2
    assert upgraded.discourse_marker_rate == 22.0
    assert upgraded.passive_voice_ratio == 0.16
    assert upgraded.integral_citation_ratio == 0.4
    assert upgraded.long_word_rate == 7.5

    custom_standard = StylometricProfile(
        mode="standard",
        sample_hashes=(),
        sentence_len_mean=20.0,
        sentence_len_std=6.8,
        clause_depth_mean=1.8,
        nominalization_rate=5.5,
        discourse_marker_rate=28.0,
        passive_voice_ratio=0.22,
        integral_citation_ratio=0.4,
        long_word_rate=9.0,
    )
    assert refresh_legacy_standard_profile(custom_standard) is custom_standard
    assert refresh_legacy_standard_profile(esl) is esl

    for other_mode in ("student_samples", "writing_sheet", "combined"):
        other = StylometricProfile(
            mode=other_mode,
            sample_hashes=("1234567890abcdef",),
            sentence_len_mean=19.5,
            sentence_len_std=6.8,
            clause_depth_mean=1.8,
            nominalization_rate=5.5,
            discourse_marker_rate=28.0,
            passive_voice_ratio=0.22,
            integral_citation_ratio=0.4,
            long_word_rate=9.0,
        )
        assert refresh_legacy_standard_profile(other) is other
