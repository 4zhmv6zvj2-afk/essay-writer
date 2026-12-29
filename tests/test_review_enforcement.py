from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_ui import build_activity_view, build_sources_view
from essay_writer.domain.claim_audit import (
    format_claim_support_note,
    format_two_line_verification_note,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ReviewVerdict,
    RubricRow,
    WordBand,
)
from essay_writer.domain.ir_primitives import (
    VALID_CLAIM_SUPPORT_SEVERITIES,
    VALID_SEVERITIES,
)
from essay_writer.engine.fsm import skip_micro_writing_sheet
from essay_writer.engine.gates import GateReport
from essay_writer.engine.ui_draft import load_draft_state
from essay_writer.engine.ui_sources_scrub import scrub_verdict_dict
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _seed_review_project(
    root: Path,
    *,
    module: str = "REV7100",
    number: int = 1,
    pdf_pages: list[list[str]] | None = None,
    with_rubric: bool = True,
) -> tuple[str, Path, SequenceStore]:
    del root
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    pages = pdf_pages or [
        [
            "12",
            "Urban Congestion Pricing",
            "Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings.",
            "Bus lane speeds rose 14 percent across central corridors after implementation.",
        ]
    ]
    (sources_dir / "smith-2023.pdf").write_bytes(make_standard_pdf(pages))
    store = SequenceStore(seq_id)
    rubric = (
        (
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=50.0,
                top_band_description="Weighs evidence carefully.",
            ),
            RubricRow(
                criterion="Use of evidence",
                weight_percent=50.0,
                top_band_description="Grounds claims accurately in opened sources.",
            ),
        )
        if with_rubric
        else ()
    )
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256="b" * 64 if with_rubric else None,
            genre="essay",
            question="Does urban congestion pricing reduce peak car traffic?",
            word_band=WordBand(min_words=10, max_words=2000, target_words=800),
            cover_spec=CoverSpec(
                required_fields=("Module", "Title"),
                field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
            ),
            required_headings=("Introduction",),
            rubric_criteria=rubric,
            gather_floor=1,
        ),
        actor="student",
    )
    from essay_writer.engine.evidence_verify import verify_and_open_evidence

    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    key_findings=("Peak private car traffic fell 18 percent.",),
                    pages="12",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion pricing reduces inner-zone peak traffic.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Inner-zone peak car traffic fell 18 percent.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    return seq_id, folder, store


def _audit_item(
    section_id: str,
    sentence_id: str,
    *citations: tuple[str, str],
) -> dict[str, Any]:
    return {
        "section_id": section_id,
        "section_heading": "Analysis",
        "sentence_id": sentence_id,
        "sentence_text": f"Sentence {sentence_id}.",
        "has_direct_quote": False,
        "citations": [{"source_id": sid, "support_signal": sig} for sid, sig in citations],
    }


def test_supported_severity_widens_claim_support_note_only() -> None:
    assert VALID_CLAIM_SUPPORT_SEVERITIES == frozenset({"supported", "advisory", "blocker"})
    assert VALID_SEVERITIES == frozenset({"blocker", "advisory"})

    note = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s1",
        source_id="S1",
        essay_claim="Peak car traffic fell 18 percent",
        source_says="Peak private car traffic fell 18 percent in the inner charging zone",
        severity="supported",
    )
    assert note.severity == "supported"

    with pytest.raises(ValueError, match="severity"):
        ClaimSupportNote(
            section_id="sec-1",
            sentence_id="sec-1.p1.s1",
            source_id="S1",
            essay_claim="Claim",
            source_says="Source says",
            severity="invalid",  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="severity"):
        GateFinding(
            code="test-finding",
            severity="supported",  # type: ignore[arg-type]
            gate_group="citation",
            message="Invalid gate severity",
        )


def test_format_claim_support_note_and_two_line_check_for_supported() -> None:
    supported_1 = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s1",
        source_id="S1",
        essay_claim="Peak car traffic fell 18 percent",
        source_says="peak private car traffic fell 18 percent",
        severity="supported",
    )
    supported_2 = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s2",
        source_id="S1",
        essay_claim="Bus lanes sped up by 14 percent",
        source_says="bus lane speeds rose 14 percent",
        severity="supported",
    )
    rendered = format_claim_support_note(supported_1, short_citation="Smith (2023)")
    assert rendered == (
        "Section sec-1 (Smith (2023)): Checked — this sentence matches the opened paper "
        "(peak private car traffic fell 18 percent)."
    )
    assert "but the opened paper says" not in rendered
    assert "change the sentence" not in rendered

    passing_gate = GateReport(
        ir_sha256="c" * 64,
        passed=True,
        blockers=(),
        advisories=(),
        polish_highlights=(),
        word_count=500,
        cited_ids=("S1",),
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing",
                authors=("Smith, J.",),
                year="2023",
            ),
        )
    )
    one_supported = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_1,),
        examiner_summary="Clear and accurate.",
    )
    check_one = format_two_line_verification_note(passing_gate, one_supported, evidence)
    assert check_one["claim_check_passed"] is True
    assert "checked 1 cited sentence without flagging a mismatch" in check_one["claim_check"]

    two_supported = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_1, supported_2),
        examiner_summary="Clear and accurate.",
    )
    check_two = format_two_line_verification_note(passing_gate, two_supported, evidence)
    assert check_two["claim_check_passed"] is True
    assert "checked 2 cited sentences without flagging a mismatch" in check_two["claim_check"]

    advisory = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s2",
        source_id="S1",
        essay_claim="Bus lanes sped up broadly",
        source_says="bus lane speeds rose 14 percent across central corridors",
        suggested_fix="specify central corridors",
        severity="advisory",
    )
    mixed = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_1, advisory),
        examiner_summary="Mostly accurate.",
    )
    check_mixed = format_two_line_verification_note(passing_gate, mixed, evidence)
    assert check_mixed["claim_check_passed"] is True
    assert "1 small precision note" in check_mixed["claim_check"]

    failed_supported = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_1,),
        examiner_summary="Needs structure revision.",
    )
    check_failed = format_two_line_verification_note(passing_gate, failed_supported, evidence)
    assert check_failed["claim_check_passed"] is False
    assert "requested revisions before approval" in check_failed["claim_check"]


def test_required_disposition_targets_priority_dedup_and_cap() -> None:
    from essay_writer.domain.review_enforcement import (
        DETERMINISTIC_REQUIRED_SUPPORT_SIGNALS,
        MAX_REQUIRED_DISPOSITION_TARGETS,
        required_disposition_targets,
    )

    assert DETERMINISTIC_REQUIRED_SUPPORT_SIGNALS == frozenset(
        {"number_mismatch", "no_overlap", "excerpt_unlocated"}
    )
    assert MAX_REQUIRED_DISPOSITION_TARGETS == 12
    assert "weak_overlap" not in DETERMINISTIC_REQUIRED_SUPPORT_SIGNALS

    items = [
        _audit_item("sec-1", "s1", ("S1", "weak_overlap"), ("S2", "grounded")),
        _audit_item("sec-1", "s2", ("S1", "excerpt_unlocated")),
        _audit_item("sec-1", "s3", ("S1", "no_overlap")),
        _audit_item("sec-1", "s4", ("S1", "number_mismatch")),
        _audit_item("sec-1", "s2", ("S1", "number_mismatch")),
        _audit_item("sec-2", "s1", ("S1", "unassessable_no_text")),
        _audit_item("sec-2", "s2", ("S2", "no_overlap")),
    ]
    targets = required_disposition_targets(items)
    assert targets == (
        {
            "section_id": "sec-1",
            "sentence_id": "s2",
            "source_id": "S1",
            "support_signal": "number_mismatch",
        },
        {
            "section_id": "sec-1",
            "sentence_id": "s4",
            "source_id": "S1",
            "support_signal": "number_mismatch",
        },
        {
            "section_id": "sec-1",
            "sentence_id": "s3",
            "source_id": "S1",
            "support_signal": "no_overlap",
        },
        {
            "section_id": "sec-2",
            "sentence_id": "s2",
            "source_id": "S2",
            "support_signal": "no_overlap",
        },
    )

    many_items = (
        [_audit_item("sec-1", f"ex-{i}", ("S1", "excerpt_unlocated")) for i in range(6)]
        + [_audit_item("sec-2", f"no-{i}", ("S1", "no_overlap")) for i in range(6)]
        + [_audit_item("sec-3", f"nm-{i}", ("S1", "number_mismatch")) for i in range(4)]
    )
    capped = required_disposition_targets(many_items)
    assert len(capped) == 12
    assert [t["sentence_id"] for t in capped] == [
        "nm-0",
        "nm-1",
        "nm-2",
        "nm-3",
        "no-0",
        "no-1",
        "no-2",
        "no-3",
        "no-4",
        "no-5",
        "ex-0",
        "ex-1",
    ]


def test_supported_notes_skipped_as_warnings_in_companion_ui_consumers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_review_project(root, module="REV7101", number=1)
    commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Peak car traffic fell 18 percent in the inner zone [@S1, p. 12]. "
                "Bus lane speeds improved across central corridors [@S1, p. 12]."
            ),
        },
    )
    assert commit.is_error is False
    ms = store.load_latest_manuscript()
    assert ms is not None

    supported_note = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s1",
        source_id="S1",
        essay_claim="Peak car traffic fell 18 percent",
        source_says="Peak private car traffic fell 18 percent",
        suggested_fix="Optional phrasing polish",
        severity="supported",
    )
    advisory_note = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s2",
        source_id="S1",
        essay_claim="Bus lane speeds improved broadly",
        source_says="Bus lane speeds rose 14 percent across central corridors",
        suggested_fix="Add 14 percent",
        severity="advisory",
    )
    verdict = ReviewVerdict(
        ir_sha256=ms.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_note, advisory_note),
        examiner_summary="Draft matches S1 with one small precision suggestion.",
    )
    store.save_review_verdict(verdict, actor="reviewer")

    draft_payload = load_draft_state(seq_id).payload
    assert draft_payload.reviewer_note_count == 1
    sent_notes = {s.sentence_id: s.notes for p in draft_payload.paragraphs for s in p.sentences}
    assert sent_notes["sec-1.p1.s1"] == ()
    assert len(sent_notes["sec-1.p1.s2"]) == 1
    assert sent_notes["sec-1.p1.s2"][0].severity == "advisory"

    verdict_only_supported = ReviewVerdict(
        ir_sha256=ms.ir_sha256,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(supported_note,),
        examiner_summary="Draft matches S1.",
    )
    evidence = store.load_evidence()
    assert evidence is not None
    sources_view = build_sources_view(
        active_essay_id=seq_id,
        evidence=evidence.to_dict(),
        manuscript=ms.to_dict(),
        review_verdict=verdict_only_supported.to_dict(),
    )
    s1_card = next(c for c in sources_view.sources if c.source_id == "S1")
    assert s1_card.review_notes == ()
    assert s1_card.verification_status == "reviewed_supported"

    scrubbed = scrub_verdict_dict(verdict_only_supported.to_dict())
    assert scrubbed["claim_support_notes"][0]["severity"] == "supported"

    activity = build_activity_view(
        latest_ir_sha256=ms.ir_sha256,
        review_verdicts=[verdict_only_supported.to_dict()],
        provenance_events=[
            {
                "id": 1,
                "kind": "review_verdict_recorded",
                "actor": "reviewer",
                "created_at": "2026-12-29T00:00:00+00:00",
                "payload": {"passed": True, "ir_sha256": ms.ir_sha256},
            }
        ],
    )
    claim_checks = [cc for ev in activity.events for cc in ev.claim_checks]
    assert len(claim_checks) == 1
    assert claim_checks[0].status_label == "Supported"


def test_mcp_record_verdict_enforces_summary_rubric_and_capped_dispositions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_review_project(root, module="REV7102", number=1)

    commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Peak car traffic fell 42 percent in the inner zone [@S1, p. 12].",
        },
    )
    assert commit.is_error is False

    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected.is_error is False
    assert inspected.structured_content is not None
    idata = inspected.structured_content["data"]
    ir_sha = idata["ir_sha256"]
    assert "required_disposition_targets" in idata
    assert idata["required_disposition_targets"] == [
        {
            "section_id": "sec-1",
            "sentence_id": "sec-1.p1.s1",
            "source_id": "S1",
            "support_signal": "number_mismatch",
        }
    ]
    for forbidden_key in ("token", "inspect_token", "nonce", "review_token"):
        assert forbidden_key not in idata

    for requested_passed in (True, False):
        blank_res = dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": ir_sha,
                "passed": requested_passed,
                "examiner_summary": "   ",
            },
        )
        assert blank_res.is_error is True
        assert blank_res.structured_content is not None
        assert blank_res.structured_content["error_code"] == "invalid-input"
        assert "examiner_summary" in blank_res.structured_content["summary"]
        assert store.load_latest_review_verdict() is None

    stale_res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": "0" * 64,
            "passed": True,
            "examiner_summary": "",
        },
    )
    assert stale_res.is_error is True
    assert stale_res.structured_content is not None
    assert stale_res.structured_content["error_code"] == "review-stale-draft"
    assert store.load_latest_review_verdict() is None

    missing_both = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": True,
            "examiner_summary": "Qualitative review summary addressing the draft.",
        },
    )
    assert missing_both.is_error is True
    assert missing_both.structured_content is not None
    assert missing_both.structured_content["error_code"] == "invalid-input"
    msg_both = missing_both.structured_content["summary"]
    assert "Critical evaluation" in msg_both
    assert "Use of evidence" in msg_both
    assert "sec-1" in msg_both
    assert "sec-1.p1.s1" in msg_both
    assert "@S1" in msg_both
    assert "number_mismatch" in msg_both
    assert store.load_latest_review_verdict() is None

    missing_disp = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": True,
            "rubric_rows": [
                {"criterion": "  critical evaluation ", "feedback": "Balanced framing."},
                {"criterion": "Use of evidence", "feedback": "Needs numeric correction."},
            ],
            "examiner_summary": "Qualitative review summary addressing both criteria.",
        },
    )
    assert missing_disp.is_error is True
    assert missing_disp.structured_content is not None
    assert missing_disp.structured_content["error_code"] == "invalid-input"
    assert "Critical evaluation" not in missing_disp.structured_content["summary"]
    assert "sec-1.p1.s1" in missing_disp.structured_content["summary"]
    assert store.load_latest_review_verdict() is None

    missing_rubric = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": True,
            "rubric_rows": [
                {"criterion": "Critical evaluation", "feedback": "Balanced framing."},
            ],
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "sentence_id": "sec-1.p1.s1",
                    "source_id": "S1",
                    "essay_claim": "traffic fell 42 percent",
                    "source_says": "traffic fell 18 percent",
                    "severity": "supported",
                }
            ],
            "examiner_summary": "Qualitative review summary.",
        },
    )
    assert missing_rubric.is_error is True
    assert missing_rubric.structured_content is not None
    assert missing_rubric.structured_content["error_code"] == "invalid-input"
    assert "Use of evidence" in missing_rubric.structured_content["summary"]
    assert "sec-1.p1.s1" not in missing_rubric.structured_content["summary"]
    assert store.load_latest_review_verdict() is None

    fail_ok = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": False,
            "examiner_summary": "Needs revision: check the percentage in Section 1.",
        },
    )
    assert fail_ok.is_error is False
    assert fail_ok.structured_content is not None
    assert fail_ok.structured_content["data"]["verdict"]["passed"] is False

    pass_ok = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": True,
            "rubric_rows": [
                {"criterion": "  critical evaluation ", "feedback": "Weighs evidence well."},
                {"criterion": "Use of evidence", "feedback": "Checked against S1."},
            ],
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "sentence_id": "sec-1.p1.s1",
                    "source_id": "S1",
                    "essay_claim": "traffic fell 42 percent",
                    "source_says": "traffic fell 18 percent",
                    "severity": "supported",
                }
            ],
            "examiner_summary": "Qualitative review passed across both saved rubric criteria.",
        },
    )
    assert pass_ok.is_error is False
    assert pass_ok.structured_content is not None
    pdata = pass_ok.structured_content["data"]
    assert pdata["verdict"]["passed"] is True
    assert pdata["blocked_by_required_checks"] is False
    assert pdata["two_line_check"]["claim_check_passed"] is True
    assert "checked 1 cited sentence" in pdata["two_line_check"]["claim_check"]
    assert (
        "Checked — this sentence matches the opened paper"
        in (pdata["claim_support_notes"][0]["plain_english"])
    )


def test_weak_overlap_does_not_require_disposition_and_schema_advertises_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, _store = _seed_review_project(
        root, module="REV7103", number=1, with_rubric=False
    )
    commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Traffic patterns reshaped municipal mobility governance and commuter "
                "satisfaction broadly [@S1, p. 12]."
            ),
        },
    )
    assert commit.is_error is False
    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected.is_error is False
    assert inspected.structured_content is not None
    idata = inspected.structured_content["data"]
    signals = [
        c["support_signal"]
        for item in idata["review_context"]["claim_audit_items"]
        for c in item["citations"]
    ]
    assert "weak_overlap" in signals
    assert idata["required_disposition_targets"] == []

    res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": idata["ir_sha256"],
            "passed": True,
            "examiner_summary": "The sentence stays broadly consistent with the opened paper.",
        },
    )
    assert res.is_error is False

    raw_schema = json.loads(
        files("essay_writer.runtime").joinpath("mcp_schemas.json").read_text(encoding="utf-8")
    )
    review_tool = next(t for t in raw_schema["reviewer_tools"] if t["name"] == "essay_review")
    enum_vals = review_tool["input_schema"]["properties"]["claim_support_notes"]["items"][
        "properties"
    ]["severity"]["enum"]
    assert enum_vals == ["supported", "blocker", "advisory"]
