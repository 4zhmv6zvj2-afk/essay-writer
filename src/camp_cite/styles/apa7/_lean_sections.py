"""APA 7th Edition section routing for the Lean 4 wire adapter."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.coerce import normalize_source_type
from camp_cite.identifiers import canonical_url
from camp_cite.model import SourceCard, SourceType
from camp_cite.styles._style_common import display_doi
from camp_cite.styles.apa7._classify import (
    is_ai_chat_software,
    is_av_episode,
    is_blog_post,
    is_general_ai_tool,
    is_manuscript,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

__all__ = ["resolve_apa_section"]

_SIMPLE_APA_SECTIONS: Final[dict[SourceType, str]] = {
    SourceType.CONFERENCE_PAPER: "10.5_proceedings",
    SourceType.DATASET: "10.9",
    SourceType.STANDARD: "10.4_standard",
    SourceType.SOCIAL_MEDIA: "10.15",
    SourceType.CASE_LAW: "11.4",
    SourceType.LEGISLATION: "11.5",
    SourceType.OTHER: "other",
}
_REFERENCE_WORK_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "encyclopedia",
        "dictionary",
        "entry_encyclopedia",
        "entry_dictionary",
        "encyclopedia_entry",
        "dictionary_entry",
        "reference_work",
    }
)
_REVIEW_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {"review", "review_book", "book_review", "film_review"}
)
_MUSIC_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "music",
        "song",
        "album",
        "audio_recording",
        "sound_recording",
        "music_recording",
        "musical_recording",
        "track",
    }
)
_NON_MUSIC_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "podcast",
        "podcast_episode",
        "tv_episode",
        "tv_programme",
        "film",
        "movie",
        "motion_picture",
        "video",
        "webinar",
    }
)
_MUSIC_GENRE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:music|musical\s++recording|music\s++recording|audio\s++recording|sound\s++recording|songs?|albums?|track)\b",
    re.IGNORECASE,
)
_NON_MUSIC_AV_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:podcast|podcasts|video|videos|film|films|movie|movies|motion\s++picture|episode|episodes|tv|television|webinar)\b",
    re.IGNORECASE,
)


def _norm_raw_type(card: SourceCard) -> str:
    return card.raw_source_type.strip().casefold().replace("-", "_").replace(" ", "_")


def _is_review_card(card: SourceCard) -> bool:
    if clean_field_text(str(card.extra.get("reviewed_title", "") or "")):
        return True
    raw = _norm_raw_type(card)
    if raw in _REVIEW_RAW_TYPES:
        return True
    genre = card.genre.strip().casefold()
    return genre.startswith("review of ")


def _route_journal_section(card: SourceCard) -> str:
    if _is_review_card(card):
        return "10.7"
    return "10.1"


def _route_book_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    if raw in _REFERENCE_WORK_RAW_TYPES or "encyclopedia" in genre or "dictionary" in genre:
        return "10.2_reference_work"
    return "10.2"


def _route_chapter_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    if raw in _REFERENCE_WORK_RAW_TYPES or "encyclopedia" in genre or "dictionary" in genre:
        return "10.2_reference_work"
    return "10.3"


def _route_news_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    if raw == "press_release" or "press release" in genre:
        return "10.4_press_release"
    if raw in {"magazine", "article_magazine"} or "magazine" in genre:
        return "10.1_magazine"
    return "10.1_newspaper"


def _route_report_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    if raw == "press_release" or "press release" in genre:
        return "10.4_press_release"
    if raw == "standard" or "standard" in genre:
        return "10.4_standard"
    return "10.4"


def _route_conference_section(card: SourceCard) -> str:
    return "10.5_proceedings" if card.container_title.strip() else "10.5_presentation"


def _route_thesis_section(card: SourceCard) -> str:
    has_published = bool(card.archive.strip() or display_doi(card.doi) or canonical_url(card.url))
    return "10.6_published" if has_published else "10.6_unpublished"


def _route_preprint_section(card: SourceCard) -> str:
    genre = card.genre.strip().casefold()
    if is_manuscript(card) or "unpublished manuscript" in genre:
        return "10.8_manuscript"
    return "10.8_preprint"


def _route_software_section(card: SourceCard) -> str:
    if is_ai_chat_software(card):
        return "10.10_ai_chat"
    if is_general_ai_tool(card):
        return "10.10_ai_tool"
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    medium = card.medium.strip().casefold()
    if raw in {"mobile_app", "app"} or "mobile app" in genre or "app" in medium.split():
        return "10.10_app"
    return "10.10_software"


def _is_music_recording(card: SourceCard) -> bool:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    if raw in _NON_MUSIC_RAW_TYPES or _NON_MUSIC_AV_RE.search(genre) is not None:
        return False
    roles = {
        c.role.strip().casefold().replace("-", "_").replace(" ", "_")
        for c in (*card.authors, *card.other_contributors)
    }
    if "host" in roles or "director" in roles:
        return False
    if raw in _MUSIC_RAW_TYPES:
        return True
    return _MUSIC_GENRE_RE.search(genre) is not None


def _route_audiovisual_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip().casefold()
    roles = {
        c.role.strip().casefold().replace("-", "_").replace(" ", "_")
        for c in (*card.authors, *card.other_contributors)
    }
    if _is_music_recording(card):
        return "10.13_music"
    if is_av_episode(card):
        if raw in {"podcast", "podcast_episode"} or "podcast" in genre or "host" in roles:
            return "10.13_podcast_episode"
        return "10.12_tv_episode"
    if raw == "webinar":
        return "10.14_video"
    if (
        raw in {"film", "movie", "motion_picture"}
        or "film" in genre
        or "movie" in genre
        or "director" in roles
    ):
        return "10.12_film"
    if raw == "podcast" or "podcast" in genre or "host" in roles:
        return "10.13_podcast"
    return "10.14_video"


def resolve_apa_section(card: SourceCard) -> str:
    """Resolve a ``SourceCard`` to its ``CampCite.APA7.APASection`` wire code."""
    explicit = clean_field_text(str(card.extra.get("apa_section", "") or ""))
    if explicit:
        return explicit
    if is_blog_post(card):
        return "10.1_blog"
    stype = normalize_source_type(card.source_type)
    routers = {
        SourceType.JOURNAL_ARTICLE: _route_journal_section,
        SourceType.BOOK: _route_book_section,
        SourceType.BOOK_CHAPTER: _route_chapter_section,
        SourceType.NEWS_ARTICLE: _route_news_section,
        SourceType.REPORT: _route_report_section,
        SourceType.CONFERENCE_PAPER: _route_conference_section,
        SourceType.THESIS: _route_thesis_section,
        SourceType.PREPRINT: _route_preprint_section,
        SourceType.SOFTWARE: _route_software_section,
        SourceType.AUDIOVISUAL: _route_audiovisual_section,
    }
    router = routers.get(stype)
    if router is not None:
        return router(card)
    if stype == SourceType.WEBPAGE:
        return "10.16"
    if stype == SourceType.OTHER and _is_music_recording(card):
        return "10.13_music"
    return _SIMPLE_APA_SECTIONS.get(stype, "other")
