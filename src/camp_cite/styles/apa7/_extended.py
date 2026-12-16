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
    normalize_role,
    primary_creators,
    single_author_sort_key,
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
    clean_genre_key,
    combined_title,
    extract_embedded_year,
    format_bib_date,
    format_container_title,
    format_doi_or_url_apa,
    format_edition_apa,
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
_EMOJI_ATOM: Final[str] = r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B05-\u2B55]"
_EMOJI_RUN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"[\U0001F1E6-\U0001F1FF]{2}"
    r"|[0-9#*]\uFE0F?\u20E3"
    rf"|{_EMOJI_ATOM}(?:[\uFE0F\u20E3\U0001F3FB-\U0001F3FF]|\u200D{_EMOJI_ATOM}[\uFE0F\U0001F3FB-\U0001F3FF]?){{0,8}}"
    r")"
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

_COURT_ENCODED_TOKENS: Final[tuple[str, ...]] = (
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
_US_REPORTS_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b")
_US_CODE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:U\.S\.C\.|Stat\.|C\.F\.R\.|Pub\.\s*+L\.)", re.IGNORECASE
)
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
    key = normalize_role(role)
    if key in _AV_ROLE_LABELS:
        sing, plur = _AV_ROLE_LABELS[key]
        return sing if count == 1 else plur
    words = [w.capitalize() for w in key.replace("_", " ").split() if w]
    label = " ".join(words)
    if not label:
        return ""
    return label if count == 1 or label.endswith("s") else f"{label}s"


def _join_formatted_entries(
    entries: Sequence[str],
    *,
    style: Mapping[str, Any],
    has_et_al: bool = False,
) -> str:
    items = [e for e in entries if e]
    if not items:
        return ""
    max_authors = int(style.get("max_reference_authors", 20))
    use_first = int(style.get("reference_ellipsis_use_first", 19))
    ellipsis = str(style.get("reference_ellipsis", ", ... "))
    if len(items) == 1:
        return f"{items[0]}, et al." if has_et_al else items[0]
    if len(items) <= max_authors:
        if has_et_al:
            return ", ".join(items) + ", et al."
        return ", ".join(items[:-1]) + ", & " + items[-1]
    return f"{', '.join(items[:use_first])}{ellipsis}{items[-1]}"


def _format_av_creators_apa(
    contributors: Sequence[Contributor],
    *,
    style: Mapping[str, Any],
    has_et_al: bool = False,
) -> str:
    """Format audiovisual contributors with per-role labels (plural or mixed TV roles)."""
    if not contributors:
        return ""
    roles = [normalize_role(c.role) for c in contributors]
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

    # Mixed roles (e.g. Writer + Director on a TV episode): merge same-person multi-role entries
    # and emit each contributor with their role(s), using ONE '&' before the final contributor.
    merged_people: list[tuple[tuple[str, str], Contributor, list[str]]] = []
    index_by_person: dict[tuple[str, str], int] = {}
    for contrib in contributors:
        p_key = single_author_sort_key(contrib)
        r_key = normalize_role(contrib.role)
        if p_key in index_by_person:
            existing_roles = merged_people[index_by_person[p_key]][2]
            if r_key and r_key != "author" and r_key not in existing_roles:
                existing_roles.append(r_key)
        else:
            index_by_person[p_key] = len(merged_people)
            init_roles = [r_key] if (r_key and r_key != "author") else []
            merged_people.append((p_key, contrib, init_roles))

    rendered: list[str] = []
    for _p_key, contrib, r_keys in merged_people:
        name = format_reference_contributor(contrib)
        if not name:
            continue
        if r_keys:
            role_labels = [lbl for rk in r_keys if (lbl := _role_display(rk, 1))]
            if role_labels:
                name = f"{name} ({' & '.join(role_labels)})"
        rendered.append(name)

    return _join_formatted_entries(rendered, style=style, has_et_al=has_et_al)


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


_is_av_episode = is_av_episode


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
    if _US_REPORTS_RE.search(legal_citation) is not None:
        return True
    return any(tok in cit_low for tok in _COURT_ENCODED_TOKENS)


def _legal_citation_contains_year(legal_cit: str, year_str: str) -> bool:
    """True when ``legal_cit`` encodes the decision year (not a bare reporter page number)."""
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


def _truncate_social_post_apa(text: str, *, max_words: int = 20) -> str:
    """Truncate APA §10.15 social-media post text to the first 20 words without ellipsis."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words])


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
    raw_sw = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    default_sw_genre = "Mobile app" if raw_sw == "mobile_app" else "Computer software"
    append_stacked_brackets(builder, card, default_genre=default_sw_genre)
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
        post_text = strip_stray_trailing_period(
            _truncate_social_post_apa(sanitize_text_field(clean_str(card.title)))
        )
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
    post_text = strip_stray_trailing_period(
        _truncate_social_post_apa(sanitize_text_field(clean_str(card.title)))
    )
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
    handle = normalize_handle(card.handle)
    has_creators = False
    if av_creators:
        creator_str = _format_av_creators_apa(
            av_creators,
            style=style,
            has_et_al=card.has_et_al,
        )
        if creator_str:
            if handle:
                builder.append(f"{creator_str} [{handle}].")
            else:
                builder.append(creator_str)
                builder.ensure_period()
            builder.append(f" ({date_display}).")
            has_creators = True
    elif handle:
        builder.append(handle)
        builder.ensure_period()
        builder.append(f" ({date_display}).")
        has_creators = True
    elif card.editors:
        ed_text = format_reference_authors(
            card.editors,
            max_authors=int(style.get("max_reference_authors", 20)),
            use_first=int(style.get("reference_ellipsis_use_first", 19)),
            ellipsis=str(style.get("reference_ellipsis", ", ... ")),
            has_et_al=card.has_et_al,
        )
        if ed_text:
            ed_lbl = "Ed." if len(card.editors) == 1 else "Eds."
            builder.append(f"{ed_text} ({ed_lbl}).")
            builder.append(f" ({date_display}).")
            has_creators = True

    title = format_work_title_sentence(card)
    if is_av_episode(card):
        # TV series episode or Audio podcast episode (APA §10.12–10.13)
        part_lbl = sanitize_text_field(clean_str(card.part_label), max_len=160)
        genre_low = clean_genre_key(card.genre)
        raw_av = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
        is_podcast = (
            "podcast" in genre_low
            or raw_av == "podcast"
            or any(normalize_role(c.role) == "host" for c in av_creators)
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
            format_container_title(card, target_casing="sentence")
        )
        av_creator_set = frozenset(av_creators)
        exec_producers = tuple(
            c
            for c in card.other_contributors
            if normalize_role(c.role) == "executive_producer" and c not in av_creator_set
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
    if not card.descriptors and not clean_genre_key(card.genre):
        raw_av = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
        roles = {normalize_role(c.role) for c in av_creators}
        if raw_av == "webinar":
            inferred_default = "Webinar"
        elif raw_av in {"film", "movie", "motion_picture"} or "director" in roles:
            inferred_default = "Film"
        elif raw_av == "podcast" or "host" in roles:
            inferred_default = "Audio podcast"
        elif clean_str(card.url) or clean_str(card.container_title).casefold() in _AV_PLATFORMS:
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
        append_publisher(builder, card, platform, include_parent_org=False)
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

    if (
        year_str
        and not year_suffix
        and not is_us_code
        and text_contains_year(combined_legal, year_str)
    ):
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
    raw_cp = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    default_cp_genre = "Poster presentation" if raw_cp == "poster" else "Conference presentation"
    append_stacked_brackets(builder, card, default_genre=default_cp_genre)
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
    std_paren_parts: list[str] = []
    if std_code:
        std_paren_parts.append(std_code)
    std_ed = format_edition_apa(card.edition)
    if std_ed:
        std_paren_parts.append(std_ed)
    std_ver = format_version_apa(card.version, allow_verbatim_non_numeric=True)
    if std_ver:
        std_paren_parts.append(std_ver)
    if std_paren_parts:
        builder.append(f" ({', '.join(std_paren_parts)})")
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
    else:
        embedded = extract_embedded_year(clean_str(card.legal_citation)) or extract_embedded_year(
            clean_str(card.title)
        )
        if embedded:
            year_str = attach_year_suffix(embedded, year_suffix)
        elif clean_str(card.legal_citation):
            # Consolidated statute (e.g. HK Cap. 486) with no year: omit n.d. unless disambiguating
            return attach_year_suffix(missing_year, year_suffix) if year_suffix else ""
        else:
            year_str = attach_year_suffix(missing_year, year_suffix)

    if (
        stype == SourceType.LEGISLATION
        and year_str
        and not year_suffix
        and text_contains_year(label, year_str)
    ):
        return ""
    return year_str
