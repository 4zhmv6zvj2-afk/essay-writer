"""Unit tests for the pure zero-I/O Progress & Review activity view-model."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

_BANNED_TERMS = (
    "ir_sha256",
    "sequence.db",
    "?mode=ro",
    "read-only DB",
    "pending_tx",
    "MCP",
    "stdio",
    "RevisionTicket",
    "ClaimSupportNote",
    "ManuscriptIR",
    "provenance",
    "plan_audit",
    "claim_audit",
    "discovery_rerank",
    "multimodal",
    "rerank",
    "verdict",
    "heuristic",
    "fallback",
    "cache",
    "sentence_id",
    "claim_id",
    "actor",
    "assistant",
)

_HEX_MIXED_RE = re.compile(
    r"(?<![0-9A-Za-z])(?=[0-9a-fA-F]{8,}(?![0-9A-Za-z]))"
    r"(?=[0-9a-fA-F]*[0-9])(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,}(?![0-9A-Za-z])"
)
_HEX_LONG_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])")


def _assert_no_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise AssertionError(f"Unexpected float at {path}: {value!r}")
    if isinstance(value, dict):
        for k, v in value.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{idx}]")


def _iter_strings(value: Any, path: str = "$") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(value, str):
        out.append((path, value))
    elif isinstance(value, dict):
        for k, v in value.items():
            out.extend(_iter_strings(v, f"{path}.{k}"))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            out.extend(_iter_strings(item, f"{path}[{idx}]"))
    return out


def _assert_no_jargon_or_hashes(payload_dict: dict[str, Any]) -> None:
    for path, text in _iter_strings(payload_dict):
        if path.endswith(".file_uri"):
            continue
        lower = text.lower()
        for term in _BANNED_TERMS:
            if term in ("actor", "assistant", "MCP", "stdio", "provenance"):
                assert not re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE), (
                    f"Banned term {term!r} leaked at {path}: {text!r}"
                )
            else:
                assert term.lower() not in lower, f"Banned term {term!r} leaked at {path}: {text!r}"
        assert not _HEX_LONG_RE.search(text), f"Long hex hash leaked at {path}: {text!r}"
        assert not _HEX_MIXED_RE.search(text), f"Hex hash leaked at {path}: {text!r}"
        for ch in text:
            code = ord(ch)
            assert code > 0x1F and code != 0x7F and not (0x80 <= code <= 0x9F), (
                f"Control char leaked at {path}: {text!r}"
            )
            assert ch not in {
                "\u061c",
                "\u200e",
                "\u200f",
                "\u202a",
                "\u202b",
                "\u202c",
                "\u202d",
                "\u202e",
                "\u2066",
                "\u2067",
                "\u2068",
                "\u2069",
            }, f"BiDi char leaked at {path}: {text!r}"


def _sample_section(section_id: str, heading: str, text: str) -> dict[str, Any]:
    return {
        "section_id": section_id,
        "heading": heading,
        "heading_locked_by_outline": True,
        "paragraphs": [
            [
                {
                    "sentence_id": f"{section_id}-s1",
                    "text": text,
                    "origin": "assistant",
                    "locked_citations": [],
                }
            ]
        ],
        "visuals": [],
    }


def test_build_activity_view_empty_and_early_states() -> None:
    from essay_ui import build_activity_view

    empty = build_activity_view()
    empty_dict = empty.to_dict()
    assert empty.schema_version == 1
    assert empty.ui_language == "en"
    assert build_activity_view(ui_language="yue").ui_language == "zh-HK"
    assert build_activity_view(ui_language="zh-HK").ui_language == "zh-HK"
    assert build_activity_view(ui_language="zh-CN").ui_language == "zh-CN"
    assert build_activity_view(ui_language="\x85zh-HK\x9f").ui_language == "zh-HK"
    assert build_activity_view(ui_language="zh\t-HK").ui_language == "en"
    assert build_activity_view(ui_language="zh-HK" + " " * 252).ui_language == "en"
    assert build_activity_view(ui_language="fr").ui_language == "en"
    assert [r.role_id for r in empty.roles] == ["you", "writer", "fact_check", "reviewer"]
    assert [e.edge_id for e in empty.flow_edges] == [
        "you_to_writer",
        "writer_to_fact_check",
        "fact_check_to_reviewer",
        "reviewer_to_writer",
        "reviewer_to_final",
    ]
    assert empty.events == ()
    assert empty.empty_reason is not None
    assert empty.latest_draft_number is None
    assert empty.review_round_count == 0
    assert empty.readiness.is_ready is False
    _assert_no_floats(empty_dict)
    _assert_no_jargon_or_hashes(empty_dict)
    assert json.loads(json.dumps(empty_dict)) == empty_dict

    planned = build_activity_view(
        phase="EVIDENCE_GRAPH",
        plan_approved=True,
        provenance_events=[
            {
                "event_type": "plan_approved",
                "actor": "student",
                "summary": "Student approved the plan",
                "details": {"plan_approved_sha256": "1a2b3c4d5e6f7890" * 4},
                "created_at": "2026-01-01T09:00:00+00:00",
            },
            {
                "event_type": "pending_tx_saved",
                "actor": "system",
                "summary": "Saved pending_tx tx123",
                "details": {},
                "created_at": "2026-01-01T09:01:00+00:00",
            },
            {
                "event_type": "profile_saved",
                "actor": "system",
                "summary": "Saved profile",
                "details": {},
                "created_at": "2026-01-01T09:02:00+00:00",
            },
            {
                "event_type": "profile_cleared",
                "actor": "student",
                "summary": "Cleared profile",
                "details": {},
                "created_at": "2026-01-01T09:02:30+00:00",
            },
            {
                "event_type": "version_archived",
                "actor": "system",
                "summary": "Archived",
                "details": {},
                "created_at": "2026-01-01T09:03:00+00:00",
            },
        ],
    )
    assert len(planned.events) == 1
    assert planned.events[0].title == "You approved the essay plan"
    assert planned.events[0].sender_role == "you"
    assert planned.events[0].recipient_role == "writer"
    edges = {e.edge_id: e for e in planned.flow_edges}
    assert edges["you_to_writer"].active is True
    assert edges["you_to_writer"].label == "Plan approved"
    _assert_no_floats(planned.to_dict())
    _assert_no_jargon_or_hashes(planned.to_dict())


def test_build_activity_view_full_multi_round_lifecycle() -> None:
    from essay_ui import build_activity_view

    sha_v1 = "1111aaaa" * 8
    sha_v2 = "2222bbbb" * 8

    revisions = [
        {
            "revision": 1,
            "ir_sha256": sha_v1,
            "created_at": "2026-01-02T10:00:00+00:00",
            "sections": [
                _sample_section("sec-1", "Introduction", "Initial intro text."),
                _sample_section("sec-2", "Analysis", "Initial analysis text."),
            ],
            "student_revision_log": [],
        },
        {
            "revision": 2,
            "ir_sha256": sha_v2,
            "created_at": "2026-01-02T12:00:00+00:00",
            "sections": [
                _sample_section("sec-1", "Introduction", "Initial intro text."),
                _sample_section("sec-2", "Analysis", "Expanded analysis with counter-evidence."),
            ],
            "student_revision_log": [],
        },
    ]

    verdicts = [
        {
            "ir_sha256": sha_v1,
            "passed": False,
            "created_at": "2026-01-02T11:00:00+00:00",
            "examiner_summary": "Needs stronger counter-evidence in Analysis.",
            "rubric_rows": [
                {
                    "criterion": "Critical analysis",
                    "weight_percent": 40.5,
                    "top_band_description": "Strong synthesis.",
                }
            ],
            "revision_tickets": [
                {
                    "ticket_id": "T1",
                    "section_id": "sec-2",
                    "sentence_id": "sec-2-s1",
                    "reason": "Add counter-evidence to balance the claim.",
                    "excerpt": "Initial analysis text.",
                    "suggested_action": "Include a contrasting study.",
                    "status": "open",
                }
            ],
            "craft_findings": [
                {
                    "code": "citation-overclaim",
                    "severity": "blocker",
                    "gate_group": "citation",
                    "message": "Tone down universal claim in Introduction.",
                    "section_id": "sec-1",
                    "sentence_id": "sec-1-s1",
                    "excerpt": "Initial intro text.",
                    "remediation": "Narrow the claim to urban districts.",
                }
            ],
            "claim_support_notes": [
                {
                    "section_id": "sec-2",
                    "sentence_id": "sec-2-s1",
                    "source_id": "S1",
                    "essay_claim": "Policy eliminates all delays.",
                    "source_says": "Delays fell by twelve percent during peak hours.",
                    "suggested_fix": "State the twelve percent reduction.",
                    "severity": "blocker",
                }
            ],
        },
        {
            "ir_sha256": sha_v2,
            "passed": True,
            "created_at": "2026-01-02T13:00:00+00:00",
            "examiner_summary": "Clear, balanced, and grounded in verified PDFs.",
            "rubric_rows": [
                {
                    "criterion": "Critical analysis",
                    "weight_percent": 40.5,
                    "top_band_description": "Strong synthesis.",
                }
            ],
            "revision_tickets": [],
            "craft_findings": [],
            "claim_support_notes": [
                {
                    "section_id": "sec-2",
                    "sentence_id": "sec-2-s1",
                    "source_id": "S1",
                    "essay_claim": "Delays fell by twelve percent.",
                    "source_says": "Peak congestion dropped by twelve percent.",
                    "suggested_fix": "",
                    "severity": "advisory",
                }
            ],
        },
    ]

    prov = [
        {
            "event_type": "plan_approved",
            "actor": "student",
            "summary": "Student approved the essay plan",
            "details": {},
            "created_at": "2026-01-02T09:00:00+00:00",
        },
        {
            "event_type": "manuscript_saved",
            "actor": "assistant",
            "summary": "Saved revision 1",
            "details": {"revision": 1, "ir_sha256": sha_v1},
            "created_at": "2026-01-02T10:00:00+00:00",
        },
        {
            "event_type": "gate_blockers",
            "actor": "system",
            "summary": "1 gate blocker(s) on revision 1",
            "details": {
                "revision": 1,
                "ir_sha256": sha_v1,
                "blocker_codes": ["citation-quote-not-in-source"],
                "blocker_code_counts": {"citation-quote-not-in-source": 1},
            },
            "created_at": "2026-01-02T10:15:00+00:00",
        },
        {
            "event_type": "review_verdict_saved",
            "actor": "reviewer",
            "summary": "Recorded review verdict (FAIL)",
            "details": {"ir_sha256": sha_v1, "passed": False},
            "created_at": "2026-01-02T11:00:00+00:00",
        },
        {
            "event_type": "manuscript_saved",
            "actor": "assistant",
            "summary": "Saved revision 2",
            "details": {"revision": 2, "ir_sha256": sha_v2},
            "created_at": "2026-01-02T12:00:00+00:00",
        },
        {
            "event_type": "review_verdict_saved",
            "actor": "reviewer",
            "summary": "Recorded review verdict (PASS)",
            "details": {"ir_sha256": sha_v2, "passed": True},
            "created_at": "2026-01-02T13:00:00+00:00",
        },
        {
            "event_type": "draft_approved_for_compile",
            "actor": "student",
            "summary": "Student approved final draft",
            "details": {"ir_sha256": sha_v2, "revision": 2},
            "created_at": "2026-01-02T14:00:00+00:00",
        },
        {
            "event_type": "compiled",
            "actor": "system",
            "summary": "Compiled final deliverables for URB7010-1",
            "details": {"ir_sha256": sha_v2, "docx_file": "URB7010-1-final.docx"},
            "created_at": "2026-01-02T14:30:00+00:00",
        },
    ]

    payload = build_activity_view(
        phase="COMPLETE",
        latest_ir_sha256=sha_v2,
        revisions=revisions,
        review_verdicts=verdicts,
        provenance_events=prov,
        plan_approved=True,
        draft_approved=True,
        is_compiled=True,
        deliverables=[
            {
                "key": "docx_path",
                "label": "Final essay (.docx)",
                "filename": "URB7010-1-final.docx",
                "file_uri": "file:///Users/student/Essays/URB7010-1-final.docx",
            }
        ],
    )

    data = payload.to_dict()
    _assert_no_floats(data)
    _assert_no_jargon_or_hashes(data)

    assert payload.latest_draft_number == 2
    assert payload.review_round_count == 2
    assert payload.readiness.is_ready is True
    assert payload.readiness.deliverables[0].filename == "URB7010-1-final.docx"
    assert (
        payload.readiness.deliverables[0].file_uri
        == "file:///Users/student/Essays/URB7010-1-final.docx"
    )

    draft_events = [e for e in payload.events if e.kind == "draft_saved"]
    assert draft_events[0].title == "Draft 1 saved"
    assert draft_events[1].title == "Draft 2 saved — updated Analysis"
    assert draft_events[1].updated_sections == ("Analysis",)

    # Fact Check issues translated to plain English (no raw hyphenated code)
    fc_issues = [e for e in payload.events if e.kind == "fact_check_issues"]
    assert len(fc_issues) == 1
    assert "citation-quote-not-in-source" not in " ".join(fc_issues[0].fact_check_items)
    assert fc_issues[0].fact_check_items

    # Synthesized Fact Check passed step for reviewed Draft 2 (no unresolved blockers)
    fc_passed = [e for e in payload.events if e.kind == "fact_check_passed"]
    assert len(fc_passed) >= 1
    assert fc_passed[0].sender_role == "fact_check"
    assert fc_passed[0].recipient_role == "reviewer"

    # Round 1 is outdated, asks for 2 changes (1 ticket + 1 uncovered blocker craft finding)
    rounds = [e for e in payload.events if e.kind == "review_round"]
    assert len(rounds) == 2
    r1, r2 = rounds
    assert r1.review_round == 1
    assert r1.draft_is_current is False
    assert r1.draft_match_label == "Updated since this check"
    assert r1.sender_role == "reviewer"
    assert r1.recipient_role == "writer"
    assert len(r1.requested_changes) == 2
    assert r1.requested_changes[0].section_label == "Analysis"
    assert r1.requested_changes[1].section_label == "Introduction"
    assert r1.claim_checks[0].status_label == "Needs revision"

    # Round 2 is current and approved
    assert r2.review_round == 2
    assert r2.draft_is_current is True
    assert r2.draft_match_label == "Checked against your latest draft ✓"
    assert r2.sender_role == "reviewer"
    assert r2.recipient_role == "final"
    assert r2.status_label == "Approved ✓"
    assert r2.claim_checks[0].status_label == "Supported"

    edges = {e.edge_id: e for e in payload.flow_edges}
    assert edges["you_to_writer"].active is True
    assert edges["writer_to_fact_check"].active is True
    assert edges["writer_to_fact_check"].label == "Draft 2"
    assert edges["fact_check_to_reviewer"].active is True
    assert edges["fact_check_to_reviewer"].label == "Facts checked ✓"
    assert edges["reviewer_to_writer"].active is True
    assert edges["reviewer_to_writer"].label == "2 changes requested"
    assert edges["reviewer_to_final"].active is True
    assert edges["reviewer_to_final"].label == "Final Word ready ✓"


def test_build_activity_view_sanitizes_jargon_and_hashes_from_dirty_inputs() -> None:
    from essay_ui import build_activity_view

    dirty_sha = "deadbeef12345678" * 4
    dirty_text = (
        "Check ir_sha256 deadbeef12345678 in sequence.db (?mode=ro, read-only DB) "
        "pending_tx_saved via MCP stdio RevisionTicket ClaimSupportNote ManuscriptIR "
        "provenance actor assistant \u202e\x07 "
        "with a3f19b2c and " + "abcdef0123456789" * 2
    )
    payload = build_activity_view(
        phase="VERIFY_AND_REVISE",
        latest_ir_sha256=dirty_sha,
        revisions=[
            {
                "revision": 1,
                "ir_sha256": dirty_sha,
                "sections": [_sample_section("sec-1", "Summary", "Text")],
            }
        ],
        review_verdicts=[
            {
                "ir_sha256": dirty_sha,
                "passed": False,
                "examiner_summary": dirty_text,
                "revision_tickets": [
                    {
                        "ticket_id": "T1",
                        "section_id": "sec-1",
                        "reason": dirty_text,
                        "excerpt": "Excerpt " + dirty_text,
                        "suggested_action": "Fix " + dirty_text,
                        "status": "open",
                    }
                ],
                "craft_findings": [],
                "claim_support_notes": [
                    {
                        "section_id": "sec-1",
                        "source_id": "S1",
                        "essay_claim": dirty_text,
                        "source_says": dirty_text,
                        "suggested_fix": dirty_text,
                        "severity": "blocker",
                    }
                ],
            }
        ],
        provenance_events=[
            {
                "event_type": "plan_approved",
                "actor": "student",
                "summary": dirty_text,
                "details": {},
                "created_at": "2026-01-03T10:00:00+00:00",
            },
            {
                "event_type": "manuscript_saved",
                "actor": "assistant",
                "summary": dirty_text,
                "details": {"revision": 1, "ir_sha256": dirty_sha},
                "created_at": "2026-01-03T10:05:00+00:00",
            },
        ],
        deliverables=[
            {
                "key": "docx_path",
                "label": "Final essay (.docx)",
                "filename": "URB7010-1-final.docx",
                "file_uri": "file:///Users/student/URB7010-1-final.docx",
            }
        ],
        is_compiled=True,
    )

    data = payload.to_dict()
    _assert_no_floats(data)
    _assert_no_jargon_or_hashes(data)
    # Normal words & .docx filename remain intact.
    assert payload.readiness.deliverables[0].filename == "URB7010-1-final.docx"
    # "factor" must not be mangled when scrubbing standalone "actor".
    clean = build_activity_view(
        review_verdicts=[
            {
                "ir_sha256": "a" * 64,
                "passed": True,
                "examiner_summary": "A key factor in this contractor study.",
                "revision_tickets": [],
                "craft_findings": [],
                "claim_support_notes": [],
            }
        ]
    )
    round_ev = next(e for e in clean.events if e.kind == "review_round")
    assert round_ev.examiner_summary == "A key factor in this contractor study."


@pytest.mark.parametrize(
    "bad_uri",
    [
        "https://example.com/essay.docx",
        "javascript:alert(1)",
        "file:///Users/student/a.docx\nfile:///evil",
        "file:///Users/student/a.docx\x00.docx",
        "file://",
        "file://attacker.example/share/a.docx",
        "file://localhost/tmp/a.docx",
        "file:///",
        "file:///a/../b.docx",
        "file:///a/%2e%2e/b.docx",
        "file:///a/%00.docx",
        "file:///a/%ZZ.docx",
        "file:///Users/student/a.pdf",
        "file:///Users/student/a\x7f.docx",
        "file:///Users/student/a\u202e.docx",
        "file:///Users/student/a.docx?x=1",
        "file:///Users/student/a.docx#top",
        "file:///Users/student/.docx",
        "file:///Users/student/a\\b.docx",
        "file:///Users/student/.hidden/a.docx",
        "file:///Users/student/sub/.secret.docx",
        "file:////Users/student/a.docx",
        "file:///Users/student/a%2520b.docx",
        "file:///Users/student/a.docx%20",
        "file:///Users/student/a.docx ",
    ],
)
def test_build_activity_view_rejects_invalid_docx_file_uris(bad_uri: str) -> None:
    from essay_ui import build_activity_view

    payload = build_activity_view(
        is_compiled=True,
        deliverables=[
            {
                "key": "docx_path",
                "label": "Final essay (.docx)",
                "filename": "URB7010-1-final.docx",
                "file_uri": bad_uri,
            }
        ],
    )
    assert payload.readiness.deliverables[0].file_uri is None


def test_fact_check_latest_status_and_chronological_edge_ids() -> None:
    from essay_ui import build_activity_view

    sha1 = "1111aaaa" * 8
    sha2 = "2222bbbb" * 8
    payload = build_activity_view(
        phase="VERIFY_AND_REVISE",
        latest_ir_sha256=sha2,
        revisions=[
            {
                "revision": 1,
                "ir_sha256": sha1,
                "sections": [_sample_section("sec-1", "Intro", "A")],
            },
            {
                "revision": 2,
                "ir_sha256": sha2,
                "sections": [_sample_section("sec-1", "Intro", "B")],
            },
        ],
        review_verdicts=[
            {
                "ir_sha256": sha1,
                "passed": True,
                "created_at": "2026-01-02T10:30:00+00:00",
                "examiner_summary": "Draft 1 approved.",
                "revision_tickets": [],
                "craft_findings": [],
                "claim_support_notes": [],
            }
        ],
        provenance_events=[
            {
                "event_type": "manuscript_saved",
                "details": {"revision": 1, "ir_sha256": sha1},
                "created_at": "2026-01-02T10:00:00+00:00",
            },
            {
                "event_type": "review_verdict_saved",
                "details": {"ir_sha256": sha1, "passed": True},
                "created_at": "2026-01-02T10:30:00+00:00",
            },
            {
                "event_type": "manuscript_saved",
                "details": {"revision": 2, "ir_sha256": sha2},
                "created_at": "2026-01-02T11:00:00+00:00",
            },
            {
                "event_type": "gate_blockers",
                "details": {
                    "revision": 2,
                    "ir_sha256": sha2,
                    "blocker_codes": ["citation-quote-not-in-source"],
                },
                "created_at": "2026-01-02T11:05:00+00:00",
            },
        ],
    )
    roles = {r.role_id: r for r in payload.roles}
    edges = {e.edge_id: e for e in payload.flow_edges}
    assert roles["fact_check"].status_label == "Issues found"
    assert roles["fact_check"].tone == "warn"
    assert edges["fact_check_to_reviewer"].label == "Fixes needed"
    assert edges["fact_check_to_reviewer"].tone == "warn"

    # event_ids must follow strict timeline order so the latest event is last.
    order = {ev.event_id: idx for idx, ev in enumerate(payload.events)}
    for edge in payload.flow_edges:
        positions = [order[eid] for eid in edge.event_ids]
        assert positions == sorted(positions), edge.edge_id
    latest_fc_id = edges["fact_check_to_reviewer"].event_ids[-1]
    latest_fc_ev = next(ev for ev in payload.events if ev.event_id == latest_fc_id)
    assert latest_fc_ev.kind == "fact_check_issues"


def test_stale_historical_approvals_do_not_override_current_flags() -> None:
    from essay_ui import build_activity_view

    payload = build_activity_view(
        phase="EVIDENCE_GRAPH",
        plan_approved=False,
        draft_approved=False,
        provenance_events=[
            {
                "event_type": "plan_approved",
                "summary": "Approved earlier plan",
                "details": {},
                "created_at": "2026-01-01T09:00:00+00:00",
            },
            {
                "event_type": "draft_approved_for_compile",
                "summary": "Approved earlier draft",
                "details": {},
                "created_at": "2026-01-01T10:00:00+00:00",
            },
        ],
    )
    roles = {r.role_id: r for r in payload.roles}
    edges = {e.edge_id: e for e in payload.flow_edges}
    assert roles["you"].status_label not in ("Plan approved", "Draft approved")
    assert roles["you"].tone != "ok"
    assert edges["you_to_writer"].label != "Plan approved"
    assert edges["you_to_writer"].tone != "ok"
    # Historical approval events stay visible in the timeline.
    assert [e.kind for e in payload.events] == ["plan_approved", "draft_approved"]


def test_unmatched_verdict_sha_never_consumes_unrelated_verdict() -> None:
    from essay_ui import build_activity_view

    # Simulate 45 revisions/verdicts truncated to tail (40 verdicts, 40 revisions, 200 events).
    all_shas = [f"{i:08x}" * 8 for i in range(1, 46)]
    revisions = [
        {"revision": i, "ir_sha256": sha, "sections": [_sample_section("sec-1", "Intro", f"v{i}")]}
        for i, sha in enumerate(all_shas[-40:], start=6)
    ]
    verdicts = [
        {
            "ir_sha256": sha,
            "passed": False,
            "created_at": f"2026-01-02T10:{i:02d}:00+00:00",
            "examiner_summary": f"Feedback for revision {i}",
            "revision_tickets": [],
            "craft_findings": [],
            "claim_support_notes": [],
        }
        for i, sha in enumerate(all_shas[-40:], start=6)
    ]
    prov = [
        {
            "event_type": "review_verdict_saved",
            "details": {"ir_sha256": all_shas[0], "passed": False},
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "event_type": "review_verdict_saved",
            "details": {"ir_sha256": all_shas[-1], "passed": False},
            "created_at": "2026-01-02T11:00:00+00:00",
        },
    ]
    payload = build_activity_view(
        phase="VERIFY_AND_REVISE",
        latest_ir_sha256=all_shas[-1],
        revisions=revisions,
        review_verdicts=verdicts,
        provenance_events=prov,
    )
    rounds = [e for e in payload.events if e.kind == "review_round"]
    assert len(rounds) == 40
    # all_shas[0] (missing from capped tail) must NEVER bind to an unrelated verdict (rev 6),
    # so no round carries its timestamp and revision 45 remains paired to the current draft.
    assert all(r.timestamp != "2026-01-01T00:00:00+00:00" for r in rounds)
    assert any(
        r.examiner_summary == "Feedback for revision 45" and r.draft_is_current for r in rounds
    )
    assert rounds[0].examiner_summary == "Feedback for revision 45"
    assert rounds[0].draft_is_current is True


def test_outdated_pass_mixed_provenance_verdict_only_and_section_label() -> None:
    from essay_ui import build_activity_view
    from essay_ui.activity_model import _prettify_section_id

    assert _prettify_section_id("sec-1") == "Section 1"
    assert _prettify_section_id("sec_12") == "Section 12"

    # Mixed provenance: rev 1 has manuscript_saved, rev 2 does not.
    sha1 = "aaaa1111" * 8
    sha2 = "bbbb2222" * 8
    mixed = build_activity_view(
        phase="VERIFY_AND_REVISE",
        latest_ir_sha256=sha2,
        revisions=[
            {
                "revision": 1,
                "ir_sha256": sha1,
                "sections": [_sample_section("sec-1", "Intro", "v1")],
            },
            {
                "revision": 2,
                "ir_sha256": sha2,
                "sections": [_sample_section("sec-1", "Intro", "v2")],
            },
        ],
        review_verdicts=[
            {
                "ir_sha256": sha1,
                "passed": True,
                "examiner_summary": "Passed earlier draft.",
                "revision_tickets": [],
                "craft_findings": [],
                "claim_support_notes": [],
            }
        ],
        provenance_events=[
            {
                "event_type": "manuscript_saved",
                "details": {"revision": 1, "ir_sha256": sha1},
                "created_at": "2026-01-02T10:00:00+00:00",
            },
        ],
    )
    draft_titles = [e.title for e in mixed.events if e.kind == "draft_saved"]
    assert any("Draft 1" in t for t in draft_titles)
    assert any("Draft 2" in t for t in draft_titles)
    r1 = next(e for e in mixed.events if e.kind == "review_round")
    assert r1.draft_is_current is False
    assert r1.status_label == "Approved (earlier draft)"

    # Verdict-only payload (no revisions, no provenance).
    verdict_only = build_activity_view(
        review_verdicts=[
            {
                "ir_sha256": sha1,
                "passed": False,
                "examiner_summary": "Needs work.",
                "revision_tickets": [],
                "craft_findings": [],
                "claim_support_notes": [],
            }
        ]
    )
    assert verdict_only.readiness.status_label != "Not started"


def test_sanitize_student_text_is_linear_on_adversarial_inputs() -> None:
    import time

    from essay_ui.activity_model import _sanitize_student_text

    evil = ("a" * 50000) + "_sha256" + ("(" + " " * 20000) + "b" * 50000
    t0 = time.process_time()
    out = _sanitize_student_text(evil, max_chars=200)
    elapsed = time.process_time() - t0
    assert elapsed < 2.0
    assert len(out) <= 200
    # Normal words containing "_sha256" still get scrubbed safely without ReDoS.
    assert "ir_sha256" not in _sanitize_student_text("ir_sha256 abc")
    assert "contract_sha256" not in _sanitize_student_text("contract_sha256 abc")
    assert "alpha_beta_sha256" not in _sanitize_student_text("alpha_beta_sha256 abc")


def test_build_activity_view_decision_checks_mapping_bounds_and_no_jargon() -> None:
    from essay_ui import (
        DecisionCheckPill,
        DecisionChecksSummary,
        DecisionCheckStageSummary,
        build_activity_view,
    )

    payload = build_activity_view(
        decision_checks={
            "papers_ranked": 24,
            "used_local_backup": True,
            "verified_pdf_count": 3,
            "cited_count": 2,
            "quote_count": 5,
            "missing_pdf_count": 1,
            "retracted_count": 0,
            "plan_check": {
                "items": [
                    {
                        "label": "supports_claim",
                        "source_label": "Smith (2024)",
                        "claim_text": "plan_audit supports claim_id C1 via cache",
                        "source_quote": "Peak delays fell by 12%.",
                        "section_label": "Introduction",
                    },
                    {
                        "label": "weak_or_tangential",
                        "source_label": "Jones (2023)",
                        "claim_text": "Partial coverage heuristic fallback.",
                        "source_quote": "Some delays eased.",
                        "section_label": "Analysis",
                    },
                    {
                        "label": "not_addressed",
                        "source_label": "Lee (2022)",
                        "claim_text": "Not covered in paper.",
                        "source_quote": "",
                        "section_label": "Analysis",
                    },
                    {
                        "label": "contradicts_claim",
                        "source_label": "Patel (2021)",
                        "claim_text": "Contradictory claim.",
                        "source_quote": "Delays increased.",
                        "section_label": "Analysis",
                    },
                ]
            },
            "claim_check": {
                "items": [
                    {
                        "verdict": "supported",
                        "source_label": "Smith (2024)",
                        "claim_text": "Supported claim.",
                        "source_quote": "Quote 1.",
                    },
                    {
                        "verdict": "overclaims",
                        "source_label": "Smith (2024)",
                        "claim_text": "Overclaim verdict from claim_audit_text.",
                        "source_quote": "Quote 2.",
                    },
                    {
                        "verdict": "contradicted",
                        "source_label": "Patel (2021)",
                        "claim_text": "Contradicted claim.",
                        "source_quote": "Quote 3.",
                    },
                    {
                        "verdict": "not_addressed",
                        "source_label": "Lee (2022)",
                        "claim_text": "Not covered claim.",
                        "source_quote": "Quote 4.",
                    },
                    {
                        "verdict": "uncertain",
                        "source_label": "Jones (2023)",
                        "claim_text": "Needs a closer look.",
                        "source_quote": "Quote 5.",
                    },
                    {
                        "verdict": "unknown_internal_code",
                        "source_label": "X",
                        "claim_text": "Should be dropped.",
                    },
                ]
            },
            "pdf_page_check": {
                "counts": {"supported": 2, "uncertain": 1, "bad_key": 99},
            },
        }
    )
    dc = payload.decision_checks
    assert dc is not None
    assert dc.papers_ranked == 24
    assert dc.used_local_backup is True
    assert dc.verified_pdf_count == 3
    assert dc.plan_check is not None
    assert [it.status_label for it in dc.plan_check.items] == [
        "Supported",
        "Partial match",
        "Not covered",
        "Contradicts paper",
    ]
    assert dc.claim_check is not None
    assert [it.status_label for it in dc.claim_check.items] == [
        "Supported",
        "Goes further than paper",
        "Contradicts paper",
        "Not covered",
        "Needs a closer look",
    ]
    assert dc.claim_check.issue_count == 3
    assert dc.pdf_page_check is not None
    assert [(p.label, p.count) for p in dc.pdf_page_check.pills] == [
        ("Supported", 2),
        ("Needs a closer look", 1),
    ]
    as_dict = payload.to_dict()
    _assert_no_floats(as_dict)
    _assert_no_jargon_or_hashes(as_dict)
    assert "Rules" not in json.dumps(as_dict)

    # Fail-closed on floats, bools, and negatives (both dict and dataclass forms).
    assert build_activity_view(decision_checks={"papers_ranked": 1.5}).decision_checks is None
    assert build_activity_view(decision_checks={"papers_ranked": True}).decision_checks is not None
    assert (
        build_activity_view(decision_checks={"papers_ranked": True}).decision_checks.papers_ranked
        is None
    )  # type: ignore[union-attr]
    assert (
        build_activity_view(decision_checks={"papers_ranked": -3}).decision_checks.papers_ranked
        is None
    )  # type: ignore[union-attr]
    bad_dc = DecisionChecksSummary(
        papers_ranked=1.5,  # type: ignore[arg-type]
        plan_check=DecisionCheckStageSummary(
            stage_id="plan_check",
            title="Plan check",
            checked_count=1,
            issue_count=0,
            pills=(DecisionCheckPill("Supported", 1, "ok"),),
            items=(),
        ),
    )
    assert build_activity_view(decision_checks=bad_dc).decision_checks is None

    # Valid dataclass with pills-only stage round-trips cleanly.
    good_dc = DecisionChecksSummary(
        papers_ranked=5,
        plan_check=DecisionCheckStageSummary(
            stage_id="plan_check",
            title="Plan check",
            checked_count=2,
            issue_count=0,
            pills=(DecisionCheckPill("Supported", 2, "ok"),),
            items=(),
        ),
    )
    rt = build_activity_view(decision_checks=good_dc).decision_checks
    assert rt is not None
    assert rt.papers_ranked == 5
    assert rt.plan_check is not None
    assert [(p.label, p.count) for p in rt.plan_check.pills] == [("Supported", 2)]

    # Dataclass stage_id mismatch fails closed instead of silently coercing.
    mismatched_dc = DecisionChecksSummary(
        papers_ranked=3,
        plan_check=DecisionCheckStageSummary(
            stage_id="claim_check",
            title="Claim check",
            checked_count=1,
            issue_count=0,
            pills=(DecisionCheckPill("Supported", 1, "ok"),),
            items=(),
        ),
    )
    assert build_activity_view(decision_checks=mismatched_dc).decision_checks.plan_check is None  # type: ignore[union-attr]

    # Broadened banned-jargon regex variants are scrubbed cleanly.
    from essay_ui.activity_text import sanitize_student_text

    for variant in (
        "cached",
        "caching",
        "reranker",
        "claim_ids",
        "sentence_ids",
        "discovery_reranked",
    ):
        cleaned = sanitize_student_text(f"note about {variant} here")
        assert variant not in cleaned.lower(), f"Expected {variant!r} scrubbed from {cleaned!r}"

    # Deeply nested structure (>1500 levels) fails closed without RecursionError.
    deep_obj: Any = 1
    for _ in range(1600):
        deep_obj = [deep_obj]
    assert build_activity_view(decision_checks=deep_obj).decision_checks is None

    # Count clamping (>10_000) and pill cap.
    clamped = build_activity_view(
        decision_checks={
            "claim_check": {
                "counts": {
                    "supported": 8000,
                    "Supported": 5000,
                    "overclaims": 2,
                    "contradicted": 1,
                    "not_addressed": 1,
                    "uncertain": 1,
                }
            }
        }
    ).decision_checks
    assert clamped is not None and clamped.claim_check is not None
    sup_pill = next(p for p in clamped.claim_check.pills if p.label == "Supported")
    assert sup_pill.count == 10_000
    assert len(clamped.claim_check.pills) <= 8


def test_claim_checks_distinguish_blocker_advisory_and_supported() -> None:
    from essay_ui import build_activity_view

    sha_v1 = "1" * 64
    payload = build_activity_view(
        phase="VERIFY_AND_REVISE",
        latest_ir_sha256=sha_v1,
        revisions=[
            {
                "revision": 1,
                "ir_sha256": sha_v1,
                "created_at": "2026-01-02T10:00:00+00:00",
                "sections": [{"section_id": "sec-1", "heading": "Analysis", "paragraphs": []}],
            }
        ],
        review_verdicts=[
            {
                "ir_sha256": sha_v1,
                "passed": True,
                "summary": "Passing verdict with mixed claim notes.",
                "created_at": "2026-01-02T11:00:00+00:00",
                "claim_support_notes": [
                    {
                        "section_id": "sec-1",
                        "source_id": "S1",
                        "severity": "blocker",
                        "essay_claim": "Claim overstates magnitude.",
                        "source_says": "Effect was modest.",
                        "suggested_fix": "Qualify the magnitude.",
                    },
                    {
                        "section_id": "sec-1",
                        "source_id": "S2",
                        "severity": "advisory",
                        "essay_claim": "Clear claim with optional polish.",
                        "source_says": "Matches finding.",
                        "suggested_fix": "Consider adding year context.",
                    },
                    {
                        "section_id": "sec-1",
                        "source_id": "S3",
                        "severity": "advisory",
                        "essay_claim": "Well-supported claim.",
                        "source_says": "Direct match.",
                        "suggested_fix": "",
                    },
                ],
            }
        ],
    )
    rounds = [e for e in payload.events if e.kind == "review_round"]
    assert len(rounds) == 1
    assert [c.status_label for c in rounds[0].claim_checks] == [
        "Needs revision",
        "Advisory",
        "Supported",
    ]
    assert [c.severity for c in rounds[0].claim_checks] == [
        "blocker",
        "advisory",
        "advisory",
    ]


def test_humanize_blocker_code_stylometry_fallback() -> None:
    from essay_ui.activity_text import humanize_blocker_code, sanitize_student_text

    expected = "Writing clarity or style needs a quick look against your voice baseline."
    for code in ("stylometry-clause-overload", "stylometry-dense-prose-drift"):
        label = humanize_blocker_code(code)
        assert label == expected
        assert sanitize_student_text(label) == label
        _assert_no_jargon_or_hashes({"label": label})


def test_early_read_only_milestones_and_deduplication() -> None:
    from essay_ui import build_activity_view

    payload = build_activity_view(
        phase="EVIDENCE_GRAPH",
        plan_approved=False,
        provenance_events=[
            {
                "event_type": "contract_saved",
                "actor": "student",
                "summary": "Saved contract_sha256 " + ("a1b2c3d4" * 8),
                "details": {"contract_sha256": "a1b2c3d4" * 8},
                "created_at": "2026-01-04T08:15:00+00:00",
            },
            {
                "event_type": "contract_saved",
                "actor": "student",
                "summary": "Updated contract again",
                "details": {},
                "created_at": "2026-01-04T08:20:00+00:00",
            },
            {
                "event_type": "evidence_saved",
                "actor": "assistant",
                "summary": "Saved evidence catalog",
                "details": {},
                "created_at": "2026-01-04T08:30:00+00:00",
            },
            {
                "event_type": "claim_graph_saved",
                "actor": "assistant",
                "summary": "Saved claim_id C1 in sequence.db",
                "details": {},
                "created_at": "2026-01-04T08:45:00+00:00",
            },
            {
                "event_type": "claim_graph_saved",
                "actor": "assistant",
                "summary": "Re-saved claim graph",
                "details": {},
                "created_at": "2026-01-04T08:50:00+00:00",
            },
        ],
    )

    assert [e.kind for e in payload.events] == ["brief_saved", "plan_drafted"]
    brief_ev, plan_ev = payload.events

    assert brief_ev.title == "Brief saved"
    assert brief_ev.sender_role == "you"
    assert brief_ev.recipient_role == "writer"
    assert brief_ev.status_label == "Brief saved"
    assert brief_ev.tone == "info"
    assert brief_ev.timestamp == "2026-01-04T08:15:00+00:00"

    assert plan_ev.title == "Essay plan drafted"
    assert plan_ev.sender_role == "writer"
    assert plan_ev.recipient_role == "you"
    assert plan_ev.status_label == "Plan drafted"
    assert plan_ev.tone == "info"
    assert plan_ev.timestamp == "2026-01-04T08:45:00+00:00"

    assert payload.empty_reason is None
    roles = {r.role_id: r for r in payload.roles}
    assert roles["you"].status_label == "Brief saved"
    assert roles["you"].tone == "info"
    assert roles["writer"].status_label == "Plan drafted"
    assert roles["writer"].tone == "info"

    edges = {e.edge_id: e for e in payload.flow_edges}
    assert edges["you_to_writer"].active is True
    assert edges["you_to_writer"].label == "Brief saved"

    as_dict = payload.to_dict()
    _assert_no_floats(as_dict)
    _assert_no_jargon_or_hashes(as_dict)
