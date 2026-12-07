"""Essay tool catalogue and handler exports. Health and the MCP server both read this list.

Every exported handler comes from essay_writer.server.HANDLERS; a shell imports these
without keeping a second catalogue.
"""

from __future__ import annotations

from typing import Any

from essay_writer.prompt_loader import json_data, render_tokens

DOORS = tuple(
    {**door, "description": render_tokens(door["description"])}
    for door in json_data("chat/tools.json")
)

# The full notes stay on the writer instructions, once. Pasting them onto each
# tool made tools/list about 230KB, and the host catalog then kept an older
# shorter list that omitted later tools.

_BY_NAME: dict[str, object] | None = None


def _by_name() -> dict[str, object]:
    global _BY_NAME
    if _BY_NAME is None:
        from essay_writer.server import HANDLERS

        found: dict[str, object] = {}
        for handler in HANDLERS.values():
            func_name = handler.__name__
            if func_name in found:
                raise RuntimeError(f"two tools share the function name {func_name}")
            found[func_name] = handler
        _BY_NAME = found
    return _BY_NAME


def __getattr__(name: str) -> Any:
    if name == "__all__":
        return sorted(_by_name())
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    try:
        return _by_name()[name]
    except KeyError:
        raise AttributeError(name) from None
