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
from camp_cite.styles._field_common import (
    EXTENDED_SOURCE_TYPES as EXTENDED_SOURCE_TYPES,
)
from camp_cite.styles._field_common import (
    US_CODE_RE as _US_CODE_RE,
)
from camp_cite.styles._shared_helpers import (
    append_case_law_court_year_paren,
    format_legal_in_text_date_common,
    jurisdiction_is_obvious,
    resolve_legislation_year,
)
from camp_cite.styles._shared_helpers import (
    is_legal_source as is_legal_source,
)
from camp_cite.styles.harvard_au._authors import (
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    normalize_role,
    primary_creators,
)
from camp_cite.styles.harvard_au._common import (
    RunBuilder,
    append_publisher_place,
    append_translated_title,
    append_unsw_author_year,
    append_unsw_title_and_year,
    attach_year_suffix,
    base_year_label,
    clean_genre_key,
    combined_title,
    effective_bib_date_obj,
    finish_unsw_entry,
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

_FILM_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:motion\s++picture|film|movie|documentary)\b", re.IGNORECASE
)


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
    return jurisdiction_is_obvious(display_label, combined_legal_text)


def _format_software_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    builder = RunBuilder()
    ai_chat = is_ai_chat_software(card)
    general_ai = is_general_ai_tool(card)

    if general_ai or ai_chat:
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
            append_unsw_title_and_year(
                builder, card, title, year_display, has_creators=bool(creators), quoted=True
            )
            genre_lbl = clean_str(card.genre).strip("[]").strip() or "Generative AI chat"
            builder.append(f" [{genre_lbl}]")
            builder.add_comma(
                strip_stray_trailing_period(clean_str(card.container_title)), italic=True
            )
            builder.add_comma(ver)
            builder.add_comma(format_day_month_au(card.published_date))
        else:
            append_unsw_title_and_year(
                builder, card, title, year_display, has_creators=bool(creators), italic=True
            )
            if ver:
                builder.append(f" ({ver})")
            raw_genre = clean_str(card.genre).strip("[]").strip()
            raw_desc = (
                clean_str(card.descriptors[0]).strip("[]").strip() if card.descriptors else ""
            )
            genre_lbl = raw_genre or raw_desc or "Large language model"
            if genre_lbl:
                builder.append(f" [{genre_lbl[0].upper() + genre_lbl[1:]}]")

        url = canonical_url(card.url)
        accessed_us = format_accessed_date_us(card.accessed_date)
        if url:
            builder.add_comma(f"Retrieved {accessed_us}, from {url}" if accessed_us else url)
            return builder.build()
        builder.ensure_period()
        return builder.build()

    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    append_unsw_title_and_year(
        builder, card, combined_title(card), year_display, has_creators=has_creators, italic=True
    )

    raw_sw = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    default_bracket = "Mobile app" if raw_sw == "mobile_app" else "Computer software"
    raw_genre = clean_str(card.genre).strip("[]").strip()
    raw_desc = clean_str(card.descriptors[0]).strip("[]").strip() if card.descriptors else ""
    genre_lbl = raw_genre or raw_desc or default_bracket
    if genre_lbl:
        genre_lbl = genre_lbl[0].upper() + genre_lbl[1:]
    ver = format_version_unsw(card.version)
    if ver:
        builder.add_comma(f"{ver} [{genre_lbl}]" if genre_lbl else ver)
    elif genre_lbl:
        builder.append(f" [{genre_lbl}]")

    append_publisher_place(
        builder, clean_str(card.publisher) or clean_str(card.institution), card.publisher_place
    )
    return finish_unsw_entry(builder, card)


def _format_social_media_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """Official UNSW social media template (roman ``<Platform> post``, handle fallback only)."""
    builder = RunBuilder()
    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    post_text = strip_stray_trailing_period(clean_str(card.title))
    append_unsw_title_and_year(
        builder, card, post_text, year_display, has_creators=has_creators, quoted=True
    )

    platform = strip_stray_trailing_period(
        clean_str(card.container_title) or clean_str(card.publisher)
    )
    genre_clean = clean_str(card.genre)
    if platform and genre_clean:
        plat_desc = (
            genre_clean
            if platform.casefold() in genre_clean.casefold()
            else f"{platform} {genre_clean}"
        )
    elif platform:
        plat_desc = f"{platform} post"
    else:
        plat_desc = genre_clean or "social media post"
    builder.add_comma(plat_desc)
    builder.add_comma(format_day_month_au(card.published_date))
    return finish_unsw_entry(builder, card)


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

    if is_unsw_film(card):
        if title:
            builder.append(title, italic=True)
            append_translated_title(builder, card)
            builder.append(f", {year_display}")
        else:
            builder.append(year_display)
        desc = clean_str(card.genre) or "motion picture"
        builder.add_comma(desc.lower() if desc.casefold() == "film" else desc)
        append_publisher_place(
            builder,
            clean_str(card.publisher) or clean_str(card.container_title),
            card.publisher_place,
        )
        return finish_unsw_entry(builder, card)

    is_tv = raw_type in {"tv_programme", "tv_episode", "broadcast"} or any(
        tok in genre_low for tok in ("television", "tv program", "tv programme", "tv series")
    )
    if is_tv:
        series = format_container_title(card, target_casing="sentence")
        is_ep = bool(
            series and (raw_type == "tv_episode" or "episode" in genre_low or card.part_label)
        )
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=False, italic=not is_ep, quoted=is_ep
        )
        if is_ep:
            builder.add_comma(series, italic=True)
        builder.add_comma(clean_str(card.genre) or "television program")
        append_publisher_place(builder, card.publisher, card.publisher_place)
        builder.add_comma(day_month)
        return finish_unsw_entry(builder, card)

    is_podcast = raw_type == "podcast" or "podcast" in genre_low
    if is_podcast:
        has_creators = append_unsw_author_year(builder, card, year_display=year_display)
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, italic=True
        )
        builder.add_comma(clean_str(card.genre) or "podcast radio programme")
        append_publisher_place(
            builder,
            clean_str(card.publisher) or clean_str(card.container_title),
            card.publisher_place,
        )
        builder.add_comma(day_month)
        return finish_unsw_entry(builder, card)

    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    append_unsw_title_and_year(
        builder, card, title, year_display, has_creators=has_creators, italic=True
    )
    default_desc = "webinar" if raw_type == "webinar" else "online video"
    builder.add_comma(clean_str(card.genre) or default_desc)
    builder.add_comma(day_month)
    append_publisher_place(
        builder, clean_str(card.container_title) or clean_str(card.publisher), card.publisher_place
    )
    return finish_unsw_entry(builder, card)


def _format_legislation_unsw(card: SourceCard, *, year_suffix: str) -> StyledText:
    """AU-first legislation template (AGLC-aligned, plus UK/HK/CN/US/EU support)."""
    title = strip_stray_trailing_period(clean_str(card.title))
    legal_cit = sanitize_text_field(clean_str(card.legal_citation), max_len=300)
    if not title and not legal_cit:
        raise ValueError("Legislation requires a title or legal_citation.")

    juris_label, is_au = _resolve_au_jurisdiction_label(card.jurisdiction)
    builder = RunBuilder()

    combined_legal = f"{title} {legal_cit}".strip()
    is_us_code = bool(_US_CODE_RE.search(legal_cit))
    year_str = resolve_legislation_year(
        card,
        title=title,
        legal_cit=legal_cit,
        year_suffix=year_suffix,
        is_us_code=is_us_code,
        base_year_label_fn=base_year_label,
        attach_year_suffix_fn=attach_year_suffix,
    )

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

    return finish_unsw_entry(builder, card)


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
        builder.append(f" {legal_cit}" if case_name else legal_cit)

    append_case_law_court_year_paren(
        builder,
        card,
        case_name=case_name,
        legal_cit=legal_cit,
        year_suffix=year_suffix,
        court_encoded_tokens=_COURT_ENCODED_TOKENS,
        base_year_label_fn=base_year_label,
        attach_year_suffix_fn=attach_year_suffix,
    )
    return finish_unsw_entry(builder, card)


def _format_conference_paper_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """UNSW unpublished presentation + AGPS 6th published conference proceedings."""
    builder = RunBuilder()
    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)
    append_unsw_title_and_year(
        builder, card, title, year_display, has_creators=has_creators, quoted=True
    )
    container = format_container_title(card, target_casing="title")

    if container:
        builder.comma_if_needed()
        if card.editors and (ed_names := format_natural_contributors_list(card.editors)):
            ed_lbl = "ed." if len(card.editors) == 1 else "eds"
            builder.append(f"in {ed_names} ({ed_lbl}), ")
        else:
            builder.append("in ")
        builder.append(container, italic=True)
        append_publisher_place(
            builder,
            clean_str(card.publisher) or clean_str(card.institution),
            card.publisher_place,
        )
        builder.add_comma(format_pages_unsw(card.pages))
        return finish_unsw_entry(builder, card)

    conf_name = strip_stray_trailing_period(clean_str(card.conference_name))
    inst = strip_stray_trailing_period(clean_str(card.institution) or clean_str(card.publisher))
    loc = strip_stray_trailing_period(
        clean_str(card.conference_location) or clean_str(card.publisher_place)
    )
    conf_date = format_day_month_au(card.conference_date or card.published_date)

    builder.add_comma(
        f"paper presented at {conf_name}"
        if conf_name
        else (clean_str(card.genre) or "conference paper")
    )
    builder.add_comma(inst)
    builder.add_comma(loc)
    builder.add_comma(conf_date)
    return finish_unsw_entry(builder, card)


def _format_dataset_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """AGPS 6th / ABS-aligned dataset template."""
    builder = RunBuilder()
    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    append_unsw_title_and_year(
        builder,
        card,
        format_work_title_sentence(card),
        year_display,
        has_creators=has_creators,
        italic=True,
    )
    builder.add_comma(format_version_unsw(card.version))
    builder.add_comma(
        strip_stray_trailing_period(clean_str(card.archive_id) or clean_str(card.report_number))
    )
    builder.add_comma(clean_str(card.genre) or "dataset")
    repo = clean_str(card.archive) or clean_str(card.publisher) or clean_str(card.institution)
    append_publisher_place(builder, repo, card.publisher_place)
    return finish_unsw_entry(builder, card)


def _format_standard_unsw(
    card: SourceCard,
    *,
    year_display: str,
) -> StyledText:
    """AGPS 6th / Standards Australia template (never invents Place)."""
    builder = RunBuilder()
    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    append_unsw_title_and_year(
        builder,
        card,
        format_work_title_sentence(card),
        year_display,
        has_creators=has_creators,
        italic=True,
    )
    std_code = strip_stray_trailing_period(
        clean_str(card.part_label) or clean_str(card.report_number) or clean_str(card.archive_id)
    )
    builder.add_comma(std_code)
    builder.add_comma(format_edition_unsw(card.edition))
    builder.add_comma(format_version_unsw(card.version))
    append_publisher_place(
        builder, clean_str(card.publisher) or clean_str(card.institution), card.publisher_place
    )
    return finish_unsw_entry(builder, card)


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
    year_str, consolidated = format_legal_in_text_date_common(
        card,
        year_suffix=year_suffix,
        missing_year=missing_year,
        base_year_label_fn=base_year_label,
        attach_year_suffix_fn=attach_year_suffix,
        clean_fn=clean_str,
    )
    if consolidated:
        return year_str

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
    "is_unsw_tv_episode",
]
