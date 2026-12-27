"""Unit, calibration, and surfacing tests for plain-first stylometry clarity gates."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    SentenceUnit,
    StylometricProfile,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.stylometry import (
    audit_stylometry,
    esl_plain_profile,
    standard_profile,
    top_polish_highlights,
)
from essay_writer.domain.stylometry_clarity import (
    audit_clause_overload,
    audit_dense_prose_drift,
    audit_long_wall_paragraph,
    sentence_clarity_clause_metrics,
)
from essay_writer.domain.stylometry_cleaning import clean_prose_for_metrics, tokenize_words
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import work_dir

FIXTURES = Path(__file__).resolve().parent / "fixtures"

CLARITY_CODES: frozenset[str] = frozenset(
    {
        "stylometry-long-wall-paragraph",
        "stylometry-passive-cluster",
        "stylometry-clause-overload",
        "stylometry-dense-prose-drift",
    }
)


def _manuscript_from_body(
    body: str,
    *,
    heading: str = "Analysis",
    section_id: str = "sec-analysis",
) -> ManuscriptIR:
    return ManuscriptIR(
        sequence_id="CLRT1001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Clarity Calibration",
        sections=(parse_section_markdown(section_id, heading, body),),
    )


def _manuscript_from_markdown_sections(markdown_text: str) -> ManuscriptIR:
    sections: list[SectionIR] = []
    heading = "Analysis"
    chunks: list[str] = []
    idx = 0
    for line in markdown_text.splitlines():
        if line.startswith("## "):
            body = "\n".join(chunks).strip()
            if body:
                idx += 1
                sections.append(parse_section_markdown(f"sec-{idx}", heading, body))
            heading = line[3:].strip()
            chunks = []
        elif not line.startswith("# "):
            chunks.append(line)
    body = "\n".join(chunks).strip()
    if body:
        idx += 1
        sections.append(parse_section_markdown(f"sec-{idx}", heading, body))
    return ManuscriptIR(
        sequence_id="CLRT1002-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Fixture Calibration",
        sections=tuple(sections),
    )


def _law_student_profile() -> StylometricProfile:
    return StylometricProfile(
        mode="student_samples",
        sample_hashes=("a" * 16,),
        sentence_len_mean=24.0,
        sentence_len_std=7.2,
        clause_depth_mean=2.2,
        nominalization_rate=5.0,
        discourse_marker_rate=22.0,
        passive_voice_ratio=0.18,
        integral_citation_ratio=0.45,
        long_word_rate=8.5,
    )


CLEAN_CALIBRATION_PASSAGES: tuple[tuple[str, str, str], ...] = (
    (
        "stem_hydrology_colons_and_parens",
        "Hydrological Findings",
        (
            "Gauge logs recorded peak runoff at 14:30 after three days of upland rain [@S1]. "
            "The valley catchment reached a 3:1 runoff-to-storage ratio (measured at Station B, "
            "n = 48, p < 0.01) before midnight [@S1]. Short storms drained fast. "
            "Because peat soils stayed saturated since November, that second front pushed river "
            "levels over the flood wall [@S2]. Downstream farms bore the sharpest loss."
        ),
    ),
    (
        "stem_systems_latency",
        "Cache Behaviour",
        (
            "Lease invalidation cut tail latency by 24% across read-heavy nodes [@S1]. "
            "Writes stayed slower. That gap widened when clusters crossed three availability zones "
            "(each carrying independent quorum clocks, which added 6 ms per hop) [@S1]. "
            "Since replica queues rarely filled during off-peak hours, operators kept the simpler "
            "ring layout [@S2]."
        ),
    ),
    (
        "stem_battery_thermal",
        "Thermal Stability",
        (
            "Cell temperatures stayed below 42 C during standard charging (1C rate, ambient 22 C) "
            "[@S1]. Rapid charging changed the profile sharply. Three factors drove the rise: "
            "anode impedance, tab resistance, and poor contact along the cooling plate [@S2]. "
            "Adding a graphite pad cut peak gradients by half."
        ),
    ),
    (
        "business_margin_ratios",
        "Operating Margins",
        (
            "Retail margins held steady at 6.4% despite rising freight rates [@S1]. "
            "Wholesale accounts told a different story. Management maintained a 2:1 inventory "
            "cover ratio for staple lines, and that buffer shielded supermarkets during port "
            "strikes [@S2]. Regional depots adjusted order cycles within two weeks."
        ),
    ),
    (
        "business_supply_chain",
        "Lead Time Analysis",
        (
            "Direct rail contracts trimmed delivery variance across northern plants [@S1]. "
            "Small suppliers still struggled. Since port clearance took four extra days in winter, "
            "assemblers held backup stock near Antwerp [@S2]. The extra warehouse fee stayed small "
            "compared with idle line penalties."
        ),
    ),
    (
        "law_statutory_list",
        "Statutory Scope",
        (
            "Section 14 sets out three duties for licensed carriers: maintaining a public safety "
            "register; notifying regulators within 24 hours of a fault; and auditing subcontractors "
            "each year [@S1]. Courts read those duties strictly. In Patel v North Rail, the panel "
            "held that informal emails did not satisfy written notice [@S2]."
        ),
    ),
    (
        "law_contract_remedies",
        "Remedies Analysis",
        (
            "Damages aim to place the claimant where full performance would have left them [@S1]. "
            "That rule narrows when loss is too remote. Since the supplier had no notice of the "
            "penalty clause in the buyer's onward sale, the court refused special profits [@S2]. "
            "Ordinary replacement costs remained recoverable in full."
        ),
    ),
    (
        "policy_housing_comparison",
        "Regional Housing Supply",
        (
            "Council land releases raised starter-home starts by 19% in two midland districts [@S1]. "
            "Private permits lagged behind. Local planners noted three bottlenecks: grid hookups, "
            "water-quality offsets, and slow highway sign-off [@S2]. Fixing sewer capacity mattered "
            "more than cutting planning fees."
        ),
    ),
    (
        "humanities_archive_study",
        "Archival Evidence",
        (
            "Parish ledgers from 1842 show seasonal wages peaking during the September harvest "
            "(see County Roll 4, folio 19) [@S1]. Winter work vanished quickly. Since spinning "
            "mills hired mostly younger single women, older cottage weavers leaned on parish relief "
            "[@S2]. That divide shaped local petition language for a decade."
        ),
    ),
    (
        "health_clinical_trial",
        "Clinical Outcomes",
        (
            "Patients received oral doses at 08:30 and 14:30 under a 1:1 randomisation schedule "
            "(median stay 6 days, IQR 4-9 days) [@S1]. Pain scores fell within 48 hours. "
            "Mild nausea appeared in twelve participants, though no ward stopped the protocol [@S2]. "
            "Follow-up clinics confirmed durable recovery at week eight."
        ),
    ),
    (
        "health_public_uptake",
        "Clinic Access",
        (
            "Evening clinic hours lifted first-dose uptake among shift workers by 14 points [@S1]. "
            "Text reminders helped too. Because mobile vans parked outside bus interchanges, "
            "commuters dropped in without booking ahead [@S2]. Rural parishes still needed "
            "weekend outreach."
        ),
    ),
    (
        "reflective_diary_placement",
        "Week 4 Placement Log",
        (
            "Tuesday's ward handover taught me how fast small notes prevent medication delays "
            "[@S1]. I had rushed my morning chart check. After my mentor paused to show me her "
            "three-point checklist, I slowed down and caught a duplicate fluid order at 14:30. "
            "Next week I will verify allergy bands before printing discharge forms."
        ),
    ),
)

DENSE_CALIBRATION_PASSAGES: tuple[tuple[str, str, str], ...] = (
    (
        "stem_stacked_clauses",
        "Model Evaluation",
        (
            "The coupled hydrological model diverged across upland sub-basins although rainfall "
            "inputs were bias-corrected, because snowmelt parameters remained static whereas soil "
            "permeability shifted sharply while winter drainage channels stayed frozen [@S1]."
        ),
    ),
    (
        "business_stacked_clauses",
        "Capital Structure",
        (
            "Regional lenders tightened syndicated covenants whereas mid-cap borrowers sought "
            "longer grace periods; because refinancing spreads widened sharply, treasury desks "
            "deferred expansion although operating cash flow remained positive across core plants "
            "[@S1]."
        ),
    ),
    (
        "law_dense_drift",
        "Judicial Review",
        (
            "Appellate courts traditionally defer to specialist regulators although technical "
            "evidence conflicts, while judges still scrutinise procedural fairness, statutory "
            "purpose, and consultation records whenever an authority departs from published policy "
            "guidance [@S1]. Licensing boards exercise delegated powers whose outer boundaries "
            "depend on parliamentary wording, because claimants challenge abrupt fee revisions, "
            "truncated hearings, and undisclosed scoring rubrics across sector tribunals [@S1]. "
            "Commercial parties favour rapid certainty whereas consumer advocates argue that "
            "hurried determinations conceal distributional harms, weak impact forecasts, and "
            "unexamined alternatives while long concessions remain contested [@S2]. Reviewing "
            "panels weigh competing public duties, institutional competence, and remedial delay "
            "unless statutory schemes specify proportionality criteria, which leaves administrative "
            "orders exposed to protracted challenge [@S2]."
        ),
    ),
    (
        "policy_long_sentence",
        "Transport Equity",
        (
            "County transport authorities overseeing sparse rural parishes across northern England "
            "consistently report that fragmented commercial bus timetables paired with rising "
            "private insurance premiums and sparse evening rail links leave shift-working families "
            "with no practical alternative to running older petrol vehicles despite steep annual "
            "fuel duty charges and winter repair bills [@S1]."
        ),
    ),
    (
        "health_passive_cluster",
        "Ward Audit",
        (
            "Discharge summaries were reviewed by ward pharmacists across four hospitals [@S1]. "
            "Dose discrepancies were logged by junior clinicians during evening shifts [@S1]. "
            "Follow-up calls were scheduled by clinic nurses before Friday noon [@S2]. "
            "Readmission flags were audited by regional managers at month end [@S2]."
        ),
    ),
    (
        "humanities_clause_comma_overload",
        "Historiography",
        (
            "Archival editors revised nineteenth-century parish narratives, reordered witness "
            "depositions, trimmed local dialect phrases, and smoothed partisan disputes, although "
            "court clerks preserved original margin notes, whereas municipal printers omitted "
            "dissenting petitions from published county volumes [@S1]."
        ),
    ),
    (
        "stem_dense_drift",
        "Sensor Calibration",
        (
            "Dual-band lidar arrays reduce canopy occlusion during dry summer flights although "
            "backscatter noise increases sharply, calibration offsets drift, and return timing "
            "blurs whenever humid coastal fog settles over steep terrain [@S1]. Airborne platforms "
            "experience pitch variation, wing vibration, and irregular ground speed while crossing "
            "ridge lines, because post-flight filters must align inertial frames, correct beam "
            "angles, and mask water reflections [@S1]. Dense point clouds improve slope mapping "
            "across open quarries whereas heavy storage volumes, slow tiling pipelines, and "
            "inconsistent ground classification still delay municipal flood models which rely on "
            "hourly updates [@S2]. Vertical bias accumulates across overlapping swaths, degrades "
            "culvert heights, and distorts runoff routing unless field teams pair flight strips "
            "with surveyed control pegs whose coordinates anchor each corridor [@S2]."
        ),
    ),
    (
        "business_wall_paragraph",
        "Procurement Review",
        " ".join(
            f"Regional depot {idx} logged quarterly pallet turnover, carrier punctuality, and cold-chain spoilage across twelve retail routes [@S1]."
            for idx in range(1, 17)
        ),
    ),
    (
        "policy_stacked_semicolons",
        "Fiscal Federalism",
        (
            "Municipal councils deferred bridge maintenance across rural corridors; regional "
            "boards contested matching grant rules; central ministries withheld capital transfers "
            "although independent engineers warned that deferred repairs doubled lifecycle outlays "
            "[@S1]."
        ),
    ),
    (
        "diary_stacked_clauses",
        "Week 5 Placement Log",
        (
            "I paused the discharge briefing although the ward felt rushed, because the carer "
            "looked uncertain whereas the printed sheet listed three conflicting times while the "
            "pharmacy courier had not yet delivered the evening blister pack [@S1]."
        ),
    ),
)

MONOTONOUS_CADENCE_PASSAGES: tuple[tuple[str, str], ...] = (
    (
        "stem_flat_cadence",
        (
            "Coastal sensors recorded steady salinity shifts across twelve estuarine stations "
            "during early autumn tides [@S1]. "
            "Field crews collected paired sediment cores across twelve estuarine stations during "
            "early autumn tides [@S1]. "
            "Lab teams measured total organic carbon across twelve estuarine stations during "
            "early autumn tides [@S2]. "
            "Data scripts checked missing depth values across twelve estuarine stations during "
            "early autumn tides [@S2]. "
            "Local reports tracked seasonal algae blooms across twelve estuarine stations during "
            "early autumn tides [@S2]. "
            "Harbour charts mapped shallow channel depths across twelve estuarine stations during "
            "early autumn tides [@S2]."
        ),
    ),
    (
        "policy_flat_cadence",
        (
            "City councils raised evening parking fees across three central shopping districts "
            "last winter [@S1]. "
            "Local retailers logged lower weekday footfall across three central shopping districts "
            "last winter [@S1]. "
            "Bus operators added faster shuttle routes across three central shopping districts "
            "last winter [@S2]. "
            "Office workers shifted toward commuter rail across three central shopping districts "
            "last winter [@S2]. "
            "Parking staff counted fewer overnight vans across three central shopping districts "
            "last winter [@S2]. "
            "Council auditors reviewed monthly ticket income across three central shopping "
            "districts last winter [@S2]."
        ),
    ),
)


def test_sentence_clarity_clause_metrics_semantics_and_linear_time() -> None:
    sample = (
        "Although teams met at 14:30 with a 3:1 ratio (which, although nested (because of logs), "
        "included X, Y; Z), that plan held since May, whereas costs fell; output rose."
    )
    true_subs, semicolons, commas, clarity_depth = sentence_clarity_clause_metrics(sample)
    assert true_subs == 1
    assert semicolons == 1
    assert commas == 2
    assert clarity_depth == 3.0

    unmatched = "See section (a and b, while c, although d, because e."
    u_subs, u_semis, u_commas, _u_depth = sentence_clarity_clause_metrics(unmatched)
    assert u_subs == 3
    assert u_semis == 0
    assert u_commas == 3

    nested_bomb = "(" * 40_000 + "because although whereas" + ")" * 40_000
    unmatched_bomb = "(" * 40_000 + "because although whereas"
    start_cpu = time.process_time()
    assert sentence_clarity_clause_metrics(nested_bomb) == (0, 0, 0, 0.0)
    assert sentence_clarity_clause_metrics(unmatched_bomb)[0] == 2
    assert time.process_time() - start_cpu < 2.0


def test_tightened_caps_profile_scaling_and_wall_priority() -> None:
    std = standard_profile()
    sent_40 = " ".join(["route"] * 40) + " [@S1]."
    sent_41 = " ".join(["route"] * 41) + " [@S1]."
    assert audit_stylometry(_manuscript_from_body(sent_40), std) == []
    hits_41 = [
        f
        for f in audit_stylometry(_manuscript_from_body(sent_41), std)
        if f.code == "stylometry-long-wall-paragraph"
    ]
    assert len(hits_41) == 1
    assert "40 words" in hits_41[0].message

    law = _law_student_profile()
    sent_42 = " ".join(["statute"] * 42) + " [@S1]."
    sent_45 = " ".join(["statute"] * 45) + " [@S1]."
    assert [
        f
        for f in audit_stylometry(_manuscript_from_body(sent_42), law)
        if f.code == "stylometry-long-wall-paragraph"
    ] == []
    hits_45 = [
        f
        for f in audit_stylometry(_manuscript_from_body(sent_45), law)
        if f.code == "stylometry-long-wall-paragraph"
    ]
    assert len(hits_45) == 1
    assert "43 words" in hits_45[0].message

    para_225 = " ".join(["Short route check runs clean [@S1]."] * 45)
    para_226 = para_225 + " Extra."
    assert [
        f
        for f in audit_stylometry(_manuscript_from_body(para_225), std)
        if f.code == "stylometry-long-wall-paragraph"
    ] == []
    hits_226 = [
        f
        for f in audit_stylometry(_manuscript_from_body(para_226), std)
        if f.code == "stylometry-long-wall-paragraph"
    ]
    assert len(hits_226) == 1
    assert "225 words" in hits_226[0].message

    wall_para = " ".join(
        f"Depot {i} logged daily rail passengers, freight tons, and winter delays across county lines [@S1]."
        for i in range(1, 19)
    )
    mixed_body = f"{sent_41}\n\nBrief transition [@S1].\n\n{wall_para}"
    sec = parse_section_markdown("sec-mixed", "Mixed", mixed_body)
    wall_findings = audit_long_wall_paragraph(sec, {}, std)
    assert len(wall_findings) == 1
    assert "paragraph reaches" in wall_findings[0].message


def test_nominalization_floor_lowered_to_7_5_percent() -> None:
    esl = esl_plain_profile()
    body = (
        "Municipal rationalization reshaped local bus schedules across ten towns last spring [@S1]. "
        "Staff reviewed route centralization before summer fares took hold in May [@S1]. "
        "Council modernization changed depot ticketing across rural stops quickly [@S2]. "
        "Teams tracked depot optimization across five winter weeks without major fault [@S2]. "
        "Drivers logged steady evening ridership across all four county lines [@S2]."
    )
    findings = audit_stylometry(_manuscript_from_body(body), esl)
    nom_hits = [f for f in findings if f.code == "stylometry-nominalization-cluster"]
    assert len(nom_hits) == 1
    assert "ceiling 7.5%" in nom_hits[0].message


def test_clause_overload_boundaries() -> None:
    sub_27 = (
        "Municipal planners revised ferry routes although tides rose, because crews cut shifts "
        "whereas pilots restricted night crossings across outer channels during cold winter storm "
        "weeks in January [@S1]."
    )
    sub_28 = (
        "Regional municipal planners revised ferry routes although tides rose, because crews cut "
        "shifts whereas pilots restricted night crossings across outer channels during cold winter "
        "storm weeks in January [@S1]."
    )
    assert len(tokenize_words(clean_prose_for_metrics(sub_27))) == 27
    assert len(tokenize_words(clean_prose_for_metrics(sub_28))) == 28
    assert audit_clause_overload(parse_section_markdown("s1", "Analysis", sub_27), {}) == []
    assert len(audit_clause_overload(parse_section_markdown("s1", "Analysis", sub_28), {})) == 1

    comma_33 = (
        "Archival editors revised parish ledgers, reordered witness notes, trimmed dialect terms, "
        "and smoothed local disputes, although clerks kept original margins, whereas printers "
        "omitted dissenting county petitions from every published volume across the region [@S1]."
    )
    comma_34 = (
        "Senior archival editors revised parish ledgers, reordered witness notes, trimmed dialect "
        "terms, and smoothed local disputes, although clerks kept original margins, whereas "
        "printers omitted dissenting county petitions from every published volume across the "
        "region [@S1]."
    )
    assert len(tokenize_words(clean_prose_for_metrics(comma_33))) == 33
    assert len(tokenize_words(clean_prose_for_metrics(comma_34))) == 34
    assert audit_clause_overload(parse_section_markdown("s2", "Analysis", comma_33), {}) == []
    assert len(audit_clause_overload(parse_section_markdown("s2", "Analysis", comma_34), {})) == 1


def test_clause_overload_and_dense_drift_caps_exemptions_and_voice_immunity() -> None:
    std = standard_profile()
    law = _law_student_profile()

    overload_1 = (
        "Municipal planners revised ferry timetables although storm tides rose, because crews "
        "shortened shifts whereas harbour pilots restricted night crossings across outer channels "
        "during winter weeks [@S1]."
    )
    overload_2 = (
        "Regional treasurers froze capital grants although bridge decks cracked; because bond "
        "yields climbed sharply, contractors paused concrete pours whereas inspectors requested "
        "extra load tests while commuters detoured across narrow county lanes [@S1]."
    )
    sec_multi = parse_section_markdown("sec-multi", "Analysis", f"{overload_1} {overload_2}")
    overload_hits = audit_clause_overload(sec_multi, {})
    assert len(overload_hits) == 1
    assert overload_hits[0].code == "stylometry-clause-overload"
    assert overload_hits[0].sentence_id == sec_multi.paragraphs[0][1].sentence_id

    dense_para = DENSE_CALIBRATION_PASSAGES[2][2]
    for exempt_heading in (
        "Introduction",
        "Conclusion",
        "Methodology",
        "Week 3 Placement Log",
        "Reflective Diary",
    ):
        sec_exempt = parse_section_markdown("sec-ex", exempt_heading, dense_para)
        assert audit_dense_prose_drift(sec_exempt, {}, std) == []

    sec_dense_two = parse_section_markdown("sec-two", "Analysis", f"{dense_para}\n\n{dense_para}")
    drift_hits = audit_dense_prose_drift(sec_dense_two, {}, std)
    assert len(drift_hits) == 1
    assert drift_hits[0].code == "stylometry-dense-prose-drift"

    law_safe_para = (
        "Although statutory boards review carrier safety filings annually, the tribunal weighs "
        "commercial reliance alongside public risk across regional rail contracts [@S1]. "
        "Because delegated powers depend on explicit legislative wording, claimants question "
        "unexplained fee shifts whenever authorities alter published schedules [@S1]. "
        "Whereas industry groups prioritise predictable renewal dates, passenger advocates focus "
        "on service reliability across winter timetables [@S2]. "
        "Unless parliament clarifies enforcement remedies, lower panels balance procedural speed "
        "against full consultation records in contested appeals [@S2]."
    )
    sec_law = parse_section_markdown("sec-law", "Analysis", law_safe_para)
    assert audit_dense_prose_drift(sec_law, {}, law) == []

    for origin in ("student_complete", "student_repaired", "quote"):
        units = tuple(
            SentenceUnit(
                sentence_id=f"sec-stu.p1.s{idx}",
                text=u.text,
                origin=origin,  # type: ignore[arg-type]
            )
            for idx, u in enumerate(sec_dense_two.paragraphs[0], start=1)
        )
        ms_stu = ManuscriptIR(
            sequence_id="CLRT1003-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Student Protected",
            sections=(
                SectionIR(
                    section_id="sec-stu",
                    heading="Analysis",
                    heading_locked_by_outline=False,
                    paragraphs=(units,),
                ),
            ),
        )
        clarity_hits = [f for f in audit_stylometry(ms_stu, std) if f.code in CLARITY_CODES]
        assert clarity_hits == [], (origin, clarity_hits)


def test_polish_priority_non_crowding() -> None:
    findings = [
        GateFinding(
            "stylometry-clause-overload", "advisory", "stylometry", "s1", "u1", "a", "", "r"
        ),
        GateFinding(
            "stylometry-dense-prose-drift", "advisory", "stylometry", "s1", "u2", "b", "", "r"
        ),
        GateFinding(
            "stylometry-passive-cluster", "advisory", "stylometry", "s1", "u3", "c", "", "r"
        ),
        GateFinding(
            "stylometry-long-wall-paragraph", "advisory", "stylometry", "s1", "u4", "d", "", "r"
        ),
        GateFinding("stylometry-rlhf-crutches", "advisory", "stylometry", "s1", "u5", "e", "", "r"),
        GateFinding(
            "stylometry-nominalization-cluster", "advisory", "stylometry", "s1", "u6", "f", "", "r"
        ),
        GateFinding(
            "voice-register-inflation", "advisory", "preservation", "s1", "u7", "g", "", "r"
        ),
    ]
    top_five = [f.code for f in top_polish_highlights(findings, limit=5)]
    assert top_five == [
        "voice-register-inflation",
        "stylometry-rlhf-crutches",
        "stylometry-nominalization-cluster",
        "stylometry-long-wall-paragraph",
        "stylometry-passive-cluster",
    ]
    assert "stylometry-dense-prose-drift" not in top_five
    assert "stylometry-clause-overload" not in top_five


def test_offline_gate_calibration_suite() -> None:
    std = standard_profile()

    okavango_text = (FIXTURES / "okavango-strong-v1.md").read_text(encoding="utf-8")
    okavango_ms = _manuscript_from_markdown_sections(okavango_text)
    okavango_findings = audit_stylometry(okavango_ms, std)
    assert okavango_findings == []

    clean_false_positives: list[tuple[str, list[str]]] = []
    for label, heading, body in CLEAN_CALIBRATION_PASSAGES:
        hits = [
            f.code
            for f in audit_stylometry(_manuscript_from_body(body, heading=heading), std)
            if f.code in CLARITY_CODES
        ]
        if hits:
            clean_false_positives.append((label, hits))
    assert len(CLEAN_CALIBRATION_PASSAGES) + 1 >= 12
    assert clean_false_positives == []

    dense_detected = 0
    missed_dense: list[str] = []
    for label, heading, body in DENSE_CALIBRATION_PASSAGES:
        hits = [
            f.code
            for f in audit_stylometry(_manuscript_from_body(body, heading=heading), std)
            if f.code in CLARITY_CODES
        ]
        if hits:
            dense_detected += 1
        else:
            missed_dense.append(label)
    assert len(DENSE_CALIBRATION_PASSAGES) >= 10
    tpr = dense_detected / len(DENSE_CALIBRATION_PASSAGES)
    assert tpr >= 0.9, (tpr, missed_dense)

    assert len(MONOTONOUS_CADENCE_PASSAGES) >= 2
    for label, body in MONOTONOUS_CADENCE_PASSAGES:
        codes = {f.code for f in audit_stylometry(_manuscript_from_body(body), std)}
        assert "stylometry-uniform-cadence" in codes, (label, codes)


def test_commit_section_and_compile_preview_surface_polish_highlights(workspace: Path) -> None:
    seq_id = "CLRT2025-1"
    essay_folder = work_dir(seq_id)
    essay_folder.mkdir(parents=True, exist_ok=True)
    src1 = b"Regional ferry delays doubled during winter storm tides across outer channels."
    (essay_folder / "smith2024.txt").write_bytes(src1)

    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="report",
            question="Analyse winter ferry reliability.",
            word_band=WordBand(min_words=10, max_words=500, target_words=120),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Analysis",),
            rubric_criteria=(RubricRow("Clarity", 100.0, "Clear prose backed by sources."),),
            gather_floor=1,
        ),
        actor="student",
    )
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Winter ferry reliability",
                    authors=("Smith, Jane",),
                    year="2024",
                    locator="smith2024.txt",
                    printed_pages=("4",),
                    file_sha256=hashlib.sha256(src1).hexdigest(),
                ),
            )
        ),
        actor="assistant",
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Storm tides disrupted winter ferries.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-analysis",
                    claim_text="Winter tides caused ferry delays.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="4"),),
                ),
            ),
        ),
        actor="assistant",
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    body_with_overload = (
        "Regional transport planners revised ferry schedules although storm tides rose, because "
        "port crews shortened evening shifts whereas harbour pilots restricted night crossings "
        "across outer coastal channels during winter storms [@S1, p. 4]."
    )
    res_commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-analysis",
            "heading": "Analysis",
            "title": "Ferry Reliability",
            "body_markdown": body_with_overload,
        },
    )
    assert res_commit.is_error is False, res_commit
    commit_payload = res_commit.structured_content
    commit_highlights = commit_payload["data"]["polish_highlights"]
    assert any(h["code"] == "stylometry-clause-overload" for h in commit_highlights)
    top_tip = commit_highlights[0]["remediation"].rstrip(".")
    assert f"(top: {top_tip})." in commit_payload["summary"]

    res_preview = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "preview",
            "essay_id": seq_id,
        },
    )
    assert res_preview.is_error is False, res_preview
    preview_data = res_preview.structured_content["data"]
    assert "polish_highlights" in preview_data
    assert preview_data["polish_highlights"] == commit_highlights
