from pathlib import Path

from helpers import (
    CLARIFY_OPEN,
    TOPIC,
    card_digest_for,
    marker_pack,
    open_sequence,
    pack,
    report_sections,
    source,
    write_upload,
)

from essay_writer.research import essay_research_full, essay_research_summary
from essay_writer.validate import essay_pack_validate


def _confirm_summary(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay.research.summary"),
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
        previewFingerprint=card_digest_for(seq, "essay.research.full"),
    )
    return seq


def test_noted_without_supporting_excerpt_is_refused(workspace):
    seq = _confirm_summary(workspace)
    unsupported = marker_pack(
        sections=report_sections(
            "Flows will keep rising [@S1].",
            "The named supply chain is in scope [@S1].",
            "Flows will keep rising through the chain [@S1].",
            "I am 95% sure flows will keep rising [@S1].",
        ),
        conclusion="noted",
    )
    result = essay_pack_validate(seq, unsupported, "preview")
    assert result["passed"] is False
    assert any(item["code"] == "conclusion" for item in result["blockers"])


def test_same_pack_with_open_is_allowed(workspace):
    seq = _confirm_summary(workspace)
    open_pack = pack(
        sections=report_sections(
            "Flows will keep rising (Smith, 2020).",
            "The named supply chain is in scope (Smith, 2020).",
            "Flows will keep rising through the chain (Smith, 2020).",
            "I am 95% sure flows will keep rising (Smith, 2020).",
        ),
        conclusion="open",
    )
    result = essay_pack_validate(seq, open_pack, "preview")
    assert result["passed"] is True
    assert any(item["code"] == "conclusion" for item in result["notes"])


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


def test_guidance_left_open_blocks_noted(workspace):
    seq = _confirm_full(workspace)
    refused = essay_pack_validate(seq, pack(), "preview")
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"

    result = essay_pack_validate(seq, _marker_pack(), "preview")
    assert result["ok"] is True, result
    assert result["passed"] is False
    assert any("left open" in item["reason"] for item in result["blockers"])


def test_marker_pack_noted_conclusion_checks_excerpt_support(workspace):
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

    unsupported = essay_pack_validate(
        seq,
        _marker_pack(
            sections=report_sections(
                "Flows will keep rising [@S1].",
                "The named supply chain is in scope [@S1].",
                "Flows will keep rising through the chain [@S1].",
                "I am 95% sure flows will keep rising [@S1].",
            ),
            conclusion="noted",
        ),
        "preview",
    )
    assert unsupported["passed"] is False
    assert any(item["code"] == "conclusion" for item in unsupported["blockers"])


def test_formed_view_must_be_in_body(workspace):
    seq = _confirm_summary(workspace)
    body = pack(
        conclusion="open",
        formed_views=[
            {
                "sentence": "The Strait handles a large share of flows (Smith, 2020).",
                "source_id": "src-1",
                "quote": "The Strait handles a large share of flows.",
            }
        ],
    )
    ok = essay_pack_validate(seq, body, "preview")
    assert ok["passed"] is True
    assert any(item["code"] == "formed-view" for item in ok["notes"])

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
    refused = essay_pack_validate(seq, invented, "preview")
    assert refused["passed"] is False
    assert any("not already in the body" in item["reason"] for item in refused["blockers"])


def test_validate_does_not_flip_open_to_noted(workspace):
    seq = _confirm_summary(workspace)
    open_pack = pack(conclusion="open")
    result = essay_pack_validate(seq, open_pack, "preview")
    assert result["passed"] is True
    assert open_pack["conclusion"] == "open"


def test_memo_note_strips_firm_close_rules():
    text = Path("docs/memo-how-it-works-note.md").read_text(encoding="utf-8")
    lowered = text.casefold()
    assert "afrc" not in lowered
    assert "official accounting" not in lowered
    assert (
        "clarify enough is not evidence enough" in lowered
        or "enough to start is not enough" in lowered
    )
