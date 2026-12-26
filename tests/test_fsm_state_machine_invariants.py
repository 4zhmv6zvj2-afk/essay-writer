"""Deterministic 5-phase workflow state-machine invariant suite.

Exercises real SequenceStore, FSM, reviewer, compiler, roll-forward, and
SHA-256 backup/restore engines with zero mocks, zero network calls, and fixed
PRNG seeds so any failure replays deterministically.
"""

from __future__ import annotations

import hashlib
import random
from pathlib import Path

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.diagnostics.pack_backup import (
    backups_dir,
    create_sequence_backup,
    restore_sequence_backup,
    verify_sequence_backup,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ReviewVerdict,
    RubricRow,
    StudentSeedNote,
    WordBand,
)
from essay_writer.domain.stylometry import compute_stylometric_profile
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    verify_ready_for_compile,
)
from essay_writer.engine.fsm import (
    Phase,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    skip_micro_writing_sheet,
)
from essay_writer.engine.reviewer import (
    RubricNumericScoreError,
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import (
    RollForwardStageError,
    parse_roll_forward_stage,
    roll_forward_sequence,
)
from essay_writer.engine.sequence_eval import SequenceEvaluation, evaluate_sequence
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import sequence_dir

_SECTIONS: tuple[tuple[str, str], ...] = (
    ("sec-intro", "Introduction"),
    ("sec-analysis", "Equity Analysis"),
    ("sec-conclusion", "Conclusion"),
)
_BODIES: dict[str, tuple[str, str]] = {
    "sec-intro": (
        "City road charges cut peak car queues fast after launch [@S1, p. 12]. "
        "Drivers in central zones shifted away from rush-hour trips within months.",
        "City road charges cut peak car queues fast in central districts [@S1, p. 12]. "
        "Commuters adjusted schedules across inner streets during morning rush hours.",
    ),
    "sec-analysis": (
        "The policy makes rural shift workers pay more when bus lines stay scarce [@S2, p. 5]. "
        "Households living outside rail corridors absorb a larger share of daily travel costs.",
        "Rural shift workers still pay more when early bus lines stay scarce [@S2, p. 5]. "
        "Limited transit coverage leaves outer households carrying steeper daily travel expenses.",
    ),
    "sec-conclusion": (
        "Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6]. "
        "Clear revenue ring-fencing keeps emission cuts intact while easing pressure on outer workers.",
        "Reinvesting toll income into rural buses makes the road charge fairer overall [@S1, p. 14; @S2, p. 6]. "
        "Pairing inner charges with targeted outer transit discounts balances both policy goals.",
    ),
}
_BLOCKER_BODY = "Unverified claims cite a fabricated source not in the catalog [@S99, p. 42]."
_ACTIONS = (
    "save_contract",
    "save_evidence",
    "save_claim_graph",
    "approve_plan",
    "clear_plan",
    "apply_sheet",
    "skip_sheet",
    "commit_clean",
    "commit_blocker",
    "review_pass",
    "review_revise",
    "review_pass_stale",
    "approve_draft",
    "clear_draft_approval",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_sequence(module: str) -> tuple[str, Path, SequenceStore]:
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    sources = folder / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    (sources / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic dropped by 18 percent.",
                ],
                ["13", "Bus lane travel times improved across all monitored corridors."],
                ["14", "Dedicated cordon receipts funded regional bus expansion."],
            ]
        )
    )
    (sources / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                ["4", "Rural Commuter Equity Impacts", "Household survey across outer districts."],
                ["5", "Rural shift workers lacked viable early-morning bus alternatives."],
                ["6", "Targeted fare discounts reduced commuter cost burdens."],
            ]
        )
    )
    return seq_id, folder, SequenceStore(seq_id)


def _contract(variant: int = 0) -> AssignmentContract:
    q = (
        "Does urban congestion pricing reduce emissions without harming rural commuters?"
        if variant == 0
        else "How do urban congestion charges balance emission cuts and rural commuter equity?"
    )
    return AssignmentContract(
        brief_sha256=("a" if variant == 0 else "c") * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=q,
        word_band=WordBand(min_words=40, max_words=2500, target_words=2000),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", "INV7010"), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis", "Conclusion"),
        rubric_criteria=(
            RubricRow("Critical synthesis", 50.0, "Integrates empirical studies clearly."),
            RubricRow("Evidence & referencing", 50.0, "Accurate Harvard citations with pages."),
        ),
        gather_floor=2,
    )


def _evidence(variant: int = 0) -> EvidenceCatalog:
    tag = "" if variant == 0 else " (rev)"
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/example.s1",
                locator="sources/smith-2023.pdf",
                printed_pages=("12", "13", "14"),
                quotes=("Peak traffic dropped by 18 percent.",),
                key_findings=(f"Peak car trips fell 18 percent{tag}.",),
                journal="Transport Policy",
                volume="128",
                issue="2",
                pages="12-14",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("Jones, A.", "Lee, K."),
                year="2024",
                doi="10.1000/example.s2",
                locator="sources/jones-2024.pdf",
                printed_pages=("4", "5", "6"),
                quotes=("Rural shift workers lacked viable early-morning bus alternatives.",),
                key_findings=(f"Outer commuters paid a higher share{tag}.",),
                journal="Journal of Transport Geography",
                volume="114",
                issue="1",
                pages="4-6",
            ),
        )
    )


def _claim_graph(variant: int = 0) -> ClaimGraph:
    thesis = (
        "Cordon tolls cut traffic, while rural transit rebates protect equity."
        if variant == 0
        else "Ring-fenced cordon revenue balances peak cuts with rural equity."
    )
    return ClaimGraph(
        thesis_or_purpose=thesis,
        nodes=(
            ClaimNode(
                "c1",
                "sec-intro",
                "Tolls lower peak volume.",
                "argument",
                (EvidenceSpanRef("S1", "12"),),
            ),
            ClaimNode(
                "c2",
                "sec-analysis",
                "Outer commuters face costs.",
                "counter_evidence",
                (EvidenceSpanRef("S2", "5"),),
            ),
            ClaimNode(
                "c3",
                "sec-conclusion",
                "Rebates balance both goals.",
                "synthesis",
                (EvidenceSpanRef("S1", "14"), EvidenceSpanRef("S2", "6")),
            ),
        ),
    )


def _seed_notes() -> tuple[StudentSeedNote, ...]:
    return (
        StudentSeedNote(
            "seed-1",
            "sec-intro",
            "bullet",
            "- city charges cut peak car queues fast [@S1, p. 12]",
            ("S1",),
        ),
        StudentSeedNote(
            "seed-2",
            "sec-analysis",
            "rough_sentence",
            "rural shift workers pay more when early bus lines stay scarce [@S2, p. 5]",
            ("S2",),
        ),
        StudentSeedNote(
            "seed-3",
            "sec-conclusion",
            "complete_sentence",
            "Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6].",
            ("S1", "S2"),
        ),
    )


def _seed_baseline(store: SequenceStore, *, use_sheet: bool = False) -> AssignmentContract:
    contract = _contract(0)
    store.save_contract(contract, actor="student")
    store.save_profile(
        compute_stylometric_profile(
            ["Cities test road fees to cut traffic. Some drivers switch to rail quickly."],
            mode="student_samples",
            sample_hashes=("fsm-sample-1",),
        ),
        actor="student",
    )
    store.save_evidence(_evidence(0), actor="system")
    store.save_claim_graph(_claim_graph(0), actor="assistant")
    store.approve_plan(actor="student")
    if use_sheet:
        apply_micro_writing_sheet(store, _seed_notes())
    else:
        skip_micro_writing_sheet(store)
    for sec_id, heading in _SECTIONS:
        commit_section(store, sec_id, heading, _BODIES[sec_id][0])
    return contract


def _draft_and_approve_ready(module: str) -> tuple[str, Path, SequenceStore, str]:
    seq_id, folder, store = _make_sequence(module)
    contract = _seed_baseline(store, use_sheet=True)
    ctx = inspect_for_review(seq_id)
    assert ctx.gate_report.passed is True
    record_review_verdict(
        seq_id, build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
    )
    store.approve_draft_for_compile(ctx.manuscript.ir_sha256, actor="student")
    assert compute_phase(store) is Phase.COMPILE
    return seq_id, folder, store, ctx.manuscript.ir_sha256


def _clear_meta(store: SequenceStore, key: str) -> None:
    with store._write_tx() as conn:
        conn.execute("DELETE FROM meta WHERE key = ?", (key,))


def _preconditions(
    store: SequenceStore,
) -> tuple[tuple[bool, bool, bool, bool], SequenceEvaluation | None]:
    contract = store.load_contract()
    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()
    manuscript = store.load_latest_manuscript()
    plan_ok = (
        contract is not None
        and claim_graph is not None
        and store.is_plan_approved()
        and not store.is_contract_reopen_required()
    )
    ev: SequenceEvaluation | None = None
    if manuscript is None or evidence is None:
        gates_ok = False
    else:
        ev = evaluate_sequence(store)
        gates_ok = (
            ev.manuscript is not None
            and ev.manuscript.ir_sha256 == manuscript.ir_sha256
            and ev.gate_report is not None
            and ev.gate_report.passed
            and (
                contract is None
                or not manuscript.contract_sha256
                or manuscript.contract_sha256 == contract.content_sha256()
            )
            and (
                not manuscript.evidence_sha256
                or manuscript.evidence_sha256 == evidence.catalog_sha256
            )
            and not store.is_drafting_reopen_required()
        )
    if manuscript is None:
        return (plan_ok, gates_ok, False, False), ev
    pv = store.load_passing_verdict_for(manuscript.ir_sha256)
    verdict_ok = (
        pv is not None
        and pv.passed
        and pv.reviewer_seat == "reviewer"
        and pv.ir_sha256 == manuscript.ir_sha256
    )
    approved_ok = store.is_draft_approved_for_compile(manuscript.ir_sha256)
    return (plan_ok, gates_ok, verdict_ok, approved_ok), ev


def test_invariant_1_and_3_compile_gate_soundness_and_restart_equivalence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariants 1 & 3: 10 seeds x 35 steps verify IFF compile readiness and disk-reopen phase equivalence."""
    setup_workspace(tmp_path, monkeypatch)
    saw_ready = False
    saw_invalidation = False

    for seed in range(1, 11):
        rng = random.Random(seed)  # noqa: S311
        seq_id, _folder, store = _make_sequence(f"INV{7000 + seed}")
        _seed_baseline(store, use_sheet=False)
        history: list[str] = []
        variant = 0
        prev_ms = store.load_latest_manuscript()
        prev_sha = prev_ms.ir_sha256 if prev_ms is not None else None
        prev_ready = False

        for step in range(35):
            action = rng.choice(_ACTIONS)
            history.append(action)
            ctx_msg = f"(seed={seed}, step={step}, history={history})"

            if action == "save_contract":
                variant = 1 - variant
                store.save_contract(_contract(variant), actor="student")
            elif action == "save_evidence":
                variant = 1 - variant
                store.save_evidence(_evidence(variant), actor="system")
            elif action == "save_claim_graph":
                variant = 1 - variant
                store.save_claim_graph(_claim_graph(variant), actor="assistant")
            elif action == "approve_plan":
                if store.load_contract() is not None and store.load_claim_graph() is not None:
                    store.approve_plan(actor="student")
            elif action == "clear_plan":
                _clear_meta(store, "plan_approved_sha256")
            elif action == "apply_sheet":
                apply_micro_writing_sheet(store, _seed_notes(), coalesce_pre_draft=True)
            elif action == "skip_sheet":
                skip_micro_writing_sheet(store)
            elif action in {"commit_clean", "commit_blocker"}:
                if store.is_plan_approved() and store.get_writing_sheet_status() != "pending":
                    sec_id, heading = rng.choice(_SECTIONS)
                    body = (
                        rng.choice(_BODIES[sec_id]) if action == "commit_clean" else _BLOCKER_BODY
                    )
                    commit_section(store, sec_id, heading, body)
            elif action in {"review_pass", "review_revise"}:
                if store.load_latest_manuscript() is not None:
                    r_ctx = inspect_for_review(seq_id)
                    record_review_verdict(
                        seq_id, build_review_verdict(r_ctx, passed=(action == "review_pass"))
                    )
            elif action == "review_pass_stale":
                stale = ReviewVerdict(
                    "f" * 64, True, (), (), (), "reviewer", "2026-01-01T00:00:00+00:00"
                )
                with pytest.raises(ValueError, match="ir_sha256"):
                    record_review_verdict(seq_id, stale)
            elif action == "approve_draft":
                latest = store.load_latest_manuscript()
                if latest is not None:
                    store.approve_draft_for_compile(latest.ir_sha256, actor="student")
            elif action == "clear_draft_approval":
                _clear_meta(store, "draft_approved_ir_sha256")

            latest_after = store.load_latest_manuscript()
            cur_sha = latest_after.ir_sha256 if latest_after is not None else None
            flags, ev = _preconditions(store)
            all_four_hold = all(flags)
            try:
                verify_ready_for_compile(store)
                compile_ready = True
            except CompileError:
                compile_ready = False

            assert compile_ready == all_four_hold, (
                f"Compile gate mismatch {ctx_msg}: ready={compile_ready}, flags={flags}"
            )
            if prev_ready and cur_sha != prev_sha:
                assert not compile_ready, f"Mutation left draft compile-ready {ctx_msg}"
                saw_invalidation = True
            saw_ready = saw_ready or compile_ready

            phase_live = ev.phase
            phase_reopened = compute_phase(SequenceStore(seq_id, db_path=store.db_path))
            assert phase_live is phase_reopened, (
                f"Restart mismatch {ctx_msg}: {phase_live} != {phase_reopened}"
            )
            if phase_live in {Phase.COMPILE, Phase.COMPLETE}:
                assert all_four_hold, f"Unsafe phase {phase_live} {ctx_msg}: flags={flags}"

            prev_sha = cur_sha
            prev_ready = compile_ready

    assert saw_ready and saw_invalidation


def test_invariant_2_reviewer_seal_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 2: reviewer refuses stale hashes, hard blockers, and numeric grade predictions."""
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _make_sequence("INV7200")
    contract = _seed_baseline(store, use_sheet=False)
    commit_section(store, "sec-analysis", "Equity Analysis", _BLOCKER_BODY)
    latest = store.load_latest_manuscript()
    assert latest is not None

    stale = ReviewVerdict("0" * 64, True, (), (), (), "reviewer", "2026-01-01T00:00:00+00:00")
    with pytest.raises(ValueError, match="ir_sha256"):
        record_review_verdict(seq_id, stale)
    assert store.load_passing_verdict_for(latest.ir_sha256) is None

    blocker_ctx = inspect_for_review(seq_id)
    assert blocker_ctx.gate_report.blockers
    forced_fail = build_review_verdict(
        blocker_ctx, passed=True, rubric_rows=contract.rubric_criteria
    )
    assert forced_fail.passed is False
    record_review_verdict(seq_id, forced_fail)
    assert store.load_passing_verdict_for(latest.ir_sha256) is None

    commit_section(store, "sec-analysis", "Equity Analysis", _BODIES["sec-analysis"][0])
    clean_ctx = inspect_for_review(seq_id)
    assert clean_ctx.gate_report.passed is True
    with pytest.raises(RubricNumericScoreError):
        build_review_verdict(
            clean_ctx, passed=True, examiner_summary="Earns 74/100 and a First Class mark."
        )
    with pytest.raises(RubricNumericScoreError):
        build_review_verdict(
            clean_ctx,
            passed=True,
            rubric_rows=(
                RubricRow("Critical synthesis", 50.0, "Predicted grade: First Class (72/100)."),
            ),
        )
    assert store.load_passing_verdict_for(clean_ctx.manuscript.ir_sha256) is None


def test_invariant_4_frozen_archive_and_roll_forward_immutability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 4: v1 archive stays byte-for-byte immutable across v2 roll-forward and re-compile."""
    setup_workspace(tmp_path, monkeypatch)
    v1_id, v1_folder, v1_store, _ir_sha = _draft_and_approve_ready("INV7300")
    compiled_v1 = compile_deliverables(v1_id)
    assert v1_store.is_version_archived() is True
    assert compute_phase(v1_store) is Phase.COMPLETE
    frozen_before = {
        "db": _sha256_file(v1_folder / SEQUENCE_DB_NAME),
        "docx": _sha256_file(compiled_v1.docx_path),
        "provenance": _sha256_file(compiled_v1.provenance_path),
    }

    for blocked in ("5", "stage 5", "compile", "complete", "archive", "export word", "final"):
        with pytest.raises(RollForwardStageError):
            parse_roll_forward_stage(blocked)

    v2_id = roll_forward_sequence(v1_id, target_stage=3)["essay_id"]
    v2_store = SequenceStore(v2_id)
    assert v2_store.is_version_archived() is False
    assert v2_store.is_draft_approved_for_compile() is False
    assert v2_store.load_latest_review_verdict() is None

    skip_micro_writing_sheet(v2_store)
    res_v2 = commit_section(v2_store, "sec-intro", "Introduction", _BODIES["sec-intro"][1])
    ctx_v2 = inspect_for_review(v2_id)
    assert ctx_v2.gate_report.passed is True
    record_review_verdict(v2_id, build_review_verdict(ctx_v2, passed=True))
    v2_store.approve_draft_for_compile(res_v2.manuscript.ir_sha256, actor="student")
    compile_deliverables(v2_id)
    assert compute_phase(v2_store) is Phase.COMPLETE

    frozen_after = {
        "db": _sha256_file(v1_folder / SEQUENCE_DB_NAME),
        "docx": _sha256_file(compiled_v1.docx_path),
        "provenance": _sha256_file(compiled_v1.provenance_path),
    }
    assert frozen_after == frozen_before


def test_invariant_5_backup_restore_round_trip_and_tamper_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 5: SHA-256 backup restores student content without forged approvals; 1-byte tamper refuses safely."""
    setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store, orig_ir = _draft_and_approve_ready("INV7400")
    orig_phase = compute_phase(store)
    orig_verdict = store.load_passing_verdict_for(orig_ir)
    assert orig_phase is Phase.COMPILE and orig_verdict is not None

    backup = create_sequence_backup(seq_id, reason="pre-edit")
    snap_id = backup["snapshot_id"]
    assert (
        verify_sequence_backup(seq_id, snap_id)["sequence_db_sha256"]
        == backup["sequence_db_sha256"]
    )

    edited = commit_section(store, "sec-intro", "Introduction", _BODIES["sec-intro"][1])
    assert edited.manuscript.ir_sha256 != orig_ir
    _clear_meta(store, "draft_approved_ir_sha256")
    record_review_verdict(seq_id, build_review_verdict(inspect_for_review(seq_id), passed=False))
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE

    live_db = folder / SEQUENCE_DB_NAME
    live_before = live_db.read_bytes()
    snap_db = backups_dir(seq_id) / snap_id / SEQUENCE_DB_NAME
    good_bytes = snap_db.read_bytes()
    tampered = bytearray(good_bytes)
    tampered[len(tampered) // 2] ^= 0x01
    snap_db.write_bytes(bytes(tampered))

    with pytest.raises(ValueError):
        restore_sequence_backup(seq_id, snap_id)
    assert live_db.read_bytes() == live_before
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE

    snap_db.write_bytes(good_bytes)
    restore_sequence_backup(seq_id, snap_id)
    restored = SequenceStore(seq_id, db_path=store.db_path)
    restored_ms = restored.load_latest_manuscript()
    assert restored_ms is not None and restored_ms.ir_sha256 == orig_ir
    assert restored.is_draft_approved_for_compile(orig_ir) is False
    assert restored.load_passing_verdict_for(orig_ir) is None
    assert restored.list_pending_tx() == []
    assert compute_phase(restored) is not Phase.COMPILE
    assert compute_phase(restored) is Phase.EVIDENCE_GRAPH
    tail = restored.list_provenance_tail(10)
    assert any(ev["event_type"] == "backup_restored" for ev in tail)
