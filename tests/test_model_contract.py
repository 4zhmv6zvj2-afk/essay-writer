"""Each high-risk payload refuses a malformed, missing, extra, or contradictory shape."""

from __future__ import annotations

from essay_writer.model_contract import (
    MISSING_QUESTION,
    ContractRefusal,
    parse_confirmed_question,
    parse_smaller_questions,
    parse_word_title,
)

QUESTION = "How do ports shape coastal trade?"


def _refusal(parsed: object, code: str) -> ContractRefusal:
    assert isinstance(parsed, ContractRefusal)
    assert parsed.code == code
    assert parsed.reason
    return parsed


def test_confirmed_question_refuses_each_bad_shape() -> None:
    assert parse_confirmed_question(QUESTION).text == QUESTION
    missing = _refusal(parse_confirmed_question("  "), "missing")
    assert missing.reason == MISSING_QUESTION
    malformed = _refusal(parse_confirmed_question(12), "malformed")
    assert "confirmed question" in malformed.reason
    extra = _refusal(parse_confirmed_question({"question": QUESTION, "also": True}), "extra")
    assert "confirmed question" in extra.reason
    contradictory = _refusal(
        parse_confirmed_question(f"site:example.org {QUESTION}"), "contradictory"
    )
    assert "confirmed question" in contradictory.reason


def test_smaller_questions_refuse_each_bad_shape() -> None:
    assert parse_smaller_questions(None).questions == ()
    assert parse_smaller_questions(["What do harbours export?"], QUESTION).questions == (
        "What do harbours export?",
    )
    missing = _refusal(parse_smaller_questions({"question": QUESTION}), "missing")
    assert "smaller questions" in missing.reason
    malformed = _refusal(parse_smaller_questions(["What do harbours export?", 3]), "malformed")
    assert "smaller questions" in malformed.reason
    extra = _refusal(
        parse_smaller_questions({"questions": ["What do harbours export?"], "also": 1}), "extra"
    )
    assert "smaller questions" in extra.reason
    contradictory = _refusal(
        parse_smaller_questions(
            {"questions": ["What do harbours export?"], "question": "How do tides work?"},
            QUESTION,
        ),
        "contradictory",
    )
    assert "smaller questions" in contradictory.reason


def test_word_title_refuses_each_bad_shape() -> None:
    assert parse_word_title("Coastal trade").text == "Coastal trade"
    missing = _refusal(parse_word_title("  "), "missing")
    assert "Word title" in missing.reason
    malformed = _refusal(parse_word_title("C" * 256), "malformed")
    assert "Word title" in malformed.reason
    extra = _refusal(parse_word_title({"title": "Coastal trade", "opening": "Ports."}), "extra")
    assert "Word title" in extra.reason
    contradictory = _refusal(
        parse_word_title("Ports shape coastal trade.", "Ports shape coastal trade."),
        "contradictory",
    )
    assert "Word title" in contradictory.reason
