"""UNSW Australian Harvard section routing for the Lean 4 wire adapter."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.coerce import normalize_handle, normalize_source_type
from camp_cite.model import Contributor, SourceCard, SourceType
from camp_cite.styles._author_common import normalize_role
from camp_cite.styles._shared_helpers import is_ai_chat_software, is_general_ai_tool
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

__all__ = [
    "harvard_au_lean_primary_creators",
    "is_harvard_au_film",
    "is_harvard_au_title_led_av",
    "is_harvard_au_tv_episode",
    "resolve_harvard_au_section",
]

_FILM_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:motion\s++picture|film|movie|documentary)\b",
    re.IGNORECASE,
)
_FILM_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {"film", "movie", "motion_picture", "documentary"}
)
_TV_RAW_TYPES: Final[frozenset[str]] = frozenset({"tv_programme", "tv_episode", "broadcast"})
_TV_GENRE_TOKENS: Final[tuple[str, ...]] = (
    "television",
    "tv program",
    "tv programme",
    "tv series",
)
_OFFICIAL_PUB_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "government_publication",
        "government_report",
        "official_publication",
        "parliamentary_paper",
        "parliamentary_report",
        "command_paper",
        "white_paper",
        "green_paper",
    }
)
_OFFICIAL_PUB_GENRE_TOKENS: Final[tuple[str, ...]] = (
    "government publication",
    "government report",
    "official publication",
    "parliamentary paper",
    "parliamentary report",
)
_SIMPLE_HARVARD_AU_SECTIONS: Final[dict[SourceType, str]] = {
    SourceType.JOURNAL_ARTICLE: "unsw_journal",
    SourceType.BOOK: "unsw_book",
    SourceType.BOOK_CHAPTER: "unsw_book_chapter",
    SourceType.REPORT: "unsw_report",
    SourceType.THESIS: "unsw_thesis",
    SourceType.NEWS_ARTICLE: "unsw_newspaper",
    SourceType.WEBPAGE: "unsw_webpage",
    SourceType.SOCIAL_MEDIA: "unsw_social_media",
    SourceType.PREPRINT: "apa_preprint",
    SourceType.DATASET: "agps6_dataset",
    SourceType.STANDARD: "agps6_standard",
    SourceType.CASE_LAW: "aglc_case",
    SourceType.LEGISLATION: "aglc_legislation",
    SourceType.OTHER: "agps6_other",
}


def _norm_raw(card: SourceCard) -> str:
    return card.raw_source_type.strip().casefold().replace("-", "_").replace(" ", "_")


def _norm_genre(card: SourceCard) -> str:
    return card.genre.strip("[]").strip().casefold()


def is_harvard_au_film(card: SourceCard) -> bool:
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    raw = _norm_raw(card)
    genre = _norm_genre(card)
    if raw in _FILM_RAW_TYPES or _FILM_WORD_RE.search(genre) is not None:
        return True
    return (
        not card.authors
        and not genre
        and any(normalize_role(c.role) == "director" for c in card.other_contributors)
    )


def _is_tv_av(card: SourceCard) -> bool:
    raw = _norm_raw(card)
    genre = _norm_genre(card)
    return raw in _TV_RAW_TYPES or any(tok in genre for tok in _TV_GENRE_TOKENS)


def is_harvard_au_tv_episode(card: SourceCard) -> bool:
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL or not _is_tv_av(card):
        return False
    raw = _norm_raw(card)
    genre = _norm_genre(card)
    return bool(
        card.container_title.strip()
        and (raw == "tv_episode" or "episode" in genre or bool(card.part_label.strip()))
    )


def is_harvard_au_title_led_av(card: SourceCard) -> bool:
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    if is_harvard_au_film(card) or _is_tv_av(card):
        return True
    return not card.authors and not normalize_handle(card.handle)


def harvard_au_lean_primary_creators(card: SourceCard) -> tuple[tuple[Contributor, ...], str]:
    """Return ``(contributors, role_label)`` for UNSW Harvard primary author disambiguation."""
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return ((), "")
    if stype == SourceType.AUDIOVISUAL and is_harvard_au_title_led_av(card):
        return ((), "")
    if card.authors:
        return (card.authors, "")
    if stype in {SourceType.SOCIAL_MEDIA, SourceType.AUDIOVISUAL}:
        handle = normalize_handle(card.handle)
        if handle:
            return ((Contributor(literal=handle, is_mononym=True),), "")
    if card.editors and stype not in {SourceType.BOOK_CHAPTER, SourceType.CONFERENCE_PAPER}:
        label = "ed." if len(card.editors) == 1 else "eds"
        return (card.editors, label)
    return ((), "")


def _route_conference_section(card: SourceCard) -> str:
    return (
        "agps6_conference_published"
        if card.container_title.strip()
        else "unsw_conference_unpublished"
    )


def _route_software_section(card: SourceCard) -> str:
    if is_ai_chat_software(card):
        return "unsw_ai_chat"
    if is_general_ai_tool(card):
        return "unsw_ai_tool"
    raw = _norm_raw(card)
    genre = _norm_genre(card)
    medium = card.medium.strip().casefold()
    if raw in {"mobile_app", "app"} or "mobile app" in genre or "app" in medium.split():
        return "apa_mobile_app"
    return "apa_software"


def _route_audiovisual_section(card: SourceCard) -> str:
    if is_harvard_au_film(card):
        return "unsw_film"
    if _is_tv_av(card):
        return "unsw_tv_episode" if is_harvard_au_tv_episode(card) else "unsw_tv_program"
    if _norm_raw(card) == "podcast" or "podcast" in _norm_genre(card):
        return "unsw_podcast"
    return "unsw_online_video"


def resolve_harvard_au_section(card: SourceCard) -> str:
    """Resolve a ``SourceCard`` to its ``HarvardAUSection`` wire code."""
    explicit = clean_field_text(
        str(card.extra.get("harvard_au_section", "") or card.extra.get("unsw_section", "") or "")
    )
    if explicit:
        return explicit
    stype = normalize_source_type(card.source_type)
    if stype == SourceType.CONFERENCE_PAPER:
        return _route_conference_section(card)
    if stype == SourceType.SOFTWARE:
        return _route_software_section(card)
    if stype == SourceType.AUDIOVISUAL:
        return _route_audiovisual_section(card)
    if stype == SourceType.OTHER:
        raw = _norm_raw(card)
        genre = _norm_genre(card)
        if raw in _OFFICIAL_PUB_RAW_TYPES or any(
            tok in genre for tok in _OFFICIAL_PUB_GENRE_TOKENS
        ):
            return "unsw_report"
    return _SIMPLE_HARVARD_AU_SECTIONS.get(stype, "agps6_other")
