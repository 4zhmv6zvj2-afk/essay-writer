from pathlib import Path

from helpers import (
    CLARIFY_OPEN,
    ESSAY,
    TOPIC,
    card_digest_for,
    marker_pack,
    open_sequence,
    pack,
    report_sections,
    source,
    write_upload,
)

from essay_writer.brief.diary import CoverFieldRow, conclusion_chat_line, print_cover_row
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.word.gates import essay_gates
from essay_writer.word.validate import essay_pack_validate


def _confirm_summary(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    return seq


def _confirm_full(workspace, clarify=CLARIFY_OPEN):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_full(seq, TOPIC, "preview", [source()], clarify_context=clarify)
    essay_research_full(
        seq,
        TOPIC,
        "save",
        [source()],
        clarify_context=clarify,
        previewFingerprint=card_digest_for(seq, "essay_research_full"),
    )
    return seq


def test_draft_without_conclusion_passes_ten_gates(workspace):
    seq = _confirm_summary(workspace)
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Discuss the corridor.\n", encoding="utf-8")
    draft = marker_pack()
    del draft["conclusion"]
    report = essay_gates(seq, draft)
    names = [item["name"] for item in report["gates"]]
    assert names == [
        "brief",
        "module",
        "question",
        "genre",
        "gathered-sources",
        "body",
        "citations",
        "word-band",
        "references",
        "identity",
    ]
    assert [item["gate"] for item in report["gates"]] == list(range(1, 11))
    assert "conclusion" not in names
    by_name = {item["name"]: item for item in report["gates"]}
    assert by_name["identity"]["passed"] is True
    assert report["passed"] is True


def test_validate_does_not_require_or_check_conclusion(workspace):
    seq = _confirm_summary(workspace)

    no_conclusion = marker_pack()
    del no_conclusion["conclusion"]
    no_conclusion_result = essay_pack_validate(seq, no_conclusion, "preview")
    assert no_conclusion_result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in no_conclusion_result["blockers"])
    assert not any(item["code"] == "conclusion" for item in no_conclusion_result["notes"])

    unsupported_noted = marker_pack(
        sections=report_sections(
            "Flows will keep rising [@S1].",
            "The named supply chain is in scope [@S1].",
            "Flows will keep rising through the chain [@S1].",
            "I am 95% sure flows will keep rising [@S1].",
        ),
        conclusion="noted",
    )
    noted_result = essay_pack_validate(seq, unsupported_noted, "preview")
    assert noted_result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in noted_result["blockers"])

    open_pack = pack(
        sections=report_sections(
            "Flows will keep rising (Smith, 2020).",
            "The named supply chain is in scope (Smith, 2020).",
            "Flows will keep rising through the chain (Smith, 2020).",
            "I am 95% sure flows will keep rising (Smith, 2020).",
        ),
        conclusion="open",
    )
    open_result = essay_pack_validate(seq, open_pack, "preview")
    assert open_result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in open_result["notes"])

    other_pack = marker_pack(conclusion="draft")
    other_result = essay_pack_validate(seq, other_pack, "preview")
    assert other_result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in other_result["blockers"])


def _marker_pack(**overrides):
    cite = "[@S1]"
    defaults = {
        "sections": report_sections(
            f"The corridor depends on a narrow strait {cite}.",
            f"One named supply chain on the corridor is in scope for this report {cite}.",
            f"The Strait handles a large share of flows through that chain {cite}.",
            f"The Strait handles a large share of flows {cite}.",
        ),
    }
    defaults.update(overrides)
    return pack(**defaults)


def test_guidance_left_open_does_not_block_noted(workspace):
    seq = _confirm_full(workspace)
    refused = essay_pack_validate(seq, pack(), "preview")
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"

    result = essay_pack_validate(seq, _marker_pack(), "preview")
    assert result["ok"] is True, result
    assert result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in result["blockers"])


def test_marker_pack_keeps_citation_and_page_checks(workspace):
    clarify = {
        "objective": "Measure corridor constraint.",
        "background": "Flows pass through a narrow strait.",
        "issues": "Chokepoint capacity.",
        "guidance": "Compare flows carefully.",
    }
    seq = _confirm_full(workspace, clarify=clarify)
    supported = essay_pack_validate(
        seq,
        _marker_pack(
            sections=report_sections(
                "The corridor depends on a narrow strait [@S1].",
                "One named supply chain on the corridor is in scope for this report [@S1].",
                "The Strait handles a large share of flows through that chain [@S1].",
                "The Strait handles a large share of flows [@S1].",
            ),
            conclusion="noted",
        ),
        "preview",
    )
    assert supported["ok"] is True, supported
    assert supported["passed"] is True, supported
    assert not any(item["code"] == "unused-source" for item in supported["notes"])
    assert not any(item["code"] == "not-in-sources" for item in supported["blockers"])

    unprinted_page = essay_pack_validate(
        seq,
        _marker_pack(
            sections=report_sections(
                "The corridor depends on a narrow strait [@S1, p. 2].",
                "One named supply chain on the corridor is in scope for this report [@S1].",
                "The Strait handles a large share of flows through that chain [@S1].",
                "The Strait handles a large share of flows [@S1].",
            ),
            conclusion="noted",
        ),
        "preview",
    )
    assert unprinted_page["ok"] is False
    assert unprinted_page["refused"] == "not-in-sources"
    assert "not printed in the opened file" in unprinted_page["reason"]


def test_formed_views_are_ignored(workspace):
    seq = _confirm_summary(workspace)
    invented = pack(
        conclusion="open",
        formed_views=[
            {
                "sentence": "A sentence that was never drafted.",
                "source_id": "src-1",
                "quote": "The Strait handles a large share of flows.",
            }
        ],
    )
    invented_result = essay_pack_validate(seq, invented, "preview")
    assert invented_result["passed"] is True
    assert not any(item["code"] == "formed-view" for item in invented_result["notes"])
    assert not any(item["code"] == "conclusion" for item in invented_result["blockers"])

    malformed_list = pack(formed_views=["bad"])
    list_result = essay_pack_validate(seq, malformed_list, "preview")
    assert list_result["passed"] is True
    assert list_result["blockers"] == []

    malformed_scalar = pack(formed_views="bad")
    scalar_result = essay_pack_validate(seq, malformed_scalar, "preview")
    assert scalar_result["passed"] is True
    assert scalar_result["blockers"] == []


def test_research_previews_have_no_conclusion_choices(workspace):
    write_upload(workspace)
    seq = open_sequence()
    summary = essay_research_summary(seq, TOPIC, "preview", [source()])
    assert "conclusion_choices" not in summary
    full = essay_research_full(seq, TOPIC, "preview", [source()], clarify_context=CLARIFY_OPEN)
    assert "conclusion_choices" not in full


def test_conclusion_chat_and_cover_helpers_omit_noted_and_open():
    assert conclusion_chat_line({"conclusion": "noted"}) == ""
    assert conclusion_chat_line({"conclusion": "open"}) == ""
    assert conclusion_chat_line({}) == ""
    assert (
        print_cover_row(
            CoverFieldRow(label="Conclusion", value="", kind="house", key="conclusion_noted")
        )
        != "Conclusion: noted"
    )
    assert (
        print_cover_row(
            CoverFieldRow(label="Conclusion", value="", kind="house", key="conclusion_open")
        )
        != "Conclusion: open — not a settled finding"
    )


def test_memo_note_strips_firm_close_rules():
    text = Path("docs/memo-how-it-works-note.md").read_text(encoding="utf-8")
    lowered = text.casefold()
    assert "afrc" not in lowered
    assert "official accounting" not in lowered
    assert (
        "clarify enough is not evidence enough" in lowered
        or "enough to start is not enough" in lowered
    )
    assert "noted versus open" not in lowered
    assert "formed_views" not in lowered
    assert "formed view" not in lowered
    assert "marks the draft" not in lowered
