"""Voice and clarity on the shared stage row. Stable ids: AC1–AC7.

: Grok Bot stage_host_launch and Grok Build stage_launch both
read essay_writer.stage_llm.stage_settings. The plain-words bullet is that
shared row, so every stage 5–8 genre carries it. Prompt text only. No new
pass/fail in gates.py or validate.py.
"""

from pathlib import Path

from helpers import open_sequence

from essay_writer.prompt_loader import sections as prompt_sections
from essay_writer.specialists.writer import finish_first_draft
from essay_writer.stage_command import stage_launch
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_start import stage_host_launch
from essay_writer.student_voice import for_word, say, strip_word_labels
from essay_writer.writing_basics import basics_lines

_CRAFT = prompt_sections("craft/voice.md")
PLAIN_WORDS = _CRAFT["plain_words"]
STUDENT_VOICE = _CRAFT["student_voice"]
TEMPLATE_OPENERS = _CRAFT["template_openers"]

REPO = Path(__file__).resolve().parents[1]
HELPERS = REPO / "docs" / "academic-writing-helpers.md"
STAGES = ("5", "6", "7", "8")
GENRES = (None, "diary", "essay", "report")
OTHER_HELPERS = (
    "docs/essay-writing-helpers.md",
    "docs/report-writing-helpers.md",
    "docs/reflective-diary-helpers.md",
)


def _rules(command: list[str]) -> str:
    return command[command.index("--rules") + 1]


def test_plain_words_bullet_on_stages_5_to_8_and_the_diary():
    """AC1. Every stage 5–8 genre carries the filler, intensifier, and hedge bullet."""
    for stage in STAGES:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            assert PLAIN_WORDS in item["rules"]
            assert PLAIN_WORDS in item["prompt_overlay"]
            assert "invent-forbid" not in item["prompt_overlay"].casefold()
            assert "invent-forbid" not in item["rules"].casefold()
    assert PLAIN_WORDS in stage_settings("5", "diary")["rules"]
    assert PLAIN_WORDS in stage_settings("8", "diary")["rules"]
    # Stages that are not draft or edit paths keep their own row.
    for stage in ("1", "2", "3", "annotated-bibliography", "critical-review", "9", "10"):
        assert PLAIN_WORDS not in stage_settings(stage)["rules"]


def test_craft_source_and_launchers_carry_the_same_bullet():
    """AC2. The craft source, Grok Bot, and Grok Build read one bullet, not a second copy."""
    helpers = HELPERS.read_text(encoding="utf-8")
    craft = (REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md").read_text(
        encoding="utf-8"
    )
    assert craft.count(PLAIN_WORDS) == 1
    assert helpers.count(PLAIN_WORDS) == len(STAGES)
    for stage in STAGES:
        assert stage_settings(stage)["prompt_overlay"].count(PLAIN_WORDS) == 1
        for line in basics_lines(stage):
            assert line in helpers
    for stage in STAGES:
        shared = stage_settings(stage)
        build = stage_launch(stage)
        cursor = stage_host_launch(stage)
        assert build["settings"]["rules"] == shared["rules"]
        assert cursor["settings"]["rules"] == shared["rules"]
        assert PLAIN_WORDS in _rules(build["command"])
        assert PLAIN_WORDS in cursor["settings"]["rules"]


def test_ac3_bullet_names_the_three_classes_and_stays_prompt_only():
    """AC3. Filler, empty intensifiers, and stacked hedges are named. No similarity score, no gate."""
    for phrase in (
        "Cut words that do no work in the sentence.",
        "Empty intensifiers such as very, really, quite, and extremely",
        "significantly adds nothing when no figure follows it",
        "Filler phrases such as in order to, due to the fact that, and it is worth noting that",
        "Keep at most one hedge in a sentence.",
        "it could perhaps be argued that",
        "it may possibly be the case that",
        "A single hedge stays only when the writer means it.",
    ):
        assert phrase in PLAIN_WORDS
    gates = (REPO / "src" / "essay_writer" / "gates.py").read_text(encoding="utf-8")
    validate = (REPO / "src" / "essay_writer" / "validate.py").read_text(encoding="utf-8")
    assert "PLAIN_WORDS" not in gates
    assert "PLAIN_WORDS" not in validate
    assert "invent-forbid" not in PLAIN_WORDS.casefold()
    assert "%" not in PLAIN_WORDS
    for name in OTHER_HELPERS:
        text = (REPO / name).read_text(encoding="utf-8")
        assert PLAIN_WORDS not in text


def test_ac4_no_assistant_voice_bullet_on_stages_5_to_8_and_the_diary():
    """AC4. Every stage 5–8 genre tells the writer to speak as the student, not a tool."""
    craft = (REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md").read_text(
        encoding="utf-8"
    )
    assert craft.count(STUDENT_VOICE) == 1
    for stage in STAGES:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            assert STUDENT_VOICE in item["rules"]
            assert STUDENT_VOICE in item["prompt_overlay"]
            assert "invent-forbid" not in item["prompt_overlay"].casefold()
            assert "invent-forbid" not in item["rules"].casefold()
    for phrase in (
        "The draft is model-assisted; the student owns what they submit.",
        "Write as the student, not as the tool.",
        "Do not add a model self-reference or an apology for a model limit.",
    ):
        assert phrase in STUDENT_VOICE
    assert "invent-forbid" not in STUDENT_VOICE.casefold()


def test_ac5_model_self_reference_is_dropped_from_chat_and_word():
    """AC5. A model self-reference is caught in student text and cut from chat and Word."""
    leaky = "As an AI language model, I can only suggest a plan."
    assert say(leaky) == "I can only suggest a plan."
    assert for_word(leaky) == "I can only suggest a plan."
    assert strip_word_labels(leaky) == "I can only suggest a plan."
    assert say("I am an AI. I can only help with the draft.") == ("I can only help with the draft.")
    assert strip_word_labels("I'm an AI. This section needs one more source.") == (
        "This section needs one more source."
    )
    # The rule itself stays plain wording, and ordinary uses are untouched.
    assert say("As an assistant, I can help.") == "As an assistant, I can help."
    assert say("This is a model answer.") == "This is a model answer."
    refused = "That note uses a label that stays off the stage file. Use plain words."
    assert for_word(refused) == refused


def test_ac6_word_band_stretch_adds_no_padding_and_no_stock_opening(workspace):
    """AC6. A short draft keeps submitted sentences untouched with no padding or stock opening."""
    from essay_writer.word import word_manifest

    seq = open_sequence()
    used = (
        "This article presents the author's development of a year-long module on "
        "Africa in Greco-Roman literature and its receptions."
    )
    unused = (
        "It argues that the equivalence of curriculum diversification with "
        "decolonization can be pernicious in its tokenizing effects, and that a "
        "committed practice of decolonizing pedagogy cannot be limited to studying "
        "Africa in Greco-Roman texts."
    )
    for sentence in (used, unused, "Demand rose sharply in 2019."):
        finished = finish_first_draft(seq, sentence)
        assert finished["text"] == sentence
        assert "and also that" not in finished["text"]
        assert "gathered record" not in finished["text"].casefold()
        assert "The text notes that" not in finished["text"]
        pack = {
            "essay_id": seq,
            "title": "Voice",
            "referencing": "harvard",
            "conclusion": "open",
            "sections": [{"heading": "Analysis", "body": sentence}],
        }
        prepared, _report = word_manifest(seq, pack)
        assert prepared["sections"][0]["body"] == sentence


def test_ac7_template_openers_are_named_and_repeating_a_key_term_stays_allowed():
    """AC7. One paragraph opener, not a repeated one. Repeating a key term is not the rule."""
    craft = (REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md").read_text(
        encoding="utf-8"
    )
    assert craft.count(TEMPLATE_OPENERS) == 1
    for stage in STAGES:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            assert TEMPLATE_OPENERS in item["rules"]
            assert TEMPLATE_OPENERS in item["prompt_overlay"]
            assert "invent-forbid" not in item["prompt_overlay"].casefold()
    for phrase in (
        "Do not start more than one paragraph with the same words.",
        "In today's world",
        "Throughout history",
        "This essay will discuss",
        "Repeating a key term is not the same thing.",
    ):
        assert phrase in TEMPLATE_OPENERS
    assert "invent-forbid" not in TEMPLATE_OPENERS.casefold()
    accepted = "Tie sentences by repeating the key words"
    assert accepted in HELPERS.read_text(encoding="utf-8")
