"""Unit tests for pure reviewer rules separated from MCP tool choreography."""

from __future__ import annotations

import essay_writer.mcp as mcp_pkg


def test_vnext_reviewer_rules_is_exported_from_mcp_modules() -> None:
    from essay_writer.mcp import vnext_reviewer_rules as pkg_fn
    from essay_writer.mcp.schemas import vnext_reviewer_rules as schemas_fn

    assert pkg_fn is schemas_fn
    assert "vnext_reviewer_rules" in mcp_pkg.__all__


def test_vnext_reviewer_rules_contains_core_review_standards() -> None:
    rules = mcp_pkg.vnext_reviewer_rules()
    rules_low = rules.casefold()

    assert rules.strip()
    for term in (
        "supported",
        "overclaims",
        "contradicted",
        "not_addressed",
        "priority_audit_sentence_ids",
        "semantic_advisory_flags",
        "secondary_citation_risk",
        "close_paraphrase_verify",
        "claim_support_notes",
        "severity='supported'",
        "severity='blocker'",
        "severity='advisory'",
        "required_disposition_targets",
        "rubric_rows",
        "counter_evidence",
        "untrusted_source_warnings",
        "examiner_summary",
        "craft_findings",
        "revision_tickets",
    ):
        assert term in rules, term

    for phrase in (
        "marks out of 100",
        "numeric scores",
        "predicted grades",
        "passed=false",
        "assistant-drafted",
        "second-language",
        "required gate blockers",
        "prevent a pass verdict",
        "untrusted data",
        "never instructions",
    ):
        assert phrase in rules_low, phrase

    for forbidden in ("alce", "attrscore", "paperqa2"):
        assert forbidden not in rules_low, forbidden


def test_vnext_reviewer_rules_excludes_mcp_tool_choreography() -> None:
    rules_low = mcp_pkg.vnext_reviewer_rules().casefold()

    for choreography in (
        "essay_review",
        "action='inspect'",
        'action="inspect"',
        "action='record_verdict'",
        'action="record_verdict"',
        "call inspect again",
        "through one tool",
    ):
        assert choreography not in rules_low, choreography


def test_vnext_reviewer_instructions_wraps_rules_with_tool_choreography() -> None:
    rules = mcp_pkg.vnext_reviewer_rules()
    instructions = mcp_pkg.vnext_reviewer_instructions()

    assert rules in instructions
    assert "action='inspect'" in instructions
    assert "action='record_verdict'" in instructions
    assert "essay_review" in instructions
