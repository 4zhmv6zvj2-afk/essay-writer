"""Speed defaults: abstract dump cap, reasoning tiers, and suggested-answer prompt rule."""

from __future__ import annotations

from helpers import open_sequence
from test_prompt_budget import MAX_ASSEMBLED_TOKENS

from essay_writer.research.search import (
    MAX_SAVED_ABSTRACTS,
    _save_lookup_abstracts,
    _save_lookup_pdfs,
)
from essay_writer.server import INSTRUCTIONS
from essay_writer.stages.stage_llm import stage_rules_briefing
from essay_writer.tools import DOORS
from essay_writer.workspace.paths import module_code


def test_saved_abstracts_capped_at_20_in_rank_order_while_pdfs_uncapped(workspace) -> None:
    assert MAX_SAVED_ABSTRACTS == 20
    seq = open_sequence()
    module = module_code(seq)

    hits = [
        {
            "title": f"Paper {idx}",
            "authors": [f"Author {idx}"],
            "year": "2022",
            "doi": f"10.1000/abs-{idx}",
            "abstract": f"Abstract body for paper {idx}.",
        }
        for idx in range(1, 26)
    ]
    # Add a duplicate DOI for hit 1 and a hit whose PDF is already downloaded;
    # deduplication happens before the cap so 20 distinct non-PDF hits remain.
    pdf_doi = "10.1000/pdf-only"
    card = {
        "openalex": {
            "hits": [
                {
                    "title": "Already downloaded PDF",
                    "authors": ["PDF Author"],
                    "year": "2021",
                    "doi": pdf_doi,
                    "abstract": "Skipped because a PDF was saved.",
                },
                hits[0],
                {
                    "title": "Duplicate DOI hit",
                    "authors": ["Author 1"],
                    "year": "2022",
                    "doi": "10.1000/abs-1",
                    "abstract": "Duplicate DOI should collapse before the cap.",
                },
                *hits[1:],
            ]
        }
    }

    saved = _save_lookup_abstracts(seq, card, {pdf_doi})
    assert len(saved) == MAX_SAVED_ABSTRACTS
    assert [row["doi"] for row in saved] == [f"10.1000/abs-{idx}" for idx in range(1, 21)]
    written = sorted((workspace / "uploads" / module).glob("*.md"))
    assert len(written) == MAX_SAVED_ABSTRACTS

    pdf_hits = [
        {
            "title": f"Full PDF {idx}",
            "authors": [f"Writer {idx}"],
            "year": "2023",
            "doi": f"10.1000/pdf-{idx}",
        }
        for idx in range(1, 26)
    ]
    papers = [
        {
            "path": f"uploads/{module}/paper-{idx}.pdf",
            "doi": f"10.1000/pdf-{idx}",
        }
        for idx in range(1, 26)
    ]
    kept_pdfs = _save_lookup_pdfs({"openalex": {"hits": pdf_hits}}, papers)
    assert len(kept_pdfs) == 25


def test_recommended_choice_guidance_appears_once_under_prompt_budget() -> None:
    briefing = stage_rules_briefing()
    assert "(Recommended)" in briefing
    assert briefing.count("(Recommended)") == 1
    assert INSTRUCTIONS.count("(Recommended)") == 1

    doors = " ".join(door["description"] for door in DOORS)
    assembled = INSTRUCTIONS + "\n" + doors
    tokens = len(assembled) // 4
    assert tokens < MAX_ASSEMBLED_TOKENS, (tokens, MAX_ASSEMBLED_TOKENS)
