"""Tests for vNext PR 2: single-file SQLite SequenceStore, Unified Gates, and live wiring."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from helpers import setup_workspace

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
    PendingAction,
    ReviewVerdict,
    RubricRow,
    SectionIR,
    SentenceUnit,
    StudentSeedNote,
    VisualBlock,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.stylometry import esl_plain_profile, standard_profile
from essay_writer.engine.gates import count_manuscript_words, run_unified_gates
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    sequence_db_path,
)
from essay_writer.word.render import render_word
from essay_writer.word.writing_sheet import (
    extract_student_seed_notes,
    recommended_point_count,
)
from essay_writer.workspace.durable import RepoSaveRefused, repo_root
from essay_writer.workspace.paths import sequence_dir
from essay_writer.workspace.voice_profile import (
    load_stylometric_profile,
    load_voice_profile,
    save_voice_profile,
    voice_profile_path,
)


def _make_sequence_folder(root: Path, module: str = "URB7010", number: int = 1) -> tuple[str, Path]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    return seq_id, folder


def _sample_contract(
    *,
    min_words: int = 10,
    max_words: int = 400,
    target_words: int = 100,
    required_headings: tuple[str, ...] = ("Introduction", "Analysis"),
    exclude_citations: bool = False,
    gather_floor: int = 2,
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does congestion pricing reduce commuter emissions fairly?",
        word_band=WordBand(
            min_words=min_words,
            max_words=max_words,
            target_words=target_words,
            exclude_in_text_citations=exclude_citations,
        ),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(
                ("Module", "URB7010"),
                ("Title", "Congestion Pricing and Commuter Fairness"),
            ),
        ),
        required_headings=required_headings,
        rubric_criteria=(
            RubricRow(
                criterion="Critical analysis",
                weight_percent=50.0,
                top_band_description="Sustained synthesis across multiple empirical sources.",
            ),
        ),
        gather_floor=gather_floor,
    )


def _sample_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/example.s1",
                locator="uploads/URB7010/smith-2023.pdf",
                printed_pages=("12", "13", "14"),
                quotes=("Peak traffic dropped by 18 percent in the inner zone.",),
                key_findings=("Peak demand fell 18 percent.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("Jones, A.", "Lee, K."),
                year="2024",
                doi="10.1000/example.s2",
                locator="uploads/URB7010/jones-2024.pdf",
                printed_pages=("4", "5", "6"),
                retracted=False,
            ),
            EvidenceRecord(
                source_id="S3",
                title="Withdrawn Transit Pricing Note",
                authors=("Brown, T.",),
                year="2022",
                locator="uploads/URB7010/brown-2022.pdf",
                printed_pages=("1", "2"),
                retracted=True,
            ),
        )
    )


def _sample_manuscript(
    sequence_id: str = "URB7010-1",
    *,
    revision: int = 1,
    body_intro: str = "Urban road pricing lowers peak car traffic across city centres [@S1, p. 12].",
    body_analysis: str = "Commuters without rail links face higher travel costs [@S2, p. 5].",
    rejected_source_ids: tuple[str, ...] = (),
    seed_notes: tuple[StudentSeedNote, ...] = (),
    visuals: tuple[VisualBlock, ...] = (),
) -> ManuscriptIR:
    sec1 = parse_section_markdown(
        "sec-1",
        "Introduction",
        body_intro,
        heading_locked=True,
        seed_notes=[s for s in seed_notes if s.section_id == "sec-1"],
    )
    sec2 = parse_section_markdown(
        "sec-2",
        "Analysis",
        body_analysis,
        heading_locked=False,
        seed_notes=[s for s in seed_notes if s.section_id == "sec-2"],
        visuals=visuals,
    )
    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=revision,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Congestion Pricing and Commuter Fairness",
        sections=(sec1, sec2),
        rejected_source_ids=rejected_source_ids,
        seed_notes=seed_notes,
    )


# ---------------------------------------------------------------------------
# 1. SequenceStore — cloud-sync single-file safety, read-only seat, durability
# ---------------------------------------------------------------------------


def test_sequence_store_single_file_at_rest_and_full_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder = _make_sequence_folder(root)
    store = SequenceStore(seq_id)
    assert store.db_path == sequence_db_path(seq_id)

    contract = _sample_contract()
    profile = esl_plain_profile()
    evidence = _sample_evidence()
    claim_graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing cuts emissions but needs rural exemptions.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner-zone charges reduce peak traffic.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
        ),
    )
    manuscript = _sample_manuscript(seq_id)

    c_sha = store.save_contract(contract)
    store.save_profile(profile)
    e_sha = store.save_evidence(evidence)
    store.save_claim_graph(claim_graph)
    saved_v1 = store.save_manuscript(manuscript, actor="assistant", summary="First draft")
    verdict = ReviewVerdict(
        ir_sha256=saved_v1.ir_sha256,
        passed=True,
        rubric_rows=contract.rubric_criteria,
        craft_findings=(),
        revision_tickets=(),
        reviewer_seat="reviewer",
        created_at="2026-12-14T00:00:00+00:00",
    )
    verdict_id = store.save_review_verdict(verdict)
    assert verdict_id >= 1

    # Cloud-sync single-file-at-rest guarantee: ONLY sequence.db matches sequence.db*
    # and zero SQLite journal/WAL/SHM sidecars exist after every operation closes.
    db_files = sorted(p.name for p in folder.glob("sequence.db*"))
    assert db_files == [SEQUENCE_DB_NAME]
    for sidecar in ("sequence.db-wal", "sequence.db-shm", "sequence.db-journal"):
        assert not (folder / sidecar).exists()

    # Verify SQLite PRAGMA journal_mode is DELETE.
    with store.open_connection() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "delete"

    # Full round-trip reads.
    assert store.load_contract() == contract
    assert store.load_contract().content_sha256() == c_sha  # type: ignore[union-attr]
    assert store.load_profile() == profile
    assert store.load_evidence() == evidence
    assert store.load_evidence().catalog_sha256 == e_sha  # type: ignore[union-attr]
    assert store.load_claim_graph() == claim_graph
    assert store.load_latest_manuscript() == saved_v1
    assert store.load_manuscript_revision(1) == saved_v1
    assert store.load_latest_review_verdict() == verdict
    assert store.load_passing_verdict_for(saved_v1.ir_sha256) == verdict
    assert store.load_passing_verdict_for("0" * 64) is None

    revs = store.list_manuscript_revisions()
    assert len(revs) == 1
    assert revs[0][0] == 1
    assert revs[0][1] == saved_v1.ir_sha256

    prov = store.list_provenance()
    event_types = [ev["event_type"] for ev in prov]
    assert "contract_saved" in event_types
    assert "manuscript_saved" in event_types
    assert "review_verdict_saved" in event_types

    # Still zero sidecar files after reads.
    assert sorted(p.name for p in folder.glob("sequence.db*")) == [SEQUENCE_DB_NAME]


def test_sequence_store_readonly_enforces_sqlite_level_write_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root)
    writer = SequenceStore(seq_id)
    saved = writer.save_manuscript(_sample_manuscript(seq_id))
    writer.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )

    reviewer = SequenceStore.open_readonly(seq_id)
    assert reviewer.read_only is True
    assert reviewer.load_latest_manuscript() == saved
    assert reviewer.load_passing_verdict_for(saved.ir_sha256) is not None

    # Store-level mutation methods refuse with sqlite3.OperationalError.
    with pytest.raises(sqlite3.OperationalError):
        reviewer.save_manuscript(_sample_manuscript(seq_id, revision=2))
    with pytest.raises(sqlite3.OperationalError):
        reviewer.append_provenance("tamper", actor="reviewer", summary="nope")

    # Even raw SQL on open_connection() is physically rejected by SQLite (?mode=ro + query_only=ON).
    with reviewer.open_connection() as conn:
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO meta (key, value) VALUES ('tamper', '1')")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM manuscript_revisions")


def test_sequence_store_list_review_verdicts_chronological_and_readonly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder = _make_sequence_folder(root)
    store = SequenceStore(seq_id)

    # Missing database returns empty list without creating files.
    assert store.list_review_verdicts() == []
    assert not (folder / SEQUENCE_DB_NAME).exists()

    # Initialized DB with zero verdicts returns empty list.
    store.initialize()
    assert store.list_review_verdicts() == []

    ms_v1 = store.save_manuscript(_sample_manuscript(seq_id, revision=1))
    ms_v2 = store.save_manuscript(_sample_manuscript(seq_id, revision=2))
    v1 = ReviewVerdict(
        ir_sha256=ms_v1.ir_sha256,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        created_at="2026-01-01T10:00:00+00:00",
        examiner_summary="First pass requested revisions.",
    )
    v2 = ReviewVerdict(
        ir_sha256=ms_v2.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        created_at="2026-01-01T11:00:00+00:00",
        examiner_summary="Second pass approved.",
    )
    store.save_review_verdict(v1)
    store.save_review_verdict(v2)

    assert store.list_review_verdicts() == [v1, v2]
    assert store.load_latest_review_verdict() == v2

    # Strictly read-only handle reads chronological history with zero sidecars or byte delta.
    db_path = folder / SEQUENCE_DB_NAME
    before_bytes = db_path.read_bytes()
    ro_store = SequenceStore.open_readonly(seq_id)
    assert ro_store.list_review_verdicts() == [v1, v2]
    assert ro_store.list_review_verdicts(tail_limit=1) == [v2]
    assert ro_store.list_manuscript_revisions(tail_limit=1)[0][0] == 2
    # Ascending list_provenance(limit=...) stays ascending from start; tail helper returns newest.
    first_two = ro_store.list_provenance(limit=2)
    last_two = ro_store.list_provenance_tail(2)
    assert len(first_two) == 2 and len(last_two) == 2
    assert first_two[0]["id"] < first_two[1]["id"]
    assert last_two[0]["id"] < last_two[1]["id"]
    assert last_two[-1]["id"] >= first_two[-1]["id"]
    assert db_path.read_bytes() == before_bytes
    assert sorted(p.name for p in folder.glob("sequence.db*")) == [SEQUENCE_DB_NAME]


def test_sequence_store_load_compiled_deliverable_hashes_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root)
    store = SequenceStore(seq_id)
    ms = store.save_manuscript(_sample_manuscript(seq_id, revision=1))

    # 1. Explicit sha256 map in compiled_deliverables_json.
    h_docx = "a" * 64
    h_find = "b" * 64
    store.record_compiled(
        ms.ir_sha256,
        deliverables={
            "docx_path": f"{seq_id}-final.docx",
            "findings_path": f"{seq_id}-findings.docx",
        },
        deliverable_hashes={
            f"{seq_id}-final.docx": h_docx,
            f"{seq_id}-findings.docx": h_find,
        },
    )
    hashes = store.load_compiled_deliverable_hashes(ms.ir_sha256)
    assert hashes[f"{seq_id}-final.docx"] == h_docx
    assert hashes[f"{seq_id}-findings.docx"] == h_find

    # 2. Fallback to latest 'compiled' provenance event when meta lacks hashes.
    h_prov_docx = "c" * 64
    store.record_compiled(
        ms.ir_sha256,
        deliverables={"docx_path": f"{seq_id}-final.docx"},
    )
    store.append_provenance(
        "compiled",
        actor="system",
        summary="Compiled final",
        details={
            "ir_sha256": ms.ir_sha256,
            "docx_file": f"{seq_id}-final.docx",
            "docx_sha256": h_prov_docx,
        },
    )
    assert store.load_compiled_deliverable_hashes(ms.ir_sha256)[f"{seq_id}-final.docx"] == (
        h_prov_docx
    )

    # 3. Fail closed when the latest 'compiled' provenance event omits or corrupts ir_sha256.
    for bad_details in (
        {"docx_file": f"{seq_id}-final.docx", "docx_sha256": "d" * 64},
        {"ir_sha256": 123, "docx_file": f"{seq_id}-final.docx", "docx_sha256": "e" * 64},
        {"ir_sha256": None, "docx_file": f"{seq_id}-final.docx", "docx_sha256": "f" * 64},
    ):
        store.append_provenance(
            "compiled",
            actor="system",
            summary="Compiled without valid ir_sha256",
            details=bad_details,
        )
        assert store.load_compiled_deliverable_hashes(ms.ir_sha256) == {}


def test_sequence_store_refuses_repo_writes_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # Repo checkout write refusal.
    repo_db = repo_root() / "src" / "essay_writer" / "sequence.db"
    repo_store = SequenceStore("URB7010-1", db_path=repo_db)
    with pytest.raises(RepoSaveRefused):
        repo_store.initialize()

    # Symlink on sequence.db itself.
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real_file = real_dir / "target.db"
    real_file.write_bytes(b"")
    link_db = tmp_path / "sequence.db"
    link_db.symlink_to(real_file)
    with pytest.raises(OSError, match="symlink"):
        SequenceStore("URB7010-1", db_path=link_db).initialize()
    with pytest.raises(OSError, match="symlink"):
        SequenceStore.open_readonly("URB7010-1", db_path=link_db).load_latest_manuscript()

    # Symlink on parent directory.
    link_parent = tmp_path / "linked_parent"
    link_parent.symlink_to(real_dir)
    with pytest.raises(OSError, match="symlink"):
        SequenceStore("URB7010-1", db_path=link_parent / "sequence.db").initialize()


def test_pending_tx_survives_multiday_pause_and_invalidates_only_on_ir_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root)
    store = SequenceStore(seq_id)
    v1 = store.save_manuscript(_sample_manuscript(seq_id, revision=1))

    ten_days_ago = (datetime.now(UTC) - timedelta(days=10)).replace(microsecond=0).isoformat()
    bound_tx = PendingAction(
        tx_id="tx-edit-1",
        action="draft_section",
        summary="Update analysis paragraph",
        diff_preview="+ Added rural bus cost note.",
        base_ir_sha256=v1.ir_sha256,
        payload={"section_id": "sec-2", "body": "New text"},
        created_at=ten_days_ago,
    )
    unbound_tx = PendingAction(
        tx_id="tx-intake-1",
        action="intake_note",
        summary="Independent intake preview",
        diff_preview="Confirm brief summary",
        base_ir_sha256="",
        payload={"note": "keep"},
        created_at=ten_days_ago,
    )
    store.save_pending_tx(bound_tx)
    store.save_pending_tx(unbound_tx)

    # Simulate shutdown & fresh process days later with a brand-new SequenceStore instance.
    reopened = SequenceStore(seq_id)
    assert reopened.load_pending_tx("tx-edit-1") == bound_tx
    assert [tx.tx_id for tx in reopened.list_pending_tx()] == ["tx-edit-1", "tx-intake-1"]

    # Saving a new manuscript revision changes ir_sha256 -> auto-invalidates bound_tx,
    # while unbound_tx (base_ir_sha256 == "") remains intact.
    v2 = reopened.save_manuscript(
        _sample_manuscript(
            seq_id,
            revision=1,  # auto-incremented to 2 atomically
            body_analysis="Rural drivers pay more when bus links are sparse [@S2, p. 6].",
        )
    )
    assert v2.revision == 2
    assert v2.ir_sha256 != v1.ir_sha256
    assert reopened.load_pending_tx("tx-edit-1") is None
    assert reopened.load_pending_tx("tx-intake-1") == unbound_tx

    consumed = reopened.consume_pending_tx("tx-intake-1")
    assert consumed == unbound_tx
    assert reopened.load_pending_tx("tx-intake-1") is None

    # Test discard_pending_tx.
    tmp_tx = PendingAction(
        tx_id="tx-discard",
        action="draft_section",
        summary="Discardable preview",
        diff_preview="",
        base_ir_sha256=v2.ir_sha256,
        payload={"k": "v"},
        created_at=ten_days_ago,
    )
    reopened.save_pending_tx(tmp_tx)
    assert reopened.discard_pending_tx("tx-discard") is True
    assert reopened.discard_pending_tx("tx-discard") is False


def test_export_debug_snapshot_includes_persisted_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root, number=2)
    store = SequenceStore(seq_id)
    store.save_evidence(_sample_evidence())
    saved_ms = store.save_manuscript(_sample_manuscript(seq_id))
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved_ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
            created_at="2026-12-10T10:00:00+00:00",
        )
    )

    ro_store = SequenceStore.open_readonly(seq_id)
    snapshot = ro_store.export_debug_snapshot()
    assert snapshot["schema_version"] == SCHEMA_VERSION
    assert snapshot["exists"] is True
    assert len(snapshot["manuscript_revisions"]) == 1
    assert len(snapshot["review_verdicts"]) == 1
    assert snapshot["evidence_catalog"] is not None
    encoded = json.dumps(snapshot)
    assert "Congestion Pricing and Commuter Fairness" in encoded


def test_export_debug_snapshot_handles_empty_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root, number=3)

    empty_snap = SequenceStore.open_readonly(seq_id).export_debug_snapshot()
    assert empty_snap["exists"] is False
    assert empty_snap["manuscript_revisions"] == []


# ---------------------------------------------------------------------------
# 2. Unified Deterministic Gate Engine (all 4 gate groups)
# ---------------------------------------------------------------------------


def test_unified_gates_clean_manuscript_passes() -> None:
    manuscript = _sample_manuscript()
    report = run_unified_gates(
        manuscript,
        contract=_sample_contract(min_words=10, max_words=200),
        evidence=_sample_evidence(),
        profile=standard_profile(),
    )
    assert report.passed is True
    assert report.blockers == ()
    assert report.cited_ids == ("S1", "S2")
    assert report.word_count == count_manuscript_words(manuscript, evidence=_sample_evidence())
    as_dict = report.to_dict()
    assert as_dict["passed"] is True
    assert as_dict["ir_sha256"] == manuscript.ir_sha256


def test_unified_gates_gate1_citation_blockers() -> None:
    evidence = _sample_evidence()

    # Unknown @S99, rejected @S2, retracted @S3, unprinted page p. 99 on S1,
    # and visual label citing unknown @S88.
    visual = VisualBlock(
        visual_id="tbl-1",
        kind="table",
        label="Table 1. Commuter cost breakdown [@S88]",
        label_citations=(CitationAnchor(source_id="S88", raw_marker="[@S88]"),),
        headers=("Group", "Change"),
        rows=(("Urban", "-18%"),),
    )
    ms = _sample_manuscript(
        body_intro=(
            "Traffic fell sharply [@S1, p. 99] while other work disagrees [@S99]. "
            "Withdrawn claims persist [@S3] and raw citations leak (Smith, 2023)."
        ),
        body_analysis="Rural drivers paid more [@S2, p. 5].",
        rejected_source_ids=("S2",),
        visuals=(visual,),
    )
    report = run_unified_gates(ms, evidence=evidence)
    assert report.passed is False
    blocker_codes = {f.code for f in report.blockers}
    assert "citation-unknown-source" in blocker_codes
    assert "citation-rejected-source" in blocker_codes
    assert "citation-retracted-source" in blocker_codes
    assert "citation-unprinted-page" in blocker_codes
    assert "citation-raw-author-year" in blocker_codes
    assert "S88" in report.cited_ids


def test_unified_gates_gate1_unquoted_exact_vs_quoted_copy() -> None:
    gathered = [
        "Peak traffic dropped by 18 percent in the inner zone during the first twelve months of charging."
    ]
    copied_ms = _sample_manuscript(
        body_intro=(
            "Peak traffic dropped by 18 percent in the inner zone during the first twelve months of charging. "
            "That reduction stayed steady [@S1, p. 12]."
        )
    )
    blocked = run_unified_gates(copied_ms, gathered_texts=gathered)
    assert blocked.passed is False
    assert any(f.code == "citation-unquoted-exact" for f in blocked.blockers)

    quoted_ms = _sample_manuscript(
        body_intro=(
            'The evaluation found that "Peak traffic dropped by 18 percent in the inner zone during '
            'the first twelve months of charging." [@S1, p. 12]'
        )
    )
    allowed = run_unified_gates(quoted_ms, gathered_texts=gathered)
    assert not any(f.code == "citation-unquoted-exact" for f in allowed.blockers)


def test_unified_gates_gate2_contract_word_band_and_headings() -> None:
    ms = _sample_manuscript(
        body_intro="Peak car trips fell after cordon pricing [@S1, p. 12].",
        body_analysis="Outer commuters faced higher daily travel costs [@S2, p. 5].",
    )
    strict_contract = _sample_contract(
        min_words=100,
        max_words=300,
        target_words=200,
        required_headings=("Introduction", "Analysis", "Conclusion"),
    )
    report = run_unified_gates(ms, contract=strict_contract)
    assert report.passed is False
    codes = {f.code for f in report.blockers}
    assert "contract-word-count-low" in codes
    assert "contract-missing-heading" in codes

    # Word count acknowledgement downgrades word-band mismatch to advisory.
    ack_contract = _sample_contract(
        min_words=100,
        max_words=300,
        target_words=200,
        required_headings=("Introduction", "Analysis"),
    )
    ack_report = run_unified_gates(
        ms,
        contract=ack_contract,
        evidence=_sample_evidence(),
        word_count_acknowledged=True,
    )
    assert ack_report.passed is True
    assert any(f.code == "contract-word-count-acknowledged" for f in ack_report.advisories)

    # Canonical word counter respects exclude_in_text_citations.
    ev = _sample_evidence()
    with_cites = count_manuscript_words(ms, evidence=ev, exclude_in_text_citations=False)
    without_cites = count_manuscript_words(ms, evidence=ev, exclude_in_text_citations=True)
    assert without_cites < with_cites


def test_unified_gates_rendered_word_band_boundary() -> None:
    """Rendered expanded citations drive min_words / max_words boundary decisions."""
    ms = _sample_manuscript(
        body_intro="Compact claim [@S1, p. 12].",
        body_analysis="Second concise claim [@S2, p. 5].",
    )
    ev = _sample_evidence()
    raw_words = count_manuscript_words(ms, evidence=None, exclude_in_text_citations=False)
    rendered_words = count_manuscript_words(ms, evidence=ev, exclude_in_text_citations=False)
    assert rendered_words > raw_words

    # min_words sits between raw marker count and rendered citation count -> passes ONLY when rendered.
    min_contract = _sample_contract(
        min_words=rendered_words,
        max_words=rendered_words + 10,
        target_words=rendered_words,
        required_headings=("Introduction", "Analysis"),
    )
    min_report = run_unified_gates(ms, contract=min_contract, evidence=ev)
    assert not any(f.code == "contract-word-count-low" for f in min_report.blockers)
    assert min_report.word_count == rendered_words

    # max_words sits above raw count but below rendered count -> catches overflow blocker.
    max_contract = _sample_contract(
        min_words=1,
        max_words=rendered_words - 1,
        target_words=raw_words,
        required_headings=("Introduction", "Analysis"),
    )
    max_report = run_unified_gates(ms, contract=max_contract, evidence=ev)
    assert any(f.code == "contract-word-count-high" for f in max_report.blockers)
    assert max_report.word_count == rendered_words

    # With exclude_in_text_citations=True, citations are excluded from rendered body words.
    excl_words = count_manuscript_words(ms, evidence=ev, exclude_in_text_citations=True)
    assert excl_words < raw_words
    excl_contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Test question",
        referencing_style="harvard_ctr",
        word_band=WordBand(
            min_words=excl_words,
            max_words=excl_words,
            target_words=excl_words,
            exclude_in_text_citations=True,
        ),
        cover_spec=CoverSpec(required_fields=(), optional_fields=()),
        required_headings=("Introduction", "Analysis"),
        rubric_criteria=(),
        gather_floor=1,
    )
    excl_report = run_unified_gates(ms, contract=excl_contract, evidence=ev)
    assert not any(
        f.code in {"contract-word-count-low", "contract-word-count-high"}
        for f in excl_report.blockers
    )
    assert excl_report.word_count == excl_words


def test_unified_gates_gate3_esl_minimal_repair_vs_ornate_inflation() -> None:
    profile = esl_plain_profile()
    raw_note = "The policy make people pay more when buses are late [@S2]."
    seed = StudentSeedNote(
        note_id="sec-2.note-1",
        section_id="sec-2",
        kind="rough_sentence",
        raw_text=raw_note,
        citation_ids=("S2",),
    )

    repaired_ms = ManuscriptIR(
        sequence_id="URB7010-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Commuter Pricing",
        sections=(
            SectionIR(
                section_id="sec-2",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-2.p1.s1",
                            text="The policy makes people pay more when buses are late [@S2].",
                            origin="student_repaired",
                            locked_citations=(CitationAnchor(source_id="S2", raw_marker="[@S2]"),),
                            source_note_id=seed.note_id,
                            source_note_text=raw_note,
                        ),
                    ),
                ),
            ),
        ),
        seed_notes=(seed,),
    )
    repaired_report = run_unified_gates(repaired_ms, profile=profile)
    assert repaired_report.passed is True
    assert not any(f.code == "voice-register-inflation" for f in repaired_report.advisories)

    inflated_ms = ManuscriptIR(
        sequence_id="URB7010-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Commuter Pricing",
        sections=(
            SectionIR(
                section_id="sec-2",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-2.p1.s1",
                            text=(
                                "Furthermore, the implementation of infrastructural monetization "
                                "underscores socioeconomic stratification and disproportionate "
                                "financialization across marginalized commuter populations [@S2]."
                            ),
                            origin="student_repaired",
                            locked_citations=(CitationAnchor(source_id="S2", raw_marker="[@S2]"),),
                            source_note_id=seed.note_id,
                            source_note_text=raw_note,
                        ),
                    ),
                ),
            ),
        ),
        seed_notes=(seed,),
    )
    inflated_report = run_unified_gates(inflated_ms, profile=profile)
    assert any(f.code == "voice-register-inflation" for f in inflated_report.advisories)
    assert len(inflated_report.polish_highlights) >= 1


def test_unified_gates_gate4_sliding_window_and_polish_highlights() -> None:
    robotic_para = (
        "Furthermore, municipal decarbonization underscores infrastructural transformation across metropolitan regions [@S1]. "
        "Moreover, regulatory prioritization serves as a pivotal centralization mechanism for institutional optimization [@S1]. "
        "It is important to note that operational rationalization reflects systemic modernization across regional corridors [@S2]. "
        "It is worth noting that administrative standardization reinforces financialization across suburban jurisdictions [@S2]. "
        "In conclusion, institutional harmonization illustrates comprehensive stabilization across urban transit networks [@S1]."
    )
    ms = _sample_manuscript(body_analysis=robotic_para)
    report = run_unified_gates(ms, profile=esl_plain_profile())
    advisory_codes = {f.code for f in report.advisories}
    assert "stylometry-rlhf-crutches" in advisory_codes
    assert "stylometry-nominalization-cluster" in advisory_codes
    assert 1 <= len(report.polish_highlights) <= 5


# ---------------------------------------------------------------------------
# 3. Live Non-Breaking Strangler-Fig Wiring Tests
# ---------------------------------------------------------------------------


def test_voice_profile_persists_and_loads_stylometric_profile_with_legacy_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # Preset mode persists quantitative stylometric_profile.
    saved_esl = save_voice_profile(mode="preset", preset="esl_plain")
    assert "stylometric_profile" in saved_esl
    assert saved_esl["stylometric_profile"]["mode"] == "esl_plain"
    assert load_voice_profile() == saved_esl
    loaded_stylo = load_stylometric_profile()
    assert loaded_stylo.mode == "esl_plain"
    assert loaded_stylo.nominalization_rate == esl_plain_profile().nominalization_rate

    # Sample mode computes quantitative metrics from student prose.
    saved_sample = save_voice_profile(
        mode="sample",
        excerpts=[
            "Local buses often run late in winter. Riders wait longer and choose cars instead. "
            "Lower fares help families who work early shifts."
        ],
    )
    assert saved_sample["stylometric_profile"]["mode"] == "student_samples"
    assert saved_sample["stylometric_profile"]["sentence_len_mean"] > 0.0
    assert load_stylometric_profile().mode == "student_samples"

    # Backward compatibility: legacy voice-profile.json without stylometric_profile still loads!
    legacy_record = {
        "version": 1,
        "mode": "preset",
        "preset": "standard",
        "ceiling": ["Write clear, direct academic prose."],
        "excerpts": [],
        "source_labels": [],
        "updated_at": "2026-10-01T00:00:00+00:00",
    }
    voice_profile_path().write_text(json.dumps(legacy_record), encoding="utf-8")
    loaded_legacy = load_voice_profile()
    assert loaded_legacy is not None
    assert loaded_legacy["stylometric_profile"]["mode"] == "standard"
    assert load_stylometric_profile().mode == "standard"


def test_writing_sheet_recommended_point_count_and_seed_note_extraction() -> None:
    assert recommended_point_count(1200) == 2
    assert recommended_point_count(1500) == 2
    assert recommended_point_count(2500) == 3
    assert recommended_point_count("3,500 words") == 3
    assert recommended_point_count(4500) == 4
    assert recommended_point_count(6500) == 5
    assert recommended_point_count(9000) == 6
    assert recommended_point_count(None) is None
    assert recommended_point_count("not a count") is None

    extracted = {
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": [
                    "- congestion charge -> cuts peak traffic [@S1]",
                    "the policy make rural drivers pay more [@S2]",
                ],
            },
            {
                "heading": "Analysis",
                "paragraphs": [
                    "Commuters without rail links face higher daily travel costs [@S2, p. 5].",
                ],
            },
        ]
    }
    notes = extract_student_seed_notes(extracted)
    assert len(notes) == 3
    assert notes[0].kind == "bullet"
    assert notes[0].citation_ids == ("S1",)
    assert notes[1].kind == "rough_sentence"
    assert notes[1].citation_ids == ("S2",)
    assert notes[2].kind == "complete_sentence"
    assert notes[2].section_id == "sec-2"
    assert notes[2].citation_ids == ("S2",)

    md_notes = extract_student_seed_notes(
        "## Intro\n\n- short bullet [@S1]\n\n## Critique\n\nBus reliability remains weak across rural routes [@S2].\n"
    )
    assert len(md_notes) == 2
    assert md_notes[0].kind == "bullet"
    assert md_notes[1].kind == "complete_sentence"


def test_word_finalize_save_does_not_dual_write_to_sequence_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder = _make_sequence_folder(root)
    assert importlib.util.find_spec("essay_writer.word.word") is None

    pack = {
        "title": "Congestion Pricing Pure Render Test",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": ["Peak traffic dropped after congestion pricing started."],
            }
        ],
    }
    docx_bytes = render_word(pack, [], {})
    assert docx_bytes.startswith(b"PK\x03\x04")

    # Pure Word rendering never writes or mutates sequence.db on disk.
    store = SequenceStore.open_readonly(seq_id)
    assert not store.exists()
    assert not (folder / SEQUENCE_DB_NAME).exists()


def test_unified_gates_table_shape_references_heading_and_empty_locked_heading() -> None:
    """Explicitly exercise the 3 gate branches: table shape mismatch, References heading, locked empty heading."""
    bad_table = VisualBlock(
        visual_id="tbl-bad",
        kind="table",
        label="Table 1. Commuter mode share [@S1]",
        label_citations=(CitationAnchor(source_id="S1", raw_marker="[@S1]"),),
        headers=("Mode", "Share", "Change"),
        rows=(("Bus", "42%", "+4%"),),
    )
    # Bypass __post_init__ invariant to exercise the defensive gate table-shape branch directly.
    object.__setattr__(bad_table, "rows", (("Bus", "42%"),))
    empty_table = VisualBlock(
        visual_id="tbl-empty",
        kind="table",
        label="Table 2. Empty table",
        headers=(),
        rows=(),
    )
    sec_locked_empty = SectionIR(
        section_id="sec-locked",
        heading="   ",
        heading_locked_by_outline=True,
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="sec-locked.p1.s1",
                    text="Urban rail upgrades improved peak capacity [@S1, p. 12].",
                    origin="assistant",
                    locked_citations=(
                        CitationAnchor(source_id="S1", page="12", raw_marker="[@S1, p. 12]"),
                    ),
                ),
            ),
        ),
        visuals=(bad_table, empty_table),
    )
    sec_refs = SectionIR(
        section_id="sec-refs",
        heading="References",
        heading_locked_by_outline=False,
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="sec-refs.p1.s1",
                    text="Writer typed reference heading test [@S1, p. 12].",
                    origin="assistant",
                    locked_citations=(
                        CitationAnchor(source_id="S1", page="12", raw_marker="[@S1, p. 12]"),
                    ),
                ),
            ),
        ),
    )
    ms = ManuscriptIR(
        sequence_id="URB7010-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Transit Capacity Analysis",
        sections=(sec_locked_empty, sec_refs),
    )
    report = run_unified_gates(ms, evidence=_sample_evidence())
    assert report.passed is False
    codes = [f.code for f in report.blockers]
    assert codes.count("contract-invalid-visual-grid") == 2
    assert "citation-references-heading" in codes
    assert "contract-locked-heading-empty" in codes


def test_gates_decorative_citation_and_reflective_diary_guards_with_negatives() -> None:
    """Direct quotes, quantitative data, conclusion echoes, and sentence-initial 'My' diaries pass cleanly."""
    from essay_writer.domain.ir import AssignmentContract, CoverSpec, WordBand

    # 1. Positive: verbatim quote, specific quantitative finding, and grounded conclusion echo pass Gate 1.
    grounded_ms = ManuscriptIR(
        sequence_id="URB7020-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Urban Policy",
        sections=(
            parse_section_markdown(
                "sec-1",
                "Findings",
                (
                    'Smith wrote "Research shows that sleep deprivation impairs working memory" [@S1, p. 12]. '
                    "Empirical research shows that congestion pricing cut NO2 emissions in Stockholm by 14% [@S1, p. 12]."
                ),
            ),
            parse_section_markdown(
                "sec-2",
                "Concluding Remarks",
                (
                    "As discussed above, rural commuters face a 19% fuel surcharge without bus alternatives [@S1, p. 12]. "
                    "As discussed above, reflective coatings cut peak indoor heat rapidly across trial housing blocks [@S1, p. 12]."
                ),
            ),
        ),
    )
    rep_ok = run_unified_gates(grounded_ms, evidence=_sample_evidence(), profile=standard_profile())
    assert not any(b.code == "citation-decorative" for b in rep_ok.blockers)

    # 1b. Negative: genuinely vague parked citations STILL trigger citation-decorative blocker.
    vague_ms = ManuscriptIR(
        sequence_id="URB7020-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Urban Policy",
        sections=(
            parse_section_markdown(
                "sec-1",
                "Analysis",
                "Many researchers agree that leadership is important [@S1, p. 12].",
            ),
        ),
    )
    rep_vague = run_unified_gates(vague_ms, evidence=_sample_evidence(), profile=standard_profile())
    assert rep_vague.passed is False
    assert any(b.code == "citation-decorative" for b in rep_vague.blockers)

    # 2. Positive: reflective diary starting with sentence-initial "My ..." passes Gate 2 & skips unsourced filler.
    diary_contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="reflective_diary",
        question="Reflect on your clinical placement experience.",
        word_band=WordBand(min_words=20, max_words=2000, target_words=400),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=(),
        rubric_criteria=(),
        gather_floor=1,
    )
    diary_body = (
        "My first shift began early on the acute admissions ward during a busy morning handover. "
        "My supervisor explained how various clinical priorities shape numerous daily challenges in modern society today. "
        "My notes showed that overall communication plays a key role across a wide range of urgent ward tasks. "
        "My confidence grew as significant adjustments became easier in this complex hospital context. "
        "My mentor highlighted how broadly clear checklists prevent missed allergies during busy periods. "
        "My plan for next week focuses on concise handovers so various team members receive essential details quickly. "
        "My shift ended with a quiet debrief where numerous important reflections helped clarify overall ward impact. "
        "My supervisor noted that in recent years patient flow has become crucial for safe triage across wards. "
        "My main lesson was that listening carefully resolves complex uncertainty even when urgent cases arrive together. "
        "My reflection also reinforced why various practical routines remain important across busy hospital placements today. "
        "My next target is to practise structured summaries before each morning ward round."
    )
    diary_ms = ManuscriptIR(
        sequence_id="URB7021-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Clinical Placement Reflection",
        sections=(parse_section_markdown("sec-1", "Clinical Placement", diary_body),),
    )
    diary_rep = run_unified_gates(
        diary_ms,
        contract=diary_contract,
        evidence=_sample_evidence(),
        profile=standard_profile(),
    )
    assert diary_rep.passed is True
    assert not any(b.code == "contract-genre-structure" for b in diary_rep.blockers)
    assert not any(a.code == "stylometry-unsourced-filler" for a in diary_rep.advisories)

    # 2b. Negative: third-person reflective diary (even with lowercase '(i)' numeral) STILL triggers
    #     contract-genre-structure, and body echoes / vague conclusion echoes / single-quoted platitudes
    #     STILL trigger citation-decorative.
    bad_diary_ms = ManuscriptIR(
        sequence_id="URB7021-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Clinical Overview",
        sections=(
            parse_section_markdown(
                "sec-1",
                "Clinical Placement",
                "Nurses complete (i) morning handovers across acute wards. Checklists improve patient safety.",
            ),
        ),
    )
    bad_diary_rep = run_unified_gates(
        bad_diary_ms,
        contract=diary_contract,
        evidence=_sample_evidence(),
        profile=standard_profile(),
    )
    assert bad_diary_rep.passed is False
    assert any(b.code == "contract-genre-structure" for b in bad_diary_rep.blockers)

    for bad_sec_heading, bad_text in (
        (
            "Analysis",
            "As discussed above, reflective coatings cut peak indoor heat rapidly across trial blocks [@S1, p. 12].",
        ),
        (
            "Concluding Remarks",
            "As discussed above, this is important [@S1, p. 12].",
        ),
        (
            "Analysis",
            "Smith wrote 'Research shows that leadership is important' [@S1, p. 12].",
        ),
    ):
        dec_ms = ManuscriptIR(
            sequence_id="URB7022-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="c" * 64,
            title="Urban Policy",
            sections=(parse_section_markdown("sec-1", bad_sec_heading, bad_text),),
        )
        dec_rep = run_unified_gates(dec_ms, evidence=_sample_evidence(), profile=standard_profile())
        assert dec_rep.passed is False, bad_text
        assert any(b.code == "citation-decorative" for b in dec_rep.blockers), bad_text


def test_sequence_store_load_profile_upgrades_legacy_standard_and_preserves_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import StylometricProfile
    from essay_writer.engine.fsm import skip_micro_writing_sheet
    from essay_writer.engine.roll_forward import roll_forward_sequence

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence_folder(root, "URB7030", 1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract())

    legacy_cjk_standard = StylometricProfile(
        mode="standard",
        sample_hashes=("cafebabe00112233",),
        sentence_len_mean=19.5,
        sentence_len_std=6.8,
        clause_depth_mean=1.8,
        nominalization_rate=5.5,
        discourse_marker_rate=28.0,
        passive_voice_ratio=0.22,
        integral_citation_ratio=0.4,
        long_word_rate=9.0,
        scrubbed_excerpts=("中文筆記入庫保留",),
    )
    store.save_profile(legacy_cjk_standard, actor="student")

    loaded = store.load_profile()
    assert loaded is not None
    assert loaded.mode == "standard"
    assert loaded.sentence_len_mean == 17.5
    assert loaded.sentence_len_std == 7.0
    assert loaded.clause_depth_mean == 1.5
    assert loaded.nominalization_rate == 4.2
    assert loaded.discourse_marker_rate == 22.0
    assert loaded.passive_voice_ratio == 0.16
    assert loaded.integral_citation_ratio == 0.4
    assert loaded.long_word_rate == 7.5
    assert loaded.sample_hashes == ("cafebabe00112233",)
    assert loaded.scrubbed_excerpts == ("中文筆記入庫保留",)

    ro_store = SequenceStore.open_readonly(seq_id)
    assert ro_store.load_profile() == loaded

    cloned = roll_forward_sequence(seq_id, fresh_start=True)
    assert cloned["parent_id"] == seq_id
    cloned_store = SequenceStore(cloned["essay_id"])
    assert cloned_store.load_profile() == loaded

    skip_seq_id, _ = _make_sequence_folder(root, "URB7030", 9)
    skip_store = SequenceStore(skip_seq_id)
    skip_store.save_profile(legacy_cjk_standard, actor="student")
    assert skip_micro_writing_sheet(skip_store, actor="student") == "skipped"
    assert skip_store.load_profile() == loaded

    preserve_seq_id, _ = _make_sequence_folder(root, "URB7030", 10)
    preserve_store = SequenceStore(preserve_seq_id)
    for unchanged_profile in (
        esl_plain_profile(),
        StylometricProfile(
            mode="standard",
            sample_hashes=(),
            sentence_len_mean=20.2,
            sentence_len_std=6.8,
            clause_depth_mean=1.8,
            nominalization_rate=5.5,
            discourse_marker_rate=28.0,
            passive_voice_ratio=0.22,
            integral_citation_ratio=0.4,
            long_word_rate=9.0,
        ),
        StylometricProfile(
            mode="student_samples",
            sample_hashes=("0123456789abcdef",),
            sentence_len_mean=19.5,
            sentence_len_std=6.8,
            clause_depth_mean=1.8,
            nominalization_rate=5.5,
            discourse_marker_rate=28.0,
            passive_voice_ratio=0.22,
            integral_citation_ratio=0.4,
            long_word_rate=9.0,
            scrubbed_excerpts=("Uploaded essay sample.",),
        ),
        StylometricProfile(
            mode="writing_sheet",
            sample_hashes=("fedcba9876543210",),
            sentence_len_mean=19.5,
            sentence_len_std=6.8,
            clause_depth_mean=1.8,
            nominalization_rate=5.5,
            discourse_marker_rate=28.0,
            passive_voice_ratio=0.22,
            integral_citation_ratio=0.4,
            long_word_rate=9.0,
            scrubbed_excerpts=("Writing sheet excerpt.",),
        ),
        StylometricProfile(
            mode="combined",
            sample_hashes=("0011223344556677",),
            sentence_len_mean=19.5,
            sentence_len_std=6.8,
            clause_depth_mean=1.8,
            nominalization_rate=5.5,
            discourse_marker_rate=28.0,
            passive_voice_ratio=0.22,
            integral_citation_ratio=0.4,
            long_word_rate=9.0,
            scrubbed_excerpts=("Blended excerpt.",),
        ),
    ):
        preserve_store.save_profile(unchanged_profile, actor="student")
        assert preserve_store.load_profile() == unchanged_profile


def test_next_section_slice_injects_preset_ceiling_only_for_preset_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import StylometricProfile
    from essay_writer.engine.fsm import HostSliceExecutor, next_section_slice
    from essay_writer.workspace.voice_profile import PRESETS

    root = setup_workspace(tmp_path, monkeypatch)

    def _make_ready_store(num: int) -> SequenceStore:
        seq_id, _folder = _make_sequence_folder(root, "URB7031", num)
        store = SequenceStore(seq_id)
        store.save_contract(_sample_contract())
        store.save_evidence(_sample_evidence())
        store.save_claim_graph(
            ClaimGraph(
                thesis_or_purpose="Congestion pricing lowers peak emissions fairly.",
                nodes=(
                    ClaimNode(
                        claim_id="C1",
                        section_id="sec-intro",
                        claim_text="Peak pricing shifts short car trips to buses.",
                        rhetorical_move="argument",
                        evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                    ),
                ),
            )
        )
        store.approve_plan(actor="student")
        store.set_writing_sheet_status("skipped", actor="student")
        return store

    default_store = _make_ready_store(1)
    default_slice = next_section_slice(default_store)
    assert default_slice.voice_targets["ceiling_rules"] == PRESETS["standard"]["ceiling"]
    default_brief = HostSliceExecutor().draft_section(default_slice)
    assert "Voice ceiling rules:" in default_brief
    assert PRESETS["standard"]["ceiling"][0] in default_brief
    assert "Writing craft & visuals:" in default_brief
    assert "plain-English takeaway" in default_brief

    std_store = _make_ready_store(2)
    std_store.save_profile(standard_profile(), actor="student")
    std_slice = next_section_slice(std_store)
    assert std_slice.voice_targets["ceiling_rules"] == PRESETS["standard"]["ceiling"]
    assert PRESETS["standard"]["ceiling"][0] in HostSliceExecutor().draft_section(std_slice)

    esl_store = _make_ready_store(3)
    esl_store.save_profile(esl_plain_profile(), actor="student")
    esl_slice = next_section_slice(esl_store)
    assert esl_slice.voice_targets["ceiling_rules"] == PRESETS["esl_plain"]["ceiling"]
    esl_brief = HostSliceExecutor().draft_section(esl_slice)
    assert "Voice ceiling rules:" in esl_brief
    assert PRESETS["esl_plain"]["ceiling"][0] in esl_brief

    for idx, non_preset_mode in enumerate(
        ("student_samples", "writing_sheet", "combined"), start=4
    ):
        custom_store = _make_ready_store(idx)
        custom_store.save_profile(
            StylometricProfile(
                mode=non_preset_mode,
                sample_hashes=("aabbccddeeff0011",),
                sentence_len_mean=18.2,
                sentence_len_std=6.1,
                clause_depth_mean=1.6,
                nominalization_rate=4.5,
                discourse_marker_rate=19.0,
                passive_voice_ratio=0.15,
                integral_citation_ratio=0.42,
                long_word_rate=7.0,
                scrubbed_excerpts=("Student authored prose sample.",),
            ),
            actor="student",
        )
        custom_slice = next_section_slice(custom_store)
        assert custom_slice.voice_targets["ceiling_rules"] == ()
        custom_brief = HostSliceExecutor().draft_section(custom_slice)
        assert "Voice ceiling rules:" not in custom_brief
        assert PRESETS["standard"]["ceiling"][0] not in custom_brief
        assert PRESETS["esl_plain"]["ceiling"][0] not in custom_brief
        assert "Writing craft & visuals:" in custom_brief
