"""Comprehensive tests for SEP-1865 Sources & Citations MCP App wiring."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

import anyio
import jsonschema
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

from essay_ui import (
    UI_SOURCES_ENV_VAR,
    UI_SOURCES_MIME,
    UI_SOURCES_URI,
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
    ManuscriptIR,
    ReviewVerdict,
    RubricRow,
    SectionIR,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.evidence_verify import resolve_verified_pdf_uri
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_NAMES,
    ALL_WRITER_TOOL_SPECS,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_SPECS,
)
from essay_writer.mcp.server_vnext import (
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    essay_dir,
    sequence_dir,
    uploads_dir,
)

_REPO_SRC = str(Path(__file__).resolve().parents[1] / "src")


def _make_contract(
    *,
    question: str = "Evaluate urban transit pricing policy.",
    referencing_style: str = "apa7",
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question=question,
        referencing_style=referencing_style,
        word_band=WordBand(min_words=900, target_words=1000, max_words=1100),
        cover_spec=CoverSpec(
            required_fields=("module_code",),
            optional_fields=(),
        ),
        required_headings=("Introduction", "Analysis", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Critically synthesises peer-reviewed sources.",
            ),
        ),
        gather_floor=2,
    )


def _write_pdf(path: Path, text: str) -> None:
    path.write_bytes(make_standard_pdf([[text]]))


def _seed_rich_essay(
    ws: Path,
    essay_id: str = "URB7010-1",
    *,
    referencing_style: str = "apa7",
    with_verdict: bool = True,
    verdict_matches_ir: bool = True,
    archive_version: bool = False,
    archive_module: bool = False,
) -> tuple[Path, Path, str]:
    module, num_str = essay_id.split("-")
    seq_folder = sequence_dir(module, int(num_str))
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    pdf_s1 = sources_dir / "smith2023.pdf"
    pdf_s2 = sources_dir / "jones2022.pdf"
    txt_s3 = sources_dir / "notes2021.txt"
    _write_pdf(pdf_s1, "Transit pricing reduced peak congestion by twelve percent.")
    _write_pdf(pdf_s2, "Equity rebates offset commuter costs in lower-income wards.")
    txt_s3.write_text("Plain text field notes on local bus routes.\n", encoding="utf-8")

    store = SequenceStore(essay_id)
    store.initialize()
    contract_sha = store.save_contract(_make_contract(referencing_style=referencing_style))
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Peak Pricing and Urban Mobility",
                authors=("Smith, Alice",),
                year="2023",
                locator="sources/smith2023.pdf",
                quotes=("Transit pricing reduced peak congestion by twelve percent.",),
                key_findings=("Peak congestion fell after congestion pricing.",),
                doi="10.1000/smith2023",
                journal="Journal of Transport Policy",
                printed_pages=("14",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Commuter Rebates and Equity",
                authors=("Jones, Bob",),
                year="2022",
                locator="sources/jones2022.pdf",
                quotes=("Equity rebates offset commuter costs in lower-income wards.",),
                key_findings=("Targeted rebates cushioned distributional effects.",),
                doi="10.1000/jones2022",
                journal="Urban Equity Review",
                printed_pages=("88",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Local Bus Route Field Notes",
                authors=("Student, Example",),
                year="2021",
                locator="sources/notes2021.txt",
                quotes=("Plain text field notes on local bus routes.",),
                key_findings=("Bus frequency improved during off-peak hours.",),
            ),
        )
    )
    evidence_sha = store.save_evidence(evidence)
    claim_graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing improves urban mobility when paired with equity rebates.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Pricing reduces peak traffic delays.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="14",
                        quote_or_fact="reduced peak congestion by twelve percent",
                    ),
                ),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-2",
                claim_text="Rebates protect low-income riders.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="88",
                        quote_or_fact="offset commuter costs",
                    ),
                ),
            ),
        ),
    )
    store.save_claim_graph(claim_graph)

    sec1: SectionIR = parse_section_markdown(
        section_id="sec-1",
        heading="Introduction",
        body_markdown="Congestion pricing reduces peak traffic delays across central corridors @S1.",
    )
    ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=contract_sha,
            evidence_sha256=evidence_sha,
            title="Urban Transit Pricing Review",
            sections=(sec1,),
        )
    )

    if with_verdict:
        verdict = ReviewVerdict(
            ir_sha256=ms.ir_sha256 if verdict_matches_ir else ("0" * 64),
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            examiner_summary="Evidence usage is clear and grounded in verified excerpts.",
            claim_support_notes=(
                ClaimSupportNote(
                    section_id="sec-1",
                    sentence_id="sec-1-s1",
                    source_id="S1",
                    essay_claim="Pricing reduces peak traffic delays.",
                    source_says="Transit pricing reduced peak congestion by twelve percent.",
                    suggested_fix="Specify the twelve percent magnitude.",
                    severity="advisory",
                ),
            ),
        )
        store.save_review_verdict(verdict)

    if archive_version:
        store.mark_version_archived(ms.ir_sha256)
    if archive_module:
        (essay_dir(module) / ARCHIVED_NAME).write_text('{"archived": true}\n', encoding="utf-8")

    return seq_folder, pdf_s1, ms.ir_sha256


def _isolated_stdio_env(tmp_path: Path) -> tuple[dict[str, str], Path]:
    fake_home = tmp_path / "home"
    ws_root = tmp_path / "ws"
    fake_home.mkdir(parents=True, exist_ok=True)
    ws_root.mkdir(parents=True, exist_ok=True)

    env: dict[str, str] = {
        k: v
        for k, v in os.environ.items()
        if k
        in {
            "PATH",
            "LANG",
            "LC_ALL",
            "TMPDIR",
            "TEMP",
            "TMP",
            "SYSTEMROOT",
            "COMSPEC",
            "VIRTUAL_ENV",
            "CAMP_CITE_CLI_PATH",
        }
    }
    env["PYTHONPATH"] = _REPO_SRC
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["ESSAY_WRITER_ROOT"] = str(ws_root)
    env["PYTHONUTF8"] = "1"
    return env, ws_root


# ---------------------------------------------------------------------------
# 1. Capabilities, resources/list, resources/read, and error sanitization
# ---------------------------------------------------------------------------


def test_writer_and_reviewer_advertise_only_own_resources() -> None:
    writer = build_vnext_writer_server()
    reviewer = build_vnext_reviewer_server()

    w_caps = writer.create_initialization_options().capabilities
    assert w_caps.resources is not None
    assert w_caps.resources.subscribe is False
    assert w_caps.resources.list_changed is False

    r_caps = reviewer.create_initialization_options().capabilities
    assert r_caps.resources is not None
    assert r_caps.resources.subscribe is False
    assert r_caps.resources.list_changed is False
    r_list = reviewer.get_request_handler("resources/list")
    r_read = reviewer.get_request_handler("resources/read")
    assert r_list is not None and r_read is not None

    async def _check_reviewer_has_no_ui_resource() -> None:
        listed = await r_list.handler(None, None)  # type: ignore[arg-type]
        assert isinstance(listed, types.ListResourcesResult)
        assert [str(res.uri) for res in listed.resources] == ["essay-writer://reviewer/rules"]
        with pytest.raises(MCPError) as exc:
            await r_read.handler(
                None,  # type: ignore[arg-type]
                types.ReadResourceRequestParams(uri=UI_SOURCES_URI),
            )
        assert exc.value.code == -32002

    anyio.run(_check_reviewer_has_no_ui_resource)


def test_resources_list_read_unknown_and_sanitized_override_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writer = build_vnext_writer_server()
    list_handler = writer.get_request_handler("resources/list")
    read_handler = writer.get_request_handler("resources/read")
    assert list_handler is not None and read_handler is not None

    async def _run() -> None:
        listed = await list_handler.handler(None, None)  # type: ignore[arg-type]
        assert isinstance(listed, types.ListResourcesResult)
        assert len(listed.resources) == 1
        res = listed.resources[0]
        assert str(res.uri) == UI_SOURCES_URI
        assert res.mime_type == UI_SOURCES_MIME
        assert res.meta == {"ui": {"prefersBorder": False}}

        doc = await read_handler.handler(
            None,  # type: ignore[arg-type]
            types.ReadResourceRequestParams(uri=UI_SOURCES_URI),
        )
        assert isinstance(doc, types.ReadResourceResult)
        assert len(doc.contents) == 1
        content = doc.contents[0]
        assert isinstance(content, types.TextResourceContents)
        assert str(content.uri) == UI_SOURCES_URI
        assert content.mime_type == UI_SOURCES_MIME
        assert content.meta == {"ui": {"prefersBorder": False}}
        assert "<html" in content.text.lower()

        with pytest.raises(MCPError) as not_found_exc:
            await read_handler.handler(
                None,  # type: ignore[arg-type]
                types.ReadResourceRequestParams(uri="ui://essay-writer/does-not-exist.html"),
            )
        assert not_found_exc.value.code == -32002

        secret_path = tmp_path / "secret-dir" / "missing-override.html"
        monkeypatch.setenv(UI_SOURCES_ENV_VAR, str(secret_path))
        with pytest.raises(MCPError) as override_exc:
            await read_handler.handler(
                None,  # type: ignore[arg-type]
                types.ReadResourceRequestParams(uri=UI_SOURCES_URI),
            )
        assert override_exc.value.code == types.INTERNAL_ERROR
        assert str(tmp_path) not in override_exc.value.message
        assert "secret-dir" not in override_exc.value.message
        assert "missing-override.html" not in override_exc.value.message

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 2. Tool _meta and JSON Schema assertions
# ---------------------------------------------------------------------------


def test_tool_meta_visibility_and_empty_entrypoint_schema() -> None:
    by_name = {t.name: t for t in ALL_WRITER_TOOL_SPECS}
    assert len(WRITER_TOOL_SPECS) == 7
    assert len(WRITER_APP_TOOL_SPECS) == 8
    assert set(by_name) == set(ALL_WRITER_TOOL_NAMES)

    research = by_name["essay_research"]
    assert research.meta == {
        "ui": {"resourceUri": UI_SOURCES_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "aux_pane", "title": "Essay Writer", "hideFloatingComposer": True},
                {"type": "global", "title": "Essay Writer"},
            ]
        },
    }
    jsonschema.validate({}, research.input_schema)

    draft = by_name["essay_draft"]
    assert draft.meta is None

    app_tool = by_name["essay_ui_sources_state"]
    assert app_tool.meta == {"ui": {"visibility": ["app"]}}
    assert app_tool.annotations is not None
    assert app_tool.annotations.read_only_hint is True
    assert app_tool.annotations.destructive_hint is False
    assert app_tool.annotations.idempotent_hint is True
    assert app_tool.annotations.open_world_hint is False
    assert app_tool.input_schema.get("additionalProperties") is False
    jsonschema.validate({}, app_tool.input_schema)
    jsonschema.validate({"essay_id": "URB7010-1"}, app_tool.input_schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"extra": 1}, app_tool.input_schema)

    ws_tool = by_name["essay_ui_writing_sheet"]
    assert ws_tool.meta == {"ui": {"visibility": ["app"]}}
    assert ws_tool.annotations is not None
    assert ws_tool.annotations.read_only_hint is False
    assert ws_tool.annotations.destructive_hint is False
    assert ws_tool.annotations.idempotent_hint is False
    assert ws_tool.annotations.open_world_hint is False
    assert ws_tool.input_schema.get("additionalProperties") is False
    jsonschema.validate({"action": "load"}, ws_tool.input_schema)
    jsonschema.validate(
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "s1", "text": "My note"}],
        },
        ws_tool.input_schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"action": "load", "extra": 1}, ws_tool.input_schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "s1", "text": "ok", "extra": 1}],
            },
            ws_tool.input_schema,
        )

    reviewer_server = build_vnext_reviewer_server()
    reviewer_call = reviewer_server.get_request_handler("tools/call")
    assert reviewer_call is not None

    async def _call_reviewer() -> None:
        with pytest.raises(MCPError):
            await reviewer_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(
                    name="essay_ui_writing_sheet",
                    arguments={"action": "load"},
                ),
            )

    anyio.run(_call_reviewer)


# ---------------------------------------------------------------------------
# 3. essay_research({}) entrypoint launch and strict validation
# ---------------------------------------------------------------------------


def test_research_empty_entrypoint_launch_and_strict_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    # 0 essays: succeeds with compact summary and zero writes.
    empty = dispatch_writer_tool("essay_research", {}, client_capabilities={})
    assert empty.is_error is False
    assert empty.structured_content is not None
    assert empty.structured_content["ok"] is True
    assert empty.structured_content["action"] == "open_sources"
    assert empty.structured_content["data"] == {
        "entrypoint": "sources",
        "active_essay_id": None,
        "source_count": 0,
        "project_count": 0,
    }

    # Active essay: returns compact summary without mutating sequence.db.
    seq_folder, _pdf, ir_sha = _seed_rich_essay(ws, "URB7010-1")
    db_path = seq_folder / SEQUENCE_DB_NAME
    before_bytes = db_path.read_bytes()
    opened = dispatch_writer_tool("essay_research", {}, client_capabilities={})
    assert opened.is_error is False
    assert opened.structured_content is not None
    data = opened.structured_content["data"]
    assert data["entrypoint"] == "sources"
    assert data["active_essay_id"] == "URB7010-1"
    assert data["source_count"] == 3
    assert data["project_count"] == 1
    assert "quotes" not in json.dumps(data)
    assert "file://" not in json.dumps(data)
    assert db_path.read_bytes() == before_bytes

    # Archived fallback when the only essay is archived.
    archived_folder, _pdf2, _sha2 = _seed_rich_essay(
        ws, "ARC2001-1", archive_version=True, archive_module=True
    )
    os.utime(db_path, (1000, 1000))
    os.utime(archived_folder / SEQUENCE_DB_NAME, (2000, 2000))
    # Active URB7010-1 still beats newer archived ARC2001-1.
    prefer_active = dispatch_writer_tool("essay_research", {})
    assert prefer_active.structured_content is not None
    assert prefer_active.structured_content["data"]["active_essay_id"] == "URB7010-1"

    # Mark URB7010-1 archived too: now falls back to newest archived (ARC2001-1).
    SequenceStore("URB7010-1").mark_version_archived(ir_sha)
    os.utime(db_path, (1000, 1000))
    os.utime(archived_folder / SEQUENCE_DB_NAME, (2000, 2000))
    fallback = dispatch_writer_tool("essay_research", {})
    assert fallback.structured_content is not None
    assert fallback.structured_content["data"]["active_essay_id"] == "ARC2001-1"

    # Strict guard: any non-empty args without valid action/essay_id MUST fail closed.
    for bad_args in (
        {"action": ""},
        {"action": None},
        {"essay_id": "X-1"},
        {"query": "x"},
        {"foo": "bar"},
        {"action_typo": "search"},
    ):
        err = dispatch_writer_tool("essay_research", bad_args)
        assert err.is_error is True, bad_args
        assert err.structured_content is not None
        assert err.structured_content["ok"] is False


# ---------------------------------------------------------------------------
# 4. essay_ui_sources_state projection, read-only guarantee, and security
# ---------------------------------------------------------------------------


def test_ui_sources_state_merge_ranking_readonly_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    older_folder, _pdf1, _sha1 = _seed_rich_essay(
        ws, "OLD1001-1", referencing_style="harvard_ctr", with_verdict=False
    )
    newer_folder, pdf_s1, _sha2 = _seed_rich_essay(
        ws, "NEW2002-1", referencing_style="apa7", with_verdict=True, verdict_matches_ir=True
    )
    os.utime(older_folder / SEQUENCE_DB_NAME, (1_700_000_000, 1_700_000_000))
    os.utime(newer_folder / SEQUENCE_DB_NAME, (1_700_001_000, 1_700_001_000))

    # Create a legacy read-only folder (no sequence.db).
    legacy_dir = essay_dir("LEG3003")
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "state.json").write_text('{"legacy": true}\n', encoding="utf-8")

    # Lock NEW2002-1 sequence.db read-only (0o444) and confirm zero sidecars created.
    new_db = newer_folder / SEQUENCE_DB_NAME
    os.chmod(new_db, 0o444)
    try:
        res = dispatch_writer_tool("essay_ui_sources_state", {}, client_capabilities={})
    finally:
        os.chmod(new_db, stat.S_IRUSR | stat.S_IWUSR)

    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert data["active_essay_id"] == "NEW2002-1"
    assert data["referencing_style"] == "apa7"
    assert data["review_passed"] is True
    assert data["review_is_current"] is True
    assert data["counts"]["total"] == 3
    assert data["counts"]["cited"] == 1
    assert data["counts"]["planned"] == 1
    assert data["counts"]["unused"] == 1
    assert data["counts"]["missing_pdf"] == 0

    for suffix in ("-wal", "-shm", "-journal"):
        assert not new_db.with_name(SEQUENCE_DB_NAME + suffix).exists()

    by_sid = {s["source_id"]: s for s in data["sources"]}
    assert by_sid["S1"]["status"] == "cited"
    assert by_sid["S1"]["pdf_file_uri"] == pdf_s1.resolve().as_uri()
    assert by_sid["S1"]["missing_pdf"] is False
    assert "Smith" in by_sid["S1"]["formatted_reference"]
    assert len(by_sid["S1"]["review_notes"]) == 1
    assert by_sid["S2"]["status"] == "planned"
    assert by_sid["S3"]["status"] == "unused"
    assert by_sid["S3"]["pdf_file_uri"] is None
    assert by_sid["S3"]["missing_pdf"] is False

    # Explicit older essay selection.
    explicit = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "OLD1001-1"})
    assert explicit.is_error is False
    assert explicit.structured_content is not None
    assert explicit.structured_content["data"]["active_essay_id"] == "OLD1001-1"
    assert explicit.structured_content["data"]["referencing_style"] == "harvard_ctr"

    # Non-DB folder is cleanly ignored without modifying disk.
    legacy_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "LEG3003"})
    assert legacy_res.is_error is False
    assert legacy_res.structured_content is not None
    legacy_data = legacy_res.structured_content["data"]
    assert legacy_data["active_essay_id"] is None
    assert all(p["essay_id"] != "LEG3003" for p in legacy_data["projects"])
    assert "no readable essay project found" in legacy_res.structured_content["summary"].casefold()
    assert "no readable essay project found" in legacy_data["empty_reason"].casefold()
    assert not (legacy_dir / SEQUENCE_DB_NAME).exists()

    # Invalid / traversal / control-char / whitespace-only essay_id refused cleanly.
    for bad_id in (
        "../escape",
        "URB7010-1/../../etc",
        "bad id!",
        "",
        "   ",
        "\n",
        "URB7010-1\n",
        "URB7010-1\x00",
        123,
    ):
        bad_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": bad_id})
        assert bad_res.is_error is True, bad_id
        assert bad_res.structured_content is not None
        assert bad_res.structured_content["error_code"] == "invalid-input"
        assert bad_res.structured_content["summary"] == "Use a valid essay ID such as URB7010-1."


def test_ui_sources_uses_fast_db_phase_and_single_readonly_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from essay_writer.engine import fsm, ui_sources

    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    _seed_rich_essay(ws, "AAA1001-1")
    _seed_rich_essay(ws, "BBB1002-1")
    _seed_rich_essay(ws, "CCC1003-1")

    assert not hasattr(ui_sources, "compute_phase")
    assert not hasattr(ui_sources, "fast_db_phase")
    assert not hasattr(ui_sources, "_fast_db_phase")

    fsm_calls: list[str] = []
    real_compute_phase = fsm.compute_phase

    def _forbid_compute_phase(store: Any, **kwargs: Any) -> Any:
        fsm_calls.append(store.essay_id)
        return real_compute_phase(store, **kwargs)

    monkeypatch.setattr(fsm, "compute_phase", _forbid_compute_phase)

    fast_calls: list[str] = []
    real_derive_phase = ui_sources.derive_phase

    def _counting_derive_phase(snapshot: Any, **kwargs: Any) -> Any:
        fast_calls.append(snapshot.essay_id)
        return real_derive_phase(snapshot, **kwargs)

    monkeypatch.setattr(ui_sources, "derive_phase", _counting_derive_phase)

    summary = ui_sources.build_sources_entrypoint_summary()
    assert summary["project_count"] == 3
    assert fsm_calls == []

    # Full state load must never call fsm.compute_phase (no Stage 4 PDF scan on refresh).
    state = ui_sources.load_sources_view_state()
    assert state.project_count == 3
    assert fsm_calls == []
    assert state.active_essay_id is not None
    assert state.active_essay_id in fast_calls

    # Selected-project snapshot must open at most one SQLite connection.
    db_file = (
        sequence_dir(
            *state.active_essay_id.split("-")[0:1], int(state.active_essay_id.split("-")[1])
        )
        / SEQUENCE_DB_NAME
    )
    connect_calls: list[str] = []
    real_connect = sqlite3.connect

    def _counting_connect(database: Any, *args: Any, **kwargs: Any) -> Any:
        connect_calls.append(str(database))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _counting_connect)
    snapshot = ui_sources._read_selected_snapshot(state.active_essay_id, db_file)
    assert snapshot.contract is not None
    assert len(connect_calls) == 1
    assert "?mode=ro" in connect_calls[0]

    # readonly_snapshot must refuse writable stores.
    writable_store = SequenceStore(state.active_essay_id, db_path=db_file)
    with pytest.raises(ValueError, match="read-only"):
        with writable_store.readonly_snapshot():
            pass


def test_ui_sources_state_includes_ui_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    _seed_rich_essay(ws, "LNG1001-1")

    for raw, expected_sources, expected_activity in (
        ("en", "en", "en"),
        ("zh-HK", "zh-HK", "zh-HK"),
        ("yue", "zh-HK", "zh-HK"),
        ("zh-CN", "zh-CN", "zh-CN"),
    ):
        monkeypatch.setenv("ESSAY_WRITER_UI_LANGUAGE", raw)
        res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "LNG1001-1"})
        assert res.is_error is False
        assert res.structured_content is not None
        data = res.structured_content["data"]
        assert data["ui_language"] == expected_sources
        assert data["activity"]["ui_language"] == expected_activity


def test_ui_sources_state_handles_corrupt_db_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    bad_dir = sequence_dir("BAD4004", 1)
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / SEQUENCE_DB_NAME).write_bytes(b"not a valid sqlite database")

    res = dispatch_writer_tool("essay_ui_sources_state", {})
    assert res.is_error is False
    assert res.structured_content is not None
    assert res.structured_content["data"]["active_essay_id"] is None

    explicit = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "BAD4004-1"})
    assert explicit.is_error is False
    assert explicit.structured_content is not None
    assert explicit.structured_content["data"]["active_essay_id"] is None


# ---------------------------------------------------------------------------
# 5. pdf_file_uri security matrix (including pre-resolve ancestor symlinks)
# ---------------------------------------------------------------------------


def test_resolve_verified_pdf_uri_security_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    essay_id = "SEC5005-1"
    seq_folder = sequence_dir("SEC5005", 1)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    # Valid PDF in work_dir.
    valid_pdf = sources_dir / "valid.pdf"
    _write_pdf(valid_pdf, "Valid PDF content.")
    uri, missing = resolve_verified_pdf_uri(essay_id, "sources/valid.pdf", source_id="S1")
    assert uri == valid_pdf.resolve().as_uri()
    assert missing is False

    # Valid PDF in uploads/<MOD>.
    up_dir = uploads_dir(essay_id)
    up_dir.mkdir(parents=True, exist_ok=True)
    up_pdf = up_dir / "uploaded.pdf"
    _write_pdf(up_pdf, "Uploaded PDF content.")
    up_uri, up_missing = resolve_verified_pdf_uri(
        essay_id, "uploads/SEC5005/uploaded.pdf", source_id="S2"
    )
    assert up_uri == up_pdf.resolve().as_uri()
    assert up_missing is False

    # Valid non-PDF .txt -> (None, False).
    valid_txt = sources_dir / "notes.txt"
    valid_txt.write_text("Valid text file.", encoding="utf-8")
    assert resolve_verified_pdf_uri(essay_id, "sources/notes.txt", source_id="S3") == (None, False)

    # Disguised HTML file named fake.pdf -> (None, True).
    fake_pdf = sources_dir / "fake.pdf"
    fake_pdf.write_text("<html>not a pdf</html>", encoding="utf-8")
    assert resolve_verified_pdf_uri(essay_id, "sources/fake.pdf", source_id="S12") == (
        None,
        True,
    )

    # Filename with spaces and '#' -> properly percent-encoded file:/// URI.
    spaced_pdf = sources_dir / "My Paper #1.pdf"
    _write_pdf(spaced_pdf, "Spaced and hash filename.")
    spaced_uri, spaced_missing = resolve_verified_pdf_uri(
        essay_id, "sources/My Paper #1.pdf", source_id="S13"
    )
    assert spaced_missing is False
    assert spaced_uri is not None
    assert spaced_uri.startswith("file:///")
    assert spaced_uri.endswith("/My%20Paper%20%231.pdf")
    assert " " not in spaced_uri
    assert "#" not in spaced_uri

    # Empty PDF -> (None, True).
    empty_pdf = sources_dir / "empty.pdf"
    empty_pdf.write_bytes(b"")
    assert resolve_verified_pdf_uri(essay_id, "sources/empty.pdf", source_id="S4") == (None, True)

    # Missing file -> (None, True).
    assert resolve_verified_pdf_uri(essay_id, "sources/missing.pdf", source_id="S5") == (
        None,
        True,
    )

    # Traversal and absolute paths -> (None, True).
    outside_pdf = tmp_path / "outside.pdf"
    _write_pdf(outside_pdf, "Outside.")
    assert resolve_verified_pdf_uri(essay_id, "../outside.pdf", source_id="S6") == (None, True)
    assert resolve_verified_pdf_uri(essay_id, str(outside_pdf), source_id="S7") == (None, True)

    # Symlinked PDF leaf -> (None, True).
    sym_pdf = sources_dir / "sym.pdf"
    sym_pdf.symlink_to(outside_pdf)
    assert resolve_verified_pdf_uri(essay_id, "sources/sym.pdf", source_id="S8") == (None, True)

    # Symlinked parent dir inside work_dir -> (None, True).
    real_ext_dir = tmp_path / "real_ext"
    real_ext_dir.mkdir()
    _write_pdf(real_ext_dir / "inside.pdf", "External dir.")
    sym_parent = seq_folder / "linked_sources"
    sym_parent.symlink_to(real_ext_dir)
    assert resolve_verified_pdf_uri(essay_id, "linked_sources/inside.pdf", source_id="S9") == (
        None,
        True,
    )

    # Symlinked ancestor ABOVE base_dir (pre-resolve trap!) -> (None, True).
    real_root = tmp_path / "real_ws"
    real_work = real_root / "Essay-writer" / "SEC5005" / "versions" / "1" / "sources"
    real_work.mkdir(parents=True, exist_ok=True)
    _write_pdf(real_work / "paper.pdf", "Behind symlink ancestor.")
    sym_ws = tmp_path / "sym_ws"
    sym_ws.symlink_to(real_root)
    sym_base = sym_ws / "Essay-writer" / "SEC5005" / "versions" / "1"
    assert resolve_verified_pdf_uri(
        essay_id, "sources/paper.pdf", source_id="S10", base_dir=sym_base
    ) == (None, True)

    # Symlinked uploads/<MOD> root -> (None, True).
    sym_up_id = "SYM6006-1"
    sym_up_target = tmp_path / "ext_uploads"
    sym_up_target.mkdir()
    _write_pdf(sym_up_target / "evil.pdf", "Linked uploads.")
    sym_up_root = ws / "uploads" / "SYM6006"
    sym_up_root.parent.mkdir(parents=True, exist_ok=True)
    sym_up_root.symlink_to(sym_up_target)
    assert resolve_verified_pdf_uri(sym_up_id, "uploads/SYM6006/evil.pdf", source_id="S11") == (
        None,
        True,
    )


# ---------------------------------------------------------------------------
# 6. Decision AI audit provenance (read-only, fail-closed, float-free)
# ---------------------------------------------------------------------------


def _assert_no_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise AssertionError(f"Unexpected float at {path}: {value!r}")
    if isinstance(value, dict):
        for k, v in value.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{idx}]")


def test_ui_sources_state_surfaces_decision_ai_audit_and_draft_citations_readonly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_folder, _pdf, ir_sha = _seed_rich_essay(
        ws, "PRO7001-1", referencing_style="apa7", with_verdict=True, verdict_matches_ir=True
    )
    prov_doc = {
        "schema_version": 1,
        "provenance_runs": [
            {
                "stage": "discovery_rerank",
                "providers_used": [
                    {"provider": "typesafe", "model": "ts-rerank", "prompt_version": "v2"}
                ],
                "fallback_hops": [
                    {
                        "failed_provider": "typesafe",
                        "outcome": "rate_limited",
                        "backup_used": None,
                        "fallback_to_local": True,
                    }
                ],
            },
            {
                "stage": "claim_audit_text",
                "providers_used": [
                    {"provider": "gemini", "model": "gemini-test", "prompt_version": "v1"}
                ],
                "fallback_hops": [
                    {
                        "failed_provider": "openrouter",
                        "outcome": "timeout",
                        "backup_used": "gemini",
                        "fallback_to_local": False,
                    }
                ],
            },
        ],
        "draft_source_verdicts": {
            "ir_sha256": ir_sha,
            "by_source": {
                "S1": {"supported": 1, "overclaims": 1},
            },
        },
    }
    prov_path = seq_folder / ".decision-audit-provenance.json"
    prov_bytes = (json.dumps(prov_doc) + "\n").encode("utf-8")
    prov_path.write_bytes(prov_bytes)
    db_path = seq_folder / SEQUENCE_DB_NAME
    db_bytes_before = db_path.read_bytes()

    res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "PRO7001-1"})
    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]

    _assert_no_floats(data)
    assert data["manuscript_revision"] == 1
    assert data["manuscript_sha_short"] == ir_sha[:8]

    audit = data["decision_ai_audit"]
    assert audit is not None
    assert [lane["stage"] for lane in audit["lanes"]] == [
        "claim_audit_text",
        "discovery_rerank",
    ]
    assert audit["fallback_hop_count"] == 2
    assert audit["fallback_to_local_count"] == 1

    by_sid = {s["source_id"]: s for s in data["sources"]}
    s1 = by_sid["S1"]
    assert s1["verification_status"] == "review_flagged"
    assert s1["decision_verdicts"] == {
        "supported": 1,
        "overclaims": 1,
        "contradicted": 0,
        "not_addressed": 0,
        "uncertain": 0,
        "total": 2,
    }
    assert by_sid["S2"]["decision_verdicts"] is None
    assert len(s1["draft_citations"]) == 1
    assert s1["draft_citations"][0]["backing_quote"] == "reduced peak congestion by twelve percent"

    # Strictly read-only: no lock sidecars created and files untouched.
    assert not (seq_folder / ".decision-audit-provenance.lock").exists()
    assert not (seq_folder / ".decision-audit-cache.lock").exists()
    assert prov_path.read_bytes() == prov_bytes
    assert db_path.read_bytes() == db_bytes_before

    # Mismatched ir_sha256 (edited draft) returns decision_verdicts=None.
    stale_doc = dict(prov_doc)
    stale_doc["draft_source_verdicts"] = {
        "ir_sha256": "0" * 64,
        "by_source": {"S1": {"supported": 1}},
    }
    prov_path.write_text(json.dumps(stale_doc) + "\n", encoding="utf-8")
    res_stale = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "PRO7001-1"})
    assert res_stale.is_error is False
    assert res_stale.structured_content is not None
    stale_by_sid = {s["source_id"]: s for s in res_stale.structured_content["data"]["sources"]}
    assert stale_by_sid["S1"]["decision_verdicts"] is None
    assert not (seq_folder / ".decision-audit-provenance.lock").exists()
    assert not (seq_folder / ".decision-audit-cache.lock").exists()


def test_ui_sources_state_decision_ai_audit_fails_closed_on_bad_sidecars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_folder, _pdf, _ir_sha = _seed_rich_essay(ws, "PFC7002-1")
    prov_path = seq_folder / ".decision-audit-provenance.json"

    # 1. Symlinked sidecar -> fail closed to None without leaking paths.
    secret_target = tmp_path / "secret-dir" / "target-prov.json"
    secret_target.parent.mkdir(parents=True, exist_ok=True)
    secret_target.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provenance_runs": [
                    {
                        "stage": "plan_audit",
                        "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    prov_path.symlink_to(secret_target)
    res_sym = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "PFC7002-1"})
    assert res_sym.is_error is False
    assert res_sym.structured_content is not None
    assert res_sym.structured_content["data"]["decision_ai_audit"] is None
    assert all(
        s["decision_verdicts"] is None for s in res_sym.structured_content["data"]["sources"]
    )
    serialized_sym = json.dumps(res_sym.structured_content)
    assert str(secret_target) not in serialized_sym
    assert "secret-dir" not in serialized_sym
    assert "target-prov.json" not in serialized_sym
    prov_path.unlink()

    # 2. Malformed JSON sidecar -> fail closed to None.
    prov_path.write_text("{not valid json", encoding="utf-8")
    res_bad_json = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "PFC7002-1"})
    assert res_bad_json.is_error is False
    assert res_bad_json.structured_content is not None
    assert res_bad_json.structured_content["data"]["decision_ai_audit"] is None

    # 3. Float-containing sidecar -> fail closed to None.
    prov_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provenance_runs": [
                    {
                        "stage": "plan_audit",
                        "score": 0.95,
                        "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res_float = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "PFC7002-1"})
    assert res_float.is_error is False
    assert res_float.structured_content is not None
    assert res_float.structured_content["data"]["decision_ai_audit"] is None
    assert all(
        s["decision_verdicts"] is None for s in res_float.structured_content["data"]["sources"]
    )
    _assert_no_floats(res_float.structured_content["data"])

    assert not (seq_folder / ".decision-audit-provenance.lock").exists()
    assert not (seq_folder / ".decision-audit-cache.lock").exists()


def test_ui_sources_state_returns_activity_multi_round_readonly_and_deliverable_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import RevisionTicket
    from essay_writer.engine.ui_sources import _resolve_verified_deliverables

    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_folder, _pdf, _ir_sha = _seed_rich_essay(
        ws, "ACT8001-1", referencing_style="apa7", with_verdict=False
    )
    store = SequenceStore("ACT8001-1")
    store.approve_plan()

    ms1 = store.load_latest_manuscript()
    assert ms1 is not None
    # Round 1: fail verdict requesting revision.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms1.ir_sha256,
            passed=False,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(
                RevisionTicket(
                    ticket_id="T1",
                    section_id="sec-1",
                    sentence_id="sec-1-s1",
                    reason="Clarify peak-hour scope.",
                    excerpt="Congestion pricing reduces peak traffic delays.",
                    suggested_action="Specify central corridors during peak hours.",
                    status="open",
                ),
            ),
            created_at="2026-01-02T10:00:00+00:00",
            examiner_summary="One wording fix requested in Introduction.",
        )
    )

    # Save revision 2 with updated text.
    sec1_v2 = parse_section_markdown(
        section_id="sec-1",
        heading="Introduction",
        body_markdown=(
            "Congestion pricing reduces peak traffic delays by twelve percent "
            "across central corridors @S1."
        ),
    )
    ms2 = store.save_manuscript(
        ManuscriptIR(
            sequence_id="ACT8001-1",
            revision=2,
            contract_sha256=ms1.contract_sha256,
            evidence_sha256=ms1.evidence_sha256,
            title=ms1.title,
            sections=(sec1_v2,),
        )
    )
    # Round 2: pass verdict on latest revision.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms2.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            created_at="2026-01-02T11:00:00+00:00",
            examiner_summary="Approved on the latest draft.",
        )
    )
    store.approve_draft_for_compile(ms2.ir_sha256)

    # Valid OOXML zip-magic final Word file + bad/tampered/hidden/symlinked deliverables.
    import hashlib

    final_bytes = b"PK\x03\x04fake-ooxml-content"
    final_docx = seq_folder / "ACT8001-1-final.docx"
    final_docx.write_bytes(final_bytes)
    final_sha = hashlib.sha256(final_bytes).hexdigest()

    tampered_docx = seq_folder / "ACT8001-1-tampered.docx"
    tampered_docx.write_bytes(b"PK\x03\x04tampered-content")
    wrong_sha = "f" * 64

    fake_docx = seq_folder / "ACT8001-1-findings.docx"
    fake_docx.write_text("<html>not a zip</html>", encoding="utf-8")
    fake_sha = hashlib.sha256(fake_docx.read_bytes()).hexdigest()

    outside_secret = tmp_path / "secret-out" / "target.docx"
    outside_secret.parent.mkdir(parents=True, exist_ok=True)
    outside_secret.write_bytes(b"PK\x03\x04secret-docx")
    outside_sha = hashlib.sha256(outside_secret.read_bytes()).hexdigest()

    sym_docx = seq_folder / "ACT8001-1-comments.docx"
    sym_docx.symlink_to(outside_secret)

    hidden_dir = seq_folder / ".hidden"
    hidden_dir.mkdir()
    hidden_docx = hidden_dir / "secret.docx"
    hidden_docx.write_bytes(final_bytes)

    linked_dir = seq_folder / "linked_out"
    linked_dir.symlink_to(outside_secret.parent)

    prov_json = seq_folder / "ACT8001-1-provenance.json"
    prov_json.write_text("{}", encoding="utf-8")

    store.record_compiled(
        ms2.ir_sha256,
        deliverables={
            "docx_path": str(final_docx),
            "findings_path": str(fake_docx),
            "comments_path": str(sym_docx),
            "track_changes_path": str(tampered_docx),
            "provenance_path": str(prov_json),
        },
        deliverable_hashes={
            final_docx.name: final_sha,
            fake_docx.name: fake_sha,
            sym_docx.name: outside_sha,
            tampered_docx.name: wrong_sha,
        },
    )

    # Record untrusted text containing host path, email, and API token to verify redaction.
    store.append_provenance(
        "tutor_comments_imported",
        actor="student",
        summary=(
            "From /Users/student/private/notes.docx by alice@example.com "
            "with sk_test_1234567890abcdef"
        ),
        details={"comment_count": 1},
    )
    # Direct unit test proving section_id and created_at are scrubbed in all three helpers.
    from essay_writer.engine.ui_sources import (
        _scrub_provenance_events,
        _scrub_revision_dicts,
        _scrub_verdict_dict,
    )

    dirty = "alice@example.com /Users/student/secret sk_test_1234567890abcdef"
    scrubbed_prov = _scrub_provenance_events(
        [
            {
                "event_type": "gate_blockers",
                "summary": "ok",
                "created_at": dirty,
                "details": {"section_id": dirty},
            }
        ]
    )
    scrubbed_rev = _scrub_revision_dicts(
        [
            {
                "revision": 1,
                "created_at": dirty,
                "sections": [{"section_id": dirty, "heading": "Intro"}],
                "student_revision_log": [{"section_id": dirty, "summary": "ok"}],
            }
        ]
    )
    scrubbed_verdict = _scrub_verdict_dict(
        {
            "created_at": dirty,
            "examiner_summary": "ok",
            "revision_tickets": [
                {"section_id": dirty, "reason": "ok", "excerpt": "", "suggested_action": "ok"}
            ],
            "craft_findings": [
                {"section_id": dirty, "message": "ok", "excerpt": "", "remediation": "ok"}
            ],
            "claim_support_notes": [
                {
                    "section_id": dirty,
                    "essay_claim": "ok",
                    "source_says": "ok",
                    "suggested_fix": "ok",
                }
            ],
        }
    )
    for blob in (json.dumps(scrubbed_prov), json.dumps(scrubbed_rev), json.dumps(scrubbed_verdict)):
        assert "alice@example.com" not in blob
        assert "/Users/student/secret" not in blob
        assert "sk_test_1234567890abcdef" not in blob

    db_path = seq_folder / SEQUENCE_DB_NAME
    before_bytes = db_path.read_bytes()
    os.chmod(db_path, 0o444)
    try:
        res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "ACT8001-1"})
    finally:
        os.chmod(db_path, stat.S_IRUSR | stat.S_IWUSR)

    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]
    _assert_no_floats(data)
    assert db_path.read_bytes() == before_bytes
    for suffix in ("-wal", "-shm", "-journal"):
        assert not db_path.with_name(SEQUENCE_DB_NAME + suffix).exists()

    activity = data["activity"]
    assert activity is not None
    assert activity["latest_draft_number"] == 2
    assert activity["review_round_count"] == 2
    assert activity["readiness"]["is_ready"] is True

    delivs = {d["key"]: d for d in activity["readiness"]["deliverables"]}
    assert "provenance_path" not in delivs
    assert delivs["docx_path"]["filename"] == "ACT8001-1-final.docx"
    assert delivs["docx_path"]["file_uri"] == final_docx.resolve().as_uri()
    assert delivs["findings_path"]["file_uri"] is None
    assert "comments_path" not in delivs
    assert delivs["track_changes_path"]["file_uri"] is None

    serialized = json.dumps(activity)
    assert "secret-out" not in serialized
    assert "alice@example.com" not in serialized
    assert "sk_test_1234567890abcdef" not in serialized
    assert "/Users/student/private" not in serialized
    for d in activity["readiness"]["deliverables"]:
        assert str(tmp_path) not in d["filename"]
        assert str(tmp_path) not in d["label"]

    rounds = [e for e in activity["events"] if e["kind"] == "review_round"]
    assert len(rounds) == 2
    assert rounds[0]["draft_is_current"] is False
    assert rounds[0]["draft_match_label"] == "Updated since this check"
    assert len(rounds[0]["requested_changes"]) == 1
    assert rounds[1]["draft_is_current"] is True
    assert rounds[1]["draft_match_label"] == "Checked against your latest draft ✓"

    # Direct bypass probes on _resolve_verified_deliverables (escape, NUL, hidden, symlink dir, missing hash).
    probed = _resolve_verified_deliverables(
        seq_folder,
        {
            "docx_path": "../secret-out/target.docx",
            "findings_path": str(seq_folder / "bad\x00.docx"),
            "comments_path": str(prov_json),
            "provenance_path": str(final_docx),
        },
        expected_hashes={final_docx.name: final_sha},
    )
    assert probed == []

    probed_hidden_and_linked = _resolve_verified_deliverables(
        seq_folder,
        {
            "docx_path": ".hidden/secret.docx",
            "findings_path": "linked_out/target.docx",
            "comments_path": str(final_docx),
        },
        expected_hashes={
            "secret.docx": final_sha,
            "target.docx": outside_sha,
            # comments_path intentionally missing from expected_hashes -> fail closed
        },
    )
    by_key = {item["key"]: item for item in probed_hidden_and_linked}
    assert "docx_path" not in by_key
    assert by_key["findings_path"]["file_uri"] is None
    assert by_key["comments_path"]["file_uri"] is None

    # Direct symlink escape probe on _resolve_verified_deliverables also fails closed.
    probed_sym = _resolve_verified_deliverables(
        seq_folder,
        {"comments_path": str(sym_docx)},
        expected_hashes={sym_docx.name: outside_sha},
    )
    assert len(probed_sym) == 1
    assert probed_sym[0]["file_uri"] is None

    # Empty / missing workspace still attaches a valid float-free activity payload.
    empty_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "MISS9999-1"})
    assert empty_res.is_error is False
    assert empty_res.structured_content is not None
    empty_data = empty_res.structured_content["data"]
    assert empty_data["activity"] is not None
    _assert_no_floats(empty_data)


# ---------------------------------------------------------------------------
# 7. Reviewer isolation and live stdio E2E
# ---------------------------------------------------------------------------


def test_reviewer_rejects_app_only_ui_tool() -> None:
    res = dispatch_reviewer_tool("essay_ui_sources_state", {})
    assert res.is_error is True
    assert res.structured_content is not None
    assert res.structured_content["error_code"] == "writer-seat-only"

    reviewer = build_vnext_reviewer_server()
    call_handler = reviewer.get_request_handler("tools/call")
    assert call_handler is not None

    async def _call() -> None:
        with pytest.raises(MCPError) as exc:
            await call_handler.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(name="essay_ui_sources_state", arguments={}),
            )
        assert exc.value.code == types.INVALID_PARAMS
        assert "writer connection" in exc.value.message.lower()

    anyio.run(_call)


def test_live_stdio_ui_sources_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, ws_root = _isolated_stdio_env(tmp_path)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws_root))
    _seed_rich_essay(ws_root, "ETW7007-1", referencing_style="apa7")

    writer_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer"],
        env=env,
    )
    reviewer_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer", "--reviewer"],
        env=env,
    )

    async def _run() -> None:
        async with stdio_client(writer_params) as (w_read, w_write):
            async with ClientSession(w_read, w_write) as writer:
                w_init = await writer.initialize()
                assert w_init.capabilities.resources is not None

                w_tools = await writer.list_tools()
                assert tuple(t.name for t in w_tools.tools) == ALL_WRITER_TOOL_NAMES

                w_resources = await writer.list_resources()
                assert [str(r.uri) for r in w_resources.resources] == [UI_SOURCES_URI]

                ui_doc = await writer.read_resource(UI_SOURCES_URI)
                assert len(ui_doc.contents) == 1
                assert ui_doc.contents[0].mime_type == UI_SOURCES_MIME

                launched = await writer.call_tool("essay_research", {})
                assert launched.is_error is False
                assert launched.structured_content is not None
                assert launched.structured_content["action"] == "open_sources"
                assert launched.structured_content["data"]["active_essay_id"] == "ETW7007-1"

                state = await writer.call_tool("essay_ui_sources_state", {})
                assert state.is_error is False
                assert state.structured_content is not None
                assert state.structured_content["data"]["active_essay_id"] == "ETW7007-1"
                assert state.structured_content["data"]["counts"]["total"] == 3

        async with stdio_client(reviewer_params) as (r_read, r_write):
            async with ClientSession(r_read, r_write) as reviewer:
                r_init = await reviewer.initialize()
                assert r_init.capabilities.resources is not None
                r_resources = await reviewer.list_resources()
                assert [str(r.uri) for r in r_resources.resources] == [
                    "essay-writer://reviewer/rules"
                ]
                with pytest.raises(MCPError):
                    await reviewer.read_resource(UI_SOURCES_URI)
                with pytest.raises(MCPError):
                    await reviewer.call_tool("essay_ui_sources_state", {})

    anyio.run(_run)


def test_ui_sources_state_decision_checks_end_to_end_readonly_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.decisions import audit_cache, provenance_store

    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_folder, _pdf, ir_sha = _seed_rich_essay(ws, "CHK9001-1")
    store = SequenceStore("CHK9001-1")
    ms = store.load_latest_manuscript()
    assert ms is not None
    cg = store.load_claim_graph()
    assert cg is not None
    first_node = cg.nodes[0]
    first_sec = ms.sections[0]
    first_sent = first_sec.paragraphs[0][0]

    # Inject a fake email/path/token into the claim quote to verify redaction on join.
    db_path = seq_folder / "sequence.db"
    prov_doc = {
        "schema_version": provenance_store.PROVENANCE_RUNS_SCHEMA_VERSION,
        "provenance_runs": [
            {
                "stage": "discovery_rerank",
                "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                "items_checked": 14,
            },
            {
                "stage": "claim_audit_text",
                "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                "fallback_hops": [
                    {
                        "failed_provider": "gemini",
                        "outcome": "rate_limited",
                        "backup_used": None,
                        "fallback_to_local": True,
                    }
                ],
            },
        ],
        "draft_claim_checks": {
            "ir_sha256": ir_sha,
            "items": [
                {
                    "section_id": first_sec.section_id,
                    "sentence_id": first_sent.sentence_id,
                    "source_ids": ["S1"],
                    "verdict": "overclaims",
                    "lane": "text",
                },
                {
                    "section_id": first_sec.section_id,
                    "sentence_id": first_sent.sentence_id,
                    "source_ids": ["S1"],
                    "verdict": "supported",
                    "lane": "visual",
                },
            ],
        },
    }
    cache_doc = {
        "schema_version": audit_cache.AUDIT_CACHE_SCHEMA_VERSION,
        "namespaces": {
            "plan": {
                "entries": {
                    "plan-k1": {
                        "audit_kind": "plan",
                        "resolved_provider": "gemini",
                        "graph_sha256": audit_cache.sha256_canonical(cg.to_dict()),
                        "verdicts": {
                            f"{first_node.claim_id}::S1": "weak_or_tangential",
                        },
                    }
                },
                "order": ["plan-k1"],
            }
        },
    }
    prov_path = seq_folder / provenance_store.PROVENANCE_RUNS_FILENAME
    cache_path = seq_folder / audit_cache.AUDIT_CACHE_FILENAME
    prov_path.write_text(json.dumps(prov_doc) + "\n", encoding="utf-8")
    cache_path.write_text(json.dumps(cache_doc) + "\n", encoding="utf-8")

    # Add a fake secret email/path/token in a fresh revision sentence to verify scrubbing.
    dirty_sec = parse_section_markdown(
        section_id=first_sec.section_id,
        heading=first_sec.heading,
        body_markdown=(
            "Contact alice@example.com about /Users/student/secret-note.txt "
            "sk-live-secret12345678901234567890 @S1."
        ),
    )
    ms_dirty = store.save_manuscript(
        ManuscriptIR(
            sequence_id="CHK9001-1",
            revision=2,
            contract_sha256=ms.contract_sha256,
            evidence_sha256=ms.evidence_sha256,
            title=ms.title,
            sections=(dirty_sec,),
        )
    )
    prov_doc["draft_claim_checks"]["ir_sha256"] = ms_dirty.ir_sha256  # type: ignore[index]
    prov_doc["draft_claim_checks"]["items"][0]["sentence_id"] = dirty_sec.paragraphs[0][
        0
    ].sentence_id  # type: ignore[index]
    prov_doc["draft_claim_checks"]["items"][1]["sentence_id"] = dirty_sec.paragraphs[0][
        0
    ].sentence_id  # type: ignore[index]
    prov_path.write_text(json.dumps(prov_doc) + "\n", encoding="utf-8")

    db_bytes_before = db_path.read_bytes()
    prov_bytes_before = prov_path.read_bytes()
    cache_bytes_before = cache_path.read_bytes()

    res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "CHK9001-1"})
    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]
    _assert_no_floats(data)
    dc = data["activity"]["decision_checks"]
    assert dc is not None
    assert dc["papers_ranked"] == 14
    assert dc["used_local_backup"] is True
    assert dc["plan_check"]["items"][0]["status_label"] == "Partial match"
    assert dc["plan_check"]["items"][0]["claim_text"] == first_node.claim_text
    assert dc["claim_check"]["items"][0]["status_label"] == "Goes further than paper"
    assert dc["claim_check"]["issue_count"] == 1
    assert dc["pdf_page_check"]["items"][0]["status_label"] == "Supported"

    # Scrubbing removed email, home path, and token from joined sentence text.
    joined_claim = dc["claim_check"]["items"][0]["claim_text"]
    assert "alice@example.com" not in joined_claim
    assert "/Users/student/secret-note.txt" not in joined_claim
    assert "sk-live-secret" not in joined_claim

    # Strictly read-only: zero lock sidecars created, zero byte delta.
    assert not (seq_folder / provenance_store.PROVENANCE_RUNS_LOCK_FILENAME).exists()
    assert not (seq_folder / audit_cache.AUDIT_CACHE_LOCK_FILENAME).exists()
    assert db_path.read_bytes() == db_bytes_before
    assert prov_path.read_bytes() == prov_bytes_before
    assert cache_path.read_bytes() == cache_bytes_before

    # Symlinked cache file fails closed cleanly without leaking host path.
    secret_cache = tmp_path / "secret-cache-dir" / "target.json"
    secret_cache.parent.mkdir(parents=True, exist_ok=True)
    secret_cache.write_text(json.dumps(cache_doc), encoding="utf-8")
    cache_path.unlink()
    cache_path.symlink_to(secret_cache)
    res_sym = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "CHK9001-1"})
    assert res_sym.is_error is False
    assert res_sym.structured_content is not None
    assert res_sym.structured_content["data"]["activity"]["decision_checks"]["plan_check"] is None
    assert "secret-cache-dir" not in json.dumps(res_sym.structured_content)
    cache_path.unlink()

    # Float in provenance sidecar fails closed on draft_claim_checks and papers_ranked.
    bad_prov = dict(prov_doc)
    bad_prov["extra_float"] = 0.25
    prov_path.write_text(json.dumps(bad_prov), encoding="utf-8")
    res_float = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": "CHK9001-1"})
    assert res_float.is_error is False
    assert res_float.structured_content is not None
    _assert_no_floats(res_float.structured_content["data"])
    dc_float = res_float.structured_content["data"]["activity"]["decision_checks"]
    assert dc_float["claim_check"] is None
    assert dc_float["pdf_page_check"] is None
    assert not (seq_folder / provenance_store.PROVENANCE_RUNS_LOCK_FILENAME).exists()
    assert not (seq_folder / audit_cache.AUDIT_CACHE_LOCK_FILENAME).exists()


def test_sources_state_projects_verified_pdf_page_maps_and_compiled_ai_declaration_readonly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import StudentSeedNote
    from essay_writer.engine.evidence_verify import load_verified_pdf_ui_page_maps
    from essay_writer.workspace.fingerprint import file_sha256

    setup_workspace(tmp_path, monkeypatch)
    essay_id = "DEC9001-1"
    seq_folder = sequence_dir("DEC9001", 1)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    # 5-page PDF: publisher cover sheet (1), printed pages 214/215/216 (2/3/4), appendix (5).
    pdf_bytes = make_standard_pdf(
        [
            [
                "Journal of Urban Transport",
                "This content downloaded from 198.51.100.1 on Mon, 01 Jan 2024",
                "All use subject to https://about.jstor.org/terms",
            ],
            ["214", "Congestion pricing lowered peak journey times across twelve corridors."],
            ["215", "Equity rebates offset commuter fares in lower-income districts."],
            ["216", "Bus headway reliability rose steadily over three years."],
            ["Appendix", "Unnumbered supplementary table."],
        ]
    )
    verified_pdf = sources_dir / "verified.pdf"
    verified_pdf.write_bytes(pdf_bytes)
    verified_sha = file_sha256(verified_pdf)

    tampered_pdf = sources_dir / "tampered.pdf"
    tampered_pdf.write_bytes(pdf_bytes)

    outside_pdf = tmp_path / "outside-secret.pdf"
    outside_pdf.write_bytes(pdf_bytes)
    symlink_pdf = sources_dir / "symlinked.pdf"
    symlink_pdf.symlink_to(outside_pdf)

    txt_file = sources_dir / "notes.txt"
    txt_file.write_text("Plain text field notes.", encoding="utf-8")

    fake_pdf = sources_dir / "fake.pdf"
    fake_pdf.write_text("Not actually a PDF document.", encoding="utf-8")

    sha_leak = "abcdef01" * 8
    store = SequenceStore(essay_id)
    store.initialize()
    c_sha = store.save_contract(
        _make_contract(
            question=(
                f"Evaluate transit policy from /Users/alice/private/brief.pdf "
                f"alice@example.com {sha_leak}\u202e."
            ),
            referencing_style="apa7",
        )
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Verified Transit Pricing Paper",
                authors=("Smith, Alice",),
                year="2024",
                locator="sources/verified.pdf",
                file_sha256=verified_sha,
                printed_pages=("214", "215", "216"),
                quotes=("Congestion pricing lowered peak journey times across twelve corridors.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Retracted Paper",
                authors=("Jones, Bob",),
                year="2023",
                locator="sources/verified.pdf",
                file_sha256=verified_sha,
                printed_pages=("214",),
                retracted=True,
            ),
            EvidenceRecord(
                source_id="S3",
                title="Tampered Paper",
                authors=("Lee, Cara",),
                year="2023",
                locator="sources/tampered.pdf",
                file_sha256="0" * 64,
                printed_pages=("214",),
            ),
            EvidenceRecord(
                source_id="S4",
                title="Symlinked Paper",
                authors=("Patel, Dev",),
                year="2022",
                locator="sources/symlinked.pdf",
                file_sha256=verified_sha,
                printed_pages=("214",),
            ),
            EvidenceRecord(
                source_id="S5",
                title="Missing Paper",
                authors=("Kim, Eva",),
                year="2022",
                locator="sources/missing.pdf",
                file_sha256=verified_sha,
            ),
            EvidenceRecord(
                source_id="S6",
                title="Text Notes",
                authors=("Ng, Finn",),
                year="2021",
                locator="sources/notes.txt",
                file_sha256=file_sha256(txt_file),
            ),
            EvidenceRecord(
                source_id="S7",
                title="Fake PDF",
                authors=("Rao, Gia",),
                year="2021",
                locator="sources/fake.pdf",
                file_sha256=file_sha256(fake_pdf),
            ),
        )
    )
    e_sha = store.save_evidence(evidence)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion pricing improves bus reliability.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Peak journey times fell.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="214",
                            quote_or_fact="lowered peak journey times",
                        ),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    sec1 = parse_section_markdown(
        section_id="sec-1",
        heading="Introduction",
        body_markdown="Congestion pricing lowered peak journey times across corridors [@S1, p. 214].",
    )
    ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=e_sha,
            title="Urban Transit Pricing Review",
            sections=(sec1,),
            seed_notes=(
                StudentSeedNote(
                    note_id="N1",
                    section_id="sec-1",
                    kind="bullet",
                    raw_text="Highlight equitable rebates for commuters.",
                ),
            ),
        )
    )

    # 1. Before compile: verified PDF page maps present; ai_use_declaration is None; zero disk writes.
    db_path = seq_folder / SEQUENCE_DB_NAME
    db_before = db_path.read_bytes()
    entries_before = {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")}

    res_uncompiled = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert res_uncompiled.is_error is False
    assert res_uncompiled.structured_content is not None
    data_uncompiled = res_uncompiled.structured_content["data"]
    _assert_no_floats(data_uncompiled)

    assert data_uncompiled["ai_use_declaration"] is None
    by_sid = {src["source_id"]: src for src in data_uncompiled["sources"]}
    assert by_sid["S1"]["pdf_page_index_map"] == {"214": 2, "215": 3, "216": 4}
    assert by_sid["S1"]["pdf_total_pages"] == 5
    for bad_sid in ("S2", "S3", "S4", "S5", "S6", "S7"):
        assert by_sid[bad_sid]["pdf_page_index_map"] == {}, bad_sid
        assert by_sid[bad_sid]["pdf_total_pages"] is None, bad_sid

    assert {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")} == entries_before
    assert not (seq_folder / "extracted-text").exists()
    assert not (sources_dir / "pdf-read-gaps.json").exists()
    assert db_path.read_bytes() == db_before

    # 2. After review + approval + compile + archive: deterministic ai_use_declaration projected cleanly.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            examiner_summary="Well-grounded.",
            claim_support_notes=(),
        )
    )
    store.approve_draft_for_compile(ms.ir_sha256, actor="student")
    store.record_compiled(ms.ir_sha256, deliverables={}, deliverable_hashes={})
    store.mark_version_archived(ms.ir_sha256, actor="system")

    db_archived_before = db_path.read_bytes()
    archived_entries_before = {p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")}

    # Enforce OS-level read-only directory mode on POSIX to prove zero writes on archived versions.
    orig_seq_mode = seq_folder.stat().st_mode
    orig_src_mode = sources_dir.stat().st_mode
    try:
        if os.name != "nt":
            os.chmod(sources_dir, stat.S_IRUSR | stat.S_IXUSR)
            os.chmod(seq_folder, stat.S_IRUSR | stat.S_IXUSR)
        res_compiled = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    finally:
        if os.name != "nt":
            os.chmod(seq_folder, orig_seq_mode)
            os.chmod(sources_dir, orig_src_mode)
    assert res_compiled.is_error is False
    assert res_compiled.structured_content is not None
    data_compiled = res_compiled.structured_content["data"]
    _assert_no_floats(data_compiled)

    decl = data_compiled["ai_use_declaration"]
    assert decl is not None
    assert decl["essay_id"] == essay_id
    assert decl["genre"] == "essay"
    assert decl["body_words"] > 0
    assert decl["opened_pdf_count"] == 6  # S1, S3, S4, S5, S6, S7 (non-retracted)
    assert decl["cited_source_count"] == 1
    assert decl["student_voice_notes_used"] == 1
    assert decl["review_passed"] is True
    assert decl["student_approved"] is True
    assert decl["unverified_citations_exported"] == 0
    assert "Essay Writer" in decl["statement"]
    assert "verification assistant" in decl["statement"]
    assert "final_draft_approved" in decl["checkpoints_approved"]
    assert "independent_review_passed" in decl["checkpoints_approved"]
    assert "plan_approved" in decl["checkpoints_approved"]
    assert "/Users/alice" not in decl["question"]
    assert "alice@example.com" not in decl["question"]
    assert sha_leak not in decl["question"]
    assert "\u202e" not in json.dumps(decl)

    # Zero disk writes inside archived essay directory
    assert {
        p.relative_to(seq_folder).as_posix() for p in seq_folder.rglob("*")
    } == archived_entries_before
    assert not (seq_folder / "extracted-text").exists()
    assert db_path.read_bytes() == db_archived_before

    # 3. Security bypass probe: symlinked ancestor above base_dir must be rejected.
    sym_parent = tmp_path / "sym-parent"
    sym_parent.symlink_to(seq_folder.parent)
    sym_base = sym_parent / seq_folder.name
    sym_maps, sym_totals = load_verified_pdf_ui_page_maps(essay_id, evidence, base_dir=sym_base)
    assert sym_maps == {}
    assert sym_totals == {}


def test_ui_sources_rejects_invisible_unicode_in_deliverables_and_essay_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine import ui_sources

    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_folder = tmp_path / "seq"
    seq_folder.mkdir()

    for bad_ch in ("\u200b", "\ufeff", "\u00ad", "\u2028", "\u202e"):
        res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": f"URB7010-1{bad_ch}"})
        assert res.is_error is True
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"

        deliverables = ui_sources._resolve_verified_deliverables(
            seq_folder,
            {"docx_path": f"essay{bad_ch}.docx"},
            expected_hashes={},
        )
        assert deliverables == [], f"Expected invisible char {bad_ch!r} rejected in deliverable"


def _json_kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


_FREE_KEY_MAP_PATHS = frozenset({"pdf_page_index_map"})
_OPTIONAL_NULLABLE_LEAVES = frozenset(
    {
        "ai_use_declaration",
        "backing_page",
        "claim_check",
        "decision_ai_audit",
        "decision_verdicts",
        "doi",
        "empty_reason",
        "file_uri",
        "journal",
        "latest_draft_number",
        "manual_citation",
        "manuscript_revision",
        "page",
        "papers_ranked",
        "pdf_file_uri",
        "pdf_page_check",
        "pdf_page_index",
        "pdf_total_pages",
        "plan_check",
        "recommended_points",
        "review_passed",
        "review_round",
        "selected_section_id",
        "sentence_id",
        "source_id",
        "target_words",
        "version_archived_reason",
    }
)
_OPTIONAL_EMPTY_LIST_LEAVES = frozenset(
    {
        "advisories",
        "citation_diagnostics",
        "claim_checks",
        "deliverables",
        "draft_citations",
        "draft_sections",
        "event_ids",
        "fact_check_items",
        "missing_fields",
        "notes",
        "requested_changes",
        "review_notes",
        "sources",
        "tutor_comments",
        "updated_sections",
    }
)
_OPTIONAL_ADDITIVE_FIXTURE_KEYS = frozenset(
    {
        "guide_paragraph",
        "guide_is_fallback",
    }
)


def _assert_fixture_shape_matches_live(
    fixture: Any,
    live: Any,
    *,
    path: str,
) -> None:
    leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
    if fixture is None and live is None:
        return
    if fixture is None or live is None:
        assert leaf in _OPTIONAL_NULLABLE_LEAVES, (
            f"{path}: unexpected null/type drift ({_json_kind(fixture)!r} vs {_json_kind(live)!r})"
        )
        return
    f_kind = _json_kind(fixture)
    l_kind = _json_kind(live)
    assert f_kind == l_kind, f"{path}: fixture type {f_kind!r} != live type {l_kind!r}"
    if isinstance(fixture, dict) and isinstance(live, dict):
        if leaf in _FREE_KEY_MAP_PATHS:
            for k, v in fixture.items():
                assert isinstance(k, str), f"{path}[{k!r}]: key must be str"
                assert isinstance(v, int) and not isinstance(v, bool), (
                    f"{path}[{k!r}]: value must be int"
                )
            return
        fixture_keys = set(fixture.keys())
        live_keys = set(live.keys())
        missing = sorted(live_keys - fixture_keys - _OPTIONAL_ADDITIVE_FIXTURE_KEYS)
        extra = sorted(fixture_keys - live_keys)
        assert not missing and not extra, (
            f"{path}: key drift against live Python payload (missing={missing}, extra={extra})"
        )
        for key in sorted(live_keys & fixture_keys):
            _assert_fixture_shape_matches_live(fixture[key], live[key], path=f"{path}.{key}")
        return
    if isinstance(fixture, list) and isinstance(live, list):
        if bool(fixture) != bool(live):
            allow_empty = leaf in _OPTIONAL_EMPTY_LIST_LEAVES and not (
                path == "sourcesState.sources"
            )
            assert allow_empty, (
                f"{path}: empty-list drift (fixture len={len(fixture)}, live len={len(live)})"
            )
        if fixture and live:
            for idx, item in enumerate(fixture):
                _assert_fixture_shape_matches_live(item, live[0], path=f"{path}[{idx}]")


@pytest.mark.contract
def test_browser_harness_fixtures_match_live_ui_payloads_and_schemas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil
    import subprocess

    from essay_ui.activity_model import (
        DecisionCheckItem,
        DecisionCheckPill,
        DecisionCheckStageSummary,
    )
    from essay_ui.sources_model import SourceDecisionVerdicts
    from essay_writer.workspace.fingerprint import file_sha256

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed on PATH")

    repo_root = Path(__file__).resolve().parents[1]
    harness_path = repo_root / "ui" / "sources" / "browser_test.mjs"
    proc = subprocess.run(
        [node, str(harness_path), "--dump-fixtures"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    fixtures = json.loads(proc.stdout)
    assert set(fixtures.keys()) == {
        "sourcesState",
        "archivedSourcesState",
        "emptySourcesState",
        "writingSheetState",
        "draftState",
        "draftStateSec2",
    }

    empty_ws = setup_workspace(tmp_path / "empty", monkeypatch, isolate_home=True)
    del empty_ws
    empty_sources_res = dispatch_writer_tool("essay_ui_sources_state", {})
    assert empty_sources_res.is_error is False
    assert isinstance(empty_sources_res.structured_content, dict)
    live_empty_sources = empty_sources_res.structured_content["data"]

    ws = setup_workspace(tmp_path / "active", monkeypatch, isolate_home=True)

    def _seed_cited_drift_essay(target_id: str, *, archive_version: bool = False) -> None:
        _seq_folder, pdf_s1, _ir_sha = _seed_rich_essay(
            ws, target_id, referencing_style="harvard_ctr", with_verdict=True
        )
        store = SequenceStore(target_id)
        ev = store.load_evidence()
        assert ev is not None
        updated_records = tuple(
            EvidenceRecord(
                **{
                    **rec.to_dict(),
                    "file_sha256": (
                        file_sha256(pdf_s1) if rec.source_id == "S1" else rec.file_sha256
                    ),
                }
            )
            for rec in ev.records
        )
        e_sha = store.save_evidence(EvidenceCatalog(records=updated_records))
        contract = store.load_contract()
        assert contract is not None
        sec1 = parse_section_markdown(
            section_id="sec-1",
            heading="Introduction",
            body_markdown="Congestion pricing reduces peak traffic delays [@S1, p. 14].",
        )
        ms = store.save_manuscript(
            ManuscriptIR(
                sequence_id=target_id,
                revision=2,
                contract_sha256=contract.content_sha256(),
                evidence_sha256=e_sha,
                title="Urban Transit Pricing Review",
                sections=(sec1,),
            )
        )
        store.save_review_verdict(
            ReviewVerdict(
                ir_sha256=ms.ir_sha256,
                passed=True,
                rubric_rows=(),
                craft_findings=(),
                revision_tickets=(),
                examiner_summary="Grounded in verified excerpts.",
                claim_support_notes=(
                    ClaimSupportNote(
                        section_id="sec-1",
                        sentence_id="sec-1-s1",
                        source_id="S1",
                        essay_claim="Pricing reduces peak traffic delays.",
                        source_says="Transit pricing reduced peak congestion by twelve percent.",
                        suggested_fix="Specify the twelve percent magnitude.",
                        severity="advisory",
                    ),
                ),
            )
        )
        store.approve_plan(actor="student")
        if archive_version:
            store.mark_version_archived(ms.ir_sha256)

    essay_id = "DRIFT7010-1"
    archived_id = "ARC7020-1"
    _seed_cited_drift_essay(essay_id)
    _seed_cited_drift_essay(archived_id, archive_version=True)

    sources_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    archived_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": archived_id})
    sheet_res = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": essay_id}
    )
    draft_res = dispatch_writer_tool("essay_ui_draft_state", {"essay_id": essay_id})

    for res in (sources_res, archived_res, sheet_res, draft_res):
        assert res.is_error is False, res
        assert isinstance(res.structured_content, dict)
        assert res.structured_content["ok"] is True

    schemas_doc = json.loads(
        (repo_root / "tests" / "snapshots" / "mcp_schemas.json").read_text(encoding="utf-8")
    )
    app_schema_by_name = {
        entry["name"]: set(entry["output_properties"]) for entry in schemas_doc["writer_app_tools"]
    }
    for tool_name, res in (
        ("essay_ui_sources_state", sources_res),
        ("essay_ui_writing_sheet", sheet_res),
        ("essay_ui_draft_state", draft_res),
    ):
        assert isinstance(res.structured_content, dict)
        assert set(res.structured_content.keys()).issubset(app_schema_by_name[tool_name])
        assert {"tool", "action", "ok", "summary", "data"}.issubset(
            set(res.structured_content.keys())
        )

    assert sources_res.structured_content is not None
    assert archived_res.structured_content is not None
    assert sheet_res.structured_content is not None
    assert draft_res.structured_content is not None
    live_sources = sources_res.structured_content["data"]
    live_archived_sources = archived_res.structured_content["data"]
    live_sheet = sheet_res.structured_content["data"]
    live_draft = draft_res.structured_content["data"]

    _assert_fixture_shape_matches_live(fixtures["sourcesState"], live_sources, path="sourcesState")
    _assert_fixture_shape_matches_live(
        fixtures["archivedSourcesState"], live_archived_sources, path="archivedSourcesState"
    )
    _assert_fixture_shape_matches_live(
        fixtures["emptySourcesState"], live_empty_sources, path="emptySourcesState"
    )
    _assert_fixture_shape_matches_live(
        fixtures["writingSheetState"], live_sheet, path="writingSheetState"
    )
    _assert_fixture_shape_matches_live(fixtures["draftState"], live_draft, path="draftState")
    _assert_fixture_shape_matches_live(
        fixtures["draftStateSec2"], live_draft, path="draftStateSec2"
    )

    sample_verdicts = SourceDecisionVerdicts(supported=1).to_dict()
    for idx, src in enumerate(fixtures["sourcesState"]["sources"]):
        if src.get("decision_verdicts") is not None:
            _assert_fixture_shape_matches_live(
                src["decision_verdicts"],
                sample_verdicts,
                path=f"sourcesState.sources[{idx}].decision_verdicts",
            )

    sample_stage = DecisionCheckStageSummary(
        stage_id="claim_check",
        title="Claim check",
        checked_count=1,
        issue_count=1,
        pills=(DecisionCheckPill(label="Supported", count=1, tone="ok"),),
        items=(
            DecisionCheckItem(
                status_label="Supported",
                tone="ok",
                source_label="Smith (2024)",
                claim_text="Claim.",
                source_quote="Quote.",
                section_label="Intro",
            ),
        ),
    ).to_dict()
    claim_check_fixture = fixtures["sourcesState"]["activity"]["decision_checks"]["claim_check"]
    _assert_fixture_shape_matches_live(
        claim_check_fixture,
        sample_stage,
        path="sourcesState.activity.decision_checks.claim_check",
    )

    mutated_rename = dict(fixtures["sourcesState"])
    mutated_rename["renamed_phase_field"] = mutated_rename.pop("phase")
    with pytest.raises(AssertionError, match="key drift"):
        _assert_fixture_shape_matches_live(mutated_rename, live_sources, path="sourcesState")

    mutated_null = dict(fixtures["sourcesState"])
    mutated_null["counts"] = None
    with pytest.raises(AssertionError, match="null/type drift"):
        _assert_fixture_shape_matches_live(mutated_null, live_sources, path="sourcesState")

    mutated_empty = dict(fixtures["sourcesState"])
    mutated_empty["sources"] = []
    with pytest.raises(AssertionError, match="empty-list drift"):
        _assert_fixture_shape_matches_live(mutated_empty, live_sources, path="sourcesState")


def test_title_casing_pipeline_exports_bridge_scrub_and_legacy_compat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from docx import Document

    import camp_cite
    from essay_ui import SourcesViewPayload, build_sources_view
    from essay_writer.citations.camp_cite_adapter import evidence_record_to_source_card
    from essay_writer.engine.gate_render_bridge import evidence_to_word_sources
    from essay_writer.engine.ui_sources_scrub import (
        scrub_evidence_dict,
        scrub_title_casing_advisories_map,
    )
    from essay_writer.word.render import render_word

    assert hasattr(camp_cite, "TitleCasing")
    assert callable(camp_cite.title_casing_advisories)

    rec_raw = EvidenceRecord(
        source_id="S1",
        title="The African Union and Climate Policy",
        authors=("Smith, J.",),
        year="2024",
        journal="African Affairs",
        source_type="journal_article",
    )
    rec_sentence = EvidenceRecord(
        source_id="S1",
        title="The African Union and Climate Policy",
        authors=("Smith, J.",),
        year="2024",
        journal="African Affairs",
        source_type="journal_article",
        title_casing="sentence",
    )
    assert evidence_record_to_source_card(rec_raw).title_casing == "raw"
    assert evidence_record_to_source_card(rec_sentence).title_casing == "sentence"

    raw_word_rows = evidence_to_word_sources(EvidenceCatalog(records=(rec_raw,)))
    sent_word_rows = evidence_to_word_sources(EvidenceCatalog(records=(rec_sentence,)))
    assert "title_casing" not in raw_word_rows[0]
    assert sent_word_rows[0]["title_casing"] == "sentence"

    draft_data = {
        "title": "Climate Governance",
        "referencing_style": "apa7",
        "sections": [{"heading": "Body", "paragraphs": ["Policy shifts matter [@S1]."]}],
    }
    raw_bytes = render_word(draft_data, raw_word_rows, {"referencing_style": "apa7"})
    sent_bytes = render_word(draft_data, sent_word_rows, {"referencing_style": "apa7"})

    raw_text = "\n".join(p.text for p in Document(io.BytesIO(raw_bytes)).paragraphs)
    sent_text = "\n".join(p.text for p in Document(io.BytesIO(sent_bytes)).paragraphs)
    assert "African Union" in sent_text
    assert "The African Union and Climate Policy." in sent_text
    assert "The African Union and Climate Policy." not in raw_text

    scrubbed_ev = scrub_evidence_dict(EvidenceCatalog(records=(rec_sentence,)))
    assert scrubbed_ev is not None
    assert scrubbed_ev["records"][0]["title_casing"] == "sentence"

    class _BadCasingCatalog:
        def to_dict(self) -> dict[str, Any]:
            return {
                "records": [
                    {**rec_raw.to_dict(), "title_casing": "bogus"},
                    {**rec_raw.to_dict(), "source_id": "S2", "title_casing": 123},
                ]
            }

    clamped_ev = scrub_evidence_dict(_BadCasingCatalog())  # type: ignore[arg-type]
    assert clamped_ev is not None
    assert clamped_ev["records"][0]["title_casing"] == "raw"
    assert clamped_ev["records"][1]["title_casing"] == "raw"

    scrubbed_advisories = scrub_title_casing_advisories_map(
        {"S1": ("S1: Check \u202e/Users/alice/secret.pdf\x00 'African Union'.", "")}
    )
    assert len(scrubbed_advisories["S1"]) == 1
    assert "\u202e" not in scrubbed_advisories["S1"][0]
    assert "\x00" not in scrubbed_advisories["S1"][0]
    assert "/Users/alice" not in scrubbed_advisories["S1"][0]

    payload = build_sources_view(
        evidence=EvidenceCatalog(records=(rec_sentence,)),
        title_casing_advisories_by_id={"S1": ("Note",)},
        active_essay_id="TC1001-1",
    )
    dumped = payload.to_dict()
    assert dumped["sources"][0]["title_casing"] == "sentence"
    assert dumped["sources"][0]["title_casing_advisories"] == ["Note"]
    reparsed = SourcesViewPayload.from_dict(dumped)
    assert reparsed.sources[0].title_casing == "sentence"
    assert reparsed.sources[0].title_casing_advisories == ("Note",)

    legacy = dict(dumped)
    legacy_source = dict(dumped["sources"][0])
    legacy_source.pop("title_casing")
    legacy_source.pop("title_casing_advisories")
    legacy["sources"] = [legacy_source]
    parsed_legacy = SourcesViewPayload.from_dict(legacy)
    assert parsed_legacy.sources[0].title_casing == "raw"
    assert parsed_legacy.sources[0].title_casing_advisories == ()


def test_essay_ui_source_set_title_casing_e2e_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.citations.lean_kernel import (
        LeanKernelUnavailableError,
        locate_camp_cite_cli,
    )

    env_cli = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    if env_cli:
        cli_path = Path(env_cli)
    else:
        try:
            cli_path = locate_camp_cite_cli()
        except LeanKernelUnavailableError:
            pytest.skip("camp-cite-cli binary not available")
    if not cli_path.is_file():
        pytest.skip("camp-cite-cli binary not available")
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    ws = setup_workspace(tmp_path / "tc_ws", monkeypatch, isolate_home=True)
    del ws
    essay_id = "TC7010-1"
    store = SequenceStore(essay_id)
    store.save_contract(_make_contract(referencing_style="apa7"))
    s1 = EvidenceRecord(
        source_id="S1",
        title="The African Union and Climate Policy",
        authors=("Smith, J.",),
        year="2024",
        journal="African Affairs",
        source_type="journal_article",
        doi="10.1000/au.2024",
        quotes=("Regional climate policy expanded.",),
    )
    s2 = EvidenceRecord(
        source_id="S2",
        title="E. coli Resistance in Urban Wastewater",
        authors=("Patel, P.",),
        year="2023",
        journal="Water Research",
        source_type="journal_article",
    )
    original_ev = EvidenceCatalog(records=(s1, s2))
    store.save_evidence(original_ev)

    by_name = {t.name: t for t in ALL_WRITER_TOOL_SPECS}
    assert "essay_ui_source_set_title_casing" in by_name
    assert all(t.name != "essay_ui_source_set_title_casing" for t in WRITER_TOOL_SPECS)
    spec = by_name["essay_ui_source_set_title_casing"]
    assert spec.meta == {"ui": {"visibility": ["app"]}}
    assert spec.input_schema.get("additionalProperties") is False
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                "essay_id": essay_id,
                "source_id": "S1",
                "title_casing": "upper",
            },
            spec.input_schema,
        )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                "essay_id": essay_id,
                "source_id": "S1",
                "title_casing": "sentence",
                "extra": True,
            },
            spec.input_schema,
        )

    before_res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert before_res.is_error is False
    assert isinstance(before_res.structured_content, dict)
    before_sources = {s["source_id"]: s for s in before_res.structured_content["data"]["sources"]}
    assert before_sources["S1"]["title_casing"] == "raw"
    assert before_sources["S1"]["title_casing_advisories"]
    assert any("African Union" in msg for msg in before_sources["S1"]["title_casing_advisories"])
    assert (
        "The African Union and Climate Policy." not in before_sources["S1"]["formatted_reference"]
    )

    title_mode_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S1", "title_casing": "title"},
    )
    assert title_mode_res.is_error is False
    assert isinstance(title_mode_res.structured_content, dict)
    title_sources = {
        s["source_id"]: s for s in title_mode_res.structured_content["data"]["sources"]
    }
    assert title_sources["S1"]["title_casing"] == "title"
    assert title_sources["S1"]["title_casing_advisories"]

    after_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S1", "title_casing": "sentence"},
    )
    assert after_res.is_error is False
    assert isinstance(after_res.structured_content, dict)
    after_sources = {s["source_id"]: s for s in after_res.structured_content["data"]["sources"]}
    assert after_sources["S1"]["title_casing"] == "sentence"
    assert after_sources["S1"]["title_casing_advisories"] == []
    assert "The African Union and Climate Policy." in after_sources["S1"]["formatted_reference"]
    assert after_sources["S2"]["title_casing"] == "raw"
    assert after_sources["S2"]["title"] == s2.title

    reloaded_ev = store.load_evidence()
    assert reloaded_ev is not None
    assert reloaded_ev.catalog_sha256 != original_ev.catalog_sha256
    reloaded_s1 = reloaded_ev.by_id("S1")
    reloaded_s2 = reloaded_ev.by_id("S2")
    assert reloaded_s1.title_casing == "sentence"
    assert reloaded_s1.title == s1.title
    assert reloaded_s1.doi == s1.doi
    assert reloaded_s1.quotes == s1.quotes
    assert reloaded_s2 == s2

    reloaded_view = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert reloaded_view.is_error is False
    assert isinstance(reloaded_view.structured_content, dict)
    r_s1 = {s["source_id"]: s for s in reloaded_view.structured_content["data"]["sources"]}["S1"]
    assert r_s1["title_casing"] == "sentence"
    assert r_s1["title_casing_advisories"] == []
    assert "The African Union and Climate Policy." in r_s1["formatted_reference"]

    s2_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S2", "title_casing": "sentence"},
    )
    assert s2_res.is_error is False
    assert isinstance(s2_res.structured_content, dict)
    s2_after = {s["source_id"]: s for s in s2_res.structured_content["data"]["sources"]}["S2"]
    assert "E. coli Resistance in Urban Wastewater." in s2_after["formatted_reference"]

    missing_essay = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": "MISS9999-1", "source_id": "S1", "title_casing": "sentence"},
    )
    assert missing_essay.is_error is True
    assert missing_essay.structured_content["error_code"] == "not-found"

    for bad_args, expected_code in (
        ({"essay_id": "../bad", "source_id": "S1", "title_casing": "sentence"}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "S99", "title_casing": "sentence"}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "bad", "title_casing": "sentence"}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "S1", "title_casing": "upper"}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "S1", "title_casing": ""}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "S1", "title_casing": None}, "invalid-input"),
        ({"essay_id": essay_id, "source_id": "S1", "title_casing": 123}, "invalid-input"),
    ):
        err_res = dispatch_writer_tool("essay_ui_source_set_title_casing", bad_args)
        assert err_res.is_error is True
        assert isinstance(err_res.structured_content, dict)
        assert err_res.structured_content["error_code"] == expected_code

    reviewer_res = dispatch_reviewer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S1", "title_casing": "sentence"},
    )
    assert reviewer_res.is_error is True
    assert isinstance(reviewer_res.structured_content, dict)
    assert reviewer_res.structured_content["error_code"] == "writer-seat-only"

    archived_id = "ARC7011-1"
    _seed_rich_essay(tmp_path / "arc_unused", archived_id, archive_version=True)
    arch_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": archived_id, "source_id": "S1", "title_casing": "sentence"},
    )
    assert arch_res.is_error is True
    assert isinstance(arch_res.structured_content, dict)
    assert arch_res.structured_content["error_code"] == "version-archived-readonly"


def test_essay_ui_source_set_title_casing_seals_noop_and_missing_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = setup_workspace(tmp_path / "tc_seal_ws", monkeypatch, isolate_home=True)
    essay_id = "TC7020-1"
    _seq_folder, _pdf_s1, initial_ir_sha = _seed_rich_essay(
        ws, essay_id, referencing_style="apa7", with_verdict=True
    )
    store = SequenceStore(essay_id)
    store.approve_draft_for_compile(initial_ir_sha, actor="student")
    assert store.is_draft_approved_for_compile(initial_ir_sha) is True

    before_ms = store.load_latest_manuscript()
    before_ev = store.load_evidence()
    assert before_ms is not None and before_ev is not None
    before_prov = store.list_provenance()

    missing_cli = tmp_path / "nonexistent-camp-cite-cli"
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(missing_cli))

    changed_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S1", "title_casing": "sentence"},
    )
    assert changed_res.is_error is True
    assert isinstance(changed_res.structured_content, dict)
    assert changed_res.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert "saved" in changed_res.structured_content["summary"].lower()
    assert changed_res.structured_content["data"]["saved"] is True

    after_ev = store.load_evidence()
    after_ms = store.load_latest_manuscript()
    after_prov = store.list_provenance()
    assert after_ev is not None and after_ms is not None
    assert after_ev.by_id("S1").title_casing == "sentence"
    assert after_ev.catalog_sha256 != before_ev.catalog_sha256
    assert after_ms.revision == before_ms.revision + 1
    assert after_ms.ir_sha256 != before_ms.ir_sha256
    assert store.is_draft_approved_for_compile(initial_ir_sha) is False
    assert store.is_draft_approved_for_compile(after_ms.ir_sha256) is False
    assert len(after_prov) == len(before_prov) + 1
    assert after_prov[-1]["event_type"] == "evidence_saved"
    assert after_prov[-1]["actor"] == "student"

    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=after_ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            examiner_summary="Verified after title casing update.",
        )
    )
    store.approve_draft_for_compile(after_ms.ir_sha256, actor="student")
    assert store.is_draft_approved_for_compile(after_ms.ir_sha256) is True
    reapproved_prov = store.list_provenance()

    noop_res = dispatch_writer_tool(
        "essay_ui_source_set_title_casing",
        {"essay_id": essay_id, "source_id": "S1", "title_casing": "sentence"},
    )
    assert noop_res.is_error is True
    assert isinstance(noop_res.structured_content, dict)
    assert noop_res.structured_content["error_code"] == "camp-cite-cli-unavailable"

    noop_ev = store.load_evidence()
    noop_ms = store.load_latest_manuscript()
    noop_prov = store.list_provenance()
    assert noop_ev is not None and noop_ms is not None
    assert noop_ev.catalog_sha256 == after_ev.catalog_sha256
    assert noop_ms.revision == after_ms.revision
    assert noop_ms.ir_sha256 == after_ms.ir_sha256
    assert store.is_draft_approved_for_compile(after_ms.ir_sha256) is True
    assert len(noop_prov) == len(reapproved_prov)


def test_essay_ui_source_set_title_casing_rejects_blank_and_never_echoes_bidi_essay_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.mcp.tool_ui_sources import handle_ui_source_set_title_casing

    setup_workspace(tmp_path / "tc_bidi_ws", monkeypatch, isolate_home=True)

    direct_cases = (
        {"essay_id": "URB7010-1\u202e", "source_id": "", "title_casing": "sentence"},
        {"essay_id": "URB7010-1\u202e", "source_id": "S1", "title_casing": ""},
        {"essay_id": "URB7010-1\x00", "source_id": "", "title_casing": "sentence"},
        {"essay_id": "../escape", "source_id": "", "title_casing": "sentence"},
        {"essay_id": "../escape", "source_id": "S1", "title_casing": ""},
        {"essay_id": "   ", "source_id": "S1", "title_casing": "sentence"},
    )
    for bad_args in direct_cases:
        res = handle_ui_source_set_title_casing(bad_args)
        assert res.is_error is True, bad_args
        assert isinstance(res.structured_content, dict)
        assert res.structured_content["error_code"] == "invalid-input"
        assert res.structured_content["essay_id"] is None
        assert "\u202e" not in json.dumps(res.structured_content, ensure_ascii=False)

    for bad_eid in ("   ", "URB7010-1\u202e", "URB7010-1\n"):
        res = dispatch_writer_tool(
            "essay_ui_source_set_title_casing",
            {"essay_id": bad_eid, "source_id": "S1", "title_casing": "sentence"},
        )
        assert res.is_error is True, repr(bad_eid)
        assert isinstance(res.structured_content, dict)
        assert res.structured_content["error_code"] == "invalid-input"
        assert res.structured_content["essay_id"] is None


def test_essay_ui_sources_state_exposes_guardrails_provenance_and_scrubs_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_ui import SourcesViewPayload, build_sources_view
    from essay_writer.engine.ui_sources_scrub import scrub_citation_meta_map

    setup_workspace(tmp_path / "guardrails_ui_ws", monkeypatch, isolate_home=True)

    for style_id, expected_rule in (
        ("harvard_ctr", "G2.1"),
        ("apa7", "10.1"),
        ("harvard_au", "unsw_journal"),
    ):
        eid = f"GR{style_id[:3].upper()}101-1"
        store = SequenceStore(eid)
        store.save_contract(
            AssignmentContract(
                brief_sha256="a" * 64,
                rubric_sha256=None,
                genre="essay",
                question="How does transit policy shape urban mobility?",
                word_band=WordBand(min_words=800, max_words=1200, target_words=1000),
                cover_spec=CoverSpec(required_fields=("Student Name",)),
                required_headings=("Introduction",),
                rubric_criteria=(
                    RubricRow(
                        criterion="Analysis",
                        weight_percent=100.0,
                        top_band_description="Clear analysis.",
                    ),
                ),
                gather_floor=1,
                referencing_style=style_id,
            )
        )
        store.save_evidence(
            EvidenceCatalog(
                records=(
                    EvidenceRecord(
                        source_id="S1",
                        title="Urban Corridors",
                        authors=("Smith, Jane",),
                        year="2024",
                        journal="Transport Studies",
                        volume="12",
                        issue="3",
                        pages="10-20",
                        source_type="journal_article",
                        source_origin="crossref",
                    ),
                    EvidenceRecord(
                        source_id="S2",
                        title="Incomplete Draft Note",
                        authors=("Patel, Priya",),
                        year="",
                        source_type="book",
                        source_origin="user_entered",
                    ),
                )
            )
        )
        res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": eid})
        assert res.is_error is False, res
        assert isinstance(res.structured_content, dict)
        by_id = {s["source_id"]: s for s in res.structured_content["data"]["sources"]}
        s1 = by_id["S1"]
        assert s1["citation_style_id"] == style_id
        assert s1["citation_section_rule_id"] == expected_rule
        assert s1["citation_verdict"] == "ready"
        assert s1["source_origin"] == "crossref"
        assert s1["missing_fields"] == []
        assert s1["citation_diagnostics"] == []

        s2 = by_id["S2"]
        assert s2["citation_style_id"] == style_id
        assert s2["citation_verdict"] == "needs_input"
        assert s2["source_origin"] == "user_entered"
        assert "year" in s2["missing_fields"]

    scrubbed = scrub_citation_meta_map(
        {
            "S1": {
                "citation_style_id": "harvard_ctr",
                "citation_section_rule_id": "G19.18\u202e",
                "citation_verdict": "refused",
                "source_origin": "pdf",
                "missing_fields": ["ctr_section"],
                "citation_diagnostics": [
                    {
                        "code": "UNSUPPORTED_SECTION",
                        "severity": "error",
                        "message": "Refused /Users/alice/secret.pdf\x00 rule G19.18.",
                        "location": "",
                        "source_id": "S1",
                        "suggestion": "Pick a supported section.",
                    }
                ]
                * 30,
            }
        }
    )
    assert len(scrubbed["S1"]["citation_diagnostics"]) <= 20
    diag0 = scrubbed["S1"]["citation_diagnostics"][0]
    assert "/Users/alice" not in diag0["message"]
    assert "\x00" not in diag0["message"]
    assert "\u202e" not in scrubbed["S1"]["citation_section_rule_id"]

    payload = build_sources_view(
        evidence={
            "records": [{"source_id": "S1", "title": "Paper", "authors": ["A"], "year": "2024"}]
        },
        citation_meta_by_id=scrubbed,
        active_essay_id="GR101-1",
    )
    dumped = payload.to_dict()
    assert dumped["sources"][0]["citation_verdict"] == "refused"
    assert dumped["sources"][0]["citation_diagnostics"][0]["code"] == "UNSUPPORTED_SECTION"
    reparsed = SourcesViewPayload.from_dict(dumped)
    assert reparsed.sources[0].citation_verdict == "refused"
    assert reparsed.sources[0].citation_section_rule_id == "G19.18"
    assert reparsed.sources[0].source_origin == "pdf"
    assert reparsed.sources[0].missing_fields == ("ctr_section",)
    assert reparsed.sources[0].citation_diagnostics[0].code == "UNSUPPORTED_SECTION"


def test_format_sources_with_guardrails_batches_lean_once_and_matches_per_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch UI guardrail projection invokes camp-cite-cli once (not N+1) with exact per-card parity."""
    from camp_cite import DocumentCitationPlan, ReferenceEntry
    from camp_cite._generate_guardrails import evaluate_source_guardrails, extract_plan_guardrails
    from camp_cite.styles.apa7 import _lean_bridge as apa7_bridge
    from camp_cite.styles.harvard_au import _lean_bridge as harvard_au_bridge
    from camp_cite.styles.harvard_ctr import _lean_bridge as harvard_ctr_bridge
    from essay_writer.citations.camp_cite_adapter import (
        evidence_record_to_source_card,
        get_essay_style,
    )
    from essay_writer.engine.ui_sources_casing import format_sources_with_guardrails

    records = (
        EvidenceRecord(
            source_id="S1",
            title="Urban Congestion Pricing",
            authors=("Smith, Alice",),
            year="2024",
            source_type="journal_article",
            journal="Transport Policy",
            volume="128",
            issue="2",
            pages="12-24",
            doi="10.1000/congestion.2024",
            locator="sources/s1.pdf",
            source_origin="crossref",
        ),
        EvidenceRecord(
            source_id="S2",
            title="Missing Year Article",
            authors=("Patel, Priya",),
            year="",
            source_type="journal_article",
            journal="Urban Studies",
            locator="sources/s2.pdf",
            source_origin="user_entered",
        ),
        EvidenceRecord(
            source_id="S3",
            title="Book Missing Publisher",
            authors=("Lee, Dana",),
            year="2022",
            source_type="book",
            locator="sources/s3.pdf",
            source_origin="pdf",
        ),
        EvidenceRecord(
            source_id="S4",
            title="City Transit Dashboard",
            authors=("Transport for London",),
            year="2023",
            source_type="webpage",
            url="https://example.org/transit",
            locator="sources/s4.pdf",
            source_origin="user_entered",
        ),
        EvidenceRecord(
            source_id="S5",
            title="Retracted Urban Heat Paper",
            authors=("Brown, Chris",),
            year="2021",
            source_type="journal_article",
            journal="Energy Notes",
            volume="9",
            pages="1-10",
            retracted=True,
            locator="sources/s5.pdf",
            source_origin="openalex",
        ),
        EvidenceRecord(
            source_id="S6",
            title="Edited Chapter Without Pages",
            authors=("Kim, Min",),
            year="2020",
            source_type="book_chapter",
            journal="Handbook of Urban Mobility",
            publisher="Oxford University Press",
            locator="sources/s6.pdf",
            source_origin="user_entered",
        ),
    )
    catalog = EvidenceCatalog(records=records)
    bridges = {
        "harvard_ctr": harvard_ctr_bridge,
        "apa7": apa7_bridge,
        "harvard_au": harvard_au_bridge,
    }

    for style_id, bridge_mod in bridges.items():
        plugin = get_essay_style(style_id)
        expected_by_id: dict[str, tuple[list[str], str, list[dict[str, Any]]]] = {}
        for rec in records:
            card = evidence_record_to_source_card(rec)
            single_plan = plugin.plan_document([card])
            entries = {e.source_id: e.text for e in plugin.render_bibliography(single_plan)}
            p_verdict, p_diags, _p_secs = extract_plan_guardrails(single_plan)
            missing, _notes = plugin.check_missing_fields(card)
            verdict, _origin, diags, _extra = evaluate_source_guardrails(
                card,
                plan_verdict=p_verdict,
                plan_diagnostics=p_diags,
                missing_fields=missing,
                has_rendered_entry=bool(entries.get(rec.source_id, "").strip()),
                was_bare_offline=False,
            )
            expected_by_id[rec.source_id] = (
                list(missing),
                verdict,
                [
                    {
                        "code": d.code,
                        "severity": d.severity,
                        "message": d.message,
                        "location": d.location,
                        "source_id": d.source_id,
                        "suggestion": d.suggestion,
                    }
                    for d in diags
                ],
            )

        cli_calls = 0
        orig_cli = bridge_mod.run_camp_cite_cli_json

        def _counting_cli(payload: Any, *, _orig: Any = orig_cli) -> Any:
            nonlocal cli_calls
            cli_calls += 1
            return _orig(payload)

        monkeypatch.setattr(bridge_mod, "run_camp_cite_cli_json", _counting_cli)
        proj = format_sources_with_guardrails(catalog, style_id)
        monkeypatch.setattr(bridge_mod, "run_camp_cite_cli_json", orig_cli)

        assert cli_calls == 1, f"{style_id}: expected 1 batch Lean CLI call, got {cli_calls}"
        assert len(proj.citation_meta_by_id) == len(records)
        for rec in records:
            meta = proj.citation_meta_by_id[rec.source_id]
            exp_missing, exp_verdict, exp_diags = expected_by_id[rec.source_id]
            assert meta["missing_fields"] == exp_missing, (style_id, rec.source_id)
            assert meta["citation_verdict"] == exp_verdict, (style_id, rec.source_id)
            assert meta["citation_diagnostics"] == exp_diags, (style_id, rec.source_id)

    fallback_calls: list[str] = []

    class _NonLeanPlugin:
        def plan_document(self, cards: Any, clusters: Any = ()) -> DocumentCitationPlan:
            del clusters
            return DocumentCitationPlan(
                style_id="harvard_ctr",
                cards={c.source_id: c for c in cards},
                bibliography_order=tuple(c.source_id for c in cards),
                extra={},
            )

        def render_bibliography(self, plan: DocumentCitationPlan) -> tuple[ReferenceEntry, ...]:
            return tuple(
                ReferenceEntry(source_id=sid, text=f"Ref {sid}", runs=())
                for sid in plan.bibliography_order
            )

        def check_missing_fields(
            self,
            card: Any,
            *,
            was_bare_offline: bool = False,
            ignore_explicit_no_date: bool = False,
        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
            del was_bare_offline, ignore_explicit_no_date
            fallback_calls.append(card.source_id)
            return (("publisher",), ())

    monkeypatch.setattr(
        "essay_writer.engine.ui_sources_casing.get_essay_style",
        lambda _style: _NonLeanPlugin(),
    )
    fallback_proj = format_sources_with_guardrails(EvidenceCatalog(records=records[:2]), "harvard")
    assert fallback_calls == ["S1", "S2"]
    assert fallback_proj.citation_meta_by_id["S1"]["missing_fields"] == ["publisher"]


def test_discover_projects_readonly_uses_lightweight_summary_with_exact_phase_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project discovery avoids full IR deserialization while matching exact phase/title parity."""
    from essay_writer.engine.sequence_eval import derive_phase, load_sequence_snapshot
    from essay_writer.engine.ui_access import discover_projects_readonly, project_title
    from essay_writer.workspace.paths import work_dir

    setup_workspace(tmp_path, monkeypatch)

    def _seed_store(seq_id: str) -> SequenceStore:
        folder = work_dir(seq_id)
        folder.mkdir(parents=True, exist_ok=True)
        store = SequenceStore(seq_id, db_path=folder / SEQUENCE_DB_NAME)
        store.initialize()
        return store

    def _sample_ev() -> EvidenceCatalog:
        return EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Transit Pricing Evidence",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/s1.pdf",
                ),
            )
        )

    def _sample_cg() -> ClaimGraph:
        return ClaimGraph(
            thesis_or_purpose="Cordon tolls curb peak congestion.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Tolls reduce peak traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
                ClaimNode(
                    claim_id="C2",
                    section_id="sec-2",
                    claim_text="Bus funding sustains mode shift.",
                    rhetorical_move="synthesis",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="13"),),
                ),
            ),
        )

    def _make_ms(
        seq_id: str,
        contract: AssignmentContract,
        evidence: EvidenceCatalog,
        *,
        section_ids: tuple[str, ...],
        title: str = "Urban Transit Pricing Essay",
    ) -> ManuscriptIR:
        sections = tuple(
            parse_section_markdown(
                sid,
                f"Section {idx}",
                f"Peak congestion declines under pricing [@S1, p. {12 + idx}].",
            )
            for idx, sid in enumerate(section_ids, start=1)
        )
        return ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256=contract.content_sha256(),
            evidence_sha256=evidence.catalog_sha256,
            title=title,
            sections=sections,
        )

    # 1. Empty DB
    _seed_store("DISC101-1")

    # 2. Contract only
    s2 = _seed_store("DISC102-1")
    s2.save_contract(_make_contract(question="Contract-only question"))

    # 3. Contract + evidence (no claim graph)
    s3 = _seed_store("DISC103-1")
    s3.save_contract(_make_contract(question="Evidence-only question"))
    s3.save_evidence(_sample_ev())

    # 4. Contract + evidence + unapproved claim graph
    s4 = _seed_store("DISC104-1")
    s4.save_contract(_make_contract(question="Unapproved plan question"))
    s4.save_evidence(_sample_ev())
    s4.save_claim_graph(_sample_cg())

    # 5. Plan approved, no manuscript
    s5 = _seed_store("DISC105-1")
    s5.save_contract(_make_contract(question="Plan approved question"))
    s5.save_evidence(_sample_ev())
    s5.save_claim_graph(_sample_cg())
    s5.approve_plan()

    # 6. Partial sections drafted
    s6 = _seed_store("DISC106-1")
    c6 = _make_contract(question="Partial draft question")
    e6 = _sample_ev()
    s6.save_contract(c6)
    s6.save_evidence(e6)
    s6.save_claim_graph(_sample_cg())
    s6.approve_plan()
    s6.save_manuscript(_make_ms("DISC106-1", c6, e6, section_ids=("sec-1",), title="Partial Draft"))

    # 7. All sections drafted, unreviewed
    s7 = _seed_store("DISC107-1")
    c7 = _make_contract(question="All drafted question")
    e7 = _sample_ev()
    s7.save_contract(c7)
    s7.save_evidence(e7)
    s7.save_claim_graph(_sample_cg())
    s7.approve_plan()
    s7.save_manuscript(
        _make_ms("DISC107-1", c7, e7, section_ids=("sec-1", "sec-2"), title="Full Draft")
    )

    # 8. Review passed, not draft approved
    s8 = _seed_store("DISC108-1")
    c8 = _make_contract(question="Reviewed question")
    e8 = _sample_ev()
    s8.save_contract(c8)
    s8.save_evidence(e8)
    s8.save_claim_graph(_sample_cg())
    s8.approve_plan()
    ms8 = s8.save_manuscript(
        _make_ms("DISC108-1", c8, e8, section_ids=("sec-1", "sec-2"), title="Reviewed Draft")
    )
    s8.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms8.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
            examiner_summary="Clear argument supported by opened sources.",
        )
    )

    # 9. Review passed + draft approved (COMPILE)
    s9 = _seed_store("DISC109-1")
    c9 = _make_contract(question="Approved question")
    e9 = _sample_ev()
    s9.save_contract(c9)
    s9.save_evidence(e9)
    s9.save_claim_graph(_sample_cg())
    s9.approve_plan()
    ms9 = s9.save_manuscript(
        _make_ms("DISC109-1", c9, e9, section_ids=("sec-1", "sec-2"), title="Ready To Compile")
    )
    s9.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms9.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
            examiner_summary="Solid evidence synthesis.",
        )
    )
    s9.approve_draft_for_compile(ms9.ir_sha256)

    # 10. Compiled (COMPLETE)
    s10 = _seed_store("DISC110-1")
    c10 = _make_contract(question="Compiled question")
    e10 = _sample_ev()
    s10.save_contract(c10)
    s10.save_evidence(e10)
    s10.save_claim_graph(_sample_cg())
    s10.approve_plan()
    ms10 = s10.save_manuscript(
        _make_ms("DISC110-1", c10, e10, section_ids=("sec-1", "sec-2"), title="Compiled Draft")
    )
    s10.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms10.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
            examiner_summary="Passed.",
        )
    )
    s10.approve_draft_for_compile(ms10.ir_sha256)
    s10.record_compiled(ms10.ir_sha256)

    # 11. Archived compiled version
    s11 = _seed_store("DISC111-1")
    c11 = _make_contract(question="Archived compiled question")
    e11 = _sample_ev()
    s11.save_contract(c11)
    s11.save_evidence(e11)
    s11.save_claim_graph(_sample_cg())
    s11.approve_plan()
    ms11 = s11.save_manuscript(
        _make_ms("DISC111-1", c11, e11, section_ids=("sec-1", "sec-2"), title="Archived Final")
    )
    s11.mark_version_archived(ms11.ir_sha256, reason="compiled")

    # 12. Archived superseded version (still derives underlying phase)
    s12 = _seed_store("DISC112-1")
    c12 = _make_contract(question="Superseded question")
    e12 = _sample_ev()
    s12.save_contract(c12)
    s12.save_evidence(e12)
    s12.save_claim_graph(_sample_cg())
    s12.approve_plan()
    ms12 = s12.save_manuscript(
        _make_ms("DISC112-1", c12, e12, section_ids=("sec-1",), title="Superseded Draft")
    )
    s12.mark_version_archived(ms12.ir_sha256, reason="superseded", superseded_by="DISC112-2")

    # 13. Legacy passing verdict JSON without explicit `reviewer_seat` (defaults to "reviewer")
    import sqlite3

    s13 = _seed_store("DISC113-1")
    c13 = _make_contract(question="Legacy verdict question")
    e13 = _sample_ev()
    s13.save_contract(c13)
    s13.save_evidence(e13)
    s13.save_claim_graph(_sample_cg())
    s13.approve_plan()
    ms13 = s13.save_manuscript(
        _make_ms(
            "DISC113-1", c13, e13, section_ids=("sec-1", "sec-2"), title="Legacy Verdict Draft"
        )
    )
    legacy_verdict_json = json.dumps(
        {
            "ir_sha256": ms13.ir_sha256,
            "passed": True,
            "rubric_rows": [],
            "craft_findings": [],
            "revision_tickets": [],
            "examiner_summary": "Legacy passing verdict without reviewer_seat.",
        }
    )
    conn13 = sqlite3.connect(str(s13.db_path))
    try:
        conn13.execute(
            "INSERT INTO review_verdicts (ir_sha256, passed, payload_json, created_at) "
            "VALUES (?, 1, ?, '2026-01-01T00:00:00+00:00')",
            (ms13.ir_sha256, legacy_verdict_json),
        )
        conn13.commit()
    finally:
        conn13.close()
    s13.approve_draft_for_compile(ms13.ir_sha256)

    all_ids = [f"DISC{n}-1" for n in range(101, 114)]
    expected: dict[str, tuple[str, str, bool, str | None]] = {}
    for sid in all_ids:
        ro = SequenceStore.open_readonly(sid, db_path=work_dir(sid) / SEQUENCE_DB_NAME)
        snap = load_sequence_snapshot(ro, include_profile=False)
        expected[sid] = (
            derive_phase(snap).value,
            project_title(snap.manuscript, snap.contract),
            snap.version_archived,
            snap.version_archived_reason,
        )

    def _forbid_full_deserialization(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("discover_projects_readonly must not deserialize full IR payloads")

    monkeypatch.setattr(EvidenceCatalog, "from_dict", classmethod(_forbid_full_deserialization))
    monkeypatch.setattr(ManuscriptIR, "from_dict", classmethod(_forbid_full_deserialization))
    monkeypatch.setattr(ReviewVerdict, "from_dict", classmethod(_forbid_full_deserialization))

    discovered = discover_projects_readonly()
    by_id = {p.option.essay_id: p.option for p in discovered}
    assert set(by_id) == set(all_ids)
    for sid in all_ids:
        opt = by_id[sid]
        exp_phase, exp_title, exp_arch, exp_reason = expected[sid]
        assert opt.phase == exp_phase, sid
        assert opt.title == exp_title, sid
        assert opt.version_archived is exp_arch, sid
        assert opt.version_archived_reason == exp_reason, sid


def test_ui_pdf_sha_cache_hits_on_unchanged_invalidates_on_edit_and_keeps_gates_uncached(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UI PDF page maps use stat-keyed SHA caching after live O_NOFOLLOW checks while gates never cache."""
    from essay_writer.engine import evidence_verify
    from essay_writer.workspace.paths import work_dir

    setup_workspace(tmp_path, monkeypatch)
    seq_id = "CACHE201-1"
    seq_folder = work_dir(seq_id)
    pdf_path = seq_folder / "sources" / "paper.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_bytes = make_standard_pdf(
        [
            ["Urban Transit Study", "Green corridors lower peak emissions.", "12"],
            ["Methods and Results", "Measured over twelve months.", "13"],
        ]
    )
    pdf_path.write_bytes(pdf_bytes)

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Transit Study",
                authors=("Smith, Alice",),
                year="2024",
                locator="sources/paper.pdf",
                printed_pages=("12", "13"),
            ),
        )
    )
    verified = evidence_verify.verify_and_open_evidence(seq_id, catalog, base_dir=seq_folder)
    verified_catalog = verified.catalog

    hash_flags: list[bool] = []
    orig_read = evidence_verify.read_regular_pdf

    def _spy_read(target: Any, *args: Any, **kwargs: Any) -> Any:
        hash_flags.append(bool(kwargs.get("compute_sha256", False)))
        return orig_read(target, *args, **kwargs)

    monkeypatch.setattr(evidence_verify, "read_regular_pdf", _spy_read)

    # 1. First UI read warms the stat-keyed SHA cache.
    maps_1, totals_1 = evidence_verify.load_verified_pdf_ui_page_maps(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert totals_1 == {"S1": 2}
    assert maps_1["S1"]["12"] == 1
    assert any(hash_flags)

    # 2. Second UI read on unchanged PDF probes live fd without re-hashing full bytes.
    hash_flags.clear()
    maps_2, totals_2 = evidence_verify.load_verified_pdf_ui_page_maps(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert maps_2 == maps_1
    assert totals_2 == totals_1
    assert hash_flags == [False], f"Expected probe-only cache hit, got compute_sha256={hash_flags}"

    # 3. Editing the PDF changes stat -> immediately misses cache, re-hashes, and rejects mismatch.
    hash_flags.clear()
    pdf_path.write_bytes(pdf_bytes + b"\n% edited\n")
    maps_3, totals_3 = evidence_verify.load_verified_pdf_ui_page_maps(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert maps_3 == {}
    assert totals_3 == {}
    assert True in hash_flags

    # 4. Replacing PDF with a symlink is ALWAYS rejected by live O_NOFOLLOW/is_link checks.
    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(pdf_bytes)
    pdf_path.write_bytes(pdf_bytes)
    maps_warm, _ = evidence_verify.load_verified_pdf_ui_page_maps(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert maps_warm["S1"]["12"] == 1
    pdf_path.unlink()
    pdf_path.symlink_to(outside_pdf)
    maps_sym, totals_sym = evidence_verify.load_verified_pdf_ui_page_maps(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert maps_sym == {}
    assert totals_sym == {}

    # 5. Gate/compile source verification NEVER uses the UI SHA cache.
    pdf_path.unlink()
    pdf_path.write_bytes(pdf_bytes)
    hash_flags.clear()
    loaded_a = evidence_verify.load_verified_source_texts(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    loaded_b = evidence_verify.load_verified_source_texts(
        seq_id, verified_catalog, base_dir=seq_folder
    )
    assert not loaded_a.disk_blockers
    assert not loaded_b.disk_blockers
    assert hash_flags == [True, True]


def test_ui_deliverable_cache_hits_on_unchanged_and_rehashes_on_change_or_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UI deliverable check caches stat-verified hashes after live magic checks and rejects edits/symlinks."""
    import hashlib

    from essay_writer.engine import ui_sources
    from essay_writer.workspace.paths import work_dir

    setup_workspace(tmp_path, monkeypatch)
    seq_dir = work_dir("CACHE202-1")
    out_dir = seq_dir / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    docx_path = out_dir / "CACHE202-final.docx"
    payload = b"PK\x03\x04" + (b"x" * 131072)
    docx_path.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    raw_deliverables = {"docx_path": str(docx_path)}
    expected_hashes = {docx_path.name: expected_sha}

    bytes_read_per_call: list[int] = []
    orig_os_read = os.read
    call_bytes = 0

    def _counting_read(fd: int, n: int) -> bytes:
        nonlocal call_bytes
        chunk = orig_os_read(fd, n)
        call_bytes += len(chunk)
        return chunk

    monkeypatch.setattr(os, "read", _counting_read)

    # 1. First call streams full deliverable to verify SHA-256.
    call_bytes = 0
    res_1 = ui_sources._resolve_verified_deliverables(
        seq_dir, raw_deliverables, expected_hashes=expected_hashes
    )
    bytes_read_per_call.append(call_bytes)
    assert res_1[0]["file_uri"] == docx_path.resolve().as_uri()
    assert bytes_read_per_call[0] == len(payload)

    # 2. Second call on unchanged file checks live fd + 4-byte ZIP magic, then hits stat cache.
    call_bytes = 0
    res_2 = ui_sources._resolve_verified_deliverables(
        seq_dir, raw_deliverables, expected_hashes=expected_hashes
    )
    bytes_read_per_call.append(call_bytes)
    assert res_2[0]["file_uri"] == docx_path.resolve().as_uri()
    assert bytes_read_per_call[1] <= 4, (
        f"Expected stat-cached hit reading only magic header, read {bytes_read_per_call[1]} bytes"
    )

    # 3. Editing the deliverable invalidates cache immediately and fails closed.
    docx_path.write_bytes(payload + b"tampered")
    res_3 = ui_sources._resolve_verified_deliverables(
        seq_dir, raw_deliverables, expected_hashes=expected_hashes
    )
    assert res_3[0]["file_uri"] is None

    # 4. Restoring then replacing with a symlink fails closed immediately even with warm cache.
    outside_docx = tmp_path / "outside.docx"
    outside_docx.write_bytes(payload)
    docx_path.write_bytes(payload)
    res_warm = ui_sources._resolve_verified_deliverables(
        seq_dir, raw_deliverables, expected_hashes=expected_hashes
    )
    assert res_warm[0]["file_uri"] == docx_path.resolve().as_uri()
    docx_path.unlink()
    docx_path.symlink_to(outside_docx)
    res_sym = ui_sources._resolve_verified_deliverables(
        seq_dir, raw_deliverables, expected_hashes=expected_hashes
    )
    assert res_sym[0]["file_uri"] is None


def test_ui_file_cache_lru_eviction_and_mtime_inode_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded LRU evicts least-recently-used entries at max=256 and invalidates on mtime/inode changes."""
    from dataclasses import dataclass

    from essay_writer.engine import ui_file_cache

    @dataclass(frozen=True)
    class _FakeRead:
        stat_result: os.stat_result
        sha256: str | None

    monkeypatch.setattr(ui_file_cache, "_UI_PDF_SHA_CACHE", type(ui_file_cache._UI_PDF_SHA_CACHE)())

    # 1. LRU bound (max=256): insert 257 distinct entries after touching entry 0 -> entry 1 is evicted, entry 0 stays hot.
    hash_calls: list[str] = []
    base_file = tmp_path / "base.pdf"
    base_file.write_bytes(b"%PDF-1.4\nbase")
    base_stat = base_file.stat()

    def _fake_read_lru(target: Path, *, compute_sha256: bool = False, **_kw: Any) -> _FakeRead:
        if compute_sha256:
            hash_calls.append(target.name)
            return _FakeRead(stat_result=base_stat, sha256=f"sha-{target.name}")
        return _FakeRead(stat_result=base_stat, sha256=None)

    for idx in range(ui_file_cache._UI_CACHE_MAX):
        res = ui_file_cache.read_ui_cached_pdf_sha256(
            tmp_path / f"p{idx}.pdf", max_bytes=1024, read_regular_pdf_fn=_fake_read_lru
        )
        assert res is not None and res[1] == f"sha-p{idx}.pdf"
    assert len(ui_file_cache._UI_PDF_SHA_CACHE) == ui_file_cache._UI_CACHE_MAX

    # Touch p0 so p1 becomes the LRU entry, then insert p256 to trigger eviction.
    hash_calls.clear()
    hit0 = ui_file_cache.read_ui_cached_pdf_sha256(
        tmp_path / "p0.pdf", max_bytes=1024, read_regular_pdf_fn=_fake_read_lru
    )
    assert hit0 is not None and hit0[1] == "sha-p0.pdf"
    assert hash_calls == []

    res_new = ui_file_cache.read_ui_cached_pdf_sha256(
        tmp_path / "p256.pdf", max_bytes=1024, read_regular_pdf_fn=_fake_read_lru
    )
    assert res_new is not None and res_new[1] == "sha-p256.pdf"
    assert len(ui_file_cache._UI_PDF_SHA_CACHE) == ui_file_cache._UI_CACHE_MAX
    assert hash_calls == ["p256.pdf"]

    # p0 is still cached (no re-hash); p1 was evicted (must re-hash).
    hash_calls.clear()
    ui_file_cache.read_ui_cached_pdf_sha256(
        tmp_path / "p0.pdf", max_bytes=1024, read_regular_pdf_fn=_fake_read_lru
    )
    assert hash_calls == []
    ui_file_cache.read_ui_cached_pdf_sha256(
        tmp_path / "p1.pdf", max_bytes=1024, read_regular_pdf_fn=_fake_read_lru
    )
    assert hash_calls == ["p1.pdf"]

    # 2. mtime_ns and inode invalidation on real files with identical byte length.
    import hashlib

    real_pdf = tmp_path / "mutated.pdf"
    body_a = b"%PDF-1.4\nAAAA"
    body_b = b"%PDF-1.4\nBBBB"
    assert len(body_a) == len(body_b)
    real_pdf.write_bytes(body_a)

    real_hash_calls = 0

    def _real_read(target: Path, *, compute_sha256: bool = False, **_kw: Any) -> _FakeRead:
        nonlocal real_hash_calls
        st = target.stat()
        if compute_sha256:
            real_hash_calls += 1
            return _FakeRead(stat_result=st, sha256=hashlib.sha256(target.read_bytes()).hexdigest())
        return _FakeRead(stat_result=st, sha256=None)

    first = ui_file_cache.read_ui_cached_pdf_sha256(
        real_pdf, max_bytes=1024, read_regular_pdf_fn=_real_read
    )
    assert first is not None and first[1] == hashlib.sha256(body_a).hexdigest()
    assert real_hash_calls == 1

    # Bump mtime_ns alone -> must miss cache and re-hash.
    st_before = real_pdf.stat()
    os.utime(real_pdf, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 5_000_000))
    second = ui_file_cache.read_ui_cached_pdf_sha256(
        real_pdf, max_bytes=1024, read_regular_pdf_fn=_real_read
    )
    assert second is not None and real_hash_calls == 2

    # Atomic replace with same size and forced identical mtime_ns -> new inode must miss cache and re-hash.
    st_mid = real_pdf.stat()
    replacement = tmp_path / "replacement.pdf"
    replacement.write_bytes(body_b)
    os.utime(replacement, ns=(st_mid.st_atime_ns, st_mid.st_mtime_ns))
    os.replace(replacement, real_pdf)
    st_after = real_pdf.stat()
    assert st_after.st_ino != st_mid.st_ino
    assert st_after.st_size == st_mid.st_size
    assert st_after.st_mtime_ns == st_mid.st_mtime_ns
    third = ui_file_cache.read_ui_cached_pdf_sha256(
        real_pdf, max_bytes=1024, read_regular_pdf_fn=_real_read
    )
    assert third is not None and third[1] == hashlib.sha256(body_b).hexdigest()
    assert real_hash_calls == 3
