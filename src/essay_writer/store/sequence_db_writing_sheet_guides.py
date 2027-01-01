"""SQLite ``meta`` sidecar persistence for Writing Sheet guide paragraphs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from typing import Any, Final

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import canonical_json
from essay_writer.domain.text_norm import BIDI_AND_CONTROL_TRANS

MAX_WRITING_SHEET_GUIDES: Final[int] = 12
MAX_WRITING_SHEET_GUIDE_SECTION_ID_CHARS: Final[int] = 128
MAX_WRITING_SHEET_GUIDE_CHARS: Final[int] = 4_000


def _clean_guide_section_id(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = " ".join(raw.translate(BIDI_AND_CONTROL_TRANS).split()).strip()
    return cleaned[:MAX_WRITING_SHEET_GUIDE_SECTION_ID_CHARS].strip()


def _clean_guide_paragraph(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    normalized = raw.translate(BIDI_AND_CONTROL_TRANS).replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    previous_blank = False
    for raw_line in normalized.split("\n"):
        cleaned_line = " ".join(raw_line.split())
        if not cleaned_line:
            if lines and not previous_blank:
                lines.append("")
                previous_blank = True
            continue
        lines.append(cleaned_line)
        previous_blank = False
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)[:MAX_WRITING_SHEET_GUIDE_CHARS].rstrip()


def normalize_writing_sheet_guides(guides: Mapping[str, Any]) -> dict[str, str]:
    """Validate, sanitize, and bound section guide paragraphs for ``meta`` storage."""
    if not isinstance(guides, Mapping):
        raise TypeError(f"guides must be a mapping, got {type(guides).__name__}")
    normalized: dict[str, str] = {}
    for raw_sid, raw_text in guides.items():
        if len(normalized) >= MAX_WRITING_SHEET_GUIDES:
            break
        sid = _clean_guide_section_id(raw_sid)
        if not sid:
            continue
        guide = _clean_guide_paragraph(raw_text)
        if not guide:
            continue
        normalized[sid] = guide
    return normalized


def load_writing_sheet_guides_tx(conn: Any) -> dict[str, str]:
    """Read and normalize ``writing_sheet_guides`` from ``meta`` on an open connection."""
    raw = _ops.get_meta_tx(conn, _codecs.WRITING_SHEET_GUIDES_META_KEY)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(parsed, Mapping):
        return {}
    return normalize_writing_sheet_guides(parsed)


def save_writing_sheet_guides_tx(conn: Any, guides: Mapping[str, Any]) -> dict[str, str]:
    """Persist or clear normalized ``writing_sheet_guides`` inside an open transaction."""
    normalized = normalize_writing_sheet_guides(guides)
    if normalized:
        _ops.set_meta_tx(conn, _codecs.WRITING_SHEET_GUIDES_META_KEY, canonical_json(normalized))
    else:
        _ops.delete_meta_tx(conn, _codecs.WRITING_SHEET_GUIDES_META_KEY)
    return normalized


def prune_writing_sheet_guides_for_sections_tx(
    conn: Any,
    valid_section_ids: AbstractSet[str],
) -> bool:
    """Drop saved guide paragraphs whose ``section_id`` is absent from ``valid_section_ids``."""
    current = load_writing_sheet_guides_tx(conn)
    if not current:
        return False
    kept = {sid: text for sid, text in current.items() if sid in valid_section_ids}
    if len(kept) == len(current):
        return False
    save_writing_sheet_guides_tx(conn, kept)
    return True


class SequenceWritingSheetGuidesMixin(_ops.StoreSessionBase):
    """Read/write sidecar storage for plan-aligned Writing Sheet guide paragraphs."""

    def load_writing_sheet_guides(self) -> dict[str, str]:
        """Return persisted Writing Sheet guide paragraphs keyed by ``section_id``."""
        with self._read_conn() as conn:
            if conn is None:
                return {}
            return load_writing_sheet_guides_tx(conn)

    def save_writing_sheet_guides(
        self,
        guides: Mapping[str, str],
        *,
        actor: str = "assistant",
    ) -> dict[str, str]:
        """Persist bounded Writing Sheet guide paragraphs in ``meta`` (empty clears)."""
        normalized = normalize_writing_sheet_guides(guides)
        now = _codecs.utc_now_iso()
        with self._write_tx() as conn:
            save_writing_sheet_guides_tx(conn, normalized)
            self._insert_provenance(
                conn,
                event_type="writing_sheet_guides_saved",
                actor=actor,
                summary=f"Saved {len(normalized)} writing-sheet guide paragraph(s)",
                details={"section_count": len(normalized)},
                created_at=now,
            )
        return normalized
