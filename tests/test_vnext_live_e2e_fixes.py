"""Regression tests for live E2E MCP visibility, research flow, open_source, and DX fixes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from helpers import make_standard_pdf

import essay_writer.research.downloads as downloads_mod
import essay_writer.research.search as search_mod
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import work_dir


def _create_vnext_essay(module: str = "URB8100") -> str:
    res = dispatch_writer_tool("essay_project", {"action": "create", "module": module})
    assert res.is_error is False, res
    assert res.structured_content is not None
    essay_id = str(res.structured_content["essay_id"])
    return essay_id


def _save_basic_contract(
    essay_id: str, question: str = "How does urban congestion pricing affect bus speeds?"
) -> None:
    res = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": essay_id,
            "question": question,
            "genre": "essay",
            "min_words": 500,
            "max_words": 1500,
            "target_words": 1000,
            "gather_floor": 1,
        },
    )
    assert res.is_error is False, res


def _plant_pdf(folder: Path, rel_path: str = "sources/transit-2024.pdf") -> tuple[Path, bytes]:
    pdf_bytes = make_standard_pdf(
        [
            [
                "14",
                "Urban Congestion Pricing and Bus Performance",
                "Inner-zone bus speeds rose by 19 percent after peak tolling began.",
            ],
            [
                "15",
                "Revenue from peak tolls funded 40 new electric buses across outer corridors.",
            ],
        ]
    )
    target = folder / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pdf_bytes)
    return target, pdf_bytes


# ---------------------------------------------------------------------------
# Bug 1: TextContent-only MCP hosts must see full structured payload in content[1]
# ---------------------------------------------------------------------------


def test_bug1_text_content_exposes_structured_json_across_writer_and_reviewer(
    workspace: Path,
) -> None:
    essay_id = _create_vnext_essay("URB8101")
    _save_basic_contract(essay_id)
    folder = work_dir(essay_id)
    _plant_pdf(folder, "sources/transit-2024.pdf")

    # 1a. essay_project(list) exposes projects array in content[1] JSON while content[0] stays prose
    res_list = dispatch_writer_tool("essay_project", {"action": "list"})
    assert res_list.is_error is False
    assert len(res_list.content) == 2
    assert "Found 1 essay project" in res_list.content[0].text
    assert "previewFingerprint" not in res_list.content[0].text
    assert "previewFingerprint" not in res_list.content[1].text
    parsed_list = json.loads(res_list.content[1].text)
    assert parsed_list["ok"] is True
    assert parsed_list["data"]["projects"][0]["essay_id"] == essay_id

    # 1b. essay_research(check_pdfs) exposes downloaded_files in content[1] JSON
    res_pdfs = dispatch_writer_tool(
        "essay_research", {"action": "check_pdfs", "essay_id": essay_id}
    )
    assert res_pdfs.is_error is False
    assert len(res_pdfs.content) == 2
    parsed_pdfs = json.loads(res_pdfs.content[1].text)
    assert "sources/transit-2024.pdf" in parsed_pdfs["data"]["downloaded_files"]

    # Save verified evidence, claim graph, approve plan, skip writing sheet
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing and Bus Performance",
                    "authors": ["Patel, R."],
                    "year": "2024",
                    "doi": "10.1000/example.transit",
                    "locator": "sources/transit-2024.pdf",
                    "printed_pages": ["14", "15"],
                    "quotes": [
                        "Inner-zone bus speeds rose by 19 percent after peak tolling began."
                    ],
                    "key_findings": ["Peak tolling raised inner-zone bus speeds by 19 percent."],
                }
            ],
        },
    )
    assert res_ev.is_error is False, res_ev

    res_cg = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Congestion pricing speeds up urban buses and funds outer-ring fleets.",
            "nodes": [
                {
                    "claim_id": "C1",
                    "section_id": "sec-1",
                    "claim_text": "Peak tolling improves inner-zone bus speeds.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [{"source_id": "S1", "page": "14"}],
                }
            ],
        },
    )
    assert res_cg.is_error is False, res_cg
    assert (
        dispatch_writer_tool(
            "essay_research", {"action": "approve_plan", "essay_id": essay_id}
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_draft", {"action": "writing_sheet_skip", "essay_id": essay_id}
        ).is_error
        is False
    )

    # 1c. essay_draft(next_section) exposes section_slice and slice_brief in content[1] JSON
    res_slice = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": essay_id}
    )
    assert res_slice.is_error is False
    assert len(res_slice.content) == 2
    parsed_slice = json.loads(res_slice.content[1].text)
    assert parsed_slice["data"]["section_slice"]["section_id"] == "sec-1"
    assert "Peak tolling improves inner-zone bus speeds." in parsed_slice["data"]["slice_brief"]

    # Commit a section so the isolated reviewer has a saved manuscript to inspect
    res_commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-1",
            "heading": "Bus Performance Under Congestion Pricing",
            "body_markdown": (
                "Congestion pricing reduces road delays for public buses. "
                'As reported in the corridor study, "Inner-zone bus speeds rose by 19 percent '
                'after peak tolling began." [@S1, p. 14] Revenue also funded electric vehicles '
                "on outer corridors [@S1, p. 15]."
            ),
        },
    )
    assert res_commit.is_error is False, res_commit

    # 1d. essay_review(inspect) exposes full review_context, ir_sha256, and can_pass in content[1]
    res_inspect = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": essay_id}
    )
    assert res_inspect.is_error is False
    assert len(res_inspect.content) == 2
    assert "previewFingerprint" not in res_inspect.content[0].text
    assert "previewFingerprint" not in res_inspect.content[1].text
    parsed_inspect = json.loads(res_inspect.content[1].text)
    ctx = parsed_inspect["data"]["review_context"]
    assert ctx["manuscript"]["sections"][0]["heading"] == "Bus Performance Under Congestion Pricing"
    assert ctx["contract"]["question"].startswith("How does urban congestion pricing")
    assert len(ctx["evidence"]["records"]) == 1
    assert parsed_inspect["data"]["ir_sha256"] == ctx["manuscript"]["ir_sha256"]
    assert isinstance(parsed_inspect["data"]["can_pass"], bool)


def test_bug1_strips_preview_fingerprint_from_content_json(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    essay_id = _create_vnext_essay("URB8102")
    _save_basic_contract(essay_id)

    monkeypatch.setattr(
        "essay_writer.mcp.server_vnext.essay_dig",
        lambda **kw: {
            "ok": True,
            "wrote": True,
            "stored": True,
            "previewFingerprint": "secret-legacy-fp",
            "nested": {"previewFingerprint": "nested-fp", "hits": [{"title": "Paper A"}]},
            "next": "Saved search results.",
        },
    )
    res = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": essay_id, "query": "congestion pricing"},
    )
    assert res.is_error is False
    assert len(res.content) == 2
    assert "previewFingerprint" not in res.content[0].text
    assert "previewFingerprint" not in res.content[1].text
    parsed = json.loads(res.content[1].text)
    assert parsed["data"]["result"]["nested"]["hits"][0]["title"] == "Paper A"


# ---------------------------------------------------------------------------
# Bug 2: essay_research(action="search") works on vNext essay without brief file or tracking/3.md
# ---------------------------------------------------------------------------


def test_bug2_vnext_search_uses_saved_contract_question_and_downloads_real_pdf(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    essay_id = _create_vnext_essay("URB8103")
    _save_basic_contract(
        essay_id,
        question="Does congestion pricing increase urban bus reliability?",
    )
    # Confirm there is NO uploaded brief file and NO legacy tracking/3.md
    assert not (work_dir(essay_id) / "tracking" / "3.md").exists()

    pdf_bytes = make_standard_pdf(
        [
            [
                "7",
                "Bus Reliability and Peak Road Pricing",
                "Bus headway variance dropped by 24 percent after toll launch.",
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
                    "title": "Bus Reliability and Peak Road Pricing",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.5555/example-bus-1",
                    "is_retracted": False,
                    "authorships": [{"author": {"display_name": "Elena Garcia"}}],
                    "abstract_inverted_index": {"Bus": [0], "headway": [1], "improved": [2]},
                    "open_access": {"oa_url": "https://example.org/papers/bus-reliability.pdf"},
                    "best_oa_location": {
                        "pdf_url": "https://example.org/papers/bus-reliability.pdf"
                    },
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

    res_search = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": essay_id,
            "query": "congestion pricing bus reliability",
        },
    )
    assert res_search.is_error is False, res_search
    assert res_search.structured_content is not None
    result_body = res_search.structured_content["data"]["result"]
    assert result_body["wrote"] is True
    assert result_body.get("download_ready") is not False
    downloads = result_body.get("downloads") or {}
    saved_papers = downloads.get("papers") or []
    assert len(saved_papers) >= 1

    # check_pdfs must now discover the real downloaded PDF on disk!
    res_check = dispatch_writer_tool(
        "essay_research", {"action": "check_pdfs", "essay_id": essay_id}
    )
    assert res_check.is_error is False
    assert res_check.structured_content is not None
    assert res_check.structured_content["data"]["downloaded_count"] >= 1
    assert res_check.structured_content["data"]["needs_student_download"] is False

    # And open_source must read that exact downloaded PDF locator from uploads/ and feed save_evidence!
    downloaded_locator = res_check.structured_content["data"]["downloaded_files"][0]
    res_open = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": essay_id, "locator": downloaded_locator},
    )
    assert res_open.is_error is False, res_open
    opened = json.loads(res_open.content[1].text)["data"]
    assert "Bus headway variance dropped by 24 percent after toll launch." in opened["text"]
    assert "7" in opened["printed_pages"]


# ---------------------------------------------------------------------------
# Bug 3: essay_research(action="download_remaining") works without legacy Stage-4a bibliography
# ---------------------------------------------------------------------------


def test_bug3_vnext_download_remaining_bypasses_legacy_4a_and_downloads_pdf(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    essay_id = _create_vnext_essay("URB8104")
    _save_basic_contract(essay_id)

    pdf_bytes = make_standard_pdf(
        [
            [
                "21",
                "Outer Suburb Transit Equity",
                "Express feeder buses cut commute time by 14 minutes.",
            ]
        ]
    )
    monkeypatch.setattr(
        downloads_mod,
        "fetch_url",
        lambda url: (200, "application/pdf", pdf_bytes),
    )

    # Pass an open-access candidate paper directly with NO Stage-4a annotated bibliography on disk
    res_dl = dispatch_writer_tool(
        "essay_research",
        {
            "action": "download_remaining",
            "essay_id": essay_id,
            "candidate_papers": [
                {
                    "title": "Outer Suburb Transit Equity",
                    "doi": "10.5555/example-suburb-2",
                    "pdf_url": "https://example.org/papers/suburb-equity.pdf",
                }
            ],
        },
    )
    assert res_dl.is_error is False, res_dl
    assert res_dl.structured_content is not None
    result_body = res_dl.structured_content["data"]["result"]
    assert result_body.get("ok") is True
    saved_papers = (result_body.get("downloads") or {}).get("papers") or []
    assert len(saved_papers) == 1

    res_check = dispatch_writer_tool(
        "essay_research", {"action": "check_pdfs", "essay_id": essay_id}
    )
    assert res_check.is_error is False
    assert res_check.structured_content is not None
    assert res_check.structured_content["data"]["downloaded_count"] == 1

    # Also verify download_remaining pulls undownloaded OA URLs from search-results.json without candidate_papers
    card_path = work_dir(essay_id) / "search-results.json"
    card_path.write_text(
        json.dumps(
            {
                "openalex": {
                    "hits": [
                        {
                            "title": "Feeder Bus Electrification",
                            "doi": "10.5555/example-feeder-3",
                            "pdf_url": "https://example.org/papers/feeder-bus.pdf",
                        }
                    ]
                },
                "unpaywall": [],
            }
        ),
        encoding="utf-8",
    )
    pdf_bytes_2 = make_standard_pdf(
        [
            [
                "33",
                "Feeder Bus Electrification",
                "Battery electric feeder buses lowered corridor emissions by 41 percent.",
            ]
        ]
    )
    monkeypatch.setattr(
        downloads_mod,
        "fetch_url",
        lambda url: (200, "application/pdf", pdf_bytes_2),
    )
    res_dl2 = dispatch_writer_tool(
        "essay_research",
        {"action": "download_remaining", "essay_id": essay_id},
    )
    assert res_dl2.is_error is False, res_dl2
    assert res_dl2.structured_content is not None
    saved_papers_2 = (res_dl2.structured_content["data"]["result"].get("downloads") or {}).get(
        "papers"
    ) or []
    assert len(saved_papers_2) == 2
    res_check2 = dispatch_writer_tool(
        "essay_research", {"action": "check_pdfs", "essay_id": essay_id}
    )
    assert res_check2.structured_content["data"]["downloaded_count"] == 2  # type: ignore[index]


# ---------------------------------------------------------------------------
# Bug 4: summarize and critical_review default topic from saved contract.question
# ---------------------------------------------------------------------------


def test_bug4_summarize_and_critical_review_default_topic_from_contract(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    essay_id = _create_vnext_essay("URB8105")
    saved_q = "How effective are low-emission zones at reducing urban PM2.5?"
    _save_basic_contract(essay_id, question=saved_q)

    captured_summary_topics: list[str | None] = []
    captured_review_topics: list[str | None] = []

    def _fake_summary(**kw: Any) -> dict[str, Any]:
        captured_summary_topics.append(kw.get("topic"))
        return {"ok": True, "wrote": True, "stored": True, "next": "Summary saved."}

    def _fake_full(**kw: Any) -> dict[str, Any]:
        captured_review_topics.append(kw.get("topic"))
        return {"ok": True, "wrote": True, "stored": True, "next": "Critical review saved."}

    monkeypatch.setattr("essay_writer.mcp.server_vnext.essay_research_summary", _fake_summary)
    monkeypatch.setattr("essay_writer.mcp.server_vnext.essay_research_full", _fake_full)

    res_sum = dispatch_writer_tool("essay_research", {"action": "summarize", "essay_id": essay_id})
    assert res_sum.is_error is False, res_sum
    assert captured_summary_topics and captured_summary_topics[0] == saved_q

    res_rev = dispatch_writer_tool(
        "essay_research", {"action": "critical_review", "essay_id": essay_id}
    )
    assert res_rev.is_error is False, res_rev
    assert captured_review_topics and captured_review_topics[0] == saved_q


# ---------------------------------------------------------------------------
# Bug 5: essay_research(action="open_source") reads downloaded PDFs safely & feeds save_evidence
# ---------------------------------------------------------------------------


def test_bug5_open_source_extracts_verified_pdf_refuses_unsafe_paths_and_feeds_save_evidence(
    workspace: Path,
) -> None:
    essay_id = _create_vnext_essay("URB8106")
    _save_basic_contract(essay_id)
    folder = work_dir(essay_id)
    _plant_pdf(folder, "sources/transit-2024.pdf")

    # 5a. Valid PDF open_source returns file_sha256, printed_pages, and extracted text
    res_open = dispatch_writer_tool(
        "essay_research",
        {
            "action": "open_source",
            "essay_id": essay_id,
            "locator": "sources/transit-2024.pdf",
        },
    )
    assert res_open.is_error is False, res_open
    assert len(res_open.content) == 2
    opened = json.loads(res_open.content[1].text)["data"]
    assert opened["is_pdf"] is True
    assert len(opened["file_sha256"]) == 64
    assert "14" in opened["printed_pages"]
    assert "15" in opened["printed_pages"]
    assert "Inner-zone bus speeds rose by 19 percent after peak tolling began." in opened["text"]
    assert opened["truncated"] is False

    # 5b. Pagination slice with offset/max_chars works cleanly
    res_slice = dispatch_writer_tool(
        "essay_research",
        {
            "action": "open_source",
            "essay_id": essay_id,
            "locator": "sources/transit-2024.pdf",
            "offset": 0,
            "max_chars": 30,
        },
    )
    assert res_slice.is_error is False
    sliced_data = res_slice.structured_content["data"]  # type: ignore[index]
    assert len(sliced_data["text"]) == 30
    assert sliced_data["truncated"] is True

    # 5c. Directly feeds into save_evidence with verified file_sha256 and printed_pages
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing and Bus Performance",
                    "authors": ["Patel, R."],
                    "year": "2024",
                    "locator": opened["locator"],
                    "file_sha256": opened["file_sha256"],
                    "printed_pages": opened["printed_pages"],
                    "quotes": [
                        "Inner-zone bus speeds rose by 19 percent after peak tolling began."
                    ],
                    "key_findings": ["Peak tolling boosted bus speeds."],
                }
            ],
        },
    )
    assert res_ev.is_error is False, res_ev

    # 5d. Refuses path traversal, missing files, and symlinks
    res_trav = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": essay_id, "locator": "../outside.pdf"},
    )
    assert res_trav.is_error is True

    res_missing = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": essay_id, "locator": "sources/missing.pdf"},
    )
    assert res_missing.is_error is True

    outside = workspace / "outside-secret.txt"
    outside.write_text("do not read", encoding="utf-8")
    link_path = folder / "sources" / "linked.txt"
    os.symlink(outside, link_path)
    res_sym = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": essay_id, "locator": "sources/linked.txt"},
    )
    assert res_sym.is_error is True


# ---------------------------------------------------------------------------
# Bug 6: Friendlier rubric_criteria / seed_notes coercion + accurate pre-draft guard wording
# ---------------------------------------------------------------------------


def test_bug6_friendly_rubric_seed_notes_and_accurate_pre_draft_guard(
    workspace: Path,
) -> None:
    essay_id = _create_vnext_essay("URB8107")

    # 6a. rubric_criteria accepts weight / description / details aliases
    res_contract = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": essay_id,
            "question": "Evaluate green roofs for urban flood mitigation.",
            "genre": "essay",
            "min_words": 800,
            "max_words": 1600,
            "target_words": 1200,
            "rubric_criteria": [
                {
                    "criterion": "Critical analysis",
                    "weight": 50,
                    "description": "Synthesizes empirical studies critically.",
                },
                {
                    "criterion": "Evidence & citations",
                    "weight": 50,
                    "details": "Accurate Harvard citations from peer-reviewed papers.",
                },
            ],
        },
    )
    assert res_contract.is_error is False, res_contract
    store = SequenceStore(essay_id)
    saved_contract = store.load_contract()
    assert saved_contract is not None
    assert len(saved_contract.rubric_criteria) == 2
    assert saved_contract.rubric_criteria[0].weight_percent == 50.0
    assert "Synthesizes" in saved_contract.rubric_criteria[0].top_band_description
    assert "Harvard" in saved_contract.rubric_criteria[1].top_band_description

    # 6b. Pre-draft guard when contract IS saved and only claim_graph is missing
    res_blocked = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": essay_id}
    )
    assert res_blocked.is_error is True
    assert res_blocked.structured_content is not None
    assert res_blocked.structured_content["error_code"] == "plan-approval-required"
    assert "Save both your assignment summary" not in res_blocked.content[0].text
    assert "section argument plan" in res_blocked.content[0].text.lower()

    # 6c. seed_notes accepts plain strings AND {heading, notes} / {note} / {bullet} / {points} dicts
    res_ws_strings = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": essay_id,
            "seed_notes": [
                "Green roofs slow storm runoff in dense city centres.",
                "Maintenance costs can deter private landlords.",
            ],
        },
    )
    assert res_ws_strings.is_error is False, res_ws_strings
    assert res_ws_strings.structured_content is not None
    assert res_ws_strings.structured_content["data"]["imported_count"] == 2

    res_ws_dicts = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": essay_id,
            "seed_notes": [
                {
                    "heading": "Hydrological Impact",
                    "notes": [
                        "Extensive sedum roofs retain up to half of summer rainfall.",
                        "Winter saturation lowers peak retention.",
                    ],
                },
                {"heading": "Policy Incentives", "note": "Stormwater fee rebates boost adoption."},
                {"bullet": "Retrofit weight limits matter on older brick buildings."},
                {"points": ["Municipal mandates work well on new commercial builds."]},
            ],
        },
    )
    assert res_ws_dicts.is_error is False, res_ws_dicts
    assert res_ws_dicts.structured_content is not None
    assert res_ws_dicts.structured_content["data"]["imported_count"] == 5
