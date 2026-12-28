"""SourceCard-to-Lean wire record encoder for CTR 13th."""

from __future__ import annotations

from typing import Any

from camp_cite.coerce import normalize_source_type
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.styles.harvard_ctr._common import (
    article_label,
    edition_label,
    format_day_month_from_date_obj,
    format_version_ctr,
    issue_label,
    volume_label,
)
from camp_cite.styles.harvard_ctr._lean_fields import (
    encode_date_status_for_lean,
    encode_page_string_for_lean,
    encode_partial_date_for_lean,
    is_bce_date,
    join_initials_first_names,
    normalize_url_for_lean,
    resolve_record_creators_and_editors,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, resolve_ctr_section
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_record_for_lean"]


def _resolve_container_and_media(
    card: SourceCard,
    stype: SourceType,
) -> tuple[str, str, str]:
    container = clean_field_text(card.container_title)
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
        rec_loc = encode_page_string_for_lean(card.pages)
        if rec_loc is not None:
            record["locator"] = rec_loc
    if card.in_text_only:
        record["inTextOnly"] = True


def _populate_record_metadata(
    record: dict[str, Any],
    card: SourceCard,
    section: str,
    stype: SourceType,
) -> None:
    container, format_tag, medium = _resolve_container_and_media(card, stype)
    translator_text, narrator_text, illustrator_text = _resolve_role_texts(card)
    edition = ""
    if section in {"G23.2", "G23.3"} and card.version.strip():
        edition = clean_field_text(format_version_ctr(card.version))
    elif card.edition.strip():
        edition = clean_field_text(edition_label(card.edition) or card.edition)

    publisher = clean_field_text(
        (card.institution or card.publisher)
        if stype == SourceType.THESIS
        else (card.publisher or card.institution)
    )
    identifier = clean_field_text(
        card.legal_citation
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
        else (card.report_number or card.archive_id)
    )
    jurisdiction = clean_field_text(card.jurisdiction)
    if section == "G10.5" and jurisdiction.upper() == "UK":
        jurisdiction = ""
    description = clean_field_text(card.description) or (
        clean_field_text(card.genre) if stype == SourceType.THESIS else ""
    )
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
        ("venue", clean_field_text(card.conference_location)),
        ("collectionName", clean_field_text(card.archive)),
    )
    for key, val in optional_str_fields:
        if val:
            record[key] = val
    _populate_record_locator_and_event(record, card)


def _populate_record_urls_and_dates(
    record: dict[str, Any],
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> None:
    if card.doi.strip():
        norm_doi = normalize_url_for_lean(card.doi, is_doi=True)
        if norm_doi is not None:
            record["doi"] = norm_doi
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_DOI",
                    severity="warning",
                    message=f"Source '{card.source_id}' has an invalid DOI that was omitted from the wire payload.",
                    source_id=card.source_id,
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
                    message=f"Source '{card.source_id}' has an invalid URL that was omitted from the wire payload.",
                    source_id=card.source_id,
                )
            )
    acc = encode_partial_date_for_lean(card.accessed_date)
    if acc is not None:
        record["accessedDate"] = acc


def encode_record_for_lean(
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> dict[str, Any]:
    """Encode one ``SourceCard`` into a Lean wire ``CTRRecord`` dictionary."""
    section = resolve_ctr_section(card)
    stype = normalize_source_type(card.source_type)

    if card.has_et_al and len(card.authors) < 4:
        diagnostics.append(
            CheckIssue(
                code="PARTIAL_AUTHOR_LIST_ET_AL",
                severity="error",
                message=(
                    f"Source '{card.source_id}' is marked has_et_al=True with only "
                    f"{len(card.authors)} known author(s); supply all authors (4+) "
                    "before citing in Cite Them Right (13th ed.)."
                ),
                source_id=card.source_id,
                suggestion="Provide the full list of authors rather than an elided 'et al.' list.",
            )
        )

    creators, editors = resolve_record_creators_and_editors(card, section)
    title_text = card.title
    subtitle_text = card.subtitle
    if (
        section == "G21.2"
        and card.container_title.strip()
        and card.title.strip()
        and card.container_title.strip().casefold() not in card.title.strip().casefold()
    ):
        title_text = card.container_title
        subtitle_text = f"{card.title}: {card.subtitle}" if card.subtitle.strip() else card.title
    encoded_date = encode_date_status_for_lean(card)
    if encoded_date.get("status") == "no_date" and is_bce_date(card.published_date):
        raw_desc = (
            clean_field_text(card.published_date.raw)
            if (card.published_date is not None and card.published_date.raw.strip())
            else str(card.published_date.year if card.published_date is not None else "")
        )
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_BCE_DATE",
                severity="warning",
                message=(
                    f"Source '{card.source_id}' publication date '{raw_desc}' "
                    "uses a BCE/BC era date that camp-cite-cli v0.1.x represents as 'no date'."
                ),
                source_id=card.source_id,
            )
        )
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
    _populate_record_urls_and_dates(record, card, diagnostics)
    return record
