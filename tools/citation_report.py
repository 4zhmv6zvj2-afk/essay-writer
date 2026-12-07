"""Read-only citation report for an essay text or a Word file.

The report prints citation checks and stored review fingerprints. It does not
write into the path it is given.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.fingerprint import file_sha256  # noqa: E402
from essay_writer.harvard import _sort_name  # noqa: E402
from essay_writer.harvard_ref_check import _open, _split  # noqa: E402
from essay_writer.review import stored_review_word_hashes  # noqa: E402
from essay_writer.textutil import (  # noqa: E402
    YEAR,
    decode_stored_text,
    fold_name,
    norm_space,
    same_author_initials,
)
from essay_writer.word_references import cite_reference_gaps  # noqa: E402

_TEXT = frozenset({".md", ".txt"})
_WORD = frozenset({".docx"})
_SUPPORTED = _TEXT | _WORD
_YEAR_IN_BRACKETS = re.compile(rf"\(({YEAR})\)")
_CANNOT_SEE_REVIEW = "this path cannot see a stored review"


def _files(target: Path) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.casefold() in _SUPPORTED else []
    found = [
        path
        for path in target.rglob("*")
        if path.is_file() and path.suffix.casefold() in _SUPPORTED
    ]
    return sorted(found, key=lambda path: path.relative_to(target).as_posix())


def _relative(target: Path, path: Path) -> str:
    if target.is_file():
        return path.name
    return path.relative_to(target).as_posix()


def _sighting_lines(text: str) -> list[str]:
    del text
    return ["sightings\tnone"]


def _author_zone(line: str) -> str:
    return norm_space(fold_name(line).split("(", 1)[0])


def _order_key(line: str) -> tuple[str, str, str]:
    author = _author_zone(line)
    lead = (
        _sort_name({"author": author}).casefold()
        if author
        else _YEAR_IN_BRACKETS.sub("", fold_name(line)).strip().casefold()
    )
    match = _YEAR_IN_BRACKETS.search(line)
    year = match.group(1).casefold() if match else ""
    return lead, year, norm_space(fold_name(line)).casefold()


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


def _owning_sequence(path: Path) -> Path | None:
    current = path.resolve().parent
    for parent in (current, *current.parents):
        if (parent / ".drafts").is_dir():
            return parent
    return None


def _word_lines(path: Path, sequence: Path | None) -> list[str]:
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
            opened.append("entry-without-citation\tnone")
        else:
            opened.append("entry-without-citation\tabsent")
    if sequence is None:
        stored: set[str] = set()
        review_visible = False
    else:
        stored = stored_review_word_hashes(sequence)
        review_visible = True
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


def _text_lines(path: Path) -> list[str]:
    try:
        text = decode_stored_text(path.read_bytes())
    except (OSError, UnicodeError):
        return ["opened\tno", "sightings\tnone"]
    return ["opened\tyes", *_sighting_lines(text)]


def _one(target: Path, path: Path) -> str:
    lines = [f"file\t{_relative(target, path)}"]
    if path.suffix.casefold() in _WORD:
        lines.extend(_word_lines(path, _owning_sequence(path)))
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
    body = "\n\n".join(_one(target, path) for path in paths)
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report citation checks and stored fingerprints. The path is not changed."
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
