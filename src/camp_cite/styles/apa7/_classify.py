"""Source-type support sets and lightweight classifiers for APA 7th Edition."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.coerce import normalize_source_type
from camp_cite.model import SourceCard, SourceType
from camp_cite.styles._shared_helpers import (
    clean_genre_key,
)
from camp_cite.styles._shared_helpers import (
    is_ai_chat_software as is_ai_chat_software,
)
from camp_cite.styles._shared_helpers import (
    is_general_ai_tool as is_general_ai_tool,
)
from camp_cite.styles.apa7._author_text import clean_str

__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "RESERVED_SOURCE_TYPES",
    "is_ai_chat_software",
    "is_av_episode",
    "is_blog_post",
    "is_general_ai_tool",
    "is_manuscript",
    "is_supported_source_type",
]

CORE_SUPPORTED_SOURCE_TYPES: frozenset[SourceType] = frozenset(SourceType)
RESERVED_SOURCE_TYPES: frozenset[SourceType] = frozenset()

_BLOG_TYPE_ALIASES: Final[frozenset[str]] = frozenset(
    {"post-weblog", "blog", "blog_post", "weblog"}
)
_MANUSCRIPT_TYPE_ALIASES: Final[frozenset[str]] = frozenset({"manuscript"})
_AV_PLATFORMS: Final[frozenset[str]] = frozenset(
    {
        "youtube",
        "vimeo",
        "ted",
        "ted talks",
        "ted conferences",
        "dailymotion",
        "bilibili",
        "tiktok",
        "twitch",
        "netflix",
        "bbc iplayer",
        "spotify",
        "apple podcasts",
        "google podcasts",
        "amazon music",
        "audible",
        "soundcloud",
        "stitcher",
        "overcast",
        "pocket casts",
        "hbo",
        "hbo max",
        "max",
        "disney+",
        "disney plus",
        "amazon prime",
        "prime video",
        "hulu",
        "apple tv",
        "apple tv+",
        "paramount+",
        "peacock",
        "bbc",
        "itv",
        "itvx",
        "channel 4",
        "sky",
        "cbs",
        "nbc",
        "abc",
        "fox",
        "pbs",
        "npr",
        "coursera",
        "edx",
        "linkedin learning",
        "zoom",
        "microsoft teams",
        "panopto",
        "echo360",
        "kanopy",
        "mubi",
        "internet archive",
    }
)
_AV_STANDALONE_GENRES: Final[frozenset[str]] = frozenset(
    {
        "film",
        "movie",
        "video",
        "online video",
        "webinar",
        "motion picture",
        "audio podcast",
        "video podcast",
        "podcast",
        "tv series",
        "television series",
        "tv programme",
        "tv program",
        "television programme",
        "television program",
        "streaming series",
        "miniseries",
        "documentary",
        "ted talk",
        "lecture",
        "speech",
        "audiobook",
        "album",
        "song",
        "music video",
        "broadcast",
        "radio broadcast",
        "tv broadcast",
    }
)
_AV_EPISODE_PART_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:season|series|ep(?:isode)?|no\.?|number|part|vol\.?|s\d{1,3}e\d{1,3})\b",
    re.IGNORECASE,
)


def is_supported_source_type(raw_type: SourceType | str) -> bool:
    """True when APA 7th ships a verified template (or general ``other`` fallback)."""
    return normalize_source_type(raw_type) in CORE_SUPPORTED_SOURCE_TYPES


def is_blog_post(card: SourceCard) -> bool:
    """True when ``card`` represents a blog post (``post-weblog`` / ``blog``)."""
    raw = clean_str(card.source_type).casefold()
    if raw in _BLOG_TYPE_ALIASES:
        return True
    return clean_str(card.raw_source_type).casefold() in _BLOG_TYPE_ALIASES


def is_manuscript(card: SourceCard) -> bool:
    """True when ``card`` represents an unpublished manuscript (``manuscript``)."""
    raw = clean_str(card.source_type).casefold()
    if raw in _MANUSCRIPT_TYPE_ALIASES:
        return True
    return clean_str(card.raw_source_type).casefold() in _MANUSCRIPT_TYPE_ALIASES


def is_av_episode(card: SourceCard) -> bool:
    """True when an APA audiovisual card is a TV/podcast episode inside a series container."""
    container = clean_str(card.container_title)
    if not container:
        return False
    genre_low = clean_genre_key(card.genre)
    desc_lows = [clean_genre_key(d) for d in card.descriptors]
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    if (
        "episode" in genre_low
        or any("episode" in d for d in desc_lows)
        or raw_type in {"tv_episode", "podcast_episode"}
    ):
        return True
    part_label = clean_str(card.part_label)
    if part_label and _AV_EPISODE_PART_RE.search(part_label):
        return True
    if genre_low in _AV_STANDALONE_GENRES or genre_low.endswith((" talk", " series", " podcast")):
        return False
    if not genre_low and any(d in _AV_STANDALONE_GENRES for d in desc_lows):
        return False
    if container.casefold() in _AV_PLATFORMS:
        return False
    if (
        not genre_low
        and not part_label
        and raw_type
        in {
            "film",
            "movie",
            "video",
            "webinar",
            "motion_picture",
            "podcast",
            "broadcast",
            "tv_programme",
        }
    ):
        return False
    return True
