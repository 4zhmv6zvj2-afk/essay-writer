"""Guide-paragraph normalization and claim+evidence fallback synthesis for Writing Sheet."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from essay_ui import WritingSheetSourceRef
from essay_ui.writing_sheet_model import MAX_GOAL_CHARS, MAX_GUIDE_PARAGRAPH_CHARS
from essay_writer.domain.ir import ClaimNode
from essay_writer.engine.ui_sources_scrub import scrub_ui_text

_MAX_FALLBACK_SOURCE_CLAUSES: Final[int] = 2
_MAX_FALLBACK_SNIPPET_CHARS: Final[int] = 220
_TERMINAL_PUNCT: Final[str] = ".!?。！？"


def build_section_goal(claims: Sequence[ClaimNode], *, use_localized: bool = False) -> str:
    """Build the full plan-aligned goal sentence string for a section's claims."""
    parts: list[str] = []
    for claim in claims:
        raw = (
            claim.claim_text_localized
            if use_localized and claim.claim_text_localized.strip()
            else claim.claim_text
        )
        cleaned = " ".join(scrub_ui_text(raw, allow_multiline_ws=True).split()).strip()
        if cleaned:
            parts.append(cleaned if cleaned[-1] in _TERMINAL_PUNCT else f"{cleaned}.")
    joined = " ".join(dict.fromkeys(parts))
    return f"{joined[: MAX_GOAL_CHARS - 1].rstrip()}…" if len(joined) > MAX_GOAL_CHARS else joined


def _scrub_multiline_guide(text: str) -> str:
    scrubbed = (
        scrub_ui_text(text, allow_multiline_ws=True).replace("\r\n", "\n").replace("\r", "\n")
    )
    lines: list[str] = []
    previous_blank = False
    for raw_line in scrubbed.split("\n"):
        cleaned = " ".join(raw_line.split())
        if not cleaned:
            if lines and not previous_blank:
                lines.append("")
                previous_blank = True
            continue
        lines.append(cleaned)
        previous_blank = False
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)[:MAX_GUIDE_PARAGRAPH_CHARS].rstrip()


def _format_source_citation_label(src: WritingSheetSourceRef) -> str:
    cite = " ".join(scrub_ui_text(src.short_citation).split()).strip() or src.source_id
    page = " ".join(scrub_ui_text(src.page).split()).strip() if src.page else ""
    if not page:
        return cite
    if cite.endswith(")"):
        return f"{cite[:-1]}, p. {page})"
    return f"{cite}, p. {page}"


def _trim_snippet(text: str, max_chars: int = _MAX_FALLBACK_SNIPPET_CHARS) -> str:
    cleaned = text.strip().rstrip(".。;；")
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{cut or cleaned[: max_chars - 1].rstrip()}…"


def build_fallback_guide_paragraph(
    *,
    goal: str,
    sources: Sequence[WritingSheetSourceRef],
) -> str:
    """Synthesize a plan+evidence guide paragraph for essays without saved section guides."""
    goal_clean = " ".join(scrub_ui_text(goal, allow_multiline_ws=True).split()).strip()
    if goal_clean and goal_clean[-1] not in _TERMINAL_PUNCT:
        goal_clean = f"{goal_clean}."
    goal_folded = goal_clean.casefold()

    clauses: list[str] = []
    seen_snippets: list[str] = []
    for src in sources:
        raw_finding = src.summary.strip() or src.excerpt.strip()
        if not raw_finding:
            continue
        cleaned = " ".join(scrub_ui_text(raw_finding, allow_multiline_ws=True).split()).strip()
        if not cleaned:
            continue
        snippet = _trim_snippet(cleaned)
        snippet_folded = snippet.casefold()
        if not snippet_folded:
            continue
        if snippet_folded in goal_folded or any(
            snippet_folded in prev or prev in snippet_folded for prev in seen_snippets
        ):
            continue
        seen_snippets.append(snippet_folded)
        cite = _format_source_citation_label(src)
        clause = snippet if cite.casefold() in snippet_folded else f"{snippet} ({cite})"
        clauses.append(clause)
        if len(clauses) >= _MAX_FALLBACK_SOURCE_CLAUSES:
            break

    if goal_clean and clauses:
        combined = f"{goal_clean} Key evidence to draw on includes: {'; '.join(clauses)}."
    elif goal_clean:
        combined = goal_clean
    elif clauses:
        combined = f"Key evidence to draw on includes: {'; '.join(clauses)}."
    else:
        return ""

    if len(combined) > MAX_GUIDE_PARAGRAPH_CHARS:
        return f"{combined[: MAX_GUIDE_PARAGRAPH_CHARS - 1].rstrip()}…"
    return combined


def resolve_section_guide_paragraph(
    *,
    section_id: str,
    saved_guides: Mapping[str, str],
    goal: str,
    sources: Sequence[WritingSheetSourceRef],
) -> tuple[str, bool]:
    """Return ``(guide_paragraph, guide_is_fallback)`` for one Writing Sheet section."""
    raw_saved = saved_guides.get(section_id)
    if isinstance(raw_saved, str) and raw_saved.strip():
        cleaned = _scrub_multiline_guide(raw_saved)
        if cleaned:
            return cleaned, False
    fallback = build_fallback_guide_paragraph(goal=goal, sources=sources)
    if fallback:
        return fallback, True
    return "", False


def build_section_goal_and_guide(
    *,
    section_id: str,
    claims: Sequence[ClaimNode],
    saved_guides: Mapping[str, str],
    sources: Sequence[WritingSheetSourceRef],
    use_localized: bool = False,
) -> tuple[str, str, bool]:
    """Build ``(goal, guide_paragraph, guide_is_fallback)`` for a Writing Sheet section."""
    goal = build_section_goal(claims, use_localized=use_localized)
    guide_paragraph, guide_is_fallback = resolve_section_guide_paragraph(
        section_id=section_id,
        saved_guides=saved_guides,
        goal=goal,
        sources=sources,
    )
    return goal, guide_paragraph, guide_is_fallback
