"""Four-heading stage handoffs and single-source standing stops."""

from __future__ import annotations

from pathlib import Path

from essay_writer.prompt_content import (
    GENRE_GOALS,
    PRECEDENCE,
    STAGE_BEFORE_YOU_START,
    STAGE_GOALS,
    STAGE_OUT_OF_SCOPE,
    STAGE_REPORTS,
    STAGE_STOPS,
    STANDING_STOPS,
)
from essay_writer.prompt_loader import raw
from essay_writer.specialists.grok_bot import CHECKLIST_WALK
from essay_writer.specialists.reviewer import REVIEW_PROMPT
from essay_writer.stage_command import stage_launch
from essay_writer.stage_llm import (
    STAGE_KEYS,
    stage_rules_briefing,
    stage_settings,
    stage_title,
)
from essay_writer.stage_start import stage_host_launch
from essay_writer.writing_basics import STAGE_ORDER

REPO = Path(__file__).resolve().parents[1]
GENRES = (None, "essay", "report", "diary")
HANDOFF_HEADINGS = (
    "Before you start",
    "Goal",
    "Method",
    "Done means",
    "Out of scope",
    "Stop and ask if",
    "Report",
)
HEADING_SET = frozenset(HANDOFF_HEADINGS)
BANNED_TERMS = (
    "pytest",
    "pull request",
    "git branch",
    "official proof",
    "failing test",
    "invent-forbid",
)


def _headings_in(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() in HEADING_SET]


def _expected_headings(stage: str, *, for_briefing: bool = False) -> list[str]:
    headings: list[str] = []
    if stage in {"critical-review", "5"}:
        headings.append("Before you start")
    headings.append("Goal")
    if for_briefing:
        if stage in {"5", "8"}:
            headings.append("Method")
    elif stage in {"5", "6", "7", "8"}:
        headings.append("Method")
    headings.append("Done means")
    if stage == "6":
        headings.append("Out of scope")
    headings.extend(["Stop and ask if", "Report"])
    return headings


def test_standing_stops_and_stage_sections_have_single_canonical_source() -> None:
    chat_raw = raw("chat/chat.md")
    assert chat_raw.count("## standing_stops") == 1
    assert chat_raw.count(STANDING_STOPS) == 1
    assert set(STAGE_GOALS) == set(STAGE_ORDER)
    assert set(STAGE_REPORTS) == set(STAGE_ORDER)
    assert set(STAGE_STOPS) == set(STAGE_ORDER)
    assert set(STAGE_BEFORE_YOU_START) == {"critical-review", "5"}
    assert set(STAGE_OUT_OF_SCOPE) == {"6"}
    assert GENRE_GOALS


def test_every_checklist_stage_renders_expected_headings_across_genres() -> None:
    for stage in STAGE_ORDER:
        expected = _expected_headings(stage)
        for genre in GENRES:
            item = stage_settings(stage, genre)
            overlay = item["prompt_overlay"]
            rules = item["rules"]
            assert overlay.startswith(CHECKLIST_WALK), (stage, genre)
            assert PRECEDENCE in overlay, (stage, genre)
            assert _headings_in(overlay) == expected, (stage, genre)
            assert _headings_in(rules) == expected, (stage, genre)
            expected_goal = GENRE_GOALS.get((genre, stage)) if genre else None
            goal_text = expected_goal or STAGE_GOALS[stage]
            assert goal_text in overlay, (stage, genre)
            assert overlay.count(STANDING_STOPS) == 1, (stage, genre)
            assert STAGE_STOPS[stage] in overlay, (stage, genre)
            assert STAGE_REPORTS[stage] in overlay, (stage, genre)


def test_independent_review_groups_verbatim_rules_under_five_headings() -> None:
    assert _headings_in(REVIEW_PROMPT) == [
        "Goal",
        "Done means",
        "Out of scope",
        "Stop and ask if",
        "Report",
    ]
    assert "## " not in REVIEW_PROMPT
    assert stage_settings("eqr")["prompt_overlay"] == REVIEW_PROMPT
    for sentence in (
        "You are reviewing one essay sequence. You are not the writer.",
        "Stage 6 answers only whether the draft answers the assignment question.",
        "Do not draft the essay and do not gather sources.",
        "Do not invent sources in the review note.",
        "The findings note opens with Overall judgement:",
    ):
        assert sentence in REVIEW_PROMPT


def test_stage_rules_briefing_hoists_standing_stops_once_and_keeps_headings() -> None:
    briefing = stage_rules_briefing()
    assert f"Standing stops for every stage:\n{STANDING_STOPS}" in briefing
    assert briefing.count(STANDING_STOPS) == 1
    for index, stage in enumerate(STAGE_ORDER):
        title = stage_title(stage)
        marker = f"Rules for {title}. Apply every line."
        start = briefing.index(marker) + len(marker)
        if index + 1 < len(STAGE_ORDER):
            next_title = stage_title(STAGE_ORDER[index + 1])
            end = briefing.index(f"{next_title}. Tracking file:")
        else:
            end = briefing.index("Independent review. Apply these rules.")
        section = briefing[start:end]
        assert _headings_in(section) == _expected_headings(stage, for_briefing=True), stage


def test_prompts_have_no_coding_terms_and_launchers_share_stage_settings() -> None:
    briefing = stage_rules_briefing()
    texts = [briefing, REVIEW_PROMPT]
    for stage in STAGE_ORDER:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            texts.extend([item["prompt_overlay"], item["rules"]])
    for body in texts:
        folded = body.casefold()
        for banned in BANNED_TERMS:
            assert banned not in folded, banned
    for stage in STAGE_KEYS:
        item = stage_settings(stage)
        assert stage_launch(stage)["settings"] == item
        assert stage_host_launch(stage)["settings"] == item
