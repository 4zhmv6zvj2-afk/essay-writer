"""Tests for roll-forward deliverable exclusion including private evidence-map HTML."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from helpers import setup_workspace, write_standard_pdf

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import roll_forward_sequence
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _seed_compiled_v1_with_evidence_map(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "URB9200",
) -> tuple[str, Path, dict[str, Path]]:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)

    write_standard_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "12",
                "Urban Congestion Pricing Outcomes",
                "Cordon charges reduced weekday peak car traffic by 18 percent in inner corridors.",
            ],
            [
                "13",
                "Dedicated bus lanes sustained faster morning commuter speeds across central junctions.",
            ],
        ],
    )
    write_standard_pdf(
        folder,
        "sources/jones-2024.pdf",
        [
            [
                "4",
                "Rural Commuter Equity Impacts",
                "Outer-ring shift workers faced higher daily fares before targeted bus rebates.",
            ],
            [
                "5",
                "Ring-fenced bus discounts narrowed cost gaps for lower-income commuters.",
            ],
        ],
    )

    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate equitable urban congestion pricing and transit investment.",
        word_band=WordBand(min_words=15, max_words=600, target_words=120),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(
                ("Module", f"{module} Urban Policy"),
                ("Title", "Equitable Urban Congestion Pricing"),
            ),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Evaluation",
                weight_percent=60.0,
                top_band_description="Integrates empirical evidence with balanced equity critique.",
            ),
            RubricRow(
                criterion="Academic Style",
                weight_percent=40.0,
                top_band_description="Clear structure and accurate Harvard citations.",
            ),
        ),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing Outcomes",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/smith-2023.pdf",
                printed_pages=("12", "13"),
                quotes=(
                    "Cordon charges reduced weekday peak car traffic by 18 percent in inner corridors.",
                ),
                key_findings=("Peak car traffic dropped by 18 percent.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/jones-2024.pdf",
                printed_pages=("4", "5"),
                quotes=(
                    "Outer-ring shift workers faced higher daily fares before targeted bus rebates.",
                ),
                key_findings=("Bus rebates narrowed commuter cost gaps.",),
            ),
        )
    )
    verified = verify_and_open_evidence(seq_id, catalog, base_dir=folder)
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing cuts traffic fairly when toll receipts fund outer-ring buses.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Cordon charges cut weekday peak car traffic across central corridors.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-equity",
                claim_text="Targeted bus rebates protect lower-income outer-ring commuters.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="4"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "City cordon charges reduce weekday peak car traffic across central corridors [@S1, p. 12]. "
            "Dedicated bus lanes sustain faster morning commuter speeds [@S1, p. 13]."
        ),
        title="Equitable Urban Congestion Pricing",
    )
    commit_section(
        store,
        "sec-equity",
        "Equity Analysis",
        (
            "Outer-ring shift workers faced higher daily fares prior to targeted rebates [@S2, p. 4]. "
            "Ring-fenced bus discounts narrowed cost gaps for lower-income commuters [@S2, p. 5]."
        ),
    )

    ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(verdict.ir_sha256, actor="student")
    compiled = compile_deliverables(seq_id, store=store)
    deliverables = {
        "final": compiled.docx_path,
        "findings": compiled.findings_path,
        "comments": compiled.comments_path,
        "provenance": compiled.provenance_path,
        "evidence_map": compiled.evidence_map_path,
    }
    return seq_id, folder, deliverables


def test_roll_forward_excludes_private_evidence_map_html_from_v2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling V1 -> V2 never copies V1's stale <module>-evidence-map.html into V2."""
    module = "URB9200"
    v1_id, _v1_dir, deliverables = _seed_compiled_v1_with_evidence_map(
        tmp_path, monkeypatch, module=module
    )
    evidence_map = deliverables["evidence_map"]
    assert evidence_map is not None
    assert evidence_map.is_file()
    assert evidence_map.name.endswith("-evidence-map.html")
    v1_map_sha = hashlib.sha256(evidence_map.read_bytes()).hexdigest()

    rolled = roll_forward_sequence(v1_id, target_stage=4)
    assert rolled["essay_id"] == f"{module}-2"

    v2_dir = sequence_dir(module, 2)
    assert v2_dir.is_dir()

    # None of V1's compiled deliverables (especially -evidence-map.html) are copied into V2.
    assert not (v2_dir / evidence_map.name).exists()
    assert not list(v2_dir.glob("*-evidence-map.html"))
    assert not list(v2_dir.glob("*-final.docx"))
    assert not list(v2_dir.glob("*-findings.docx"))
    assert not list(v2_dir.glob("*-comments.docx"))
    assert not list(v2_dir.glob("*-provenance.json"))

    # Sources are preserved in V2 and V1's evidence-map stays untouched.
    assert (v2_dir / "sources" / "smith-2023.pdf").is_file()
    assert (v2_dir / "sources" / "jones-2024.pdf").is_file()
    assert evidence_map.is_file()
    assert hashlib.sha256(evidence_map.read_bytes()).hexdigest() == v1_map_sha
