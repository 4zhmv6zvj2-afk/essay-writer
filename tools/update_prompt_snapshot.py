"""Regenerate or check ``tests/snapshots/prompts.json`` from the live 8-tool vNext sources.

The snapshot freezes the composed runtime prompt text so an extraction change
cannot drift it silently:

    .venv/bin/python tools/update_prompt_snapshot.py --write  # rewrite (also default)
    .venv/bin/python tools/update_prompt_snapshot.py --check  # CI: fail on drift

The payload is deterministic: ``indent=2``, ``sort_keys=True`` and one trailing
newline. It covers exactly the values asserted by ``tests/test_prompt_snapshots.py``:

* ``instructions`` from ``essay_writer.mcp.server_vnext.vnext_instructions()``;
* ``reviewer_instructions`` from ``essay_writer.mcp.server_vnext.vnext_reviewer_instructions()``;
* ``antigravity_skill`` from ``essay_writer.install.antigravity_plugin.render_plugin_skill()``;
* ``tools`` from ``WRITER_TOOL_SPECS`` + ``REVIEWER_TOOL_SPECS`` (``name`` -> ``description``);
* ``setup`` from ``essay_writer.install.setup.SETUP_PROMPT``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO / "tests" / "snapshots" / "prompts.json"

if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))


def build_snapshot() -> dict:
    """Collect the current composed prompt text from the live 8-tool vNext modules."""
    from essay_writer.install.antigravity_plugin import render_plugin_skill
    from essay_writer.install.setup import SETUP_PROMPT
    from essay_writer.mcp.server_vnext import (
        REVIEWER_TOOL_SPECS,
        WRITER_TOOL_SPECS,
        vnext_instructions,
        vnext_reviewer_instructions,
    )

    tools = {
        spec.name: spec.description or "" for spec in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)
    }
    return {
        "instructions": vnext_instructions(),
        "reviewer_instructions": vnext_reviewer_instructions(),
        "antigravity_skill": render_plugin_skill(),
        "tools": tools,
        "setup": {
            "setup_prompt": SETUP_PROMPT,
        },
    }


def render() -> str:
    """Deterministic JSON text for the snapshot file."""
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
    if args.check:
        if current == text:
            print(f"snapshot is current: {SNAPSHOT.relative_to(REPO)}")
            return 0
        print(
            f"snapshot is stale: {SNAPSHOT.relative_to(REPO)}\n"
            "Run: python tools/update_prompt_snapshot.py --write"
        )
        return 1
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {SNAPSHOT.relative_to(REPO)} ({len(text.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
