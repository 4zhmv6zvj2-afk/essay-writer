"""Tests for Wave 1 grounding index, canonical citation/quote helpers, and sequence evaluation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.domain import grounding_index as grounding_index_mod
from essay_writer.domain import manuscript_codec as codec_mod
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    VisualBlock,
    WordBand,
)
from essay_writer.domain.manuscript_codec import (
    collect_manuscript_cited_source_ids,
    collect_visual_anchors,
    find_quote_spans,
    parse_section_markdown,
)
from essay_writer.domain.source_relevance import (
    SourceGroundingIndex,
    audit_claim_graph_evidence,
)
from essay_writer.engine import sequence_eval as eval_mod
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    verify_ready_for_compile,
)
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import (
    Phase,
    commit_section,
    compute_phase,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.sequence_eval import SequenceEvaluation, evaluate_sequence
from essay_writer.mcp.common import summarize_manuscript_visuals
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir
from essay_writer.workspace.voice_profile import save_voice_profile


def _seed_sequence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "WAV1001",
    number: int = 1,
    review_pass: bool = True,
    approve_draft: bool = False,
) -> tuple[str, Path, SequenceStore]:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "14",
                    "Urban Congestion Pricing Evidence",
                    "Peak cordon tolls improved central bus speeds by 14 percent across London corridors.",
                ]
            ]
        )
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing improve bus speeds?",
        word_band=WordBand(min_words=10, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Transport Evidence",),
        rubric_criteria=(RubricRow("Evidence", 100.0, "Uses verified opened sources."),),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing Evidence",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    key_findings=("Peak cordon tolls improved central bus speeds by 14 percent.",),
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing improves central bus speeds.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Peak cordon tolls improved central bus speeds by 14 percent.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="14"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    commit_res = commit_section(
        store,
        "sec-1",
        "Transport Evidence",
        (
            "Peak cordon tolls improved central bus speeds by 14 percent across London corridors "
            "[@S1, p. 14]. Reliable bus operations support sustained commuter mode shift."
        ),
        title="Urban Congestion Pricing",
    )
    assert commit_res.gate_report.passed, commit_res.gate_report.blockers
    if review_pass:
        review_ctx = inspect_for_review(seq_id)
        verdict = build_review_verdict(
            review_ctx,
            passed=True,
            rubric_rows=(RubricRow("Evidence", 100.0, "Grounded in Smith (2023)."),),
            examiner_summary="Your Evidence (100%) is grounded in Smith (2023) without mismatches.",
        )
        record_review_verdict(seq_id, verdict)
        if approve_draft:
            store.approve_draft_for_compile(commit_res.manuscript.ir_sha256, actor="student")
    return seq_id, folder, store


# ---------------------------------------------------------------------------
# 1. Single-pass evaluation: at most 1 PDF load + 1 gate run per call
# ---------------------------------------------------------------------------


def test_single_pass_evaluation_across_all_six_former_double_gate_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1010", review_pass=True
    )

    counts = {"load": 0, "gates": 0}
    orig_load = eval_mod.load_verified_source_texts
    orig_gates = eval_mod.run_unified_gates

    def _counting_load(*args: Any, **kwargs: Any) -> Any:
        counts["load"] += 1
        return orig_load(*args, **kwargs)

    def _counting_gates(*args: Any, **kwargs: Any) -> Any:
        counts["gates"] += 1
        return orig_gates(*args, **kwargs)

    monkeypatch.setattr(eval_mod, "load_verified_source_texts", _counting_load)
    monkeypatch.setattr(eval_mod, "run_unified_gates", _counting_gates)

    def _reset() -> None:
        counts["load"] = 0
        counts["gates"] = 0

    # (a) resume_status
    _reset()
    snap = resume_status(store)
    assert snap.current_phase is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}

    # (b) tool_draft._action_gates
    _reset()
    res_gates = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": seq_id})
    assert res_gates.is_error is False
    assert counts == {"load": 1, "gates": 1}

    # (c) tool_compile._action_preview
    _reset()
    res_preview = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert res_preview.is_error is False
    assert counts == {"load": 1, "gates": 1}

    # (d) tool_compile._action_approve_draft (stage_preview=True)
    _reset()
    res_stage = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage.is_error is False
    assert res_stage.structured_content is not None
    tx_id = res_stage.structured_content["data"]["tx_id"]
    assert counts == {"load": 1, "gates": 1}

    # (e) confirmed approve_draft via essay_draft(action="confirm_action")
    _reset()
    res_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert res_confirm.is_error is False
    assert res_confirm.structured_content is not None
    assert res_confirm.structured_content["phase"] == "COMPILE"
    assert counts == {"load": 1, "gates": 1}

    # (f) tool_compile._action_approve_draft (direct, stage_preview=False)
    _reset()
    res_direct_approve = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": False},
    )
    assert res_direct_approve.is_error is False
    assert res_direct_approve.structured_content is not None
    assert res_direct_approve.structured_content["phase"] == "COMPILE"
    assert counts == {"load": 1, "gates": 1}

    # (g) commit_section
    _reset()
    commit_res = commit_section(
        store,
        "sec-1",
        "Transport Evidence",
        (
            "Peak cordon tolls improved central bus speeds by 14 percent across London corridors "
            "[@S1, p. 14]. Better schedule reliability helps daily riders."
        ),
        title="Urban Congestion Pricing",
    )
    assert commit_res.gate_report.passed is True
    assert commit_res.phase is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}


def test_compute_phase_reuses_evaluation_and_reads_live_store_flags_with_zero_cross_call_caching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seq_id, folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1011", review_pass=True
    )
    evaluation = evaluate_sequence(store)
    assert isinstance(evaluation, SequenceEvaluation)
    assert evaluation.manuscript is not None
    assert evaluation.gate_report is not None
    assert evaluation.gate_report.passed is True

    counts = {"load": 0, "gates": 0}
    orig_load = eval_mod.load_verified_source_texts
    orig_gates = eval_mod.run_unified_gates

    def _counting_load(*args: Any, **kwargs: Any) -> Any:
        counts["load"] += 1
        return orig_load(*args, **kwargs)

    def _counting_gates(*args: Any, **kwargs: Any) -> Any:
        counts["gates"] += 1
        return orig_gates(*args, **kwargs)

    monkeypatch.setattr(eval_mod, "load_verified_source_texts", _counting_load)
    monkeypatch.setattr(eval_mod, "run_unified_gates", _counting_gates)

    # Before student approval: derived phase is VERIFY_AND_REVISE with 0 extra loads/gates.
    assert evaluation.phase is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 0, "gates": 0}

    # After live approval in store: compute_phase observes live approval directly (1 load/gate pass),
    # and pure derive_phase on an updated snapshot needs 0 extra loads/gates.
    from dataclasses import replace as dc_replace

    from essay_writer.engine.sequence_eval import derive_phase

    store.approve_draft_for_compile(evaluation.manuscript.ir_sha256, actor="student")
    approved_snap = dc_replace(evaluation.snapshot, draft_approved_for_compile=True)
    assert (
        derive_phase(approved_snap, gate_report=evaluation.gate_report, require_gates=True)
        is Phase.COMPILE
    )
    assert counts == {"load": 0, "gates": 0}
    assert compute_phase(store) is Phase.COMPILE
    assert counts == {"load": 1, "gates": 1}

    # Separate fresh evaluate_sequence call must NOT be cached across calls: deleting PDF is seen immediately.
    (folder / "sources" / "smith-2023.pdf").unlink()
    fresh_eval = evaluate_sequence(store)
    assert fresh_eval.gate_report is not None
    assert fresh_eval.gate_report.passed is False
    assert counts == {"load": 2, "gates": 2}
    assert fresh_eval.phase is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 2, "gates": 2}

    # compute_phase with word_count_acknowledged=True runs a fresh pass and still sees missing PDF.
    assert compute_phase(store, word_count_acknowledged=True) is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 3, "gates": 3}

    # Preview on a sequence with no manuscript yet does 0 PDF loads / 0 gate runs.
    empty_id = "WAV1019-1"
    SequenceStore(empty_id).initialize()
    counts["load"] = 0
    counts["gates"] = 0
    res_empty_prev = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": empty_id}
    )
    assert res_empty_prev.is_error is False
    assert counts == {"load": 0, "gates": 0}


# ---------------------------------------------------------------------------
# 2. audit_claim_graph_evidence: margin line numbers & footnote superscripts
# ---------------------------------------------------------------------------


def test_audit_claim_graph_evidence_matches_margin_line_numbers_and_footnote_superscripts() -> None:
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing Policy",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/smith-2023.pdf",
                printed_pages=("14",),
            ),
        )
    )
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Does urban congestion pricing reduce commuter delays?",
        word_band=WordBand(min_words=100, max_words=2000, target_words=1000),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Analysis",),
        rubric_criteria=(),
        gather_floor=1,
    )
    source_text = (
        "12\tUrban congestion pricing cut peak delays dramatically.14\n"
        "13\tCommuters shifted quickly toward reliable bus corridors,23\n"
        "14\tand average travel speeds rose by 3.14 percent in zone one.\n"
    )
    graph_ok = ClaimGraph(
        thesis_or_purpose="Congestion pricing reduces commuter delays.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban congestion pricing cut peak delays.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="14",
                        quote_or_fact=(
                            'Direct quote: "Urban congestion pricing cut peak delays dramatically. '
                            'Commuters shifted quickly toward reliable bus corridors,"'
                        ),
                    ),
                ),
            ),
        ),
    )
    findings_ok = audit_claim_graph_evidence(
        graph_ok,
        evidence,
        contract,
        source_texts_by_id={"S1": source_text},
    )
    assert not any(f.code == "plan-evidence-ungrounded-quote" for f in findings_ok), findings_ok

    # Negative check: fabricated quote and tampered decimal (3.14 must NOT become "3.") still flag.
    graph_bad = ClaimGraph(
        thesis_or_purpose="Congestion pricing reduces commuter delays.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban congestion pricing cut peak delays.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="14",
                        quote_or_fact='Quote: "average travel speeds rose by 3. percent in zone one"',
                    ),
                ),
            ),
        ),
    )
    findings_bad = audit_claim_graph_evidence(
        graph_bad,
        evidence,
        contract,
        source_texts_by_id={"S1": source_text},
    )
    assert any(f.code == "plan-evidence-ungrounded-quote" for f in findings_bad)


# ---------------------------------------------------------------------------
# 3. Canonical quote spans & visual/manuscript citation walks
# ---------------------------------------------------------------------------


def test_canonical_quote_spans_visual_anchors_and_summarize_manuscript_visuals() -> None:
    sample = (
        'Short "hi" and “urban transit improved rapidly” plus "cordon tolls worked" and "unclosed'
    )
    assert [sample[s:e] for s, e in find_quote_spans(sample)] == [
        "hi",
        "urban transit improved rapidly",
        "cordon tolls worked",
    ]
    assert [sample[s:e] for s, e in find_quote_spans(sample, include_delimiters=True)] == [
        '"hi"',
        "“urban transit improved rapidly”",
        '"cordon tolls worked"',
    ]
    assert [sample[s:e] for s, e in find_quote_spans(sample, min_non_ws_chars=15, max_spans=1)] == [
        "urban transit improved rapidly"
    ]

    visual = VisualBlock(
        visual_id="fig-1",
        kind="figure",
        label="Figure 1",
        headers=("Zone", "Speed (%)"),
        rows=(("Inner", "14"), ("Outer", "6")),
        chart_type="column",
        x_label="Corridor zone [@S2]",
        y_label="Speed change (%) [@S3, p. 8]",
        caption="Comparison across corridors [@S1, p. 14].",
        source_note="Adapted from [@S1, p. 14].",
    )
    all_anchors = collect_visual_anchors(visual, include_axes=True)
    assert [a.source_id for a in all_anchors] == ["S1", "S2", "S3"]
    no_axis_anchors = collect_visual_anchors(visual, include_axes=False)
    assert [a.source_id for a in no_axis_anchors] == ["S1"]

    sec = SectionIR(
        section_id="sec-1",
        heading="Data [@S4]",
        heading_locked_by_outline=False,
        paragraphs=parse_section_markdown(
            "sec-1",
            "Data",
            "Bus speeds rose quickly [@S1, p. 14].",
        ).paragraphs,
        visuals=(visual,),
    )
    ms = ManuscriptIR(
        sequence_id="WAV1012-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Congestion Pricing",
        sections=(sec,),
    )
    assert collect_manuscript_cited_source_ids(ms) == ("S4", "S1", "S2", "S3")

    items, lines = summarize_manuscript_visuals(ms)
    assert len(items) == 1
    assert items[0]["cited_sources"] == ["S1", "S2", "S3"]
    assert any("@S2" in line and "@S3" in line for line in lines)


# ---------------------------------------------------------------------------
# 4. SourceGroundingIndex lazy caching of normalized text, numerics, and tokens
# ---------------------------------------------------------------------------


def test_source_grounding_index_caches_normalized_text_numerics_and_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"norm": 0, "num": 0, "tok": 0}
    orig_norm = grounding_index_mod.normalize_quote_text
    orig_num = grounding_index_mod.extract_key_numeric_facts
    orig_tok = grounding_index_mod.tokenize_academic_terms

    def _count_norm(text: str) -> str:
        calls["norm"] += 1
        return orig_norm(text)

    def _count_num(text: str) -> tuple[str, ...]:
        calls["num"] += 1
        return orig_num(text)

    def _count_tok(text: str) -> list[str]:
        calls["tok"] += 1
        return orig_tok(text)

    monkeypatch.setattr(grounding_index_mod, "normalize_quote_text", _count_norm)
    monkeypatch.setattr(grounding_index_mod, "extract_key_numeric_facts", _count_num)
    monkeypatch.setattr(grounding_index_mod, "tokenize_academic_terms", _count_tok)
    # Also ensure quote_appears_in_normalized uses domain helpers cleanly without re-normalizing source.
    assert hasattr(codec_mod, "find_quote_spans")

    index = SourceGroundingIndex(
        {
            "S1": "10\tCordon tolls lifted central bus speeds by 14 percent in urban corridors.12\n",
            "S2": "Rural rail investment added 22 percent more seats for outer commuters.\n",
        },
        edge_stripped_source_texts_by_id={
            "S1": "Cordon tolls lifted central bus speeds by 14 percent in urban corridors.",
        },
    )

    # First quote match populates primary cache; second call reuses it (only quote is normalized).
    assert index.contains_quote("S1", "central bus speeds by 14 percent") is True
    norm_after_first = calls["norm"]
    assert index.contains_quote("S1", "central bus speeds by 14 percent") is True
    assert calls["norm"] == norm_after_first + 1  # only the query quote, not S1 source text

    # Numeric facts and content tokens are computed once per source_id and cached.
    assert "14%" in index.numeric_facts("S1")
    assert calls["num"] == 1
    assert "14%" in index.numeric_facts("S1")
    assert calls["num"] == 1

    toks = index.content_tokens("S1")
    assert "corridor" in toks or "bus" in toks or "cordon" in toks
    assert calls["tok"] == 1
    assert index.content_tokens("S1") == toks
    assert calls["tok"] == 1

    # ground_sentence_anchors deduplicates (source_id, page), supplies peer_source_texts, and reuses caches.
    anchors = (
        CitationAnchor(source_id="S1", page=None, raw_marker="[@S1]"),
        CitationAnchor(source_id="S1", page=None, raw_marker="[@S1]"),
        CitationAnchor(source_id="S2", page=None, raw_marker="[@S2]"),
    )
    grounded = index.ground_sentence_anchors(
        "Cordon tolls lifted bus speeds by 14 percent while rail investment added 22 percent seats [@S1; @S2].",
        anchors,
        include_excerpt=False,
    )
    assert len(grounded) == 2
    assert [a.source_id for a, _ in grounded] == ["S1", "S2"]
    assert all(res.support_signal == "grounded" for _, res in grounded)
    # S1 numeric/token extraction was NOT recomputed (only sentence + S2 once each).
    assert calls["num"] <= 4


# ---------------------------------------------------------------------------
# 5. All refusal & success paths of verify_ready_for_compile
# ---------------------------------------------------------------------------


def test_verify_ready_for_compile_all_refusal_and_success_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # 5a. missing-manuscript
    empty_store = SequenceStore("WAV1020-1")
    empty_store.initialize()
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_missing:
            verify_ready_for_compile(empty_store, require_student_approval=require_approval)
        assert exc_missing.value.code == "missing-manuscript"

    # 5b. Reviewed but NOT yet student-approved:
    #     require_student_approval=False succeeds; require_student_approval=True -> student-approval-required.
    seq_id, folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1021", review_pass=True, approve_draft=False
    )
    ms = store.load_latest_manuscript()
    assert ms is not None
    contract = store.load_contract()
    evidence = store.load_evidence()
    assert contract is not None and evidence is not None

    ready_for_approval = verify_ready_for_compile(store, require_student_approval=False)
    assert ready_for_approval.manuscript.ir_sha256 == ms.ir_sha256
    assert ready_for_approval.gate_report.passed is True

    with pytest.raises(CompileError) as exc_student:
        verify_ready_for_compile(store, require_student_approval=True)
    assert exc_student.value.code == "student-approval-required"

    # 5c. expected_ir_sha256 / expected_contract_sha256 / expected_evidence_sha256 mismatches
    with pytest.raises(CompileError) as exc_ir:
        verify_ready_for_compile(
            store, require_student_approval=False, expected_ir_sha256="deadbeef"
        )
    assert exc_ir.value.code == "unreviewed-manuscript"

    with pytest.raises(CompileError) as exc_ir_blank:
        verify_ready_for_compile(store, require_student_approval=False, expected_ir_sha256="   ")
    assert exc_ir_blank.value.code == "unreviewed-manuscript"

    with pytest.raises(CompileError) as exc_csha:
        verify_ready_for_compile(
            store, require_student_approval=False, expected_contract_sha256="0" * 64
        )
    assert exc_csha.value.code == "unreviewed-manuscript"

    with pytest.raises(CompileError) as exc_esha:
        verify_ready_for_compile(
            store, require_student_approval=False, expected_evidence_sha256="0" * 64
        )
    assert exc_esha.value.code == "unreviewed-manuscript"

    # 5d. gate-blockers when verified PDF is deleted on disk
    pdf_path = folder / "sources" / "smith-2023.pdf"
    pdf_bytes = pdf_path.read_bytes()
    pdf_path.unlink()
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_gate:
            verify_ready_for_compile(store, require_student_approval=require_approval)
        assert exc_gate.value.code == "gate-blockers"
    pdf_path.write_bytes(pdf_bytes)

    # 5e. plan-approval-required when contract reopen is set
    store.set_meta("contract_reopen_required", "1")
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_plan:
            verify_ready_for_compile(store, require_student_approval=require_approval)
        assert exc_plan.value.code == "plan-approval-required"
    store.set_meta("contract_reopen_required", "0")

    # 5f. drafting reopen -> unreviewed-manuscript
    store.set_meta("drafting_reopen_required", "1")
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_reopen:
            verify_ready_for_compile(store, require_student_approval=require_approval)
        assert exc_reopen.value.code == "unreviewed-manuscript"
    store.set_meta("drafting_reopen_required", "0")

    # 5g. Approved draft succeeds with require_student_approval=True, then after compile/archive -> version-archived-readonly
    store.approve_draft_for_compile(ms.ir_sha256, actor="student")
    ready_for_compile = verify_ready_for_compile(store, require_student_approval=True)
    assert ready_for_compile.manuscript.ir_sha256 == ms.ir_sha256
    assert ready_for_compile.verdict.passed is True

    compiled = compile_deliverables(seq_id, store=store)
    assert compiled.docx_path.is_file()
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_arch:
            verify_ready_for_compile(store, require_student_approval=require_approval)
        assert exc_arch.value.code == "version-archived-readonly"

    # 5h. Unreviewed manuscript (no passing verdict) -> unreviewed-manuscript
    _seq2, _folder2, store2 = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1022", review_pass=False, approve_draft=False
    )
    for require_approval in (False, True):
        with pytest.raises(CompileError) as exc_unrev:
            verify_ready_for_compile(store2, require_student_approval=require_approval)
        assert exc_unrev.value.code == "unreviewed-manuscript"


# ---------------------------------------------------------------------------
# 6. compute_phase staleness guards & evaluate_sequence profile fallback parity
# ---------------------------------------------------------------------------


def test_compute_phase_rejects_mismatched_wc_ack_when_called_with_default_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "WAV1030-1"
    folder = sequence_dir("WAV1030", 1)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "14",
                    "Urban Congestion Pricing Evidence",
                    "Peak cordon tolls improved central bus speeds by 14 percent across London corridors.",
                ]
            ]
        )
    )
    store = SequenceStore(seq_id)
    # Require >= 200 words so a short draft only passes when word_count_acknowledged=True.
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing improve bus speeds?",
        word_band=WordBand(min_words=200, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Transport Evidence",),
        rubric_criteria=(RubricRow("Evidence", 100.0, "Uses verified opened sources."),),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing Evidence",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    key_findings=("Peak cordon tolls improved central bus speeds by 14 percent.",),
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing improves central bus speeds.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Peak cordon tolls improved central bus speeds by 14 percent.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="14"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    commit_res = commit_section(
        store,
        "sec-1",
        "Transport Evidence",
        (
            "Peak cordon tolls improved central bus speeds by 14 percent across London corridors "
            "[@S1, p. 14]. Reliable bus operations support sustained commuter mode shift."
        ),
        title="Urban Congestion Pricing",
        word_count_acknowledged=True,
    )
    assert commit_res.gate_report.passed is True
    # Record passing verdict and student approval, while live DB word_count_acknowledged remains False.
    review_ctx = inspect_for_review(seq_id, word_count_acknowledged=True)
    verdict = build_review_verdict(
        review_ctx,
        passed=True,
        rubric_rows=(RubricRow("Evidence", 100.0, "Grounded in Smith (2023)."),),
        examiner_summary="Your Evidence (100%) is grounded in Smith (2023) without mismatches.",
    )
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(commit_res.manuscript.ir_sha256, actor="student")
    assert store.is_word_count_acknowledged(commit_res.manuscript.ir_sha256) is False

    eval_wc_true = evaluate_sequence(store, word_count_acknowledged=True)
    assert eval_wc_true.gate_report is not None and eval_wc_true.gate_report.passed is True
    assert eval_wc_true.phase is Phase.COMPILE
    # Default word_count_acknowledged=None reads live store (False) -> VERIFY_AND_REVISE!
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    # Explicit word_count_acknowledged=True -> COMPILE.
    assert compute_phase(store, word_count_acknowledged=True) is Phase.COMPILE


def test_compute_phase_detects_live_manuscript_and_disk_pdf_staleness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seq_id, folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1031", review_pass=True, approve_draft=True
    )
    assert compute_phase(store) is Phase.COMPILE

    counts = {"load": 0, "gates": 0}
    orig_load = eval_mod.load_verified_source_texts
    orig_gates = eval_mod.run_unified_gates

    def _counting_load(*args: Any, **kwargs: Any) -> Any:
        counts["load"] += 1
        return orig_load(*args, **kwargs)

    def _counting_gates(*args: Any, **kwargs: Any) -> Any:
        counts["gates"] += 1
        return orig_gates(*args, **kwargs)

    monkeypatch.setattr(eval_mod, "load_verified_source_texts", _counting_load)
    monkeypatch.setattr(eval_mod, "run_unified_gates", _counting_gates)

    # Case 1: Modified verified PDF on disk is immediately detected in a single pass.
    pdf_path = folder / "sources" / "smith-2023.pdf"
    orig_pdf_bytes = pdf_path.read_bytes()
    pdf_path.write_bytes(orig_pdf_bytes + b"\n% tampered\n")
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}

    # Case 2: Deleted verified PDF on disk is immediately detected.
    pdf_path.unlink()
    counts["load"] = 0
    counts["gates"] = 0
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}

    # Case 2b: Replacing verified PDF with a symlink to identical bytes is immediately detected.
    external_pdf = tmp_path / "external-smith.pdf"
    external_pdf.write_bytes(orig_pdf_bytes)
    pdf_path.symlink_to(external_pdf)
    counts["load"] = 0
    counts["gates"] = 0
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}
    pdf_path.unlink()

    # Restore PDF and confirm live COMPILE phase.
    pdf_path.write_bytes(orig_pdf_bytes)
    assert compute_phase(store) is Phase.COMPILE

    # Case 3: Live manuscript mutation in store (broken citation) is immediately detected.
    commit_section(
        store,
        "sec-1",
        "Transport Evidence",
        (
            "Peak cordon tolls improved central bus speeds by 14 percent across London corridors "
            "[@S99, p. 14]. Reliable bus operations support sustained commuter mode shift."
        ),
        title="Urban Congestion Pricing",
    )
    counts["load"] = 0
    counts["gates"] = 0
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}


def test_derive_phase_and_draft_status_in_process_invariants(tmp_path: Path) -> None:
    """Pure in-process tests for derive_phase (including DB-only mode) and derive_draft_status."""
    from dataclasses import replace as dc_replace

    from essay_writer.domain.ir import ReviewVerdict, SectionIR, SentenceUnit
    from essay_writer.engine.gates import GateReport
    from essay_writer.engine.sequence_eval import (
        SequenceSnapshot,
        derive_draft_status,
        derive_phase,
    )

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Does congestion pricing improve transit?",
        word_band=WordBand(min_words=100, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Transport",),
        rubric_criteria=(RubricRow("Evidence", 100.0, "Uses verified opened sources."),),
        gather_floor=1,
    )
    evidence = EvidenceCatalog(records=())
    claim_graph = ClaimGraph(
        thesis_or_purpose="Cordon tolls help.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Cordon tolls help.",
                rhetorical_move="argument",
                evidence_refs=(),
            ),
        ),
    )
    empty_sec_ms = ManuscriptIR(
        sequence_id="INP1001-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Transit",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Transport",
                heading_locked_by_outline=True,
                paragraphs=(),
            ),
        ),
    )
    prose_ms = ManuscriptIR(
        sequence_id="INP1001-1",
        revision=2,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Transit",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Transport",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            text="Bus speeds rose steadily.",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        ),
    )
    passing_verdict = ReviewVerdict(
        ir_sha256=prose_ms.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        reviewer_seat="reviewer",
    )
    failed_verdict = dc_replace(passing_verdict, passed=False)
    stale_verdict = dc_replace(passing_verdict, ir_sha256="0" * 64)

    base = SequenceSnapshot(
        essay_id="INP1001-1",
        db_path=tmp_path / "sequence.db",
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=None,
        manuscript=prose_ms,
        word_count_acknowledged=False,
        plan_approved=True,
    )

    # Empty whitespace-only section counts as undrafted even in DB-only mode.
    empty_snap = dc_replace(
        base,
        manuscript=empty_sec_ms,
        passing_verdict=passing_verdict,
        draft_approved_for_compile=True,
    )
    assert derive_phase(empty_snap) is Phase.MICRO_SHEET_AND_DRAFTING
    assert derive_draft_status(empty_snap) == "no_draft"

    # DB-only mode (gate_report=None) must NOT return COMPILE or COMPLETE without a valid reviewer seal.
    approved_unreviewed = dc_replace(base, draft_approved_for_compile=True, compiled=True)
    assert derive_phase(approved_unreviewed) is Phase.VERIFY_AND_REVISE
    assert derive_draft_status(approved_unreviewed) == "draft_awaiting_review"

    assert (
        derive_phase(dc_replace(approved_unreviewed, passing_verdict=failed_verdict))
        is Phase.VERIFY_AND_REVISE
    )
    assert (
        derive_phase(dc_replace(approved_unreviewed, passing_verdict=stale_verdict))
        is Phase.VERIFY_AND_REVISE
    )

    # With a valid passing reviewer verdict + approval: DB-only derives COMPILE / COMPLETE cleanly.
    ready_snap = dc_replace(
        base,
        passing_verdict=passing_verdict,
        draft_approved_for_compile=True,
    )
    assert derive_phase(ready_snap) is Phase.COMPILE
    assert derive_phase(ready_snap, require_gates=True) is Phase.VERIFY_AND_REVISE
    assert derive_draft_status(ready_snap) == "approved_for_compile"

    compiled_snap = dc_replace(ready_snap, compiled=True)
    assert derive_phase(compiled_snap) is Phase.COMPLETE
    assert derive_draft_status(compiled_snap) == "compiled"

    # Failing gate report blocks COMPILE and resets draft_status even when DB flags are set.
    failing_gate = GateReport(
        ir_sha256=prose_ms.ir_sha256,
        passed=False,
        blockers=(),
        advisories=(),
        polish_highlights=(),
        word_count=4,
        cited_ids=(),
    )
    assert derive_phase(compiled_snap, gate_report=failing_gate) is Phase.VERIFY_AND_REVISE
    assert derive_draft_status(compiled_snap, gate_report=failing_gate) == "draft_awaiting_review"

    # Archived version is always COMPLETE / compiled.
    archived_snap = dc_replace(base, version_archived=True)
    assert derive_phase(archived_snap, gate_report=failing_gate) is Phase.COMPLETE
    assert derive_draft_status(archived_snap, gate_report=failing_gate) == "compiled"


def test_evaluate_sequence_resolves_global_voice_profile_uniformly_without_double_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1032", review_pass=True, approve_draft=False
    )
    # Seed a global voice profile while the sequence itself has NO sequence-local profile row.
    save_voice_profile(mode="preset", preset="esl_plain")
    assert store.load_profile() is None

    ev = evaluate_sequence(store)
    assert ev.profile is not None
    assert ev.profile.mode == "esl_plain"

    counts = {"load": 0, "gates": 0}
    orig_load = eval_mod.load_verified_source_texts
    orig_gates = eval_mod.run_unified_gates

    def _counting_load(*args: Any, **kwargs: Any) -> Any:
        counts["load"] += 1
        return orig_load(*args, **kwargs)

    def _counting_gates(*args: Any, **kwargs: Any) -> Any:
        counts["gates"] += 1
        return orig_gates(*args, **kwargs)

    monkeypatch.setattr(eval_mod, "load_verified_source_texts", _counting_load)
    monkeypatch.setattr(eval_mod, "run_unified_gates", _counting_gates)

    def _reset() -> None:
        counts["load"] = 0
        counts["gates"] = 0

    _reset()
    snap = resume_status(store)
    assert snap.current_phase is Phase.VERIFY_AND_REVISE
    assert counts == {"load": 1, "gates": 1}

    _reset()
    res_gates = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": seq_id})
    assert res_gates.is_error is False
    assert counts == {"load": 1, "gates": 1}

    _reset()
    res_prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert res_prev.is_error is False
    assert counts == {"load": 1, "gates": 1}

    _reset()
    res_stage = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage.is_error is False
    assert res_stage.structured_content is not None
    tx_id = res_stage.structured_content["data"]["tx_id"]
    assert counts == {"load": 1, "gates": 1}

    _reset()
    res_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert res_confirm.is_error is False
    assert res_confirm.structured_content is not None
    assert res_confirm.structured_content["phase"] == "COMPILE"
    assert counts == {"load": 1, "gates": 1}

    _reset()
    res_direct = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": False},
    )
    assert res_direct.is_error is False
    assert counts == {"load": 1, "gates": 1}

    _reset()
    commit_res = commit_section(
        store,
        "sec-1",
        "Transport Evidence",
        (
            "Peak cordon tolls improved central bus speeds by 14 percent across London corridors "
            "[@S1, p. 14]. Better schedule reliability helps daily riders."
        ),
        title="Urban Congestion Pricing",
    )
    assert commit_res.gate_report.passed is True
    assert counts == {"load": 1, "gates": 1}


def test_sequence_snapshot_profile_loaded_guard_and_archived_fast_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, store = _seed_sequence(
        tmp_path, monkeypatch, module="WAV1099", number=1, review_pass=True, approve_draft=True
    )
    snap_no_profile = eval_mod.load_sequence_snapshot(store, include_profile=False)
    assert snap_no_profile.profile_loaded is False
    assert snap_no_profile.manuscript is not None

    with pytest.raises(ValueError, match="include_profile=True"):
        eval_mod.evaluate_snapshot(snap_no_profile)

    # Full snapshot still evaluates cleanly.
    snap_full = eval_mod.load_sequence_snapshot(store, include_profile=True)
    assert snap_full.profile_loaded is True
    ev = eval_mod.evaluate_snapshot(snap_full)
    assert ev.gate_report is not None

    # Archived sequence with include_profile=False & include_resume_extras=False
    # skips unnecessary verdict/draft-approval queries while deriving Phase.COMPLETE.
    ms = store.load_latest_manuscript()
    assert ms is not None
    store.mark_version_archived(ms.ir_sha256, actor="system")

    ro_store = SequenceStore.open_readonly(seq_id)
    calls: dict[str, int] = {
        "latest_verdict": 0,
        "passing_verdict": 0,
        "draft_approved": 0,
    }
    orig_latest = SequenceStore.load_latest_review_verdict
    orig_passing = SequenceStore.load_passing_verdict_for
    orig_approved = SequenceStore.is_draft_approved_for_compile

    def _count_latest(self: SequenceStore) -> Any:
        calls["latest_verdict"] += 1
        return orig_latest(self)

    def _count_passing(self: SequenceStore, ir_sha256: str) -> Any:
        calls["passing_verdict"] += 1
        return orig_passing(self, ir_sha256)

    def _count_approved(self: SequenceStore, ir_sha256: str) -> bool:
        calls["draft_approved"] += 1
        return orig_approved(self, ir_sha256)

    monkeypatch.setattr(SequenceStore, "load_latest_review_verdict", _count_latest)
    monkeypatch.setattr(SequenceStore, "load_passing_verdict_for", _count_passing)
    monkeypatch.setattr(SequenceStore, "is_draft_approved_for_compile", _count_approved)

    with ro_store.readonly_snapshot():
        archived_snap = eval_mod.load_sequence_snapshot(
            ro_store, include_profile=False, include_resume_extras=False
        )
    assert archived_snap.version_archived is True
    assert eval_mod.derive_phase(archived_snap) is Phase.COMPLETE
    assert calls == {"latest_verdict": 0, "passing_verdict": 0, "draft_approved": 0}
