"""CTR 13th section routing and clean-text helpers for the Lean wire adapter."""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from camp_cite.coerce import FORBIDDEN_CONTROL_RANGE, normalize_source_type, strip_control_and_bidi
from camp_cite.model import SourceCard, SourceType
from camp_cite.styles.harvard_ctr._common import has_journal_cue
from camp_cite.styles.harvard_ctr._lean_sections_specialist import (
    resolve_specialist_av,
    resolve_specialist_case_law,
    resolve_specialist_ctr_section,
    resolve_specialist_legislation,
    resolve_specialist_software,
)

_FORBIDDEN_CLEAN_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"[\x00-\x1f{FORBIDDEN_CONTROL_RANGE}]"
)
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
    collapsed = " ".join(strip_control_and_bidi(text).split())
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
    if "preprint" in genre:
        return "G2.2"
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
    if (specialist := resolve_specialist_legislation(card)) is not None:
        return specialist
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
    if (specialist := resolve_specialist_case_law(card)) is not None:
        return specialist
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
    container = card.container_title.strip()
    has_distinct_container = bool(container) and (
        container.casefold() != card.title.strip().casefold()
    )
    has_ep = has_distinct_container or "episode" in f"{raw} {genre}"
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
    if (specialist := resolve_specialist_av(card)) is not None:
        return specialist
    if "webinar" in combined or "online presentation" in genre:
        return "G22.5"
    if "dvd" in combined or "blu-ray" in combined:
        return "G22.3c"
    if raw in {"tv_episode", "tv_programme", "broadcast"} or any(
        tok in f"{genre} {card.part_label.casefold()}"
        for tok in ("tv", "television", "episode", "season", "broadcast")
    ):
        return _route_tv_section(card, raw, genre)
    is_film = raw in {"film", "movie", "motion_picture"} or "film" in genre or "movie" in genre
    if is_film or (_has_other_role(card, "director") and not card.url.strip()):
        return "G22.3b" if (card.url.strip() or "stream" in genre) else "G22.3a"
    return "G22.4" if (raw == "video" or card.url.strip()) else "G22.3a"


def _route_software_section(card: SourceCard) -> str:
    if (specialist := resolve_specialist_software(card)) is not None:
        return specialist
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
    descs = " ".join(card.descriptors).casefold()
    if raw in {"blog", "blog_post", "post_weblog", "weblog"} or "blog" in genre or "vlog" in genre:
        return "G24.6"
    if (
        raw in {"wiki", "wiki_entry", "wiki_article"}
        or "wiki" in genre
        or "wiki" in descs
        or "wiki" in card.container_title.casefold()
        or "/wiki/" in card.url.casefold()
    ):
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


def _route_other_container_section(card: SourceCard) -> str:
    has_no_journal_meta = (
        not card.volume.strip()
        and not card.issue.strip()
        and not card.article_number.strip()
        and not has_journal_cue(card.container_title)
    )
    if card.editors or (card.publisher.strip() and has_no_journal_meta):
        return "G1.6"
    if card.url.strip() and not card.doi.strip() and has_no_journal_meta:
        return "G2.7"
    return _route_journal_section(card)


def _route_other_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    medium = card.medium.strip().casefold()
    if card.recipient.strip() or "personal communication" in genre or "email" in medium:
        return "G32"
    if "unpublished" in genre:
        return "G29"
    if "preprint" in genre:
        return "G2.2"
    if card.container_title.strip():
        return _route_other_container_section(card)
    if card.url.strip() and not card.publisher.strip() and not card.doi.strip():
        return "G24.1" if card.authors else "G24.3"
    return _route_book_section(card)


def resolve_ctr_section(card: SourceCard) -> str:
    """Resolve a SourceCard to its verified CTR 13th Lean section code."""
    explicit = clean_field_text(card.ctr_section) or clean_field_text(
        card.extra.get("ctr_section", "")
    )
    if explicit:
        return explicit
    stype = normalize_source_type(card.source_type)
    if (specialist := resolve_specialist_ctr_section(card, stype)) is not None:
        return specialist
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
