"""Tests for worker-thread offloading and scrubbed MCP notifications/progress."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace, write_standard_pdf
from mcp import types
from mcp.client.session import ClientSession
from mcp.shared.message import SessionMessage

import essay_writer.mcp.server_vnext as server_vnext
import essay_writer.research.search as research_search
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
from essay_writer.domain.progress import (
    bind_progress_reporter,
    current_progress_reporter,
    report_progress,
)
from essay_writer.engine.add_pdf import add_verified_pdf_source
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import check_downloaded_pdfs, verify_and_open_evidence
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.research_ops import ResearchProviders
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.progress import (
    MAX_PROGRESS_MESSAGE_CHARS,
    MAX_PROGRESS_TOKEN_CHARS,
    build_mcp_progress_reporter,
    extract_progress_token,
    run_sync_with_progress,
    sanitize_progress_message,
)
from essay_writer.mcp.server_vnext import (
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_writer_tool_async,
)
from essay_writer.research.downloads import run_downloads
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import (
    bind_workspace_root,
    bound_workspace_root,
    sequence_dir,
)


def _assert_no_raw_path_or_url(
    messages: list[str], *, forbidden_substrings: tuple[str, ...] = ()
) -> None:
    for msg in messages:
        assert msg.strip(), "Progress message must be non-empty plain English"
        assert "http://" not in msg.lower(), f"Raw URL leaked in progress: {msg!r}"
        assert "https://" not in msg.lower(), f"Raw URL leaked in progress: {msg!r}"
        assert "/Users/" not in msg and "/home/" not in msg, f"Raw path leaked in progress: {msg!r}"
        assert "\\" not in msg, f"Raw backslash path leaked in progress: {msg!r}"
        for token in forbidden_substrings:
            assert token not in msg, f"Unexpected raw token {token!r} in progress: {msg!r}"


def test_domain_progress_port_noop_nesting_validation_and_error_swallowing() -> None:
    assert current_progress_reporter() is None
    # Unbound report_progress is a silent no-op.
    report_progress(1, 3, "Ignored without reporter")

    outer_events: list[tuple[int, int | None, str]] = []
    inner_events: list[tuple[int, int | None, str]] = []

    def outer(progress: int, total: int | None, message: str) -> None:
        outer_events.append((progress, total, message))

    def inner(progress: int, total: int | None, message: str) -> None:
        inner_events.append((progress, total, message))

    with bind_progress_reporter(outer):
        assert current_progress_reporter() is outer
        report_progress(1, 4, "Outer step 1")

        # Invalid progress values (bool, negative, float, str, None) are safely ignored.
        report_progress(True, 4, "bad bool")  # type: ignore[arg-type]
        report_progress(False, 4, "bad bool")  # type: ignore[arg-type]
        report_progress(-1, 4, "negative")
        report_progress("2", 4, "string")  # type: ignore[arg-type]
        report_progress(1.5, 4, "float")  # type: ignore[arg-type]

        # Invalid total values are dropped to None without crashing.
        report_progress(2, True, "bool total")  # type: ignore[arg-type]
        report_progress(3, -5, "negative total")
        report_progress(4, "5", "string total")  # type: ignore[arg-type]

        with bind_progress_reporter(inner):
            assert current_progress_reporter() is inner
            report_progress(1, 2, "Inner step 1")
            with bind_progress_reporter(None):
                assert current_progress_reporter() is None
                report_progress(2, 2, "Suppressed")
            assert current_progress_reporter() is inner

        assert current_progress_reporter() is outer
        report_progress(5, None, "Outer final")

    assert current_progress_reporter() is None
    assert outer_events == [
        (1, 4, "Outer step 1"),
        (2, None, "bool total"),
        (3, None, "negative total"),
        (4, None, "string total"),
        (5, None, "Outer final"),
    ]
    assert inner_events == [(1, 2, "Inner step 1")]

    # Exceptions inside a reporter are swallowed so tool calls never break.
    def broken(_progress: int, _total: int | None, _message: str) -> None:
        raise RuntimeError("reporter exploded")

    with bind_progress_reporter(broken):
        report_progress(1, 1, "Should not raise")
    assert current_progress_reporter() is None


def test_extract_progress_token_and_capability_isolation() -> None:
    assert extract_progress_token(None) is None
    assert extract_progress_token(SimpleNamespace(meta=None)) is None
    assert extract_progress_token(SimpleNamespace(meta={})) is None

    # Mapping camelCase & snake_case (MCP 2.3 RequestParamsMeta uses progress_token).
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": "tok-1"})) == "tok-1"
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": "  tok-2  "})) == "tok-2"
    assert extract_progress_token(SimpleNamespace(meta={"progress_token": 7})) == 7
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": 0})) == 0

    # Attribute camelCase & snake_case.
    assert (
        extract_progress_token(SimpleNamespace(meta=SimpleNamespace(progressToken="attr-tok")))
        == "attr-tok"
    )
    assert extract_progress_token(SimpleNamespace(meta=SimpleNamespace(progress_token=42))) == 42

    # Strictly reject bool, empty/whitespace, oversized, float, and non-scalar tokens.
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": True})) is None
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": False})) is None
    assert extract_progress_token(SimpleNamespace(meta={"progress_token": True})) is None
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": ""})) is None
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": "   "})) is None
    assert (
        extract_progress_token(
            SimpleNamespace(meta={"progressToken": "x" * (MAX_PROGRESS_TOKEN_CHARS + 1)})
        )
        is None
    )
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": 1.5})) is None
    assert extract_progress_token(SimpleNamespace(meta={"progressToken": ["a"]})) is None

    # _extract_request_capabilities must remain untouched and exclude progressToken.
    ctx_with_caps = SimpleNamespace(
        session=SimpleNamespace(client_capabilities={"elicitation": {"form": {}}}),
        meta={"progressToken": "tok-secret", "progress_token": "tok-secret-2"},
    )
    extracted_caps = server_vnext._extract_request_capabilities(ctx_with_caps)
    assert extracted_caps is not None
    assert "progressToken" not in extracted_caps
    assert "progress_token" not in extracted_caps


def test_sanitize_progress_message_scrubs_secrets_paths_controls_and_bypass_shapes() -> None:
    fake_sk = "sk" + "-liveSecretToken9876543210"
    fake_xai = "xai" + "-fakeSecretValue999999"
    fake_ghp = "ghp" + "_abcdefghij1234567890"
    fake_google = "AIza" + "SyDummyGoogleKey1234567890"
    fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"

    samples = [
        (f"Using key {fake_sk}", fake_sk),
        (f"Using xai {fake_xai}", fake_xai),
        (f"GitHub {fake_ghp}", fake_ghp),
        (f"Google {fake_google}", fake_google),
        (f"AWS {fake_aws}", fake_aws),
        ("Authorization: Bearer superSecretBearerToken12345", "superSecretBearerToken12345"),
        ("Contact alice@example.com for details", "alice@example.com"),
        ("Fetch https://alice:topSecretPass@example.com/paper.pdf", "topSecretPass"),
        ("Reading /Users/alice/Documents/draft.pdf", "/Users/alice"),
        ("Reading /home/bob/private/notes.pdf", "/home/bob"),
        (r"Reading C:\Users\alice\Documents\paper.pdf", r"C:\Users\alice"),
        # Bypass probe: BiDi / control character injected inside secret or home path.
        ("Key sk-\u202eliveSecretToken9876543210 here", "liveSecretToken9876543210"),
        ("Path /Users/\u202ealice/secret.pdf", "/Users/alice"),
        ("Path /Users/\x00bob/secret.pdf", "/Users/bob"),
    ]
    for raw, forbidden in samples:
        cleaned = sanitize_progress_message(raw)
        assert forbidden not in cleaned, f"{forbidden!r} leaked in {cleaned!r}"

    # Whitespace normalization, control/BiDi stripping, and length cap.
    messy = "Line 1\r\n\tLine 2\x00\x1b\x7f\x85\u202e\u2066   extra   spaces"
    assert sanitize_progress_message(messy) == "Line 1 Line 2 extra spaces"

    oversized = "Checking paper " + ("word " * 100)
    truncated = sanitize_progress_message(oversized)
    assert len(truncated) <= MAX_PROGRESS_MESSAGE_CHARS
    assert truncated.startswith("Checking paper")


def test_build_mcp_progress_reporter_rejects_invalid_tokens_and_missing_session() -> None:
    class _DummySession:
        async def send_progress_notification(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    sess = _DummySession()
    sample_id = "tok"
    blank_id = "   "
    assert build_mcp_progress_reporter(session=None, progress_token=sample_id) is None
    assert build_mcp_progress_reporter(session=object(), progress_token=sample_id) is None
    assert build_mcp_progress_reporter(session=sess, progress_token=None) is None
    assert build_mcp_progress_reporter(session=sess, progress_token=True) is None
    assert build_mcp_progress_reporter(session=sess, progress_token=False) is None
    assert build_mcp_progress_reporter(session=sess, progress_token="") is None
    assert build_mcp_progress_reporter(session=sess, progress_token=blank_id) is None
    assert (
        build_mcp_progress_reporter(
            session=sess,
            progress_token="a" * (MAX_PROGRESS_TOKEN_CHARS + 1),
        )
        is None
    )


def test_writer_server_offloads_and_streams_live_scrubbed_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        c2s_send, c2s_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        s2c_send, s2c_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)

        main_thread_id = threading.get_ident()
        worker_thread_ids: list[int] = []
        live_ack = threading.Event()
        received: list[tuple[float, float | None, str | None]] = []
        fake_sk = "sk" + "-liveProgressSecret9876543210"

        def _blocking_dispatch(
            name: str,
            arguments: Any = None,
            *,
            client_capabilities: Any = None,
            protocol_version: str | None = None,
        ) -> types.CallToolResult:
            del arguments, client_capabilities, protocol_version
            worker_thread_ids.append(threading.get_ident())
            report_progress(1, 2, f"Step 1 from /Users/alice/doc.pdf with {fake_sk}\nsecond line")
            # Would deadlock if handler blocked the event loop!
            assert live_ack.wait(timeout=3.0), (
                "Event loop was blocked while waiting for live progress"
            )
            report_progress(2, 2, "Step 2 finished")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Health check ok.")],
                structured_content={
                    "ok": True,
                    "tool": name,
                    "action": "health",
                    "summary": "Health check ok.",
                },
                is_error=False,
            )

        monkeypatch.setattr(server_vnext, "dispatch_writer_tool", _blocking_dispatch)
        srv = build_vnext_writer_server()

        async def _progress_cb(progress: float, total: float | None, message: str | None) -> None:
            received.append((progress, total, message))
            if progress == 1.0:
                live_ack.set()

        async def _serve() -> None:
            await srv.run(c2s_recv, s2c_send, srv.create_initialization_options())

        with anyio.fail_after(5.0):
            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve)
                async with ClientSession(s2c_recv, c2s_send) as client:
                    await client.initialize()
                    # Call WITH progress_callback -> receives live scrubbed notifications.
                    res_with = await client.call_tool(
                        "essay_system",
                        {"action": "health"},
                        progress_callback=_progress_cb,
                    )
                    assert isinstance(res_with, types.CallToolResult)
                    assert res_with.is_error is False
                    assert res_with.structured_content is not None
                    assert res_with.structured_content["ok"] is True
                await c2s_send.aclose()
                await s2c_send.aclose()
                tg.cancel_scope.cancel()

        assert worker_thread_ids and worker_thread_ids[0] != main_thread_id
        assert len(received) == 2
        assert received[0][0] == 1.0
        assert received[0][1] == 2.0
        first_msg = received[0][2] or ""
        assert "/Users/alice" not in first_msg
        assert fake_sk not in first_msg
        assert "\n" not in first_msg
        assert "Step 1" in first_msg
        assert received[1] == (2.0, 2.0, "Step 2 finished")

    anyio.run(_run)


def test_writer_server_missing_progress_token_is_graceful_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    async def _run() -> None:
        c2s_send, c2s_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        s2c_send, s2c_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        srv = build_vnext_writer_server()

        async def _serve() -> None:
            await srv.run(c2s_recv, s2c_send, srv.create_initialization_options())

        with anyio.fail_after(5.0):
            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve)
                async with ClientSession(s2c_recv, c2s_send) as client:
                    await client.initialize()
                    res = await client.call_tool("essay_system", {"action": "health"})
                    assert isinstance(res, types.CallToolResult)
                    assert res.is_error is False
                    assert res.structured_content is not None
                    assert res.structured_content["ok"] is True
                    assert res.structured_content["data"]["health"]["alive"] is True
                await c2s_send.aclose()
                await s2c_send.aclose()
                tg.cancel_scope.cancel()

    anyio.run(_run)


def test_reviewer_server_offloads_and_forwards_live_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        c2s_send, c2s_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        s2c_send, s2c_recv = anyio.create_memory_object_stream[SessionMessage | Exception](32)

        main_thread_id = threading.get_ident()
        worker_thread_ids: list[int] = []
        live_ack = threading.Event()
        received: list[tuple[float, float | None, str | None]] = []

        def _blocking_reviewer(
            name: str,
            arguments: Any = None,
        ) -> types.CallToolResult:
            del arguments
            worker_thread_ids.append(threading.get_ident())
            report_progress(1, 2, "Inspecting essay draft")
            assert live_ack.wait(timeout=3.0), "Reviewer handler blocked the event loop"
            report_progress(2, 2, "Finished draft inspection")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Review inspection complete.")],
                structured_content={
                    "ok": True,
                    "tool": name,
                    "action": "inspect",
                    "summary": "Review inspection complete.",
                },
                is_error=False,
            )

        monkeypatch.setattr(server_vnext, "dispatch_reviewer_tool", _blocking_reviewer)
        srv = build_vnext_reviewer_server()

        async def _progress_cb(progress: float, total: float | None, message: str | None) -> None:
            received.append((progress, total, message))
            if progress == 1.0:
                live_ack.set()

        async def _serve() -> None:
            await srv.run(c2s_recv, s2c_send, srv.create_initialization_options())

        with anyio.fail_after(5.0):
            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve)
                async with ClientSession(s2c_recv, c2s_send) as client:
                    await client.initialize()
                    res = await client.call_tool(
                        "essay_review",
                        {"action": "inspect", "essay_id": "URB7010-1"},
                        progress_callback=_progress_cb,
                    )
                    assert isinstance(res, types.CallToolResult)
                    assert res.is_error is False
                    assert res.structured_content is not None
                    assert res.structured_content["ok"] is True
                await c2s_send.aclose()
                await s2c_send.aclose()
                tg.cancel_scope.cancel()

        assert worker_thread_ids and worker_thread_ids[0] != main_thread_id
        assert received == [
            (1.0, 2.0, "Inspecting essay draft"),
            (2.0, 2.0, "Finished draft inspection"),
        ]

    anyio.run(_run)


def test_failing_and_closed_transport_never_breaks_or_hangs_tool_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> Any:
        send_calls = 0

        class _FailingSession:
            async def send_progress_notification(self, *_args: Any, **_kwargs: Any) -> None:
                nonlocal send_calls
                send_calls += 1
                raise anyio.ClosedResourceError

        loop_token = anyio.lowlevel.current_token()
        fail_id = "tok-fail"
        reporter = build_mcp_progress_reporter(
            session=_FailingSession(),
            progress_token=fail_id,
            related_request_id="req-1",
            loop_token=loop_token,
        )
        assert reporter is not None

        def _emitting_dispatch(
            name: str,
            arguments: Any = None,
            *,
            client_capabilities: Any = None,
            protocol_version: str | None = None,
        ) -> types.CallToolResult:
            del arguments, client_capabilities, protocol_version
            for i in range(1, 6):
                report_progress(i, 5, f"Step {i}")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Done.")],
                structured_content={
                    "ok": True,
                    "tool": name,
                    "action": "health",
                    "summary": "Done.",
                },
                is_error=False,
            )

        monkeypatch.setattr(server_vnext, "dispatch_writer_tool", _emitting_dispatch)
        res = await dispatch_writer_tool_async(
            "essay_system",
            {"action": "health"},
            progress_reporter=reporter,
        )
        assert res.is_error is False
        assert res.structured_content is not None
        assert res.structured_content["ok"] is True
        # Stops emitting after first transport error without raising or hanging.
        assert send_calls == 1
        return loop_token

    finished_loop_token = anyio.run(_run)

    # Emitting against an already-closed event loop token also degrades cleanly to no-op.
    class _OkSession:
        async def send_progress_notification(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    closed_loop_id = "tok-closed-loop"
    late_reporter = build_mcp_progress_reporter(
        session=_OkSession(),
        progress_token=closed_loop_id,
        loop_token=finished_loop_token,
    )
    assert late_reporter is not None
    late_reporter(1, 2, "After loop closed")
    late_reporter(2, 2, "Still silent")


def test_check_downloaded_pdfs_emits_per_pdf_plain_english_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB9010-1"
    folder = sequence_dir("URB9010", 1)
    write_standard_pdf(folder, "sources/smith-2023.pdf", [["12", "Congestion study."]])
    write_standard_pdf(folder, "sources/jones-2024.pdf", [["4", "Transit equity."]])

    events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: events.append((p, t, m))):
        report = check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)

    assert report["downloaded_count"] == 2
    assert events == [
        (1, 2, "Checked 1 of 2 PDFs"),
        (2, 2, "Checked 2 of 2 PDFs"),
    ]
    _assert_no_raw_path_or_url(
        [m for _, _, m in events],
        forbidden_substrings=("smith-2023.pdf", "jones-2024.pdf", str(folder)),
    )


def test_add_verified_pdf_source_emits_coarse_plain_english_milestones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "URB9020-1"
    folder = sequence_dir("URB9020", 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()

    external_dir = tmp_path / "downloads"
    external_dir.mkdir()
    pdf_path = external_dir / "patel-2024.pdf"
    pdf_path.write_bytes(
        make_standard_pdf(
            [
                ["10", "Electric Bus Depots", "Depot charging lowered morning emissions."],
                ["11", "Off-peak tariffs cut utility expenses."],
            ]
        )
    )

    providers = ResearchProviders(
        check_two_registry_existence=lambda **_kw: {
            "offline_skipped": True,
            "checked_registries": [],
            "confirmed_registries": [],
            "retracted_by_registry": False,
        }
    )

    events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: events.append((p, t, m))):
        added = add_verified_pdf_source(
            store,
            source_path=str(pdf_path),
            author="Patel, R.",
            year=2024,
            title="Electric Bus Depots",
            providers=providers,
            base_dir=folder,
        )

    assert added.source_id == "S1"
    assert len(events) == 4
    assert [p for p, _, _ in events] == [1, 2, 3, 4]
    assert all(t == 4 for _, t, _ in events)
    _assert_no_raw_path_or_url(
        [m for _, _, m in events],
        forbidden_substrings=("patel-2024.pdf", str(pdf_path), str(folder)),
    )


def test_compile_deliverables_emits_coarse_plain_english_milestones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB9030-1"
    folder = sequence_dir("URB9030", 1)
    write_standard_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "12",
                "Urban Congestion Pricing",
                "Peak traffic dropped by 18 percent across the inner cordon.",
            ],
            ["13", "Bus lane travel times improved across monitored corridors."],
        ],
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does congestion pricing cut urban emissions?",
        word_band=WordBand(min_words=15, max_words=2000, target_words=200),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", "URB9030"), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Critical synthesis",
                weight_percent=100.0,
                top_band_description="Integrates empirical evidence clearly.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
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
                    printed_pages=("12", "13"),
                    quotes=("Peak traffic dropped by 18 percent across the inner cordon.",),
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12-13",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion pricing reduces peak inner-city traffic.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Inner-city pricing cuts rush-hour cars.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")
    commit_section(
        store,
        section_id="sec-1",
        heading="Introduction",
        title="Urban Congestion Pricing",
        body_markdown=(
            "Inner-city road pricing cuts rush-hour car traffic and speeds up buses [@S1, p. 12]. "
            "Monitored corridors recorded faster bus lane travel times throughout peak hours [@S1, p. 13]."
        ),
        actor="assistant",
    )
    ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(ctx, passed=True)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(ctx.manuscript.ir_sha256, actor="student")

    events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: events.append((p, t, m))):
        compiled = compile_deliverables(seq_id, store=store)

    assert compiled.docx_path.is_file()
    assert len(events) == 4
    assert [p for p, _, _ in events] == [1, 2, 3, 4]
    assert all(t == 4 for _, t, _ in events)
    _assert_no_raw_path_or_url(
        [m for _, _, m in events],
        forbidden_substrings=(str(folder), compiled.docx_path.name, "smith-2023.pdf"),
    )


@pytest.mark.parametrize(
    "urls",
    [
        # Single host -> workers == 1 path
        ["https://host-a.example.org/p1.pdf", "https://host-a.example.org/p2.pdf"],
        # Distinct hosts -> workers > 1 ThreadPoolExecutor path
        ["https://host-a.example.org/p1.pdf", "https://host-b.example.org/p2.pdf"],
    ],
)
def test_run_downloads_emits_on_main_worker_thread_without_raw_urls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    urls: list[str],
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB9040-1"
    sequence_dir("URB9040", 1).mkdir(parents=True, exist_ok=True)
    pdf_bytes = make_standard_pdf([["1", "Sample open access paper text."]])

    def _fake_fetch(url: str) -> tuple[int, str | None, bytes]:
        if url.endswith("p1.pdf"):
            return 200, "application/pdf", pdf_bytes
        return 404, "text/html", b"<html>Not Found</html>"

    candidates = [
        {"url": urls[0], "doi": "10.1000/p1", "title": "Paper One"},
        {"url": urls[1], "doi": "10.1000/p2", "title": "Paper Two"},
    ]

    main_tid = threading.get_ident()
    reporter_tids: list[int] = []
    events: list[tuple[int, int | None, str]] = []

    def _capture(progress: int, total: int | None, message: str) -> None:
        reporter_tids.append(threading.get_ident())
        events.append((progress, total, message))

    with bind_progress_reporter(_capture):
        summary = run_downloads(seq_id, candidates, fetch=_fake_fetch)

    assert summary["ok"] is True
    assert len(summary["papers"]) == 1
    assert reporter_tids and all(tid == main_tid for tid in reporter_tids)
    assert events[-2:] == [
        (1, 2, "Checked 1 of 2 papers (1 PDF saved)"),
        (2, 2, "Checked 2 of 2 papers (1 PDF saved)"),
    ]
    _assert_no_raw_path_or_url(
        [m for _, _, m in events],
        forbidden_substrings=("host-a.example.org", "host-b.example.org", "10.1000/p1"),
    )


def test_essay_dig_emits_plain_english_search_and_save_milestones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB9050-1"
    sequence_dir("URB9050", 1).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        research_search,
        "openalex_search",
        lambda query, cursor=None: {
            "called": True,
            "hits": [
                {
                    "title": "Urban Bus Lanes",
                    "year": "2023",
                    "doi": "10.1000/bus1",
                    "authors": ["Smith, J."],
                    "source": "openalex",
                }
            ],
            "row_count": 1,
        },
    )
    monkeypatch.setattr(
        research_search,
        "consensus_search",
        lambda query, page=None: {"called": False, "tier": None, "hits": [], "remind": ""},
    )

    preview_events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: preview_events.append((p, t, m))):
        preview = research_search.essay_dig(
            seq_id,
            "urban bus lanes",
            step="preview",
            question="Do urban bus lanes reduce rush-hour delays?",
            gather_floor=1,
        )

    assert preview["ok"] is True
    assert len(preview_events) >= 2
    assert [p for p, _, _ in preview_events] == sorted(p for p, _, _ in preview_events)
    _assert_no_raw_path_or_url(
        [m for _, _, m in preview_events],
        forbidden_substrings=("10.1000/bus1", "openalex.org"),
    )

    save_events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: save_events.append((p, t, m))):
        saved = research_search.essay_dig(
            seq_id,
            "urban bus lanes",
            step="save",
            previewFingerprint=preview["previewFingerprint"],
            question="Do urban bus lanes reduce rush-hour delays?",
            gather_floor=1,
        )

    assert saved["ok"] is True
    assert len(save_events) >= 1
    assert [p for p, _, _ in save_events] == sorted(p for p, _, _ in save_events)
    _assert_no_raw_path_or_url(
        [m for _, _, m in save_events],
        forbidden_substrings=("10.1000/bus1", str(tmp_path)),
    )


def test_mrtr_2026_07_28_paths_offload_to_worker_thread_with_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        main_tid = threading.get_ident()
        tids: dict[str, int] = {}
        emitted: list[tuple[float, float | None, str | None]] = []

        class _RecordingSession:
            protocol_version: ClassVar[str] = "2026-07-28"
            client_capabilities: ClassVar[dict[str, Any]] = {"elicitation": {"form": {}}}

            async def send_progress_notification(
                self,
                progress_token: str | int,
                progress: float,
                total: float | None = None,
                message: str | None = None,
                related_request_id: Any = None,
            ) -> None:
                del progress_token, related_request_id
                emitted.append((progress, total, message))

        def _fake_dispatch(
            name: str,
            arguments: Any = None,
            *,
            client_capabilities: Any = None,
            protocol_version: str | None = None,
        ) -> types.CallToolResult:
            del arguments, client_capabilities, protocol_version
            tids["dispatch"] = threading.get_ident()
            report_progress(1, 2, "Preparing preview")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Preview ready.")],
                structured_content={
                    "ok": True,
                    "tool": name,
                    "action": "approve_plan",
                    "summary": "Preview ready.",
                    "essay_id": "URB9060-1",
                    "data": {"staged": True, "tx_id": "tx-1"},
                },
                is_error=False,
            )

        def _fake_load_staged(result: Any, *, arguments: Any = None) -> tuple[Any, Any, Any]:
            del result, arguments
            tids["load_staged"] = threading.get_ident()
            report_progress(2, 2, "Loading confirmation preview")
            return None, None, None

        def _fake_resolve_mrtr(**kwargs: Any) -> types.CallToolResult:
            tids["resolve_mrtr"] = threading.get_ident()
            report_progress(1, 1, "Applying confirmation")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Confirmed.")],
                structured_content={
                    "ok": True,
                    "tool": kwargs["tool_name"],
                    "action": "approve_plan",
                    "summary": "Confirmed.",
                },
                is_error=False,
            )

        monkeypatch.setattr(server_vnext, "dispatch_writer_tool", _fake_dispatch)
        monkeypatch.setattr(server_vnext, "_load_staged_pending", _fake_load_staged)
        monkeypatch.setattr(server_vnext, "_resolve_mrtr_resumption", _fake_resolve_mrtr)

        srv = build_vnext_writer_server()
        call_handler = srv.get_request_handler("tools/call")
        assert call_handler is not None

        ctx = SimpleNamespace(
            session=_RecordingSession(),
            protocol_version="2026-07-28",
            request_id="req-mrtr-1",
            meta={"progressToken": "mrtr-tok"},
        )
        res1 = await call_handler.handler(
            ctx,
            types.CallToolRequestParams(
                name="essay_research",
                arguments={"action": "approve_plan", "essay_id": "URB9060-1"},
            ),
        )
        assert isinstance(res1, types.CallToolResult) and res1.is_error is False

        res2 = await call_handler.handler(
            ctx,
            types.CallToolRequestParams(
                name="essay_research",
                arguments={"action": "approve_plan", "essay_id": "URB9060-1"},
                request_state="tx-1",
                input_responses={
                    "confirm": types.ElicitResult(action="accept", content={"decision": "confirm"})
                },
            ),
        )
        assert isinstance(res2, types.CallToolResult) and res2.is_error is False

        assert tids["dispatch"] != main_tid
        assert tids["load_staged"] != main_tid
        assert tids["resolve_mrtr"] != main_tid
        assert emitted == [
            (1.0, 2.0, "Preparing preview"),
            (2.0, 2.0, "Loading confirmation preview"),
            (1.0, 1.0, "Applying confirmation"),
        ]

    anyio.run(_run)


def test_dispatch_writer_tool_async_keeps_elicitation_on_event_loop_and_offloads_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        main_tid = threading.get_ident()
        tids: dict[str, int] = {}
        events: list[tuple[int, int | None, str]] = []

        def _fake_dispatch(
            name: str,
            arguments: Any = None,
            *,
            client_capabilities: Any = None,
            protocol_version: str | None = None,
        ) -> types.CallToolResult:
            del arguments, client_capabilities, protocol_version
            tids["dispatch"] = threading.get_ident()
            report_progress(1, 3, "Staging action")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Staged.")],
                structured_content={
                    "ok": True,
                    "tool": name,
                    "action": "approve_plan",
                    "summary": "Staged.",
                    "essay_id": "URB9061-1",
                    "data": {"staged": True, "tx_id": "tx-elicit-1"},
                },
                is_error=False,
            )

        def _fake_load_staged(result: Any, *, arguments: Any = None) -> tuple[Any, Any, Any]:
            del result, arguments
            tids["load_staged"] = threading.get_ident()
            report_progress(2, 3, "Checking staged action")
            return SimpleNamespace(summary="Approve plan"), "pending_tx", None

        async def _fake_elicit(*_args: Any, **_kwargs: Any) -> Any:
            tids["elicit"] = threading.get_ident()
            return SimpleNamespace(
                decision="confirm",
                note="",
                other_stage="",
                fallback_reason="",
            )

        def _fake_resolve_staged(**kwargs: Any) -> types.CallToolResult:
            tids["resolve"] = threading.get_ident()
            report_progress(3, 3, "Saved approved plan")
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Approved.")],
                structured_content={
                    "ok": True,
                    "tool": kwargs["tool"],
                    "action": kwargs["action"],
                    "summary": "Approved.",
                },
                is_error=False,
            )

        monkeypatch.setattr(server_vnext, "dispatch_writer_tool", _fake_dispatch)
        monkeypatch.setattr(server_vnext, "_load_staged_pending", _fake_load_staged)
        monkeypatch.setattr(server_vnext, "attempt_form_elicitation", _fake_elicit)
        monkeypatch.setattr(server_vnext, "resolve_staged_tx", _fake_resolve_staged)

        res = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": "URB9061-1"},
            progress_reporter=lambda p, t, m: events.append((p, t, m)),
        )
        assert res.is_error is False
        assert tids["dispatch"] != main_tid
        assert tids["load_staged"] != main_tid
        assert tids["elicit"] == main_tid
        assert tids["resolve"] != main_tid
        assert events == [
            (1, 3, "Staging action"),
            (2, 3, "Checking staged action"),
            (3, 3, "Saved approved plan"),
        ]

    anyio.run(_run)


def test_refusal_paths_and_workspace_root_propagation_with_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "URB9070-1"
    folder = sequence_dir("URB9070", 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()

    # Refusal in compile_deliverables stops at milestone 1 without emitting later steps.
    compile_events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: compile_events.append((p, t, m))):
        with pytest.raises(CompileError):
            compile_deliverables(seq_id, store=store)
    assert compile_events == [(1, 4, "Checking draft readiness")]

    # Refusal in add_verified_pdf_source stops at milestone 1 on invalid PDF.
    bad_pdf = tmp_path / "not-a-pdf.pdf"
    bad_pdf.write_bytes(b"<html>not a pdf</html>")
    add_events: list[tuple[int, int | None, str]] = []
    with bind_progress_reporter(lambda p, t, m: add_events.append((p, t, m))):
        with pytest.raises(ValueError, match="PDF"):
            add_verified_pdf_source(store, source_path=str(bad_pdf), base_dir=folder)
    assert add_events == [(1, 4, "Checking PDF file")]

    # run_sync_with_progress propagates thread-bound workspace root into worker thread.
    custom_root = tmp_path / "bound-root"
    custom_root.mkdir()
    bind_workspace_root(custom_root)
    try:

        async def _check_bound() -> Path | None:
            return await run_sync_with_progress(None, bound_workspace_root)

        seen_root = anyio.run(_check_bound)
        assert seen_root == custom_root.resolve()
    finally:
        bind_workspace_root(None)
