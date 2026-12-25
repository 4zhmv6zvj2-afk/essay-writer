"""Single-fd bounded upload source file reading with symlink and privacy checks."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Final

from essay_writer.workspace.lexical_guards import is_private_mode
from essay_writer.workspace.paths import is_link, refuse_absolute_symlink_chain

DEFAULT_UPLOAD_CHUNK_BYTES: Final[int] = 65_536


def read_upload_source_bytes_bounded(
    path: Path,
    *,
    max_bytes: int,
    chunk_bytes: int = DEFAULT_UPLOAD_CHUNK_BYTES,
) -> tuple[bytes, bool]:
    """Read a regular upload source file once via a single fd, returning ``(data, is_private)``.

    Rejects symlink/junction leaves and ancestor chains, verifies ``lstat``/``fstat``
    identity with ``samestat``, derives privacy from the opened fd's ``fstat`` mode,
    and stream-reads at most ``max_bytes + 1`` bytes.
    """
    source = Path(path)
    if is_link(source):
        raise OSError("Uploaded files cannot be symlinks.")
    refuse_absolute_symlink_chain(source)
    if not source.is_absolute():
        refuse_absolute_symlink_chain(Path.cwd())

    lstat_st = source.lstat()
    if stat.S_ISLNK(lstat_st.st_mode):
        raise OSError("Uploaded files cannot be symlinks.")
    if not stat.S_ISREG(lstat_st.st_mode):
        raise FileNotFoundError(source)

    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(source, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise OSError("Uploaded files cannot be symlinks.") from exc
        if exc.errno == errno.EISDIR:
            raise FileNotFoundError(source) from exc
        raise

    size_error = f"That file is too large to upload (maximum {max_bytes // (1024 * 1024)} MB)."
    chunks: list[bytes] = []
    total = 0
    limit = max_bytes + 1
    try:
        fst = os.fstat(fd)
        if not os.path.samestat(lstat_st, fst):
            raise OSError("Uploaded file changed while being read.")
        if not stat.S_ISREG(fst.st_mode):
            raise FileNotFoundError(source)
        if fst.st_size < 0 or fst.st_size > max_bytes:
            raise ValueError(size_error)
        is_private = is_private_mode(fst.st_mode)
        while total < limit:
            chunk = os.read(fd, min(chunk_bytes, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    finally:
        os.close(fd)
    if total > max_bytes:
        raise ValueError(size_error)
    return b"".join(chunks), is_private
