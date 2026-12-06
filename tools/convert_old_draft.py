"""Turn an old draft into a draft record.

The draft is left as written. The live essay path does not call this.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.textutil import YEAR  # noqa: E402

_LOOK = "## Final look\n\n"
_YEAR = re.compile(YEAR)


def draft_body(text: str) -> str:
    """The saved final look when the file is a stage note. Otherwise the file."""
    if _LOOK in text:
        return text.rsplit(_LOOK, 1)[1].removesuffix("\n")
    return text


def convert_text(text: str, sources: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """A draft record leaving the body as written, and an empty leftover list."""
    del sources
    body = _normalize(draft_body(text))
    return _sections(body), []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Turn an old draft into a draft record. The draft is left as written."
    )
    parser.add_argument("draft", type=Path)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not args.draft.is_file():
        print(f"No such file: {args.draft}", file=sys.stderr)
        return 1
    sources = _load_sources(args.sources)
    if sources is None:
        return 1
    record, listed = convert_text(args.draft.read_text(encoding="utf-8"), sources)
    sys.stdout.write("".join(f"{item}\n" for item in listed))
    if args.output is not None:
        args.output.write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


def _load_sources(path: Path | None) -> list[dict[str, Any]] | None:
    if path is None:
        return []
    if not path.is_file():
        print(f"No such file: {path}", file=sys.stderr)
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        print("The source list is not readable.", file=sys.stderr)
        return None
    return [dict(item) for item in entries if isinstance(item, dict)]


def _normalize(text: str) -> str:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]
    return "\n\n".join(blocks)


def _sections(text: str) -> dict[str, Any]:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]
    sections: list[dict[str, Any]] = []
    heading = ""
    paragraphs: list[str] = []
    started = False
    for block in blocks:
        if _heading(block):
            if started:
                sections.append({"heading": heading, "paragraphs": paragraphs})
            heading = block
            paragraphs = []
            started = True
            continue
        paragraphs.append(block)
        started = True
    if started:
        sections.append({"heading": heading, "paragraphs": paragraphs})
    return {"title": "", "sections": sections}


def _heading(line: str) -> bool:
    if "\n" in line or not line or len(line) > 120 or line[-1] in ".?!" or "@S" in line:
        return False
    return _YEAR.search(line) is None


if __name__ == "__main__":
    raise SystemExit(main())
