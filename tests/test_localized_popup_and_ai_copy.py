"""Regression tests for localized popup bodies, AI attribution, HK copy, and language aliases."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    PendingAction,
    ReviewVerdict,
    RubricRow,
    VisualBlock,
    WordBand,
)
from essay_writer.domain.stylometry_cleaning import contains_cjk
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.mcp.common import summarize_manuscript_visuals
from essay_writer.mcp.elicitation import build_confirmation_prompt, build_elicitation_request
from essay_writer.mcp.popup_copy import (
    PopupLanguage,
    checkpoint_popup_copy,
    reopen_module_popup_copy,
    roll_forward_popup_copy,
)
from essay_writer.mcp.schemas import vnext_instructions
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir
from essay_writer.workspace.ui_language import (
    DEFAULT_UI_LANGUAGE,
    normalize_ui_language,
    save_ui_language,
)

_FORBIDDEN_ENGLISH_POPUP_LABELS = (
    "Question:",
    "Word band:",
    "Thesis / purpose:",
    "Planned claims:",
    "Where opened papers disagree:",
    "Plan evidence checks to review:",
    "Examiner briefing:",
    "AI rubric briefing (not a grade):",
    "Title:",
    "Body words:",
    "Sections:",
    "Cited verified sources:",
    "Parent version:",
    "New version:",
    "Starting stage:",
    "Recommended stage:",
    "Keeps:",
    "Clears:",
    "Edited Word file:",
    "Visuals (",
    "Restore verified backup snapshot",
    "You can skip the short Micro Writing Sheet",
    "bytes)",
)


def _seed_ready_project(module: str = "URB7090", number: int = 1) -> tuple[str, SequenceStore]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic fell 18 percent in the inner charging zone.",
                ],
                ["13", "Bus lane travel times improved across central corridors."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Rural Commuter Equity Impacts",
                    "Outer commuters without rail faced higher weekly fares.",
                ],
                ["6", "Targeted bus rebates reduced regressive commuter costs."],
            ]
        )
    )
    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256="b" * 64,
            genre="essay",
            question="Does urban congestion pricing reduce emissions fairly?",
            word_band=WordBand(min_words=20, max_words=2000, target_words=1200),
            cover_spec=CoverSpec(
                required_fields=("Module", "Title"),
                field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
            ),
            required_headings=("Introduction", "Equity Analysis"),
            rubric_criteria=(
                RubricRow(
                    criterion="Critical synthesis",
                    weight_percent=100.0,
                    top_band_description="Balances empirical findings with commuter equity.",
                ),
            ),
            gather_floor=2,
        ),
        actor="student",
    )
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing in Practice",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12-13",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Rural Commuter Equity Impacts",
                    authors=("Jones, A.",),
                    year="2024",
                    locator="sources/jones-2024.pdf",
                    journal="Journal of Transport Geography",
                    volume="114",
                    issue="1",
                    pages="5-6",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon charges cut peak traffic when paired with rural bus rebates.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Inner-city road pricing lowers rush-hour car volume.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
                ClaimNode(
                    claim_id="c2",
                    section_id="sec-2",
                    claim_text="Outer commuters need bus rebates to avoid regressive fares.",
                    rhetorical_move="counter_evidence",
                    evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
                ),
            ),
        ),
        actor="assistant",
    )
    return seq_id, store


def _commit_and_review(seq_id: str, store: SequenceStore) -> None:
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")
    res1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Congestion Pricing",
            "actor": "assistant",
            "body_markdown": (
                "Figure 1 shows inner-city road pricing cuts peak traffic [@S1, p. 12]. "
                "Central corridors move faster during morning rush hours [@S1, p. 13]."
            ),
            "visuals": [
                VisualBlock(
                    visual_id="vis-1",
                    kind="figure",
                    label="Figure 1. Traffic change",
                    chart_type="column",
                    headers=("Zone", "Change (%)"),
                    rows=(("Inner", "-18"), ("Outer", "-4")),
                    source_note="Source: [@S1, p. 12].",
                ).to_dict()
            ],
        },
    )
    assert res1.is_error is False, res1
    res2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "actor": "assistant",
            "body_markdown": (
                "Outer commuters without rail links pay higher weekly fares [@S2, p. 5]. "
                "Targeted bus rebates lower that burden for lower-income workers [@S2, p. 6]."
            ),
        },
    )
    assert res2.is_error is False, res2
    ms = store.load_latest_manuscript()
    assert ms is not None
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms.ir_sha256,
            passed=True,
            rubric_rows=(RubricRow("Critical synthesis", 100.0, "Balances findings with equity."),),
            craft_findings=(),
            revision_tickets=(),
            examiner_summary="Compare bus rebates directly against rail access.",
        )
    )


def _assert_no_english_labels(text: str) -> None:
    for label in _FORBIDDEN_ENGLISH_POPUP_LABELS:
        assert label not in text, f"Unexpected English label {label!r} in popup: {text!r}"


# ---------------------------------------------------------------------------
# M8: Localized popup summaries & preview lines
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "zh-HK", "yue", "zh-CN"])
def test_approve_plan_popup_summary_and_preview_localized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: PopupLanguage
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language(lang)
    seq_id, store = _seed_ready_project()

    res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res.is_error is False, res
    data = res.structured_content["data"]
    pending = store.load_pending_tx(data["tx_id"])
    assert pending is not None
    req = build_elicitation_request(pending, ui_language=lang)["params"]
    message = req["message"]

    if lang == "en":
        assert "Question:" in message
        assert "Word band:" in message
        assert "Planned claims:" in message
    else:
        assert contains_cjk(pending.summary)
        assert contains_cjk(pending.diff_preview)
        _assert_no_english_labels(message)


@pytest.mark.parametrize("lang", ["en", "zh-HK", "yue", "zh-CN"])
def test_approve_draft_popup_localizes_body_and_clarifies_ai_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: PopupLanguage
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language(lang)
    seq_id, store = _seed_ready_project()
    _commit_and_review(seq_id, store)

    res = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert res.is_error is False, res
    data = res.structured_content["data"]
    pending = store.load_pending_tx(data["tx_id"])
    assert pending is not None
    req = build_elicitation_request(pending, ui_language=lang)["params"]
    message = req["message"]
    desc = req["requestedSchema"]["properties"]["decision"]["description"]

    assert "Examiner briefing:" not in message
    assert "Examiner briefing:" not in pending.diff_preview

    if lang == "en":
        assert "AI-reviewed draft" in desc
        assert "AI rubric briefing (not a grade):" in pending.diff_preview
    elif lang == "zh-HK":
        assert "已由 AI 審閱" in desc
        assert "AI 評分準則簡報（非評分）" in pending.diff_preview
        _assert_no_english_labels(message)
    elif lang == "yue":
        assert "AI reviewer check 完" in desc
        assert "AI rubric 簡報（唔係分數）" in pending.diff_preview
        _assert_no_english_labels(message)
    else:
        assert "已由 AI 审阅" in desc
        assert "AI 评分标准简报（非评分）" in pending.diff_preview
        _assert_no_english_labels(message)


@pytest.mark.parametrize("lang", ["en", "zh-HK", "yue", "zh-CN"])
def test_restore_backup_popup_omits_raw_snapshot_id_and_byte_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: PopupLanguage
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language(lang)
    seq_id, store = _seed_ready_project()

    created = dispatch_writer_tool(
        "essay_system",
        {"action": "backups", "mode": "create", "essay_id": seq_id},
    )
    assert created.is_error is False, created
    snapshot_id = str(created.structured_content["data"]["snapshot_id"])
    size_bytes = int(created.structured_content["data"]["size_bytes"])

    res = dispatch_writer_tool(
        "essay_system",
        {"action": "backups", "mode": "restore", "essay_id": seq_id, "snapshot": snapshot_id},
    )
    assert res.is_error is False, res
    pending = store.load_pending_tx(res.structured_content["data"]["tx_id"])
    assert pending is not None
    assert pending.payload["snapshot"] == snapshot_id
    req = build_elicitation_request(pending, ui_language=lang)["params"]
    message = req["message"]

    assert snapshot_id not in message
    assert snapshot_id not in pending.summary
    assert snapshot_id not in pending.diff_preview
    assert f"{size_bytes} bytes" not in message
    assert "bytes)" not in message
    if lang != "en":
        assert contains_cjk(pending.summary)
        assert contains_cjk(pending.diff_preview)
        _assert_no_english_labels(message)


@pytest.mark.parametrize("lang", ["zh-HK", "yue", "zh-CN"])
def test_writing_sheet_skip_and_delete_popups_localize_english_staged_actions(
    lang: PopupLanguage,
) -> None:
    skip_pending = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="writing_sheet_skip",
        summary="Skip the Micro Writing Sheet for URB7090-1 and start drafting",
        diff_preview=(
            "You can skip the short Micro Writing Sheet and start drafting right away.\n"
            "Plain academic style checks stay active automatically even when you skip.\n"
            "Reason: Want to draft quickly"
        ),
        base_ir_sha256="",
        payload={"kind": "writing_sheet_skip", "reason": "Want to draft quickly"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    skip_req = build_elicitation_request(skip_pending, ui_language=lang)["params"]
    _assert_no_english_labels(skip_req["message"])
    assert "Want to draft quickly" in skip_req["message"]
    assert contains_cjk(skip_req["message"])

    del_proj = PendingAction(
        tx_id="tx-fedcba9876543210",
        action="delete_project",
        summary="Delete URB7090-1",
        diff_preview="URB7090-1: 2 drafts, 1 brief\u202e\nKeep URB7090-2",
        base_ir_sha256="",
        payload={"kind": "delete_project", "module": "URB7090", "version": "URB7090-1"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    del_proj_res = build_elicitation_request(del_proj, ui_language=lang)
    del_proj_msg = del_proj_res["params"]["message"]
    assert "URB7090-1" in del_proj_msg
    assert "URB7090-URB7090-1" not in del_proj_msg
    assert "2 drafts, 1 brief" in del_proj_msg
    assert "Keep URB7090-2" in del_proj_msg
    assert "\u202e" not in del_proj_msg
    assert contains_cjk(del_proj_msg)
    assert del_proj_res["fallback"]["summary"] != del_proj.summary
    assert contains_cjk(del_proj_res["fallback"]["summary"])
    assert "URB7090-1" in del_proj_res["fallback"]["summary"]
    assert "2 drafts, 1 brief" in del_proj_res["fallback"]["diff_preview"]
    assert del_proj.summary == "Delete URB7090-1"

    del_mod = PendingAction(
        tx_id="tx-abcdef0123456789",
        action="delete_module",
        summary="Delete module URB7090",
        diff_preview="URB7090: 3 versions, 2 local files\x07",
        base_ir_sha256="",
        payload={"kind": "delete_module", "module": "URB7090"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    del_mod_res = build_elicitation_request(del_mod, ui_language=lang)
    del_mod_msg = del_mod_res["params"]["message"]
    assert "URB7090" in del_mod_msg
    assert "3 versions, 2 local files" in del_mod_msg
    assert "\x07" not in del_mod_msg
    assert contains_cjk(del_mod_msg)
    assert contains_cjk(del_mod_res["fallback"]["summary"])
    assert "3 versions, 2 local files" in del_mod_res["fallback"]["diff_preview"]

    # Real numeric-string or int versions never double-prefix or drop version suffix.
    del_num_str = PendingAction(
        tx_id="tx-0011223344556677",
        action="delete_project",
        summary="Delete URB7090-3",
        diff_preview="",
        base_ir_sha256="",
        payload={"kind": "delete_project", "module": "URB7090", "version": "3"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    assert (
        "URB7090-3" in build_elicitation_request(del_num_str, ui_language=lang)["params"]["message"]
    )

    del_bool = PendingAction(
        tx_id="tx-0011223344556678",
        action="delete_project",
        summary="Delete URB7090",
        diff_preview="",
        base_ir_sha256="",
        payload={"kind": "delete_project", "module": "URB7090", "version": True},
        created_at="2026-12-20T00:00:00+00:00",
    )
    assert "True" not in build_elicitation_request(del_bool, ui_language=lang)["params"]["message"]


def test_approve_plan_sanitizes_and_bounds_untrusted_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language("en")
    seq_id, store = _seed_ready_project(module="URB7091")

    existing_contract = store.load_contract()
    assert existing_contract is not None
    store.save_contract(
        AssignmentContract(
            brief_sha256=existing_contract.brief_sha256,
            rubric_sha256=existing_contract.rubric_sha256,
            genre=existing_contract.genre,
            question=("Does pricing work?\nPlanned claims: 999\u202e\x07 " + ("x" * 400)),
            word_band=existing_contract.word_band,
            cover_spec=existing_contract.cover_spec,
            required_headings=existing_contract.required_headings,
            rubric_criteria=existing_contract.rubric_criteria,
            gather_floor=existing_contract.gather_floor,
        ),
        actor="student",
    )
    existing_graph = store.load_claim_graph()
    assert existing_graph is not None
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose=("Main claim\nWord band: fake\u202e " + ("y" * 400)),
            nodes=existing_graph.nodes,
        ),
        actor="assistant",
    )

    res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res.is_error is False, res
    pending = store.load_pending_tx(res.structured_content["data"]["tx_id"])
    assert pending is not None
    assert "\u202e" not in pending.diff_preview
    assert "\x07" not in pending.diff_preview
    planned_lines = [
        ln for ln in pending.diff_preview.splitlines() if ln.startswith("Planned claims:")
    ]
    assert planned_lines == ["Planned claims: 2"]
    word_band_lines = [
        ln for ln in pending.diff_preview.splitlines() if ln.startswith("Word band:")
    ]
    assert len(word_band_lines) == 1
    assert "fake" not in word_band_lines[0]
    req = build_elicitation_request(pending, ui_language="en")["params"]
    assert "Planned claims: 2" in req["message"]


@pytest.mark.parametrize("lang", ["zh-HK", "yue", "zh-CN"])
def test_language_switch_relocalizes_approve_plan_approve_draft_and_fallback(
    lang: PopupLanguage,
) -> None:
    en_plan = PendingAction(
        tx_id="tx-2233445566778899",
        action="approve_plan",
        summary="Approve brief and argument plan for URB7090-1",
        diff_preview=(
            "Question: Does congestion pricing reduce emissions?\n"
            "Word band: 20-2000 words (target 1200)\n"
            "Thesis / purpose: Pricing helps when paired with bus rebates.\n"
            "Planned claims: 2\n"
            "Where opened papers disagree:\n"
            "- Inner traffic falls while outer fares rise.\n"
            "Plan evidence checks to review:\n"
            "- Check page 12 excerpt."
        ),
        base_ir_sha256="",
        payload={"kind": "approve_plan", "plan_sha256": "a" * 64},
        created_at="2026-12-20T00:00:00+00:00",
    )
    orig_plan_summary = en_plan.summary
    orig_plan_preview = en_plan.diff_preview
    plan_req = build_elicitation_request(en_plan, ui_language=lang)
    _assert_no_english_labels(plan_req["params"]["message"])
    _assert_no_english_labels(plan_req["fallback"]["diff_preview"])
    assert contains_cjk(plan_req["fallback"]["summary"])
    assert "URB7090-1" in plan_req["fallback"]["summary"]
    assert "20" in plan_req["fallback"]["diff_preview"]
    assert en_plan.summary == orig_plan_summary
    assert en_plan.diff_preview == orig_plan_preview
    chat_plan = build_confirmation_prompt(en_plan, None, ui_language=lang)
    assert chat_plan["mode"] == "chat_fallback"
    assert contains_cjk(chat_plan["message"])
    assert "Preview ready:" not in chat_plan["message"]
    assert "Approve brief" not in chat_plan["message"]

    en_draft = PendingAction(
        tx_id="tx-3344556677889900",
        action="approve_draft",
        summary="Approve AI-reviewed draft of URB7090-1 for final Word export",
        diff_preview=(
            "Title: Urban Congestion Pricing\n"
            "Body words: 1200\n"
            "Sections: 3\n"
            "Cited verified sources: 2\n"
            "Visuals (5):\n"
            "- Figure 1. Bus share (column chart, in 'Results', cites @S1, 2 rows)\n"
            "- ... and 1 more\n"
            "AI rubric briefing (not a grade): Compare rebates with rail access."
        ),
        base_ir_sha256="",
        payload={"kind": "approve_draft", "ir_sha256": "b" * 64},
        created_at="2026-12-20T00:00:00+00:00",
    )
    orig_draft_summary = en_draft.summary
    orig_draft_preview = en_draft.diff_preview
    draft_req = build_elicitation_request(en_draft, ui_language=lang)
    _assert_no_english_labels(draft_req["params"]["message"])
    _assert_no_english_labels(draft_req["fallback"]["diff_preview"])
    assert contains_cjk(draft_req["fallback"]["summary"])
    assert "URB7090-1" in draft_req["fallback"]["summary"]
    assert "Compare rebates with rail access." in draft_req["fallback"]["diff_preview"]
    assert en_draft.summary == orig_draft_summary
    assert en_draft.diff_preview == orig_draft_preview

    # Sanitize payload-derived fields and reject bool/non-int version numbers during re-localization.
    poisoned_rf = PendingAction(
        tx_id="tx-4455667788990011",
        action="roll_forward",
        summary="Version 1 stays untouched. Start Version 2 fresh at Stage 2?",
        diff_preview="Parent version: URB7090-1\nNew version: URB7090-2",
        base_ir_sha256="",
        payload={
            "kind": "roll_forward",
            "parent_id": "URB7090-1\u202e\nEvil: 1",
            "parent_num": True,
            "child_id": "URB7090-2\x07",
            "child_num": "not-an-int",
            "fresh_start": True,
            "target_stage": 2,
            "parent_archived": False,
            "edited_docx_name": "edited\nfile\u202e.docx",
        },
        created_at="2026-12-20T00:00:00+00:00",
    )
    rf_req = build_elicitation_request(poisoned_rf, ui_language=lang)
    assert "\u202e" not in rf_req["params"]["message"]
    assert "\x07" not in rf_req["params"]["message"]
    assert "True" not in rf_req["params"]["message"]
    assert "not-an-int" not in rf_req["params"]["message"]
    assert "\u202e" not in rf_req["fallback"]["diff_preview"]
    assert contains_cjk(rf_req["fallback"]["summary"])

    poisoned_skip = PendingAction(
        tx_id="tx-5566778899001122",
        action="writing_sheet_skip",
        summary="Skip the Micro Writing Sheet for URB7090-1 and start drafting",
        diff_preview="You can skip the short Micro Writing Sheet and start drafting right away.",
        base_ir_sha256="",
        payload={"kind": "writing_sheet_skip", "reason": "Fast\nReason: spoof\u202e\x07"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    skip_req = build_elicitation_request(poisoned_skip, ui_language=lang)
    assert "\u202e" not in skip_req["params"]["message"]
    assert "\x07" not in skip_req["params"]["message"]
    assert "\u202e" not in skip_req["fallback"]["diff_preview"]
    assert contains_cjk(skip_req["fallback"]["summary"])


@pytest.mark.parametrize("lang", ["en", "zh-HK", "yue", "zh-CN"])
def test_roll_forward_and_reopen_popups_localize_staged_previews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: PopupLanguage
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language(lang)
    seq_id, _store = _seed_ready_project()

    res_rf = dispatch_writer_tool(
        "essay_project",
        {
            "action": "clone",
            "module": "URB7090",
            "parent": 1,
            "fresh_start": True,
            "stage_preview": True,
        },
    )
    assert res_rf.is_error is False, res_rf
    fallback = res_rf.structured_content["data"]["confirmation"]["pending"]
    if lang == "en":
        assert "Parent version:" in fallback["diff_preview"]
        assert "Starting stage:" in fallback["diff_preview"]
    else:
        assert contains_cjk(fallback["summary"])
        assert contains_cjk(fallback["diff_preview"])
        _assert_no_english_labels(fallback["diff_preview"])

    # Simulate switching language AFTER staging in English: popup body still localizes.
    if lang != "en":
        en_rf = PendingAction(
            tx_id="tx-1122334455667788",
            action="roll_forward",
            summary="Version 1 stays untouched. Start Version 2 (URB7090-2) fresh at Stage 2?",
            diff_preview=(
                "Parent version: URB7090-1 (unchanged)\n"
                "New version: URB7090-2\n"
                "Starting stage: Stage 2 — Evidence and plan (fresh start)"
            ),
            base_ir_sha256="",
            payload={
                "kind": "roll_forward",
                "parent_id": seq_id,
                "parent_num": 1,
                "child_id": "URB7090-2",
                "child_num": 2,
                "fresh_start": True,
                "target_stage": 2,
                "parent_archived": False,
                "from_docx": False,
            },
            created_at="2026-12-20T00:00:00+00:00",
        )
        req_switched = build_elicitation_request(en_rf, ui_language=lang)["params"]
        _assert_no_english_labels(req_switched["message"])


@pytest.mark.parametrize("lang", ["zh-HK", "yue", "zh-CN"])
def test_summarize_manuscript_visuals_localizes_preview_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: PopupLanguage
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id, store = _seed_ready_project()
    _commit_and_review(seq_id, store)
    ms = store.load_latest_manuscript()
    assert ms is not None

    items, lines = summarize_manuscript_visuals(ms, ui_language=lang)
    assert len(items) == 1
    assert lines
    joined = "\n".join(lines)
    assert "Visuals (" not in joined
    assert contains_cjk(joined)


# ---------------------------------------------------------------------------
# L19, L20, M9 message cleanup: HK wording, aliases, set_language, prompts
# ---------------------------------------------------------------------------


def test_zh_hk_and_zh_cn_copy_uses_polished_consistent_terms() -> None:
    actions = (
        "approve_plan",
        "writing_sheet_skip",
        "approve_draft",
        "delete_project",
        "delete_module",
        "restore_backup",
    )
    for action in actions:
        hk = checkpoint_popup_copy(action, "zh-HK")
        assert hk is not None
        hk_all = " ".join(
            [
                hk.header,
                hk.decision_title,
                hk.decision_description,
                *hk.option_titles,
                hk.note_title,
                hk.note_description,
            ]
        )
        assert "作文" not in hk_all, f"Found stiff 作文 in zh-HK {action}: {hk_all}"
        assert "核准" not in hk_all, f"Found stiff 核准 in zh-HK {action}: {hk_all}"
        assert "寫作風格單" not in hk_all, f"Found 寫作風格單 in zh-HK {action}: {hk_all}"

        cn = checkpoint_popup_copy(action, "zh-CN")
        assert cn is not None
        cn_all = " ".join(
            [
                cn.header,
                cn.decision_title,
                cn.decision_description,
                *cn.option_titles,
                cn.note_title,
                cn.note_description,
            ]
        )
        assert "写作风格单" not in cn_all, f"Found 写作风格单 in zh-CN {action}: {cn_all}"

    assert checkpoint_popup_copy("writing_sheet_skip", "zh-HK").decision_title == "微型寫作單"
    assert checkpoint_popup_copy("writing_sheet_skip", "zh-CN").decision_title == "微型写作单"

    rf_hk = roll_forward_popup_copy(
        lang="zh-HK",
        parent_num=1,
        child_num=2,
        from_docx=False,
        fresh_start=False,
        parent_archived=True,
        target_stage=4,
    )
    assert "作文" not in rf_hk.lead


def test_yue_roll_forward_and_reopen_copy_avoids_clunky_phrasing() -> None:
    for fresh_start, target_stage, from_docx in (
        (True, 1, False),
        (True, 2, False),
        (False, 4, True),
        (False, 4, False),
    ):
        rf = roll_forward_popup_copy(
            lang="yue",
            parent_num=1,
            child_num=2,
            from_docx=from_docx,
            fresh_start=fresh_start,
            parent_archived=True,
            target_stage=target_stage,
        )
        combined = " ".join(
            [rf.header, rf.lead, rf.decision_description, rf.other_stage_description]
        )
        assert "由頭開" not in combined, combined
        assert "修改你改過" not in combined, combined

    reopen = reopen_module_popup_copy(
        lang="yue",
        module="HKU4001",
        parent_num=1,
        child_num=2,
        fresh_start=True,
    )
    assert "並" not in reopen.decision_description


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Chinese", "zh-HK"),
        ("Chinese (Traditional)", "zh-HK"),
        ("Chinese (Simplified)", "zh-CN"),
        ("Hong Kong Cantonese", "yue"),
        ("Chinese（繁體）", "zh-HK"),
        ("Chinese（簡體）", "zh-CN"),
        ("Chinese (HK)", "zh-HK"),
        ("Chinese (CN)", "zh-CN"),
        ("Hong Kong Cantonese (HK)", "yue"),
    ],
)
def test_normalize_ui_language_recognizes_new_human_aliases(raw: str, expected: str) -> None:
    assert normalize_ui_language(raw, strict=True) == expected
    assert normalize_ui_language(raw, strict=False) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "Chinese (AU)",
        "English (Traditional)",
        "English (Simplified)",
        "zh-CN (Traditional)",
        "zh-HK (Simplified)",
        "繁體中文（簡體）",
        "简体中文（繁體）",
        "\x0bzh-HK",
        "zh-HK\x0c",
        "\x1fzh-HK",
        "en\x85",
        "zh-HK\u2028",
        "zh-HK\u2029",
    ],
)
def test_normalize_ui_language_rejects_mismatched_script_qualifiers(bad: str) -> None:
    assert normalize_ui_language(bad, strict=False) == DEFAULT_UI_LANGUAGE
    with pytest.raises(ValueError):
        normalize_ui_language(bad, strict=True)


@pytest.mark.parametrize(
    ("lang", "forbidden_codes"),
    [
        ("en", ("(en)", "（en）")),
        ("zh-HK", ("(zh-HK)", "（zh-HK）")),
        ("yue", ("(yue)", "（yue）")),
        ("zh-CN", ("(zh-CN)", "（zh-CN）")),
    ],
)
def test_set_language_confirmation_hides_raw_language_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lang: PopupLanguage,
    forbidden_codes: tuple[str, ...],
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    res = dispatch_writer_tool("essay_system", {"action": "set_language", "ui_language": lang})
    assert res.is_error is False, res
    assert res.structured_content is not None
    assert res.structured_content["data"]["ui_language"] == lang
    summary = str(res.structured_content["summary"])
    for code in forbidden_codes:
        assert code not in summary, f"Raw code {code!r} leaked in {summary!r}"
    if lang == "zh-HK":
        assert "作文" not in summary
        assert "文章" in summary


def test_prompts_align_spoken_cantonese_vs_written_traditional_chinese() -> None:
    instructions = vnext_instructions()
    assert len(instructions.encode("utf-8")) < 6_000
    assert "yue" in instructions
    assert "zh-HK" in instructions
    assert "幫我 check 下份 draft" in instructions
    assert "睇下" in instructions
    assert "執下" in instructions
    assert "嘅" in instructions
    assert "啲" in instructions
    assert "唔" in instructions

    skill = prompt_text("vnext/antigravity_skill.md", "rules")
    assert "Translate structured tool output into plain English." not in skill
    assert "student's language" in skill
    assert "幫我 check 下份 draft" in skill
    assert "睇下" in skill
    assert "執下" in skill
    assert "嘅" in skill
    assert "啲" in skill
    assert "唔" in skill
    assert "formal written Traditional Chinese" in skill


def test_chat_fallback_preserves_full_roll_forward_and_reopen_summaries() -> None:
    rf_summary = (
        "Your finished essay (Version 1) is safely archived and won't be changed. "
        "Start Version 2 (URB7090-2) fresh at Stage 2 (Evidence and plan), keeping your "
        "brief, voice profile, research files, and provenance while clearing the old plan and draft?"
    )
    rf_pending = PendingAction(
        tx_id="tx-6677889900aabbcc",
        action="roll_forward",
        summary=rf_summary,
        diff_preview="Parent version: URB7090-1",
        base_ir_sha256="",
        payload={"kind": "roll_forward", "parent_num": 1, "child_num": 2, "fresh_start": True},
        created_at="2026-12-20T00:00:00+00:00",
    )
    rf_prompt = build_confirmation_prompt(rf_pending, None, ui_language="en")
    assert rf_summary in rf_prompt["message"]
    assert "clearing the old plan and draft?" in rf_prompt["message"]

    reopen_summary = (
        "URB7090 is archived. Confirm to reopen URB7090 and start Version 2 (URB7090-2) "
        "fresh at Stage 2 (Evidence and plan) — keeping your brief, voice profile, research "
        "files, and provenance while clearing the old plan and draft — and leaving Version 1 "
        "(URB7090-1) permanently archived."
    )
    reopen_pending = PendingAction(
        tx_id="tx-77889900aabbccdd",
        action="reopen_module_roll_forward",
        summary=reopen_summary,
        diff_preview="Module URB7090 is currently archived.",
        base_ir_sha256="",
        payload={
            "kind": "reopen_module_roll_forward",
            "module": "URB7090",
            "parent_num": 1,
            "child_num": 2,
            "fresh_start": True,
            "target_stage": 999,
        },
        created_at="2026-12-20T00:00:00+00:00",
    )
    reopen_prompt = build_confirmation_prompt(reopen_pending, None, ui_language="en")
    assert reopen_summary in reopen_prompt["message"]
    assert "permanently archived." in reopen_prompt["message"]

    reopen_hk = build_elicitation_request(reopen_pending, ui_language="zh-HK")
    assert "999" not in reopen_hk["params"]["message"]
    assert "999" not in reopen_hk["fallback"]["summary"]
    assert "階段 2" in reopen_hk["fallback"]["summary"]


def test_relocalize_and_unmatched_fallback_sanitize_safely() -> None:
    from essay_writer.mcp.popup_copy import (
        _format_delete_target,
        relocalize_approve_draft_body,
    )

    assert _format_delete_target("URB7090", "0", is_module=False) == "0"
    assert _format_delete_target("URB7090", "03", is_module=False) == "03"
    assert _format_delete_target("URB7090", "3", is_module=False) == "URB7090-3"
    assert _format_delete_target("URB7090", "URB7090-3", is_module=False) == "URB7090-3"

    # Huge visual count outside [0-9]{1,6} must not be parsed by _VISUALS_HEADER_RE.
    huge_res = relocalize_approve_draft_body(
        lang="zh-HK",
        summary="Custom summary",
        diff_preview="Visuals (1234567890):\n- Item",
    )
    assert huge_res is None

    # Unmatched non-English fallback sanitizes control/BiDi chars line-by-line.
    custom = PendingAction(
        tx_id="tx-889900aabbccddee",
        action="custom_action",
        summary="Custom\u202e\x07 summary",
        diff_preview="Line 1\u202e\nLine 2\x07",
        base_ir_sha256="",
        payload={"kind": "custom_action"},
        created_at="2026-12-20T00:00:00+00:00",
    )
    res_custom = build_elicitation_request(custom, ui_language="zh-HK")
    assert "\u202e" not in res_custom["fallback"]["summary"]
    assert "\x07" not in res_custom["fallback"]["summary"]
    assert "\u202e" not in res_custom["fallback"]["diff_preview"]
    assert "\x07" not in res_custom["fallback"]["diff_preview"]
    assert res_custom["fallback"]["diff_preview"] == "Line 1\nLine 2"
