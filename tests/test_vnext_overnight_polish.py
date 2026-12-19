"""Focused regression tests for PR 4 overnight UX, state, and doc polish fixes."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf
from mcp import types

from essay_writer.engine.fsm import Phase, compute_phase
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
    vnext_instructions,
)
from essay_writer.research import downloads as downloads_mod
from essay_writer.research import search as search_mod
from essay_writer.research.min_sources import rate_for_words
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import essay_dir, sequence_dir, work_dir

REPO_ROOT = Path(__file__).resolve().parents[1]


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    return root


def _writer_ok(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_writer_tool(tool, args)
    assert res.is_error is False, f"{tool}({args.get('action')}) failed: {res.structured_content}"
    assert res.structured_content is not None
    return dict(res.structured_content)


def _reviewer_ok(args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_reviewer_tool("essay_review", args)
    assert res.is_error is False, (
        f"essay_review({args.get('action')}) failed: {res.structured_content}"
    )
    assert res.structured_content is not None
    return dict(res.structured_content)


class _FakeElicitSession:
    def __init__(
        self,
        *,
        response: types.ElicitResult | dict[str, Any] | None = None,
    ) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def elicit_form(
        self,
        *,
        message: str,
        requested_schema: dict[str, Any],
        related_request_id: Any = None,
    ) -> types.ElicitResult | dict[str, Any]:
        self.calls.append(
            {
                "message": message,
                "requested_schema": requested_schema,
                "related_request_id": related_request_id,
            }
        )
        assert self.response is not None
        return self.response


def _write_pdf(folder: Path, rel: str, pages: list[list[str]]) -> Path:
    dest = folder / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(make_standard_pdf(pages))
    return dest


# ---------------------------------------------------------------------------
# Fix 1: essay_compile(action="compile") returns phase="COMPLETE" and version_archived=True
# ---------------------------------------------------------------------------


def test_compile_returns_complete_phase_and_version_archived_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)
    created = _writer_ok("essay_project", {"action": "create", "module": "URB9601"})
    seq_id = str(created["essay_id"])
    folder = work_dir(seq_id)

    _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "4",
                "Transit Priority Lanes in Dense Cities",
                "Dedicated bus corridors lower weekday peak journey delays across inner districts.",
            ]
        ],
    )
    _writer_ok(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Evaluate dedicated bus lanes for urban congestion relief.",
            "genre": "essay",
            "min_words": 10,
            "max_words": 400,
            "target_words": 100,
            "required_headings": ["Introduction"],
            "gather_floor": 1,
        },
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Transit Priority Lanes in Dense Cities",
                    "authors": ["Smith, A."],
                    "year": "2023",
                    "locator": "sources/smith-2023.pdf",
                    "printed_pages": ["4"],
                    "quotes": [
                        "Dedicated bus corridors lower weekday peak journey delays across inner districts."
                    ],
                    "key_findings": ["Bus corridors lower peak journey delays."],
                }
            ],
        },
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "thesis_or_purpose": "Dedicated bus lanes relieve peak urban congestion.",
            "nodes": [
                {
                    "claim_id": "C1",
                    "section_id": "sec-intro",
                    "claim_text": "Dedicated bus corridors reduce weekday delays.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [{"source_id": "S1", "page": "4"}],
                }
            ],
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": seq_id})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": seq_id})
    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "title": "Dedicated Bus Lanes in Dense Cities",
            "body_markdown": (
                "Dedicated bus corridors lower weekday peak journey delays across inner districts "
                "and keep commuter services reliable [@S1, p. 4]."
            ),
        },
    )
    inspected = _reviewer_ok({"action": "inspect", "essay_id": seq_id})
    _reviewer_ok(
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": inspected["data"]["ir_sha256"],
            "passed": True,
        }
    )
    approved = _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": seq_id})
    assert approved["phase"] == "COMPILE"

    compiled = _writer_ok("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert compiled["phase"] == "COMPLETE"
    assert compiled["data"]["version_archived"] is True
    assert Path(compiled["data"]["deliverables"]["docx_path"]).is_file()
    assert compute_phase(SequenceStore.open_readonly(seq_id)) is Phase.COMPLETE
    assert SequenceStore.open_readonly(seq_id).is_version_archived() is True


# ---------------------------------------------------------------------------
# Fix 2: essay_research(action="search") honors saved contract word_band / gather target
# ---------------------------------------------------------------------------


def test_research_search_honors_saved_contract_word_band_and_explicit_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)
    created = _writer_ok("essay_project", {"action": "create", "module": "URB9602"})
    seq_id = str(created["essay_id"])

    # Save a 2,500-word contract WITHOUT an explicit gather_floor or disk brief file.
    _writer_ok(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Evaluate municipal heat-action plans for vulnerable urban residents.",
            "genre": "essay",
            "min_words": 2250,
            "max_words": 2750,
            "target_words": 2500,
        },
    )
    saved_contract = SequenceStore.open_readonly(seq_id).load_contract()
    assert saved_contract is not None
    assert saved_contract.word_band.target_words == 2500
    assert saved_contract.gather_floor == rate_for_words(2500) == 20

    pdf_bytes = make_standard_pdf(
        [
            [
                "9",
                "Urban Heat Action Plans and Vulnerable Residents",
                "Cooling centres lowered heat-related admissions during summer peaks.",
            ]
        ]
    )
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    monkeypatch.setattr(
        search_mod,
        "_get_json",
        lambda url, headers=None: {
            "results": [
                {
                    "title": "Urban Heat Action Plans and Vulnerable Residents",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.5555/example-heat-1",
                    "is_retracted": False,
                    "authorships": [{"author": {"display_name": "Nadia Patel"}}],
                    "abstract_inverted_index": {"Cooling": [0], "centres": [1], "helped": [2]},
                    "open_access": {"oa_url": "https://example.org/papers/heat-plans.pdf"},
                    "best_oa_location": {"pdf_url": "https://example.org/papers/heat-plans.pdf"},
                }
            ],
            "meta": {},
        },
    )
    monkeypatch.setattr(
        downloads_mod,
        "fetch_url",
        lambda url: (200, "application/pdf", pdf_bytes),
    )

    # 2a. Default search honors saved contract's 2,500-word band and gather_floor=20 (never 8 / no-length).
    res_default = _writer_ok(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "urban heat action plans",
        },
    )
    gather = res_default["data"]["result"]["card"]["gather"]
    assert gather["words"] == 2500
    assert gather["floor"] == 20
    assert "stated no length" not in gather["note"].casefold()

    # 2b. Explicit caller target_words override (4,000 words -> floor 32) takes precedence over saved contract!
    res_override_words = _writer_ok(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "urban heat cooling equity",
            "target_words": 4000,
        },
    )
    gather_override = res_override_words["data"]["result"]["card"]["gather"]
    assert gather_override["words"] == 4000
    assert gather_override["floor"] == rate_for_words(4000) == 32

    # 2c. Explicit caller gather_floor override takes precedence over both contract and word rate!
    res_override_floor = _writer_ok(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "urban heat mortality policy",
            "gather_floor": 12,
        },
    )
    gather_floor_override = res_override_floor["data"]["result"]["card"]["gather"]
    assert gather_floor_override["words"] == 2500
    assert gather_floor_override["floor"] == 12

    # 2d. Invalid non-positive / boolean target_words or gather_floor is refused cleanly!
    for bad_args in (
        {"target_words": 0},
        {"target_words": -500},
        {"target_words": True},
        {"gather_floor": 0},
        {"gather_floor": False},
    ):
        res_bad = dispatch_writer_tool(
            "essay_research",
            {
                "action": "search",
                "essay_id": seq_id,
                "query": "urban heat",
                **bad_args,
            },
        )
        assert res_bad.is_error is True, bad_args
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"


# ---------------------------------------------------------------------------
# Fix 3: Staged unarchived-version delete MUST NOT recreate versions/<N>/sequence.db
# ---------------------------------------------------------------------------


def test_staged_delete_sync_and_async_never_recreate_ghost_sequence_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)

    # 3a. Synchronous confirm_action path: delete unarchived V1 -> folder & sequence.db stay GONE!
    mod_sync = "URB9603"
    created_sync = _writer_ok("essay_project", {"action": "create", "module": mod_sync})
    v1_sync = str(created_sync["essay_id"])
    v1_sync_dir = sequence_dir(mod_sync, 1)
    assert (v1_sync_dir / SEQUENCE_DB_NAME).is_file()

    staged_sync = _writer_ok(
        "essay_project",
        {"action": "delete", "module": mod_sync, "version": "1"},
    )
    assert staged_sync["data"]["staged"] is True
    tx_sync = str(staged_sync["data"]["tx_id"])

    # Discard first -> version and DB stay intact.
    discarded_sync = _writer_ok(
        "essay_draft",
        {"action": "discard_action", "essay_id": v1_sync, "tx_id": tx_sync},
    )
    assert discarded_sync["ok"] is True
    assert (v1_sync_dir / SEQUENCE_DB_NAME).is_file()

    # Re-stage and confirm synchronously -> deletes folder cleanly, ZERO ghost sequence.db!
    staged_sync2 = _writer_ok(
        "essay_project",
        {"action": "delete", "module": mod_sync, "version": "1"},
    )
    tx_sync2 = str(staged_sync2["data"]["tx_id"])
    confirmed_sync = _writer_ok(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_sync, "tx_id": tx_sync2},
    )
    assert confirmed_sync["ok"] is True
    assert confirmed_sync["phase"] is None
    assert not v1_sync_dir.exists()
    assert not (v1_sync_dir / SEQUENCE_DB_NAME).exists()

    # Replaying confirm_action on the already-deleted version returns tx-missing & NEVER recreates DB!
    replay_sync = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_sync, "tx_id": tx_sync2},
    )
    assert replay_sync.is_error is True
    assert replay_sync.structured_content is not None
    assert replay_sync.structured_content["error_code"] == "tx-missing"
    assert not v1_sync_dir.exists()
    assert not (v1_sync_dir / SEQUENCE_DB_NAME).exists()

    listed_after_sync = _writer_ok("essay_project", {"action": "list", "module": mod_sync})
    assert listed_after_sync["projects"] == []

    # 3b. Async elicitation confirm path: delete unarchived V1 -> folder & sequence.db stay GONE!
    mod_async = "URB9604"
    created_async = _writer_ok("essay_project", {"action": "create", "module": mod_async})
    v1_async = str(created_async["essay_id"])
    v1_async_dir = sequence_dir(mod_async, 1)
    assert (v1_async_dir / SEQUENCE_DB_NAME).is_file()

    caps = {"elicitation": {"form": {}}}

    async def _run_async_delete() -> None:
        # Decline popup -> keeps version untouched.
        sess_discard = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "discard"})
        )
        res_disc = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "module": mod_async, "version": "1"},
            client_capabilities=caps,
            session=sess_discard,
            related_request_id="req-del-discard",
        )
        assert res_disc.is_error is False
        assert (v1_async_dir / SEQUENCE_DB_NAME).is_file()

        # Accept popup -> deletes folder cleanly, ZERO ghost sequence.db, phase is None!
        sess_confirm = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_conf = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "module": mod_async, "version": "1"},
            client_capabilities=caps,
            session=sess_confirm,
            related_request_id="req-del-confirm",
        )
        assert res_conf.is_error is False, res_conf
        assert res_conf.structured_content is not None
        assert res_conf.structured_content["phase"] is None
        assert res_conf.structured_content["data"]["elicitation_resolved"] is True
        assert res_conf.structured_content["data"]["decision"] == "confirm"
        assert not v1_async_dir.exists()
        assert not (v1_async_dir / SEQUENCE_DB_NAME).exists()

    anyio.run(_run_async_delete)

    listed_after_async = _writer_ok("essay_project", {"action": "list", "module": mod_async})
    assert listed_after_async["projects"] == []
    assert v1_async not in {p["essay_id"] for p in listed_after_async["projects"]}


# ---------------------------------------------------------------------------
# Fix 4: Deduplicate projects entries in essay_project(action="list")
# ---------------------------------------------------------------------------


def test_project_list_deduplicates_noncanonical_versions_and_mixed_legacy_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)

    # 4a. Current vNext version alongside non-canonical versions/01/ and versions/０１/ -> single entry!
    mod_cur = "URB9605"
    _writer_ok("essay_project", {"action": "create", "module": mod_cur})
    mod_cur_root = essay_dir(mod_cur)
    for alias in ("01", "\uff10\uff11"):
        alias_dir = mod_cur_root / "versions" / alias
        alias_dir.mkdir(parents=True, exist_ok=True)
        SequenceStore(f"{mod_cur}-1", db_path=alias_dir / SEQUENCE_DB_NAME).initialize()

    # 4b. Legacy module with versions/1/state.json AND module-root .drafts/ + state.json -> single URB9606-1!
    mod_leg_ver = "URB9606"
    leg_ver_dir = sequence_dir(mod_leg_ver, 1)
    leg_ver_dir.mkdir(parents=True, exist_ok=True)
    (leg_ver_dir / "state.json").write_text(
        json.dumps({"essay_id": f"{mod_leg_ver}-1"}), encoding="utf-8"
    )
    (essay_dir(mod_leg_ver) / ".drafts").mkdir(parents=True, exist_ok=True)
    (essay_dir(mod_leg_ver) / "state.json").write_text(
        json.dumps({"essay_id": mod_leg_ver}), encoding="utf-8"
    )

    # 4c. True bare-root legacy module (NO versions/ dir) is still discovered once!
    mod_bare = "URB9607"
    bare_root = essay_dir(mod_bare)
    bare_root.mkdir(parents=True, exist_ok=True)
    (bare_root / "state.json").write_text(json.dumps({"essay_id": mod_bare}), encoding="utf-8")

    listed = _writer_ok("essay_project", {"action": "list"})
    projects = listed["projects"]
    ids = [p["essay_id"] for p in projects]
    assert len(ids) == len(set(ids)), f"Duplicate essay_ids found: {ids}"
    assert ids == [f"{mod_cur}-1", f"{mod_leg_ver}-1", mod_bare]
    assert listed["data"]["projects"] == projects


# ---------------------------------------------------------------------------
# Fix 5: Docs tidy (no lingering 10-stage prose in academic-writing-helpers / bot)
# ---------------------------------------------------------------------------


def test_academic_writing_helpers_and_bot_docs_use_5_phase_vnext_wording() -> None:
    helpers_text = (REPO_ROOT / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    bot_tpl_text = (REPO_ROOT / "tools" / "doc_templates" / "bot.md").read_text(encoding="utf-8")
    bot_gen_text = (REPO_ROOT / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")

    retired_pattern = re.compile(
        r"(?i)\b(?:stage\s*(?:4a|4b|[6-9]|10)|stages\s*6\s*[–-]\s*8)\b|tracking/\d\.md|first-draft\.md"
    )
    for label, content in (
        ("docs/academic-writing-helpers.md", helpers_text),
        ("tools/doc_templates/bot.md", bot_tpl_text),
        ("docs/templates/bot.md", bot_gen_text),
    ):
        hits = retired_pattern.findall(content)
        assert hits == [], f"Retired 10-stage prose found in {label}: {hits}"

    for phase in (
        "INGEST_CONTRACT",
        "EVIDENCE_GRAPH",
        "MICRO_SHEET_AND_DRAFTING",
        "VERIFY_AND_REVISE",
        "COMPILE",
    ):
        assert phase in helpers_text, phase
        assert phase in bot_gen_text, phase

    assert "### 6." not in helpers_text
    assert "### 7." not in helpers_text
    assert "### 8." not in helpers_text
    assert "### 9." not in helpers_text
    assert "### 10." not in helpers_text
    assert len(vnext_instructions().encode("utf-8")) < 6000
