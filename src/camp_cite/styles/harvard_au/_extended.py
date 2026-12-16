"""Extended Australian Harvard (UNSW / AGPS / AGLC) source templates.

Covers all 8 extended SourceTypes:
- ``software`` (UNSW Feb 2025 AI template + generic software/mobile apps)
- ``social_media`` (Official UNSW Guide: roman ``<Platform> post``, handle fallback only)
- ``audiovisual`` (Official UNSW Guide: title-led film/TV/podcast & creator-led online video)
- ``legislation`` (AU-first AGLC: ``AU`` -> ``(Cth)``, AU states verbatim, UK/HK/CN/US/EU)
- ``case_law`` (AU-first AGLC: italic case name + verbatim ``legal_citation``)
- ``conference_paper`` (Official UNSW unpublished + AGPS 6th published proceedings)
- ``dataset`` (AGPS 6th / ABS-aligned dataset template)
- ``standard`` (AGPS 6th / Standards Australia template)

Strictly one-way DAG: imports only stdlib, ``model``, ``coerce``, ``identifiers``,
``_authors``, and ``_common`` (never imports ``_format`` or ``__init__``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.coerce import (
    normalize_jurisdiction,
    normalize_source_type,
    sanitize_text_field,
)
from camp_cite.identifiers import canonical_url
from camp_cite.model import SourceCard, SourceType, StyledText, TextRun
from camp_cite.styles.harvard_au._authors import (
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    is_unsw_title_led_av,
    normalize_role,
    primary_creators,
)
from camp_cite.styles.harvard_au._common import (
    RunBuilder,
    append_translated_title,
    append_unsw_online_tail,
    attach_year_suffix,
    base_year_label,
    clean_genre_key,
    combined_title,
    effective_bib_date_obj,
    extract_embedded_year,
    format_accessed_date_us,
    format_container_title,
    format_day_month_au,
    format_edition_unsw,
    format_pages_unsw,
    format_version_unsw,
    format_work_title_sentence,
    is_ai_chat_software,
    is_general_ai_tool,
    strip_stray_trailing_period,
    text_contains_year,
)

EXTENDED_SOURCE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.SOFTWARE,
        SourceType.SOCIAL_MEDIA,
        SourceType.AUDIOVISUAL,
        SourceType.LEGISLATION,
        SourceType.CASE_LAW,
        SourceType.CONFERENCE_PAPER,
        SourceType.DATASET,
        SourceType.STANDARD,
    }
)

_AU_STATE_CASING: Final[dict[str, str]] = {
    "nsw": "NSW",
    "new south wales": "NSW",
    "vic": "Vic",
    "victoria": "Vic",
    "qld": "Qld",
    "queensland": "Qld",
    "wa": "WA",
    "western australia": "WA",
    "sa": "SA",
    "south australia": "SA",
    "tas": "Tas",
    "tasmania": "Tas",
    "act": "ACT",
    "australian capital territory": "ACT",
    "nt": "NT",
    "northern territory": "NT",
}

_COURT_ENCODED_TOKENS: Final[tuple[str, ...]] = (
    "clr",
    "hca",
    "fca",
    "fcafc",
    "fcr",
    "nswca",
    "nswsc",
    "nswlr",
    "vsca",
    "vsc",
    "vr",
    "qca",
    "qsc",
    "wasca",
    "wasc",
    "sasc",
    "tassc",
    "actsc",
    "ntsc",
    "uksc",
    "ukhl",
    "ewca",
    "ewhc",
    "ukut",
    "ukpc",
    "hkcfa",
    "hkcfar",
    "hkca",
    "hkcfi",
    "hkdc",
    "ecli:eu:c",
    "ecli:eu:t",
    "case c-",
    "case t-",
)
_US_REPORTS_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b")
_US_CODE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:U\.S\.C\.|Stat\.|C\.F\.R\.|Pub\.\s*+L\.)", re.IGNORECASE
)
_CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")


_FILM_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:motion\s++picture|film|movie|documentary)\b", re.IGNORECASE
)


def is_legal_source(card: SourceCard) -> bool:
    """True when ``card`` is ``legislation`` or ``case_law``."""
    return normalize_source_type(card.source_type) in {SourceType.LEGISLATION, SourceType.CASE_LAW}


def is_unsw_film(card: SourceCard) -> bool:
    """True when an ``audiovisual`` card is a UNSW title-led film (uses comma before year)."""
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    genre_low = clean_genre_key(card.genre)
    if raw_type in {"film", "movie", "motion_picture", "documentary"}:
        return True
    if _FILM_WORD_RE.search(genre_low) is not None:
        return True
    if (
        not card.authors
        and not genre_low
        and any(normalize_role(c.role) == "director" for c in card.other_contributors)
    ):
        return True
    return False


def is_unsw_tv_episode(card: SourceCard) -> bool:
    """True when an ``audiovisual`` card is a TV episode (single-quoted roman title in UNSW)."""
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    genre_low = clean_genre_key(card.genre)
    is_tv = raw_type in {"tv_programme", "tv_episode", "broadcast"} or any(
        tok in genre_low for tok in ("television", "tv program", "tv programme", "tv series")
    )
    if not is_tv:
        return False
    series = clean_str(card.container_title)
    return bool(series and (raw_type == "tv_episode" or "episode" in genre_low or card.part_label))


def _resolve_au_jurisdiction_label(raw_jurisdiction: str) -> tuple[str, bool]:
    """Map jurisdiction for UNSW/AGLC legislation.

    Returns ``(display_label, is_australian)``:
    - ``"AU"`` (including ``Australia``, ``Cth``, ``Commonwealth of Australia``) -> ``("Cth", True)``
    - AU states/territories (``NSW``, ``Vic``, ``Qld``, ``WA``, ``SA``, ``Tas``, ``ACT``, ``NT``) -> ``(<state>, True)``
    - Non-AU jurisdictions -> ``(normalized_code, False)``
    """
    cleaned = sanitize_text_field(clean_str(raw_jurisdiction), max_len=80).strip("()").strip()
    if not cleaned:
        return ("", False)
    low = cleaned.casefold()
    if low in _AU_STATE_CASING:
        return (_AU_STATE_CASING[low], True)
    norm = normalize_jurisdiction(cleaned)
    if norm == "AU":
        return ("Cth", True)
    if norm.casefold() in _AU_STATE_CASING:
        return (_AU_STATE_CASING[norm.casefold()], True)
    return (norm, False)


def _jurisdiction_is_obvious(display_label: str, combined_legal_text: str) -> bool:
    if not display_label:
        return True
    low = combined_legal_text.casefold()
    if f"({display_label.casefold()})" in low:
        return True
    code = display_label.upper()
    if code == "CTH":
        return "(cth)" in low or "commonwealth" in low
    if code in {"NSW", "VIC", "QLD", "WA", "SA", "TAS", "ACT", "NT"}:
        return f"({code.lower()})" in low
    if code == "UK":
        return any(tok in low for tok in ("c. ", "ukpga", "uksi", "united kingdom", "(uk)"))
    if code == "HK":
        return any(tok in low for tok in ("cap.", "ordinance", "hong kong", "(hk)"))
    if code == "CN":
        return bool(
            _CJK_RE.search(combined_legal_text)
            or any(
                tok in low for tok in ("people's republic of china", "china", "prc", "order no.")
            )
        )
    if code == "US":
        return any(tok in low for tok in ("u.s.c.", "stat.", "pub. l.", "united states", "u.s."))
    if code == "EU":
        return any(tok in low for tok in ("(eu)", "(ec)", "(eec)", "european union", "oj "))
    return display_label.casefold() in low


def _court_is_encoded_in_citation(court: str, legal_citation: str) -> bool:
    if not court:
        return True
    if not legal_citation:
        return False
    cit_low = legal_citation.casefold()
    if court.casefold() in cit_low:
        return True
    if _US_REPORTS_RE.search(legal_citation) is not None:
        return True
    return any(tok in cit_low for tok in _COURT_ENCODED_TOKENS)


def _legal_citation_contains_year(legal_cit: str, year_str: str) -> bool:
    yr = extract_embedded_year(year_str)
    if not yr or not legal_cit:
        return False
    esc = re.escape(yr)
    return (
        re.search(
            rf"(?:[\[\(（\u3010]\s*+{esc}\s*+[\]\)）\u3011]|:{esc}:|^{esc}\s++[A-Za-z])",
            legal_cit,
        )
        is not None
    )


def _append_unsw_author_year(
    builder: RunBuilder,
    card: SourceCard,
    *,
    year_display: str,
) -> bool:
    """Append UNSW author + unparenthesized ``Year,`` (returns True if creators were present)."""
    creators, role_label = primary_creators(card)
    if not creators:
        return False
    author_text = format_reference_authors(creators, has_et_al=card.has_et_al)
    if not author_text:
        return False
    if role_label:
        builder.append(f"{author_text} ({role_label}) {year_display},")
    else:
        builder.append(f"{author_text} {year_display},")
    return True


def _append_publisher_and_place(
    builder: RunBuilder,
    publisher: str,
    place: str,
) -> None:
    pub = strip_stray_trailing_period(clean_str(publisher))
    pl = strip_stray_trailing_period(clean_str(place))
    if pub:
        builder.comma_if_needed()
        builder.append(pub)
    if pl:
        builder.comma_if_needed()
        builder.append(pl)


# ---------------------------------------------------------------------------
# Individual UNSW Harvard extended reference templates
# ---------------------------------------------------------------------------


def _format_software_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    builder = RunBuilder()
    ai_chat = is_ai_chat_software(card)
    general_ai = is_general_ai_tool(card)

    if general_ai or ai_chat:
        # Official UNSW AI Guide (27 Feb 2025):
        # OpenAI. 2025, *ChatGPT* [Large language model], Retrieved Month Day, Year, from https://chatgpt.com/
        creators, role_label = primary_creators(card)
        if creators:
            author_text = format_reference_authors(creators, has_et_al=card.has_et_al)
            if role_label:
                builder.append(f"{author_text} ({role_label}). {year_display},")
            else:
                builder.append(author_text)
                builder.ensure_period()
                builder.append(f" {year_display},")
        title = format_work_title_sentence(card) if ai_chat else combined_title(card)
        ver = format_version_unsw(card.version)
        if ai_chat:
            if title:
                builder.space_if_needed()
                builder.append(f"'{title}'")
                append_translated_title(builder, card)
            if not creators:
                builder.space_if_needed()
                builder.append(year_display)
            genre_lbl = clean_str(card.genre).strip("[]").strip() or "Generative AI chat"
            builder.append(f" [{genre_lbl}]")
            model_name = strip_stray_trailing_period(clean_str(card.container_title))
            if model_name:
                builder.comma_if_needed()
                builder.append(model_name, italic=True)
            if ver:
                builder.comma_if_needed()
                builder.append(ver)
            day_month = format_day_month_au(card.published_date)
            if day_month:
                builder.comma_if_needed()
                builder.append(day_month)
        else:
            if title:
                builder.space_if_needed()
                builder.append(title, italic=True)
                append_translated_title(builder, card)
            if not creators:
                builder.space_if_needed()
                builder.append(year_display)
            if ver:
                builder.append(f" ({ver})")
            raw_genre = clean_str(card.genre).strip("[]").strip()
            raw_desc = (
                clean_str(card.descriptors[0]).strip("[]").strip() if card.descriptors else ""
            )
            genre_lbl = raw_genre or raw_desc or "Large language model"
            if genre_lbl:
                genre_lbl = genre_lbl[0].upper() + genre_lbl[1:]
                builder.append(f" [{genre_lbl}]")

        url = canonical_url(card.url)
        accessed_us = format_accessed_date_us(card.accessed_date)
        if url:
            if accessed_us:
                builder.comma_if_needed()
                builder.append(f"Retrieved {accessed_us}, from {url}")
            else:
                builder.comma_if_needed()
                builder.append(url)
            # UNSW AI template intentionally ends with the bare URL (no trailing period)
            return builder.build()
        builder.ensure_period()
        return builder.build()

    # Generic software / mobile apps:
    # Creator Year, *Title*, version X [Computer software / Mobile app], Publisher, Place.
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
    title = combined_title(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(f"{year_display}")

    raw_sw = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    default_bracket = "Mobile app" if raw_sw == "mobile_app" else "Computer software"
    raw_genre = clean_str(card.genre).strip("[]").strip()
    raw_desc = clean_str(card.descriptors[0]).strip("[]").strip() if card.descriptors else ""
    genre_lbl = raw_genre or raw_desc or default_bracket
    if genre_lbl:
        genre_lbl = genre_lbl[0].upper() + genre_lbl[1:]
    ver = format_version_unsw(card.version)
    if ver:
        builder.comma_if_needed()
        builder.append(f"{ver} [{genre_lbl}]" if genre_lbl else ver)
    elif genre_lbl:
        builder.append(f" [{genre_lbl}]")

    pub = clean_str(card.publisher) or clean_str(card.institution)
    _append_publisher_and_place(builder, pub, card.publisher_place)
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_social_media_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """Official UNSW social media template (roman ``<Platform> post``, handle fallback only)."""
    builder = RunBuilder()
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)

    post_text = strip_stray_trailing_period(clean_str(card.title))
    if post_text:
        builder.space_if_needed()
        builder.append(f"'{post_text}'")
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(f"{year_display}")

    platform = strip_stray_trailing_period(
        clean_str(card.container_title) or clean_str(card.publisher)
    )
    genre_clean = clean_str(card.genre)
    if platform and genre_clean:
        if platform.casefold() in genre_clean.casefold():
            plat_desc = genre_clean
        else:
            plat_desc = f"{platform} {genre_clean}"
    elif platform:
        plat_desc = f"{platform} post"
    elif genre_clean:
        plat_desc = genre_clean
    else:
        plat_desc = "social media post"
    builder.comma_if_needed()
    builder.append(plat_desc)

    day_month = format_day_month_au(card.published_date)
    if day_month:
        builder.comma_if_needed()
        builder.append(day_month)

    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_audiovisual_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """Official UNSW audiovisual templates (title-led films/TV/podcasts, creator-led online videos)."""
    builder = RunBuilder()
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    genre_low = clean_genre_key(card.genre)
    title = combined_title(card)
    day_month = format_day_month_au(card.published_date)

    # 1. Film: *My Brilliant Career*, 1979, motion picture, Studio, Place.
    if is_unsw_film(card):
        if title:
            builder.append(title, italic=True)
            append_translated_title(builder, card)
            builder.append(f", {year_display}")
        else:
            builder.append(year_display)
        desc = clean_str(card.genre) or "motion picture"
        builder.comma_if_needed()
        builder.append(desc.lower() if desc.casefold() == "film" else desc)
        _append_publisher_and_place(
            builder,
            clean_str(card.publisher) or clean_str(card.container_title),
            card.publisher_place,
        )
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    # 2. Television program / episode:
    # *Title* Year, television program, Network, Place, Day Month.
    is_tv = raw_type in {"tv_programme", "tv_episode", "broadcast"} or any(
        tok in genre_low for tok in ("television", "tv program", "tv programme", "tv series")
    )
    if is_tv:
        series = format_container_title(card, target_casing="sentence")
        if series and (raw_type == "tv_episode" or "episode" in genre_low or card.part_label):
            if title:
                builder.append(f"'{title}'")
                append_translated_title(builder, card)
                builder.append(f" {year_display}")
            else:
                builder.append(year_display)
            builder.comma_if_needed()
            builder.append(series, italic=True)
        else:
            if title:
                builder.append(title, italic=True)
                append_translated_title(builder, card)
                builder.append(f" {year_display}")
            else:
                builder.append(year_display)
        desc = clean_str(card.genre) or "television program"
        builder.comma_if_needed()
        builder.append(desc)
        _append_publisher_and_place(builder, card.publisher, card.publisher_place)
        if day_month:
            builder.comma_if_needed()
            builder.append(day_month)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    # 3. Podcast:
    # *Lingua Franca* 2007, podcast radio programme, Broadcaster, Day Month, accessed Day Month Year, <URL>.
    is_podcast = raw_type == "podcast" or "podcast" in genre_low
    if is_podcast:
        has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        desc = clean_str(card.genre) or "podcast radio programme"
        builder.comma_if_needed()
        builder.append(desc)
        broadcaster = clean_str(card.publisher) or clean_str(card.container_title)
        _append_publisher_and_place(builder, broadcaster, card.publisher_place)
        if day_month:
            builder.comma_if_needed()
            builder.append(day_month)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    # 4. Online video / webinar / default audiovisual:
    # Creator-led when author/handle supplied; title-led when authorless
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)
    default_desc = "webinar" if raw_type == "webinar" else "online video"
    desc = clean_str(card.genre) or default_desc
    builder.comma_if_needed()
    builder.append(desc)
    if day_month:
        builder.comma_if_needed()
        builder.append(day_month)
    platform = clean_str(card.container_title) or clean_str(card.publisher)
    _append_publisher_and_place(builder, platform, card.publisher_place)
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_legislation_unsw(card: SourceCard, *, year_suffix: str) -> StyledText:
    """AU-first legislation template (AGLC-aligned, plus UK/HK/CN/US/EU support)."""
    title = strip_stray_trailing_period(clean_str(card.title))
    legal_cit = sanitize_text_field(clean_str(card.legal_citation), max_len=300)
    if not title and not legal_cit:
        raise ValueError("Legislation requires a title or legal_citation.")

    juris_label, is_au = _resolve_au_jurisdiction_label(card.jurisdiction)
    builder = RunBuilder()

    # Determine year string with smart deduplication
    combined_legal = f"{title} {legal_cit}".strip()
    is_us_code = bool(_US_CODE_RE.search(legal_cit))
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    else:
        embedded = extract_embedded_year(title) or extract_embedded_year(legal_cit)
        if embedded:
            if year_suffix or is_us_code:
                year_str = attach_year_suffix(embedded, year_suffix)
        elif not legal_cit or year_suffix:
            year_str = attach_year_suffix("n.d.", year_suffix)

    if title:
        # For AU legislation, include year inside italics if not already in title/legal_citation
        if (
            is_au
            and year_str
            and not text_contains_year(combined_legal, year_str)
            and year_str != "n.d."
        ):
            builder.append(f"{title} {year_str}", italic=True)
            year_str = ""
        else:
            builder.append(title, italic=True)
        append_translated_title(builder, card)

    if (
        year_str
        and not year_suffix
        and not is_us_code
        and text_contains_year(combined_legal, year_str)
    ):
        year_str = ""

    show_juris = bool(juris_label) and not _jurisdiction_is_obvious(juris_label, combined_legal)

    if is_au:
        if show_juris:
            builder.space_if_needed()
            builder.append(f"({juris_label})")
        if legal_cit:
            if legal_cit[0] in "([":
                builder.space_if_needed()
                builder.append(legal_cit)
            else:
                builder.comma_if_needed()
                builder.append(legal_cit)
        if year_str:
            builder.space_if_needed()
            builder.append(f"({year_str})")
    else:
        if legal_cit:
            if title:
                if legal_cit[0] in "([（":
                    builder.append(f" {legal_cit}")
                else:
                    builder.append(f", {legal_cit}")
            else:
                builder.append(legal_cit)
        paren_parts: list[str] = []
        if show_juris:
            paren_parts.append(juris_label)
        if year_str:
            paren_parts.append(year_str)
        if paren_parts:
            builder.append(f" ({' '.join(paren_parts)})")

    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_case_law_unsw(card: SourceCard, *, year_suffix: str) -> StyledText:
    """AU-first case law template (AGLC-aligned: ``*Mabo v Queensland (No 2)* (1992) 175 CLR 1.``)."""
    case_name = strip_stray_trailing_period(clean_str(card.title))
    legal_cit = sanitize_text_field(clean_str(card.legal_citation), max_len=300)
    if not case_name and not legal_cit:
        raise ValueError("Case law requires a title (case name) or legal_citation.")

    builder = RunBuilder()
    if case_name:
        builder.append(case_name, italic=True)
        append_translated_title(builder, card)
    if legal_cit:
        if case_name:
            builder.append(f" {legal_cit}")
        else:
            builder.append(legal_cit)

    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    else:
        embedded = extract_embedded_year(legal_cit) or extract_embedded_year(case_name)
        if embedded:
            if year_suffix:
                year_str = attach_year_suffix(embedded, year_suffix)
        elif not legal_cit or year_suffix:
            year_str = attach_year_suffix("n.d.", year_suffix)

    if year_str and not year_suffix and _legal_citation_contains_year(legal_cit, year_str):
        year_str = ""

    court = sanitize_text_field(clean_str(card.court), max_len=240)
    show_court = bool(court) and not _court_is_encoded_in_citation(court, legal_cit)

    paren_parts: list[str] = []
    if show_court:
        paren_parts.append(court)
    if year_str:
        paren_parts.append(year_str)
    if paren_parts:
        builder.append(f" ({' '.join(paren_parts)})")

    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_conference_paper_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """UNSW unpublished presentation + AGPS 6th published conference proceedings."""
    builder = RunBuilder()
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)
    container = format_container_title(card, target_casing="title")

    if container:
        # Published proceedings:
        # Author, I Year, 'Paper title', in I Editor (ed.), *Proceedings Title*, Publisher, Place, pp. 12-20.
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        builder.comma_if_needed()
        if card.editors:
            ed_names = format_natural_contributors_list(card.editors)
            if ed_names:
                ed_lbl = "ed." if len(card.editors) == 1 else "eds"
                builder.append(f"in {ed_names} ({ed_lbl}), ")
            else:
                builder.append("in ")
        else:
            builder.append("in ")
        builder.append(container, italic=True)
        _append_publisher_and_place(
            builder,
            clean_str(card.publisher) or clean_str(card.institution),
            card.publisher_place,
        )
        pages = format_pages_unsw(card.pages)
        if pages:
            builder.comma_if_needed()
            builder.append(pages)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    # Unpublished presentation (Official UNSW Guide — roman only):
    # Author, I Year, 'Paper title', paper presented at Conference Name, Institution, Location, Day-Day Month.
    if title:
        builder.space_if_needed()
        builder.append(f"'{title}'")
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)

    conf_name = strip_stray_trailing_period(clean_str(card.conference_name))
    inst = strip_stray_trailing_period(clean_str(card.institution) or clean_str(card.publisher))
    loc = strip_stray_trailing_period(
        clean_str(card.conference_location) or clean_str(card.publisher_place)
    )
    conf_date = format_day_month_au(card.conference_date or card.published_date)

    if conf_name:
        builder.comma_if_needed()
        builder.append(f"paper presented at {conf_name}")
    else:
        desc = clean_str(card.genre) or "conference paper"
        builder.comma_if_needed()
        builder.append(desc)
    if inst:
        builder.comma_if_needed()
        builder.append(inst)
    if loc:
        builder.comma_if_needed()
        builder.append(loc)
    if conf_date:
        builder.comma_if_needed()
        builder.append(conf_date)

    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_dataset_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """AGPS 6th / ABS-aligned dataset template."""
    builder = RunBuilder()
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)

    ver = format_version_unsw(card.version)
    if ver:
        builder.comma_if_needed()
        builder.append(ver)

    ident = strip_stray_trailing_period(clean_str(card.archive_id) or clean_str(card.report_number))
    if ident:
        builder.comma_if_needed()
        builder.append(ident)

    desc = clean_str(card.genre) or "dataset"
    builder.comma_if_needed()
    builder.append(desc)

    repo = clean_str(card.archive) or clean_str(card.publisher) or clean_str(card.institution)
    _append_publisher_and_place(builder, repo, card.publisher_place)
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def _format_standard_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """AGPS 6th / Standards Australia template (never invents Place)."""
    builder = RunBuilder()
    has_creators = _append_unsw_author_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)

    std_code = strip_stray_trailing_period(
        clean_str(card.part_label) or clean_str(card.report_number) or clean_str(card.archive_id)
    )
    if std_code:
        builder.comma_if_needed()
        builder.append(std_code)

    ed = format_edition_unsw(card.edition)
    if ed:
        builder.comma_if_needed()
        builder.append(ed)

    ver = format_version_unsw(card.version)
    if ver:
        builder.comma_if_needed()
        builder.append(ver)

    pub = clean_str(card.publisher) or clean_str(card.institution)
    _append_publisher_and_place(builder, pub, card.publisher_place)
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


def format_extended_reference_unsw(
    card: SourceCard,
    *,
    year_suffix: str = "",
    style: Mapping[str, Any],
) -> StyledText | None:
    """Format an extended UNSW Harvard ``SourceCard``, or return ``None`` for core types."""
    stype = normalize_source_type(card.source_type)
    if stype not in EXTENDED_SOURCE_TYPES:
        return None
    missing_year = str(style.get("missing_year", "n.d."))
    date_obj = effective_bib_date_obj(card)
    year_display = attach_year_suffix(base_year_label(date_obj, missing_year), year_suffix)

    if stype == SourceType.SOFTWARE:
        return _format_software_unsw(card, year_display=year_display)
    if stype == SourceType.SOCIAL_MEDIA:
        return _format_social_media_unsw(card, year_display=year_display)
    if stype == SourceType.AUDIOVISUAL:
        return _format_audiovisual_unsw(card, year_display=year_display)
    if stype == SourceType.LEGISLATION:
        return _format_legislation_unsw(card, year_suffix=year_suffix)
    if stype == SourceType.CASE_LAW:
        return _format_case_law_unsw(card, year_suffix=year_suffix)
    if stype == SourceType.CONFERENCE_PAPER:
        return _format_conference_paper_unsw(card, year_display=year_display)
    if stype == SourceType.DATASET:
        return _format_dataset_unsw(card, year_display=year_display)
    if stype == SourceType.STANDARD:
        return _format_standard_unsw(card, year_display=year_display)
    return None


# ---------------------------------------------------------------------------
# Legal & title-led AV in-text helpers
# ---------------------------------------------------------------------------


def format_legal_in_text_runs(card: SourceCard) -> tuple[tuple[TextRun, ...], str]:
    """Return ``(runs, collapse_key)`` for UNSW/AGLC legal in-text citations.

    - ``legislation``: italic title + roman ``(Cth)``/``(NSW)`` when AU jurisdiction applies.
    - ``case_law``: italic case name (e.g. ``*Mabo v Queensland (No 2)*``).
    """
    stype = normalize_source_type(card.source_type)
    label = strip_stray_trailing_period(
        clean_str(card.short_title) or clean_str(card.title) or clean_str(card.legal_citation)
    )
    if not label:
        label = "Untitled"

    if stype == SourceType.LEGISLATION:
        juris_label, is_au = _resolve_au_jurisdiction_label(card.jurisdiction)
        display_label = label
        if is_au and card.published_date is not None and card.published_date.status != "no_date":
            pub_yr = base_year_label(card.published_date, "")
            if pub_yr and pub_yr != "n.d." and not text_contains_year(label, pub_yr):
                display_label = f"{label} {pub_yr}"
        runs: list[TextRun] = [TextRun(display_label, italic=True)]
        if is_au and juris_label and not _jurisdiction_is_obvious(juris_label, display_label):
            runs.append(TextRun(f" ({juris_label})", italic=False))
        return (tuple(runs), f"law:{display_label.casefold()}|{juris_label.casefold()}")

    return ((TextRun(label, italic=True),), f"case:{label.casefold()}")


def format_legal_in_text_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Return in-text year for legal sources (omits duplicate year already inside legislation title)."""
    stype = normalize_source_type(card.source_type)
    label = clean_str(card.short_title) or clean_str(card.title) or clean_str(card.legal_citation)
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    else:
        embedded = extract_embedded_year(clean_str(card.legal_citation)) or extract_embedded_year(
            clean_str(card.title)
        )
        if embedded:
            year_str = attach_year_suffix(embedded, year_suffix)
        elif clean_str(card.legal_citation):
            return attach_year_suffix(missing_year, year_suffix) if year_suffix else ""
        else:
            year_str = attach_year_suffix(missing_year, year_suffix)

    if stype == SourceType.LEGISLATION and year_str and not year_suffix:
        _juris_label, is_au = _resolve_au_jurisdiction_label(card.jurisdiction)
        if text_contains_year(label, year_str):
            return ""
        if (
            is_au
            and card.published_date is not None
            and card.published_date.status != "no_date"
            and year_str != "n.d."
        ):
            return ""
    return year_str


__all__ = [
    "EXTENDED_SOURCE_TYPES",
    "format_extended_reference_unsw",
    "format_legal_in_text_date",
    "format_legal_in_text_runs",
    "is_legal_source",
    "is_unsw_film",
    "is_unsw_title_led_av",
    "is_unsw_tv_episode",
]
