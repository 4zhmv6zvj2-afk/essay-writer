"""Single owner of roll-forward.json persistence and kept-paper matching."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from essay_writer.research.sources import token_overlap
from essay_writer.workspace.durable import file_lock, read_json, write_json
from essay_writer.workspace.paths import work_dir

RECORD = "roll-forward.json"
_RECORD_LOCK = "roll-forward.json.lock"


def roll_record_path(folder: Path) -> Path:
    """Path to roll-forward.json inside a sequence or staging folder."""
    return folder / RECORD


@contextmanager
def roll_forward_lock(essay_id: str) -> Iterator[None]:
    """Exclusive cross-process lock for this sequence's roll-forward.json."""
    with file_lock(roll_record_path(work_dir(essay_id)).with_name(_RECORD_LOCK)):
        yield


def valid_roll_record(data: Mapping[str, object]) -> bool:
    """A new version record carries a papers list, or inherited locks with nothing to pick."""
    papers = data.get("papers")
    if papers is not None and not isinstance(papers, list):
        return False
    return not (papers is None and not data.get("inherited_locks"))


def read_roll_record(folder: Path) -> dict[str, Any] | None:
    """Read and validate roll-forward.json inside a sequence or staging folder."""
    return read_json(roll_record_path(folder), validate=valid_roll_record)


def load_roll_record(essay_id: str) -> dict[str, Any] | None:
    """Read and validate one sequence's roll-forward.json."""
    return read_roll_record(work_dir(essay_id))


def write_roll_record(folder: Path, record: dict[str, Any]) -> None:
    """Write roll-forward.json atomically inside a sequence or staging folder."""
    write_json(roll_record_path(folder), record, mkdir=True)


def save_roll_record(essay_id: str, record: dict[str, Any]) -> None:
    """Write one sequence's roll-forward.json atomically under its lock."""
    with roll_forward_lock(essay_id):
        write_roll_record(work_dir(essay_id), record)


def as_source(row: Mapping[str, object]) -> dict[str, Any]:
    """Normalize a paper or download row for source token matching."""
    item: dict[str, Any] = dict(row)
    if not isinstance(item.get("url"), str):
        oa = item.get("oa_url")
        if isinstance(oa, str) and oa.strip():
            item["url"] = oa.strip()
    return item


def same_paper(left: Mapping[str, object], right: Mapping[str, object]) -> bool:
    """True when two paper or download rows match by normalised source tokens."""
    return token_overlap(as_source(left), as_source(right))


def keepers(essay_id: str) -> list[dict[str, Any]]:
    """Saved parent papers marked as keep on the sequence's roll-forward record."""
    record = load_roll_record(essay_id)
    if record is None:
        return []
    return [
        item
        for item in record.get("papers") or []
        if isinstance(item, dict) and item.get("choice") == "keep"
    ]


def without_keepers[T](essay_id: str, rows: Sequence[T] | None) -> list[T]:
    """Drop leftover rows that name a kept paper. Other rows stay."""
    if not isinstance(rows, list):
        return []
    kept = keepers(essay_id)
    if not kept:
        return list(rows)
    found: list[T] = []
    for row in rows:
        if isinstance(row, dict) and any(same_paper(row, paper) for paper in kept):
            continue
        found.append(row)
    return found


def omit_keepers_from_card(essay_id: str, card: dict[str, Any]) -> dict[str, Any]:
    """A kept paper is not dug again. Its recorded doi, title, and url stay."""
    kept = keepers(essay_id)
    if not kept:
        return card

    def held(row: dict[str, Any]) -> bool:
        return any(same_paper(row, paper) for paper in kept)

    for bucket in ("openalex", "consensus"):
        block = card.get(bucket)
        if isinstance(block, dict) and isinstance(block.get("hits"), list):
            block["hits"] = [
                hit for hit in block["hits"] if not (isinstance(hit, dict) and held(hit))
            ]
    unpaywall = card.get("unpaywall")
    if isinstance(unpaywall, list):
        card["unpaywall"] = [row for row in unpaywall if not (isinstance(row, dict) and held(row))]
    return card
