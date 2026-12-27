"""Live stdio E2E buckets for the vNext writer + isolated reviewer subprocesses."""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import zipfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import anyio
import pytest
from docx import Document
from helpers import make_standard_pdf
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

from essay_ui import UI_SOURCES_MIME, UI_SOURCES_URI
from essay_writer.engine.ui_delete_archived import trash_archived_essay
from essay_writer.mcp.server_vnext import (
    ALL_WRITER_TOOL_NAMES,
    REVIEWER_TOOL_NAMES,
    WRITER_APP_TOOL_NAMES,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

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
    "TYPESAFE_API_KEY",
    "GOOGLE_CLOUD_PROJECT",
    "ESSAY_WRITER_DECISION_MODEL",
    "ESSAY_WRITER_DECISION_RERANK",
    "ESSAY_WRITER_DECISION_AUDIT",
    "ESSAY_WRITER_DECISION_PROVIDER",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "XAI_API_KEY",
)

_AES128_LOCKED_USER_PASSWORD_PDF_B64 = (
    "JVBERi0xLjYKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4K"
    "ZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4K"
    "ZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAg"
    "MCA2MTIgNzkyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVu"
    "dHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUx"
    "IC9CYXNlRm9udCAvSGVsdmV0aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nID4+CmVuZG9i"
    "ago1IDAgb2JqCjw8IC9MZW5ndGggOTYgPj4Kc3RyZWFtCmZlZGNiYTk4NzY1NDMyMTC2nas9FwAa"
    "KpeJSjIvSiWGKDtreyDxH4AWuqj5aYcJjo31hziEv12OqqqqB9AKedh1qu6yZz5IqJOTwqKsqnEo"
    "XZ/8eWdloJvCaFXIwXtAsQplbmRzdHJlYW0KZW5kb2JqCjYgMCBvYmoKPDwgL0ZpbHRlciAvU3Rh"
    "bmRhcmQgL1YgNCAvUiA0IC9MZW5ndGggMTI4IC9QIC00IC9PIDw0Q0I1MzU1MjI2NzZCOTgzRkU2"
    "MjZBQTcwNDk5RDdBRjNFRTk4OEFCNjYxOTlEMEY1MkQ3NTJCQkZBMjQ0MjZFPiAvVSA8REE4NEFD"
    "NzZBMUY4RjBEM0JGOEFFRjEwRTBBNTdGQzQwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAw"
    "MD4gL0NGIDw8IC9TdGRDRiA8PCAvQXV0aEV2ZW50IC9Eb2NPcGVuIC9DRk0gL0FFU1YyIC9MZW5n"
    "dGggMTYgPj4gPj4gL1N0bUYgL1N0ZENGIC9TdHJGIC9TdGRDRiA+PgplbmRvYmoKeHJlZgowIDcK"
    "MDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNjQgMDAwMDAg"
    "biAKMDAwMDAwMDEyMSAwMDAwMCBuIAowMDAwMDAwMjQ3IDAwMDAwIG4gCjAwMDAwMDAzNDQgMDAw"
    "MDAgbiAKMDAwMDAwMDQ5MCAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDcgL1Jvb3QgMSAwIFIg"
    "L0VuY3J5cHQgNiAwIFIgL0lEIFs8MzAzMTMyMzMzNDM1MzYzNzM4Mzk2MTYyNjM2NDY1NjY+IDwz"
    "MDMxMzIzMzM0MzUzNjM3MzgzOTYxNjI2MzY0NjU2Nj5dID4+CnN0YXJ0eHJlZgo3ODkKJSVFT0YK"
)


def _isolated_stdio_env(
    tmp_path: Path,
    *,
    resolvers: str = "off",
) -> tuple[dict[str, str], Path, Path]:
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
    env["ESSAY_WRITER_RESOLVERS"] = resolvers
    env["PYTHONUTF8"] = "1"
    return env, fake_home, ws_root


def _writer_params(env: dict[str, str], extra_args: tuple[str, ...] = ()) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer", *extra_args],
        env=env,
    )


def _reviewer_params(
    env: dict[str, str], extra_args: tuple[str, ...] = ()
) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "essay_writer", *extra_args, "--reviewer"],
        env=env,
    )


def _assert_zero_sqlite_sidecars(ws_root: Path) -> None:
    lingering = [
        p
        for p in ws_root.rglob(f"{SEQUENCE_DB_NAME}-*")
        if p.name.endswith(("-journal", "-wal", "-shm"))
    ]
    assert lingering == [], f"Unexpected SQLite sidecars lingered on disk: {lingering}"


@asynccontextmanager
async def _open_stdio_session(
    params: StdioServerParameters,
    *,
    stderr_dir: Path,
    label: str,
    timeout: float = 45.0,
    elicitation_callback: Callable[..., Any] | None = None,
) -> AsyncIterator[tuple[ClientSession, types.InitializeResult]]:
    stderr_dir.mkdir(parents=True, exist_ok=True)
    err_path = stderr_dir / f"{label}.stderr.log"
    with err_path.open("w+", encoding="utf-8", errors="replace") as err_fh:
        with anyio.fail_after(timeout):
            async with stdio_client(params, errlog=err_fh) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    elicitation_callback=elicitation_callback,
                ) as session:
                    init_res = await session.initialize()
                    yield session, init_res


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


async def _call_err(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    res = await session.call_tool(tool_name, arguments)
    assert res.is_error is True, f"Expected error for {tool_name}({arguments}): {res}"
    assert res.structured_content is not None
    structured = dict(res.structured_content)
    assert structured.get("ok") is False, structured
    return structured


def _plant_stdio_pdfs(ws_root: Path, module: str = "URB7010", number: int = 1) -> None:
    sources_dir = ws_root / "Essay-writer" / module / "versions" / str(number) / "sources"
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


async def _seed_plan_over_stdio(
    writer: ClientSession,
    ws_root: Path,
    *,
    module: str,
    number: int = 1,
    headings: list[str] | None = None,
    nodes: list[dict[str, Any]] | None = None,
    records: list[dict[str, Any]] | None = None,
) -> str:
    essay_id = f"{module}-{number}"
    created = await _call_ok(
        writer,
        "essay_project",
        {"action": "create", "module": module, "direct": True, "number": number},
    )
    assert created["essay_id"] == essay_id
    _plant_stdio_pdfs(ws_root, module=module, number=number)
    chosen_records = _evidence_records() if records is None else records
    chosen_headings = (
        ["Introduction", "Equity Analysis", "Policy Synthesis"] if headings is None else headings
    )
    chosen_nodes = _claim_nodes() if nodes is None else nodes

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
            "gather_floor": len(chosen_records),
            "required_headings": chosen_headings,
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

    ev_res = await _call_ok(
        writer,
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": chosen_records,
        },
    )
    assert ev_res["data"]["source_count"] == len(chosen_records)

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
            "nodes": chosen_nodes,
        },
    )
    assert cg_res["phase"] == "EVIDENCE_GRAPH"
    assert cg_res["data"]["plan_approved"] is False
    return essay_id


def _assemble_pdf(objects: dict[int, bytes], *, root_id: int = 1) -> bytes:
    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def _build_tounicode_cjk_pdf(lines: list[str]) -> bytes:
    unique_chars: list[str] = []
    char_to_code: dict[str, int] = {}
    for line in lines:
        for ch in line:
            if ch not in char_to_code:
                code = len(unique_chars) + 1
                assert code <= 0xFE
                char_to_code[ch] = code
                unique_chars.append(ch)
    bf_entries = "\n".join(f"<{code:02X}> <{ord(ch):04X}>" for ch, code in char_to_code.items())
    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<01> <FF>\n"
        "endcodespacerange\n"
        f"{len(char_to_code)} beginbfchar\n"
        f"{bf_entries}\n"
        "endbfchar\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")
    stream_ops = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, line in enumerate(lines):
        if idx > 0:
            stream_ops.append("0 -18 Td")
        hex_codes = "".join(f"{char_to_code[ch]:02X}" for ch in line)
        stream_ops.append(f"<{hex_codes}> Tj")
    stream_ops.append("ET")
    content_stream = "\n".join(stream_ops).encode("ascii")
    widths = " ".join("500" for _ in range(len(unique_chars)))
    return _assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>"
            ),
            4: (
                f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                f"/FirstChar 1 /LastChar {len(unique_chars)} /Widths [{widths}] "
                f"/ToUnicode 5 0 R >>"
            ).encode("ascii"),
            5: f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"\nendstream",
            6: (
                f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
                + content_stream
                + b"\nendstream"
            ),
        }
    )


def _build_scanned_image_only_pdf() -> bytes:
    scanned_stream = b"q 612 0 0 792 0 0 cm /Im0 Do Q"
    return _assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            4: (
                f"<< /Length {len(scanned_stream)} >>\nstream\n".encode("ascii")
                + scanned_stream
                + b"\nendstream"
            ),
        }
    )


def test_e2e_bucket_lifecycle(tmp_path: Path) -> None:
    """Full 5-phase writer + reviewer stdio workflow, shutdown/resume, camp_cite, and clean reopen."""
    env, fake_home, ws_root = _isolated_stdio_env(tmp_path)
    stderr_dir = tmp_path / "stderr"
    essay_id = "URB7010-1"
    w_params = _writer_params(env)
    r_params = _reviewer_params(env)

    async def _run() -> dict[str, Any]:
        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="lifecycle-w1", timeout=60.0
        ) as (writer, w_init):
            assert w_init.instructions is not None
            assert len(w_init.instructions.encode("utf-8")) < 6144
            w_tools = await writer.list_tools()
            assert len(w_tools.tools) == len(ALL_WRITER_TOOL_NAMES)
            assert tuple(t.name for t in w_tools.tools) == ALL_WRITER_TOOL_NAMES

            with pytest.raises(MCPError) as review_exc:
                await writer.call_tool("essay_review", {"action": "inspect", "essay_id": essay_id})
            assert review_exc.value.code == types.INVALID_PARAMS
            assert "reviewer connection" in review_exc.value.message.lower()

            with pytest.raises(MCPError) as unknown_w_exc:
                await writer.call_tool("nonexistent_secret_tool", {"action": "list"})
            assert unknown_w_exc.value.code == types.INVALID_PARAMS
            assert "nonexistent_secret_tool" not in unknown_w_exc.value.message
            assert "not available on the writer connection" in unknown_w_exc.value.message.lower()

            await _seed_plan_over_stdio(writer, ws_root, module="URB7010", number=1)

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

            slice1 = await _call_ok(
                writer, "essay_draft", {"action": "next_section", "essay_id": essay_id}
            )
            sec_slice = slice1["data"]["section_slice"]
            assert sec_slice["section_id"] == "sec-1"
            assert [e["source_id"] for e in sec_slice["evidence"]] == ["S1"]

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
            staged_tx_id = str(staged["data"]["tx_id"])

            cc_styles = await _call_ok(writer, "camp_cite", {"action": "styles"})
            style_ids = {s["style_id"] for s in cc_styles["data"]["styles"]}
            assert {"harvard_ctr", "harvard_au", "apa7"} <= style_ids

            cc_gen = await _call_ok(
                writer,
                "camp_cite",
                {
                    "action": "generate",
                    "style_id": "harvard_ctr",
                    "sources": [
                        {
                            "title": "Urban Congestion Pricing in Practice",
                            "authors": ["Smith, J."],
                            "year": "2023",
                            "journal": "Transport Policy",
                            "volume": "128",
                            "issue": "2",
                            "pages": "12-13",
                        }
                    ],
                },
            )
            assert len(cc_gen["data"]["entries"]) == 1
            assert "Smith" in cc_gen["data"]["entries"][0]["text"]

            cc_check = await _call_ok(
                writer,
                "camp_cite",
                {
                    "action": "check",
                    "style_id": "apa7",
                    "body": "Peak traffic dropped sharply after pricing launched (Smith, 2023).",
                    "references": (
                        "Smith, J. (2023). Urban congestion pricing in practice. "
                        "Transport Policy, 128(2), 12-13."
                    ),
                },
            )
            assert cc_check["data"]["verdict"] in {"ready", "needs_input"}

            cc_conv = await _call_ok(
                writer,
                "camp_cite",
                {
                    "action": "convert",
                    "source_style": "apa7",
                    "target_style": "harvard_ctr",
                    "body": "Peak traffic dropped sharply after pricing launched (Smith, 2023).",
                    "references": (
                        "Smith, J. (2023). Urban congestion pricing in practice. "
                        "Transport Policy, 128(2), 12-13."
                    ),
                },
            )
            assert cc_conv["data"]["prose_words_changed"] == 0
            assert cc_conv["data"]["target_style_id"] == "harvard_ctr"

        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="lifecycle-w2", timeout=60.0
        ) as (writer2, _w2_init):
            resumed = await _call_ok(
                writer2, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert resumed["drafted_section_ids"] == ["sec-1", "sec-2"]
            assert resumed["remaining_section_ids"] == ["sec-3"]
            assert staged_tx_id in [item["tx_id"] for item in resumed["pending_actions"]]

            confirmed = await _call_ok(
                writer2,
                "essay_draft",
                {"action": "confirm_action", "essay_id": essay_id, "tx_id": staged_tx_id},
            )
            assert confirmed["data"]["resolution"]["status"] == "confirmed"

            gates_res = await _call_ok(
                writer2, "essay_draft", {"action": "gates", "essay_id": essay_id}
            )
            assert gates_res["data"]["gate_report"]["passed"] is True, gates_res

            async with _open_stdio_session(
                r_params, stderr_dir=stderr_dir, label="lifecycle-rev", timeout=45.0
            ) as (reviewer, _r_init):
                r_tools = await reviewer.list_tools()
                assert tuple(t.name for t in r_tools.tools) == REVIEWER_TOOL_NAMES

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
                    reviewer, "essay_review", {"action": "inspect", "essay_id": essay_id}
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
                                "top_band_description": "Clear synthesis backed by verified sources.",
                            }
                        ],
                    },
                )
                assert verdict_res["data"]["verdict"]["passed"] is True
                assert verdict_res["data"]["blocked_by_required_checks"] is False

            approved = await _call_ok(
                writer2, "essay_compile", {"action": "approve_draft", "essay_id": essay_id}
            )
            assert approved["phase"] == "COMPILE"
            assert approved["data"]["student_approved"] is True

            support_zip = ws_root / "support.zip"
            compiled = await _call_ok(
                writer2, "essay_compile", {"action": "compile", "essay_id": essay_id}
            )
            deliverables = dict(compiled["data"]["deliverables"])
            deliverables["evidence_map_path"] = compiled["data"]["evidence_map_path"]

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

        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="lifecycle-reopen", timeout=30.0
        ) as (writer3, _w3_init):
            reopened = await _call_ok(
                writer3, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert reopened["essay_id"] == essay_id
            assert reopened["compiled_deliverables"]
        return deliverables

    try:
        deliverables = anyio.run(_run)
    finally:
        _assert_zero_sqlite_sidecars(ws_root)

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

    prov_path = Path(deliverables["provenance_path"])
    assert prov_path.is_file()
    provenance = json.loads(prov_path.read_text(encoding="utf-8"))
    assert provenance["sequence_id"] == essay_id
    assert provenance["provenance_events"][-1]["event_type"] == "compiled"

    ev_map_path = Path(deliverables["evidence_map_path"])
    assert ev_map_path.is_file()
    ev_map_html = ev_map_path.read_text(encoding="utf-8")
    assert "<html" in ev_map_html.lower()
    assert "S1" in ev_map_html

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


def test_e2e_bucket_elicitation(tmp_path: Path) -> None:
    """Real ClientSession elicitation_callback over live stdio: accept, decline/cancel, guard, and error fallback."""
    env, _fake_home, ws_root = _isolated_stdio_env(tmp_path)
    stderr_dir = tmp_path / "stderr"
    w_params = _writer_params(env)
    essay_id = "ELC7010-1"

    async def _run() -> None:
        elicit_events: list[str] = []
        mode: dict[str, str] = {"action": "decline"}

        async def _elicit_cb(_ctx: Any, params: Any) -> types.ElicitResult:
            elicit_events.append(f"{mode['action']}:{getattr(params, 'message', '')[:40]}")
            if mode["action"] == "decline":
                return types.ElicitResult(action="decline")
            if mode["action"] == "cancel":
                return types.ElicitResult(action="cancel")
            if mode["action"] == "accept":
                return types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "note": "Approved via native popup"},
                )
            raise RuntimeError("Simulated host popup failure")

        async with _open_stdio_session(
            w_params,
            stderr_dir=stderr_dir,
            label="elicitation-main",
            timeout=60.0,
            elicitation_callback=_elicit_cb,
        ) as (writer, _init):
            await _seed_plan_over_stdio(writer, ws_root, module="ELC7010", number=1)

            mode["action"] = "decline"
            declined = await _call_ok(
                writer, "essay_research", {"action": "approve_plan", "essay_id": essay_id}
            )
            assert declined["data"]["resolution"]["status"] == "discarded"
            resumed_after_decline = await _call_ok(
                writer, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert resumed_after_decline["plan_approved"] is False
            assert resumed_after_decline["pending_actions"] == []

            mode["action"] = "cancel"
            canceled = await _call_ok(
                writer, "essay_research", {"action": "approve_plan", "essay_id": essay_id}
            )
            assert canceled["data"]["resolution"]["status"] == "discarded"
            resumed_after_cancel = await _call_ok(
                writer, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert resumed_after_cancel["plan_approved"] is False

            mode["action"] = "accept"
            accepted = await _call_ok(
                writer, "essay_research", {"action": "approve_plan", "essay_id": essay_id}
            )
            assert accepted["phase"] == "MICRO_SHEET_AND_DRAFTING"
            assert accepted["data"]["resolution"]["status"] == "confirmed"
            resumed_after_accept = await _call_ok(
                writer, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert resumed_after_accept["plan_approved"] is True

            sheet_accepted = await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "writing_sheet_import",
                    "essay_id": essay_id,
                    "seed_notes": [
                        {
                            "section_id": "sec-1",
                            "raw_text": "Inner tolls cut rush-hour cars fast [@S1, p. 12].",
                        }
                    ],
                },
            )
            assert sheet_accepted["data"]["resolution"]["status"] == "confirmed"
            assert sheet_accepted["data"]["imported_count"] == 1

            refused_direct = await _call_err(
                writer,
                "essay_draft",
                {
                    "action": "confirm_action",
                    "essay_id": essay_id,
                    "tx_id": "tx-0123456789abcdef",
                },
            )
            assert refused_direct["error_code"] == "elicitation-required"

            mode["action"] = "raise"
            fallback_staged = await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": essay_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "title": "Urban Road Pricing",
                    "body_markdown": (
                        "Inner city road charges lower peak traffic quickly [@S1, p. 12]."
                    ),
                    "stage_preview": True,
                },
            )
            assert fallback_staged["data"]["staged"] is True
            assert fallback_staged["data"]["confirmation"]["mode"] == "chat_fallback"
            fb_tx = str(fallback_staged["data"]["tx_id"])

            fallback_confirmed = await _call_ok(
                writer,
                "essay_draft",
                {"action": "confirm_action", "essay_id": essay_id, "tx_id": fb_tx},
            )
            assert fallback_confirmed["data"]["resolution"]["status"] == "confirmed"

            resumed_final = await _call_ok(
                writer, "essay_project", {"action": "resume", "essay_id": essay_id}
            )
            assert resumed_final["drafted_section_ids"] == ["sec-1"]
            assert len(elicit_events) == 5

    try:
        anyio.run(_run)
    finally:
        _assert_zero_sqlite_sidecars(ws_root)


def test_e2e_bucket_ui_app(tmp_path: Path) -> None:
    """All 6 essay_ui_* tools + MCP App HTML resource read + reviewer seat refusal over live stdio."""
    env, _fake_home, ws_root = _isolated_stdio_env(tmp_path)
    stderr_dir = tmp_path / "stderr"
    w_params = _writer_params(env)
    r_params = _reviewer_params(env)
    active_id = "UI7010-1"
    archived_id = "UI7011-1"

    async def _run() -> dict[str, Any]:
        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="ui-w1", timeout=60.0
        ) as (writer, _w_init):
            resources = await writer.list_resources()
            assert [str(r.uri) for r in resources.resources] == [UI_SOURCES_URI]
            res_read = await writer.read_resource(UI_SOURCES_URI)
            assert len(res_read.contents) == 1
            first_content = res_read.contents[0]
            assert isinstance(first_content, types.TextResourceContents)
            assert first_content.mime_type == UI_SOURCES_MIME
            assert "<html" in first_content.text.lower()

            two_records = _evidence_records()[:2]
            two_nodes = _claim_nodes()[:2]
            await _seed_plan_over_stdio(
                writer,
                ws_root,
                module="UI7010",
                number=1,
                headings=["Introduction", "Equity Analysis"],
                nodes=two_nodes,
                records=two_records,
            )
            await _call_ok(
                writer, "essay_research", {"action": "approve_plan", "essay_id": active_id}
            )

            await _seed_plan_over_stdio(
                writer,
                ws_root,
                module="UI7011",
                number=1,
                headings=["Introduction", "Equity Analysis"],
                nodes=two_nodes,
                records=two_records,
            )
            await _call_ok(
                writer, "essay_research", {"action": "approve_plan", "essay_id": archived_id}
            )

            sources_state = await _call_ok(
                writer, "essay_ui_sources_state", {"essay_id": active_id}
            )
            assert sources_state["data"]["active_essay_id"] == active_id
            assert sources_state["data"]["counts"]["total"] == 2

            ws_loaded = await _call_ok(
                writer, "essay_ui_writing_sheet", {"action": "load", "essay_id": active_id}
            )
            assert ws_loaded["data"]["writing_sheet_status"] == "pending"
            assert len(ws_loaded["data"]["points"]) == 2

            ws_auto = await _call_ok(
                writer,
                "essay_ui_writing_sheet",
                {
                    "action": "autosave",
                    "essay_id": active_id,
                    "notes": [{"section_id": "sec-1", "text": "Autosaved draft note on tolls."}],
                },
            )
            assert ws_auto["data"]["saved_note_count"] == 1
            assert ws_auto["data"]["writing_sheet_status"] == "imported"

            ws_saved = await _call_ok(
                writer,
                "essay_ui_writing_sheet",
                {
                    "action": "save",
                    "essay_id": active_id,
                    "notes": [
                        {"section_id": "sec-1", "text": "Final note on peak charges [@S1, p. 12]."},
                        {"section_id": "sec-2", "text": "Final note on outer rebates [@S2, p. 5]."},
                    ],
                },
            )
            assert ws_saved["data"]["writing_sheet_status"] == "imported"
            assert ws_saved["data"]["saved_note_count"] == 2

            ws_skipped = await _call_ok(
                writer,
                "essay_ui_writing_sheet",
                {"action": "skip", "essay_id": archived_id, "reason": "Direct draft test"},
            )
            assert ws_skipped["data"]["writing_sheet_status"] == "skipped"

            await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": active_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "title": "UI Companion Draft Test",
                    "body_markdown": (
                        "Inner city road charges lower peak traffic quickly [@S1, p. 12]. "
                        "Central corridors flow smoothly during busy periods [@S1, p. 13]."
                    ),
                },
            )
            await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": active_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters face higher bills without rail links [@S2, p. 5]. "
                        "Targeted rural bus rebates cushion regressive costs [@S2, p. 6]."
                    ),
                },
            )

            async with _open_stdio_session(
                r_params, stderr_dir=stderr_dir, label="ui-rev", timeout=45.0
            ) as (reviewer, _r_init):
                for app_tool in WRITER_APP_TOOL_NAMES:
                    with pytest.raises(MCPError) as app_exc:
                        await reviewer.call_tool(app_tool, {})
                    assert app_exc.value.code == types.INVALID_PARAMS

                insp = await _call_ok(
                    reviewer, "essay_review", {"action": "inspect", "essay_id": active_id}
                )
                first_sent_id = insp["data"]["review_context"]["manuscript"]["sections"][0][
                    "paragraphs"
                ][0][0]["sentence_id"]
                await _call_ok(
                    reviewer,
                    "essay_review",
                    {
                        "action": "record_verdict",
                        "essay_id": active_id,
                        "ir_sha256": insp["data"]["ir_sha256"],
                        "passed": True,
                        "claim_support_notes": [
                            {
                                "section_id": "sec-1",
                                "sentence_id": first_sent_id,
                                "source_id": "S1",
                                "essay_claim": "Inner city road charges lower peak traffic quickly.",
                                "source_says": "Peak traffic fell by 18 percent across the inner ring.",
                                "suggested_fix": "Mention the 18 percent drop explicitly.",
                                "severity": "advisory",
                            }
                        ],
                    },
                )

            draft_initial = await _call_ok(writer, "essay_ui_draft_state", {"essay_id": active_id})
            d_init = draft_initial["data"]
            assert d_init["selected_section_id"] == "sec-1"
            assert len(d_init["sections"]) == 2
            assert all(p["section_id"] == "sec-1" for p in d_init["paragraphs"])
            target_sentence = d_init["paragraphs"][0]["sentences"][0]
            draft_ver = str(d_init["draft_version"])

            draft_sec2 = await _call_ok(
                writer,
                "essay_ui_draft_state",
                {"essay_id": active_id, "section_id": "sec-2"},
            )
            assert draft_sec2["data"]["selected_section_id"] == "sec-2"
            assert all(p["section_id"] == "sec-2" for p in draft_sec2["data"]["paragraphs"])

            draft_flagged = await _call_ok(
                writer,
                "essay_ui_draft_state",
                {"essay_id": active_id, "flagged_only": True},
            )
            assert draft_flagged["data"]["filter_mode"] == "flagged"
            flagged_sids = [
                s["sentence_id"]
                for p in draft_flagged["data"]["paragraphs"]
                for s in p["sentences"]
            ]
            assert target_sentence["sentence_id"] in flagged_sids

            draft_search = await _call_ok(
                writer,
                "essay_ui_draft_state",
                {"essay_id": active_id, "query": "rebates"},
            )
            assert draft_search["data"]["filter_mode"] == "search"
            assert any(p["section_id"] == "sec-2" for p in draft_search["data"]["paragraphs"])

            edited = await _call_ok(
                writer,
                "essay_ui_draft_edit_sentence",
                {
                    "essay_id": active_id,
                    "section_id": "sec-1",
                    "sentence_id": target_sentence["sentence_id"],
                    "expected_ir_sha256": draft_ver,
                    "text": "Inner city charges cut peak traffic by 18 percent rapidly.",
                },
            )
            ver_after_edit = str(edited["data"]["draft_version"])
            assert ver_after_edit != draft_ver

            saved_sec2 = await _call_ok(
                writer,
                "essay_ui_draft_save_section",
                {
                    "essay_id": active_id,
                    "section_id": "sec-2",
                    "expected_ir_sha256": ver_after_edit,
                    "markdown": (
                        "Outer commuters without rail links face steeper fares [@S2, p. 5]. "
                        "Targeted rural bus rebates offset regressive costs directly [@S2, p. 6]."
                    ),
                },
            )
            assert saved_sec2["data"]["draft_version"] != ver_after_edit

            refused_active_trash = await _call_err(
                writer,
                "essay_ui_delete_archived",
                {"essay_id": active_id, "expected_state_sha256": "a" * 64},
            )
            assert refused_active_trash["error_code"] == "not-archived"

            await _call_ok(writer, "essay_project", {"action": "archive", "module": "UI7011"})
            arch_sources = await _call_ok(
                writer, "essay_ui_sources_state", {"essay_id": archived_id}
            )
            assert arch_sources["data"]["read_only"] is True
            trash_sha = str(arch_sources["data"]["trash_state_sha256"])

            stale_trash = await _call_err(
                writer,
                "essay_ui_delete_archived",
                {"essay_id": archived_id, "expected_state_sha256": "0" * 64},
            )
            assert stale_trash["error_code"] in {
                "stale-trash-state",
                "desktop-confirmation-unavailable",
            }

        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="ui-w2-reload", timeout=30.0
        ) as (writer2, _w2_init):
            reloaded_s1 = await _call_ok(
                writer2, "essay_ui_draft_state", {"essay_id": active_id, "section_id": "sec-1"}
            )
            s1_text = reloaded_s1["data"]["paragraphs"][0]["sentences"][0]["prose_text"]
            assert "18 percent rapidly" in s1_text
            reloaded_s2 = await _call_ok(
                writer2, "essay_ui_draft_state", {"essay_id": active_id, "section_id": "sec-2"}
            )
            s2_text = " ".join(
                s["prose_text"] for p in reloaded_s2["data"]["paragraphs"] for s in p["sentences"]
            )
            assert "steeper fares" in s2_text
            return {"trash_sha": trash_sha}

    try:
        out = anyio.run(_run)
        if out["trash_sha"]:
            import shutil

            prev_root = os.environ.get("ESSAY_WRITER_ROOT")
            os.environ["ESSAY_WRITER_ROOT"] = str(ws_root)
            try:

                def _confirm_ok(*_a: Any, **_kw: Any) -> Any:
                    return subprocess.CompletedProcess([], 0, stdout="Move to Trash\n", stderr="")

                def _trash_ok(argv: list[str], **_kw: Any) -> Any:
                    shutil.rmtree(Path(argv[-1]))
                    return subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")

                outcome = trash_archived_essay(
                    essay_id=archived_id,
                    expected_state_sha256=out["trash_sha"],
                    confirm_runner=_confirm_ok,
                    trash_runner=_trash_ok,
                    platform="darwin",
                )
                assert outcome["trashed"] is True
                assert not (ws_root / "Essay-writer" / "UI7011").exists()
            finally:
                if prev_root is None:
                    os.environ.pop("ESSAY_WRITER_ROOT", None)
                else:
                    os.environ["ESSAY_WRITER_ROOT"] = prev_root
    finally:
        _assert_zero_sqlite_sidecars(ws_root)


def _seed_legacy_schema_with_hot_journal(ws_root: Path, module: str = "LEG7050") -> Path:
    essay_id = f"{module}-1"
    seq_dir = ws_root / "Essay-writer" / module / "versions" / "1"
    seq_dir.mkdir(parents=True, exist_ok=True)
    _plant_stdio_pdfs(ws_root, module=module, number=1)
    db_path = seq_dir / SEQUENCE_DB_NAME
    store = SequenceStore(essay_id, db_path=db_path)
    store.initialize()

    legacy_contract = {
        "brief_sha256": "a" * 64,
        "rubric_sha256": None,
        "genre": "essay",
        "question": "Legacy schema recovery question on congestion pricing?",
        "word_band": {"min_words": 40, "max_words": 2000, "target_words": 1000},
        "cover_spec": {"required_fields": [], "optional_fields": []},
        "required_headings": ["Introduction"],
        "rubric_criteria": [],
        "gather_floor": 1,
    }
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("UPDATE meta SET value = '0' WHERE key = 'schema_version'")
        conn.execute(
            "INSERT INTO contracts (id, contract_sha256, payload_json, updated_at) "
            "VALUES (1, ?, ?, ?)",
            ("c" * 64, json.dumps(legacy_contract), "2025-01-01T00:00:00+00:00"),
        )
        conn.execute("DELETE FROM stylometric_profiles")
    finally:
        conn.close()

    crash_conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        crash_conn.execute("PRAGMA journal_mode = DELETE")
        crash_conn.execute("BEGIN IMMEDIATE")
        crash_conn.execute("UPDATE meta SET value = 'uncommitted-crash' WHERE key = 'updated_at'")
        journal_path = db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
        saved_db = db_path.read_bytes()
        saved_journal = journal_path.read_bytes() if journal_path.is_file() else b""
        crash_conn.execute("ROLLBACK")
    finally:
        crash_conn.close()

    db_path.write_bytes(saved_db)
    journal_path = db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    journal_path.write_bytes(saved_journal)
    assert journal_path.is_file()
    return db_path


def test_e2e_bucket_archive_recovery(tmp_path: Path) -> None:
    """Clone/archive/export/import/delete, review FAIL->revise->PASS, backups, legacy DB recovery, and SSRF refusal."""
    env, _fake_home, ws_root = _isolated_stdio_env(tmp_path)
    env_live, _fh2, _ws2 = _isolated_stdio_env(tmp_path, resolvers="live")
    stderr_dir = tmp_path / "stderr"
    w_params = _writer_params(env)
    w_live_params = _writer_params(env_live)
    r_params = _reviewer_params(env)
    v1_id = "ARC7010-1"
    v2_id = "ARC7010-2"

    ssrf_hits: list[str] = []

    class _SpyHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            ssrf_hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"%PDF-1.4\n%%EOF\n")

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

    spy_server = ThreadingHTTPServer(("127.0.0.1", 0), _SpyHandler)
    spy_port = spy_server.server_address[1]
    spy_thread = threading.Thread(target=spy_server.serve_forever, daemon=True)
    spy_thread.start()

    async def _run() -> None:
        two_records = _evidence_records()[:2]
        two_nodes = _claim_nodes()[:2]

        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="ar-w1", timeout=60.0
        ) as (writer, _w_init):
            await _seed_plan_over_stdio(
                writer,
                ws_root,
                module="ARC7010",
                number=1,
                headings=["Introduction", "Equity Analysis"],
                nodes=two_nodes,
                records=two_records,
            )
            await _call_ok(writer, "essay_research", {"action": "approve_plan", "essay_id": v1_id})
            await _call_ok(
                writer,
                "essay_draft",
                {"action": "writing_sheet_skip", "essay_id": v1_id, "reason": "Direct test"},
            )

            c1 = await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": v1_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "title": "Archive & Recovery Study",
                    "body_markdown": (
                        "Inner city road charges cut peak traffic quickly [@S1, p. 12]. "
                        "Bus corridors moved faster once peak queues eased [@S1, p. 13]."
                    ),
                },
            )
            await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": v1_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters face higher bills without rail access [@S2, p. 5]. "
                        "Targeted rural bus rebates offset regressive costs [@S2, p. 6]."
                    ),
                },
            )
            assert c1["data"]["revision"] == 1

            created_bak = await _call_ok(
                writer,
                "essay_system",
                {"action": "backups", "mode": "create", "essay_id": v1_id, "reason": "pre-revise"},
            )
            snapshot_id = str(created_bak["data"]["snapshot_id"])
            listed_bak = await _call_ok(
                writer,
                "essay_system",
                {"action": "backups", "mode": "list", "essay_id": v1_id},
            )
            assert any(
                (s == snapshot_id if isinstance(s, str) else s.get("snapshot_id") == snapshot_id)
                for s in listed_bak["data"]["snapshots"]
            )

            async with _open_stdio_session(
                r_params, stderr_dir=stderr_dir, label="ar-rev", timeout=45.0
            ) as (reviewer, _r_init):
                insp1 = await _call_ok(
                    reviewer, "essay_review", {"action": "inspect", "essay_id": v1_id}
                )
                ir_sha_v1 = str(insp1["data"]["ir_sha256"])

                fail_verdict = await _call_ok(
                    reviewer,
                    "essay_review",
                    {
                        "action": "record_verdict",
                        "essay_id": v1_id,
                        "ir_sha256": ir_sha_v1,
                        "passed": False,
                        "examiner_summary": "Clarify the 18 percent drop in section 1.",
                    },
                )
                assert fail_verdict["data"]["verdict"]["passed"] is False

                blocked_approve = await _call_err(
                    writer, "essay_compile", {"action": "approve_draft", "essay_id": v1_id}
                )
                assert blocked_approve["error_code"]

                rev_commit = await _call_ok(
                    writer,
                    "essay_draft",
                    {
                        "action": "commit_section",
                        "essay_id": v1_id,
                        "section_id": "sec-1",
                        "heading": "Introduction",
                        "title": "Archive & Recovery Study",
                        "body_markdown": (
                            "Inner city road charges cut peak traffic by 18 percent [@S1, p. 12]. "
                            "Bus corridors ran faster once rush-hour queues eased [@S1, p. 13]."
                        ),
                    },
                )
                ir_sha_v2 = str(rev_commit["data"]["ir_sha256"])
                assert ir_sha_v2 != ir_sha_v1

                stale_verdict = await _call_err(
                    reviewer,
                    "essay_review",
                    {
                        "action": "record_verdict",
                        "essay_id": v1_id,
                        "ir_sha256": ir_sha_v1,
                        "passed": True,
                    },
                )
                assert stale_verdict["error_code"] == "review-stale-draft"

                insp2 = await _call_ok(
                    reviewer, "essay_review", {"action": "inspect", "essay_id": v1_id}
                )
                assert insp2["data"]["ir_sha256"] == ir_sha_v2
                pass_verdict = await _call_ok(
                    reviewer,
                    "essay_review",
                    {
                        "action": "record_verdict",
                        "essay_id": v1_id,
                        "ir_sha256": ir_sha_v2,
                        "passed": True,
                    },
                )
                assert pass_verdict["data"]["verdict"]["passed"] is True

            stale_tx = await _call_err(
                writer,
                "essay_draft",
                {"action": "confirm_action", "essay_id": v1_id, "tx_id": "tx-stale"},
            )
            assert stale_tx["error_code"]

            prev = await _call_ok(writer, "essay_compile", {"action": "preview", "essay_id": v1_id})
            assert prev["data"]["review_passed"] is True
            assert prev["data"]["student_approved"] is False

            restore_stage = await _call_ok(
                writer,
                "essay_system",
                {
                    "action": "backups",
                    "mode": "restore",
                    "essay_id": v1_id,
                    "snapshot": snapshot_id,
                },
            )
            assert restore_stage["data"]["staged"] is True
            await _call_ok(
                writer,
                "essay_draft",
                {
                    "action": "confirm_action",
                    "essay_id": v1_id,
                    "tx_id": restore_stage["data"]["tx_id"],
                },
            )
            restored_draft = await _call_ok(
                writer, "essay_ui_draft_state", {"essay_id": v1_id, "section_id": "sec-1"}
            )
            assert (
                "by 18 percent"
                not in (restored_draft["data"]["paragraphs"][0]["sentences"][0]["prose_text"])
            )
            restored_resume = await _call_ok(
                writer, "essay_project", {"action": "resume", "essay_id": v1_id}
            )
            assert restored_resume["plan_approved"] is False

            await _call_ok(writer, "essay_research", {"action": "approve_plan", "essay_id": v1_id})
            await _call_ok(
                writer,
                "essay_draft",
                {"action": "writing_sheet_skip", "essay_id": v1_id, "reason": "Post-restore"},
            )

            async with _open_stdio_session(
                r_params, stderr_dir=stderr_dir, label="ar-rev2", timeout=30.0
            ) as (reviewer2, _r2_init):
                insp3 = await _call_ok(
                    reviewer2, "essay_review", {"action": "inspect", "essay_id": v1_id}
                )
                await _call_ok(
                    reviewer2,
                    "essay_review",
                    {
                        "action": "record_verdict",
                        "essay_id": v1_id,
                        "ir_sha256": insp3["data"]["ir_sha256"],
                        "passed": True,
                    },
                )

            await _call_ok(writer, "essay_compile", {"action": "approve_draft", "essay_id": v1_id})
            compiled_v1 = await _call_ok(
                writer, "essay_compile", {"action": "compile", "essay_id": v1_id}
            )
            assert compiled_v1["data"]["version_archived"] is True

            v1_db_path = ws_root / "Essay-writer" / "ARC7010" / "versions" / "1" / SEQUENCE_DB_NAME
            v1_bytes_before = v1_db_path.read_bytes()

            cloned = await _call_ok(
                writer,
                "essay_project",
                {"action": "clone", "module": "ARC7010", "parent": v1_id},
            )
            assert cloned["essay_id"] == v2_id
            assert v1_db_path.read_bytes() == v1_bytes_before

            await _call_ok(writer, "essay_project", {"action": "archive", "module": "ARC7010"})

        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="ar-w2-archived", timeout=60.0
        ) as (writer2, _w2_init):
            v1_db_path = ws_root / "Essay-writer" / "ARC7010" / "versions" / "1" / SEQUENCE_DB_NAME
            v1_bytes_before = v1_db_path.read_bytes()

            blocked_write = await _call_err(
                writer2,
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": v2_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "body_markdown": "Blocked edit while archived [@S1, p. 12].",
                },
            )
            assert blocked_write["error_code"]

            v2_draft = await _call_ok(
                writer2, "essay_ui_draft_state", {"essay_id": v2_id, "section_id": "sec-1"}
            )
            assert v2_draft["data"]["read_only"] is True
            blocked_ui_edit = await _call_err(
                writer2,
                "essay_ui_draft_edit_sentence",
                {
                    "essay_id": v2_id,
                    "section_id": "sec-1",
                    "sentence_id": v2_draft["data"]["paragraphs"][0]["sentences"][0]["sentence_id"],
                    "expected_ir_sha256": v2_draft["data"]["draft_version"],
                    "text": "Blocked UI edit while archived.",
                },
            )
            assert blocked_ui_edit["error_code"]
            assert v1_db_path.read_bytes() == v1_bytes_before

            await _call_ok(writer2, "essay_project", {"action": "unarchive", "module": "ARC7010"})

            exp_prev = await _call_ok(
                writer2,
                "essay_project",
                {"action": "export", "essay_id": v2_id, "step": "preview"},
            )
            assert exp_prev["ok"] is True
            exp_save = await _call_ok(
                writer2,
                "essay_project",
                {"action": "export", "essay_id": v2_id, "step": "save"},
            )
            assert exp_save["data"]["result"]["ok"] is True
            exported_rel = str(exp_save["data"]["result"]["path"])
            exported_zip = ws_root / exported_rel
            if not exported_zip.is_file():
                exported_zip = ws_root / "Essay-writer" / exported_rel
            assert exported_zip.is_file(), exp_save
            handoff_copy = ws_root / "arc7010-v2-handoff.zip"
            handoff_copy.write_bytes(exported_zip.read_bytes())
            handoff_zip = str(handoff_copy)

            del_stage = await _call_ok(
                writer2,
                "essay_project",
                {"action": "delete", "module": "ARC7010", "version": v2_id},
            )
            assert del_stage["data"]["staged"] is True
            await _call_ok(
                writer2,
                "essay_draft",
                {
                    "action": "confirm_action",
                    "essay_id": v2_id,
                    "tx_id": del_stage["data"]["tx_id"],
                },
            )
            assert not (ws_root / "Essay-writer" / "ARC7010" / "versions" / "2").exists()

            await _call_ok(
                writer2,
                "essay_project",
                {"action": "import", "archive_path": handoff_zip, "step": "preview"},
            )
            imp_save = await _call_ok(
                writer2,
                "essay_project",
                {"action": "import", "archive_path": handoff_zip, "step": "save"},
            )
            assert imp_save["data"]["result"]["ok"] is True
            assert (
                ws_root / "Essay-writer" / "ARC7010" / "versions" / "2" / SEQUENCE_DB_NAME
            ).is_file()

            _seed_legacy_schema_with_hot_journal(ws_root, module="LEG7050")
            leg_resumed = await _call_ok(
                writer2, "essay_project", {"action": "resume", "essay_id": "LEG7050-1"}
            )
            assert leg_resumed["essay_id"] == "LEG7050-1"
            leg_ui = await _call_ok(writer2, "essay_ui_sources_state", {"essay_id": "LEG7050-1"})
            assert "Legacy schema recovery" in leg_ui["data"]["essay_question"]
            await _call_ok(
                writer2,
                "essay_research",
                {
                    "action": "save_evidence",
                    "essay_id": "LEG7050-1",
                    "records": [_evidence_records()[0]],
                },
            )
            leg_db = ws_root / "Essay-writer" / "LEG7050" / "versions" / "1" / SEQUENCE_DB_NAME
            assert not leg_db.with_name(f"{SEQUENCE_DB_NAME}-journal").exists()

        async with _open_stdio_session(
            w_live_params, stderr_dir=stderr_dir, label="ar-ssrf-live", timeout=30.0
        ) as (writer_live, _wl_init):
            ssrf_res = await writer_live.call_tool(
                "essay_research",
                {
                    "action": "download_remaining",
                    "essay_id": v2_id,
                    "candidate_papers": [
                        {
                            "title": "Loopback Port Probe",
                            "pdf_url": f"http://127.0.0.1:{spy_port}/paper.pdf",
                        },
                        {
                            "title": "Loopback Default Port Probe",
                            "pdf_url": "http://127.0.0.1/paper.pdf",
                        },
                    ],
                },
            )
            assert ssrf_res.structured_content is not None
            payload_text = json.dumps(ssrf_res.structured_content)
            assert "Traceback" not in payload_text
            assert ssrf_hits == []
            uploads_folder = ws_root / "Essay-writer" / "ARC7010" / "uploads"
            downloaded_pdfs = list(uploads_folder.glob("*.pdf")) if uploads_folder.is_dir() else []
            assert downloaded_pdfs == []

    try:
        anyio.run(_run)
    finally:
        spy_server.shutdown()
        spy_server.server_close()
        _assert_zero_sqlite_sidecars(ws_root)


def test_e2e_bucket_student_files(tmp_path: Path) -> None:
    """Messy student files over live stdio: .docx brief, CJK PDF, scanned PDF, encrypted PDF, corrupt PDF + recovery."""
    env, _fake_home, ws_root = _isolated_stdio_env(tmp_path)
    stderr_dir = tmp_path / "stderr"
    w_params = _writer_params(env)
    essay_id = "STU7010-1"

    drop_dir = tmp_path / "student_drop"
    drop_dir.mkdir(parents=True, exist_ok=True)

    brief_docx = drop_dir / "assignment-brief.docx"
    brief_doc = Document()
    brief_doc.add_heading("Assignment Brief", level=1)
    brief_doc.add_paragraph("Question: Evaluate urban bus lane investment equity in 2000 words.")
    brief_doc.add_paragraph("Referencing style: APA 7th Edition is required for all citations.")
    brief_doc.save(str(brief_docx))

    cjk_pdf = drop_dir / "cjk-transport-2024.pdf"
    cjk_pdf.write_bytes(
        _build_tounicode_cjk_pdf(
            [
                "Smith 2024 城市交通擁堵定價研究",
                "峰值交通量下降了百分之十八。",
                "12",
            ]
        )
    )

    scanned_pdf = drop_dir / "scanned-only.pdf"
    scanned_pdf.write_bytes(_build_scanned_image_only_pdf())

    locked_pdf = drop_dir / "password-locked.pdf"
    locked_pdf.write_bytes(base64.b64decode(_AES128_LOCKED_USER_PASSWORD_PDF_B64))

    corrupt_pdf = drop_dir / "corrupt-upload.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.6\ntruncated-corrupt-bytes-not-readable")

    async def _run() -> None:
        async with _open_stdio_session(
            w_params, stderr_dir=stderr_dir, label="student-files", timeout=60.0
        ) as (writer, _w_init):
            created = await _call_ok(
                writer,
                "essay_project",
                {"action": "create", "module": "STU7010", "direct": True, "number": 1},
            )
            assert created["essay_id"] == essay_id

            uploaded_brief = await _call_ok(
                writer,
                "essay_intake",
                {
                    "action": "upload_file",
                    "essay_id": essay_id,
                    "source_path": str(brief_docx),
                },
            )
            assert uploaded_brief["data"]["uploaded"]["filename"] == "assignment-brief.docx"

            brief_read = await _call_ok(
                writer, "essay_intake", {"action": "read_brief", "essay_id": essay_id}
            )
            assert "assignment-brief.docx" in brief_read["data"]["folder_files"]
            style_det = brief_read["data"]["referencing_style_detection"]
            assert style_det["recommended_style"] == "apa7"

            added_cjk = await _call_ok(
                writer,
                "essay_research",
                {
                    "action": "add_pdf",
                    "essay_id": essay_id,
                    "source_path": str(cjk_pdf),
                    "author": "Smith, J.",
                    "year": "2024",
                    "title": "Urban Congestion CJK Study",
                },
            )
            assert added_cjk["data"]["source_id"] == "S1"
            assert "12" in added_cjk["data"]["printed_pages"]

            opened_cjk = await _call_ok(
                writer,
                "essay_research",
                {"action": "open_source", "essay_id": essay_id, "source_id": "S1"},
            )
            assert "城市交通擁堵定價研究" in opened_cjk["data"]["text"]

            scanned_err = await _call_err(
                writer,
                "essay_research",
                {"action": "add_pdf", "essay_id": essay_id, "source_path": str(scanned_pdf)},
            )
            assert scanned_err["error_code"] == "invalid-input"
            assert "readable text" in scanned_err["summary"].casefold()
            assert "Traceback" not in scanned_err["summary"]

            locked_err = await _call_err(
                writer,
                "essay_research",
                {"action": "add_pdf", "essay_id": essay_id, "source_path": str(locked_pdf)},
            )
            assert locked_err["error_code"] == "invalid-input"
            assert "readable text" in locked_err["summary"].casefold()
            assert "Locked content" not in json.dumps(locked_err)

            corrupt_err = await _call_err(
                writer,
                "essay_research",
                {"action": "add_pdf", "essay_id": essay_id, "source_path": str(corrupt_pdf)},
            )
            assert corrupt_err["error_code"] == "invalid-input"
            assert "readable text" in corrupt_err["summary"].casefold()

            corrupt_pdf.write_bytes(
                make_standard_pdf(
                    [
                        [
                            "7",
                            "Bus Lane Reliability After Replacement",
                            "Dedicated bus lanes reduced peak headway variance by 22 percent.",
                        ]
                    ]
                )
            )
            recovered = await _call_ok(
                writer,
                "essay_research",
                {
                    "action": "add_pdf",
                    "essay_id": essay_id,
                    "source_path": str(corrupt_pdf),
                    "author": "Lee, K.",
                    "year": "2025",
                    "title": "Bus Lane Reliability After Replacement",
                },
            )
            assert recovered["data"]["source_id"] == "S2"

            checked = await _call_ok(
                writer, "essay_research", {"action": "check_pdfs", "essay_id": essay_id}
            )
            assert checked["data"]["downloaded_count"] >= 2

    try:
        anyio.run(_run)
    finally:
        _assert_zero_sqlite_sidecars(ws_root)


def test_vnext_flag_remains_accepted_stdio_compatibility_alias(tmp_path: Path) -> None:
    """Explicit --vnext and --vnext --reviewer remain accepted aliases serving the 8-tool surface."""
    env, _fake_home, ws_root = _isolated_stdio_env(tmp_path)
    stderr_dir = tmp_path / "stderr"
    writer_alias = _writer_params(env, extra_args=("--vnext",))
    reviewer_alias = _reviewer_params(env, extra_args=("--vnext",))

    async def _check_aliases() -> None:
        async with _open_stdio_session(
            writer_alias, stderr_dir=stderr_dir, label="alias-writer", timeout=30.0
        ) as (writer, _w_init):
            w_tools = await writer.list_tools()
            assert tuple(t.name for t in w_tools.tools) == ALL_WRITER_TOOL_NAMES

        async with _open_stdio_session(
            reviewer_alias, stderr_dir=stderr_dir, label="alias-reviewer", timeout=30.0
        ) as (reviewer, _r_init):
            r_tools = await reviewer.list_tools()
            assert tuple(t.name for t in r_tools.tools) == REVIEWER_TOOL_NAMES

    try:
        anyio.run(_check_aliases)
    finally:
        _assert_zero_sqlite_sidecars(ws_root)
