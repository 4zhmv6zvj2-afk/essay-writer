"""Data-driven specialist CTR 13th section auto-routing helpers."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.model import SourceCard, SourceType
from camp_cite.styles.harvard_ctr._lean_specialist_raw_types import EXACT_RAW_TYPE_SECTIONS

__all__ = [
    "resolve_specialist_av",
    "resolve_specialist_case_law",
    "resolve_specialist_ctr_section",
    "resolve_specialist_legislation",
    "resolve_specialist_software",
]

_GENRE_PHRASE_SECTIONS: Final[tuple[tuple[str, str], ...]] = (
    ("unpaginated ebook", "G1.3"),
    ("poem in anthology", "G1.7b"),
    ("poetry collection", "G1.7c"),
    ("collection of poems", "G1.7c"),
    ("collection of essays", "G1.7c"),
    ("poetry anthology", "G1.7a"),
    ("essay anthology", "G1.7a"),
    ("lines within play", "G1.14b"),
    ("lines in a play", "G1.14b"),
    ("play lines", "G1.14b"),
    ("exhibition catalogue", "G1.15"),
    ("exhibition catalog", "G1.15"),
    ("event programme", "G1.16"),
    ("event program", "G1.16"),
    ("theatre programme", "G1.16"),
    ("concert programme", "G1.16"),
    ("whole journal issue", "G2.4"),
    ("special issue", "G2.4"),
    ("comic strip", "G2.8"),
    ("comic book", "G2.8"),
    ("proceedings in journal", "G3.3"),
    ("book cover review", "G5.6"),
    ("flyleaf review", "G5.6"),
    ("cover blurb", "G5.5"),
    ("book blurb", "G5.5"),
    ("dust jacket", "G5.5"),
    ("book review", "G5.1"),
    ("drama review", "G5.2"),
    ("theatre review", "G5.2"),
    ("theater review", "G5.2"),
    ("play review", "G5.2"),
    ("film review", "G5.3"),
    ("movie review", "G5.3"),
    ("musical performance review", "G5.4"),
    ("concert review", "G5.4"),
    ("music review", "G5.4"),
    ("product review", "G5.7"),
    ("consumer review", "G5.7"),
    ("film director interview", "G22.3e"),
    ("director interview", "G22.3e"),
    ("director commentary", "G22.3d"),
    ("director's commentary", "G22.3d"),
    ("directors' commentary", "G22.3d"),
    ("recorded lecture", "G7.2"),
    ("vle lecture", "G7.2"),
    ("live lecture", "G7.1"),
    ("tutor handout", "G7.3"),
    ("lecture handout", "G7.3"),
    ("lecture notes", "G7.4"),
    ("vle notes", "G7.4"),
    ("lecture slides", "G7.5"),
    ("slide deck", "G7.5"),
    ("powerpoint", "G7.5"),
    ("learning support", "G7.6"),
    ("vle journal article", "G7.7"),
    ("vle book extract", "G7.8"),
    ("digitised book extract", "G7.8"),
    ("digitized book extract", "G7.8"),
    ("course discussion board", "G7.9"),
    ("vle discussion", "G7.9"),
    ("online course", "G7.10"),
    ("book chapter in digital repository", "G8.2"),
    ("chapter in digital repository", "G8.2"),
    ("conference paper in digital repository", "G8.3"),
    ("article in digital repository", "G8.4"),
    ("book in digital repository", "G8.1"),
    ("report in digital repository", "G8.1"),
    ("international organisation", "G9.2"),
    ("international organization", "G9.2"),
    ("market research", "G9.5"),
    ("terminal-based database", "G9.7"),
    ("bloomberg terminal", "G9.7"),
    ("financial report", "G9.6"),
    ("parliament research briefing", "G10.2"),
    ("parliamentary briefing", "G10.2"),
    ("house of commons paper", "G10.1"),
    ("house of lords paper", "G10.1"),
    ("parliamentary paper", "G10.1"),
    ("written question", "G10.3b"),
    ("written answer", "G10.3b"),
    ("written statement", "G10.3b"),
    ("scottish statutory instrument", "G10.7b"),
    ("act of the scottish parliament", "G10.7a"),
    ("scottish act", "G10.7a"),
    ("statutory rule", "G10.8a"),
    ("northern ireland act", "G10.8"),
    ("welsh statutory instrument", "G10.9d"),
    ("wales statutory instrument", "G10.9d"),
    ("wales measure", "G10.9a"),
    ("act of the national assembly for wales", "G10.9b"),
    ("senedd cymru", "G10.9c"),
    ("senedd act", "G10.9c"),
    ("law commission", "G10.11"),
    ("command paper", "G10.12"),
    ("green paper", "G10.12"),
    ("white paper", "G10.12"),
    ("case analysis", "G10.13c"),
    ("case comment", "G10.13c"),
    ("public inquiry", "G10.14"),
    ("independent inquiry", "G10.14"),
    ("united nations resolution", "G12"),
    ("un resolution", "G12"),
    ("security council resolution", "G12"),
    ("general assembly resolution", "G12"),
    ("us legal", "G15"),
    ("us statute", "G15"),
    ("us case", "G15"),
    ("us constitution", "G15"),
    ("clinical guideline", "G16"),
    ("practice guideline", "G16"),
    ("nice guideline", "G16"),
    ("product information", "G16"),
    ("registered design", "G17.2"),
    ("request for comments", "G17.4"),
    ("mathematical equation", "G17.5"),
    ("ordnance survey", "G18.1"),
    ("geological survey map", "G18.1"),
    ("online map", "G18.2"),
    ("gis map", "G18.3"),
    ("map dataset", "G18.4"),
    ("art installation", "G19.1b"),
    ("online artwork", "G19.3"),
    ("online image of work of art", "G19.3"),
    ("online photograph", "G19.6b"),
    ("online image", "G19.6b"),
    ("word cloud", "G19.8"),
    ("clip art", "G19.9"),
    ("stock image", "G19.10"),
    ("stock photo", "G19.10"),
    ("adapted image", "G19.11"),
    ("medical image", "G19.12"),
    ("clinical image", "G19.12"),
    ("monument inscription", "G19.13a"),
    ("structural inscription", "G19.13b"),
    ("digital collage", "G19.16a"),
    ("body art", "G19.18"),
    ("nail art", "G19.18"),
    ("mood board", "G19.22"),
    ("sewing pattern", "G19.25"),
    ("knitting pattern", "G19.25"),
    ("dance performance", "G20.2"),
    ("theatre performance", "G20.3"),
    ("theater performance", "G20.3"),
    ("live play", "G20.3"),
    ("stage play", "G20.3"),
    ("music streaming", "G21.3"),
    ("streamed music", "G21.3"),
    ("musical score", "G21.5"),
    ("sheet music", "G21.5"),
    ("song lyrics", "G21.6"),
    ("liner notes", "G21.7"),
    ("video podcast", "G22.6"),
    ("screen recording", "G22.7"),
    ("discussion group message", "G25.1"),
    ("mailing list message", "G25.1"),
    ("discussion group", "G25.2"),
    ("mailing list", "G25.2"),
    ("display board", "G25.5"),
    ("museum display", "G25.5"),
    ("genealogical source", "G27"),
    ("birth certificate", "G27.1"),
    ("marriage certificate", "G27.1"),
    ("death certificate", "G27.1"),
    ("census return", "G27.3"),
    ("parish register", "G27.4"),
    ("military record", "G27.5"),
    ("manuscript collection", "G28.2"),
    ("digital manuscript", "G28.3"),
    ("online manuscript", "G28.3"),
    ("individual manuscript", "G28.1"),
    ("student assignment", "G30"),
    ("confidential information", "G31"),
    ("third-party ai", "G33.2"),
    ("third party ai", "G33.2"),
    ("ai-generated code", "G33.3b"),
    ("ai-generated music", "G33.3c"),
    ("ai-generated video", "G33.3d"),
    ("ai-generated image", "G33.3e"),
)

_SCOTLAND_JURS: Final[frozenset[str]] = frozenset({"SCOTLAND", "UK-SCT", "SCT"})
_NI_JURS: Final[frozenset[str]] = frozenset({"NORTHERN IRELAND", "NI", "UK-NIR", "NIR"})
_WALES_JURS: Final[frozenset[str]] = frozenset({"WALES", "UK-WLS", "WLS", "CYMRU"})
_US_JURS: Final[frozenset[str]] = frozenset({"US", "USA", "U.S.", "U.S.A.", "UNITED STATES"})
_TERMINAL_ARCHIVES: Final[frozenset[str]] = frozenset(
    {"bloomberg", "bloomberg terminal", "refinitiv", "lseg workspace", "datastream", "eikon"}
)
_STREAMING_AUDIO_SERVICES: Final[frozenset[str]] = frozenset(
    {"spotify", "apple music", "tidal", "soundcloud", "deezer", "amazon music", "bandcamp"}
)
_ASP_RE: Final[re.Pattern[str]] = re.compile(r"\basp\s++\d+\b", re.IGNORECASE)
_NAWM_RE: Final[re.Pattern[str]] = re.compile(r"\bnawm\s++\d+\b", re.IGNORECASE)
_ANAW_RE: Final[re.Pattern[str]] = re.compile(r"\banaw\s++\d+\b", re.IGNORECASE)
_ASC_RE: Final[re.Pattern[str]] = re.compile(r"\basc\s++\d+\b", re.IGNORECASE)
_WALES_SI_RE: Final[re.Pattern[str]] = re.compile(r"\(W\.\s*+\d+\)", re.IGNORECASE)
_COMMAND_PAPER_RE: Final[re.Pattern[str]] = re.compile(r"^(?:Cm|Cmd|Cmnd|CP)\s++\d+\b")
_UN_RES_RE: Final[re.Pattern[str]] = re.compile(r"^(?:A/RES/|S/RES/|E/RES/|A/HRC/RES/)", re.I)
_RFC_NO_RE: Final[re.Pattern[str]] = re.compile(r"^RFC\s*+\d+$", re.IGNORECASE)
_US_BLUEBOOK_CIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:U\.S\.C\.|C\.F\.R\.|Fed\.\s++Reg\.|U\.S\.\s++Const\.)", re.IGNORECASE
)


def _norm_token(text: str) -> str:
    return text.strip("[]").strip().casefold().replace("-", "_").replace(" ", "_")


def _resolve_devolved_uk_legislation(
    raw: str, genre: str, jur: str, cit: str, cit_up: str
) -> str | None:
    is_reg = raw == "regulation" or "statutory instrument" in genre
    if cit_up.startswith("SSI ") or (jur in _SCOTLAND_JURS and is_reg):
        return "G10.7b"
    if _ASP_RE.search(cit) or jur in _SCOTLAND_JURS:
        return "G10.7a"
    if cit_up.startswith("SR ") or (
        jur in _NI_JURS and (raw == "regulation" or "statutory" in genre)
    ):
        return "G10.8a"
    if jur in _NI_JURS:
        return "G10.8"
    if _WALES_SI_RE.search(cit) or (jur in _WALES_JURS and is_reg):
        return "G10.9d"
    if _NAWM_RE.search(cit):
        return "G10.9a"
    if _ANAW_RE.search(cit):
        return "G10.9b"
    if _ASC_RE.search(cit) or jur in _WALES_JURS:
        return "G10.9c"
    return None


def resolve_specialist_legislation(card: SourceCard) -> str | None:
    """Resolve devolved UK, parliamentary, UN, or US legal CTR13 leaves."""
    raw = _norm_token(card.raw_source_type)
    genre = card.genre.strip("[]").strip().casefold()
    jur = card.jurisdiction.strip().upper()
    cit = card.legal_citation.strip()
    cit_up = cit.upper()

    if _UN_RES_RE.match(cit) or _UN_RES_RE.match(card.report_number.strip()):
        return "G12"
    if "hansard" in f"{genre} {card.container_title.casefold()}":
        return "G10.3a"
    devolved = _resolve_devolved_uk_legislation(raw, genre, jur, cit, cit_up)
    if devolved is not None:
        return devolved
    if jur in _US_JURS or _US_BLUEBOOK_CIT_RE.search(cit):
        return "G15"
    if _COMMAND_PAPER_RE.match(cit) or _COMMAND_PAPER_RE.match(card.report_number.strip()):
        return "G10.12"
    return None


def resolve_specialist_case_law(card: SourceCard) -> str | None:
    """Resolve ECJ/CJEU judgements on case-law records."""
    court_low = card.court.strip().casefold()
    jur = card.jurisdiction.strip().upper()
    cit_up = card.legal_citation.strip().upper()
    if (
        jur == "EU"
        or "ECLI:EU:" in cit_up
        or "ecj" in court_low
        or "cjeu" in court_low
        or "european court of justice" in court_low
        or "court of justice of the european union" in court_low
    ):
        return "G11.3"
    return None


def resolve_specialist_av(card: SourceCard) -> str | None:
    """Resolve specialist audio, music, and DVD-TV leaves."""
    genre = card.genre.strip("[]").strip().casefold()
    raw = _norm_token(card.raw_source_type)
    medium = card.medium.strip().casefold()
    descs = " ".join(card.descriptors).casefold()
    combined = f"{genre} {raw} {medium} {descs}"

    if "dvd" in combined or "blu-ray" in combined or "bluray" in combined:
        is_tv = raw in {"tv_episode", "tv_programme", "tv_dvd", "tv_episode_dvd"} or any(
            tok in f"{genre} {card.part_label.casefold()}"
            for tok in ("tv", "television", "episode", "season", "series")
        )
        if is_tv:
            has_ep = (
                bool(card.container_title.strip())
                and card.container_title.strip().casefold() != card.title.strip().casefold()
            ) or "episode" in f"{raw} {genre}"
            return "G22.1d" if has_ep else "G22.1c"

    is_music = raw in {"music", "song", "album", "track", "music_recording"} or "music" in genre
    if is_music and "review" not in genre and "score" not in genre and "musical" not in genre:
        arch = card.archive.strip().casefold()
        if card.url.strip() or arch in _STREAMING_AUDIO_SERVICES or "stream" in combined:
            return "G21.3"
        return "G21.4"
    return None


def resolve_specialist_software(card: SourceCard) -> str | None:
    """Resolve prompted AI code/music/video/image and third-party AI leaves."""
    genre = card.genre.strip("[]").strip().casefold()
    raw = _norm_token(card.raw_source_type)
    medium = card.medium.strip().casefold()
    descs = " ".join(card.descriptors).casefold()
    combined = f"{genre} {medium} {descs}"
    is_ai = raw in {"ai", "llm", "generative_ai"} or "ai" in re.split(r"[\s\-_/]+", genre)
    if not is_ai:
        return None
    if "third-party" in combined or "third party" in combined:
        return "G33.2"
    if card.url.strip():
        for hint, code in (
            ("code", "G33.3b"),
            ("music", "G33.3c"),
            ("video", "G33.3d"),
            ("image", "G33.3e"),
        ):
            if hint in combined:
                return code
    return None


def _refine_contextual_section(card: SourceCard, section: str) -> str:
    if section == "G19.6a" and card.url.strip():
        return "G19.6b" if card.authors else "G19.6c"
    if section == "G19.6b" and not card.authors:
        return "G19.6c"
    if section == "G28.1" and card.url.strip():
        return "G28.3"
    if section == "G9.6":
        arch = card.archive.strip().casefold()
        if arch in _TERMINAL_ARCHIVES or "terminal" in card.medium.strip().casefold():
            return "G9.7"
    return section


def _resolve_specialist_by_phrases_and_context(
    card: SourceCard,
    stype: SourceType,
    genre: str,
) -> str | None:
    descs_low = " ".join(d.strip("[]").strip().casefold() for d in card.descriptors)
    meta = f"{genre} {descs_low}".strip()
    if meta:
        for phrase, sec in _GENRE_PHRASE_SECTIONS:
            if phrase in meta:
                return _refine_contextual_section(card, sec)

    if stype in {SourceType.REPORT, SourceType.STANDARD, SourceType.OTHER, SourceType.WEBPAGE}:
        rep_no = card.report_number.strip()
        if _RFC_NO_RE.match(rep_no):
            return "G17.4"
        if _COMMAND_PAPER_RE.match(rep_no):
            return "G10.12"

    if stype == SourceType.BOOK:
        if "unpaginated" in meta:
            return "G1.3"
        if "anthology" in genre and not card.container_title.strip():
            return "G1.7a"
    if stype == SourceType.BOOK_CHAPTER and "poem" in genre:
        return "G1.7b"
    if stype == SourceType.OTHER and genre == "lecture":
        return "G7.1"
    if stype == SourceType.JOURNAL_ARTICLE and card.extra.get("reviewed_title"):
        return "G5.1"
    return None


def resolve_specialist_ctr_section(card: SourceCard, stype: SourceType) -> str | None:
    """Return an unambiguous specialist CTR 13th section code, or ``None``."""
    raw = _norm_token(card.raw_source_type)
    if raw and (sec := EXACT_RAW_TYPE_SECTIONS.get(raw)) is not None:
        return _refine_contextual_section(card, sec)

    if stype == SourceType.SOFTWARE:
        sw_sec = resolve_specialist_software(card)
        if sw_sec is not None:
            return sw_sec

    genre = card.genre.strip("[]").strip().casefold()
    if stype == SourceType.SOFTWARE and genre == "digital art":
        return None

    genre_tok = _norm_token(card.genre)
    if genre_tok and (sec := EXACT_RAW_TYPE_SECTIONS.get(genre_tok)) is not None:
        if not (stype == SourceType.CONFERENCE_PAPER and sec == "G19.21"):
            return _refine_contextual_section(card, sec)

    return _resolve_specialist_by_phrases_and_context(card, stype, genre)
