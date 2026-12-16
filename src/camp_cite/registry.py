"""Style plugin registry for Camp Cite."""

from __future__ import annotations

import re

from camp_cite.model import StyleMetadata
from camp_cite.styles.apa7 import Apa7Plugin
from camp_cite.styles.base import StylePlugin
from camp_cite.styles.harvard_au import HarvardAuPlugin
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin

_ALIAS_SEP = re.compile(r"[\s_\-(),/]+")

_PLUGINS: dict[str, StylePlugin] = {}
_ALIASES: dict[str, str] = {}


def _normalize_key(name: str) -> str:
    return _ALIAS_SEP.sub("_", name.strip().casefold()).strip("_")


def register_style(plugin: StylePlugin, *, replace: bool = False) -> None:
    """Register a ``StylePlugin`` and its aliases atomically in the global registry."""
    meta = plugin.metadata
    style_id = _normalize_key(meta.style_id)
    if not style_id:
        raise ValueError("Style metadata must define a non-empty style_id.")
    if style_id in _PLUGINS and not replace:
        raise ValueError(f"Style {meta.style_id!r} is already registered.")

    alias_keys: list[str] = [style_id]
    for alias in (*meta.aliases, meta.display_name):
        norm = _normalize_key(alias)
        if not norm:
            continue
        existing = _ALIASES.get(norm)
        if existing is not None and existing != style_id and not replace:
            raise ValueError(f"Style alias {alias!r} is already registered to {existing!r}.")
        if norm not in alias_keys:
            alias_keys.append(norm)

    _PLUGINS[style_id] = plugin
    for key in alias_keys:
        _ALIASES[key] = style_id


def unregister_style(name: str) -> None:
    """Remove a registered ``StylePlugin`` and all of its aliases from the global registry."""
    resolved = resolve_style_alias(name)
    if resolved is None or resolved not in _PLUGINS:
        raise KeyError(f"Unknown citation style {name!r}.")
    del _PLUGINS[resolved]
    stale_aliases = [alias for alias, target in _ALIASES.items() if target == resolved]
    for alias in stale_aliases:
        del _ALIASES[alias]


def resolve_style_alias(name: str) -> str | None:
    """Resolve a style id or alias to its canonical ``style_id``, or ``None`` if unknown."""
    if not isinstance(name, str) or not name.strip():
        return None
    return _ALIASES.get(_normalize_key(name))


def get_style(name: str) -> StylePlugin:
    """Return the registered ``StylePlugin`` for ``name`` (style_id or alias)."""
    resolved = resolve_style_alias(name)
    if resolved is None or resolved not in _PLUGINS:
        available = ", ".join(sorted(_PLUGINS))
        raise KeyError(f"Unknown citation style {name!r}. Registered styles: {available}")
    return _PLUGINS[resolved]


def list_styles() -> tuple[StyleMetadata, ...]:
    """Return metadata for every registered style plugin in deterministic order."""
    return tuple(_PLUGINS[key].metadata for key in sorted(_PLUGINS))


# Register built-in styles.
register_style(HarvardCtrPlugin())
register_style(Apa7Plugin())
register_style(HarvardAuPlugin())
