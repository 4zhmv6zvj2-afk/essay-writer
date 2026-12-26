"""Live stdio E2E smoke test for vNext 7-tool writer + 1-tool isolated reviewer subprocesses."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any

import anyio
import pytest
from docx import Document
from helpers import make_standard_pdf
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

from essay_writer.mcp.server_vnext import ALL_WRITER_TOOL_NAMES, REVIEWER_TOOL_NAMES

_REPO_SRC = str(Path(__file__).resolve().parents[1] / "src")
_CREDENTIAL_ENV_VARS = (
    "OPENALEX_API_KEY",
    "CONSENSUS_API_KEY",
    "UNPAYWALL_EMAIL",
    "ESSAY_WRITER_SECRETS",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "GOOGLE_CLOUD_PROJECT",
    "ESSAY_WRITER_DECISION_MODEL",
    "ESSAY_WRITER_DECISION_RERANK",
    "ESSAY_WRITER_DECISION_AUDIT",
    "ESSAY_WRITER_DECISION_PROVIDER",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "XAI_API_KEY",
)


def _isolated_stdio_env(tmp_path: Path) -> tuple[dict[str, str], Path, Path]:
    fake_home = tmp_path / "home"
    ws_root = tmp_path / "ws"
    fake_home.mkdir(parents=True, exist_ok=True)
    ws_root.mkdir(parents=True, exist_ok=True)

    env: dict[str, str] = {}
    for key in (
        "PATH",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "COMSPEC",
        "PATHEXT",
        "VIRTUAL_ENV",
    ):
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    for secret_key in _CREDENTIAL_ENV_VARS:
        env.pop(secret_key, None)

    existing_pypath = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{_REPO_SRC}{os.pathsep}{existing_pypath}" if existing_pypath else _REPO_SRC
    )
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["CLOUDSDK_CONFIG"] = str(fake_home / ".config" / "gcloud")
    env["ESSAY_WRITER_ROOT"] = str(ws_root)
    env["PYTHONUTF8"] = "1"
    return env, fake_home, ws_root


async def _call_ok(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    res = await session.call_tool(tool_name, arguments)
    assert res.is_error is False, f"{tool_name}({arguments.get('action')}) failed: {res}"
    assert res.structured_content is not None
    structured = dict(res.structured_content)
    assert structured.get("ok") is True, structured
    return structured


def _plant_stdio_pdfs(ws_root: Path) -> None:
    sources_dir = ws_root / "Essay-writer" / "URB7010" / "versions" / "1" / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic fell by 18 percent across the inner ring.",
                ],
                ["13", "Faster bus corridors emerged after rush-hour traffic declined."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Outer Commuter Equity Impacts",
                    "Outer drivers without rail faced higher weekly travel bills.",
                ],
                ["6", "Targeted rural bus rebates reduced regressive fare burdens."],
            ]
        )
    )
    (sources_dir / "patel-2025.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "9",
                    "Reinvesting Clean Air Revenue",
                    "Dedicated bus lanes doubled peak commuter reliability.",
                ],
                ["10", "Transparent revenue reinvestment improved voter approval."],
            ]
        )
    )


def _evidence_records() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "S1",
            "title": "Urban Congestion Pricing in Practice",
            "authors": ["Smith, J."],
            "year": "2023",
            "doi": "10.1000/example.s1",
            "locator": "sources/smith-2023.pdf",
            "printed_pages": ["12", "13"],
            "quotes": ["Peak traffic fell by 18 percent across the inner ring."],
            "key_findings": ["Inner-zone charges cut peak car trips by 18 percent."],
            "journal": "Transport Policy",
            "volume": "128",
            "issue": "2",
            "pages": "12-13",
        },
        {
            "source_id": "S2",
            "title": "Outer Commuter Equity Impacts",
            "authors": ["Jones, A.", "Lee, K."],
            "year": "2024",
            "doi": "10.1000/example.s2",
            "locator": "sources/jones-2024.pdf",
            "printed_pages": ["5", "6"],
            "quotes": ["Outer drivers without rail faced higher weekly travel bills."],
            "key_findings": ["Targeted rural bus rebates offset regressive costs."],
            "journal": "Journal of Transport Geography",
            "volume": "114",
            "issue": "1",
            "pages": "5-6",
        },
        {
            "source_id": "S3",
            "title": "Reinvesting Clean Air Revenue",
            "authors": ["Patel, R."],
            "year": "2025",
            "doi": "10.1000/example.s3",
            "locator": "sources/patel-2025.pdf",
            "printed_pages": ["9", "10"],
            "quotes": ["Dedicated bus lanes doubled peak commuter reliability."],
            "key_findings": ["Reinvesting toll revenue in frequent buses improves public support."],
            "journal": "Urban Studies",
            "volume": "62",
            "issue": "3",
            "pages": "9-10",
        },
    ]


def _claim_nodes() -> list[dict[str, Any]]:
    return [
        {
            "claim_id": "c1",
            "section_id": "sec-1",
            "claim_text": "Inner-city road pricing cuts peak car volume quickly.",
            "rhetorical_move": "argument",
            "evidence_refs": [{"source_id": "S1", "page": "12"}],
        },
        {
            "claim_id": "c2",
            "section_id": "sec-2",
            "claim_text": "Outer commuters without rail face higher bills unless rebates apply.",
            "rhetorical_move": "counter_evidence",
            "evidence_refs": [{"source_id": "S2", "page": "5"}],
        },
        {
            "claim_id": "c3",
            "section_id": "sec-3",
            "claim_text": "Reinvesting revenue into reliable bus lanes aligns climate and equity goals.",
            "rhetorical_move": "synthesis",
            "evidence_refs": [{"source_id": "S3", "page": "9"}],
        },
    ]


def test_vnext_live_stdio_full_five_phase_workflow_and_shutdown_resume(tmp_path: Path) -> None:
    """Spawn bare default writer and --reviewer stdio MCP subprocesses end-to-end."""
    env, fake_home, ws_root = _isolated_stdio_env(tmp_path)
    essay_id = "URB7010-1"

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

    async def _run_e2e() -> dict[str, Any]:
        # --- Session 1: Writer handshake + Phases 1-3 up to staged section 3 preview ---
        async with stdio_client(writer_params) as (w_read, w_write):
            async with ClientSession(w_read, w_write) as writer:
                w_init = await writer.initialize()
                assert w_init.instructions is not None
                assert len(w_init.instructions.encode("utf-8")) < 6144
                w_tools = await writer.list_tools()
                assert len(w_tools.tools) == len(ALL_WRITER_TOOL_NAMES)
                assert tuple(t.name for t in w_tools.tools) == ALL_WRITER_TOOL_NAMES

                # Physical seat isolation over live stdio: writer seat refuses essay_review.
                with pytest.raises(MCPError) as review_exc:
                    await writer.call_tool(
                        "essay_review", {"action": "inspect", "essay_id": essay_id}
                    )
                assert review_exc.value.code == types.INVALID_PARAMS
                assert "reviewer connection" in review_exc.value.message.lower()

                with pytest.raises(MCPError) as unknown_w_exc:
                    await writer.call_tool("nonexistent_secret_tool", {"action": "list"})
                assert unknown_w_exc.value.code == types.INVALID_PARAMS
                assert "nonexistent_secret_tool" not in unknown_w_exc.value.message
                assert (
                    "not available on the writer connection" in unknown_w_exc.value.message.lower()
                )

                created = await _call_ok(
                    writer,
                    "essay_project",
                    {"action": "create", "module": "URB7010", "direct": True, "number": 1},
                )
                assert created["essay_id"] == essay_id
                _plant_stdio_pdfs(ws_root)

                contract_res = await _call_ok(
                    writer,
                    "essay_intake",
                    {
                        "action": "save_contract",
                        "essay_id": essay_id,
                        "question": "Can congestion pricing lower emissions fairly?",
                        "genre": "essay",
                        "min_words": 40,
                        "max_words": 2800,
                        "target_words": 2000,
                        "gather_floor": 3,
                        "required_headings": [
                            "Introduction",
                            "Equity Analysis",
                            "Policy Synthesis",
                        ],
                        "rubric_criteria": [
                            {
                                "criterion": "Evidence and critical evaluation",
                                "weight_percent": 100.0,
                                "top_band_description": "Integrates verified evidence and equity trade-offs.",
                            }
                        ],
                    },
                )
                assert contract_res["phase"] == "EVIDENCE_GRAPH"
                assert contract_res["data"]["recommended_sheet_points"] == 3

                ev_res = await _call_ok(
                    writer,
                    "essay_research",
                    {
                        "action": "save_evidence",
                        "essay_id": essay_id,
                        "records": _evidence_records(),
                    },
                )
                assert ev_res["data"]["source_count"] == 3

                cg_res = await _call_ok(
                    writer,
                    "essay_research",
                    {
                        "action": "save_claim_graph",
                        "essay_id": essay_id,
                        "thesis_or_purpose": (
                            "Congestion charges cut peak emissions fairly only when toll revenue "
                            "funds frequent outer-ring buses."
                        ),
                        "nodes": _claim_nodes(),
                    },
                )
                assert cg_res["phase"] == "EVIDENCE_GRAPH"
                assert cg_res["data"]["plan_approved"] is False

                # Stop 1: Student approves brief + argument plan before drafting starts.
                plan_res = await _call_ok(
                    writer,
                    "essay_research",
                    {"action": "approve_plan", "essay_id": essay_id},
                )
                assert plan_res["phase"] == "MICRO_SHEET_AND_DRAFTING"
                assert plan_res["data"]["plan_approved"] is True

                sheet_res = await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "writing_sheet_import",
                        "essay_id": essay_id,
                        "seed_notes": [
                            {
                                "section_id": "sec-1",
                                "raw_text": "- city toll cut central car traffic fast [@S1, p. 12]",
                            },
                            {
                                "section_id": "sec-2",
                                "raw_text": "outer drivers pay more when no train run nearby [@S2, p. 5]",
                            },
                            {
                                "section_id": "sec-3",
                                "raw_text": "put toll money into steady buses so people back the rule [@S3, p. 9]",
                            },
                        ],
                    },
                )
                assert sheet_res["data"]["staged"] is True
                assert sheet_res["data"]["imported_count"] == 3
                sheet_confirmed = await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "confirm_action",
                        "essay_id": essay_id,
                        "tx_id": sheet_res["data"]["tx_id"],
                    },
                )
                assert sheet_confirmed["data"]["imported_count"] == 3

                # Fresh 1-section slice returns only sec-1 and its mapped source S1.
                slice1 = await _call_ok(
                    writer,
                    "essay_draft",
                    {"action": "next_section", "essay_id": essay_id},
                )
                sec_slice = slice1["data"]["section_slice"]
                assert sec_slice["section_id"] == "sec-1"
                assert [e["source_id"] for e in sec_slice["evidence"]] == ["S1"]

                # Commit sections 1 & 2 directly.
                await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "commit_section",
                        "essay_id": essay_id,
                        "section_id": "sec-1",
                        "heading": "Introduction",
                        "title": "Congestion Pricing and Fair Urban Mobility",
                        "body_markdown": (
                            "City road charges cut peak car volume fast and clear room for buses "
                            "in busy streets [@S1, p. 12]. Early pricing zones lowered central "
                            "delays without forcing a full ban on private cars [@S1, p. 12]."
                        ),
                    },
                )
                await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "commit_section",
                        "essay_id": essay_id,
                        "section_id": "sec-2",
                        "heading": "Equity Analysis",
                        "body_markdown": (
                            "Outer drivers still pay more each week when no train runs near their "
                            "homes [@S2, p. 5]. Targeted bus rebates protect lower-paid workers "
                            "who commute outside central rail lines [@S2, p. 5]."
                        ),
                    },
                )

                # Stage section 3 as an unconfirmed preview, then exit subprocess (simulating shutdown).
                staged = await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "commit_section",
                        "essay_id": essay_id,
                        "section_id": "sec-3",
                        "heading": "Policy Synthesis",
                        "body_markdown": (
                            "Putting toll money into steady buses helps people back the rule "
                            "[@S3, p. 9]. Dedicated bus lanes make daily trips predictable and "
                            "align climate goals with fair access [@S3, p. 9]."
                        ),
                        "stage_preview": True,
                    },
                )
                assert staged["data"]["staged"] is True
                staged_tx_id = staged["data"]["tx_id"]
                assert isinstance(staged_tx_id, str) and staged_tx_id

        # --- Session 2: Brand-new writer subprocess resumes post-shutdown & confirms sec-3 ---
        async with stdio_client(writer_params) as (w2_read, w2_write):
            async with ClientSession(w2_read, w2_write) as writer2:
                await writer2.initialize()

                resumed = await _call_ok(
                    writer2,
                    "essay_project",
                    {"action": "resume", "essay_id": essay_id},
                )
                assert resumed["drafted_section_ids"] == ["sec-1", "sec-2"]
                assert resumed["remaining_section_ids"] == ["sec-3"]
                pending_ids = [item["tx_id"] for item in resumed["pending_actions"]]
                assert staged_tx_id in pending_ids

                confirmed = await _call_ok(
                    writer2,
                    "essay_draft",
                    {
                        "action": "confirm_action",
                        "essay_id": essay_id,
                        "tx_id": staged_tx_id,
                    },
                )
                assert confirmed["data"]["resolution"]["status"] == "confirmed"

                gates_res = await _call_ok(
                    writer2,
                    "essay_draft",
                    {"action": "gates", "essay_id": essay_id},
                )
                assert gates_res["data"]["gate_report"]["passed"] is True, gates_res

                # --- Session 3: Physically isolated reviewer subprocess inspects & seals PASS ---
                async with stdio_client(reviewer_params) as (r_read, r_write):
                    async with ClientSession(r_read, r_write) as reviewer:
                        await reviewer.initialize()
                        r_tools = await reviewer.list_tools()
                        assert len(r_tools.tools) == 1
                        assert tuple(t.name for t in r_tools.tools) == REVIEWER_TOOL_NAMES

                        # Physical seat isolation over live stdio: reviewer seat refuses writer tools.
                        with pytest.raises(MCPError) as draft_exc:
                            await reviewer.call_tool(
                                "essay_draft", {"action": "gates", "essay_id": essay_id}
                            )
                        assert draft_exc.value.code == types.INVALID_PARAMS
                        assert "reviewer connection" in draft_exc.value.message.lower()

                        with pytest.raises(MCPError) as unknown_r_exc:
                            await reviewer.call_tool("another_unknown_tool", {"action": "list"})
                        assert unknown_r_exc.value.code == types.INVALID_PARAMS
                        assert "another_unknown_tool" not in unknown_r_exc.value.message
                        assert (
                            "not available on the reviewer connection"
                            in unknown_r_exc.value.message.lower()
                        )

                        inspected = await _call_ok(
                            reviewer,
                            "essay_review",
                            {"action": "inspect", "essay_id": essay_id},
                        )
                        assert inspected["data"]["review_context"]["gate_report"]["passed"] is True

                        verdict_res = await _call_ok(
                            reviewer,
                            "essay_review",
                            {
                                "action": "record_verdict",
                                "essay_id": essay_id,
                                "ir_sha256": inspected["data"]["ir_sha256"],
                                "passed": True,
                                "rubric_rows": [
                                    {
                                        "criterion": "Evidence and critical evaluation",
                                        "weight_percent": 100.0,
                                        "top_band_description": (
                                            "Clear synthesis backed by verified sources."
                                        ),
                                    }
                                ],
                            },
                        )
                        assert verdict_res["data"]["verdict"]["passed"] is True
                        assert verdict_res["data"]["blocked_by_required_checks"] is False

                # Stop 4: Student approves reviewed draft on writer subprocess #2 before compiling.
                approved = await _call_ok(
                    writer2,
                    "essay_compile",
                    {"action": "approve_draft", "essay_id": essay_id},
                )
                assert approved["phase"] == "COMPILE"
                assert approved["data"]["student_approved"] is True

                # Back on writer subprocess #2: compile deliverables & pack redacted support.zip.
                support_zip = ws_root / "support.zip"
                compiled = await _call_ok(
                    writer2,
                    "essay_compile",
                    {"action": "compile", "essay_id": essay_id},
                )
                deliverables = compiled["data"]["deliverables"]

                bundle = await _call_ok(
                    writer2,
                    "essay_system",
                    {
                        "action": "support_bundle",
                        "essay_id": essay_id,
                        "output_path": str(support_zip),
                    },
                )
                assert bundle["data"]["bundle_path"] == str(support_zip)
                return deliverables

    deliverables = anyio.run(_run_e2e)

    # 1. Verify compiled .docx contains formatted Harvard citations + References and ZERO @S# tags.
    docx_path = Path(deliverables["docx_path"])
    assert docx_path.is_file()
    doc = Document(str(docx_path))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert re.search(r"@S\d+", full_text) is None, full_text
    assert "Smith, 2023, p. 12" in full_text
    assert "Jones and Lee, 2024, p. 5" in full_text
    assert "Patel, 2025, p. 9" in full_text
    assert "References" in full_text
    assert "Urban congestion pricing in practice" in full_text
    assert "Outer commuter equity impacts" in full_text
    assert "Reinvesting clean air revenue" in full_text

    # 2. Verify provenance.json ends with "compiled".
    prov_path = Path(deliverables["provenance_path"])
    assert prov_path.is_file()
    provenance = json.loads(prov_path.read_text(encoding="utf-8"))
    assert provenance["sequence_id"] == essay_id
    events = provenance["provenance_events"]
    assert events and events[-1]["event_type"] == "compiled"

    # 3. Verify sequence.db exists with ZERO lingering SQLite sidecars (sequence.db-*).
    seq_dir = ws_root / "Essay-writer" / "URB7010" / "versions" / "1"
    db_file = seq_dir / "sequence.db"
    assert db_file.is_file()
    sidecars = list(seq_dir.glob("sequence.db-*"))
    assert sidecars == [], f"Unexpected SQLite sidecars lingered on disk: {sidecars}"

    # 4. Verify 0600 redacted support.zip contains scrubbed sequence-snapshot.json.
    support_zip = ws_root / "support.zip"
    assert support_zip.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(support_zip.stat().st_mode) == 0o600
    with zipfile.ZipFile(support_zip, "r") as zf:
        assert "sequence-snapshot.json" in zf.namelist()
        snap_text = zf.read("sequence-snapshot.json").decode("utf-8")
    snap_data = json.loads(snap_text)
    assert snap_data["sequence_id"] == essay_id
    assert str(fake_home) not in snap_text
    assert str(ws_root) not in snap_text


def test_vnext_flag_remains_accepted_stdio_compatibility_alias(tmp_path: Path) -> None:
    """Explicit --vnext and --vnext --reviewer remain accepted aliases serving the 8-tool surface."""
    env, _fake_home, _ws_root = _isolated_stdio_env(tmp_path)
    writer_alias = StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer", "--vnext"],
        env=env,
    )
    reviewer_alias = StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer", "--vnext", "--reviewer"],
        env=env,
    )

    async def _check_aliases() -> None:
        async with stdio_client(writer_alias) as (w_read, w_write):
            async with ClientSession(w_read, w_write) as writer:
                await writer.initialize()
                w_tools = await writer.list_tools()
                assert tuple(t.name for t in w_tools.tools) == ALL_WRITER_TOOL_NAMES

        async with stdio_client(reviewer_alias) as (r_read, r_write):
            async with ClientSession(r_read, r_write) as reviewer:
                await reviewer.initialize()
                r_tools = await reviewer.list_tools()
                assert tuple(t.name for t in r_tools.tools) == REVIEWER_TOOL_NAMES

    anyio.run(_check_aliases)
