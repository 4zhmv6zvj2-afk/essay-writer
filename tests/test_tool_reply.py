"""Deep tool_reply module: writer mode, Reviewer Seat mode, intake image layering, and refusal next invariant."""

from __future__ import annotations

from pathlib import Path

from helpers import open_sequence, plant_saved_draft
from mcp.server.mcpserver.utilities.types import Image

from essay_writer.server import build_review_server, build_server, mount_handler
from essay_writer.tool_reply import (
    REFUSAL_NEXT_FALLBACK,
    ensure_refusal_next,
    invoke_tool,
    mount_tool,
)
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import DamagedState

_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    b"\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_defensive_refusal_next_fallback_writer_and_reviewer(workspace: Path) -> None:
    del workspace

    def bare_refusal() -> dict[str, object]:
        return {"ok": False, "refused": "test-code", "reason": "no-findings-note"}

    def reason_refusal() -> dict[str, object]:
        return {
            "ok": False,
            "refused": "test-code",
            "reason": "Choose an open essay before continuing.",
            "next": "   ",
        }

    def explicit_refusal() -> dict[str, object]:
        return {
            "ok": False,
            "refused": "test-code",
            "reason": "Something failed.",
            "next": "Try the step again with a valid module code.",
        }

    for mode in ("writer", "reviewer"):
        bare = invoke_tool("essay_test", bare_refusal, {}, mode=mode)
        assert bare["ok"] is False
        assert bare["next"] == REFUSAL_NEXT_FALLBACK
        assert isinstance(bare["next"], str) and bare["next"].strip()

        from_reason = invoke_tool("essay_test", reason_refusal, {}, mode=mode)
        assert from_reason["next"] == "Choose an open essay before continuing."

        kept = invoke_tool("essay_test", explicit_refusal, {}, mode=mode)
        assert kept["next"] == "Try the step again with a valid module code."

    ok_reply = ensure_refusal_next({"ok": True})
    assert "next" not in ok_reply


def test_reviewer_mode_enforces_damage_refusal_curtain_and_no_writer_nudges(
    workspace: Path,
) -> None:
    seq = open_sequence()
    plant_saved_draft(seq, "This is a saved first draft paragraph for independent review.")
    state_path = work_dir(seq) / "state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{corrupt json", encoding="utf-8")

    reviewer = build_review_server()
    mounted_review = reviewer._tool_manager._tools["essay_review"].fn
    damaged = mounted_review(seq, "6", "PASS", "preview")
    assert damaged["ok"] is False
    assert damaged["refused"] == "state"
    assert isinstance(damaged.get("next"), str) and damaged["next"].strip()
    assert "heading" not in damaged

    def raising_review(essay_id: str) -> dict[str, object]:
        del essay_id
        raise DamagedState()

    caught = mount_tool("essay_review", raising_review, mode="reviewer")(essay_id=seq)
    assert caught["ok"] is False
    assert caught["refused"] == "state"
    assert isinstance(caught.get("next"), str) and caught["next"].strip()
    assert "heading" not in caught

    def leaky_review(essay_id: str) -> dict[str, object]:
        return {
            "ok": True,
            "essay_id": essay_id,
            "stage": "6",
            "stored": True,
            "step": "save",
            "mid_office_launch": {"command": ["grok", "--model", "grok-4.7"]},
            "reason": "The Reviewer ran agent --model grok-4.7 on cli-prompt.",
            "next": "launching cursor cli via agent-cli.log",
            "status": ["mid-office path /Users/alice/Essay-writer/MOD1004AA"],
        }

    wrapped = mount_tool("essay_review", leaky_review, mode="reviewer")
    spoken = wrapped(essay_id=seq)
    assert "mid_office_launch" not in spoken
    assert "heading" not in spoken
    assert "cli-prompt" not in spoken["reason"]
    assert "cursor" not in spoken["next"].casefold()
    assert "agent-cli" not in spoken["next"]
    assert all("mid-office" not in line.casefold() for line in spoken["status"])


def test_writer_mode_layers_intake_image_outside_shaped_dict(workspace: Path) -> None:
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "brief.png").write_bytes(_PNG)

    mounted = mount_handler("essay_intake")
    result = mounted("brief.png", "preview")
    assert isinstance(result, list) and len(result) == 2
    body, image = result
    assert isinstance(body, dict)
    assert isinstance(image, Image)
    assert "show_image" not in body
    assert body["needs_reading"] is True
    assert "heading" not in body

    # Mounted refusal on essay_intake also carries a non-empty plain-English next.
    refused = mounted("missing-file.pdf", "preview")
    assert isinstance(refused, dict)
    assert refused["ok"] is False
    assert isinstance(refused.get("next"), str) and refused["next"].strip()

    # build_server mounts all writer doors through tool_reply cleanly.
    server = build_server()
    assert "essay_intake" in server._tool_manager._tools
