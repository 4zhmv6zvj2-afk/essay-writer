"""Atomic, private-mode writer for ``papers.zip`` PDF archives."""

from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path

from essay_writer.citations.pdf_gaps import pdf_magic
from essay_writer.workspace.durable import (
    atomic_replace,
    harden_private_fd,
    is_link,
    refuse_repo_write,
)


def is_pdf_file(path: Path) -> bool:
    if path.suffix.lower() != ".pdf" or is_link(path) or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return pdf_magic(head)


def write_papers_zip(path: Path, candidates: list[Path]) -> list[str]:
    """Real PDFs only. Markdown and any other file stay out of the zip."""
    members: list[tuple[str, Path]] = []
    taken: set[str] = set()
    for candidate in candidates:
        if not is_pdf_file(candidate):
            continue
        name = candidate.name
        stem = candidate.stem
        suffix = 2
        while name in taken:
            name = f"{stem}-{suffix}.pdf"
            suffix += 1
        taken.add(name)
        members.append((name, candidate))
    target = Path(path)
    refuse_repo_write(target)
    if is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(fd)
    temporary = Path(tmp_name)
    replaced = False
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, candidate in members:
                archive.write(candidate, arcname=name)
        with temporary.open("r+b") as written:
            os.fsync(written.fileno())
            harden_private_fd(written.fileno(), 0o600)
        atomic_replace(temporary, target)
        replaced = True
    finally:
        if not replaced:
            temporary.unlink(missing_ok=True)
    return [name for name, _candidate in members]
