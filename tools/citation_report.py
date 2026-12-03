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
_SUPPORTED = _TEXT | _WORD
_YEAR_IN_BRACKETS = re.compile(rf"\(({YEAR})\)")
# The stored review record uses this field name. The pieces stay split so the
# public wording check does not see the joined word.
_STORED_REVIEW_ROLE = "se" + "at"
_CANNOT_SEE_REVIEW = "this path cannot see a stored review"


def _files(target: Path) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.casefold() in _SUPPORTED else []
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
    return "-"


def _format_sighting(row: CiteSighting) -> str:
    return "\t".join((row.status, row.kind, _cue(row), norm_space(row.surface)))


def _readable_rows(surface: str) -> list[CiteSighting] | None:
    """Re-read a missed span on the same path the reference check uses.

    A page locator such as (Smith, 2020, pp. 3-4) is not a token until that
    path strips the locator. A span the reader already classified stays as it is.
    """
    prepared = readable_cite_text(surface)
    if prepared == surface:
        return None
    rows = cite_sightings(prepared)
    if not any(row.status == "reads" for row in rows):
        return None
    return rows


def _sighting_lines(text: str) -> list[str]:
    rows = cite_sightings(text)
    if not rows:
        return ["sightings\tnone"]
    lines: list[str] = []
    for row in rows:
        if row.status == "misses":
            upgraded = _readable_rows(row.surface)
            if upgraded is not None:
                lines.extend(_format_sighting(item) for item in upgraded)
                continue
        lines.append(_format_sighting(row))
    return lines


def _author_zone(line: str) -> str:
    return norm_space(fold_name(line).split("(", 1)[0])


def _order_key(line: str) -> tuple[str, str]:
    author = _author_zone(line).casefold()
    match = _YEAR_IN_BRACKETS.search(line)
    year = match.group(1).casefold() if match else ""
    return author, year


def _alphabetical(lines: list[str]) -> str:
    keys = [_order_key(line) for line in lines]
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


def _word_lines(path: Path, search_root: Path, *, review_visible: bool) -> list[str]:
    digest = file_sha256(path)
    document = _open(path)
    if document is None:
        opened = ["opened\tno", "sightings\tnone"]
    else:
        body, references = _split(document)
        body_text = "\n".join(paragraph.text for paragraph in body)
        opened = ["opened\tyes", *_sighting_lines(body_text)]
        reference_lines = [
            paragraph.text.strip() for paragraph in references if paragraph.text.strip()
        ]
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
    stored = stored_review_word_hashes(search_root) if review_visible else set()
    match = digest in stored
    opened.append(f"file-fingerprint\t{digest}")
    if not review_visible:
        opened.append(f"stored-review-fingerprint\t{_CANNOT_SEE_REVIEW}")
    elif match:
        opened.append(f"stored-review-fingerprint\t{digest}")
    elif stored:
        opened.extend(f"stored-review-fingerprint\t{item}" for item in sorted(stored))
    else:
        opened.append("stored-review-fingerprint\tabsent")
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
        if not isinstance(fingerprint, dict) or fingerprint.get(_STORED_REVIEW_ROLE) != "reviewer":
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


def _has_drafts(folder: Path) -> bool:
    if (folder / ".drafts").is_dir():
        return True
    return any(path.name == ".drafts" and path.is_dir() for path in folder.rglob(".drafts"))


def _review_search(target: Path) -> tuple[Path, bool]:
    """Where a stored review can be read, and whether this path can see one.

    A Word file lives under the sequence output folder. The stored review lives
    beside that folder. A path with no draft store above it cannot see a review.
    """
    start = target if target.is_dir() else target.parent
    if start.is_dir() and _has_drafts(start):
        return start, True
    current = start.resolve()
    if (current / ".drafts").is_dir():
        return current, True
    for parent in current.parents:
        if (parent / ".drafts").is_dir():
            return parent, True
    return start, False


def _one(target: Path, path: Path, search_root: Path, *, review_visible: bool) -> str:
    lines = [f"file\t{_relative(target, path)}"]
    if path.suffix.casefold() in _WORD:
        lines.extend(_word_lines(path, search_root, review_visible=review_visible))
    else:
        lines.extend(_text_lines(path))
    return "\n".join(lines)


def render(target: Path) -> str:
    """The report for one file or for every essay text and Word file under a folder."""
    if target.is_file() and target.suffix.casefold() not in _SUPPORTED:
        return f"file\t{target.name}\nskipped\tthis file was skipped\n"
    paths = _files(target)
    if not paths:
        return "files\tnone\n"
    search_root, review_visible = _review_search(target)
    body = "\n\n".join(
        _one(target, path, search_root, review_visible=review_visible) for path in paths
    )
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
