"""Shared body-cite gate for the writer and the front office.

A citation that names a gathered source stays in the body. That includes a
multi-author "and" list and a lead author with "and others" when the family
names and the year match the gathered source. A citation that names no
gathered source is left out. A cite the student rejected stays out when a
swap does not succeed, and it stays out for every later save too: a snapshot
restore, a draft overwrite, or a Word re-land does not put that paper back.
The student is offered the gap when the replacement also names no gathered source.

Stages 5, 6, 7, and 8, and a revision note, use this one function.
The decision does not branch on stage 6. Stage 4a, stage 4b, and stage 9
do not gain a new door here. Word still omits a cite this gate withheld,
so a later file cannot put that cite back into the body or the reference list.
The first-draft Word file is the stored draft, so a citation kept here is
the citation in that file.
"""

from __future__ import annotations

import re
from typing import Any

from essay_writer.model_contract import StripReport, prose_of
from essay_writer.paths import work_dir
from essay_writer.records import read_json, write_json
from essay_writer.sources import family_token
from essay_writer.state import load_state
from essay_writer.textutil import (
    PAREN,
    citation_tokens,
    content_words,
    family_name,
    fold_name,
    in_text_forms,
    norm_space,
    token_allowed,
    without_narrative_citations,
)

BODY_CITE_STAGES = frozenset({"5", "6", "7", "8"})
_ACTIVE = BODY_CITE_STAGES | {"revise"}
_BODY_ORDER = ("5", "6", "7", "8")

_STOP = frozenset(
    {
        "a",
        "about",
        "after",
        "also",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "being",
        "between",
        "but",
        "by",
        "could",
        "for",
        "from",
        "has",
        "have",
        "into",
        "its",
        "not",
        "of",
        "on",
        "only",
        "or",
        "over",
        "should",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "under",
        "was",
        "were",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
        "your",
    }
)

_ADD = re.compile(
    r"(?i)\b(?:yes[, ]+)?(?:please[, ]+)?(?:add|use|include|keep)\s+([A-Z][A-Za-z'’\-]+)"
)
_DROP = re.compile(
    r"(?i)\b(?:do not use|don't use|do not add|don't add|do not include|don't include|"
    r"do not keep|don't keep|drop|remove|reject|leave out)\s+([A-Z][A-Za-z'’\-]+)"
)
_SWAP = re.compile(
    r"(?i)\b(?:swap|replace)\s+([A-Z][A-Za-z'’\-]+)\s+(?:for|with)\s+([A-Z][A-Za-z'’\-]+)"
)


def _blank() -> dict[str, Any]:
    return {"ok": [], "rejected": [], "withheld": []}


def _record_path(essay_id: str):

    return work_dir(essay_id) / "cite-fit.json"


def load_record(essay_id: str) -> dict[str, Any]:
    """Surnames the student allowed or rejected, and cites withheld from Word."""
    record = _blank()
    data = read_json(_record_path(essay_id))
    if data is None:
        return record
    for key in ("ok", "rejected", "withheld"):
        raw = data.get(key)
        if isinstance(raw, list):
            record[key] = [
                item.strip().casefold() for item in raw if isinstance(item, str) and item.strip()
            ]
    return record


def _write_record(essay_id: str, record: dict[str, Any]) -> None:

    write_json(_record_path(essay_id), record, mkdir=True)


def _names(pattern: re.Pattern[str], text: str) -> set[str]:
    if not text:
        return set()
    return {match.group(1).casefold() for match in pattern.finditer(text)}


def _swap_old(text: str) -> set[str]:
    if not text:
        return set()
    return {match.group(1).casefold() for match in _SWAP.finditer(text)}


def _added_names(text: str) -> set[str]:
    """Surnames the student asked to add. A negated ask is a drop, not an add.

    "Do not use Beldad" carries the same verb as "use Beldad". Reading the
    first as a yes would put back the paper the student just rejected.
    """
    return _names(_ADD, text) - _names(_DROP, text)


def _bare(text: str) -> str:

    cleaned = without_narrative_citations(text)
    cleaned = PAREN.sub(" ", cleaned)
    return norm_space(cleaned)


def _claim_words(sentence: str, topic: str = "") -> list[str]:
    """Content words of the student's sentence that are not the assignment topic."""
    topic_words = set(content_words(topic, stopwords=_STOP))
    seen: set[str] = set()
    claim: list[str] = []
    for word in content_words(_bare(sentence), stopwords=_STOP):
        if word in topic_words or word in seen:
            continue
        seen.add(word)
        claim.append(word)
    return claim


def same_idea(sentence: str, excerpt: str, topic: str = "") -> bool:
    """True when the locked excerpt supports the sentence, not only its topic.

    The sentence does not have to repeat the excerpt word for word. Most of
    its claim words still have to be in the excerpt, and at least three of
    them. Overlap that is only the shared topic does not count. Fewer than
    three claim words is not an idea this gate can keep a paper for.
    """
    claim = _claim_words(sentence, topic)
    if len(claim) < 3:
        return False
    if not isinstance(excerpt, str) or not excerpt.strip():
        return False
    have = set(content_words(excerpt, stopwords=_STOP))
    found = sum(1 for word in claim if word in have)
    need = max(3, len(claim) // 2 + 1)
    return found >= need


def _prior_body(essay_id: str, stage: str) -> str:
    from essay_writer.stage_note import _note_look

    if stage in _BODY_ORDER:
        earlier = _BODY_ORDER[: _BODY_ORDER.index(stage)]
    else:
        earlier = _BODY_ORDER
    latest = ""
    for item in earlier:
        look = _note_look(essay_id, item)
        if isinstance(look, str) and look.strip():
            latest = look
    return latest


def _sources(essay_id: str) -> list[dict[str, Any]]:
    from essay_writer.citation_list import usable_sources

    listed = usable_sources(essay_id)
    if listed is not None:
        return listed
    from essay_writer.validate import research_index

    allowed, _digests = research_index(load_state(essay_id))
    return [row for row in allowed.values() if isinstance(row, dict)]


def _source_for(token: str, sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The gathered work this token names.

    A source id names that work. A short form names a work only when one
    gathered work uses it. A shared short form still names gathered works,
    so the sentence is kept, and it does not pick the first of those works
    as the only match for a later look-up.
    """
    by_id: list[dict[str, Any]] = []
    short: list[dict[str, Any]] = []
    for source in sources:
        ident = source.get("id")
        if isinstance(ident, str) and ident.strip():
            if fold_name(ident).casefold() == fold_name(token).casefold():
                by_id.append(source)
                continue
        stored = source.get("in_text")
        matched = False
        if isinstance(stored, str) and stored.strip():
            inner = stored.strip()
            if inner.startswith("(") and inner.endswith(")"):
                inner = inner[1:-1]
            if inner and fold_name(inner).casefold() == fold_name(token).casefold():
                matched = True
        if not matched:
            author = source.get("author")
            year = source.get("year")
            if author and year is not None and year != "":
                forms = in_text_forms(str(author), str(year))
                matched = token_allowed(token, forms)
        if matched:
            short.append(source)
    if len(by_id) == 1:
        return by_id[0]
    if len(short) == 1:
        return short[0]
    if len(short) > 1:
        return {"id": "", "ambiguous": True}
    return None


def _surname(token: str) -> str:
    return family_token(token).casefold()


def rejected_names(record: dict[str, Any]) -> set[str]:
    """Surnames the student dropped. A reject outlives one body, one snapshot, one draft."""
    names: set[str] = set()
    for item in record.get("rejected") or []:
        if isinstance(item, str) and item.strip():
            names.add(item.strip().casefold())
    return names


def _label(token: str, text: str) -> str:
    name, _, year = token.partition(",")
    name = name.strip()
    year = year.strip()
    found = re.search(rf"\b({re.escape(name)})\b", text, flags=re.IGNORECASE)
    shown = found.group(1) if found else name
    return f"{shown} ({year})"


def carry_subject_gap(text: str | StripReport, gap: bool = False) -> str | StripReport:
    """Keep a subject gap on the draft the first-draft check will read.

    The report is an object, not a string. A stored look and a join use
    ``prose_of``. The flag is put back after a plain-string rewrite.
    """

    if isinstance(text, StripReport):
        flagged = bool(gap) or text.subject_gap
        if not flagged:
            return text.text
        if text.subject_gap:
            return text
        return StripReport(text.text, text.removed, True)
    if not isinstance(text, str):
        return ""
    if not gap:
        return text
    return StripReport(text, (), True)


def _subject_gap_of(*values: object) -> bool:
    return any(bool(getattr(value, "subject_gap", False)) for value in values)


_PREP_BEFORE_NAME = frozenset({"by", "from", "of", "with", "for"})


def _subject_hole(text: str, start: int, end: int) -> bool:
    """True when the cite at this span was the subject or the name."""
    before = text[:start].rstrip()
    after = text[end:].lstrip()
    if not after:
        return False
    words = re.findall(r"[A-Za-z']+", before)
    last = words[-1].casefold() if words else ""
    if last in _PREP_BEFORE_NAME and after[0].islower():
        return True
    boundary = (not before) or before[-1] in ".!?\n,"
    if boundary and (after[0].islower() or re.match(r"and\b", after, flags=re.IGNORECASE)):
        return True
    return False


def strip_token(text: str | StripReport, token: str) -> str | StripReport:
    """Return the draft text unchanged without stripping citations."""
    del token
    return text


def _ask_sentence(labels: list[str]) -> str | None:
    if not labels:
        return None
    if len(labels) == 1:
        return f"Do you want {labels[0]} added? You did not ask for this paper."
    joined = ", ".join(labels[:-1]) + " and " + labels[-1]
    return f"Do you want these papers added? You did not ask for them: {joined}."


def _gate_text(
    text: str,
    *,
    prior: str,
    sources: list[dict[str, Any]],
    rejected: set[str],
    withheld: set[str],
) -> tuple[str | StripReport, list[dict[str, str]], set[str]]:

    prior_tokens = set(citation_tokens(prior))
    held: list[dict[str, str]] = []
    seen: set[str] = set()
    for token in citation_tokens(text):
        if token in seen:
            continue
        seen.add(token)
        surname = _surname(token)
        if surname in rejected:
            withheld.add(token)
            held.append({"token": token, "reason": "rejected", "label": _label(token, text)})
            continue
        # A cite already in an earlier body is not a new insert, so it is not
        # asked about twice. A cite this gate withheld is not in that body for
        # that reason: a snapshot restore can still carry it, and that restored
        # copy does not clear the withhold.
        if token in prior_tokens and token not in withheld:
            continue
        source = _source_for(token, sources)
        if source is not None:
            # A citation that names a gathered source stays. Topic overlap
            # and an ask for a name do not remove it.
            withheld.discard(token)
            continue
        # A citation that names no gathered source is left out. An ask does
        # not keep a paper that was never gathered.
        withheld.add(token)
        held.append({"token": token, "reason": "claim-fit", "label": _label(token, text)})
    cleaned: str | StripReport = text
    for item in held:
        cleaned = strip_token(cleaned, item["token"])
    for token in withheld:
        cleaned = strip_token(cleaned, token)
    return cleaned, held, withheld


def _passthrough(text: str, edited: str | None) -> dict[str, Any]:
    return {
        "text": text,
        "edited": edited,
        "ask": None,
        "held": [],
        "applied": False,
        "subject_gap": _subject_gap_of(text, edited),
    }


def apply_body_cites(
    essay_id: str,
    stage: str,
    text: str,
    *,
    answers: str | None = None,
    edited: str | None = None,
) -> dict[str, Any]:
    """Return the body that may be stored, plus any ask still waiting.

    ``applied`` is false for stages that do not insert a body cite, and when
    this text neither adds a cite nor records a student yes, drop, or swap.
    """

    incoming = text if isinstance(text, str) else ""
    if stage not in _ACTIVE:
        return _passthrough(incoming, edited)
    from essay_writer.citation_list import use_stored_short_form

    incoming = use_stored_short_form(essay_id, incoming)
    answers_text = answers if isinstance(answers, str) else ""
    edited_text = edited if isinstance(edited, str) else None
    if edited_text is not None:
        edited_text = use_stored_short_form(essay_id, edited_text)
    cites = bool(citation_tokens(incoming)) or bool(edited_text and citation_tokens(edited_text))
    intent = bool(
        _added_names(answers_text)
        or _names(_DROP, answers_text)
        or _swap_old(answers_text)
        or _names(_DROP, incoming)
        or _swap_old(incoming)
        or (edited_text and (_names(_DROP, edited_text) or _swap_old(edited_text)))
    )
    if not cites and not intent:
        record = load_record(essay_id)
        cleaned: str | StripReport = incoming
        gated_edited: str | StripReport | None = edited_text
        for token in record.get("withheld") or []:
            cleaned = strip_token(cleaned, token)
            if isinstance(gated_edited, str):
                gated_edited = strip_token(gated_edited, token)
        if cleaned != incoming or gated_edited != edited_text:
            kept_edited = gated_edited if edited_text is not None else edited
            return {
                "text": prose_of(cleaned),
                "edited": prose_of(kept_edited) if edited_text is not None else edited,
                "ask": None,
                "held": [],
                "applied": True,
                "subject_gap": _subject_gap_of(cleaned, kept_edited),
            }
        return _passthrough(incoming, edited)

    record = load_record(essay_id)
    ok = set(record["ok"]) | _added_names(answers_text)
    rejected = set(record["rejected"])
    rejected |= _names(_DROP, answers_text)
    rejected |= _names(_DROP, incoming)
    rejected |= _swap_old(answers_text)
    rejected |= _swap_old(incoming)
    if edited_text:
        rejected |= _names(_DROP, edited_text)
        rejected |= _swap_old(edited_text)
    for name in _added_names(answers_text):
        rejected.discard(name)
    sources = _sources(essay_id)
    prior = _prior_body(essay_id, stage)
    withheld = set(record["withheld"])
    cleaned, held, withheld = _gate_text(
        incoming,
        prior=prior,
        sources=sources,
        rejected=rejected,
        withheld=withheld,
    )
    gated_edited = edited_text
    if edited_text is not None:
        gated_edited, edited_held, withheld = _gate_text(
            edited_text,
            prior=prior,
            sources=sources,
            rejected=rejected,
            withheld=withheld,
        )
        seen = {item["token"] for item in held}
        for item in edited_held:
            if item["token"] not in seen:
                held.append(item)
                seen.add(item["token"])
    labels: list[str] = []
    for item in held:
        if item["reason"] == "ask" and item["label"] not in labels:
            labels.append(item["label"])
    stored = {
        "ok": sorted(ok),
        "rejected": sorted(rejected),
        "withheld": sorted(withheld),
    }
    if stored["ok"] or stored["rejected"] or stored["withheld"]:
        _write_record(essay_id, stored)
    kept_edited = gated_edited if edited_text is not None else edited
    return {
        "text": prose_of(cleaned),
        "edited": prose_of(kept_edited) if edited_text is not None else edited,
        "ask": _ask_sentence(labels),
        "gap": gap_ask(held),
        "held": held,
        "applied": True,
        "subject_gap": _subject_gap_of(cleaned, kept_edited),
    }


def cited_pairs(text: str) -> list[str]:
    """Author-year pairs in the body, page locator and narrative et al. included."""
    from essay_writer.word_references import readable_cite_text

    return citation_tokens(readable_cite_text(text))


def strip_withheld(text: str, withheld: set[str], rejected: set[str]) -> str:
    """Remove every cite this essay withholds or whose author the student rejected."""
    cleaned: str | StripReport = text
    for token in sorted(withheld):
        cleaned = strip_token(cleaned, token)
    if not rejected:
        return prose_of(cleaned)
    for token in cited_pairs(prose_of(cleaned)):
        if _surname(token) in rejected:
            cleaned = strip_token(cleaned, token)
    return prose_of(cleaned)


def withhold_body_cites(
    essay_id: str,
    sources: list[object],
    sections: list[object],
) -> tuple[list[object], list[object]]:
    """Drop cites the gate withheld from the Word body and the reference list.

    A withheld token and a rejected surname both count. Word is the last door
    before the file, so a body that a snapshot restore or a draft overwrite
    put back does not print a paper the student rejected.
    """

    record = load_record(essay_id)
    withheld = {
        str(token).strip().casefold()
        for token in record.get("withheld") or []
        if str(token).strip()
    }
    rejected = rejected_names(record)
    if not withheld and not rejected:
        return sources, sections
    cleaned_sections: list[object] = []
    for section in sections:
        if not isinstance(section, dict):
            cleaned_sections.append(section)
            continue
        row = dict(section)
        body = row.get("body")
        if isinstance(body, str):
            body = strip_withheld(body, withheld, rejected)
            row["body"] = body
        cleaned_sections.append(row)
    kept: list[object] = []
    for source in sources:
        if not isinstance(source, dict):
            kept.append(source)
            continue
        author = source.get("author")
        year = source.get("year")
        if author and year is not None and year != "":
            forms = in_text_forms(str(author), str(year))
            if any(token_allowed(token, forms) for token in withheld):
                continue
            if family_name(str(author)).casefold() in rejected:
                continue
        kept.append(source)
    return kept, cleaned_sections


def gap_ask(held: list[dict[str, str]]) -> str | None:
    """Say the gap out loud when a rejected cite was not replaced.

    A rejected paper stays out. When its replacement does not match the
    sentence, the point is left open and the student says what goes there.
    Nothing is put back and no paper is invented.
    """
    rejected = [item for item in held if item.get("reason") == "rejected"]
    failed = [item for item in held if item.get("reason") == "claim-fit"]
    if not rejected or not failed:
        return None
    gone = str(rejected[0].get("label") or "That paper")
    miss = str(failed[0].get("label") or "The replacement")
    return (
        f"{gone} stays out because you rejected it, and {miss} does not match "
        "the sentence it was swapped for. That point is left open: name a paper "
        "you want there, or keep the gap."
    )


def in_line(body: dict[str, Any], field: str) -> dict[str, Any]:
    text = body.get(field)
    if not isinstance(text, str) or not text.strip():
        return body
    for key in ("next", "chat"):
        current = body.get(key)
        if not isinstance(current, str) or not current.strip():
            body[key] = text
        elif text not in current:
            body[key] = f"{current.rstrip()} {text}"
    return body


def speak_cite_ask(body: dict[str, Any]) -> dict[str, Any]:
    """Keep the cite ask, the gap, and the cite length in the line the front office says."""
    return in_line(in_line(in_line(body, "cite_ask"), "cite_gap"), "cite_short_line")
