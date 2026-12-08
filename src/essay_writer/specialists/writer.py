"""Writer specialist.

Draft and Word enter here. The bytes are still written by essay_writer.word.
accept_draft is the only draft-accept check. When a mark scheme is present,
the draft aims at the highest band. That rule is HIGHEST_BAND, applied by
assignment_gate. A word band stated on the mark scheme wins over the brief,
and either document wins over a pack budget. Body text is left-aligned unless
the brief or mark scheme says justified. The first-draft rule text lives here
so stage prompts do not keep a second copy.
"""

from __future__ import annotations

import re
from typing import Any

from essay_writer import textutil as essay_textutil
from essay_writer.assignment_gate import (
    assignment_gate,
    assignment_requirements,
    mark_scheme_text,
)
from essay_writer.confirm import refuse
from essay_writer.diary import layout_for
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.textutil import count_words

HIGHEST_BAND = prompt_text("craft/draft.md", "writer_highest_band")

FIRST_DRAFT_NOTE = prompt_text("craft/draft.md", "first_draft_note")

_JUSTIFIED = re.compile(r"(?im)^[ \t]*(?:alignment|body alignment|body)\s*:\s*justif")
_LEFT = re.compile(r"(?im)^[ \t]*(?:alignment|body alignment|body)\s*:\s*left\b")


def _stated_alignment(text: str) -> str | None:
    if not text:
        return None
    if _JUSTIFIED.search(text):
        return "justify"
    if _LEFT.search(text):
        return "left"
    return None


def body_is_justified(essay_id: str) -> bool:
    """Left is the house default. A stated alignment on the mark scheme wins, then the brief."""

    scheme = _stated_alignment(mark_scheme_text(essay_id))
    if scheme == "justify":
        return True
    if scheme == "left":
        return False

    if layout_for(essay_id).get("justify") is True:
        return True
    return _stated_alignment(essay_textutil.module_brief_text(essay_id)) == "justify"


def document_word_band(essay_id: str) -> dict[str, Any]:
    """Word band the documents state. The mark scheme wins. Nothing is invented."""
    band = assignment_requirements(essay_id).get("word_band")
    return dict(band) if isinstance(band, dict) else {}


def _draft_exclude_citations(essay_id: str) -> bool:
    req_exclude = assignment_requirements(essay_id).get("exclude_in_text_citations")
    if isinstance(req_exclude, bool):
        return req_exclude
    band = document_word_band(essay_id)
    if isinstance(band, dict) and "exclude_in_text_citations" in band:
        return bool(band["exclude_in_text_citations"])
    return False


def exact_draft_word_count(essay_id: str, text: str) -> int:
    """Exact word count for a draft, counting markers as their rendered citations."""
    from essay_writer.draft_record import (
        count_record_words,
        record_from_pack,
        resolve_saved_sources,
    )
    from essay_writer.writer_markers import has_markers

    body = text or ""
    exclude = _draft_exclude_citations(essay_id)
    if has_markers(body):
        saved_sources = resolve_saved_sources(essay_id, None)
        record = record_from_pack(None, body)
        return count_record_words(record, saved_sources, exclude_citations=exclude)
    return count_words(body, exclude_citations=exclude)


def draft_word_count(essay_id: str, text: str) -> int | None:
    """Word count of a first draft when the brief states a word band."""
    from essay_writer.rewrite_baseline import band_edges

    band = document_word_band(essay_id)
    low, high = band_edges(band)
    if low is None or high is None:
        return None
    return exact_draft_word_count(essay_id, text)


def first_draft_below_minimum(essay_id: str, text: str) -> dict[str, Any] | None:
    """Fail a first draft that would be saved or shown below the brief's minimum.

    Both ends of the band count as inside. A draft with no stated band is left alone.
    """
    from essay_writer.rewrite_baseline import band_edges

    band = document_word_band(essay_id)
    low, high = band_edges(band)
    if low is None or high is None:
        return None
    counted = exact_draft_word_count(essay_id, text)
    if counted >= low:
        return None
    return refuse(
        "word-band",
        (
            f"This first draft is {counted} words. "
            f"The brief asks for {low}–{high}. "
            "It is not the finished first draft."
        ),
        counted=counted,
        minimum=low,
        maximum=high,
    )


_LOWER_LEAD = frozenset({"e.g", "i.e", "etc", "cf", "vs"})
_BARE_VERBS = frozenset(
    {
        "add",
        "adds",
        "argue",
        "argues",
        "compare",
        "compares",
        "describe",
        "describes",
        "explain",
        "explains",
        "find",
        "finds",
        "give",
        "gives",
        "report",
        "reports",
        "say",
        "says",
        "show",
        "shows",
        "suggest",
        "suggests",
        "tie",
        "ties",
        "treat",
        "treats",
        "write",
        "writes",
        "review",
        "reviews",
        "count",
        "counts",
        "is",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
    }
)
# A prepositional opening left in front of a verb whose subject was the author.
_PREP_BARE = re.compile(
    r"(?im)^[ \t]*(?:for|in|on|at|after|before|during|within|without|under|over|"
    r"from|by|with|across|through|about|into)\b[^.\n]{0,160}?,\s+"
    r"(?:counts?|treats?|reviews?|adds?|reports?|finds?|argues?|compares?|describes?|"
    r"shows?|says?|suggests?|writes?|gives?|explains?|ties?)"
    r"\s+(?:the|a|an|this|that|these|those|its|their|his|her)\b"
)
_PREP_MODAL = re.compile(
    r"\b(?:in|on|at|for|from|with|by|of|to)\s+(?:may|might|could|would|should|must|shall|can)\b"
)
_BARE_AFTER = re.compile(
    r"\b(?:because|although|while|whereas|if|when)\s+(?:ties|treat|finds|argue|compares|adds)\b"
)
UNREADABLE_DRAFT = "This first draft is not readable. It is not the finished first draft."


def _glued_period_comma(text: str) -> bool:
    """A full stop glued to a comma, except the stop that closes an abbreviation."""
    from essay_writer.textutil import _abbreviation_before

    start = 0
    while True:
        found = text.find(".,", start)
        if found < 0:
            return False
        if not _abbreviation_before(text, found):
            return True
        start = found + 2


def _opening_is_bare_verb(text: str) -> bool:
    """True when this sentence or line starts with the verb a removed name left behind."""
    piece = text.lstrip(" \t\"'“”‘’(")
    if not piece or not piece[0].islower():
        return False
    head = piece.split(None, 1)[0].strip(".,;:").casefold()
    if head in _LOWER_LEAD:
        return False
    return head in _BARE_VERBS


def _lowercase_sentence(text: str) -> bool:
    from essay_writer.textutil import sentences

    return any(_opening_is_bare_verb(sentence) for sentence in sentences(text))


def _bare_verb_line(text: str) -> bool:
    """A heading with no full stop does not hide the next line's missing subject."""
    return any(_opening_is_bare_verb(line) for line in text.splitlines())


def first_draft_unreadable(text: Any) -> dict[str, Any] | None:
    """Refuse an unreadable first draft.

    A doubled comma, a full stop glued to a comma, a sentence or line that
    starts with a bare verb with no subject, a verb left after a prepositional
    opening, a modal left after a preposition, or a verb left after a
    conjunction with no subject are not readable English. A carried
    ``subject_gap`` flag is not readable either. A readable sentence is left
    alone.
    """
    from essay_writer.model_contract import StripReport

    if isinstance(text, StripReport):
        gap = text.subject_gap
        body = text.text
    elif isinstance(text, str):
        gap = False
        body = text
    else:
        return None
    if not body.strip():
        return None
    if gap:
        return refuse("draft", UNREADABLE_DRAFT, readable=False)
    if (
        ",," in body
        or _glued_period_comma(body)
        or _lowercase_sentence(body)
        or _bare_verb_line(body)
        or _PREP_BARE.search(body) is not None
        or _PREP_MODAL.search(body) is not None
        or _BARE_AFTER.search(body) is not None
    ):
        return refuse("draft", UNREADABLE_DRAFT, readable=False)
    return None


def finish_first_draft(essay_id: str, text: Any) -> dict[str, Any]:
    """Keep the submitted first draft as written, or refuse it.

    A draft already at or above the minimum is returned as written with
    ``ready`` True. A draft below the minimum is returned as written with
    ``ready`` False and the word-band block. No sentence is added from
    gathered files. An unreadable draft or a citation-cap draft is refused.
    """
    from essay_writer.citation_limits import carry_subject_gap
    from essay_writer.model_contract import StripReport, prose_of
    from essay_writer.rewrite_baseline import band_edges

    gap = isinstance(text, StripReport) and text.subject_gap
    text = carry_subject_gap(text, gap)
    broken = first_draft_unreadable(text)
    prose = prose_of(text)
    if broken is not None:
        return {"ready": False, "text": prose, "block": broken}
    if prose.strip():
        from essay_writer.draft_record import (
            check_record_citations,
            record_from_pack,
            resolve_saved_sources,
        )

        exclude_cites = _draft_exclude_citations(essay_id)
        saved_sources = resolve_saved_sources(essay_id, None)
        record = record_from_pack(None, prose)
        cite_check = check_record_citations(
            record,
            saved_sources,
            essay_id=essay_id,
            exclude_citations=exclude_cites,
            check_floor=False,
            check_cap=True,
        )
        if cite_check["cap_exceeded"]:
            cap_issue = next(issue for issue in cite_check["issues"] if issue["kind"] == "over-cap")
            return {
                "ready": False,
                "text": prose,
                "block": refuse(
                    "citation-cap",
                    cap_issue["reason"],
                    paragraphs=cite_check["cited_paragraphs"],
                ),
            }
    low, high = band_edges(document_word_band(essay_id))
    if low is None or high is None:
        return {"ready": True, "text": prose}
    counted = draft_word_count(essay_id, prose)
    if counted is not None and counted >= low:
        return {"ready": True, "text": prose}
    blocked = first_draft_below_minimum(essay_id, prose)
    if blocked is None:
        return {"ready": True, "text": prose}
    return {"ready": False, "text": prose, "block": blocked}


def accept_draft(essay_id: str, text: str) -> dict[str, Any] | None:
    """Refuse a draft that misses the assignment requirements. Daily use returns None."""

    report = assignment_gate(essay_id, text, seat="writer")
    if report.get("ok") is True:
        return None
    return refuse("assignment-gate", str(report.get("reason") or ""), assignment=report)


_WORD = {
    "essay_pack_render_word": "essay_writer.word",
    "write_docx": "essay_writer.word",
}


def __getattr__(name: str):
    if name == "first_draft_blockers":
        from essay_writer.draft_from_review import first_draft_blockers

        return first_draft_blockers
    module_name = _WORD.get(name)
    if module_name is None:
        raise AttributeError(name)
    from importlib import import_module

    return getattr(import_module(module_name), name)
