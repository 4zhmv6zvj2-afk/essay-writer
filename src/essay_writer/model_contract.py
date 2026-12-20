"""Typed boundary for the high-risk model payloads.

A payload is parsed into a dataclass before a door uses it. A bad payload
is a ``ContractRefusal``. The door either returns that sentence or falls
back to the documented safe value. ``essay_search`` does not speak a refused
``smallerQuestions`` list. It keeps the confirmed question.
``document_title`` does not speak a refused Word title. It uses the spare
title ``Essay``. Prose quality is not scored. Lower-risk payloads stay
documented as safe unvalidated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

# Spoken by essay_search.
MISSING_QUESTION = "Name the essay question. An empty question is not searched."

SEARCH_OPERATOR_RE = re.compile(r"site:|filetype:|(?<![A-Za-z])(?:AND|OR|NOT)(?![A-Za-z])")
_QUESTION_FIELDS = frozenset({"question"})
_SMALLER_FIELDS = frozenset({"questions", "question"})

Code = Literal["missing", "malformed", "extra", "contradictory"]


@dataclass(frozen=True)
class ContractRefusal:
    """One refusal vocabulary. ``reason`` is the parser sentence.

    A door speaks it, or falls back and leaves it unspoken.
    """

    code: Code
    reason: str


def _refuse(code: Code, part: str) -> ContractRefusal:
    """Build one parser sentence.

    The sentences for ``smaller questions`` and ``Word title`` are covered
    by ``tests/test_model_contract.py``. Those two doors do not speak them.
    """
    if code == "missing":
        reason = f"The {part} is missing. Nothing was saved."
    elif code == "malformed":
        reason = f"The {part} is not in the shape this step expects. Nothing was saved."
    elif code == "extra":
        reason = f"The {part} has a field this step does not use. Nothing was saved."
    else:
        reason = f"The {part} disagrees with itself. Nothing was saved."
    return ContractRefusal(code, reason)


@dataclass(frozen=True)
class ConfirmedQuestion:
    text: str


@dataclass(frozen=True)
class SmallerQuestions:
    questions: tuple[str, ...]


@dataclass(frozen=True)
class WordTitle:
    text: str


def parse_confirmed_question(
    value: object,
    *,
    required: bool = True,
) -> ConfirmedQuestion | ContractRefusal:
    """A confirmed question is one ordinary-language string."""
    if isinstance(value, dict):
        extra = set(value) - _QUESTION_FIELDS
        if extra:
            return _refuse("extra", "confirmed question")
        if "question" not in value:
            return _refuse("missing", "confirmed question")
        value = value.get("question")
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            return ContractRefusal("missing", MISSING_QUESTION)
        return ConfirmedQuestion("")
    if not isinstance(value, str):
        return _refuse("malformed", "confirmed question")
    text = value.strip()
    if SEARCH_OPERATOR_RE.search(text):
        return _refuse("contradictory", "confirmed question")
    return ConfirmedQuestion(text)


def parse_smaller_questions(
    value: object,
    confirmed: str = "",
) -> SmallerQuestions | ContractRefusal:
    """The dig list is strings. A bad shape is not passed to the gather.

    ``essay_search`` drops this refusal and keeps the confirmed question.
    """
    if value is None:
        return SmallerQuestions(())
    if isinstance(value, dict):
        extra = set(value) - _SMALLER_FIELDS
        if extra:
            return _refuse("extra", "smaller questions")
        stated = value.get("question")
        if isinstance(stated, str) and confirmed.strip() and stated.strip() != confirmed.strip():
            return _refuse("contradictory", "smaller questions")
        if "questions" not in value:
            return _refuse("missing", "smaller questions")
        value = value.get("questions")
    if not isinstance(value, list):
        return _refuse("malformed", "smaller questions")
    if any(not isinstance(item, str) for item in value):
        return _refuse("malformed", "smaller questions")
    return SmallerQuestions(tuple(value))


def parse_word_title(
    value: object,
    opening: str = "",
    *,
    limit: int = 255,
) -> WordTitle | ContractRefusal:
    """A Word document title is a short string, and it is not the opening paragraph.

    ``document_title`` drops this refusal and uses the spare title ``Essay``.
    """
    if isinstance(value, dict):
        extra = set(value) - {"title"}
        if extra:
            return _refuse("extra", "Word title")
        if "title" not in value:
            return _refuse("missing", "Word title")
        value = value.get("title")
    if value is None or (isinstance(value, str) and not value.strip()):
        return _refuse("missing", "Word title")
    if not isinstance(value, str):
        return _refuse("malformed", "Word title")
    text = value.strip()
    if len(text) > limit:
        return _refuse("malformed", "Word title")
    if opening.strip() and text == opening.strip():
        return _refuse("contradictory", "Word title")
    return WordTitle(text)
