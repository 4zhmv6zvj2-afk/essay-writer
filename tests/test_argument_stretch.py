"""Submitted sentences keep their exact modals, negations, and strength words."""

import re

from helpers import open_sequence

import essay_writer.specialists.writer as writer
from essay_writer.specialists.writer import finish_first_draft
from essay_writer.word.word import word_manifest

MODALS = ("can", "cannot", "could", "may", "might", "must", "ought", "should", "would")
STRENGTH = (
    "prove",
    "proves",
    "proved",
    "definitely",
    "certainly",
    "undoubtedly",
    "always",
    "never",
)
PROBES = (
    "The intervention can be pernicious in its effects.",
    "The practice cannot be limited to one module.",
    "The programme should involve serious engagement.",
    "A second reading might explain the gap.",
    "It may prove difficult to separate the two claims.",
    "The report does not support a single cause.",
)


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z'-]+", text.casefold())


def _modals(text: str) -> list[str]:
    return [word for word in _words(text) if word in MODALS]


def _strength(text: str) -> list[str]:
    return [word for word in _words(text) if word in STRENGTH]


def test_submitted_sentences_keep_the_same_modals(workspace):
    """AC1. Stage 5 save and word_manifest keep every modal word verbatim."""
    seq = open_sequence()
    body = " ".join(PROBES)
    finished = finish_first_draft(seq, body)
    assert finished["text"] == body
    assert _modals(finished["text"]) == _modals(body)
    pack = {
        "essay_id": seq,
        "title": "Claims",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": [{"heading": "Analysis", "body": body}],
    }
    prepared, _report = word_manifest(seq, pack)
    kept = prepared["sections"][0]["body"]
    assert kept == body
    assert _modals(kept) == _modals(body)


def test_submitted_sentences_add_no_strength_and_keep_negations(workspace):
    """AC2. Stage 5 save and word_manifest add no strength word and keep every negation."""
    seq = open_sequence()
    body = " ".join(PROBES)
    finished = finish_first_draft(seq, body)
    assert _strength(finished["text"]) == _strength(body)
    assert _words(finished["text"]).count("not") == _words(body).count("not")
    pack = {
        "essay_id": seq,
        "title": "Claims",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": [{"heading": "Analysis", "body": body}],
    }
    prepared, _report = word_manifest(seq, pack)
    kept = prepared["sections"][0]["body"]
    assert _strength(kept) == _strength(body)
    assert _words(kept).count("not") == _words(body).count("not")


def test_ac3_stretch_rewrite_helpers_are_gone_from_writer():
    """AC3. The stretch rewrite helpers are gone from writer."""
    assert not hasattr(writer, "_REWRITE")
    assert not hasattr(writer, "_rewrite_supported")
    assert not hasattr(writer, "recover_short_word_band")
