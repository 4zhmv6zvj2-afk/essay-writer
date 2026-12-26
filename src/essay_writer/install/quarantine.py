"""Clear Mac quarantine and provenance on a Documents deliverable.

Called from the handoff copy before that copy is treated as delivered.
When the mark is not on the file, or this system has no xattr support,
the file is left unchanged.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import sys
from pathlib import Path
from typing import Any

from essay_writer.workspace.paths import is_link

QUARANTINE_ATTRS = ("com.apple.quarantine", "com.apple.provenance")
XATTR_NOFOLLOW = 0x0001
_DARWIN_LIB: Any = None


def _darwin_libsystem() -> Any | None:
    """Return macOS libSystem configured for nofollow xattr calls, or None off darwin."""
    global _DARWIN_LIB
    platform_name: str = sys.platform
    if platform_name != "darwin":
        return None
    if _DARWIN_LIB is None:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        lib.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        lib.getxattr.restype = ctypes.c_ssize_t
        lib.setxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        lib.setxattr.restype = ctypes.c_int
        lib.removexattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        lib.removexattr.restype = ctypes.c_int
        _DARWIN_LIB = lib
    return _DARWIN_LIB


def _errno_error(action: str) -> OSError:
    err = ctypes.get_errno()
    if err:
        return OSError(err, os.strerror(err))
    return OSError(f"{action} failed")


def _getxattr(path: Path, name: str) -> bytes:
    getter = getattr(os, "getxattr", None)
    if getter is not None:
        try:
            return bytes(getter(path, name, follow_symlinks=False))
        except TypeError:
            return bytes(getter(path, name))
    lib = _darwin_libsystem()
    if lib is None:
        raise NotImplementedError("xattr unsupported")
    path_b = os.fsencode(path)
    name_b = name.encode("utf-8")
    ctypes.set_errno(0)
    size = int(lib.getxattr(path_b, name_b, None, 0, 0, XATTR_NOFOLLOW))
    if size < 0:
        raise _errno_error("getxattr")
    if size == 0:
        return b""
    buf = ctypes.create_string_buffer(size)
    ctypes.set_errno(0)
    got = int(lib.getxattr(path_b, name_b, buf, size, 0, XATTR_NOFOLLOW))
    if got < 0:
        raise _errno_error("getxattr")
    return buf.raw[:got]


def _setxattr(path: Path, name: str, value: bytes) -> None:
    setter = getattr(os, "setxattr", None)
    if setter is not None:
        try:
            setter(path, name, value, follow_symlinks=False)
            return
        except TypeError:
            setter(path, name, value)
            return
    lib = _darwin_libsystem()
    if lib is None:
        raise NotImplementedError("xattr unsupported")
    path_b = os.fsencode(path)
    name_b = name.encode("utf-8")
    ctypes.set_errno(0)
    rc = int(lib.setxattr(path_b, name_b, value, len(value), 0, XATTR_NOFOLLOW))
    if rc != 0:
        raise _errno_error("setxattr")


def _removexattr(path: Path, name: str) -> None:
    remover = getattr(os, "removexattr", None)
    if remover is not None:
        try:
            remover(path, name, follow_symlinks=False)
            return
        except TypeError:
            remover(path, name)
            return
    lib = _darwin_libsystem()
    if lib is None:
        raise NotImplementedError("xattr unsupported")
    path_b = os.fsencode(path)
    name_b = name.encode("utf-8")
    ctypes.set_errno(0)
    rc = int(lib.removexattr(path_b, name_b, XATTR_NOFOLLOW))
    if rc != 0:
        raise _errno_error("removexattr")


def clear_mac_quarantine(path: Path) -> dict[str, object]:
    """Drop quarantine and provenance on one file. Absent marks are a no-op."""
    target = Path(path)
    if is_link(target) or not target.is_file():
        return {"ok": True, "cleared": [], "absent": list(QUARANTINE_ATTRS), "noop": True}
    cleared: list[str] = []
    absent: list[str] = []
    for name in QUARANTINE_ATTRS:
        try:
            _removexattr(target, name)
        except NotImplementedError:
            return {
                "ok": True,
                "cleared": [],
                "absent": list(QUARANTINE_ATTRS),
                "noop": True,
            }
        except OSError:
            absent.append(name)
            continue
        cleared.append(name)
    return {"ok": True, "cleared": cleared, "absent": absent, "noop": not cleared}


def copy_mac_quarantine(source: Path, target: Path) -> None:
    """Preserve macOS quarantine and provenance marks across copies; fail closed on write error."""
    src = Path(source)
    dst = Path(target)
    if is_link(src) or is_link(dst) or not src.is_file() or not dst.is_file():
        return
    marks: list[tuple[str, bytes]] = []
    for name in QUARANTINE_ATTRS:
        try:
            value = _getxattr(src, name)
        except NotImplementedError:
            return
        except OSError:
            continue
        marks.append((name, value))
    for name, value in marks:
        try:
            _setxattr(dst, name, value)
        except (OSError, NotImplementedError) as exc:
            with contextlib.suppress(OSError):
                dst.unlink(missing_ok=True)
            raise OSError(f"could not preserve {name} on {dst.name}") from exc
