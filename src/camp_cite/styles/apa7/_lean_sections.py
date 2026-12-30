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
    SourceType.OTHER: "other",
}
_TEST_SCALE_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "test",
        "psychological_test",
        "psychometric_test",
        "scale",
        "psychological_scale",
        "psychometric_scale",
        "inventory",
        "psychological_inventory",
        "assessment_instrument",
        "measurement_instrument",
        "personality_inventory",
        "clinical_scale",
        "rating_scale",
        "questionnaire",
    }
)
_TEST_SCALE_EXACT_GENRES: Final[frozenset[str]] = frozenset(
    {
        "test",
        "scale",
        "inventory",
        "questionnaire",
        "psychological test",
        "psychometric test",
        "psychometric scale",
        "psychological scale",
        "psychological inventory",
        "measurement instrument",
        "assessment instrument",
    }
)
_TEST_SCALE_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:psychological\s++(?:test|scale|inventory|assessment)"
    r"|psychometric\s++(?:test|scale|inventory|instrument)"
    r"|measurement\s++instrument|assessment\s++instrument"
    r"|diagnostic\s++instrument|personality\s++inventory"
    r"|clinical\s++scale|rating\s++scale|intelligence\s++test"
    r"|aptitude\s++test|screening\s++instrument)\b",
    re.IGNORECASE,
)
_NON_PSYCH_TEST_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:clinical\s++trial|blood\s++test|lab(?:oratory)?\s++test"
    r"|software\s++test(?:ing)?|unit\s++test|integration\s++test"
    r"|a/b\s++test|stress\s++test|load\s++test|benchmark\s++test"
    r"|usability\s++test|covid\s++test|pcr\s++test|drug\s++test"
    r"|economy\s++of\s++scale|large\s++scale|small\s++scale|full\s++scale"
    r"|warehouse\s++inventory|supply\s++inventory|carbon\s++inventory"
    r"|emissions?\s++inventory)\b",
    re.IGNORECASE,
)
_CONSTITUTION_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {"constitution", "constitutional_provision", "us_constitution", "state_constitution"}
)
_ADMIN_REG_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "regulation",
        "administrative_regulation",
        "federal_regulation",
        "state_regulation",
        "executive_order",
        "cfr",
        "federal_register",
    }
)
_LEG_HISTORY_RAW_TYPES: Final[frozenset[str]] = frozenset(
    {
        "bill",
        "unenacted_bill",
        "resolution",
        "legislative_hearing",
        "congressional_hearing",
        "hearing",
        "testimony",
        "legislative_history",
        "legislative_material",
    }
)
_CONSTITUTION_TITLE_RE: Final[re.Pattern[str]] = re.compile(r"\bconst\.", re.IGNORECASE)
_CONSTITUTION_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\bconstitutions?\b", re.IGNORECASE)
_STATUTE_TITLE_GUARD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:act|bill|statute|ordinance)\b", re.IGNORECASE
)
_CONSTITUTION_CIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:art\.|amend\.|cl\.)|§", re.IGNORECASE
)
_ADMIN_REG_GENRE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:administrative\s++regulation|federal\s++regulation|state\s++regulation"
    r"|statutory\s++regulation|executive\s++order|federal\s++register"
    r"|code\s++of\s++federal\s++regulations|c\.f\.r\.|cfr\b)",
    re.IGNORECASE,
)
_ADMIN_REG_CIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:c\.f\.r\.|fed\.\s++reg\.)", re.IGNORECASE
)
_EXEC_ORDER_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"^exec(?:utive)?\.?\s++order\b", re.IGNORECASE
)
_LEG_HISTORY_GENRE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:unenacted\s++bill|legislative\s++bill|congressional\s++bill|bill"
    r"|resolution|congressional\s++hearing|legislative\s++hearing"
    r"|senate\s++hearing|house\s++hearing|committee\s++hearing"
    r"|hearing|testimony|legislative\s++history|legislative\s++material)\b",
    re.IGNORECASE,
)
_LEG_HISTORY_CIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:h\.r\.|s\.\s*+res\.|h\.r\.\s*+res\.|h\.j\.\s*+res\.|s\.j\.\s*+res\."
    r"|\d+(?:st|nd|rd|th)\s++cong\.)",
    re.IGNORECASE,
)
_TEST_SCALE_ELIGIBLE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.OTHER,
        SourceType.DATASET,
        SourceType.REPORT,
        SourceType.BOOK,
        SourceType.WEBPAGE,
    }
)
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


def _is_test_scale(card: SourceCard, stype: SourceType) -> bool:
    if stype not in _TEST_SCALE_ELIGIBLE_TYPES:
        return False
    genre = card.genre.strip("[]").strip().casefold()
    descs = [d.strip("[]").strip().casefold() for d in card.descriptors if d.strip()]
    combined = " ".join((genre, *descs))
    if _NON_PSYCH_TEST_RE.search(combined) is not None:
        return False
    if _norm_raw_type(card) in _TEST_SCALE_RAW_TYPES:
        return True
    if _TEST_SCALE_PHRASE_RE.search(combined) is not None:
        return True
    if stype in {SourceType.OTHER, SourceType.DATASET}:
        if genre in _TEST_SCALE_EXACT_GENRES:
            return True
        if any(d in _TEST_SCALE_EXACT_GENRES for d in descs):
            return True
    return False


def _route_legislation_section(card: SourceCard) -> str:
    raw = _norm_raw_type(card)
    genre = card.genre.strip("[]").strip().casefold()
    descs = " ".join(d.strip("[]").strip().casefold() for d in card.descriptors)
    meta = f"{genre} {descs}".strip()
    title = card.title.strip()
    legal_cit = card.legal_citation.strip()

    if (
        raw in _CONSTITUTION_RAW_TYPES
        or _CONSTITUTION_WORD_RE.search(meta) is not None
        or _CONSTITUTION_TITLE_RE.search(title) is not None
        or (
            _CONSTITUTION_WORD_RE.search(title) is not None
            and _STATUTE_TITLE_GUARD_RE.search(title) is None
            and _CONSTITUTION_CIT_RE.search(legal_cit) is not None
        )
    ):
        return "11.6"
    if (
        raw in _ADMIN_REG_RAW_TYPES
        or genre == "regulation"
        or _ADMIN_REG_GENRE_RE.search(meta) is not None
        or _ADMIN_REG_CIT_RE.search(legal_cit) is not None
        or _EXEC_ORDER_TITLE_RE.search(title) is not None
    ):
        return "11.7"
    if (
        raw in _LEG_HISTORY_RAW_TYPES
        or _LEG_HISTORY_GENRE_RE.search(meta) is not None
        or _LEG_HISTORY_CIT_RE.search(legal_cit) is not None
    ):
        return "11.8"
    return "11.5"


def resolve_apa_section(card: SourceCard) -> str:
    """Resolve a ``SourceCard`` to its ``CampCite.APA7.APASection`` wire code."""
    explicit = clean_field_text(str(card.extra.get("apa_section", "") or ""))
    if explicit:
        return explicit
    if is_blog_post(card):
        return "10.1_blog"
    stype = normalize_source_type(card.source_type)
    if _is_test_scale(card, stype):
        return "10.11_test"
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
        SourceType.LEGISLATION: _route_legislation_section,
    }
    router = routers.get(stype)
    if router is not None:
        return router(card)
    if stype == SourceType.WEBPAGE:
        return "10.16"
    if stype == SourceType.OTHER and _is_music_recording(card):
        return "10.13_music"
    return _SIMPLE_APA_SECTIONS.get(stype, "other")
