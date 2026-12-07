"""Bare surnames in parentheses stay as written instead of gaining a source year."""

from __future__ import annotations

from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    open_sequence,
    pack,
    source,
    write_upload,
)

import essay_writer.textutil as textutil
from essay_writer.research import essay_research_summary
from essay_writer.textutil import prepare_word_citations
from essay_writer.validate import inspect_pack


def test_unused_align_and_prose_reader_are_removed_and_word_prep_remains():
    for name in (
        "align_in_text_cites",
        "cite_sightings",
        "citation_records",
        "citation_tokens",
        "in_text_forms",
        "token_allowed",
        "without_narrative_citations",
    ):
        assert not hasattr(textutil, name), name
    for name in (
        "prepare_word_citations",
        "_strip_counted_citations",
    ):
        assert hasattr(textutil, name), name


def test_prepare_word_citations_and_validate_keep_bare_surname_unchanged(workspace):
    write_upload(workspace)
    seq = open_sequence()
    saved_source = source()
    saved_source["short_id"] = "S3"
    draft = essay_research_summary(seq, TOPIC, "preview", [saved_source])
    assert draft["ok"] is True, draft
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [saved_source],
        previewFingerprint=card_digest_for(seq, "essay.research.summary"),
    )
    assert confirmed["ok"] is True, confirmed

    body = "See (Smith), (Smith, 2020), and [@S3]."
    _sources, sections = prepare_word_citations(
        seq,
        [saved_source],
        [{"heading": "Findings", "body": body}],
    )
    assert sections[0]["body"] == body

    candidate = pack(seq)
    candidate["sources"] = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{ESSAY}/smith.md",
            "author": "Smith",
            "quote": saved_source["quote"],
        }
    ]
    candidate["sections"] = [
        {"heading": "Findings", "body": "See (Smith). Also see (Smith, 2020)."}
    ]
    report = inspect_pack(seq, candidate)
    assert report["sections"][0]["body"] == "See (Smith). Also see (Smith, 2020)."
