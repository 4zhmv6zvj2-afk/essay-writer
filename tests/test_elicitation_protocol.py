"""Direct unit tests for ``essay_writer.mcp.elicitation`` protocol helpers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from mcp import types

from essay_writer.domain.ir import PendingAction
from essay_writer.mcp import (
    MIN_PROTOCOL_VERSION,
    MRTR_CONFIRM_INPUT_KEY,
    SUPPORTED_PROTOCOL_VERSIONS,
    ElicitationOutcome,
    attempt_form_elicitation,
    build_confirmation_prompt,
    build_elicitation_form_params,
    build_elicitation_request,
    build_mrtr_input_required,
    extract_capabilities_mapping,
    parse_elicitation_response,
    supports_elicitation,
)
from essay_writer.mcp.elicitation import _validate_decision_schema


def _pending(action: str = "approve_plan") -> PendingAction:
    return PendingAction(
        tx_id="tx-0123456789abcdef",
        action=action,
        summary="Approve plan summary",
        diff_preview="Line one\nLine two",
        base_ir_sha256="a" * 64,
        payload={},
        created_at="2026-12-25T00:00:00+00:00",
    )


def test_package_reexports_and_protocol_constants() -> None:
    assert MIN_PROTOCOL_VERSION == "2025-11-25"
    assert SUPPORTED_PROTOCOL_VERSIONS == ("2026-07-28", "2025-11-25")
    assert MRTR_CONFIRM_INPUT_KEY == "confirm"
    caps = {"_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}}
    assert extract_capabilities_mapping(caps) == {"elicitation": {"form": {}}}
    assert extract_capabilities_mapping({"capabilities": {"elicitation": {}}}) == {
        "elicitation": {}
    }
    assert extract_capabilities_mapping(None) is None
    assert supports_elicitation(caps) is True
    assert supports_elicitation({"elicitation": {"url": {}}}) is False


@pytest.mark.parametrize(
    "bad_schema,msg",
    [
        ({"type": "boolean", "oneOf": []}, "type='string'"),
        ({"type": "string", "enum": ["confirm"]}, "oneOf, not enum"),
        ({"type": "string", "oneOf": []}, "non-empty oneOf list"),
        ({"type": "string", "oneOf": ["confirm"]}, "must be mappings"),
        ({"type": "string", "oneOf": [{"const": " ", "title": "Yes"}]}, "non-empty const"),
        ({"type": "string", "oneOf": [{"const": "confirm", "title": ""}]}, "non-empty title"),
    ],
)
def test_validate_decision_schema_rejects_invalid_shapes(
    bad_schema: dict[str, Any], msg: str
) -> None:
    with pytest.raises(ValueError, match=msg):
        _validate_decision_schema(bad_schema)


def test_build_elicitation_form_params_rejects_non_pending_action() -> None:
    with pytest.raises(TypeError, match="PendingAction"):
        build_elicitation_form_params({"action": "approve_plan"})  # type: ignore[arg-type]


def test_builders_produce_mrtr_and_fallback_envelopes() -> None:
    pending = _pending()
    mrtr = build_mrtr_input_required(pending, ui_language="en")
    assert mrtr.request_state == pending.tx_id
    assert MRTR_CONFIRM_INPUT_KEY in mrtr.input_requests
    req = build_elicitation_request(pending, ui_language="en")
    assert req["method"] == "elicitation/create"
    assert req["fallback"]["tx_id"] == pending.tx_id
    assert build_confirmation_prompt(pending, None, ui_language="en")["mode"] == "chat_fallback"
    assert (
        build_confirmation_prompt(pending, {"elicitation": {"form": {}}}, ui_language="en")["mode"]
        == "elicitation"
    )


@pytest.mark.parametrize(
    "response,expected",
    [
        (
            {"action": "accept", "content": {"decision": " Confirm ", "note": " ok "}},
            ElicitationOutcome(attempted=True, decision="confirm", note="ok"),
        ),
        (
            SimpleNamespace(action="accept", content={"decision": "DISCARD", "other_stage": "2"}),
            ElicitationOutcome(attempted=True, decision="discard", other_stage="2"),
        ),
        (
            {"action": "accept", "content": {"note": "missing"}},
            ElicitationOutcome(
                attempted=True,
                decision=None,
                note="missing",
                fallback_reason="missing_decision",
            ),
        ),
        ({"action": "decline"}, ElicitationOutcome(attempted=True, decision="discard")),
        (SimpleNamespace(action="cancel", content=None), ElicitationOutcome(True, "discard")),
        (
            {"action": "weird"},
            ElicitationOutcome(
                attempted=True, decision=None, fallback_reason="unexpected_response"
            ),
        ),
        (
            {"action": []},
            ElicitationOutcome(
                attempted=True, decision=None, fallback_reason="unexpected_response"
            ),
        ),
        (
            {"action": {}},
            ElicitationOutcome(
                attempted=True, decision=None, fallback_reason="unexpected_response"
            ),
        ),
        (
            {"action": "accept", "content": {"decision": ["confirm"]}},
            ElicitationOutcome(attempted=True, decision=None, fallback_reason="missing_decision"),
        ),
        (
            None,
            ElicitationOutcome(
                attempted=True, decision=None, fallback_reason="unexpected_response"
            ),
        ),
    ],
)
def test_parse_elicitation_response_variants(response: Any, expected: ElicitationOutcome) -> None:
    assert parse_elicitation_response(response) == expected


def test_attempt_form_elicitation_outcomes() -> None:
    pending = _pending()
    caps = {"elicitation": {"form": {}}}

    async def _run() -> None:
        assert await attempt_form_elicitation(pending, session=None, client_capabilities={}) == (
            ElicitationOutcome(attempted=False, decision=None, fallback_reason="unsupported")
        )
        assert await attempt_form_elicitation(pending, session=None, client_capabilities=caps) == (
            ElicitationOutcome(attempted=False, decision=None, fallback_reason="no_session")
        )

        async def _boom(**_kwargs: Any) -> Any:
            raise RuntimeError("transport closed")

        err_session = SimpleNamespace(elicit_form=_boom)
        assert await attempt_form_elicitation(
            pending, session=err_session, client_capabilities=caps
        ) == ElicitationOutcome(attempted=True, decision=None, fallback_reason="elicitation_error")

        async def _ok(**_kwargs: Any) -> Any:
            return {"action": "accept", "content": {"decision": "confirm", "note": "go"}}

        ok_session = SimpleNamespace(elicit_form=_ok)
        assert await attempt_form_elicitation(
            pending, session=ok_session, client_capabilities=caps, ui_language="en"
        ) == ElicitationOutcome(attempted=True, decision="confirm", note="go")

    anyio.run(_run)


def test_english_popup_and_fallback_sanitize_control_ansi_bidi_and_tag_chars() -> None:
    dirty_summary = "Approve \x07\x1b[31mplan\x1b[0m \u202eoverride\u2066\U000e0041"
    dirty_preview = "Line \x00one\x1b[1m bold\x1b[0m\n\u202eLine \u2069two\U000e007f"
    pending = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="approve_plan",
        summary=dirty_summary,
        diff_preview=dirty_preview,
        base_ir_sha256="a" * 64,
        payload={},
        created_at="2026-12-25T00:00:00+00:00",
    )
    req = build_elicitation_request(pending, ui_language="en")
    for text in (
        req["params"]["message"],
        req["fallback"]["summary"],
        req["fallback"]["diff_preview"],
    ):
        for forbidden in (
            "\x00",
            "\x07",
            "\x1b",
            "[31m",
            "[1m",
            "\u202e",
            "\u2066",
            "\u2069",
            "\U000e0041",
            "\U000e007f",
        ):
            assert forbidden not in text
    assert req["fallback"]["summary"] == "Approve plan override"
    assert req["fallback"]["diff_preview"] == "Line one bold\nLine two"


def test_partial_prefix_roll_forward_sanitizes_unmatched_fields() -> None:
    # Preview matches "Parent version:" while summary does not match English roll-forward prefixes.
    unmatched_summary = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="roll_forward",
        summary="Custom \x07\x1b[31mtitle\x1b[0m \u202e\U000e0042",
        diff_preview="Parent version: URB7090-1",
        base_ir_sha256="a" * 64,
        payload={
            "parent_id": "URB7090-1",
            "parent_num": 1,
            "child_id": "URB7090-2",
            "child_num": 2,
        },
        created_at="2026-12-25T00:00:00+00:00",
    )
    req_s = build_elicitation_request(unmatched_summary, ui_language="zh-HK")
    assert req_s["fallback"]["summary"] == "Custom title"
    for forbidden in ("\x07", "\x1b", "[31m", "\u202e", "\U000e0042"):
        assert forbidden not in req_s["fallback"]["summary"]

    # Summary matches "Version " while preview does not match "Parent version:".
    unmatched_preview = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="roll_forward",
        summary="Version URB7090-1 roll forward",
        diff_preview="Custom \x00line\x1b[32m\n\u202etwo\u2066\U000e0043",
        base_ir_sha256="a" * 64,
        payload={
            "parent_id": "URB7090-1",
            "parent_num": 1,
            "child_id": "URB7090-2",
            "child_num": 2,
        },
        created_at="2026-12-25T00:00:00+00:00",
    )
    req_p = build_elicitation_request(unmatched_preview, ui_language="zh-HK")
    assert req_p["fallback"]["diff_preview"] == "Custom line\ntwo"
    for forbidden in ("\x00", "\x1b", "[32m", "\u202e", "\u2066", "\U000e0043"):
        assert forbidden not in req_p["fallback"]["diff_preview"]
