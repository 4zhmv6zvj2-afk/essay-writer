"""Pure zero-I/O sentence splitting, direct-quote detection, and section parsing."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from essay_writer.domain.ir import (
    SectionIR,
    SentenceOrigin,
    SentenceUnit,
    StudentSeedNote,
    VisualBlock,
)
from essay_writer.domain.manuscript_citations import (
    BRACKET_CITE_RE,
    extract_citation_anchors,
    is_cite_bracket_match,
    strip_citation_markers,
    strip_citation_markers_raw,
)
from essay_writer.domain.manuscript_quotes import WORD_RE

_STEM_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-z]+(?:[-'][a-z]+)+|[a-z]{4,}")
_BLANK_LINE_RE: Final[re.Pattern[str]] = re.compile(r"\n[ \t]*\n+")
_SENTENCE_SCAN_RE: Final[re.Pattern[str]] = re.compile(r"[\[\]［【（.?!]")
_TRAILING_PUNCT_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+([.?!,;:])")
_PAREN_OR_BRACKET_RE: Final[re.Pattern[str]] = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")

_ABBREVIATIONS: Final[frozenset[str]] = frozenset(
    (
        "e.g i.e etc vs cf al p pp no nos vol vols ed eds fig figs ch sec "
        "dr mr mrs ms prof st u.s u.k n.d "
        "jan feb mar apr jun jul aug sep sept oct nov dec"
    ).split()
)

_STOPWORDS: Final[frozenset[str]] = frozenset(
    (
        "about after again against also been before being between both could "
        "does from have into more most much only other over same should some "
        "such than that their them then there these they this those through "
        "under very were what when where which while with would"
    ).split()
)


def _is_abbreviation_period(text: str, dot_idx: int) -> bool:
    """Return True if the period at dot_idx belongs to an abbreviation, initial, or decimal."""
    if dot_idx > 0 and dot_idx + 1 < len(text):
        if text[dot_idx - 1].isdigit() and text[dot_idx + 1].isdigit():
            return True

    min_start = max(0, dot_idx - 32)
    start = dot_idx - 1
    while start >= min_start and (text[start].isalpha() or text[start] == "."):
        start -= 1
    if (
        start < min_start
        and min_start > 0
        and (text[min_start - 1].isalpha() or text[min_start - 1] == ".")
    ):
        return False
    token = text[start + 1 : dot_idx]
    if not token:
        return False
    lowered = token.lower()
    if lowered in _ABBREVIATIONS:
        return True
    if len(token) == 1 and token.isupper():
        return True
    if "." in token and all(len(part) <= 2 for part in token.split(".") if part):
        return True
    if lowered == "al":
        prev_end = start
        while prev_end >= 0 and text[prev_end].isspace():
            prev_end -= 1
        prev_start = prev_end
        while prev_start >= 0 and text[prev_start].isalpha():
            prev_start -= 1
        if text[prev_start + 1 : prev_end + 1].lower() == "et":
            return True
    return False


def split_sentences(paragraph: str) -> list[str]:
    """Deterministically split a paragraph into sentences without breaking abbreviations or citations."""
    text = " ".join(paragraph.strip().split())
    if not text:
        return []

    sentences: list[str] = []
    bracket_depth = 0
    seg_start = 0
    n = len(text)
    i = 0
    scan_search = _SENTENCE_SCAN_RE.search

    while i < n:
        hit = scan_search(text, i)
        if hit is None:
            break
        i = hit.start()
        ch = text[i]
        if ch == "[":
            bracket_depth += 1
            i += 1
            continue
        if ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            i += 1
            continue
        if ch in "［【（":
            cite_span = BRACKET_CITE_RE.match(text, i)
            if cite_span is not None and is_cite_bracket_match(cite_span):
                i = cite_span.end()
                continue
            i += 1
            continue

        if bracket_depth == 0:
            if ch == "." and _is_abbreviation_period(text, i):
                i += 1
                continue

            end = i + 1
            while end < n and text[end] in "\"'”’)]":
                end += 1

            if end < n and not text[end].isspace():
                i += 1
                continue

            next_idx = end
            while next_idx < n and text[next_idx].isspace():
                next_idx += 1

            if next_idx >= n:
                chunk = text[seg_start:end].strip()
                if chunk:
                    sentences.append(chunk)
                seg_start = n
                break

            cite_match = BRACKET_CITE_RE.match(text, next_idx)
            if cite_match is not None and is_cite_bracket_match(cite_match):
                cite_end = cite_match.end()
                if cite_end < n and text[cite_end] in ".?!":
                    i = cite_end
                    continue
                after_cite = cite_end
                while after_cite < n and text[after_cite].isspace():
                    after_cite += 1
                if after_cite >= n:
                    chunk = text[seg_start:cite_end].strip()
                    if chunk:
                        sentences.append(chunk)
                    seg_start = n
                    break
                after_ch = text[after_cite]
                if after_ch.isupper() or after_ch.isdigit() or after_ch in "\"'“‘(@":
                    chunk = text[seg_start:cite_end].strip()
                    if chunk:
                        sentences.append(chunk)
                    seg_start = after_cite
                    i = after_cite
                    continue
                i = cite_end
                continue

            next_ch = text[next_idx]
            if next_ch.isupper() or next_ch.isdigit() or next_ch in "\"'“‘([@":
                chunk = text[seg_start:end].strip()
                if chunk:
                    sentences.append(chunk)
                seg_start = next_idx
                i = next_idx
                continue

            i = end
            continue

        i += 1

    if seg_start < n:
        tail = text[seg_start:].strip()
        if tail:
            sentences.append(tail)

    return sentences


def _content_stems(text: str) -> set[str]:
    stripped = strip_citation_markers_raw(text)
    return {
        token[:5]
        for token in _STEM_WORD_RE.findall(stripped.lower())
        if len(token) >= 4 and token not in _STOPWORDS
    }


def _is_single_enclosing_quote(stripped: str, open_q: str, close_q: str) -> bool:
    if not stripped.startswith(open_q):
        return False
    end_idx: int | None = None
    if stripped.endswith(close_q):
        end_idx = len(stripped) - 1
    elif len(stripped) >= 3 and stripped[-1] in ".?!" and stripped[-2] == close_q:
        end_idx = len(stripped) - 2
    if end_idx is None or end_idx <= 1:
        return False
    return close_q not in stripped[1:end_idx]


def find_quote_spans(
    text: str,
    *,
    include_delimiters: bool = False,
    min_non_ws_chars: int = 0,
    max_spans: int | None = None,
) -> list[tuple[int, int]]:
    """Linear-time scan pairing straight and curly double quotes without cross-pairing.

    Returns inner ``(start, end)`` slice offsets by default; set
    ``include_delimiters=True`` for outer offsets including the quote characters.
    """
    if (
        not text
        or (max_spans is not None and max_spans <= 0)
        or ('"' not in text and "\u201c" not in text)
    ):
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    find = text.find
    q1 = find('"', 0)
    q2 = find("\u201c", 0)
    while pos < n and (max_spans is None or len(spans) < max_spans):
        if q1 != -1 and q1 < pos:
            q1 = find('"', pos)
        if q2 != -1 and q2 < pos:
            q2 = find("\u201c", pos)
        if q1 < 0:
            if q2 < 0:
                break
            open_pos = q2
            close_ch = "\u201d"
        elif q2 < 0 or q1 < q2:
            open_pos = q1
            close_ch = '"'
        else:
            open_pos = q2
            close_ch = "\u201d"
        close_pos = find(close_ch, open_pos + 1)
        if close_pos < 0:
            break
        if (
            min_non_ws_chars <= 0
            or sum(1 for ch in text[open_pos + 1 : close_pos] if not ch.isspace())
            >= min_non_ws_chars
        ):
            if include_delimiters:
                spans.append((open_pos, close_pos + 1))
            else:
                spans.append((open_pos + 1, close_pos))
        pos = close_pos + 1
    return spans


def is_direct_quote_sentence(text: str) -> bool:
    if '"' not in text and "“" not in text:
        return False
    stripped = _TRAILING_PUNCT_SPACE_RE.sub(r"\1", strip_citation_markers(text).strip())
    if not stripped:
        return False
    if _is_single_enclosing_quote(stripped, '"', '"') or _is_single_enclosing_quote(
        stripped, "“", "”"
    ):
        return True
    spans = find_quote_spans(stripped, include_delimiters=True)
    if len(spans) != 1:
        return False
    start, end = spans[0]
    quoted_chars = end - start
    if quoted_chars <= 0:
        return False
    trailing = _PAREN_OR_BRACKET_RE.sub(" ", stripped[end:])
    if WORD_RE.findall(trailing):
        return False
    leading = _PAREN_OR_BRACKET_RE.sub(" ", stripped[:start]).strip()
    effective_len = quoted_chars + len(leading)
    if effective_len <= 0 or (quoted_chars / effective_len) < 0.65:
        return False
    return len(WORD_RE.findall(leading)) < 5


def _prepare_seed_candidates(
    seed_notes: Sequence[StudentSeedNote],
) -> list[tuple[StudentSeedNote, str, set[str]]]:
    prepared: list[tuple[StudentSeedNote, str, set[str]]] = []
    for seed in seed_notes:
        whole_stems = _content_stems(seed.raw_text)
        if whole_stems:
            prepared.append((seed, seed.raw_text, whole_stems))
        sub_sents = split_sentences(seed.raw_text)
        if len(sub_sents) >= 2:
            for sub in sub_sents:
                sub_stems = _content_stems(sub)
                if sub_stems:
                    prepared.append((seed, sub, sub_stems))
    return prepared


def _match_seed_note_prepared(
    sentence_text: str,
    prepared_seeds: Sequence[tuple[StudentSeedNote, str, set[str]]],
) -> tuple[SentenceOrigin, StudentSeedNote | None, str | None]:
    if is_direct_quote_sentence(sentence_text):
        return "quote", None, None
    if not prepared_seeds:
        return "assistant", None, None

    stripped_lower = strip_citation_markers_raw(sentence_text).lower()
    sent_stems = {
        token[:5]
        for token in _STEM_WORD_RE.findall(stripped_lower)
        if len(token) >= 4 and token not in _STOPWORDS
    }
    if not sent_stems:
        return "assistant", None, None

    best_seed: StudentSeedNote | None = None
    best_text: str | None = None
    best_score = 0.0

    for seed, cand_text, seed_stems in prepared_seeds:
        if len(sent_stems) < 2 and len(seed_stems) >= 2:
            continue
        overlap = len(sent_stems.intersection(seed_stems))
        if overlap < 2 and len(seed_stems) >= 2:
            continue
        coverage = overlap / len(seed_stems)
        if coverage >= 0.45 and coverage > best_score:
            best_score = coverage
            best_seed = seed
            best_text = cand_text

    if best_seed is None or best_text is None:
        return "assistant", None, None

    if best_seed.kind == "complete_sentence":
        sent_words = WORD_RE.findall(stripped_lower)
        seed_words = WORD_RE.findall(strip_citation_markers_raw(best_text).lower())
        union = set(sent_words) | set(seed_words)
        jaccard = (len(set(sent_words) & set(seed_words)) / len(union)) if union else 0.0
        if jaccard >= 0.75:
            return "student_complete", best_seed, best_text
        return "student_repaired", best_seed, best_text
    if best_seed.kind == "rough_sentence":
        return "student_repaired", best_seed, best_text
    return "student_expanded", best_seed, best_text


def parse_paragraphs_to_section(
    section_id: str,
    heading: str,
    raw_paragraphs: Sequence[str],
    *,
    heading_locked: bool = False,
    seed_notes: Sequence[StudentSeedNote] = (),
    visuals: Sequence[VisualBlock] = (),
) -> SectionIR:
    """Deterministically parse pre-split paragraphs into a typed SectionIR."""
    section_seeds = [n for n in seed_notes if n.section_id == section_id] or list(seed_notes)
    prepared_seeds = _prepare_seed_candidates(section_seeds)
    paragraphs: list[tuple[SentenceUnit, ...]] = []

    for p_idx, raw_para in enumerate(raw_paragraphs, start=1):
        sentences = split_sentences(raw_para)
        if not sentences:
            continue
        units: list[SentenceUnit] = []
        for s_idx, sent_text in enumerate(sentences, start=1):
            anchors = extract_citation_anchors(sent_text)
            if prepared_seeds:
                origin, matched_seed, matched_text = _match_seed_note_prepared(
                    sent_text, prepared_seeds
                )
            elif '"' in sent_text or "“" in sent_text:
                origin = "quote" if is_direct_quote_sentence(sent_text) else "assistant"
                matched_seed, matched_text = None, None
            else:
                origin, matched_seed, matched_text = "assistant", None, None
            units.append(
                SentenceUnit(
                    sentence_id=f"{section_id}.p{p_idx}.s{s_idx}",
                    text=sent_text,
                    origin=origin,
                    locked_citations=anchors,
                    source_note_id=matched_seed.note_id if matched_seed else None,
                    source_note_text=matched_text,
                )
            )
        if units:
            paragraphs.append(tuple(units))

    return SectionIR(
        section_id=section_id,
        heading=heading,
        heading_locked_by_outline=heading_locked,
        paragraphs=tuple(paragraphs),
        visuals=tuple(visuals),
    )


def parse_section_markdown(
    section_id: str,
    heading: str,
    body_markdown: str,
    *,
    heading_locked: bool = False,
    seed_notes: Sequence[StudentSeedNote] = (),
    visuals: Sequence[VisualBlock] = (),
) -> SectionIR:
    """Deterministically parse section Markdown into a typed SectionIR."""
    normalized = body_markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    raw_paragraphs = _BLANK_LINE_RE.split(normalized) if normalized else []
    return parse_paragraphs_to_section(
        section_id,
        heading,
        raw_paragraphs,
        heading_locked=heading_locked,
        seed_notes=seed_notes,
        visuals=visuals,
    )
