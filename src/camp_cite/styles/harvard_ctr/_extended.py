"""Extended UK Cite Them Right (13th ed.) Harvard source templates.

Covers all 8 extended SourceTypes:
- ``software`` (Computer programs/software, mobile apps, Generative AI / LLMs)
- ``social_media`` (G26.2: X/Twitter, Instagram, LinkedIn, TikTok, Facebook, Reddit)
- ``audiovisual`` (Films, Online videos/YouTube, Podcasts, TV programmes, Webinars)
- ``legislation`` (UK, HK, CN, AU, US, EU statutes & ordinances)
- ``case_law`` (UK, HK, CN, AU, US, EU cases & neutral citations)
- ``conference_paper`` (Published proceedings & unpublished presentations)
- ``dataset`` (Published datasets & repositories)
- ``standard`` (BSI, ISO, IEEE, ASTM technical standards)

Strictly one-way DAG: imports only stdlib, ``model``, ``coerce``, ``pages``,
``_authors``, and ``_common`` (never imports ``_format``, ``_runs``, or ``__init__``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.coerce import (
    normalize_descriptors,
    normalize_handle,
    normalize_jurisdiction,
    sanitize_text_field,
)
from camp_cite.model import SourceType, TextRun
from camp_cite.pages import page_label, page_prefix
from camp_cite.styles.harvard_ctr._authors import (
    clean_genre_key,
    clean_str,
    clean_text,
    format_natural_initials_list,
    is_ctr_film_or_tv_title_led,
    is_ctr_tv_source,
    normalize_role_ctr,
)
from camp_cite.styles.harvard_ctr._common import (
    StyledLine,
    doi_label,
    editor_prefix,
    ends_terminal,
    extract_embedded_year,
    finish_styled_line,
    format_ctr_locator,
    format_ctr_work_title,
    format_day_month_from_date_obj,
    format_version_ctr,
    italicize_et_al_runs,
    needs_accessed_date,
    normalize_ctr_pages,
    published_day_month,
    resolve_author_string,
    resolve_mapping_source_type,
    split_chapter_container,
    text_contains_year,
    volume_label,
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

_CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")
_UK_ACT_CHAPTER_RE: Final[re.Pattern[str]] = re.compile(r"^c\.\s*+\d+", re.IGNORECASE)
_HK_CAP_RE: Final[re.Pattern[str]] = re.compile(r"^\(?Cap\.\s*+\d+", re.IGNORECASE)
_MISSING_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:no\s++date|n\.d\.?|nd)(?:[-\s]+[a-z])?$",
    re.IGNORECASE,
)
_YEAR_WITH_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}[a-z]$")


def _strip_end_dot(text: str) -> str:
    s = text.strip()
    if s.endswith(".") and not s.endswith(".."):
        return s[:-1].rstrip()
    return s


def _strip_balanced_single_quotes(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] in ("'", "\u2018") and s[-1] in ("'", "\u2019"):
        return s[1:-1].strip()
    return s


def _stacked_brackets_ctr(
    source: Mapping[str, Any],
    *,
    default_label: str = "",
    normalize_map: Mapping[str, str] | None = None,
) -> str:
    labels: list[str] = []
    seen: set[str] = set()
    for desc in normalize_descriptors(source.get("descriptors")):
        mapped = normalize_map.get(desc.casefold(), desc) if normalize_map else desc
        if mapped and mapped.casefold() not in seen:
            seen.add(mapped.casefold())
            labels.append(mapped)
    genre = sanitize_text_field(clean_str(source.get("genre")), max_len=120).strip("[]").strip()
    if genre:
        mapped = normalize_map.get(genre.casefold(), genre) if normalize_map else genre
        if mapped and mapped.casefold() not in seen:
            seen.add(mapped.casefold())
            labels.append(mapped)
    if not labels and default_label:
        labels.append(default_label)
    out: list[str] = []
    for lbl in labels:
        if not lbl:
            continue
        formatted = lbl[0].upper() + lbl[1:] if lbl[0].islower() else lbl
        out.append(f"[{formatted}]")
    return " ".join(out)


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


def _append_locator(
    parts: list[tuple[str, bool]],
    *,
    doi: str | None,
    url: str | None,
    accessed: str | None,
    web: bool,
) -> None:
    locator = format_ctr_locator(doi, url, accessed, web=web)
    if locator:
        sep = " " if ends_terminal(parts) else ". "
        parts.append((f"{sep}{locator}", False))
    elif parts and not ends_terminal(parts):
        parts.append((".", False))


def _resolve_year(
    source: Mapping[str, Any],
    *,
    year_override: str | None,
    missing_year: str | None,
) -> str:
    if year_override is not None:
        return year_override
    yr = clean_text(source.get("year"))
    if yr:
        return yr
    # Fall back to conference_date year when present
    conf_date = source.get("conference_date")
    if isinstance(conf_date, Mapping) and isinstance(conf_date.get("year"), int):
        return str(conf_date["year"])
    if isinstance(conf_date, str):
        embedded = extract_embedded_year(conf_date)
        if embedded:
            return embedded
    return missing_year or ""


def _is_explicit_year(year: str) -> bool:
    s = year.strip()
    return bool(s) and _MISSING_YEAR_PREFIX_RE.fullmatch(s) is None


def _has_year_suffix(year: str) -> bool:
    return bool(_YEAR_WITH_SUFFIX_RE.fullmatch(year.strip()))


def _contributors_by_role(source: Mapping[str, Any], roles: frozenset[str]) -> list[Any]:
    other = source.get("other_contributors")
    if not isinstance(other, (list, tuple)):
        return []
    matched: list[Any] = []
    for item in other:
        if isinstance(item, Mapping):
            r = normalize_role_ctr(item.get("role"))
            if r in roles:
                matched.append(item)
    return matched


def _promote_other_contributors_author(
    source: Mapping[str, Any], style: Mapping[str, Any] | None
) -> str:
    author = resolve_author_string(source, style)
    if author:
        return author
    other = source.get("other_contributors")
    if isinstance(other, (list, tuple)) and other:
        non_ep = [
            item
            for item in other
            if not (
                isinstance(item, Mapping)
                and normalize_role_ctr(item.get("role")) == "executive_producer"
            )
        ]
        chosen = non_ep or list(other)
        return resolve_author_string({**source, "authors": chosen}, style)
    return ""


# ---------------------------------------------------------------------------
# Individual Harvard CTR 13th ed. extended templates
# ---------------------------------------------------------------------------


def _format_software_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    author = resolve_author_string(source, style)
    title = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    ver = format_version_ctr(source.get("version"))
    publisher = sanitize_text_field(
        clean_str(source.get("publisher")) or clean_str(source.get("institution")), max_len=300
    )
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))
    day_month = published_day_month(source, year)
    genre_key = clean_genre_key(source.get("genre"))

    is_ai_response = (
        genre_key in {"generative ai response", "ai response"}
        or title.casefold().startswith("ai-generated ")
        or " response to " in title.casefold()
    )
    if is_ai_response:
        parts_ai: list[tuple[str, bool]] = []
        if author and year:
            parts_ai.append((f"{author} ({year})", False))
        elif author:
            parts_ai.append((author, False))
        if title:
            if parts_ai:
                parts_ai.append((" ", False))
            parts_ai.append((title, False))
            if not author and year:
                parts_ai.append((f" ({year})", False))
        if day_month:
            parts_ai.append((f", {day_month}", False))
        web_ai = needs_accessed_date(
            source,
            container=None,
            volume=None,
            issue=None,
            article_number=None,
            doi=doi,
            url=url,
        )
        _append_locator(parts_ai, doi=doi, url=url, accessed=accessed, web=web_ai)
        return finish_styled_line(parts_ai)

    raw_sw = (
        clean_str(source.get("raw_source_type") or source.get("type"))
        .casefold()
        .replace("-", "_")
        .replace(" ", "_")
    )
    if raw_sw == "mobile_app":
        default_sw_label = "Mobile app"
    elif raw_sw in {"llm", "generative_ai", "ai"}:
        default_sw_label = "Large language model"
    else:
        default_sw_label = "Computer program"
    brackets = _stacked_brackets_ctr(
        source,
        default_label=default_sw_label,
        normalize_map={
            "computer software": "Computer program",
            "generative ai chat": "Large language model",
            "generative ai": "Large language model",
            "ai chat": "Large language model",
            "llm": "Large language model",
            "large language model": "Large language model",
        },
    )

    parts: list[tuple[str, bool]] = []
    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))

    if title:
        if parts:
            parts.append((" ", False))
        parts.append((title, True))
        if not author and year:
            parts.append((f" ({year})", False))

    if ver:
        parts.append((f" ({ver})", False))
    if brackets:
        parts.append((f" {brackets}", False))

    # CTR 13th omits place of publication; emit publisher ONLY when offline and distinct.
    if not url and not doi and publisher:
        sep = " " if ends_terminal(parts) else ". "
        parts.append((f"{sep}{publisher}", False))

    web = needs_accessed_date(
        source,
        container=None,
        volume=None,
        issue=None,
        article_number=None,
        doi=doi,
        url=url,
    )
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_social_media_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    author = resolve_author_string(source, style)
    handle = normalize_handle(clean_str(source.get("handle")))
    title = _strip_balanced_single_quotes(
        _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    )
    platform = sanitize_text_field(
        clean_str(source.get("container")) or clean_str(source.get("publisher")), max_len=120
    )
    day_month = published_day_month(source, year)
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    parts: list[tuple[str, bool]] = []
    if author:
        lead = f"{author} [{handle}]" if handle else author
        parts.append((f"{lead} ({year})" if year else lead, False))
    elif handle:
        parts.append((f"{handle} ({year})" if year else handle, False))
    elif year:
        parts.append((f"({year})", False))

    if title:
        if parts:
            parts.append((" ", False))
        parts.append((f"'{title}'", False))

    # CTR G26.2: Platform in roman square brackets, NOT italicized!
    if platform:
        parts.append((f" [{platform}]", False))
    if day_month:
        parts.append((f" {day_month}", False))

    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_audiovisual_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    title = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    container = _strip_end_dot(sanitize_text_field(clean_str(source.get("container"))))
    genre_low = clean_genre_key(source.get("genre"))
    raw_type = (
        clean_str(source.get("raw_source_type") or source.get("type"))
        .casefold()
        .replace("-", "_")
        .replace(" ", "_")
    )
    part_label = sanitize_text_field(clean_str(source.get("part_label")), max_len=160)
    translated = _strip_end_dot(sanitize_text_field(clean_str(source.get("translated_title"))))
    publisher = sanitize_text_field(
        clean_str(source.get("publisher")) or clean_str(source.get("institution")), max_len=300
    )
    day_month = published_day_month(source, year)
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    parts: list[tuple[str, bool]] = []

    # 1. TV programme / episode / broadcast
    if is_ctr_tv_source(source):
        same_tv_title = bool(container and title and container.casefold() == title.casefold())
        if container and title and not same_tv_title:
            parts.append((f"'{title}'", False))
            if year:
                parts.append((f" ({year})", False))
            parts.append((" ", False))
            parts.append((container, True))
            if part_label:
                parts.append((f", {part_label}", False))
        else:
            prog = title or container
            if prog:
                parts.append((prog, True))
            if year:
                parts.append((f" ({year})", False))
        if publisher:
            sep = " " if ends_terminal(parts) else ". "
            parts.append((f"{sep}{publisher}", False))
        web = not bool(doi) and bool(url)
        _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
        return finish_styled_line(parts)

    # 2. Film (title-led!)
    if is_ctr_film_or_tv_title_led(source):
        if title:
            parts.append((title, True))
        if translated:
            parts.append((f" [{translated}]", False))
        if year:
            parts.append((f" ({year})", False))
        directors = _contributors_by_role(source, frozenset({"director"}))
        if not directors:
            raw_authors = source.get("authors") or source.get("author")
            if raw_authors:
                dir_str, _cnt = format_natural_initials_list(raw_authors, style)
            else:
                dir_str = ""
        else:
            dir_str, _cnt = format_natural_initials_list(directors, style)
        if dir_str:
            parts.append((f" Directed by {dir_str}", False))
        parts.append((" [Film]", False))
        if publisher and not url:
            parts.append((f". {publisher}", False))
        web = not bool(doi) and bool(url)
        _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
        return finish_styled_line(parts)

    # 3. Podcast
    is_podcast = (
        "podcast" in genre_low
        or raw_type == "podcast"
        or bool(_contributors_by_role(source, frozenset({"host"})))
    )
    if is_podcast:
        presenter = _promote_other_contributors_author(source, style)
        if presenter and year:
            parts.append((f"{presenter} ({year})", False))
        elif presenter:
            parts.append((presenter, False))
        if container and title:
            if title.casefold() == container.casefold() or title.casefold().startswith(
                container.casefold() + ":"
            ):
                combined = title
            else:
                combined = f"{container}: {title}"
        else:
            combined = title or container
        if combined:
            if parts:
                parts.append((" ", False))
            parts.append((combined, True))
            if not presenter and year:
                parts.append((f" ({year})", False))
        parts.append((" [Podcast]", False))
        if day_month:
            parts.append((f". {day_month}", False))
        if publisher and not url and not doi:
            parts.append((f". {publisher}", False))
        web = not bool(doi) and bool(url)
        _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
        return finish_styled_line(parts)

    # 4. Online video (YouTube / TED / Vimeo / Webinar)
    creator = _promote_other_contributors_author(source, style)
    if creator and year:
        parts.append((f"{creator} ({year})", False))
    elif creator:
        parts.append((creator, False))
    if title:
        if parts:
            parts.append((" ", False))
        parts.append((title, True))
        if not creator and year:
            parts.append((f" ({year})", False))
    if "webinar" in genre_low or raw_type == "webinar":
        parts.append((" [Webinar]", False))
    if day_month:
        sep = " " if ends_terminal(parts) else ". "
        parts.append((f"{sep}{day_month}", False))
    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_legislation_ctr(source: Mapping[str, Any], *, year: str) -> StyledLine:
    title = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    legal_cit = sanitize_text_field(clean_str(source.get("legal_citation")), max_len=300)
    if not title and not legal_cit:
        raise ValueError("Legislation requires a title or legal_citation.")

    translated = _strip_end_dot(sanitize_text_field(clean_str(source.get("translated_title"))))
    jurisdiction = normalize_jurisdiction(clean_str(source.get("jurisdiction")))
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    combined = f"{title} {legal_cit}".strip()
    eff_year = year if _is_explicit_year(year) else ""
    if not eff_year and not legal_cit and not extract_embedded_year(title):
        eff_year = year  # keep "no date" only if no legal_citation and no year in title
    if eff_year and not _has_year_suffix(eff_year) and text_contains_year(combined, eff_year):
        eff_year = ""

    show_juris = bool(jurisdiction) and not _jurisdiction_is_obvious(jurisdiction, combined)

    parts: list[tuple[str, bool]] = []
    # UK Act pattern: *Equality Act 2010, c. 15*.
    is_uk_act = bool(title and legal_cit and _UK_ACT_CHAPTER_RE.match(legal_cit))
    # HK Ordinance pattern: *Personal Data (Privacy) Ordinance* (Cap. 486).
    is_hk_ord = bool(title and legal_cit and (jurisdiction == "HK" or _HK_CAP_RE.match(legal_cit)))

    if is_uk_act:
        parts.append((f"{title}, {legal_cit}", True))
        if translated:
            parts.append((f" [{translated}]", False))
        if eff_year:
            parts.append((f" ({eff_year})", False))
    elif is_hk_ord:
        parts.append((title, True))
        if translated:
            parts.append((f" [{translated}]", False))
        cap_wrapped = legal_cit if legal_cit.startswith("(") else f"({legal_cit})"
        parts.append((f" {cap_wrapped}", False))
        if eff_year:
            parts.append((f" ({eff_year})", False))
    else:
        if title:
            parts.append((title, True))
        if translated:
            parts.append((f"{' ' if parts else ''}[{translated}]", False))
        if eff_year:
            parts.append((f"{' ' if parts else ''}({eff_year})", False))
        if legal_cit:
            if parts:
                if legal_cit[0] in "([（":
                    parts.append((f" {legal_cit}", False))
                else:
                    parts.append((f", {legal_cit}", False))
            else:
                parts.append((legal_cit, False))

    if show_juris:
        parts.append((f"{' ' if parts else ''}({jurisdiction})", False))

    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_case_law_ctr(source: Mapping[str, Any], *, year: str) -> StyledLine:
    case_name = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    legal_cit = sanitize_text_field(clean_str(source.get("legal_citation")), max_len=300)
    if not case_name and not legal_cit:
        raise ValueError("Case law requires a title (case name) or legal_citation.")

    translated = _strip_end_dot(sanitize_text_field(clean_str(source.get("translated_title"))))
    court = sanitize_text_field(clean_str(source.get("court")), max_len=240)
    container = _strip_end_dot(sanitize_text_field(clean_str(source.get("container"))))
    vol = volume_label(source.get("volume"))
    pages = normalize_ctr_pages(page_label(source.get("pages")))
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    eff_year = year if _is_explicit_year(year) else ""
    if eff_year and not _has_year_suffix(eff_year) and text_contains_year(legal_cit, eff_year):
        eff_year = ""

    show_court = bool(court) and (not legal_cit or court.casefold() not in legal_cit.casefold())

    parts: list[tuple[str, bool]] = []
    if case_name:
        clean_case = _strip_balanced_single_quotes(case_name)
        parts.append((f"'{clean_case}'", False))
    if translated:
        parts.append((f"{' ' if parts else ''}[{translated}]", False))
    if eff_year:
        parts.append((f"{' ' if parts else ''}({eff_year})", False))

    lead_sp = " " if parts else ""
    if legal_cit:
        if show_court:
            parts.append((f"{lead_sp}{court}, {legal_cit}", False))
        else:
            parts.append((f"{lead_sp}{legal_cit}", False))
        if container:
            parts.append((". ", False))
            parts.append((container, True))
    elif container:
        if show_court:
            parts.append((f"{lead_sp}{court},", False))
            parts.append((" ", False))
        elif lead_sp:
            parts.append((lead_sp, False))
        parts.append((container, True))
        detail = ""
        if vol:
            detail += f", {vol}"
        if pages:
            detail += f", {page_prefix(pages)} {pages}"
        if detail:
            parts.append((detail, False))
    elif show_court:
        parts.append((f"{lead_sp}{court}", False))

    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_conference_paper_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    author = resolve_author_string(source, style)
    raw_title = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    title = format_ctr_work_title(source, raw_title) if raw_title else ""
    container = _strip_end_dot(sanitize_text_field(clean_str(source.get("container"))))
    conf_name = _strip_end_dot(
        sanitize_text_field(clean_str(source.get("conference_name")), max_len=300)
    )
    conf_loc = _strip_end_dot(
        sanitize_text_field(clean_str(source.get("conference_location")), max_len=240)
    )
    conf_day_month = format_day_month_from_date_obj(source.get("conference_date"), year) or (
        published_day_month(source, year)
    )
    publisher = sanitize_text_field(
        clean_str(source.get("publisher")) or clean_str(source.get("institution")), max_len=300
    )
    pages = normalize_ctr_pages(page_label(source.get("pages")))
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    parts: list[tuple[str, bool]] = []
    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))

    if container:
        # Published in proceedings
        if title:
            if parts:
                parts.append((" ", False))
            if not author and year:
                parts.append((f"'{title}' ({year}),", False))
            else:
                parts.append((f"'{title}',", False))
        ch_prefix = editor_prefix(source, style)
        italic_container = container
        if not ch_prefix:
            ch_prefix, italic_container = split_chapter_container(container)
        if parts:
            parts.append((" ", False))
        if ch_prefix:
            parts.append((ch_prefix, False))
        else:
            parts.append(("in ", False))
        italic_container = format_ctr_work_title(
            source, italic_container, provenance_key="container_title"
        )
        parts.append((italic_container, True))

        conf_meta: list[str] = []
        if conf_name and conf_name.casefold() not in italic_container.casefold():
            conf_meta.append(conf_name)
        if conf_loc:
            conf_meta.append(conf_loc)
        if conf_day_month:
            conf_meta.append(conf_day_month)
        if conf_meta:
            parts.append((". " + ", ".join(conf_meta), False))

        if publisher:
            parts.append((f". {publisher}", False))
        if pages:
            parts.append((f", {page_prefix(pages)} {pages}", False))

        web = not bool(doi) and bool(url)
        _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
        return finish_styled_line(parts)

    # Unpublished presentation / poster / keynote
    if title:
        if parts:
            parts.append((" ", False))
        if not author and year:
            parts.append((f"'{title}' ({year})", False))
        else:
            parts.append((f"'{title}'", False))
    raw_cp = (
        clean_str(source.get("raw_source_type") or source.get("type"))
        .casefold()
        .replace("-", "_")
        .replace(" ", "_")
    )
    if (
        raw_cp == "poster"
        and not clean_genre_key(source.get("genre"))
        and not normalize_descriptors(source.get("descriptors"))
    ):
        parts.append((" [Poster]", False))
    if conf_name:
        if parts:
            parts.append((", ", False))
        parts.append((conf_name, True))
    loc_date: list[str] = []
    if conf_loc:
        loc_date.append(conf_loc)
    if conf_day_month:
        loc_date.append(conf_day_month)
    if loc_date:
        sep = " " if ends_terminal(parts) else ". "
        parts.append((sep + ", ".join(loc_date), False))

    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_dataset_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    author = resolve_author_string(source, style)
    raw_title = _strip_balanced_single_quotes(
        _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    )
    title = format_ctr_work_title(source, raw_title) if raw_title else ""
    ver = format_version_ctr(source.get("version"))
    archive_or_pub = sanitize_text_field(
        clean_str(source.get("archive"))
        or clean_str(source.get("publisher"))
        or clean_str(source.get("institution")),
        max_len=300,
    )
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    genre_key = clean_genre_key(source.get("genre"))
    has_explicit_qual = bool(normalize_descriptors(source.get("descriptors"))) or (
        bool(genre_key) and genre_key not in {"dataset", "data set"}
    )
    brackets = (
        _stacked_brackets_ctr(
            source,
            default_label="",
            normalize_map={"data set": "Dataset"},
        )
        if has_explicit_qual
        else ""
    )

    parts: list[tuple[str, bool]] = []
    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))

    if title:
        if parts:
            parts.append((" ", False))
        # CTR 13th G17.3: dataset titles are single-quoted and roman (not italicized).
        parts.append((f"'{title}'", False))
        if not author and year:
            parts.append((f" ({year})", False))

    if ver:
        parts.append((f" ({ver})", False))
    if brackets:
        parts.append((f" {brackets}", False))
    if archive_or_pub and not (author and archive_or_pub.casefold() == author.casefold()):
        sep = " " if ends_terminal(parts) else ". "
        parts.append((f"{sep}{archive_or_pub}", False))

    web = needs_accessed_date(
        source,
        container=None,
        volume=None,
        issue=None,
        article_number=None,
        doi=doi,
        url=url,
    )
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def _format_standard_ctr(
    source: Mapping[str, Any],
    *,
    year: str,
    style: Mapping[str, Any] | None,
) -> StyledLine:
    author = resolve_author_string(source, style)
    title = _strip_end_dot(sanitize_text_field(clean_str(source.get("title"))))
    std_code = sanitize_text_field(
        clean_str(source.get("part_label"))
        or clean_str(source.get("number"))
        or clean_str(source.get("report_number"))
        or clean_str(source.get("archive_id")),
        max_len=160,
    )
    publisher = sanitize_text_field(
        clean_str(source.get("publisher")) or clean_str(source.get("institution")), max_len=300
    )
    doi = doi_label(source.get("doi"))
    url = clean_text(source.get("url"))
    accessed = clean_text(source.get("accessed"))

    # Avoid double standard code when title already begins with it
    if std_code and title:
        if title.casefold().startswith(std_code.casefold()):
            full_italic = title
        else:
            full_italic = f"{std_code}: {title}"
    else:
        full_italic = title or std_code

    parts: list[tuple[str, bool]] = []
    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))

    if full_italic:
        if parts:
            parts.append((" ", False))
        parts.append((full_italic, True))
        if not author and year:
            parts.append((f" ({year})", False))

    # CTR 13th omits place of publication; emit publisher only when supplied and distinct.
    if publisher and not (author and publisher.casefold() == author.casefold()):
        sep = " " if ends_terminal(parts) else ". "
        parts.append((f"{sep}{publisher}", False))

    web = not bool(doi) and bool(url)
    _append_locator(parts, doi=doi, url=url, accessed=accessed, web=web)
    return finish_styled_line(parts)


def format_extended_reference_ctr(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
    year_override: str | None = None,
    style: Mapping[str, Any] | None = None,
) -> StyledLine | None:
    """Format an extended CTR 13th ed. Harvard source, or return ``None`` for core types."""
    stype = resolve_mapping_source_type(source)
    if stype not in EXTENDED_SOURCE_TYPES:
        return None
    year = _resolve_year(source, year_override=year_override, missing_year=missing_year)

    if stype == SourceType.SOFTWARE:
        return _format_software_ctr(source, year=year, style=style)
    if stype == SourceType.SOCIAL_MEDIA:
        return _format_social_media_ctr(source, year=year, style=style)
    if stype == SourceType.AUDIOVISUAL:
        return _format_audiovisual_ctr(source, year=year, style=style)
    if stype == SourceType.LEGISLATION:
        return _format_legislation_ctr(source, year=year)
    if stype == SourceType.CASE_LAW:
        return _format_case_law_ctr(source, year=year)
    if stype == SourceType.CONFERENCE_PAPER:
        return _format_conference_paper_ctr(source, year=year, style=style)
    if stype == SourceType.DATASET:
        return _format_dataset_ctr(source, year=year, style=style)
    if stype == SourceType.STANDARD:
        return _format_standard_ctr(source, year=year, style=style)
    return None


# ---------------------------------------------------------------------------
# Run-based in-text citation helpers for CTR 12th ed.
# ---------------------------------------------------------------------------


def ctr_in_text_name_and_year(
    mapping: Mapping[str, Any],
    *,
    base_name: str,
    year: str,
) -> tuple[tuple[TextRun, ...], str]:
    """Return ``(name_runs, effective_year)`` for one CTR in-text citation item.

    - ``legislation``: italicized title; omits redundant/missing consolidated-statute year.
    - ``case_law``: single-quoted roman case name; extracts embedded year from neutral citation if needed.
    - CTR ``film`` / standalone TV: italicized title.
    - All others: roman name with ``et al.`` italicized.
    """
    stype = resolve_mapping_source_type(mapping)

    if stype == SourceType.LEGISLATION:
        label = (
            base_name or clean_str(mapping.get("title")) or clean_str(mapping.get("legal_citation"))
        )
        eff_year = year if _is_explicit_year(year) else ""
        if eff_year and not _has_year_suffix(eff_year) and text_contains_year(label, eff_year):
            eff_year = ""
        elif (
            not eff_year
            and not clean_str(mapping.get("legal_citation"))
            and not extract_embedded_year(label)
        ):
            eff_year = year
        return ((TextRun(label, italic=True),) if label else (), eff_year)

    if stype == SourceType.CASE_LAW:
        label = (
            base_name or clean_str(mapping.get("title")) or clean_str(mapping.get("legal_citation"))
        )
        eff_year = year
        if not _is_explicit_year(eff_year):
            embedded = extract_embedded_year(clean_str(mapping.get("legal_citation")))
            if embedded:
                eff_year = embedded
        clean_lbl = _strip_balanced_single_quotes(label) if label else ""
        quoted = f"'{clean_lbl}'" if clean_lbl else ""
        return ((TextRun(quoted, italic=False),) if quoted else (), eff_year)

    if is_ctr_film_or_tv_title_led(mapping):
        label = base_name or clean_str(mapping.get("title"))
        if is_ctr_tv_source(mapping):
            container = _strip_end_dot(sanitize_text_field(clean_str(mapping.get("container"))))
            title_clean = _strip_end_dot(sanitize_text_field(clean_str(mapping.get("title"))))
            if container and title_clean and container.casefold() != title_clean.casefold():
                quoted = f"'{_strip_balanced_single_quotes(label)}'" if label else ""
                return ((TextRun(quoted, italic=False),) if quoted else (), year)
        return ((TextRun(label, italic=True),) if label else (), year)

    if not base_name:
        return ((), year)
    return (italicize_et_al_runs((TextRun(base_name, italic=False),)), year)
