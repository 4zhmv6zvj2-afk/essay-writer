"""Pure zero-I/O source identity, JATS/HTML sanitisation, placeholder detection, and dedup helpers.

Depends solely on stdlib, ``camp_cite.identifiers``, and ``essay_writer.domain.manuscript_codec``.
"""

from __future__ import annotations

import heapq
import html
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from camp_cite.identifiers import (
    canonical_doi as canonical_doi,
)
from essay_writer.domain.manuscript_codec import ZERO_WIDTH_TRANS

_STANDALONE_PLACEHOLDER_MAX_CHARS: Final[int] = 120

_UNICODE_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W_]+(?:\.[0-9]+)?", re.UNICODE)
ACADEMIC_TERM_RE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9]+(?:\.[0-9]+)?|"
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]+"
)
_JATS_BLOCK_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</?(?:br|div|h[1-6]|li|p|td|th|tr|jats:p|jats:title|jats:sec)(?:\s[^<>]{0,600}+|/)?>",
    re.IGNORECASE,
)
_JATS_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</?[A-Za-z][A-Za-z0-9:_-]{0,63}+(?:\s[^<>]{0,600}+)?/?>"
)
_PLACEHOLDER_ABSTRACT_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:abstract\s*+:\s*+)?"
    r"(?:"
    r"(?:an?\s++)?abstract\s++(?:is\s++)?(?:not\s++available|unavailable)"
    r"|no\s++abstract\s++(?:is\s++)?(?:available|provided)"
    r"|this\s++(?:article|paper|document|record|item|chapter)\s++has\s++no\s++abstract"
    r")"
    r"(?:\s++for\s++this\s++(?:article|paper|content|document|record|item|chapter|book|work))?"
    r"(?:\s++so\s++a\s++preview\s++has\s++been\s++provided)?"
    r"[.!;:,\s\-–—]*+",
    re.IGNORECASE,
)
_STANDALONE_PLACEHOLDER_ABSTRACT_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:abstract\s*+:\s*+)?"
    r"(?:n(?:\s*+/\s*+|\s*+)a|none(?:\s++(?:available|provided))?|null"
    r"|not\s++(?:available|provided|applicable)|unavailable|no\s++abstract|[\-–—.]++)"
    r"\s*+[.!;:]*+\Z",
    re.IGNORECASE,
)
_BOILERPLATE_NOTICE_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:©|\(c\)|copyright|all\s+rights\s+reserved|rights\s+reserved|no\s+part\s+of\s+this|"
    r"reproduced|transmitted|republication|permission|permissions|publisher|published\s+by|"
    r"elsevier|wiley|springer|taylor\s*&\s*francis|sage\s+publications|"
    r"oxford\s+university\s+press|cambridge\s+university\s+press|informa|"
    r"preview|full\s+text|available\s+online|access\s+options)",
    re.IGNORECASE,
)
_SENTENCE_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?])\s+")
_PREPRINT_DOI_PREFIXES: Final[tuple[str, ...]] = (
    "10.48550/arxiv.",
    "10.1101/",
    "10.2139/ssrn.",
    "10.31234/",
    "10.31219/",
    "10.31235/",
    "10.31222/",
    "10.26434/",
    "10.21203/",
    "10.20944/",
    "10.13140/",
    "10.1002/essoar.",
    "10.22541/",
    "10.33774/",
)
_LATIN_TRANSLIT_TABLE: Final[dict[int, str]] = str.maketrans(
    {
        "Ø": "O",
        "ø": "o",
        "Ł": "L",
        "ł": "l",
        "Đ": "D",
        "đ": "d",
        "Ð": "D",
        "ð": "d",
        "Þ": "Th",
        "þ": "th",
        "ß": "ss",
        "Æ": "AE",
        "æ": "ae",
        "Œ": "OE",
        "œ": "oe",
        "İ": "I",
        "ı": "i",
        "Ħ": "H",
        "ħ": "h",
        "Ŧ": "T",
        "ŧ": "t",
    }
)
BIDI_AND_CONTROL_TRANS: Final[dict[int, int | None]] = {
    **ZERO_WIDTH_TRANS,
    **{code: None for code in range(0x00, 0x20) if code not in (0x09, 0x0A, 0x0D)},
    0x7F: None,
    **{code: None for code in range(0x80, 0xA0)},
    0x061C: None,
    0x200E: None,
    0x200F: None,
    0x202A: None,
    0x202B: None,
    0x202C: None,
    0x202D: None,
    0x202E: None,
    0x2066: None,
    0x2067: None,
    0x2068: None,
    0x2069: None,
    **{code: None for code in range(0xE0000, 0xE0080)},
}


def strip_jats_html(text: object) -> str:
    """Strip JATS/HTML markup and decode HTML entities in O(N) while preserving math comparisons."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = text
    if "<" in cleaned:
        cleaned = _JATS_BLOCK_TAG_RE.sub(" ", cleaned)
        cleaned = _JATS_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    if "<" in cleaned:
        cleaned = _JATS_BLOCK_TAG_RE.sub(" ", cleaned)
        cleaned = _JATS_TAG_RE.sub("", cleaned)
    return " ".join(cleaned.split()).strip()


def transliterate_unicode(value: str) -> str:
    """NFC + Latin diacritic/Nordic transliteration while preserving non-Latin scripts (e.g. CJK)."""
    if value.isascii():
        return value.lower()
    nfc = unicodedata.normalize("NFC", value).translate(_LATIN_TRANSLIT_TABLE)
    nfkd = unicodedata.normalize("NFKD", nfc)
    stripped = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).casefold()


def sanitize_remote_text(text: object) -> str:
    """Strip JATS XML tags, HTML entities, ASCII control chars, and bidi overrides in O(N)."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = strip_jats_html(text)
    cleaned = unicodedata.normalize("NFC", cleaned).translate(BIDI_AND_CONTROL_TRANS)
    return " ".join(cleaned.split()).strip()


def _fallback_term_count(text: str) -> int:
    return sum(1 for tok in _UNICODE_WORD_RE.findall(text) if len(tok) >= 3)


def is_placeholder_abstract(
    text: object,
    *,
    term_counter: Callable[[str], int] | None = None,
) -> bool:
    """True when an abstract is empty or only a publisher 'no abstract available' placeholder."""
    cleaned = sanitize_remote_text(text)
    if not cleaned:
        return True
    if (
        len(cleaned) <= _STANDALONE_PLACEHOLDER_MAX_CHARS
        and _STANDALONE_PLACEHOLDER_ABSTRACT_RE.fullmatch(cleaned) is not None
    ):
        return True
    sentences = [part.strip() for part in _SENTENCE_BREAK_RE.split(cleaned) if part.strip()]
    if not sentences:
        return True
    count_terms = term_counter or _fallback_term_count
    found_placeholder = False
    for sentence in sentences:
        match = _PLACEHOLDER_ABSTRACT_PREFIX_RE.match(sentence)
        if match is not None:
            found_placeholder = True
            remainder = sentence[match.end() :].strip()
            if not remainder:
                continue
            if _BOILERPLATE_NOTICE_MARKER_RE.search(remainder) is not None:
                continue
            if count_terms(remainder) < 4:
                continue
            return False
        if _BOILERPLATE_NOTICE_MARKER_RE.search(sentence) is not None:
            continue
        if count_terms(sentence) < 4:
            continue
        return False
    return found_placeholder


def is_preprint_doi(doi: object) -> bool:
    """True when ``doi`` belongs to a known preprint server prefix."""
    cleaned = canonical_doi(doi)
    if not cleaned:
        return False
    return any(cleaned.startswith(prefix) for prefix in _PREPRINT_DOI_PREFIXES)


def is_retracted_source(source: object) -> bool:
    """Single-owner check: True when a source record, hit, or candidate is marked retracted."""
    if not isinstance(source, Mapping):
        return False
    for key in ("retracted", "is_retracted", "isRetracted"):
        raw = source.get(key)
        if raw is True:
            return True
        if isinstance(raw, str) and raw.strip().casefold() == "true":
            return True
    return False


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def candidate_author_surnames(candidate: Mapping[str, Any]) -> set[str]:
    raw_authors = candidate.get("authors")
    names: list[str] = []
    if isinstance(raw_authors, list):
        names.extend(item for item in raw_authors if isinstance(item, str) and item.strip())
    elif isinstance(raw_authors, str) and raw_authors.strip():
        names.append(raw_authors)
    raw_author = candidate.get("author")
    if not names and isinstance(raw_author, str) and raw_author.strip():
        names.append(raw_author)
    surnames: set[str] = set()
    for name in names:
        folded = transliterate_unicode(name)
        head = folded.split(",", 1)[0] if "," in folded else folded
        tokens = _UNICODE_WORD_RE.findall(head)
        if tokens:
            surnames.add(tokens[-1])
    return surnames


def candidates_authors_compatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_surnames = candidate_author_surnames(left)
    right_surnames = candidate_author_surnames(right)
    if not left_surnames or not right_surnames:
        return True
    return bool(left_surnames & right_surnames)


def merge_duplicate_candidate_metadata[CandidateT: Mapping[str, Any]](
    winner: CandidateT,
    loser: CandidateT,
) -> CandidateT:
    merged: dict[str, Any] = dict(winner)
    w_cites = _non_negative_int(winner.get("cited_by_count"))
    l_cites = _non_negative_int(loser.get("cited_by_count"))
    if l_cites > w_cites:
        merged["cited_by_count"] = l_cites
    for field in ("abstract", "abstract_snippet"):
        w_val = merged.get(field)
        l_val = loser.get(field)
        if (
            (not isinstance(w_val, str) or is_placeholder_abstract(w_val))
            and isinstance(l_val, str)
            and not is_placeholder_abstract(l_val)
        ):
            merged[field] = l_val.strip()
    for field in ("primary_topic", "journal", "venue", "source_venue", "year", "authors", "author"):
        if not merged.get(field) and loser.get(field):
            merged[field] = loser[field]
    w_doi = canonical_doi(winner.get("doi"))
    l_doi = canonical_doi(loser.get("doi"))
    if l_doi and not is_preprint_doi(l_doi) and (not w_doi or is_preprint_doi(w_doi)):
        merged["doi"] = l_doi
    if is_retracted_source(winner) or is_retracted_source(loser):
        merged["retracted"] = True
    return merged  # type: ignore[return-value]


def collect_retracted_candidate_index(
    candidates: Sequence[Mapping[str, Any]],
    title_key_fn: Callable[[object], str],
) -> tuple[set[str], dict[str, list[Mapping[str, Any]]]]:
    """Collect retracted canonical DOIs and retracted candidates indexed by normalised title."""
    retracted_dois: set[str] = set()
    retracted_titles: dict[str, list[Mapping[str, Any]]] = {}
    for cand in candidates:
        if not isinstance(cand, Mapping) or not is_retracted_source(cand):
            continue
        r_doi = canonical_doi(cand.get("doi"))
        if r_doi:
            retracted_dois.add(r_doi)
        r_title = title_key_fn(cand.get("title"))
        if r_title:
            retracted_titles.setdefault(r_title, []).append(cand)
    return retracted_dois, retracted_titles


def is_retracted_or_twin_candidate(
    cand: Mapping[str, Any],
    retracted_dois: set[str],
    retracted_titles: Mapping[str, list[Mapping[str, Any]]],
    title_key_fn: Callable[[object], str],
) -> bool:
    """True when ``cand`` is retracted directly, by DOI, or as a preprint/no-DOI twin."""
    if is_retracted_source(cand):
        return True
    c_doi = canonical_doi(cand.get("doi"))
    if c_doi and c_doi in retracted_dois:
        return True
    c_title = title_key_fn(cand.get("title"))
    if c_title and c_title in retracted_titles:
        for ret_cand in retracted_titles[c_title]:
            if not candidates_authors_compatible(cand, ret_cand):
                continue
            r_doi = canonical_doi(ret_cand.get("doi"))
            if (
                not c_doi
                or not r_doi
                or c_doi == r_doi
                or is_preprint_doi(c_doi)
                or is_preprint_doi(r_doi)
            ):
                return True
    return False


def find_matching_dedup_slot(
    cand: Mapping[str, Any],
    doi_key: str,
    title_key: str,
    doi_to_slot: Mapping[str, int],
    title_to_slots: Mapping[str, list[int]],
    existing_candidates: Sequence[Mapping[str, Any]],
) -> int | None:
    """Locate an existing dedup slot matching ``cand`` without collapsing distinct published DOIs."""
    if doi_key and doi_key in doi_to_slot:
        return doi_to_slot[doi_key]
    if title_key and title_key in title_to_slots:
        for slot_idx in title_to_slots[title_key]:
            prev_cand = existing_candidates[slot_idx]
            prev_doi = canonical_doi(prev_cand.get("doi"))
            if doi_key and prev_doi and doi_key != prev_doi:
                if is_preprint_doi(doi_key) == is_preprint_doi(prev_doi):
                    continue
            if not candidates_authors_compatible(cand, prev_cand):
                continue
            return slot_idx
    return None


_ELIGIBLE_DOI_KINDS: Final[tuple[tuple[int, ...], ...]] = ((0, 1, 2), (0, 2), (0, 1))


def _doi_kind(doi_key: str) -> int:
    return 0 if not doi_key else (1 if is_preprint_doi(doi_key) else 2)


class _TitleDedupIndex:
    def __init__(self) -> None:
        self._slot_kind: list[int] = []
        self._slot_surnames: list[frozenset[str]] = []
        self._slot_titles: list[set[str]] = []
        self._heaps: dict[tuple[str, int, str | None], list[int]] = {}

    def _push(self, title_key: str, slot: int, kind: int, surnames: frozenset[str]) -> None:
        heapq.heappush(self._heaps.setdefault((title_key, kind, None), []), slot)
        if not surnames:
            heapq.heappush(self._heaps.setdefault((title_key, kind, ""), []), slot)
            return
        for surname in surnames:
            heapq.heappush(self._heaps.setdefault((title_key, kind, surname), []), slot)

    def add(self, slot: int, title_key: str, kind: int, surnames: frozenset[str]) -> None:
        self._slot_kind.append(kind)
        self._slot_surnames.append(surnames)
        titles = {title_key} if title_key else set()
        self._slot_titles.append(titles)
        if title_key:
            self._push(title_key, slot, kind, surnames)

    def update(self, slot: int, title_key: str, kind: int, surnames: frozenset[str]) -> None:
        changed = kind != self._slot_kind[slot] or surnames != self._slot_surnames[slot]
        self._slot_kind[slot] = kind
        self._slot_surnames[slot] = surnames
        titles = self._slot_titles[slot]
        if changed:
            if title_key:
                titles.add(title_key)
            for tk in titles:
                self._push(tk, slot, kind, surnames)
        elif title_key and title_key not in titles:
            titles.add(title_key)
            self._push(title_key, slot, kind, surnames)

    def _peek(self, title_key: str, kind: int, key: str | None) -> int | None:
        heap = self._heaps.get((title_key, kind, key))
        while heap:
            slot = heap[0]
            if self._slot_kind[slot] == kind and (
                key is None
                or (key == "" and not self._slot_surnames[slot])
                or (key != "" and key in self._slot_surnames[slot])
            ):
                return slot
            heapq.heappop(heap)
        return None

    def find(self, title_key: str, kind: int, surnames: frozenset[str]) -> int | None:
        if not title_key:
            return None
        best: int | None = None
        keys: tuple[str | None, ...] = (None,) if not surnames else ("", *surnames)
        for target_kind in _ELIGIBLE_DOI_KINDS[kind]:
            for key in keys:
                hit = self._peek(title_key, target_kind, key)
                if hit is not None and (best is None or hit < best):
                    best = hit
        return best


def dedupe_candidate_entries[CandidateT: Mapping[str, Any], EntryT](
    entries: Sequence[EntryT],
    *,
    get_candidate: Callable[[EntryT], CandidateT],
    title_key_fn: Callable[[object], str],
    merge_entries: Callable[
        [EntryT, EntryT, Callable[[CandidateT, CandidateT], CandidateT]], EntryT
    ],
) -> list[EntryT]:
    """Single-owner deduplication preserving distinct non-preprint DOIs and merging twin metadata."""
    deduped: list[EntryT] = []
    doi_to_slot: dict[str, int] = {}
    title_index = _TitleDedupIndex()
    for entry in entries:
        cand = get_candidate(entry)
        doi_key = canonical_doi(cand.get("doi"))
        title_key = title_key_fn(cand.get("title"))
        kind = _doi_kind(doi_key)
        surnames = frozenset(candidate_author_surnames(cand))
        existing_slot = (
            doi_to_slot[doi_key]
            if (doi_key and doi_key in doi_to_slot)
            else title_index.find(title_key, kind, surnames)
        )
        if existing_slot is None:
            slot = len(deduped)
            deduped.append(entry)
            if doi_key:
                doi_to_slot[doi_key] = slot
            title_index.add(slot, title_key, kind, surnames)
            continue
        merged_entry = merge_entries(
            deduped[existing_slot], entry, merge_duplicate_candidate_metadata
        )
        deduped[existing_slot] = merged_entry
        winner_cand = get_candidate(merged_entry)
        winner_doi = canonical_doi(winner_cand.get("doi"))
        for key_doi in (doi_key, winner_doi):
            if key_doi and key_doi not in doi_to_slot:
                doi_to_slot[key_doi] = existing_slot
        title_index.update(
            existing_slot,
            title_key,
            _doi_kind(winner_doi),
            frozenset(candidate_author_surnames(winner_cand)),
        )
    return deduped
