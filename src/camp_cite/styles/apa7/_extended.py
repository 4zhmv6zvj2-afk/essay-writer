"""Extended APA 7th Edition source templates (Ch. 10–11 + Sept 2025 Generative AI rules).

Covers all 8 extended SourceTypes:
- ``software`` (Generative AI chats, general AI tools, statistical/coding software, mobile apps)
- ``social_media`` (APA §10.15)
- ``audiovisual`` (APA §10.12–10.14: films, TV episodes, podcasts, online videos, webinars)
- ``legislation`` (APA §11.5–11.6 + jurisdiction-faithful UK/HK/CN/AU/US/EU adaptations)
- ``case_law`` (APA §11.4 + jurisdiction-faithful UK/HK/CN/AU/US/EU adaptations)
- ``conference_paper`` (APA §10.5: published proceedings & unpublished presentations)
- ``dataset`` (APA §10.9: published datasets & unpublished raw data)
- ``standard`` (APA §10.4: ISO/BSI/IEEE/ASTM technical standards)

Strictly one-way DAG: imports only stdlib, ``model``, ``coerce``, ``names``,
``_authors``, and ``_common`` (never imports ``_format`` or ``__init__``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite.coerce import (
    normalize_handle,
    normalize_jurisdiction,
    normalize_source_type,
    sanitize_text_field,
)
from camp_cite.model import Contributor, SourceCard, SourceType, StyledText, TextRun
from camp_cite.styles.apa7._authors import (
    audiovisual_primary_contributors,
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    format_reference_contributor,
    primary_creators,
)
from camp_cite.styles.apa7._common import (
    RunBuilder,
    append_book_chapter_source,
    append_journal_source,
    append_publisher,
    append_stacked_brackets,
    append_translated_title,
    attach_year_suffix,
    base_year_label,
    combined_title,
    extract_embedded_year,
    format_bib_date,
    format_container_title,
    format_doi_or_url_apa,
    format_version_apa,
    format_work_title_sentence,
    is_ai_chat_software,
    is_general_ai_tool,
    same_entity,
    sole_org_author_name,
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

# Linear-time emoji / pictograph run matcher (kept non-italic in social media posts).
_EMOJI_RUN_RE: Final[re.Pattern[str]] = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF]"
    r"(?:[\uFE0F\u20E3\U0001F3FB-\U0001F3FF]"
    r"|\u200D[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF][\uFE0F\U0001F3FB-\U0001F3FF]?){0,8}"
)

_AV_ROLE_LABELS: Final[dict[str, tuple[str, str]]] = {
    "director": ("Director", "Directors"),
    "executive_producer": ("Executive Producer", "Executive Producers"),
    "executive producer": ("Executive Producer", "Executive Producers"),
    "producer": ("Producer", "Producers"),
    "host": ("Host", "Hosts"),
    "presenter": ("Presenter", "Presenters"),
    "speaker": ("Speaker", "Speakers"),
    "writer": ("Writer", "Writers"),
    "narrator": ("Narrator", "Narrators"),
    "performer": ("Performer", "Performers"),
    "creator": ("Creator", "Creators"),
}

_VIDEO_PLATFORMS: Final[frozenset[str]] = frozenset(
    {
        "youtube",
        "vimeo",
        "ted",
        "ted talks",
        "dailymotion",
        "bilibili",
        "tiktok",
        "twitch",
        "netflix",
        "bbc iplayer",
    }
)

_COURT_ENCODED_TOKENS: Final[tuple[str, ...]] = (
    "u.s.",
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
    "hca",
    "fca",
    "nswca",
    "nswsc",
    "vsca",
    "vsc",
    "ecli:eu:c",
    "ecli:eu:t",
    "case c-",
    "case t-",
)

_US_CODE_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:U\.S\.C\.|Stat\.|C\.F\.R\.)", re.IGNORECASE)
_CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")


def _append_italic_preserving_emojis(builder: RunBuilder, text: str) -> None:
    """Append italic text while keeping emoji glyphs upright (APA §10.15)."""
    if not text:
        return
    pos = 0
    for match in _EMOJI_RUN_RE.finditer(text):
        if match.start() > pos:
            builder.append(text[pos : match.start()], italic=True)
        builder.append(match.group(0), italic=False)
        pos = match.end()
    if pos < len(text):
        builder.append(text[pos:], italic=True)


def _append_doi_or_url(builder: RunBuilder, card: SourceCard) -> None:
    doi_or_url = format_doi_or_url_apa(card)
    if doi_or_url:
        builder.space_if_needed()
        builder.append(doi_or_url)


def _format_standard_author_and_date(
    builder: RunBuilder,
    card: SourceCard,
    *,
    date_display: str,
    style: Mapping[str, Any],
) -> bool:
    """Emit standard APA creators + (Date). Returns True if authors were present."""
    creators, role_label = primary_creators(card)
    if not creators:
        return False
    author_text = format_reference_authors(
        creators,
        max_authors=int(style.get("max_reference_authors", 20)),
        use_first=int(style.get("reference_ellipsis_use_first", 19)),
        ellipsis=str(style.get("reference_ellipsis", ", ... ")),
        has_et_al=card.has_et_al,
    )
    if role_label:
        builder.append(f"{author_text} ({role_label}).")
    else:
        builder.append(author_text)
        builder.ensure_period()
    builder.append(f" ({date_display}).")
    return True


def _role_display(role: str, count: int) -> str:
    key = role.strip().casefold().replace("-", "_")
    if key in _AV_ROLE_LABELS:
        sing, plur = _AV_ROLE_LABELS[key]
        return sing if count == 1 else plur
    words = [w.capitalize() for w in key.replace("_", " ").split() if w]
    label = " ".join(words)
    if not label:
        return ""
    return label if count == 1 or label.endswith("s") else f"{label}s"


def _format_av_creators_apa(
    contributors: Sequence[Contributor],
    *,
    style: Mapping[str, Any],
    has_et_al: bool = False,
) -> str:
    """Format audiovisual contributors with per-role labels (plural or mixed TV roles)."""
    if not contributors:
        return ""
    roles = [clean_str(c.role).casefold() for c in contributors]
    if all(r in {"", "author"} for r in roles):
        return format_reference_authors(
            contributors,
            max_authors=int(style.get("max_reference_authors", 20)),
            use_first=int(style.get("reference_ellipsis_use_first", 19)),
            ellipsis=str(style.get("reference_ellipsis", ", ... ")),
            has_et_al=has_et_al,
        )
    non_empty_roles = {r for r in roles if r not in {"", "author"}}
    if len(non_empty_roles) == 1 and all(r in non_empty_roles for r in roles):
        names = format_reference_authors(
            contributors,
            max_authors=int(style.get("max_reference_authors", 20)),
            use_first=int(style.get("reference_ellipsis_use_first", 19)),
            ellipsis=str(style.get("reference_ellipsis", ", ... ")),
            has_et_al=has_et_al,
        )
        lbl = _role_display(next(iter(non_empty_roles)), len(contributors))
        return f"{names} ({lbl})" if lbl else names

    # Mixed roles (e.g. Writer + Director on a TV episode): group consecutive matching roles
    groups: list[tuple[str, list[Contributor]]] = []
    for contrib in contributors:
        r_key = clean_str(contrib.role).casefold()
        if groups and groups[-1][0] == r_key:
            groups[-1][1].append(contrib)
        else:
            groups.append((r_key, [contrib]))

    rendered_groups: list[str] = []
    for r_key, members in groups:
        if len(members) == 1:
            part = format_reference_contributor(members[0])
        else:
            part = format_reference_authors(members)
        if r_key and r_key != "author":
            lbl = _role_display(r_key, len(members))
            if lbl:
                part = f"{part} ({lbl})"
        if part:
            rendered_groups.append(part)

    if not rendered_groups:
        return ""
    if len(rendered_groups) == 1:
        return rendered_groups[0]
    return ", ".join(rendered_groups[:-1]) + ", & " + rendered_groups[-1]


def _is_av_episode(card: SourceCard) -> bool:
    container = clean_str(card.container_title)
    if not container:
        return False
    genre_low = clean_str(card.genre).casefold()
    if "episode" in genre_low:
        return True
    if clean_str(card.part_label):
        return True
    if container.casefold() in _VIDEO_PLATFORMS:
        return False
    if genre_low in {"film", "movie", "video", "webinar", "motion picture"}:
        return False
    return True


def _jurisdiction_is_obvious(jurisdiction: str, combined_legal_text: str) -> bool:
    if not jurisdiction:
        return True
    low = combined_legal_text.casefold()
    code = jurisdiction.upper()
    if jurisdiction.casefold() in low:
        return True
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
    if code == "AU":
        return any(tok in low for tok in ("(cth)", "australia", "(nsw)", "(vic)", "(qld)"))
    if code == "US":
        return any(tok in low for tok in ("u.s.c.", "stat.", "pub. l.", "united states", "u.s."))
    if code == "EU":
        return any(tok in low for tok in ("(eu)", "(ec)", "(eec)", "european union", "oj "))
    return False


def _court_is_encoded_in_citation(court: str, legal_citation: str) -> bool:
    if not court:
        return True
    if not legal_citation:
        return False
    cit_low = legal_citation.casefold()
    if court.casefold() in cit_low:
        return True
    return any(tok in cit_low for tok in _COURT_ENCODED_TOKENS)


# ---------------------------------------------------------------------------
# Individual APA 7th extended reference templates
# ---------------------------------------------------------------------------


def _format_software_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    ai_chat = is_ai_chat_software(card)
    general_ai = is_general_ai_tool(card)
    has_creators = _format_standard_author_and_date(
        builder, card, date_display=date_display, style=style
    )

    if ai_chat:
        title = format_work_title_sentence(card)
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        ver = format_version_apa(card.version, allow_verbatim_non_numeric=True)
        if ver:
            builder.append(f" ({ver})")
        append_stacked_brackets(builder, card, default_genre="Generative AI chat")
        if not has_creators:
            builder.ensure_period()
            builder.append(f" ({date_display}).")
        else:
            builder.ensure_period()
        model_name = strip_stray_trailing_period(
            sanitize_text_field(clean_str(card.container_title), max_len=240)
        )
        if model_name and not same_entity(sole_org_author_name(card), model_name):
            builder.space_if_needed()
            builder.append(model_name)
            builder.ensure_period()
        _append_doi_or_url(builder, card)
        return builder.build()

    if general_ai:
        title = combined_title(card)
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        ver = format_version_apa(card.version, allow_verbatim_non_numeric=True)
        if ver:
            builder.append(f" ({ver})")
        append_stacked_brackets(builder, card, default_genre="Large language model")
        if not has_creators:
            builder.ensure_period()
            builder.append(f" ({date_display}).")
        else:
            builder.ensure_period()
        # Sept 2025 APA rule: general AI tool omits publisher
        _append_doi_or_url(builder, card)
        return builder.build()

    # Standard statistical/coding software & mobile apps (APA §10.10)
    title = combined_title(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    ver = format_version_apa(card.version, allow_verbatim_non_numeric=True)
    if ver:
        builder.append(f" ({ver})")
    append_stacked_brackets(builder, card, default_genre="Computer software")
    if not has_creators:
        builder.ensure_period()
        builder.append(f" ({date_display}).")
    else:
        builder.ensure_period()
    pub = (
        clean_str(card.publisher) or clean_str(card.container_title) or clean_str(card.institution)
    )
    append_publisher(builder, card, pub)
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_social_media_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    handle = normalize_handle(card.handle)
    if card.authors:
        author_text = format_reference_authors(
            card.authors,
            max_authors=int(style.get("max_reference_authors", 20)),
            use_first=int(style.get("reference_ellipsis_use_first", 19)),
            ellipsis=str(style.get("reference_ellipsis", ", ... ")),
            has_et_al=card.has_et_al,
        )
        if handle:
            # APA §10.15: period goes AFTER [@handle]. (no extra period between org name and bracket)
            builder.append(f"{author_text} [{handle}].")
        else:
            builder.append(author_text)
            builder.ensure_period()
        builder.append(f" ({date_display}).")
    elif handle:
        # Handle-only author: no square brackets
        builder.append(f"{handle}.")
        builder.append(f" ({date_display}).")
    else:
        # Anonymous post fallback
        post_text = strip_stray_trailing_period(sanitize_text_field(clean_str(card.title)))
        if post_text:
            _append_italic_preserving_emojis(builder, post_text)
            append_translated_title(builder, card)
            append_stacked_brackets(builder, card, default_genre="Post")
            builder.ensure_period()
            builder.append(f" ({date_display}).")
            platform = clean_str(card.container_title) or clean_str(card.publisher)
            append_publisher(builder, card, platform)
            _append_doi_or_url(builder, card)
            return builder.build()
        builder.append(f"({date_display}).")

    # Preserve exact post capitalization, hashtags, @mentions, and upright emojis (NO sentence case)
    post_text = strip_stray_trailing_period(sanitize_text_field(clean_str(card.title)))
    if post_text:
        builder.space_if_needed()
        _append_italic_preserving_emojis(builder, post_text)
        append_translated_title(builder, card)
    append_stacked_brackets(builder, card, default_genre="Post")
    builder.ensure_period()

    platform = clean_str(card.container_title) or clean_str(card.publisher)
    append_publisher(builder, card, platform)
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_audiovisual_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    av_creators = audiovisual_primary_contributors(card)
    has_creators = False
    if av_creators:
        creator_str = _format_av_creators_apa(
            av_creators,
            style=style,
            has_et_al=card.has_et_al,
        )
        if creator_str:
            builder.append(creator_str)
            builder.ensure_period()
            builder.append(f" ({date_display}).")
            has_creators = True

    title = format_work_title_sentence(card)
    if _is_av_episode(card):
        # TV series episode or Audio podcast episode (APA §10.12–10.13)
        part_lbl = sanitize_text_field(clean_str(card.part_label), max_len=160)
        genre_low = clean_str(card.genre).casefold()
        is_podcast = "podcast" in genre_low or any(
            clean_str(c.role).casefold() == "host" for c in av_creators
        )
        default_bracket = "Audio podcast episode" if is_podcast else "TV series episode"
        if title:
            builder.space_if_needed()
            builder.append(title, italic=False)
            append_translated_title(builder, card)
        if part_lbl:
            builder.append(f" ({part_lbl})")
        append_stacked_brackets(builder, card, default_genre=default_bracket)
        if not has_creators:
            builder.ensure_period()
            builder.append(f" ({date_display}).")
        else:
            builder.ensure_period()

        series_title = strip_stray_trailing_period(
            format_container_title(card, target_casing="title")
        )
        av_creator_set = frozenset(av_creators)
        exec_producers = tuple(
            c
            for c in card.other_contributors
            if clean_str(c.role).casefold().replace(" ", "_") == "executive_producer"
            and c not in av_creator_set
        )
        if series_title:
            builder.space_if_needed()
            builder.append("In ")
            if exec_producers:
                ep_names = format_natural_contributors_list(exec_producers)
                ep_lbl = "Executive Producer" if len(exec_producers) == 1 else "Executive Producers"
                if ep_names:
                    builder.append(f"{ep_names} ({ep_lbl}), ")
            builder.append(series_title, italic=True)
            builder.ensure_period()
        append_publisher(builder, card, card.publisher or card.institution)
        _append_doi_or_url(builder, card)
        return builder.build()

    # Standalone Film / YouTube Video / Standalone Podcast / Webinar
    inferred_default = ""
    if not card.descriptors and not clean_str(card.genre):
        roles = {clean_str(c.role).casefold() for c in av_creators}
        if "director" in roles:
            inferred_default = "Film"
        elif "host" in roles:
            inferred_default = "Audio podcast"
        elif clean_str(card.url) or clean_str(card.container_title).casefold() in _VIDEO_PLATFORMS:
            inferred_default = "Video"

    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    append_stacked_brackets(builder, card, default_genre=inferred_default)
    if not has_creators:
        builder.ensure_period()
        builder.append(f" ({date_display}).")
    else:
        builder.ensure_period()

    pub = clean_str(card.publisher)
    platform = clean_str(card.container_title)
    if pub and platform and not same_entity(pub, platform):
        append_publisher(builder, card, pub)
        append_publisher(builder, card, platform)
    else:
        append_publisher(builder, card, pub or platform)
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_legislation_apa(card: SourceCard, *, year_suffix: str) -> StyledText:
    title = strip_stray_trailing_period(sanitize_text_field(clean_str(card.title)))
    legal_cit = sanitize_text_field(clean_str(card.legal_citation), max_len=300)
    if not title and not legal_cit:
        raise ValueError("Legislation requires a title or legal_citation.")

    builder = RunBuilder()
    if title:
        builder.append(title, italic=False)
        append_translated_title(builder, card)
    if legal_cit:
        if title:
            if legal_cit[0] in "([（":
                builder.append(f" {legal_cit}")
            else:
                builder.append(f", {legal_cit}")
        else:
            builder.append(legal_cit)

    # Smart year deduplication & consolidated-statute n.d. omission
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    elif not legal_cit:
        # No legal_citation and no published_date: only fall back to n.d. if title doesn't already carry a year
        if not extract_embedded_year(title):
            year_str = attach_year_suffix("n.d.", year_suffix)

    combined_legal = f"{title} {legal_cit}".strip()
    is_us_code = bool(_US_CODE_RE.search(legal_cit))
    if year_str and not is_us_code and text_contains_year(combined_legal, year_str):
        year_str = ""

    jurisdiction = normalize_jurisdiction(card.jurisdiction)
    show_juris = bool(jurisdiction) and not _jurisdiction_is_obvious(jurisdiction, combined_legal)

    paren_parts: list[str] = []
    if show_juris:
        paren_parts.append(jurisdiction)
    if year_str:
        paren_parts.append(year_str)
    if paren_parts:
        builder.append(f" ({' '.join(paren_parts)})")

    builder.ensure_period()
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_case_law_apa(card: SourceCard, *, year_suffix: str) -> StyledText:
    case_name = strip_stray_trailing_period(sanitize_text_field(clean_str(card.title)))
    legal_cit = sanitize_text_field(clean_str(card.legal_citation), max_len=300)
    if not case_name and not legal_cit:
        raise ValueError("Case law requires a title (case name) or legal_citation.")

    builder = RunBuilder()
    if case_name:
        builder.append(case_name, italic=False)
        append_translated_title(builder, card)
    if legal_cit:
        if case_name:
            builder.append(f", {legal_cit}")
        else:
            builder.append(legal_cit)

    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    elif not legal_cit and not extract_embedded_year(case_name):
        year_str = attach_year_suffix("n.d.", year_suffix)

    if year_str and text_contains_year(legal_cit, year_str):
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

    builder.ensure_period()
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_conference_paper_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    has_creators = _format_standard_author_and_date(
        builder, card, date_display=date_display, style=style
    )
    title = format_work_title_sentence(card)
    container = clean_str(card.container_title)

    if container:
        # Published in conference proceedings (APA §10.5)
        if title:
            builder.space_if_needed()
            builder.append(title, italic=False)
            append_translated_title(builder, card)
            append_stacked_brackets(builder, card)
            if not has_creators:
                builder.ensure_period()
                builder.append(f" ({date_display}).")
            else:
                builder.ensure_period()
        elif not has_creators:
            builder.append(f"({date_display}).")

        if clean_str(card.volume) and not card.editors:
            append_journal_source(builder, card)
        else:
            append_book_chapter_source(builder, card)
            append_publisher(builder, card, card.publisher or card.institution)
        _append_doi_or_url(builder, card)
        return builder.build()

    # Unpublished presentation / poster / keynote (APA §10.5)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)
    append_stacked_brackets(builder, card, default_genre="Conference presentation")
    if not has_creators:
        builder.ensure_period()
        builder.append(f" ({date_display}).")
    else:
        builder.ensure_period()

    conf_parts: list[str] = []
    conf_name = strip_stray_trailing_period(
        sanitize_text_field(clean_str(card.conference_name), max_len=300)
    )
    conf_loc = strip_stray_trailing_period(
        sanitize_text_field(clean_str(card.conference_location), max_len=240)
    )
    if conf_name:
        conf_parts.append(conf_name)
    if conf_loc:
        conf_parts.append(conf_loc)
    if conf_parts:
        builder.space_if_needed()
        builder.append(", ".join(conf_parts))
        builder.ensure_period()
    else:
        append_publisher(builder, card, card.publisher or card.institution or card.archive)

    _append_doi_or_url(builder, card)
    return builder.build()


def _format_dataset_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    has_creators = _format_standard_author_and_date(
        builder, card, date_display=date_display, style=style
    )
    title = format_work_title_sentence(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)

    id_parts: list[str] = []
    ident = sanitize_text_field(
        clean_str(card.archive_id) or clean_str(card.report_number), max_len=120
    )
    if ident:
        id_parts.append(ident)
    ver = format_version_apa(card.version, allow_verbatim_non_numeric=True)
    if ver:
        id_parts.append(ver)
    if id_parts:
        builder.append(f" ({'; '.join(id_parts)})")

    append_stacked_brackets(builder, card, default_genre="Data set")
    if not has_creators:
        builder.ensure_period()
        builder.append(f" ({date_display}).")
    else:
        builder.ensure_period()

    repo = clean_str(card.publisher) or clean_str(card.archive) or clean_str(card.institution)
    append_publisher(builder, card, repo)
    _append_doi_or_url(builder, card)
    return builder.build()


def _format_standard_apa(
    card: SourceCard, *, date_display: str, style: Mapping[str, Any]
) -> StyledText:
    builder = RunBuilder()
    has_creators = _format_standard_author_and_date(
        builder, card, date_display=date_display, style=style
    )
    title = format_work_title_sentence(card)
    if title:
        builder.space_if_needed()
        builder.append(title, italic=True)
        append_translated_title(builder, card)

    # Verbatim standard code: NEVER pass through _format_report_identifier()!
    std_code = sanitize_text_field(
        clean_str(card.part_label) or clean_str(card.report_number) or clean_str(card.archive_id),
        max_len=160,
    )
    if std_code:
        builder.append(f" ({std_code})")
    # No default [Standard] bracket unless explicitly supplied
    append_stacked_brackets(builder, card)
    if not has_creators:
        builder.ensure_period()
        builder.append(f" ({date_display}).")
    else:
        builder.ensure_period()

    append_publisher(builder, card, card.publisher or card.institution)
    _append_doi_or_url(builder, card)
    return builder.build()


def format_extended_reference_apa(
    card: SourceCard,
    *,
    year_suffix: str = "",
    style: Mapping[str, Any],
) -> StyledText | None:
    """Format an extended APA 7th ``SourceCard``, or return ``None`` for core types."""
    stype = normalize_source_type(card.source_type)
    if stype not in EXTENDED_SOURCE_TYPES:
        return None
    missing_year = str(style.get("missing_year", "n.d."))
    date_display = format_bib_date(card, year_suffix=year_suffix, missing_year=missing_year)

    if stype == SourceType.SOFTWARE:
        return _format_software_apa(card, date_display=date_display, style=style)
    if stype == SourceType.SOCIAL_MEDIA:
        return _format_social_media_apa(card, date_display=date_display, style=style)
    if stype == SourceType.AUDIOVISUAL:
        return _format_audiovisual_apa(card, date_display=date_display, style=style)
    if stype == SourceType.LEGISLATION:
        return _format_legislation_apa(card, year_suffix=year_suffix)
    if stype == SourceType.CASE_LAW:
        return _format_case_law_apa(card, year_suffix=year_suffix)
    if stype == SourceType.CONFERENCE_PAPER:
        return _format_conference_paper_apa(card, date_display=date_display, style=style)
    if stype == SourceType.DATASET:
        return _format_dataset_apa(card, date_display=date_display, style=style)
    if stype == SourceType.STANDARD:
        return _format_standard_apa(card, date_display=date_display, style=style)
    return None


# ---------------------------------------------------------------------------
# Legal in-text formatting helpers (APA Ch. 11)
# ---------------------------------------------------------------------------


def is_legal_source(card: SourceCard) -> bool:
    """True when ``card`` is ``legislation`` or ``case_law``."""
    return normalize_source_type(card.source_type) in {SourceType.LEGISLATION, SourceType.CASE_LAW}


def format_legal_in_text_runs(card: SourceCard) -> tuple[tuple[TextRun, ...], str]:
    """Return ``(runs, collapse_key)`` for an APA 7th legal in-text citation.

    - ``legislation``: roman, verbatim full/short title (never truncated to 4 words).
    - ``case_law``: italicized, verbatim full/short case name (APA §11.4).
    """
    stype = normalize_source_type(card.source_type)
    label = strip_stray_trailing_period(
        sanitize_text_field(
            clean_str(card.short_title) or clean_str(card.title) or clean_str(card.legal_citation)
        )
    )
    if not label:
        label = "Untitled"
    is_italic = stype == SourceType.CASE_LAW
    prefix = "case:" if is_italic else "law:"
    return ((TextRun(label, italic=is_italic),), f"{prefix}{label.casefold()}")


def format_legal_in_text_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Return the in-text year for a legal source, omitting redundant or consolidated-statute dates."""
    stype = normalize_source_type(card.source_type)
    label = sanitize_text_field(
        clean_str(card.short_title) or clean_str(card.title) or clean_str(card.legal_citation)
    )
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = attach_year_suffix(base_year_label(card.published_date, ""), year_suffix)
    elif clean_str(card.legal_citation):
        embedded = extract_embedded_year(card.legal_citation)
        if embedded:
            year_str = attach_year_suffix(embedded, year_suffix)
        else:
            # Consolidated statute (e.g. HK Cap. 486) with no year: omit n.d.
            return ""
    else:
        embedded_title = extract_embedded_year(label)
        if embedded_title:
            return ""
        year_str = attach_year_suffix(missing_year, year_suffix)

    if stype == SourceType.LEGISLATION and year_str and text_contains_year(label, year_str):
        return ""
    return year_str
