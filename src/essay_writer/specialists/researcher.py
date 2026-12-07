"""Researcher specialist.

Dig, annotation, and known-path checks enter here. The functions stay defined
once in dig, research, research_packs, and known_paths. Grok Bot and Grok Build
call this entry. There is not a second dig.
"""

from __future__ import annotations

_HOME = {
    "essay_dig": "essay_writer.search",
    "consensus_status": "essay_writer.search",
    "essay_research_summary": "essay_writer.research",
    "essay_research_full": "essay_writer.research",
    "ship_4a": "essay_writer.essay_draft",
    "ship_4b": "essay_writer.essay_draft",
    "bibliography_sources": "essay_writer.essay_draft",
    "reconcile_before_4b": "essay_writer.essay_draft",
    "real_4a_bibliography": "essay_writer.essay_draft",
    "allow_research_path": "essay_writer.known_paths",
    "KNOWN_PATHS_LINE": "essay_writer.known_paths",
}


def annotation_notes(sources: list[dict[str, object]]) -> dict[str, str]:
    """Annotation text already stored on each source. Nothing is written."""
    notes: dict[str, str] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        ident = source.get("id")
        note = source.get("annotation")
        if isinstance(ident, str) and isinstance(note, str):
            notes[ident] = note
    return notes


def deliver_bibliography(essay_id: str) -> dict[str, object] | None:
    """Write the annotated bibliography pack from sources already stored. None when the list is empty."""
    from essay_writer.essay_draft import bibliography_sources, ship_4a

    sources = bibliography_sources(essay_id)
    if not sources:
        return None
    return ship_4a(essay_id, sources, annotation_notes(sources))


def deliver_critical_reviews(essay_id: str) -> dict[str, object] | None:
    """Write the critical review zip from sources already stored. None when the list is empty."""
    from essay_writer.essay_draft import bibliography_sources, ship_4b

    sources = bibliography_sources(essay_id)
    if not sources:
        return None
    return ship_4b(essay_id, sources, None)


def deliver_saved_sources(essay_id: str) -> bool:
    """Write the annotated bibliography and critical review files from sources already stored. False when none are stored.

    ship_4b is called with supplied None, so an existing review markdown stays.
    Sequence copy does not call this.
    """
    from essay_writer.essay_draft import bibliography_sources, ship_4a, ship_4b

    sources = bibliography_sources(essay_id)
    if not sources:
        return False
    notes = annotation_notes(sources)
    ship_4a(essay_id, sources, notes)
    ship_4b(essay_id, sources, None)
    return True


def __getattr__(name: str):
    module_name = _HOME.get(name)
    if module_name is None:
        raise AttributeError(name)
    from importlib import import_module

    return getattr(import_module(module_name), name)
