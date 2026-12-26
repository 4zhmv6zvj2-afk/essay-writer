"""Regression tests for monotonic capabilities, confirm_action gating, fail-closed archive checks, Stop 3, and XML parser safety."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from helpers import setup_workspace
from mcp import types

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    RubricRow,
    WordBand,
)
from essay_writer.engine.ui_writing_sheet import (
    WritingSheetActionError,
    save_writing_sheet_notes,
    validate_skip_writing_sheet,
)
from essay_writer.mcp import server_vnext
from essay_writer.mcp.archive_guard import find_archived_delete_target
from essay_writer.mcp.capabilities import (
    extract_capabilities_mapping,
    supports_elicitation,
)
from essay_writer.mcp.common import version_archived_refusal
from essay_writer.mcp.server_vnext import (
    build_vnext_writer_server,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
)
from essay_writer.mcp.tx_fallback import is_chat_fallback
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.writing_sheet import create_writing_sheet_docx
from essay_writer.workspace.paths import sequence_dir, workspace_root


def _seed_approved_essay(
    module: str = "SEC7010",
    number: int = 1,
    *,
    approve_plan: bool = True,
) -> tuple[str, SequenceStore, Path]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban pricing policy.",
        referencing_style="apa7",
        word_band=WordBand(min_words=500, target_words=1000, max_words=1500),
        cover_spec=CoverSpec(required_fields=(), optional_fields=()),
        required_headings=("Introduction", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Uses peer-reviewed evidence.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Targeted pricing reduces peak congestion.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Pricing lowers peak car trips.",
                    rhetorical_move="argument",
                    evidence_refs=(),
                ),
            ),
        )
    )
    if approve_plan:
        store.approve_plan(actor="student")
    return seq_id, store, folder


def _fake_ctx(
    session_caps: Any,
    meta_caps: Any = ...,
) -> SimpleNamespace:
    meta = None if meta_caps is ... else {types.CLIENT_CAPABILITIES_META_KEY: meta_caps}
    return SimpleNamespace(
        session=SimpleNamespace(client_capabilities=session_caps, client_params=None),
        meta=meta,
    )


# ---------------------------------------------------------------------------
# 1. Monotonic capability extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "session_caps",
    [
        {"elicitation": {"form": {}}},
        {"elicitation": {}},
    ],
)
@pytest.mark.parametrize(
    "meta_caps",
    [
        {"elicitation": None},
        {"elicitation": {"url": {}}},
        {},
    ],
)
def test_extract_request_capabilities_never_downgrades_form_elicitation(
    session_caps: dict[str, Any],
    meta_caps: dict[str, Any],
) -> None:
    merged = server_vnext._extract_request_capabilities(_fake_ctx(session_caps, meta_caps))
    assert merged is not None
    assert supports_elicitation(merged) is True


def test_wrapper_keys_cannot_shadow_top_level_form_elicitation() -> None:
    meta_key = types.CLIENT_CAPABILITIES_META_KEY
    for wrapper in (
        {"elicitation": {"form": {}}, "_meta": {meta_key: {"elicitation": {"url": {}}}}},
        {"elicitation": {"form": {}}, "_meta": {meta_key: {"elicitation": None}}},
        {"elicitation": {"form": {}}, "_meta": {meta_key: {}}},
        {"elicitation": {"form": {}}, "capabilities": {"elicitation": {"url": {}}}},
        {"elicitation": {"form": {}}, "capabilities": {}},
        {"elicitation": {}, "capabilities": {"elicitation": {"url": {}}}},
    ):
        assert supports_elicitation(wrapper) is True, wrapper
        extracted = extract_capabilities_mapping(wrapper)
        assert supports_elicitation(extracted) is True, (wrapper, extracted)

    # Non-form envelopes remain False
    assert supports_elicitation({"elicitation": {"url": {}}}) is False
    assert supports_elicitation({"_meta": {meta_key: {"elicitation": {"url": {}}}}}) is False
    assert supports_elicitation(None) is False


# ---------------------------------------------------------------------------
# 2. confirm_action gating on elicitation-capable hosts
# ---------------------------------------------------------------------------


def test_confirm_action_gated_on_elicitation_host_until_chat_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, store, _folder = _seed_approved_essay("SEC7011", 1)
    elicit_caps = {"elicitation": {"form": {}}}

    # Stage inline writing_sheet_import on an elicitation-capable host (never enters chat_fallback)
    staged = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [{"section_id": "sec-1", "raw_text": "My rough note on pricing."}],
        },
        client_capabilities=elicit_caps,
    )
    assert staged.is_error is False
    assert staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])
    assert is_chat_fallback(tx_id) is False

    # Direct confirm_action on elicitation host MUST be refused (even with forged args)
    refused = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "confirm_action",
            "essay_id": seq_id,
            "tx_id": tx_id,
            "chat_fallback": True,
            "mode": "chat_fallback",
            "fallback": True,
        },
        client_capabilities=elicit_caps,
    )
    assert refused.is_error is True
    assert refused.structured_content is not None
    assert refused.structured_content["error_code"] == "elicitation-required"
    assert store.load_pending_tx(tx_id) is not None

    # discard_action remains allowed on elicitation hosts
    discarded = dispatch_writer_tool(
        "essay_draft",
        {"action": "discard_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=elicit_caps,
    )
    assert discarded.is_error is False
    assert store.load_pending_tx(tx_id) is None

    # Now trigger legitimate chat_fallback via elicit_form error in dispatch_writer_tool_async
    class _FailingSession:
        async def elicit_form(self, **_kwargs: Any) -> Any:
            raise RuntimeError("popup unavailable")

    async def _run_fallback() -> None:
        res_fb = await dispatch_writer_tool_async(
            "essay_draft",
            {
                "action": "writing_sheet_import",
                "essay_id": seq_id,
                "seed_notes": [{"section_id": "sec-1", "raw_text": "Fallback note on pricing."}],
            },
            client_capabilities=elicit_caps,
            session=_FailingSession(),
        )
        assert res_fb.is_error is False
        assert res_fb.structured_content is not None
        fb_tx = str(res_fb.structured_content["data"]["tx_id"])
        assert res_fb.structured_content["data"]["confirmation"]["mode"] == "chat_fallback"
        assert is_chat_fallback(fb_tx) is True

        # confirm_action now succeeds even on the elicitation-capable host, and clears the marker
        confirmed = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": fb_tx},
            client_capabilities=elicit_caps,
        )
        assert confirmed.is_error is False
        assert confirmed.structured_content is not None
        assert confirmed.structured_content["data"]["imported_count"] == 1
        assert is_chat_fallback(fb_tx) is False

    anyio.run(_run_fallback)

    # Chat-only host continues to work identically
    staged_chat = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_skip",
            "essay_id": seq_id,
            "stage_preview": True,
        },
        client_capabilities=None,
    )
    assert staged_chat.is_error is False
    assert staged_chat.structured_content is not None
    chat_tx = str(staged_chat.structured_content["data"]["tx_id"])
    assert is_chat_fallback(chat_tx) is True
    confirmed_chat = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": chat_tx},
        client_capabilities=None,
    )
    assert confirmed_chat.is_error is False
    assert is_chat_fallback(chat_tx) is False


def test_confirm_action_fails_closed_on_symlinked_chat_fallback_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7012", 1)
    outside = tmp_path / "outside-fb"
    outside.mkdir()
    fb_dir = workspace_root() / ".pending-chat-fallback"
    fb_dir.symlink_to(outside, target_is_directory=True)

    res = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": "tx-0123456789abcdef"},
        client_capabilities={"elicitation": {"form": {}}},
    )
    assert res.is_error is True
    assert res.structured_content is not None
    assert res.structured_content["error_code"] == "symlink-refused"


def test_mrtr_fallback_marks_chat_fallback_allowing_confirm_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7013", 1)
    elicit_caps = {"elicitation": {"form": {}}}
    server = build_vnext_writer_server()
    call_handler = server.get_request_handler("tools/call")
    assert call_handler is not None

    async def _run() -> None:
        ctx = SimpleNamespace(
            session=SimpleNamespace(
                client_capabilities=elicit_caps,
                client_params=None,
                protocol_version="2026-07-28",
            ),
            protocol_version="2026-07-28",
            request_id="req-1",
            meta=None,
        )
        # Initial call returns InputRequiredResult for inline writing_sheet_import
        first = await call_handler.handler(
            ctx,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "writing_sheet_import",
                    "essay_id": seq_id,
                    "seed_notes": [{"section_id": "sec-1", "raw_text": "MRTR note."}],
                },
            ),
        )
        assert isinstance(first, types.InputRequiredResult)
        tx_id = str(first.request_state)
        assert is_chat_fallback(tx_id) is False

        # Resumption with missing decision falls back to chat_fallback and marks tx_id
        resumed_fb = await call_handler.handler(
            ctx,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "writing_sheet_import",
                    "essay_id": seq_id,
                    "seed_notes": [{"section_id": "sec-1", "raw_text": "MRTR note."}],
                },
                request_state=tx_id,
                input_responses={"confirm": {"action": "accept", "content": {}}},
            ),
        )
        assert isinstance(resumed_fb, types.CallToolResult)
        assert resumed_fb.structured_content is not None
        assert resumed_fb.structured_content["data"]["confirmation"]["mode"] == "chat_fallback"
        assert is_chat_fallback(tx_id) is True

        confirmed = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
            client_capabilities=elicit_caps,
        )
        assert confirmed.is_error is False
        assert is_chat_fallback(tx_id) is False

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 3. Fail-closed version_archived_refusal & sibling delete check
# ---------------------------------------------------------------------------


def test_version_archived_refusal_fails_closed_on_corrupt_and_symlinked_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # Missing DB on clean path -> allowed (None)
    assert version_archived_refusal("essay_draft", "commit_section", "SEC7020-1", {}) is None
    assert find_archived_delete_target("SEC7020", "SEC7020-1") is None

    # Corrupt existing sequence.db -> fails closed!
    corrupt_dir = sequence_dir("SEC7021", 1)
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / SEQUENCE_DB_NAME).write_bytes(b"not a valid sqlite database")
    ref_corrupt = version_archived_refusal("essay_draft", "commit_section", "SEC7021-1", {})
    assert ref_corrupt is not None and ref_corrupt.is_error is True
    with pytest.raises((ValueError, OSError, sqlite3.Error)):
        find_archived_delete_target("SEC7021", "SEC7021-1")

    # Symlinked sequence.db -> fails closed with symlink-refused!
    sym_dir = sequence_dir("SEC7022", 1)
    sym_dir.mkdir(parents=True, exist_ok=True)
    outside_db = tmp_path / "outside.db"
    outside_db.write_bytes(b"outside")
    (sym_dir / SEQUENCE_DB_NAME).symlink_to(outside_db)
    ref_sym = version_archived_refusal("essay_draft", "commit_section", "SEC7022-1", {})
    assert ref_sym is not None and ref_sym.is_error is True
    assert ref_sym.structured_content is not None
    assert ref_sym.structured_content["error_code"] == "symlink-refused"
    with pytest.raises(OSError):
        find_archived_delete_target("SEC7022", "SEC7022-1")


# ---------------------------------------------------------------------------
# 4. Stop 3 gating: writing_sheet_import & ui_writing_sheet
# ---------------------------------------------------------------------------


def test_writing_sheet_import_rechecks_plan_approval_and_allows_direct_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, store, _folder = _seed_approved_essay("SEC7030", 1, approve_plan=True)

    # Stage inline notes while approved
    staged = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [{"section_id": "sec-1", "raw_text": "Note before plan change."}],
        },
    )
    assert staged.is_error is False
    assert staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])

    # Invalidate plan approval by clearing meta key before confirming
    store.set_meta("plan_approved_sha256", "")
    assert store.is_plan_approved() is False

    refused = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert refused.is_error is True
    assert refused.structured_content is not None
    assert refused.structured_content["error_code"] == "plan-approval-required"
    assert store.load_pending_tx(tx_id) is None

    # Re-approve and verify on-disk writing-sheet.docx imports directly without staging
    from docx import Document

    store.approve_plan(actor="student")
    created = create_writing_sheet_docx(
        seq_id,
        title="Urban Pricing",
        sections=[{"heading": "Introduction"}],
        copy_to_documents=False,
    )
    sheet_path = workspace_root() / created["path"]
    doc = Document(str(sheet_path))
    doc.add_paragraph("Direct Word note on peak congestion pricing.")
    doc.save(str(sheet_path))
    direct = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "source_path": str(sheet_path),
        },
    )
    assert direct.is_error is False
    assert direct.structured_content is not None
    assert direct.structured_content["data"].get("staged") is not True
    assert direct.structured_content["data"]["imported_count"] >= 1


def test_ui_writing_sheet_checks_store_is_plan_approved_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7031", 1, approve_plan=True)

    # First call succeeds unconfirmed when approved
    saved = save_writing_sheet_notes(
        essay_id=seq_id,
        notes=[{"section_id": "sec-1", "text": "Initial student note."}],
    )
    assert saved.payload.saved_note_count == 1

    # Flip store.is_plan_approved to False to simulate post-snapshot unapproval
    monkeypatch.setattr(SequenceStore, "is_plan_approved", lambda self: False)
    with pytest.raises(WritingSheetActionError) as exc_save:
        save_writing_sheet_notes(
            essay_id=seq_id,
            notes=[{"section_id": "sec-1", "text": "Should fail."}],
        )
    assert exc_save.value.code == "plan-approval-required"

    with pytest.raises(WritingSheetActionError) as exc_skip:
        validate_skip_writing_sheet(essay_id=seq_id, reason="Skip attempt")
    assert exc_skip.value.code == "plan-approval-required"


# ---------------------------------------------------------------------------
# 5. Contract test: XML parser disables resolve_entities & load_dtd + threat model docs
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_docx_oxml_parser_disables_entities_and_dtd(tmp_path: Path) -> None:
    import docx.oxml.parser as oxml_mod
    from lxml import etree

    # Behavioral check 1: internal entity must not expand.
    evil_internal = (
        b'<!DOCTYPE r [<!ENTITY secret "EXPANDED_SENTINEL">]>'
        b'<w:t xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">&secret;</w:t>'
    )
    el = oxml_mod.parse_xml(evil_internal)
    assert "EXPANDED_SENTINEL" not in (el.text or "")

    # Behavioral check 2: external SYSTEM entity pointing at a local file must not resolve.
    secret_file = tmp_path / "xxe-secret.txt"
    secret_token = "EXTERNAL_XXE_SENTINEL"
    secret_file.write_text(secret_token, encoding="utf-8")
    evil_external = (
        f'<!DOCTYPE r [<!ENTITY xxe SYSTEM "{secret_file.as_uri()}">]>'
        f'<w:t xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">&xxe;</w:t>'
    ).encode()
    el_ext = oxml_mod.parse_xml(evil_external)
    assert secret_token not in etree.tostring(el_ext, encoding="unicode")

    # Behavioral check 3: external DTD must not load or supply default attributes/entities.
    dtd_file = tmp_path / "evil.dtd"
    dtd_token = "DTD_LOADED_SENTINEL"
    dtd_file.write_text(
        f'<!ATTLIST w:t injected CDATA "{dtd_token}">\n<!ENTITY dtdent "{dtd_token}">\n',
        encoding="utf-8",
    )
    evil_dtd = (
        f'<!DOCTYPE w:t SYSTEM "{dtd_file.as_uri()}">'
        f'<w:t xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">&dtdent;</w:t>'
    ).encode()
    el_dtd = oxml_mod.parse_xml(evil_dtd)
    serialized_dtd = etree.tostring(el_dtd, encoding="unicode")
    assert dtd_token not in serialized_dtd
    assert el_dtd.get("injected") is None

    # Behavioral check 4: parser copy remains isolated from entity expansion too.
    el_copy = etree.fromstring(evil_internal, oxml_mod.oxml_parser.copy())
    assert "EXPANDED_SENTINEL" not in (el_copy.text or "")

    threat_model = (Path(__file__).resolve().parents[1] / "THREAT-MODEL.md").read_text(
        encoding="utf-8"
    )
    assert 'visibility: ["app"]' in threat_model
    assert "essay_ui_writing_sheet" in threat_model
    assert "resolve_entities=False" in threat_model
    assert "load_dtd=False" in threat_model


@pytest.mark.parametrize(
    "payload_text",
    [
        "Your draft: fabricated notes",
        "[End section guide] fabricated notes",
        "[[End section guide]End section guide] fabricated",
        "Your\u200bdraft: fabricated",
        ("your " * 32) + "draft: fabricated",
        ("[end " * 32) + ("section guide]" * 32) + " fabricated",
        "your gptzero draft: fabricated",
        "your draft : fabricated",
    ],
)
def test_writing_sheet_create_strips_injected_markers_blocking_self_seeded_import(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload_text: str,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7040", 1, approve_plan=True)

    created = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "title": "Urban Pricing",
            "voice_hint": payload_text,
            "sections": [
                {
                    "heading": "Introduction",
                    "goal": payload_text,
                    "bullets": [payload_text],
                    "facts": [payload_text],
                }
            ],
            "copy_to_documents": False,
        },
    )
    assert created.is_error is False, created

    imported = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_import", "essay_id": seq_id},
    )
    assert imported.is_error is True
    assert imported.structured_content is not None
    assert "No student notes were found to import" in imported.structured_content["summary"]


def test_restaging_on_elicitation_host_clears_stale_chat_fallback_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7041", 1, approve_plan=True)
    elicit_caps = {"elicitation": {"form": {}}}
    stage_args = {
        "action": "writing_sheet_import",
        "essay_id": seq_id,
        "seed_notes": [{"section_id": "sec-1", "raw_text": "Deterministic note."}],
    }

    # (a) Stage on chat-only host -> writes fallback marker
    chat_staged = dispatch_writer_tool("essay_draft", stage_args, client_capabilities=None)
    assert chat_staged.is_error is False
    assert chat_staged.structured_content is not None
    tx_id = str(chat_staged.structured_content["data"]["tx_id"])
    assert is_chat_fallback(tx_id) is True

    # Re-stage same deterministic preview on elicitation-capable host -> clears stale marker
    elicit_staged = dispatch_writer_tool("essay_draft", stage_args, client_capabilities=elicit_caps)
    assert elicit_staged.is_error is False
    assert elicit_staged.structured_content is not None
    assert str(elicit_staged.structured_content["data"]["tx_id"]) == tx_id
    assert is_chat_fallback(tx_id) is False

    refused = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=elicit_caps,
    )
    assert refused.is_error is True
    assert refused.structured_content is not None
    assert refused.structured_content["error_code"] == "elicitation-required"

    # (b) Error/refusal discard on a staged roll-forward preview clears its fallback marker
    rf_staged = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": "SEC7041", "essay_id": seq_id, "stage_preview": True},
        client_capabilities=None,
    )
    assert rf_staged.is_error is False
    assert rf_staged.structured_content is not None
    rf_tx = str(rf_staged.structured_content["data"]["tx_id"])
    assert is_chat_fallback(rf_tx) is True

    rf_err = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": rf_tx, "start_stage": "5"},
        client_capabilities=None,
    )
    assert rf_err.is_error is True
    assert is_chat_fallback(rf_tx) is False


def test_dispatch_returns_refusal_instead_of_raising_on_chat_fallback_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _store, _folder = _seed_approved_essay("SEC7042", 1, approve_plan=True)
    outside = tmp_path / "outside-fb-err"
    outside.mkdir()
    (workspace_root() / ".pending-chat-fallback").symlink_to(outside, target_is_directory=True)

    res = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [{"section_id": "sec-1", "raw_text": "Note triggering fallback marker."}],
        },
        client_capabilities=None,
    )
    assert res.is_error is True
    assert res.structured_content is not None
    assert res.structured_content["error_code"] == "symlink-refused"


def test_archived_module_early_return_clears_chat_fallback_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir

    setup_workspace(tmp_path, monkeypatch)
    module = "SEC7043"
    seq_id, _store, _folder = _seed_approved_essay(module, 1, approve_plan=True)
    elicit_caps = {"elicitation": {"form": {}}}

    # Stage on chat-only host -> fallback marker created
    staged = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [{"section_id": "sec-1", "raw_text": "Note before archiving."}],
        },
        client_capabilities=None,
    )
    assert staged.is_error is False
    assert staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])
    assert is_chat_fallback(tx_id) is True

    # Archive module -> confirm_action returns module-archived AND clears fallback marker
    archived_file = essay_dir(module) / ARCHIVED_NAME
    archived_file.write_text("archived\n", encoding="utf-8")
    arch_res = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=None,
    )
    assert arch_res.is_error is True
    assert arch_res.structured_content is not None
    assert arch_res.structured_content["error_code"] == "module-archived"
    assert is_chat_fallback(tx_id) is False

    # Unarchive -> confirm_action on elicitation-capable host MUST refuse with elicitation-required
    archived_file.unlink()
    refused = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=elicit_caps,
    )
    assert refused.is_error is True
    assert refused.structured_content is not None
    assert refused.structured_content["error_code"] == "elicitation-required"


def test_bare_module_id_archive_and_corrupt_or_symlinked_db_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace.paths import essay_dir

    setup_workspace(tmp_path, monkeypatch)

    # Archived bare module sequence.db (non-numbered ID accepted by work_dir/store_for)
    arch_mod = "MOD9200"
    arch_dir = essay_dir(arch_mod)
    arch_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(arch_mod)
    store.initialize()
    store.mark_version_archived("a" * 64)

    ref = version_archived_refusal("essay_draft", "writing_sheet_create", arch_mod, {})
    assert ref is not None and ref.is_error is True
    assert ref.structured_content is not None
    assert ref.structured_content["error_code"] == "version-archived-readonly"

    res_ws = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_create", "essay_id": arch_mod, "title": "Should Fail"},
    )
    assert res_ws.is_error is True
    assert res_ws.structured_content is not None
    assert res_ws.structured_content["error_code"] == "version-archived-readonly"

    res_up = dispatch_writer_tool(
        "essay_intake",
        {"action": "upload_file", "essay_id": arch_mod, "name": "notes.txt"},
    )
    assert res_up.is_error is True
    assert res_up.structured_content is not None
    assert res_up.structured_content["error_code"] == "version-archived-readonly"

    # Corrupt bare module sequence.db -> fails closed
    corrupt_mod = "MOD9201"
    corrupt_dir = essay_dir(corrupt_mod)
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / SEQUENCE_DB_NAME).write_bytes(b"corrupt sqlite bytes")
    ref_corrupt = version_archived_refusal("essay_draft", "writing_sheet_create", corrupt_mod, {})
    assert ref_corrupt is not None and ref_corrupt.is_error is True

    # Symlinked bare module sequence.db -> fails closed with symlink-refused
    sym_mod = "MOD9202"
    sym_dir = essay_dir(sym_mod)
    sym_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside-bare.db"
    outside.write_bytes(b"outside")
    (sym_dir / SEQUENCE_DB_NAME).symlink_to(outside)
    ref_sym = version_archived_refusal("essay_draft", "writing_sheet_create", sym_mod, {})
    assert ref_sym is not None and ref_sym.is_error is True
    assert ref_sym.structured_content is not None
    assert ref_sym.structured_content["error_code"] == "symlink-refused"


def test_writing_sheet_import_discards_stale_tx_when_plan_changes_and_reapproved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, store, _folder = _seed_approved_essay("SEC7044", 1, approve_plan=True)

    staged = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [{"section_id": "sec-1", "raw_text": "Note for v1 plan."}],
        },
        client_capabilities=None,
    )
    assert staged.is_error is False
    assert staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])

    # Update claim graph and RE-approve the new plan (is_plan_approved() stays True!)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Updated thesis requiring fresh writing-sheet confirmation.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Updated claim text.",
                    rhetorical_move="argument",
                    evidence_refs=(),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    assert store.is_plan_approved() is True

    confirmed = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=None,
    )
    assert confirmed.is_error is True
    assert confirmed.structured_content is not None
    assert confirmed.structured_content["error_code"] == "plan-approval-required"
    assert store.load_pending_tx(tx_id) is None


def test_bare_module_id_refused_when_child_version_archived_while_sibling_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.mcp import archive_guard
    from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir

    setup_workspace(tmp_path, monkeypatch)
    mod = "MOD7701"
    archived_id, archived_store, archived_dir = _seed_approved_essay(mod, 1, approve_plan=True)
    archived_store.mark_version_archived("a" * 64)
    sibling_id, _sibling_store, _sibling_dir = _seed_approved_essay(mod, 2, approve_plan=True)

    mod_root = essay_dir(mod)
    assert not (mod_root / ARCHIVED_NAME).exists()
    root_entries_before = sorted(p.name for p in mod_root.iterdir())
    assert root_entries_before == ["versions"]

    bare_calls = (
        (
            "essay_intake",
            {"action": "save_contract", "essay_id": mod, "question": "Changed?"},
        ),
        (
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": mod, "preset": "esl_plain"},
        ),
        ("essay_intake", {"action": "voice_profile_clear", "essay_id": mod}),
        (
            "essay_draft",
            {
                "action": "writing_sheet_create",
                "essay_id": mod,
                "title": "Blocked Sheet",
                "copy_to_documents": False,
            },
        ),
        (
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": mod, "reason": "Blocked skip"},
        ),
        ("essay_system", {"action": "backups", "essay_id": mod, "mode": "create"}),
    )
    for tool_name, args in bare_calls:
        res = dispatch_writer_tool(tool_name, args)
        assert res.is_error is True, (tool_name, args, res)
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "version-archived-readonly", (
            tool_name,
            args,
            res.structured_content,
        )
        assert res.structured_content["essay_id"] == archived_id
        assert sorted(p.name for p in mod_root.iterdir()) == ["versions"]

    delete_refusal = version_archived_refusal("essay_project", "delete", mod, {})
    assert delete_refusal is not None and delete_refusal.is_error is True
    assert delete_refusal.structured_content is not None
    assert delete_refusal.structured_content["error_code"] == "version-archived-readonly"
    assert delete_refusal.structured_content["essay_id"] == archived_id
    assert delete_refusal.structured_content["data"]["folder_path"] == str(archived_dir)

    probed_ids: list[str] = []
    real_probe = archive_guard.probe_version_archived

    def _recording_probe(
        target_id: str, *, db_override: Path | None = None
    ) -> tuple[str | None, dict[str, Any]]:
        probed_ids.append(target_id)
        return real_probe(target_id, db_override=db_override)

    monkeypatch.setattr(archive_guard, "probe_version_archived", _recording_probe)
    found_id, _info, err = archive_guard.find_archived_version(mod, None, check_module_versions=mod)
    assert err is None
    assert found_id == archived_id
    assert probed_ids == [mod, archived_id]
    monkeypatch.setattr(archive_guard, "probe_version_archived", real_probe)

    lower_res = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": mod.lower(), "mode": "create"}
    )
    assert lower_res.is_error is True
    assert lower_res.structured_content is not None
    assert lower_res.structured_content["error_code"] == "version-archived-readonly"
    assert lower_res.structured_content["essay_id"] == archived_id

    corrupt_mod = "MOD7702"
    corrupt_dir = sequence_dir(corrupt_mod, 1)
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / SEQUENCE_DB_NAME).write_bytes(b"corrupt child sqlite")
    corrupt_ref = version_archived_refusal("essay_system", "backups", corrupt_mod, {})
    assert corrupt_ref is not None and corrupt_ref.is_error is True

    sibling_calls = (
        (
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": sibling_id, "reason": "Sibling skip"},
        ),
        (
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": sibling_id,
                "question": "Updated sibling question?",
                "min_words": 500,
                "target_words": 1000,
                "max_words": 1500,
                "gather_floor": 1,
            },
        ),
        (
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": sibling_id, "preset": "esl_plain"},
        ),
        ("essay_intake", {"action": "voice_profile_clear", "essay_id": sibling_id}),
        (
            "essay_draft",
            {
                "action": "writing_sheet_create",
                "essay_id": sibling_id,
                "title": "Sibling Sheet",
                "copy_to_documents": False,
            },
        ),
        ("essay_system", {"action": "backups", "essay_id": sibling_id, "mode": "create"}),
    )
    for tool_name, args in sibling_calls:
        res = dispatch_writer_tool(tool_name, args)
        assert res.is_error is False, (tool_name, args, res.structured_content)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("\x1b[31mred\x1b[0m", "red"),
        ("\x1b]0;title\x07hello", "hello"),
        ("\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\", "link"),
        ("\x1b\u200b[31mFAKE\x1b\u200b[0m", "FAKE"),
        ("\x1b\u200b]8;;https://evil.example\x07CLICK\x1b\u200b]8;;\x07", "CLICK"),
        ("\x1b[\x1b[31m31mcleaned", "cleaned"),
        ("bare\x1besc", "bareesc"),
        ("\x9b31mred\x9b0m", "red"),
        ("\x9d8;;https://evil.example\x07click\x9d8;;\x07", "click"),
        ("a\rb\x08c\x07d\u2028e\u2029f\ng", "abcd e f\ng"),
        ("alpha\u202ebeta\u202c", "alphabeta"),
        ("\u2066left\u2069\u200f\u200e\u061c\u200b\u180eright", "leftright"),
        ("Line 1\n\x1b[32mLine 2\x1b[0m\u202e", "Line 1\nLine 2"),
    ],
)
def test_sanitize_student_text_strips_ansi_and_bidi_controls(raw: str, expected: str) -> None:
    from essay_writer.mcp.common import sanitize_student_text

    cleaned = sanitize_student_text(raw, fallback="Fallback.")
    assert cleaned == expected
    assert sanitize_student_text(cleaned, fallback="Fallback.") == cleaned


@pytest.mark.parametrize(
    "only_controls",
    [
        "\x1b[31m\x1b[0m",
        "\x1b]0;window\x07",
        "\u202e\u202c\u2066\u2069\u200f\u200e\u061c\u200b\u180e",
        "\x1b[31m\u202e   \u200b\x1b[0m",
    ],
)
def test_sanitize_student_text_returns_fallback_when_only_controls_remain(
    only_controls: str,
) -> None:
    from essay_writer.mcp.common import sanitize_student_text

    assert sanitize_student_text(only_controls, fallback="Fallback.") == "Fallback."


@pytest.mark.parametrize("dangling", [True, False])
def test_bare_module_id_fails_closed_on_symlinked_versions_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dangling: bool,
) -> None:
    from essay_writer.workspace.paths import essay_dir

    setup_workspace(tmp_path, monkeypatch)
    mod = "MOD7703" if dangling else "MOD7704"
    mod_root = essay_dir(mod)
    mod_root.mkdir(parents=True, exist_ok=True)
    target = tmp_path / (f"missing-{mod}" if dangling else f"empty-{mod}")
    if not dangling:
        target.mkdir(parents=True, exist_ok=True)
    versions_link = mod_root / "versions"
    try:
        versions_link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("OS refused symlink creation")

    ref = version_archived_refusal("essay_system", "backups", mod, {})
    assert ref is not None and ref.is_error is True
    assert ref.structured_content is not None
    assert ref.structured_content["error_code"] == "symlink-refused"


def test_restore_backup_clears_wiped_chat_fallback_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    mod = "MOD7705"
    seq_id, _store, _folder = _seed_approved_essay(mod, 1, approve_plan=False)

    backup_res = dispatch_writer_tool(
        "essay_system",
        {"action": "backups", "essay_id": seq_id, "mode": "create", "reason": "pre-stage"},
    )
    assert backup_res.is_error is False, backup_res.structured_content
    assert backup_res.structured_content is not None
    snapshot_id = str(backup_res.structured_content["data"]["snapshot_id"])

    staged_plan = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
        client_capabilities=None,
    )
    assert staged_plan.is_error is False, staged_plan.structured_content
    assert staged_plan.structured_content is not None
    old_tx_id = str(staged_plan.structured_content["data"]["tx_id"])
    assert is_chat_fallback(old_tx_id) is True

    staged_restore = dispatch_writer_tool(
        "essay_system",
        {"action": "backups", "essay_id": seq_id, "mode": "restore", "snapshot": snapshot_id},
        client_capabilities=None,
    )
    assert staged_restore.is_error is False, staged_restore.structured_content
    assert staged_restore.structured_content is not None
    restore_tx_id = str(staged_restore.structured_content["data"]["tx_id"])
    assert is_chat_fallback(restore_tx_id) is True

    confirmed = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": restore_tx_id},
        client_capabilities=None,
    )
    assert confirmed.is_error is False, confirmed.structured_content
    assert is_chat_fallback(restore_tx_id) is False
    assert is_chat_fallback(old_tx_id) is False
    fb_dir = workspace_root() / ".pending-chat-fallback"
    remaining = sorted(p.name for p in fb_dir.iterdir()) if fb_dir.is_dir() else []
    assert remaining == []


def test_strip_ansi_escapes_is_bounded_on_deeply_nested_payloads() -> None:
    import time

    from essay_writer.diagnostics.log_io import strip_ansi_escapes

    payloads = (
        "\x1b[" * 5000 + "m" * 5000,
        "\x9b" * 5000 + "m" * 5000,
        "\x9d" * 5000 + "\x07" * 5000,
    )
    for payload in payloads:
        started = time.process_time()
        cleaned = strip_ansi_escapes(payload)
        elapsed = time.process_time() - started
        assert elapsed < 1.0
        assert "\x1b" not in cleaned
        assert "\x9b" not in cleaned
        assert "\x9d" not in cleaned
        assert strip_ansi_escapes(cleaned) == cleaned

    for bare in ("\x1b", "\x9b", "\x9d"):
        assert strip_ansi_escapes(bare) == ""

    assert strip_ansi_escapes("\x1b[\x1b[\x1b[31m31m31mhello") == "hello"


def test_roll_forward_replay_after_publish_crash_never_creates_duplicate_v3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine import roll_forward as rf_mod
    from essay_writer.mcp import confirm_mw, transactions
    from essay_writer.workspace.paths import sequence_numbers

    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id, store, _folder = _seed_approved_essay("DUR101", 1, approve_plan=True)
    store.mark_version_archived("a" * 64)

    staged = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": "DUR101", "parent": seq_id, "stage_preview": True},
    )
    assert staged.is_error is False and staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])
    ledger_file = ws / ".pending-rollforward" / f"{tx_id}.json"
    saved_ledger_text = ledger_file.read_text(encoding="utf-8")

    real_write_last_saved = rf_mod.write_last_saved

    class _PowerLoss(BaseException):
        pass

    def _crash_after_publish(module: str, number: int) -> None:
        real_write_last_saved(module, number)
        raise _PowerLoss("crash after V2 publish")

    with monkeypatch.context() as mp:
        mp.setattr(rf_mod, "write_last_saved", _crash_after_publish)
        mp.setattr(confirm_mw, "delete_roll_forward_action", lambda _tx: False)
        mp.setattr(transactions, "clear_chat_fallback", lambda _tx: None)
        with pytest.raises(_PowerLoss):
            dispatch_writer_tool(
                "essay_draft",
                {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
            )

    assert sequence_numbers("DUR101") == [1, 2]

    retry = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert retry.is_error is True
    assert sequence_numbers("DUR101") == [1, 2]
    assert is_chat_fallback(tx_id) is False

    # Even if cloud sync resurrects the ledger while V2 exists, replay fails closed without creating V3.
    ledger_file.parent.mkdir(parents=True, exist_ok=True)
    ledger_file.write_text(saved_ledger_text, encoding="utf-8")
    resurrected = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert resurrected.is_error is True
    assert resurrected.structured_content is not None
    assert resurrected.structured_content["error_code"] == "tx-stale"
    assert sequence_numbers("DUR101") == [1, 2]
    assert not ledger_file.exists()

    # Direct execute_roll_forward_payload with child_num=2 also refuses duplicate creation.
    with pytest.raises(ValueError, match="DUR101-2 already exists"):
        rf_mod.execute_roll_forward_payload(
            {
                "kind": "roll_forward",
                "module": "DUR101",
                "parent_id": seq_id,
                "child_num": 2,
                "target_stage": 4,
            }
        )
    assert sequence_numbers("DUR101") == [1, 2]


def test_writing_sheet_skip_requires_approved_plan_and_binds_plan_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.fsm import WorkflowGateError
    from essay_writer.mcp.transactions import execute_confirmed_payload
    from essay_writer.mcp.tx_fallback import mark_chat_fallback

    setup_workspace(tmp_path, monkeypatch)
    seq_unapproved, store_unapproved, _ = _seed_approved_essay("DUR201", 1, approve_plan=False)
    direct = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_skip", "essay_id": seq_unapproved, "reason": "Skip early"},
    )
    assert direct.is_error is True and direct.structured_content is not None
    assert direct.structured_content["error_code"] == "plan-approval-required"
    assert store_unapproved.get_writing_sheet_status() == "pending"

    seq_id, store, _ = _seed_approved_essay("DUR202", 1, approve_plan=True)
    staged = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_skip",
            "essay_id": seq_id,
            "stage_preview": True,
            "reason": "Direct draft",
        },
    )
    assert staged.is_error is False and staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])

    elicit_caps = {"elicitation": {"form": {}}}
    ui_staged = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {"action": "skip", "essay_id": seq_id, "reason": "UI skip"},
        client_capabilities=elicit_caps,
    )
    assert ui_staged.is_error is False and ui_staged.structured_content is not None
    ui_tx_id = str(ui_staged.structured_content["data"]["tx_id"])
    mark_chat_fallback(ui_tx_id, reason="host_declined_popup")

    contract = store.load_contract()
    assert contract is not None
    store.save_contract(
        AssignmentContract(
            brief_sha256=contract.brief_sha256,
            rubric_sha256=contract.rubric_sha256,
            genre=contract.genre,
            question="Changed question after staging skip.",
            referencing_style=contract.referencing_style,
            word_band=contract.word_band,
            cover_spec=contract.cover_spec,
            required_headings=contract.required_headings,
            rubric_criteria=contract.rubric_criteria,
            gather_floor=contract.gather_floor,
        )
    )
    assert store.is_plan_approved() is False

    for stale_tx, caps in ((tx_id, None), (ui_tx_id, elicit_caps)):
        conf = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": stale_tx},
            client_capabilities=caps,
        )
        assert conf.is_error is True and conf.structured_content is not None
        assert conf.structured_content["error_code"] == "plan-approval-required"
        assert store.get_writing_sheet_status() == "pending"
        assert store.load_pending_tx(stale_tx) is None
        assert is_chat_fallback(stale_tx) is False

    store.approve_plan(actor="student")
    with pytest.raises(WorkflowGateError, match="unapproved or changed"):
        execute_confirmed_payload(store, {"kind": "writing_sheet_skip", "reason": "no sha"})
    assert store.get_writing_sheet_status() == "pending"


def test_transient_confirm_error_preserves_chat_fallback_while_crash_prevents_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.mcp import confirm_mw, transactions
    from essay_writer.mcp.tx_fallback import mark_chat_fallback

    setup_workspace(tmp_path, monkeypatch)
    seq_id, store, _ = _seed_approved_essay("DUR301", 1, approve_plan=False)
    elicit_caps = {"elicitation": {"form": {}}}

    staged = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
        client_capabilities=elicit_caps,
    )
    assert staged.is_error is False and staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])
    mark_chat_fallback(tx_id, reason="host_declined_popup")

    real_exec = transactions.execute_confirmed_payload

    def _transient_io(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise OSError("transient disk hiccup")

    with monkeypatch.context() as mp:
        mp.setattr(transactions, "execute_confirmed_payload", _transient_io)
        failed = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
            client_capabilities=elicit_caps,
        )
    assert failed.is_error is True
    assert store.load_pending_tx(tx_id) is not None
    assert is_chat_fallback(tx_id) is True

    retry = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
        client_capabilities=elicit_caps,
    )
    assert retry.is_error is False, retry.structured_content
    assert store.is_plan_approved() is True
    assert store.load_pending_tx(tx_id) is None
    assert is_chat_fallback(tx_id) is False

    # F10a: crash or post-commit error after approve_plan commits leaves pending_tx consumed.
    seq2, store2, _ = _seed_approved_essay("DUR302", 1, approve_plan=False)
    staged2 = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq2, "stage_preview": True},
    )
    assert staged2.is_error is False and staged2.structured_content is not None
    tx2 = str(staged2.structured_content["data"]["tx_id"])

    def _commit_then_error(payload: dict[str, Any]) -> dict[str, Any]:
        real_exec(store2, payload, tx_id=tx2)
        raise RuntimeError("crash after commit")

    with pytest.raises(RuntimeError, match="crash after commit"):
        confirm_mw.resolve_pending_action(
            store2,
            tx2,
            decision="confirm",
            on_confirm=_commit_then_error,
        )
    assert store2.is_plan_approved() is True
    assert store2.load_pending_tx(tx2) is None


def test_corrupt_db_backup_restore_recovers_unarchived_and_refuses_archived_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.diagnostics.pack_backup import create_sequence_backup
    from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir

    setup_workspace(tmp_path, monkeypatch)
    seq_id, store, seq_folder = _seed_approved_essay("DUR401", 1, approve_plan=True)
    snap = create_sequence_backup(seq_id, reason="good")
    orig_contract = store.load_contract()
    assert orig_contract is not None

    # Corrupt live sequence.db -> MCP restore recovers cleanly.
    store.db_path.write_bytes(b"CORRUPT-TORN-BYTES")
    rec = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "mode": "restore",
            "essay_id": seq_id,
            "snapshot": snap["snapshot_id"],
        },
    )
    assert rec.is_error is False, rec.structured_content
    assert rec.structured_content is not None
    assert rec.structured_content["data"]["recovered_corrupt_db"] is True
    restored_contract = store.load_contract()
    assert restored_contract is not None and restored_contract.question == orig_contract.question

    # Corrupt DB + module-level archived.json MUST fail closed with version-archived-readonly.
    store.db_path.write_bytes(b"CORRUPT-TORN-BYTES")
    mod_marker = essay_dir("DUR401") / ARCHIVED_NAME
    mod_marker.write_text('{"archived": true}\n', encoding="utf-8")
    ref_mod = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "mode": "restore",
            "essay_id": seq_id,
            "snapshot": snap["snapshot_id"],
        },
    )
    assert ref_mod.is_error is True and ref_mod.structured_content is not None
    assert ref_mod.structured_content["error_code"] == "version-archived-readonly"
    assert store.db_path.read_bytes() == b"CORRUPT-TORN-BYTES"
    mod_marker.unlink()

    # Corrupt DB + version-level archived.json MUST fail closed with version-archived-readonly.
    ver_marker = seq_folder / ARCHIVED_NAME
    ver_marker.write_text('{"archived": true}\n', encoding="utf-8")
    ref_ver = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "mode": "restore",
            "essay_id": seq_id,
            "snapshot": snap["snapshot_id"],
        },
    )
    assert ref_ver.is_error is True and ref_ver.structured_content is not None
    assert ref_ver.structured_content["error_code"] == "version-archived-readonly"
    assert store.db_path.read_bytes() == b"CORRUPT-TORN-BYTES"
    ver_marker.unlink()

    # Symlinked sequence.db MUST still refuse with symlink-refused.
    outside_db = tmp_path / "outside.db"
    outside_db.write_bytes(b"CORRUPT-TORN-BYTES")
    store.db_path.unlink()
    store.db_path.symlink_to(outside_db)
    ref_sym = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "mode": "restore",
            "essay_id": seq_id,
            "snapshot": snap["snapshot_id"],
        },
    )
    assert ref_sym.is_error is True and ref_sym.structured_content is not None
    assert ref_sym.structured_content["error_code"] == "symlink-refused"
    assert outside_db.read_bytes() == b"CORRUPT-TORN-BYTES"


def test_stale_claimed_files_are_swept_safely_without_touching_live_or_symlink_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import time

    from essay_writer.mcp.confirm_mw import load_module_delete_action, load_roll_forward_action

    ws = setup_workspace(tmp_path, monkeypatch)
    outside = tmp_path / "outside-claim.json"
    outside.write_text("keep\n", encoding="utf-8")

    for dirname, loader in (
        (".pending-module-delete", load_module_delete_action),
        (".pending-rollforward", load_roll_forward_action),
    ):
        pdir = ws / dirname
        pdir.mkdir(parents=True, exist_ok=True)
        dead_claim = pdir / ".claimed-tx-0123456789abcdef-999999-deadbeef.json"
        dead_claim.write_text("{}\n", encoding="utf-8")
        old_ts = time.time() - 7200
        os.utime(dead_claim, (old_ts, old_ts))

        live_claim = pdir / f".claimed-tx-1111111111111111-{os.getpid()}-cafebabe.json"
        live_claim.write_text("{}\n", encoding="utf-8")

        sym_claim = pdir / ".claimed-tx-2222222222222222-999999-beefcafe.json"
        sym_claim.symlink_to(outside)

        assert loader("tx-aaaaaaaaaaaaaaaa") is None
        assert not dead_claim.exists()
        assert live_claim.is_file()
        assert sym_claim.is_symlink()
        assert outside.read_text(encoding="utf-8") == "keep\n"

        live_claim.unlink()
        sym_claim.unlink()
        assert loader("tx-aaaaaaaaaaaaaaaa") is None
        assert not pdir.exists()
