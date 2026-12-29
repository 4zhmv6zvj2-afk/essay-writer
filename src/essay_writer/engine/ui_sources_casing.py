"""Title-casing advisory projection and single-source override persistence for Companion UI."""

from __future__ import annotations

from camp_cite import title_casing_advisories
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    format_reference_for_style,
)
from essay_writer.domain.ir import (
    SOURCE_ID_RE,
    VALID_TITLE_CASINGS,
    EvidenceCatalog,
)
from essay_writer.engine.ui_access import (
    UiActionError,
    has_forbidden_single_line_chars,
    validate_writable_essay,
)
from essay_writer.store.sequence_codecs import ArchivedSequenceError


def format_sources_with_advisories(
    evidence: EvidenceCatalog | None,
    referencing_style: str,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Render each source reference in ``referencing_style`` and compute title-casing advisories."""
    if evidence is None:
        return {}, {}
    formatted: dict[str, str] = {}
    advisories: dict[str, tuple[str, ...]] = {}
    for rec in evidence.records:
        try:
            text, _runs = format_reference_for_style(
                rec.to_dict(),
                referencing_style=referencing_style,
            )
            cleaned = text.strip()
            formatted[rec.source_id] = cleaned
            if cleaned:
                card = evidence_record_to_source_card(rec)
                advisories[rec.source_id] = title_casing_advisories(card, cleaned)
            else:
                advisories[rec.source_id] = ()
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = ""
            advisories[rec.source_id] = ()
    return formatted, advisories


def set_source_title_casing(
    *,
    essay_id: object,
    source_id: object,
    title_casing: object,
) -> str:
    """Persist one source's ``title_casing`` override and return the validated essay ID."""
    writable = validate_writable_essay(essay_id)
    if (
        not isinstance(source_id, str)
        or has_forbidden_single_line_chars(source_id)
        or not SOURCE_ID_RE.fullmatch(source_id.strip())
    ):
        raise UiActionError(
            "invalid-input",
            "Use a valid source ID such as S1.",
            "Refresh the Sources tab and select a valid source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )
    clean_sid = source_id.strip()

    if not isinstance(title_casing, str) or has_forbidden_single_line_chars(title_casing):
        raise UiActionError(
            "invalid-input",
            "Choose 'raw', 'sentence', or 'title' for title casing.",
            "Select a supported title casing mode and try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )
    clean_casing = title_casing.strip()
    if clean_casing not in VALID_TITLE_CASINGS:
        raise UiActionError(
            "invalid-input",
            "Choose 'raw', 'sentence', or 'title' for title casing.",
            "Select a supported title casing mode and try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )

    try:
        writable.store.set_evidence_title_casing(clean_sid, clean_casing, actor="student")
    except KeyError as exc:
        raise UiActionError(
            "invalid-input",
            f"Source {clean_sid} was not found for {writable.essay_id}.",
            "Refresh the Sources tab and select an existing source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ArchivedSequenceError as exc:
        raise UiActionError(
            exc.code,
            str(exc),
            "Start a new version if you want to make changes.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ValueError as exc:
        raise UiActionError(
            "invalid-input",
            str(exc),
            "Check the selected source and title casing mode, then try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc

    return writable.essay_id
