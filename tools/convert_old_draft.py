"""Turn an old author-year draft into a draft record with source markers.

A citation is replaced only when one saved short form matches it and the
citation renderer prints that same text. Anything else is listed and left
as written. The live essay path does not call this.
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

from essay_writer.harvard import in_text  # noqa: E402
from essay_writer.textutil import PAREN, YEAR, cite_sightings, fold_name, norm_space  # noqa: E402

_LOOK = "## Final look\n\n"
_YEAR = re.compile(YEAR)


class _Row:
    def __init__(self, surface: str, kind: str, status: str, token: str) -> None:
        self.surface = surface
        self.kind = kind
        self.status = status
        self.token = token
        self.start: int | None = None
        self.end: int | None = None


def draft_body(text: str) -> str:
    """The saved final look when the file is a stage note. Otherwise the file."""
    if _LOOK in text:
        return text.rsplit(_LOOK, 1)[1].removesuffix("\n")
    return text


def convert_text(text: str, sources: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """A draft record, and the citation text that was not turned into a marker."""
    body = _normalize(draft_body(text))
    rows = [_Row(item.surface, item.kind, item.status, item.token) for item in cite_sightings(body)]
    _place_narratives(body, rows)
    groups = _groups(body, rows)
    replaced: set[int] = set()
    replacements: list[tuple[int, int, str]] = []
    for start, end, grouped in groups:
        marker = _map_bracket(grouped, sources, body[start:end])
        if marker is None:
            continue
        replacements.append((start, end, marker))
        replaced.update(id(row) for row in grouped)
    for row in rows:
        if row.kind != "narrative" or id(row) in replaced or row.start is None:
            continue
        marker = _map_narrative(row, sources)
        if marker is None:
            continue
        replacements.append((row.start, row.end, marker))
        replaced.add(id(row))
    converted = body
    for start, end, marker in sorted(replacements, reverse=True):
        converted = converted[:start] + marker + converted[end:]
    listed = [row.surface for row in rows if id(row) not in replaced]
    return _sections(converted), listed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Turn an author-year draft into source markers. "
            "A citation that does not match one saved short form is listed and left as written."
        )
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


def _place_narratives(text: str, rows: list[_Row]) -> None:
    cursor = 0
    for row in rows:
        if row.kind != "narrative":
            continue
        at = text.find(row.surface, cursor)
        if at < 0:
            continue
        row.start = at
        row.end = at + len(row.surface)
        cursor = row.end


def _groups(text: str, rows: list[_Row]) -> list[tuple[int, int, list[_Row]]]:
    covered = [
        (row.start, row.end) for row in rows if row.kind == "narrative" and row.start is not None
    ]
    pending = [row for row in rows if row.kind == "bracket"]
    index = 0
    groups: list[tuple[int, int, list[_Row]]] = []
    for match in PAREN.finditer(text):
        if any(match.start() >= start and match.end() <= end for start, end in covered):
            continue
        parts = [_part_surface(part) for part in match.group(1).split(";") if _part_surface(part)]
        window = pending[index : index + len(parts)]
        if [row.surface for row in window] != parts:
            continue
        if window:
            groups.append((match.start(), match.end(), window))
        index += len(parts)
    return groups


def _part_surface(part: str) -> str:
    cleaned = norm_space(part)
    if _YEAR.search(cleaned) is None:
        return ""
    return f"({cleaned})"


def _map_narrative(row: _Row, sources: list[dict[str, Any]]) -> str | None:
    if row.status != "reads":
        return None
    hits = _matches(row.token, sources)
    if len(hits) != 1:
        return None
    ident = _one_short(hits[0], sources)
    if not ident or _show(sources, hits, "narrative") != row.surface:
        return None
    return f"@{ident}"


def _map_bracket(rows: list[_Row], sources: list[dict[str, Any]], raw: str) -> str | None:
    chosen: list[dict[str, Any]] = []
    idents: list[str] = []
    for row in rows:
        if row.status != "reads":
            return None
        hits = _matches(row.token, sources)
        if len(hits) != 1:
            return None
        ident = _one_short(hits[0], sources)
        if not ident:
            return None
        chosen.append(hits[0])
        idents.append(ident)
    if _show(sources, chosen, "parenthetical") != raw:
        return None
    return "[" + "; ".join(f"@{ident}" for ident in idents) + "]"


def _matches(token: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not token:
        return []
    folded = fold_name(token).casefold()
    return [
        source
        for source in sources
        if _inner(source) and fold_name(_inner(source)).casefold() == folded
    ]


def _inner(source: dict[str, Any]) -> str:
    raw = source.get("in_text")
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if len(text) >= 2 and text.startswith("(") and text.endswith(")"):
        return text[1:-1].strip()
    return text


def _one_short(source: dict[str, Any], sources: list[dict[str, Any]]) -> str:
    ident = source.get("short_id")
    source_id = source.get("source_id")
    if not isinstance(ident, str) or re.fullmatch(r"S\d+", ident) is None:
        return ""
    if not isinstance(source_id, str) or not source_id.strip():
        return ""
    if sum(item.get("short_id") == ident for item in sources) != 1:
        return ""
    return ident


def _show(sources: list[dict[str, Any]], chosen: list[dict[str, Any]], form: str) -> str:
    cited = [
        item["source_id"]
        for item in sources
        if isinstance(item.get("source_id"), str) and item["source_id"].strip()
    ]
    markers = [{"source_id": item["source_id"], "form": form} for item in chosen]
    return in_text(markers, sources, cited)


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
