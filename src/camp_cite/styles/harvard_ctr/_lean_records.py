"""SourceCard-to-Lean wire record encoder for CTR 13th."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.coerce import (
    contributors_from_raw,
    normalize_container_title,
    normalize_source_type,
)
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.names import strip_trailing_editor_paren
from camp_cite.pages import page_value_kind
from camp_cite.styles.harvard_ctr._common import (
    article_label,
    edition_label,
    format_day_month_from_date_obj,
    format_version_ctr,
    issue_label,
    split_chapter_container,
    volume_label,
)
from camp_cite.styles.harvard_ctr._lean_fields import (
    encode_contributor_for_lean,
    encode_date_status_for_lean,
    encode_page_string_for_lean,
    encode_partial_date_for_lean,
    is_bce_date,
    join_initials_first_names,
    normalize_url_for_lean,
    resolve_record_creators_and_editors,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, resolve_ctr_section
from camp_cite.styles.harvard_ctr._lean_sections_specialist import resolve_specialist_ctr_section
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_record_for_lean"]

_VENUE_PLACE_PREFIXES: Final[tuple[str, ...]] = (
    "G1.11",
    "G1.15",
    "G1.16",
    "G5.",
    "G19.",
    "G20.",
    "G25.5",
    "G27",
    "G28.",
    "G31",
)
_AI_GENERATED_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^ai-generated\s++", re.IGNORECASE)
_G33_PROMPT_WRAPPER_RE: Final[re.Pattern[str]] = re.compile(
    r"^AI-generated\s++text(?:\s++by\s++[^'\u2018]{1,80})?\s++with\s++prompt\s++['\u2018](.+)['\u2019]\s*+$",
    re.IGNORECASE,
)
_LEADING_ASCII_PAREN_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^\(([0-9]{4})\)\s++(\S.*)$")


def _strip_outer_single_quotes(text: str) -> str:
    stripped = text.strip()
    if len(stripped) >= 2 and (
        (stripped[0] == "'" and stripped[-1] == "'")
        or (stripped[0] == "\u2018" and stripped[-1] == "\u2019")
    ):
        return stripped[1:-1].strip()
    return stripped


def _resolve_container_and_media(
    card: SourceCard,
    stype: SourceType,
    section: str,
) -> tuple[str, str, str]:
    container = normalize_container_title(clean_field_text(card.container_title))
    if (
        section in {"G22.1a", "G22.2a"}
        and container.casefold() == clean_field_text(card.title).casefold()
    ):
        container = ""
    if not container and stype == SourceType.CONFERENCE_PAPER:
        container = clean_field_text(card.conference_name)
    elif not container and stype == SourceType.PREPRINT:
        container = clean_field_text(card.archive)
    medium = clean_field_text(card.medium)
    format_tag = clean_field_text(card.descriptors[0]) if card.descriptors else ""
    if not format_tag and stype in {
        SourceType.PREPRINT,
        SourceType.SOCIAL_MEDIA,
        SourceType.SOFTWARE,
    }:
        format_tag = clean_field_text(card.genre)
    if section == "G23.2" and format_tag.casefold() == "computer software":
        format_tag = "Computer program"
    if not medium and stype == SourceType.SOCIAL_MEDIA:
        medium = container or format_tag
        if medium == container:
            container = ""
    return container, format_tag, medium


def _resolve_role_texts(card: SourceCard) -> tuple[str, str, str]:
    translators = list(card.translators) + [
        c for c in card.other_contributors if c.role.strip().casefold() == "translator"
    ]
    translator_text = join_initials_first_names(translators) or clean_field_text(
        card.extra.get("legacy_translator", "")
    )
    narrator_text = join_initials_first_names(
        [c for c in card.other_contributors if c.role.strip().casefold() == "narrator"]
    )
    illustrator_text = join_initials_first_names(
        [c for c in card.other_contributors if c.role.strip().casefold() == "illustrator"]
    )
    return translator_text, narrator_text, illustrator_text


def _populate_record_locator_and_event(record: dict[str, Any], card: SourceCard) -> None:
    if card.conference_date is not None:
        ev = clean_field_text(
            format_day_month_from_date_obj(
                {
                    "year": card.conference_date.year,
                    "month": card.conference_date.month,
                    "day": card.conference_date.day,
                    "end_month": card.conference_date.end_month,
                    "end_day": card.conference_date.end_day,
                    "raw": card.conference_date.raw,
                },
                str(card.conference_date.year or ""),
            )
        )
        if ev:
            record["eventDate"] = ev
    if card.article_number.strip():
        art_num = clean_field_text(article_label(card.article_number) or card.article_number)
        if art_num:
            record["locator"] = {"kind": "articleNumber", "number": art_num}
    elif card.pages.strip():
        if page_value_kind(card.pages.strip()) == "article":
            art_num = clean_field_text(article_label(card.pages) or card.pages)
            if art_num:
                record["locator"] = {"kind": "articleNumber", "number": art_num}
        else:
            rec_loc = encode_page_string_for_lean(card.pages)
            if rec_loc is not None:
                record["locator"] = rec_loc
    if card.in_text_only:
        record["inTextOnly"] = True


def _effective_encoded_year(encoded_date: Mapping[str, Any]) -> int | None:
    date_obj = encoded_date.get("date")
    if isinstance(date_obj, Mapping):
        year = date_obj.get("year")
        if isinstance(year, int) and not isinstance(year, bool):
            return year
    return None


def _resolve_record_identifier(
    card: SourceCard,
    stype: SourceType,
    *,
    section: str = "",
    effective_year: int | None = None,
) -> str:
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        raw_identifier = card.legal_citation or card.report_number or card.archive_id
    elif stype == SourceType.STANDARD:
        raw_identifier = card.report_number or card.part_label or card.archive_id
    else:
        raw_identifier = card.report_number or card.archive_id or card.legal_citation
    identifier = clean_field_text(raw_identifier)
    if (
        stype == SourceType.STANDARD
        and identifier
        and clean_field_text(card.title).casefold().startswith(identifier.casefold())
    ):
        return ""
    if section == "G10.13b" and effective_year is not None:
        match = _LEADING_ASCII_PAREN_YEAR_RE.fullmatch(identifier)
        if match is not None and int(match.group(1)) == effective_year:
            return match.group(2)
    return identifier


def _resolve_record_edition(card: SourceCard, section: str) -> str:
    if section in {"G23.2", "G23.3"} and card.version.strip():
        return clean_field_text(format_version_ctr(card.version))
    if card.edition.strip():
        return clean_field_text(edition_label(card.edition) or card.edition)
    return ""


def _resolve_record_description_and_venue(
    card: SourceCard,
    section: str,
    stype: SourceType,
) -> tuple[str, str]:
    description = clean_field_text(card.description) or (
        clean_field_text(card.genre) if stype == SourceType.THESIS else ""
    )
    if not description and section in {"G5.1", "G5.2", "G5.3", "G5.4"}:
        description = clean_field_text(str(card.extra.get("reviewed_title", "") or ""))
    venue = clean_field_text(card.conference_location)
    if not venue and section == "G15":
        venue = clean_field_text(card.court)
    if not venue and section.startswith(_VENUE_PLACE_PREFIXES):
        venue = clean_field_text(card.publisher_place)
    return description, venue


def _populate_record_metadata(
    record: dict[str, Any],
    card: SourceCard,
    section: str,
    stype: SourceType,
) -> None:
    container, format_tag, medium = _resolve_container_and_media(card, stype, section)
    if section.startswith("G33.3") and medium:
        medium = _AI_GENERATED_PREFIX_RE.sub("", medium).strip()
    translator_text, narrator_text, illustrator_text = _resolve_role_texts(card)
    edition = _resolve_record_edition(card, section)
    publisher = clean_field_text(
        (card.institution or card.publisher)
        if stype == SourceType.THESIS
        else (card.publisher or card.institution)
    )
    identifier = _resolve_record_identifier(
        card,
        stype,
        section=section,
        effective_year=_effective_encoded_year(record["date"]),
    )
    jurisdiction = clean_field_text(card.jurisdiction)
    if section == "G10.5" and jurisdiction.upper() == "UK":
        jurisdiction = ""
    description, venue = _resolve_record_description_and_venue(card, section, stype)
    series = clean_field_text(card.collection_title)
    if not series and section.startswith(("G22.1", "G22.2")):
        series = clean_field_text(card.part_label)

    optional_str_fields = (
        ("translatedTitle", clean_field_text(card.translated_title)),
        ("containerTitle", container),
        ("edition", edition),
        ("volume", clean_field_text(volume_label(card.volume) or "")),
        ("issue", clean_field_text(issue_label(card.issue) or "")),
        ("series", series),
        ("identifier", identifier),
        ("publisher", publisher),
        ("translator", translator_text),
        ("originalLanguage", clean_field_text(card.original_language)),
        ("narrator", narrator_text),
        ("illustrator", illustrator_text),
        ("reprintNote", clean_field_text(card.reprint_note)),
        ("formatTag", format_tag),
        ("medium", medium),
        ("recipient", clean_field_text(card.recipient)),
        ("jurisdiction", jurisdiction),
        ("description", description),
        ("venue", venue),
        ("collectionName", clean_field_text(card.archive)),
    )
    for key, val in optional_str_fields:
        if val:
            record[key] = val
    _populate_record_locator_and_event(record, card)


def _populate_record_urls_and_dates(
    record: dict[str, Any],
    card: SourceCard,
    section: str,
    diagnostics: list[CheckIssue],
    *,
    force_accessed_with_doi: bool = False,
) -> None:
    label = clean_field_text(card.source_id)
    if card.doi.strip():
        norm_doi = normalize_url_for_lean(card.doi, is_doi=True)
        if norm_doi is not None:
            record["doi"] = norm_doi
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_DOI",
                    severity="warning",
                    message=f"Source '{label}' has an invalid DOI that was omitted from the wire payload.",
                    source_id=label,
                )
            )
    if card.url.strip():
        norm_url = normalize_url_for_lean(card.url, is_doi=False)
        if norm_url is not None:
            record["url"] = norm_url
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_URL",
                    severity="warning",
                    message=f"Source '{label}' has an invalid URL that was omitted from the wire payload.",
                    source_id=label,
                )
            )
    if force_accessed_with_doi or "doi" not in record or section == "G2.2":
        acc = encode_partial_date_for_lean(card.accessed_date)
        if acc is not None:
            record["accessedDate"] = acc


def _validate_legal_record_fields(card: SourceCard, stype: SourceType) -> None:
    if (
        stype == SourceType.LEGISLATION
        and not card.title.strip()
        and not card.legal_citation.strip()
    ):
        raise ValueError("Legislation requires a title or legal citation.")
    if stype == SourceType.CASE_LAW and not card.title.strip() and not card.legal_citation.strip():
        raise ValueError("Case law requires a case name or legal citation.")


def _resolve_record_title_and_subtitle(card: SourceCard, section: str) -> tuple[str, str]:
    title_text = card.title
    subtitle_text = card.subtitle
    if section == "G26.2":
        title_text = _strip_outer_single_quotes(title_text)
    elif section == "G33.3a":
        prompt_match = _G33_PROMPT_WRAPPER_RE.match(clean_field_text(title_text))
        if prompt_match is not None:
            title_text = prompt_match.group(1)
    if (
        section == "G21.2"
        and card.container_title.strip()
        and card.title.strip()
        and card.container_title.strip().casefold() not in card.title.strip().casefold()
    ):
        title_text = card.container_title
        subtitle_text = f"{card.title}: {card.subtitle}" if card.subtitle.strip() else card.title
    return title_text, subtitle_text


def _append_bce_warning_if_needed(
    card: SourceCard,
    encoded_date: dict[str, Any],
    diagnostics: list[CheckIssue],
) -> None:
    if encoded_date.get("status") != "no_date" or not is_bce_date(card.published_date):
        return
    raw_desc = (
        clean_field_text(card.published_date.raw)
        if (card.published_date is not None and card.published_date.raw.strip())
        else str(card.published_date.year if card.published_date is not None else "")
    )
    label = clean_field_text(card.source_id)
    diagnostics.append(
        CheckIssue(
            code="UNSUPPORTED_BCE_DATE",
            severity="warning",
            message=(
                f"Source '{label}' publication date '{raw_desc}' "
                "uses a BCE/BC era date that camp-cite-cli represents as 'no date'."
            ),
            source_id=label,
        )
    )


def encode_record_for_lean(
    card: SourceCard,
    diagnostics: list[CheckIssue],
    *,
    force_accessed_with_doi: bool = False,
) -> dict[str, Any]:
    """Encode one ``SourceCard`` into a Lean wire ``CTRRecord`` dictionary."""
    section = resolve_ctr_section(card)
    stype = normalize_source_type(card.source_type)
    _validate_legal_record_fields(card, stype)

    label = clean_field_text(card.source_id)
    if (
        stype == SourceType.OTHER
        and not clean_field_text(card.ctr_section)
        and not clean_field_text(str(card.extra.get("ctr_section", "") or ""))
        and resolve_specialist_ctr_section(card, stype) is None
    ):
        diagnostics.append(
            CheckIssue(
                code="GENERIC_FALLBACK_USED",
                severity="warning",
                message=(
                    "Formatted using a closest-match CTR 13th fallback because source_type "
                    "is 'other' with no explicit ctr_section; verify against Cite Them Right (13th ed.)."
                ),
                source_id=label,
            )
        )
    if card.has_et_al and len(card.authors) < 4:
        diagnostics.append(
            CheckIssue(
                code="PARTIAL_AUTHOR_LIST_ET_AL",
                severity="error",
                message=(
                    f"Source '{label}' is marked has_et_al=True with only "
                    f"{len(card.authors)} known author(s); supply all authors (4+) "
                    "before citing in Cite Them Right (13th ed.)."
                ),
                source_id=label,
                suggestion="Provide the full list of authors rather than an elided 'et al.' list.",
            )
        )

    creators, editors = resolve_record_creators_and_editors(card, section)
    container_override = ""
    if section == "G1.6" and not editors and card.container_title.strip():
        ch_prefix, ch_title = split_chapter_container(card.container_title)
        if ch_prefix and ch_title:
            container_override = clean_field_text(ch_title)
            raw_ed = re.sub(r"^in\s++", "", ch_prefix.strip(), flags=re.IGNORECASE).strip()
            raw_ed = strip_trailing_editor_paren(raw_ed).strip()
            if raw_ed:
                parsed_eds, _ = contributors_from_raw(None, raw_ed, is_org=False, role="editor")
                editors = [
                    enc
                    for ed in parsed_eds
                    if (enc := encode_contributor_for_lean(ed, role_override="editor")) is not None
                ]
    title_text, subtitle_text = _resolve_record_title_and_subtitle(card, section)
    encoded_date = encode_date_status_for_lean(card)
    _append_bce_warning_if_needed(card, encoded_date, diagnostics)
    preserve_legal = stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
    record: dict[str, Any] = {
        "id": clean_field_text(card.source_id),
        "section": section,
        "date": encoded_date,
        "title": tokenize_title_for_lean(
            title_text,
            subtitle_text,
            card.title_casing,
            preserve_legal_casing=preserve_legal,
        ),
    }
    if creators:
        record["creators"] = creators
    if editors:
        record["editors"] = editors
    _populate_record_metadata(record, card, section, stype)
    if container_override:
        record["containerTitle"] = container_override
    _populate_record_urls_and_dates(
        record,
        card,
        section,
        diagnostics,
        force_accessed_with_doi=force_accessed_with_doi,
    )
    return record
