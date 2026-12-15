"""Behavioral tests for code-only gate_blockers provenance logging."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from helpers import make_standard_pdf

from essay_writer.diagnostics.incident import incident_path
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
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    return root


def _make_ready_sequence(
    root: Path,
    *,
    module: str = "URB7010",
    number: int = 1,
    required_headings: tuple[str, ...] = ("Introduction",),
    min_words: int = 20,
    max_words: int = 500,
) -> tuple[str, Path, SequenceStore]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic dropped by 18 percent across the inner cordon.",
                ],
                ["13", "Bus lane travel times improved across all monitored corridors."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Rural Commuter Equity Impacts",
                    "Rural shift workers lacked viable early-morning bus alternatives.",
                ],
                ["6", "Targeted fare discounts reduced commuter cost burdens."],
            ]
        )
    )

    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256="b" * 64,
            genre="essay",
            question="Does urban congestion pricing reduce emissions fairly?",
            word_band=WordBand(
                min_words=min_words,
                max_words=max_words,
                target_words=150,
            ),
            cover_spec=CoverSpec(
                required_fields=("Module", "Title"),
                field_values=(
                    ("Module", module),
                    ("Title", "Urban Congestion Pricing and Equity"),
                ),
            ),
            required_headings=required_headings,
            rubric_criteria=(
                RubricRow(
                    criterion="Evidence & synthesis",
                    weight_percent=100.0,
                    top_band_description="Clear synthesis with verified page citations.",
                ),
            ),
            gather_floor=2,
        )
    )
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing in Practice",
                    authors=("Smith, J.",),
                    year="2023",
                    doi="10.1000/example.s1",
                    locator="sources/smith-2023.pdf",
                    printed_pages=("12", "13"),
                    quotes=("Peak traffic dropped by 18 percent across the inner cordon.",),
                    key_findings=("Peak traffic fell 18 percent after launch.",),
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12-13",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Rural Commuter Equity Impacts",
                    authors=("Jones, A.",),
                    year="2024",
                    doi="10.1000/example.s2",
                    locator="sources/jones-2024.pdf",
                    printed_pages=("5", "6"),
                    quotes=("Rural shift workers lacked viable early-morning bus alternatives.",),
                    key_findings=("Outer commuters needed bus rebates.",),
                    journal="Journal of Transport Geography",
                    volume="114",
                    issue="1",
                    pages="5-6",
                ),
            )
        )
    )
    nodes = [
        ClaimNode(
            claim_id="c1",
            section_id="sec-intro",
            claim_text="Cordon charges reduce peak traffic in the city centre.",
            rhetorical_move="argument",
            evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
        )
    ]
    if len(required_headings) > 1:
        nodes.append(
            ClaimNode(
                claim_id="c2",
                section_id="sec-equity",
                claim_text="Outer commuters need bus rebates to avoid uneven costs.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
            )
        )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Road pricing cuts peak traffic when revenue funds rural buses.",
            nodes=tuple(nodes),
        )
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student", reason="Direct test setup")
    return seq_id, folder, store


_CLEAN_INTRO = (
    "Urban congestion pricing cuts peak car queues across central corridors quickly [@S1, p. 12]. "
    "Faster bus lane speeds follow once fewer private cars block inner junctions [@S1, p. 13]. "
    "Reinvesting revenue into outer bus rebates protects shift workers from uneven costs [@S2, p. 6]."
)

_CLEAN_EQUITY = (
    "Rural shift workers often lack viable early-morning bus links when charges start [@S2, p. 5]. "
    "Targeted fare discounts offset commuter cost burdens across outer districts [@S2, p. 6]."
)


def test_commit_section_with_blockers_appends_code_only_provenance_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    _seq_id, _folder, store = _make_ready_sequence(
        root,
        required_headings=("Introduction", "Equity Analysis"),
    )

    sentinel_prose = "Unique student prose token cobalt-harbor-9182"
    sentinel_email = "alice@example.com"
    failing_body = (
        f"{sentinel_prose} mentions {sentinel_email} with unverified links [@S98, p. 1] "
        "and another unknown marker [@S99, p. 2], plus a bad page [@S1, p. 999]. "
        "Additional plain words keep the paragraph comfortably above the minimum threshold."
    )

    res = commit_section(store, "sec-intro", "Introduction", failing_body)
    assert res.gate_report.passed is False
    assert len(res.gate_report.blockers) >= 3

    blocker_events = [ev for ev in store.list_provenance() if ev["event_type"] == "gate_blockers"]
    assert len(blocker_events) == 1
    ev = blocker_events[0]
    assert ev["actor"] == "system"

    expected_codes = list(dict.fromkeys(b.code for b in res.gate_report.blockers))
    expected_counts: dict[str, int] = {}
    for b in res.gate_report.blockers:
        expected_counts[b.code] = expected_counts.get(b.code, 0) + 1
    assert any(count > 1 for count in expected_counts.values())

    assert ev["details"] == {
        "revision": res.manuscript.revision,
        "ir_sha256": res.manuscript.ir_sha256,
        "section_id": "sec-intro",
        "blocker_count": len(res.gate_report.blockers),
        "blocker_codes": expected_codes,
        "blocker_code_counts": expected_counts,
    }
    assert str(len(res.gate_report.blockers)) in ev["summary"]
    assert str(res.manuscript.revision) in ev["summary"]

    serialized = ev["summary"] + "\n" + json.dumps(ev["details"], sort_keys=True)
    assert sentinel_prose not in serialized
    assert "cobalt-harbor-9182" not in serialized
    assert sentinel_email not in serialized
    for blocker in res.gate_report.blockers:
        assert blocker.message not in serialized
        if blocker.remediation:
            assert blocker.remediation not in serialized


def test_commit_section_without_blockers_appends_no_gate_blockers_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    _seq_id, _folder, store = _make_ready_sequence(root)

    res = commit_section(store, "sec-intro", "Introduction", _CLEAN_INTRO)
    assert res.gate_report.passed is True
    assert res.gate_report.blockers == ()

    blocker_events = [ev for ev in store.list_provenance() if ev["event_type"] == "gate_blockers"]
    assert blocker_events == []


def test_repeated_failing_revisions_log_separate_events_and_clean_revision_logs_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    _seq_id, _folder, store = _make_ready_sequence(root)

    rev1 = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "City tolls cut traffic [@S99, p. 1] with enough plain text to pass minimum word count easily.",
    )
    assert rev1.gate_report.passed is False

    rev2 = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "City tolls cut traffic [@S1, p. 999] with enough plain text to pass minimum word count easily.",
    )
    assert rev2.gate_report.passed is False
    assert rev2.manuscript.revision == rev1.manuscript.revision + 1

    rev3 = commit_section(store, "sec-intro", "Introduction", _CLEAN_INTRO)
    assert rev3.gate_report.passed is True
    assert rev3.manuscript.revision == rev2.manuscript.revision + 1

    blocker_events = [ev for ev in store.list_provenance() if ev["event_type"] == "gate_blockers"]
    assert len(blocker_events) == 2
    assert blocker_events[0]["details"]["revision"] == rev1.manuscript.revision
    assert blocker_events[0]["details"]["ir_sha256"] == rev1.manuscript.ir_sha256
    assert blocker_events[1]["details"]["revision"] == rev2.manuscript.revision
    assert blocker_events[1]["details"]["ir_sha256"] == rev2.manuscript.ir_sha256
    assert (
        blocker_events[0]["details"]["blocker_codes"]
        != blocker_events[1]["details"]["blocker_codes"]
    )


def test_debug_snapshot_and_support_bundle_include_gate_blockers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _make_ready_sequence(root)

    res = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Congestion pricing reduces car trips [@S98, p. 1] and [@S99, p. 2] across central city lanes today.",
    )
    assert res.gate_report.passed is False

    debug_snap = store.export_debug_snapshot()
    debug_blockers = [
        ev for ev in debug_snap["provenance_events"] if ev["event_type"] == "gate_blockers"
    ]
    assert len(debug_blockers) == 1
    assert debug_blockers[0]["details"]["revision"] == res.manuscript.revision
    assert debug_blockers[0]["details"]["ir_sha256"] == res.manuscript.ir_sha256
    assert debug_blockers[0]["details"]["blocker_count"] == len(res.gate_report.blockers)

    zip_path = root / "support-bundle.zip"
    bundle_res = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": seq_id, "output_path": str(zip_path)},
    )
    assert bundle_res.is_error is False
    assert zip_path.is_file()

    with zipfile.ZipFile(zip_path, "r") as zf:
        assert "sequence-snapshot.json" in zf.namelist()
        snap_payload = json.loads(zf.read("sequence-snapshot.json").decode("utf-8"))

    bundle_blockers = [
        ev for ev in snap_payload["provenance_events"] if ev["event_type"] == "gate_blockers"
    ]
    assert len(bundle_blockers) == 1
    assert bundle_blockers[0]["details"] == debug_blockers[0]["details"]


def test_essay_draft_gates_is_readonly_and_succeeds_on_archived_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _make_ready_sequence(root)

    failing = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Congestion pricing lowers peak traffic [@S99, p. 1] across central roads with sufficient prose length.",
    )
    assert failing.gate_report.passed is False

    events_before = store.list_provenance()
    incident_log = incident_path()
    incident_existed_before = incident_log.exists()
    incident_bytes_before = incident_log.read_bytes() if incident_existed_before else b""

    gates_res = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": seq_id})
    assert gates_res.is_error is False
    assert gates_res.structured_content is not None
    assert gates_res.structured_content["ok"] is True
    assert gates_res.structured_content["data"]["gate_report"]["passed"] is False

    assert store.list_provenance() == events_before
    if incident_existed_before:
        assert incident_log.read_bytes() == incident_bytes_before
    else:
        assert not incident_log.exists()

    # Now fix, review, approve, compile (archives the version), and run gates again.
    clean = commit_section(store, "sec-intro", "Introduction", _CLEAN_INTRO)
    assert clean.gate_report.passed is True
    verdict = build_review_verdict(inspect_for_review(seq_id), passed=True)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(clean.manuscript.ir_sha256, actor="student")
    compile_deliverables(seq_id)
    assert SequenceStore.open_readonly(seq_id).is_version_archived() is True

    archived_events_before = SequenceStore.open_readonly(seq_id).list_provenance()
    archived_gates = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": seq_id})
    assert archived_gates.is_error is False
    assert archived_gates.structured_content is not None
    assert archived_gates.structured_content["ok"] is True
    assert archived_gates.structured_content["data"]["gate_report"]["passed"] is True
    assert SequenceStore.open_readonly(seq_id).list_provenance() == archived_events_before


def test_compile_deliverables_omits_gate_blockers_from_provenance_json_while_db_retains_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _make_ready_sequence(
        root,
        required_headings=("Introduction", "Equity Analysis"),
    )

    # First commit triggers blockers (missing Equity Analysis + unknown source).
    rev1 = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Congestion pricing reduces inner-city car volume [@S99, p. 1] with enough prose words.",
    )
    assert rev1.gate_report.passed is False

    # Fix section 1 and add section 2 cleanly.
    rev2 = commit_section(store, "sec-intro", "Introduction", _CLEAN_INTRO)
    assert rev2.gate_report.passed is False  # Equity Analysis still missing
    rev3 = commit_section(store, "sec-equity", "Equity Analysis", _CLEAN_EQUITY)
    assert rev3.gate_report.passed is True

    verdict = build_review_verdict(inspect_for_review(seq_id), passed=True)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(rev3.manuscript.ir_sha256, actor="student")

    compiled = compile_deliverables(seq_id)
    prov_payload = json.loads(compiled.provenance_path.read_text(encoding="utf-8"))
    db_events = SequenceStore.open_readonly(seq_id).list_provenance()

    db_blocker_events = [ev for ev in db_events if ev["event_type"] == "gate_blockers"]
    assert len(db_blocker_events) == 2

    public_events = prov_payload["provenance_events"]
    assert all(ev["event_type"] != "gate_blockers" for ev in public_events)
    assert public_events == [ev for ev in db_events if ev["event_type"] != "gate_blockers"]
    assert public_events[-1]["event_type"] == "compiled"
    assert compiled.ai_use_declaration is not None
    assert compiled.ai_use_declaration["review_passed"] is True
