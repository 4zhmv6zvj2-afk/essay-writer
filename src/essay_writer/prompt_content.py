"""Content loaded from the prompts bundle. No composition logic."""

from __future__ import annotations

from essay_writer.prompt_loader import bullets, sections
from essay_writer.prompt_loader import text as prompt_text

HIGHEST_BAND = prompt_text("craft/draft.md", "writer_highest_band")
FIRST_DRAFT_NOTE = prompt_text("craft/draft.md", "first_draft_note")
REVIEW_PROMPT = prompt_text("reviewer/review.md", "review_prompt")

_CRAFT = sections("craft/voice.md")

# The craft sections each writing stage renders. Stages 5 and 8 carry the full
# set; stages 6 and 7 carry the shared voice limits. The section bodies live in
# craft/voice.md, so editing that file changes the runtime rules.
CRAFT_SECTIONS: dict[str, tuple[str, ...]] = {
    "5": (
        "anti_glue",
        "voice_limit",
        "voice_ceiling",
        "dash_connectors",
        "plain_words",
        "template_openers",
        "staged_runup",
        "student_voice",
        "evidence_strength",
        "open_gap",
        "model_gap",
        "mark_table_lean",
        "craft_commitment",
        "craft_anchor",
        "craft_revise",
        "decorated_format",
        "craft_sources",
        "craft_refusal",
        "encourage_fact_rule",
        "content_check",
        "analytical_synthesis",
        "phrasebank_pointer",
    ),
    "6": (
        "anti_glue",
        "voice_limit",
        "dash_connectors",
        "plain_words",
        "template_openers",
        "staged_runup",
        "student_voice",
        "decorated_format",
        "encourage_fact_rule",
    ),
    "7": (
        "anti_glue",
        "voice_limit",
        "dash_connectors",
        "plain_words",
        "template_openers",
        "staged_runup",
        "student_voice",
        "decorated_format",
        "encourage_fact_rule",
    ),
    "8": (
        "anti_glue",
        "voice_limit",
        "voice_ceiling",
        "dash_connectors",
        "plain_words",
        "template_openers",
        "staged_runup",
        "student_voice",
        "evidence_strength",
        "open_gap",
        "model_gap",
        "mark_table_lean",
        "craft_commitment",
        "craft_anchor",
        "craft_revise",
        "decorated_format",
        "craft_sources",
        "craft_refusal",
        "encourage_fact_rule",
        "content_check",
        "analytical_synthesis",
        "edit_recheck",
    ),
}
CRAFT_BY_STAGE = {
    stage: tuple(_CRAFT[key] for key in keys) for stage, keys in CRAFT_SECTIONS.items()
}

_STAGE_FILES = {
    "1": "01.md",
    "2": "02.md",
    "3": "03.md",
    "annotated-bibliography": "annotated-bibliography.md",
    "critical-review": "critical-review.md",
    "5": "05.md",
    "6": "06.md",
    "7": "07.md",
    "8": "08.md",
    "9": "09.md",
    "10": "10.md",
}
SHARED_STAGES = frozenset(
    {
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "critical-review",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
    }
)


_STAGE_SECTIONS = {stage: sections(f"stages/{name}") for stage, name in _STAGE_FILES.items()}
CHECKLISTS = {stage: bullets(f"stages/{name}", "shared") for stage, name in _STAGE_FILES.items()}
STAGE_GOALS: dict[str, str] = {stage: block["goal"] for stage, block in _STAGE_SECTIONS.items()}
STAGE_STOPS: dict[str, str] = {
    stage: block["stop_and_ask_if"]
    for stage, block in _STAGE_SECTIONS.items()
    if "stop_and_ask_if" in block
}
STAGE_REPORTS: dict[str, str] = {stage: block["report"] for stage, block in _STAGE_SECTIONS.items()}
STAGE_BEFORE_YOU_START: dict[str, str] = {
    stage: block["before_you_start"]
    for stage, block in _STAGE_SECTIONS.items()
    if "before_you_start" in block
}
STAGE_OUT_OF_SCOPE: dict[str, str] = {
    stage: block["out_of_scope"]
    for stage, block in _STAGE_SECTIONS.items()
    if "out_of_scope" in block
}


def _genre_additions(genre: str, stage: str) -> tuple[str, ...]:
    try:
        return bullets(f"genres/{genre}.md", stage)
    except KeyError:
        return ()


GENRE_ADDITIONS = {
    (genre, stage): _genre_additions(genre, stage)
    for genre in ("essay", "report", "diary")
    for stage in SHARED_STAGES
}
_GENRE_SECTIONS = {genre: sections(f"genres/{genre}.md") for genre in ("essay", "report", "diary")}
GENRE_GOALS: dict[tuple[str, str], str] = {
    (genre, stage): _GENRE_SECTIONS[genre][f"{stage}_goal"]
    for genre in ("essay", "report", "diary")
    for stage in SHARED_STAGES
    if f"{stage}_goal" in _GENRE_SECTIONS[genre]
}
_SHARED = sections("chat/chat.md")
CHECKLIST_WALK: str = _SHARED["checklist_walk"]
STANDING_STOPS: str = _SHARED["standing_stops"]
STAGE7_AGENT = _SHARED["stage7_agent"]
SHARED_REVISIT = _SHARED["shared_revisit"]
REPORT_REVISIT = _SHARED["report_revisit"]
ESSAY_REVISIT = _SHARED["essay_revisit"]
DIARY_REVISIT = _SHARED["diary_revisit"]

# Non-craft rules that more than one stage file used to carry a copy of. They
# live once here and stage_llm renders the ones a stage needs. The plain-English
# gloss rule is already in CHECKLIST_WALK (chat/chat.md), which every
# stage overlay starts with, so it has no section here.
PRECEDENCE = _SHARED["precedence"]
SHARED_STAGE_SECTIONS: dict[str, str] = {
    "research_path": _SHARED["shared_research_path"],
    "word_safety": _SHARED["shared_word_safety"],
    "first_draft_rewrite": _SHARED["shared_first_draft_rewrite"],
}
# Each stage renders one definition of every rule it needs. A stage can render
# more than one shared section; precedence renders on every checklist stage.
SHARED_STAGE_RULES: dict[str, tuple[str, ...]] = {
    "annotated-bibliography": ("research_path",),
    "critical-review": ("research_path",),
    "6": ("word_safety",),
    "7": ("first_draft_rewrite",),
    "8": ("word_safety",),
    "9": ("first_draft_rewrite",),
}
SHARED_STAGE_LINES: dict[str, tuple[str, ...]] = {
    stage: tuple(SHARED_STAGE_SECTIONS[key] for key in keys)
    for stage, keys in SHARED_STAGE_RULES.items()
}

__all__ = [
    "CRAFT_SECTIONS",
    "CRAFT_BY_STAGE",
    "CHECKLISTS",
    "SHARED_STAGES",
    "GENRE_ADDITIONS",
    "CHECKLIST_WALK",
    "STAGE7_AGENT",
    "STANDING_STOPS",
    "STAGE_GOALS",
    "GENRE_GOALS",
    "STAGE_STOPS",
    "STAGE_REPORTS",
    "STAGE_BEFORE_YOU_START",
    "STAGE_OUT_OF_SCOPE",
    "SHARED_REVISIT",
    "REPORT_REVISIT",
    "ESSAY_REVISIT",
    "DIARY_REVISIT",
    "PRECEDENCE",
    "SHARED_STAGE_SECTIONS",
    "SHARED_STAGE_RULES",
    "SHARED_STAGE_LINES",
]
