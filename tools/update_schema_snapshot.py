"""Regenerate or check ``tests/snapshots/mcp_schemas.json`` from the live MCP tool specs.

The snapshot freezes the public MCP tool contract so schema, required-parameter,
enum, visibility, output-field, or UI resource changes cannot drift silently:

    .venv/bin/python tools/update_schema_snapshot.py --write  # rewrite (also default)
    .venv/bin/python tools/update_schema_snapshot.py --check  # CI: fail on drift

The payload is deterministic: ``indent=2``, ``sort_keys=True`` and one trailing
newline. It covers:

* ``writer_tools`` from ``WRITER_TOOL_SPECS`` (model-visible writer tools);
* ``writer_app_tools`` from ``WRITER_APP_TOOL_SPECS`` (app-only companion tools + visibility);
* ``reviewer_tools`` from ``REVIEWER_TOOL_SPECS`` (isolated reviewer tools);
* ``ui_resource`` from ``essay_ui`` (``UI_SOURCES_URI`` and ``UI_SOURCES_MIME``).
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO / "tests" / "snapshots" / "mcp_schemas.json"
MAX_DIFF_LINES = 60

if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))


def _summarize_property(prop_schema: Mapping[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if "type" in prop_schema:
        raw_type = prop_schema["type"]
        summary["type"] = sorted(raw_type) if isinstance(raw_type, list) else raw_type
    if "enum" in prop_schema and isinstance(prop_schema["enum"], list):
        summary["enum"] = sorted(prop_schema["enum"])
    return summary


def _summarize_tool(spec: Any, *, include_visibility: bool = False) -> dict[str, Any]:
    input_schema = spec.input_schema if isinstance(spec.input_schema, Mapping) else {}
    raw_props = input_schema.get("properties")
    properties = (
        {
            str(key): _summarize_property(value)
            for key, value in sorted(raw_props.items())
            if isinstance(value, Mapping)
        }
        if isinstance(raw_props, Mapping)
        else {}
    )
    raw_required = input_schema.get("required")
    required = sorted(str(item) for item in raw_required) if isinstance(raw_required, list) else []

    output_schema = spec.output_schema if isinstance(spec.output_schema, Mapping) else {}
    raw_output_props = output_schema.get("properties")
    output_properties = (
        sorted(str(key) for key in raw_output_props)
        if isinstance(raw_output_props, Mapping)
        else []
    )

    entry: dict[str, Any] = {
        "name": str(spec.name),
        "required": required,
        "properties": properties,
        "output_properties": output_properties,
    }
    if include_visibility:
        meta = spec.meta if isinstance(spec.meta, Mapping) else {}
        ui_meta = meta.get("ui") if isinstance(meta.get("ui"), Mapping) else {}
        raw_visibility = ui_meta.get("visibility") if isinstance(ui_meta, Mapping) else None
        entry["visibility"] = (
            sorted(str(item) for item in raw_visibility) if isinstance(raw_visibility, list) else []
        )
    return entry


def build_snapshot() -> dict[str, Any]:
    """Collect the current MCP tool schema contract from the live server definitions."""
    from essay_ui import UI_SOURCES_MIME, UI_SOURCES_URI
    from essay_writer.mcp.server_vnext import (
        REVIEWER_TOOL_SPECS,
        WRITER_APP_TOOL_SPECS,
        WRITER_TOOL_SPECS,
    )

    return {
        "writer_tools": [
            _summarize_tool(spec) for spec in sorted(WRITER_TOOL_SPECS, key=lambda s: s.name)
        ],
        "writer_app_tools": [
            _summarize_tool(spec, include_visibility=True)
            for spec in sorted(WRITER_APP_TOOL_SPECS, key=lambda s: s.name)
        ],
        "reviewer_tools": [
            _summarize_tool(spec) for spec in sorted(REVIEWER_TOOL_SPECS, key=lambda s: s.name)
        ],
        "ui_resource": {
            "uri": UI_SOURCES_URI,
            "mimeType": UI_SOURCES_MIME,
        },
    }


def render() -> str:
    """Deterministic JSON text for the schema snapshot file."""
    return json.dumps(build_snapshot(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="compare without writing; exit 1 when the snapshot is stale",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="rewrite the snapshot file (default when neither flag is passed)",
    )
    args = parser.parse_args(argv)
    text = render()
    current = SNAPSHOT.read_text(encoding="utf-8") if SNAPSHOT.is_file() else ""
    rel = SNAPSHOT.relative_to(REPO)
    if args.check:
        if current == text:
            print(f"schema snapshot is current: {rel}")
            return 0
        diff_lines = list(
            difflib.unified_diff(
                current.splitlines(),
                text.splitlines(),
                fromfile=f"{rel} (committed)",
                tofile=f"{rel} (live)",
                lineterm="",
                n=2,
            )
        )
        print(f"schema snapshot is stale: {rel}")
        for line in diff_lines[:MAX_DIFF_LINES]:
            print(line)
        if len(diff_lines) > MAX_DIFF_LINES:
            print(f"... ({len(diff_lines) - MAX_DIFF_LINES} more diff lines truncated)")
        print("Run: python tools/update_schema_snapshot.py --write")
        return 1
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {rel} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
