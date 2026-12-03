"""Read-only citation report for an essay text or a Word file.

The report prints how the current reader treats each year bracket and each
name with a year. It does not write into the path it is given.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.canon import file_sha256  # noqa: E402
from essay_writer.harvard_ref_check import _open, _split  # noqa: E402
from essay_writer.textutil import (  # noqa: E402
    YEAR,
    CiteSighting,
    citation_tokens,
    cite_sightings,
    decode_stored_text,
    fold_name,
    norm_space,
    same_author_initials,
)
from essay_writer.word_references import (  # noqa: E402
    _cite_display,
    _line_covers_cite,
    cite_reference_gaps,
    readable_cite_text,
)

_TEXT = frozenset({".md", ".txt"})
_WORD = frozenset({".docx"})
_YEAR_IN_BRACKETS = re.compile(rf"\(({YEAR})\)")


def _files(target: Path) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.casefold() in _TEXT | _WORD else []
    found = [
        path
        for path in target.rglob("*")
        if path.is_file() and path.suffix.casefold() in _TEXT | _WORD
    ]
    return sorted(found, key=lambda path: path.relative_to(target).as_posix())


def _relative(target: Path, path: Path) -> str:
    if target.is_file():
        return path.name
    return path.relative_to(target).as_posix()


def _cue(row: CiteSighting) -> str:
    if row.status == "reads":
        if row.hard is True:
            return "hard"
        return "possible"
    if row.status == "blocks" or row.status == "misses":
        return "-"
    raise RuntimeError(row.status)


def _sighting_lines(text: str) -> list[str]:
    rows = cite_sightings(text)
    if not rows:
        return ["sightings\tnone"]
    return ["\t".join((row.status, row.kind, _cue(row), norm_space(row.surface))) for row in rows]


def _author_zone(line: str) -> str:
    return norm_space(fold_name(line).split("(", 1)[0])


def _alphabetical(lines: list[str]) -> str:
    keys = [_author_zone(line).casefold() for line in lines]
    return "yes" if keys == sorted(keys) else "no"


def _lacks_letter(lines: list[str]) -> str:
    parsed: list[tuple[str, str, str]] = []
    for line in lines:
        match = _YEAR_IN_BRACKETS.search(line)
        if match is None:
            continue
        year = match.group(1)
        parsed.append((_author_zone(line), year[:4], year[4:]))
    seen = [False] * len(parsed)
    lacks = False
    for index, (author, digits, _letter) in enumerate(parsed):
        if seen[index] or not author:
            continue
        group = [index]
        for other in range(index + 1, len(parsed)):
            if seen[other]:
                continue
            other_author, other_digits, _other_letter = parsed[other]
            if other_digits == digits and same_author_initials(author, other_author):
                group.append(other)
        for item in group:
            seen[item] = True
        if len(group) < 2:
            continue
        letters = [parsed[item][2] for item in group]
        if any(not letter for letter in letters) or len(set(letters)) < len(letters):
            lacks = True
    return "yes" if lacks else "no"


def _word_lines(path: Path, search_root: Path) -> list[str]:
    digest = file_sha256(path)
    document = _open(path)
    if document is None:
        opened = ["opened\tno", "sightings\tnone"]
    else:
        body, references = _split(document)
        text = "\n".join(
            paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()
        )
        opened = ["opened\tyes", *_sighting_lines(text)]
        reference_lines = [
            paragraph.text.strip() for paragraph in references if paragraph.text.strip()
        ]
        body_text = "\n".join(paragraph.text for paragraph in body)
        if reference_lines:
            opened.append(f"references-alphabetical\t{_alphabetical(reference_lines)}")
            opened.append(f"same-author-same-year-lacks-letter\t{_lacks_letter(reference_lines)}")
        else:
            opened.append("references-alphabetical\tabsent")
            opened.append("same-author-same-year-lacks-letter\tabsent")
        gaps = cite_reference_gaps(reference_lines, [{"heading": "Body", "body": body_text}])
        if gaps:
            opened.extend(f"citation-without-entry\t{gap}" for gap in gaps)
        else:
            opened.append("citation-without-entry\tnone")
        if reference_lines:
            tokens = [
                token
                for token in citation_tokens(readable_cite_text(body_text))
                if _cite_display(token)
            ]
            lonely = [
                norm_space(line)
                for line in reference_lines
                if not any(_line_covers_cite(line, token) for token in tokens)
            ]
            if lonely:
                opened.extend(f"entry-without-citation\t{line}" for line in lonely)
            else:
                opened.append("entry-without-citation\tnone")
        else:
            opened.append("entry-without-citation\tabsent")
    stored = stored_review_word_hashes(search_root)
    match = digest in stored
    opened.append(f"file-fingerprint\t{digest}")
    opened.append(f"stored-review-fingerprint\t{digest if match else 'absent'}")
    opened.append(f"fingerprint-match\t{'yes' if match else 'no'}")
    return opened


def stored_review_word_hashes(folder: Path) -> set[str]:
    """Word hashes stored for the independent review under this folder."""
    found: set[str] = set()
    if not folder.is_dir():
        return found
    for path in folder.rglob("*.json"):
        if path.parent.name != "essay.review":
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        fingerprint = record.get("fingerprint")
        if not isinstance(fingerprint, dict) or fingerprint.get("seat") != "reviewer":
            continue
        word = fingerprint.get("word")
        if isinstance(word, str) and word not in {"", "absent"}:
            found.add(word)
    return found


def _text_lines(path: Path) -> list[str]:
    try:
        text = decode_stored_text(path.read_bytes())
    except (OSError, UnicodeError):
        return ["opened\tno", "sightings\tnone"]
    return ["opened\tyes", *_sighting_lines(text)]


def _one(target: Path, path: Path, search_root: Path) -> str:
    lines = [f"file\t{_relative(target, path)}"]
    if path.suffix.casefold() in _WORD:
        lines.extend(_word_lines(path, search_root))
    else:
        lines.extend(_text_lines(path))
    return "\n".join(lines)


def render(target: Path) -> str:
    """The report for one file or for every essay text and Word file under a folder."""
    paths = _files(target)
    if not paths:
        return "files\tnone\n"
    search_root = target if target.is_dir() else target.parent
    body = "\n\n".join(_one(target, path, search_root) for path in paths)
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report how the current reader treats citations. The path is not changed."
    )
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    target = args.path
    if not target.exists():
        print(f"No such file: {target}", file=sys.stderr)
        return 1
    sys.stdout.write(render(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
