"""CTR 13th section routing and title tokenization for the Lean wire adapter."""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from camp_cite.casing import (
    _KNOWN_ACRONYMS,
    _ROMAN_UPPER,
    _WORD_CHUNK,
    _ends_sentence_clause,
    _is_all_caps_title,
    _is_already_sentence_case,
    _is_protected_segment,
    _protected_phrase_word_indices,
    _single_letter_range_word_indices,
    _split_affixes,
    to_sentence_case,
)
from camp_cite.coerce import normalize_source_type
from camp_cite.model import SourceCard, SourceType, TitleCasing
from camp_cite.proper_nouns import geographic_phrase_word_indices, is_geographic_proper_noun
from camp_cite.styles.harvard_ctr._common import has_journal_cue

_FORBIDDEN_CLEAN_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
_QUOTED_SPAN_RE: Final[re.Pattern[str]] = re.compile(
    r'(?P<dq>"[^"\n]{1,300}"|\u201c[^\u201d\n]{1,300}\u201d)'
    r"|(?<![A-Za-z0-9])(?P<sq>'[^'\n]{1,300}'|\u2018[^\u2019\n]{1,300}\u2019)(?![A-Za-z0-9])"
)
_LEAD_PUNCT_CHARS: Final[frozenset[str]] = frozenset({"(", "["})
_TRAIL_PUNCT_CHARS: Final[frozenset[str]] = frozenset({":", ",", ";", ".", "?", "!", ")", "]"})
_ADVANCE_ONLINE_STATUSES: Final[frozenset[str]] = frozenset(
    {"in_press", "forthcoming", "advance_online"}
)
_ADVANCE_ONLINE_GENRES: Final[frozenset[str]] = frozenset(
    {"in press", "pre-proof", "preproof", "advance online", "advance_online"}
)
_SIMPLE_TYPE_SECTIONS: Final[dict[SourceType, str]] = {
    SourceType.BOOK_CHAPTER: "G1.6",
    SourceType.PREPRINT: "G2.2",
    SourceType.THESIS: "G4",
    SourceType.STANDARD: "G17.1",
    SourceType.DATASET: "G17.3",
}


def sanitize_clean_text(text: str) -> str:
    """Normalize text to NFC and strip C0, DEL/C1, and BiDi control characters."""
    if not text:
        return ""
    return _FORBIDDEN_CLEAN_TEXT_RE.sub("", unicodedata.normalize("NFC", text))


def clean_field_text(text: str) -> str:
    """Collapse internal whitespace runs after NFC normalization and control stripping."""
    if not text:
        return ""
    collapsed = " ".join(text.split())
    return sanitize_clean_text(collapsed).strip()


def _has_other_role(card: SourceCard, role: str) -> bool:
    target = role.casefold()
    return any(c.role.strip().casefold() == target for c in card.other_contributors)


def _route_book_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    medium = card.medium.strip().casefold()
    descs = " ".join(card.descriptors).casefold()
    if card.reprint_note.strip():
        return "G1.2"
    if _has_other_role(card, "narrator") or "audiobook" in f"{genre} {raw} {medium} {descs}":
        return "G1.4"
    if _has_other_role(card, "illustrator") or "graphic novel" in genre or "manga" in genre:
        return "G1.13"
    if (
        card.translators
        or _has_other_role(card, "translator")
        or card.extra.get("legacy_translator")
    ):
        return "G1.9"
    if card.original_language.strip():
        return "G1.8"
    if "multi-volume" in genre or "vol" in card.volume.strip().casefold():
        return "G1.5"
    if "ancient" in genre:
        return "G1.10"
    if "historical" in genre and (card.archive.strip() or card.collection_title.strip()):
        return "G1.11"
    if "sacred" in genre:
        return "G1.12"
    if "play" in genre:
        return "G1.14a"
    return "G1.1"


def _route_journal_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    if (
        card.published_date is not None and card.published_date.status in _ADVANCE_ONLINE_STATUSES
    ) or genre in _ADVANCE_ONLINE_GENRES:
        return "G2.2"
    if "systematic review" in genre or "cochrane" in card.container_title.casefold():
        return "G2.5"
    if "abstract" in genre:
        return "G2.3"
    return "G2.1"


def _route_news_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    if raw in {"magazine", "article_magazine"} or "magazine" in genre:
        return "G2.6"
    if "press release" in genre:
        return "G2.9"
    return "G2.7"


def _route_conference_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    if raw == "poster" or "poster" in genre:
        return "G3.5"
    if raw in {"conference_presentation", "presentation", "keynote", "speech"} or any(
        hint in genre for hint in ("unpublished", "presentation", "keynote", "lecture")
    ):
        return "G3.6"
    if card.container_title.strip() and (
        has_journal_cue(card.container_title) or card.volume.strip() or card.issue.strip()
    ):
        return "G3.4"
    if (
        "proceedings" in genre
        and not card.conference_name.strip()
        and not card.container_title.strip()
    ):
        return "G3.1"
    return "G3.2"


def _route_report_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    if "government" in genre or card.jurisdiction.strip():
        return "G9.1"
    if "company" in genre or "annual report" in genre:
        return "G9.4"
    return "G9.3"


def _route_legislation_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    jur = card.jurisdiction.strip().upper()
    if raw == "bill" or "bill" in genre:
        return "G10.4"
    if raw == "treaty" or "treaty" in genre:
        return "G13"
    if jur == "EU":
        combined = f"{genre} {card.title.casefold()}"
        if any(tok in combined for tok in ("directive", "regulation", "decision")):
            return "G11.2"
        return "G11.1"
    if (
        raw == "regulation"
        or "statutory instrument" in genre
        or card.legal_citation.strip().upper().startswith("SI ")
    ):
        return "G10.6"
    if jur and jur != "UK":
        return "G10.10"
    return "G10.5"


def _route_case_law_section(card: SourceCard) -> str:
    court_low = card.court.strip().casefold()
    if "icj" in court_low or "international court of justice" in court_low:
        return "G14"
    if card.container_title.strip() and not card.legal_citation.strip():
        return "G10.13a"
    if (
        card.published_date is not None
        and card.published_date.year is not None
        and card.published_date.year < 2002
        and card.container_title.strip()
    ):
        return "G10.13a"
    return "G10.13b"


def _route_tv_section(card: SourceCard, raw: str, genre: str) -> str:
    has_ep = bool(card.container_title.strip()) or "episode" in f"{raw} {genre}"
    is_stream = bool(card.url.strip()) or "stream" in genre
    if has_ep:
        return "G22.2b" if is_stream else "G22.1b"
    return "G22.2a" if is_stream else "G22.1a"


def _route_audiovisual_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    medium = card.medium.strip().casefold()
    combined = f"{genre} {raw} {medium} {' '.join(card.descriptors).casefold()}"
    if "podcast" in combined:
        return "G21.2"
    if "radio" in f"{genre} {medium}":
        return "G21.1"
    if "webinar" in combined or "online presentation" in genre:
        return "G22.5"
    if "dvd" in combined or "blu-ray" in combined:
        return "G22.3c"
    if raw in {"tv_episode", "tv_programme", "broadcast"} or any(
        tok in genre for tok in ("tv", "television", "episode", "broadcast")
    ):
        return _route_tv_section(card, raw, genre)
    is_film = raw in {"film", "movie", "motion_picture"} or "film" in genre or "movie" in genre
    if is_film or (_has_other_role(card, "director") and not card.url.strip()):
        return "G22.3b" if (card.url.strip() or "stream" in genre) else "G22.3a"
    return "G22.4" if (raw == "video" or card.url.strip()) else "G22.3a"


def _route_software_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    medium = card.medium.strip().casefold()
    if raw in {"ai", "llm", "generative_ai"} or "ai" in genre.split():
        return "G33.3a" if card.url.strip() else "G33.1"
    if raw in {"mobile_app", "app"} or "mobile app" in genre or "app" in medium.split():
        return "G23.3"
    if "game" in genre or "game" in medium:
        return "G23.1"
    return "G23.2"


def _route_webpage_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    raw = card.raw_source_type.strip().casefold().replace("-", "_")
    if raw in {"blog", "blog_post", "post_weblog", "weblog"} or "blog" in genre or "vlog" in genre:
        return "G24.6"
    if "wiki" in genre or "wikipedia" in card.container_title.casefold():
        return "G24.7"
    if not card.authors and not card.title.strip():
        return "G24.5"
    if not card.authors:
        return "G24.3"
    if card.published_date is None or card.published_date.status == "no_date":
        return "G24.4"
    if len(card.authors) == 1 and card.authors[0].is_organisation:
        return "G24.2"
    return "G24.1"


def _route_social_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    if (not card.title.strip() and not card.url.strip()) or "site" in genre or "profile" in genre:
        return "G26.1"
    return "G26.2"


def _route_other_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    medium = card.medium.strip().casefold()
    if card.recipient.strip() or "personal communication" in genre or "email" in medium:
        return "G32"
    if "unpublished" in genre:
        return "G29"
    if card.url.strip() and not card.publisher.strip():
        return "G24.1" if card.authors else "G24.3"
    return "G1.1"


def resolve_ctr_section(card: SourceCard) -> str:
    """Resolve a SourceCard to its verified CTR 13th Lean section code."""
    explicit = clean_field_text(card.ctr_section) or clean_field_text(
        card.extra.get("ctr_section", "")
    )
    if explicit:
        return explicit
    stype = normalize_source_type(card.source_type)
    simple = _SIMPLE_TYPE_SECTIONS.get(stype)
    if simple is not None:
        return simple
    routers = {
        SourceType.BOOK: _route_book_section,
        SourceType.JOURNAL_ARTICLE: _route_journal_section,
        SourceType.NEWS_ARTICLE: _route_news_section,
        SourceType.CONFERENCE_PAPER: _route_conference_section,
        SourceType.REPORT: _route_report_section,
        SourceType.LEGISLATION: _route_legislation_section,
        SourceType.CASE_LAW: _route_case_law_section,
        SourceType.AUDIOVISUAL: _route_audiovisual_section,
        SourceType.SOFTWARE: _route_software_section,
        SourceType.WEBPAGE: _route_webpage_section,
        SourceType.SOCIAL_MEDIA: _route_social_section,
        SourceType.OTHER: _route_other_section,
    }
    return routers[stype](card)


def _peel_word_punct(word: str) -> tuple[list[str], str, list[str]]:
    lead: list[str] = []
    trail: list[str] = []
    core = word
    while core and core[0] in _LEAD_PUNCT_CHARS:
        lead.append(core[0])
        core = core[1:]
    while core and core[-1] in _TRAIL_PUNCT_CHARS:
        trail.append(core[-1])
        core = core[:-1]
    trail.reverse()
    return lead, core, trail


def _is_pure_acronym(core: str, *, all_caps: bool) -> bool:
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) < 2 or not all(ch.isupper() for ch in letters):
        return False
    if core in _KNOWN_ACRONYMS:
        return True
    if _ROMAN_UPPER.fullmatch(core) is not None:
        return False
    if not all_caps:
        return True
    return len(letters) >= 3 and not any(ch in "AEIOUY" for ch in letters)


def _classify_word_token(
    core: str,
    *,
    is_first: bool,
    after_sentence_end: bool,
    phrase_protected: bool,
    prev_core: str,
    all_caps: bool,
    already_sentence: bool,
) -> tuple[str, str]:
    if _is_pure_acronym(core, all_caps=all_caps):
        return ("acronym", core)
    if (
        phrase_protected
        or (not all_caps and is_geographic_proper_noun(core))
        or _is_protected_segment(core, prev_core=prev_core, all_caps_input=all_caps)
    ):
        return ("properNoun", core)
    if after_sentence_end and core[0].isupper():
        return ("properNoun", core)
    if already_sentence and not is_first and core[0].isupper():
        return ("properNoun", core)
    if "-" in core or "\u2010" in core or "\u2011" in core:
        converted = to_sentence_case(core, capitalize_after_colon=False)
        if not is_first and core[0].isupper() and converted[0].isupper():
            converted = converted[0].lower() + converted[1:]
        if any(ch.isupper() for ch in converted[1:]):
            return ("properNoun", converted)
    return ("plainWord", core)


def _tokenize_plain_segment(
    segment: str,
    *,
    title_casing: TitleCasing,
    all_caps: bool,
    already_sentence: bool,
    is_first_ref: list[bool],
    after_sentence_ref: list[bool],
    out: list[dict[str, str]],
) -> None:
    chunks = _WORD_CHUNK.split(segment)
    range_protected = _single_letter_range_word_indices(chunks)
    phrase_protected = (
        range_protected
        if all_caps
        else (
            _protected_phrase_word_indices(chunks)
            | geographic_phrase_word_indices(chunks, _split_affixes)
            | range_protected
        )
    )
    prev_core = ""
    for idx, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        lead, core, trail = _peel_word_punct(chunk)
        for ch in lead:
            out.append({"kind": "punct", "text": ch})
        if core:
            kind, text = _classify_word_token(
                core,
                is_first=is_first_ref[0],
                after_sentence_end=after_sentence_ref[0],
                phrase_protected=idx in phrase_protected,
                prev_core=prev_core,
                all_caps=all_caps,
                already_sentence=already_sentence or title_casing == "sentence",
            )
            out.append({"kind": kind, "text": text})
            is_first_ref[0] = False
            prev_core = core
        for ch in trail:
            out.append({"kind": "punct", "text": ch})
        after_sentence_ref[0] = _ends_sentence_clause(
            chunk, core, "".join(trail), capitalize_after_colon=False
        )


def tokenize_title_for_lean(
    title: str,
    subtitle: str = "",
    title_casing: TitleCasing = "raw",
) -> list[dict[str, str]]:
    """Tokenize a work title and optional subtitle into Lean ``TitleToken[]`` dicts."""
    clean_title = clean_field_text(title)
    clean_sub = clean_field_text(subtitle)
    if clean_title and clean_sub:
        sep = " " if clean_title[-1] in ":?!" else ": "
        full = f"{clean_title}{sep}{clean_sub}"
    else:
        full = clean_title or clean_sub
    if not full:
        return []

    all_caps = _is_all_caps_title(full)
    full_chunks = _WORD_CHUNK.split(full)
    full_protected = (
        _single_letter_range_word_indices(full_chunks)
        if all_caps
        else (
            _protected_phrase_word_indices(full_chunks)
            | geographic_phrase_word_indices(full_chunks, _split_affixes)
            | _single_letter_range_word_indices(full_chunks)
        )
    )
    already_sentence = title_casing == "sentence" or (
        title_casing == "raw"
        and _is_already_sentence_case(
            full_chunks,
            all_caps=all_caps,
            protected_indices=full_protected,
            capitalize_after_colon=False,
        )
    )

    tokens: list[dict[str, str]] = []
    is_first_ref = [True]
    after_sentence_ref = [False]
    pos = 0
    for match in _QUOTED_SPAN_RE.finditer(full):
        if match.start() > pos:
            _tokenize_plain_segment(
                full[pos : match.start()],
                title_casing=title_casing,
                all_caps=all_caps,
                already_sentence=already_sentence,
                is_first_ref=is_first_ref,
                after_sentence_ref=after_sentence_ref,
                out=tokens,
            )
        span_text = sanitize_clean_text(match.group(0))
        if span_text:
            tokens.append({"kind": "quotedSpan", "text": span_text})
            is_first_ref[0] = False
            after_sentence_ref[0] = False
        pos = match.end()
    if pos < len(full):
        _tokenize_plain_segment(
            full[pos:],
            title_casing=title_casing,
            all_caps=all_caps,
            already_sentence=already_sentence,
            is_first_ref=is_first_ref,
            after_sentence_ref=after_sentence_ref,
            out=tokens,
        )
    return tokens
