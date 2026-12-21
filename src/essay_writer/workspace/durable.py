"""Durable atomic file persistence, JSON record helpers, and checkout-write guards.

A crash before ``os.replace`` leaves the previous file intact. Every guarded
write refuses paths inside the code checkout before creating parent folders or
temp files. Append-only logs and directory renames stay outside this module.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Any, ClassVar

# Cross-process locks use POSIX fcntl on macOS/Linux and Win32 LockFileEx on
# Windows. Both branches stay guarded at module level so durable.py remains a
# pure leaf with zero deferred external imports.
try:
    import fcntl
except ImportError:  # pragma: no cover - exercised by the no-fcntl subprocess test
    fcntl = None  # type: ignore[assignment]

if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI
    import ctypes
    from ctypes import wintypes

    try:
        import msvcrt
    except ImportError:
        msvcrt = None
else:
    ctypes = None
    msvcrt = None
    wintypes = None

# A new file is readable by the student. mkstemp creates the temp as 0600,
# and that mode is replaced before the rename. An existing file keeps its mode.
NEW_FILE_MODE = 0o644

_PRODUCT_ROOTS = frozenset({"Essay-writer", "uploads", "loose", "KB1"})
_CODE_ROOTS = frozenset({"src", "tests", "docs"})
_UNSET = object()
_LOCKS = threading.local()

_LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
_LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
_ERROR_INVALID_FUNCTION = 1
_ERROR_ACCESS_DENIED = 5
_ERROR_SHARING_VIOLATION = 32
_ERROR_LOCK_VIOLATION = 33
_ERROR_NOT_SUPPORTED = 50
_NON_NTFS_ACL_WINERRORS = frozenset({_ERROR_INVALID_FUNCTION, _ERROR_NOT_SUPPORTED})
_UNSUPPORTED_LINK_WINERRORS = frozenset({_ERROR_INVALID_FUNCTION, _ERROR_NOT_SUPPORTED})
_UNSUPPORTED_LINK_ERRNOS = frozenset(
    code
    for name in ("ENOTSUP", "EOPNOTSUPP", "EXDEV", "ENOSYS")
    if (code := getattr(errno, name, None)) is not None
)
_RETRYABLE_REPLACE_WINERRORS = frozenset(
    {_ERROR_ACCESS_DENIED, _ERROR_SHARING_VIOLATION, _ERROR_LOCK_VIOLATION}
)
_REPLACE_BACKOFF_SECONDS = (0.02, 0.04, 0.08, 0.12, 0.16)
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SDDL_REVISION_1 = 1
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_READ_CONTROL = 0x00020000
_WRITE_DAC = 0x00040000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004


def _win32_os_error(code: int, message: str | None = None) -> OSError:
    """Build an ``OSError`` preserving a Win32 error code when available."""
    if sys.platform == "win32" and ctypes is not None:  # pragma: no cover - Windows only
        if message is None:
            return ctypes.WinError(code)
        exc = OSError(None, message, None, code)
        return exc
    return OSError(code, message or f"Win32 error {code}")


def _check_win32_acl_status(status: int, target: str) -> None:
    """Ignore non-NTFS ACL errors (FAT32/exFAT); fail loudly on unexpected failures."""
    if status == 0 or status in _NON_NTFS_ACL_WINERRORS:
        return
    raise _win32_os_error(status, f"Failed to apply private NTFS ACL on {target} (error {status})")


def _require_non_null_dacl(dacl_present: bool, dacl_ptr_value: Any) -> None:
    """Refuse absent or NULL DACLs before calling ``Set*SecurityInfo``."""
    if not dacl_present or not dacl_ptr_value:
        raise OSError(errno.EINVAL, "Refusing to apply missing or NULL NTFS DACL")


def _win32_set_handle_dacl(
    k32: Any,
    a32: Any,
    orig_handle: Any,
    dacl_ptr: Any,
    dacl_ptr_value: Any,
    label: str,
    *,
    invalid_handle: Any,
    get_last_error: Callable[[], int],
) -> None:
    """Reopen ``orig_handle`` with ``WRITE_DAC | READ_CONTROL`` and apply a protected DACL.

    ``os.open`` / ``tempfile.mkstemp`` handles lack ``WRITE_DAC``. ``ReOpenFile``
    upgrades access on the exact same open file object without re-resolving any
    path (zero TOCTOU, zero symlink traversal).
    """
    _require_non_null_dacl(True, dacl_ptr_value)
    access = _READ_CONTROL | _WRITE_DAC
    share = _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE
    reopened = k32.ReOpenFile(orig_handle, access, share, 0)
    if not reopened or reopened == invalid_handle:
        err = int(get_last_error())
        if err == 0:
            raise OSError(f"ReOpenFile failed with unknown error on {label}")
        _check_win32_acl_status(err, label)
        return
    sec_info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
    try:
        status = int(
            a32.SetSecurityInfo(reopened, _SE_FILE_OBJECT, sec_info, None, None, dacl_ptr, None)
        )
        _check_win32_acl_status(status, label)
    finally:
        k32.CloseHandle(reopened)


if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI

    class _OverlappedOffset(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
        ]

    class _OverlappedUnion(ctypes.Union):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("s", _OverlappedOffset),
            ("Pointer", ctypes.c_void_p),
        ]

    class _Overlapped(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("u", _OverlappedUnion),
            ("hEvent", ctypes.c_void_p),
        ]

    class _SidAndAttributes(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Sid", ctypes.c_void_p),
            ("Attributes", wintypes.DWORD),
        ]

    class _TokenUser(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [("User", _SidAndAttributes)]

    class _GUID(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    _KF_FLAG_DONT_VERIFY = 0x00004000
    _FOLDERID_DOCUMENTS = _GUID(
        0xFDD39AD0,
        0x238F,
        0x46AF,
        (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7),
    )
    _FOLDERID_PROFILE = _GUID(
        0x5E6C858F,
        0x0E22,
        0x4760,
        (ctypes.c_ubyte * 8)(0x9A, 0xFE, 0xEA, 0x33, 0x17, 0xB6, 0x71, 0x73),
    )

    _WIN32_LOCK = threading.Lock()
    _WIN32_KERNEL32: Any = None
    _WIN32_ADVAPI32: Any = None
    _WIN32_SHELL32: Any = None
    _WIN32_OLE32: Any = None

    def _win32_known_folder_libs() -> tuple[Any, Any]:
        global _WIN32_SHELL32, _WIN32_OLE32
        if _WIN32_SHELL32 is not None and _WIN32_OLE32 is not None:
            return _WIN32_SHELL32, _WIN32_OLE32
        with _WIN32_LOCK:
            if _WIN32_SHELL32 is None:
                s32 = ctypes.WinDLL("shell32", use_last_error=True)
                s32.SHGetKnownFolderPath.argtypes = [
                    ctypes.POINTER(_GUID),
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                s32.SHGetKnownFolderPath.restype = ctypes.c_long
                _WIN32_SHELL32 = s32
            if _WIN32_OLE32 is None:
                o32 = ctypes.WinDLL("ole32", use_last_error=True)
                o32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
                o32.CoTaskMemFree.restype = None
                _WIN32_OLE32 = o32
        return _WIN32_SHELL32, _WIN32_OLE32

    def _win32_known_folder(guid: _GUID) -> Path | None:
        shell32, ole32 = _win32_known_folder_libs()
        ptr = ctypes.c_void_p()
        hr = int(
            shell32.SHGetKnownFolderPath(
                ctypes.byref(guid),
                _KF_FLAG_DONT_VERIFY,
                None,
                ctypes.byref(ptr),
            )
        )
        try:
            if hr != 0 or not ptr.value:
                return None
            raw = ctypes.wstring_at(ptr.value)
        finally:
            if ptr.value:
                ole32.CoTaskMemFree(ptr)
        return Path(raw) if raw else None

    def windows_documents_dir() -> Path | None:
        """Return the Windows Known Folder path for Documents (follows OneDrive redirection)."""
        if sys.platform != "win32" or ctypes is None or wintypes is None:
            return None
        return _win32_known_folder(_FOLDERID_DOCUMENTS)

    def windows_profile_dir() -> Path | None:
        """Return the Windows Known Folder path for the current user's profile directory."""
        if sys.platform != "win32" or ctypes is None or wintypes is None:
            return None
        return _win32_known_folder(_FOLDERID_PROFILE)

    def _win32_libs() -> tuple[Any, Any]:
        global _WIN32_KERNEL32, _WIN32_ADVAPI32
        if _WIN32_KERNEL32 is not None and _WIN32_ADVAPI32 is not None:
            return _WIN32_KERNEL32, _WIN32_ADVAPI32
        with _WIN32_LOCK:
            if _WIN32_KERNEL32 is None:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.LockFileEx.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.POINTER(_Overlapped),
                ]
                k32.LockFileEx.restype = wintypes.BOOL
                k32.UnlockFileEx.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.POINTER(_Overlapped),
                ]
                k32.UnlockFileEx.restype = wintypes.BOOL
                k32.GetCurrentProcess.argtypes = []
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle.restype = wintypes.BOOL
                k32.ReOpenFile.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                ]
                k32.ReOpenFile.restype = ctypes.c_void_p
                k32.LocalFree.argtypes = [ctypes.c_void_p]
                k32.LocalFree.restype = ctypes.c_void_p
                _WIN32_KERNEL32 = k32
            if _WIN32_ADVAPI32 is None:
                a32 = ctypes.WinDLL("advapi32", use_last_error=True)
                a32.OpenProcessToken.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                a32.OpenProcessToken.restype = wintypes.BOOL
                a32.GetTokenInformation.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    ctypes.POINTER(wintypes.DWORD),
                ]
                a32.GetTokenInformation.restype = wintypes.BOOL
                a32.ConvertSidToStringSidW.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                a32.ConvertSidToStringSidW.restype = wintypes.BOOL
                a32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
                    wintypes.LPCWSTR,
                    wintypes.DWORD,
                    ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(wintypes.DWORD),
                ]
                a32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
                a32.GetSecurityDescriptorDacl.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(wintypes.BOOL),
                    ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(wintypes.BOOL),
                ]
                a32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
                a32.SetSecurityInfo.argtypes = [
                    ctypes.c_void_p,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                ]
                a32.SetSecurityInfo.restype = wintypes.DWORD
                a32.SetNamedSecurityInfoW.argtypes = [
                    wintypes.LPCWSTR,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                ]
                a32.SetNamedSecurityInfoW.restype = wintypes.DWORD
                _WIN32_ADVAPI32 = a32
        return _WIN32_KERNEL32, _WIN32_ADVAPI32

    def _osfhandle_for_fd(fd: int) -> ctypes.c_void_p:
        if msvcrt is None:
            raise require_fcntl(None)
        raw = msvcrt.get_osfhandle(fd)
        invalid = ctypes.c_void_p(-1).value
        if raw in (-1, 0, invalid):
            raise OSError(errno.EBADF, "Invalid Win32 file handle")
        return ctypes.c_void_p(raw)

    def _win32_lock_fd(fd: int, *, nonblocking: bool) -> None:
        k32, _a32 = _win32_libs()
        handle = _osfhandle_for_fd(fd)
        flags = _LOCKFILE_EXCLUSIVE_LOCK | (_LOCKFILE_FAIL_IMMEDIATELY if nonblocking else 0)
        overlapped = _Overlapped()
        ok = k32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped))
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EAGAIN, ctypes.FormatError(err), None, err)
            raise ctypes.WinError(err)

    def _win32_unlock_fd(fd: int) -> None:
        k32, _a32 = _win32_libs()
        handle = _osfhandle_for_fd(fd)
        overlapped = _Overlapped()
        ok = k32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped))
        if not ok:
            err = ctypes.get_last_error()
            raise ctypes.WinError(err)

    def _win32_current_user_sid(k32: Any, a32: Any) -> str:
        token = ctypes.c_void_p()
        if not a32.OpenProcessToken(k32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            needed = wintypes.DWORD(0)
            a32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
            if needed.value <= 0:
                raise ctypes.WinError(ctypes.get_last_error())
            buf = ctypes.create_string_buffer(needed.value)
            if not a32.GetTokenInformation(token, _TOKEN_USER, buf, needed, ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            token_user = _TokenUser.from_buffer(buf)
            sid_str_ptr = ctypes.c_void_p()
            if not a32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(sid_str_ptr)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return str(ctypes.wstring_at(sid_str_ptr.value))
            finally:
                k32.LocalFree(sid_str_ptr)
        finally:
            k32.CloseHandle(token)

    def _win32_apply_private_acl(path: Path | None, fd: int | None, *, is_dir: bool) -> None:
        k32, a32 = _win32_libs()
        sid = _win32_current_user_sid(k32, a32)
        if is_dir:
            sddl = f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)"
        else:
            sddl = f"D:P(A;;FA;;;{sid})(A;;FA;;;SY)"
        sd_ptr = ctypes.c_void_p()
        if not a32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(sd_ptr), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            dacl_present = wintypes.BOOL(False)
            dacl_ptr = ctypes.c_void_p()
            dacl_defaulted = wintypes.BOOL(False)
            if not a32.GetSecurityDescriptorDacl(
                sd_ptr,
                ctypes.byref(dacl_present),
                ctypes.byref(dacl_ptr),
                ctypes.byref(dacl_defaulted),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            _require_non_null_dacl(bool(dacl_present.value), dacl_ptr.value)
            sec_info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
            if fd is not None:
                handle = _osfhandle_for_fd(fd)
                _win32_set_handle_dacl(
                    k32,
                    a32,
                    handle,
                    dacl_ptr,
                    dacl_ptr.value,
                    f"fd:{fd}",
                    invalid_handle=ctypes.c_void_p(-1).value,
                    get_last_error=ctypes.get_last_error,
                )
            elif path is not None:
                status = int(
                    a32.SetNamedSecurityInfoW(
                        str(path), _SE_FILE_OBJECT, sec_info, None, None, dacl_ptr, None
                    )
                )
                _check_win32_acl_status(status, str(path))
            else:
                raise ValueError("Either path or fd must be provided")
        finally:
            k32.LocalFree(sd_ptr)

else:

    def _win32_lock_fd(fd: int, *, nonblocking: bool) -> None:
        del fd, nonblocking
        raise require_fcntl(None)

    def _win32_unlock_fd(fd: int) -> None:
        del fd
        raise require_fcntl(None)

    def _win32_apply_private_acl(path: Path | None, fd: int | None, *, is_dir: bool) -> None:
        del path, fd, is_dir

    def windows_documents_dir() -> Path | None:
        """Return the Windows Known Folder path for Documents (None on non-Windows)."""
        return None

    def windows_profile_dir() -> Path | None:
        """Return the Windows Known Folder path for the user profile (None on non-Windows)."""
        return None


def _win32_locking_available() -> bool:
    return (
        sys.platform == "win32"
        and ctypes is not None
        and msvcrt is not None
        and wintypes is not None
    )


def safe_fchmod(fd: int, mode: int) -> None:
    """Apply POSIX ``os.fchmod(fd, mode)`` when supported, ignoring platform absences."""
    fchmod = getattr(os, "fchmod", None)
    if fchmod is None:
        return
    try:
        fchmod(fd, mode)
    except (AttributeError, OSError):
        pass


def harden_private_fd(fd: int, mode: int = 0o600) -> None:
    """Restrict an open private/secret file handle before writing any bytes.

    On Windows NTFS, reopens the open file object with ``WRITE_DAC`` via
    ``ReOpenFile`` and applies a protected DACL granting full access only to
    the current user SID and ``SYSTEM`` via ``SetSecurityInfo`` (ignoring
    ``ERROR_INVALID_FUNCTION`` / ``ERROR_NOT_SUPPORTED`` on non-NTFS volumes).
    On POSIX, calls ``os.fchmod(fd, mode)`` and fails closed on ``OSError``.
    """
    if _win32_locking_available():
        _win32_apply_private_acl(None, fd, is_dir=False)
    else:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is None:
            return
        try:
            fchmod(fd, mode)
        except AttributeError:
            return


def harden_private_dir(path: Path, mode: int = 0o700) -> None:
    """Restrict a private directory on creation or tightening.

    On Windows NTFS, applies a protected inheriting DACL granting full access
    only to the current user SID and ``SYSTEM`` via ``SetNamedSecurityInfoW``
    (ignoring non-NTFS volumes). On POSIX, applies ``os.chmod(path, mode)``.
    """
    if _win32_locking_available():
        _win32_apply_private_acl(Path(path), None, is_dir=True)
    else:
        try:
            os.chmod(path, mode)
        except (AttributeError, OSError):
            pass


def link_or_copy_exclusive(src: Path | str, dst: Path | str, mode: int = NEW_FILE_MODE) -> None:
    """Hard-link ``src`` to ``dst`` without overwriting; fall back to exclusive copy on non-NTFS.

    Always preserves ``FileExistsError`` no-overwrite semantics. Falls back only
    when ``os.link`` reports an unsupported filesystem error (e.g. FAT32/exFAT
    ``ERROR_INVALID_FUNCTION`` / ``ERROR_NOT_SUPPORTED`` or POSIX ``ENOTSUP``).
    """
    src_path = Path(src)
    dst_path = Path(dst)
    try:
        os.link(src_path, dst_path)
        return
    except FileExistsError:
        raise
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        if (
            winerror not in _UNSUPPORTED_LINK_WINERRORS
            and exc.errno not in _UNSUPPORTED_LINK_ERRNOS
        ):
            raise
    excl_flags = (
        os.O_CREAT
        | os.O_EXCL
        | os.O_WRONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    dst_fd = os.open(dst_path, excl_flags, mode)
    try:
        _write_all(dst_fd, src_path.read_bytes())
        os.fsync(dst_fd)
        safe_fchmod(dst_fd, mode)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(dst_fd)
        with contextlib.suppress(OSError):
            dst_path.unlink(missing_ok=True)
        raise
    os.close(dst_fd)


def atomic_replace(src: Path | str, dst: Path | str, *, retries: int = 5) -> None:
    """Replace ``dst`` with ``src``, retrying briefly on Windows sharing violations.

    On Windows, antivirus scanners, search indexers, or Word can briefly hold a
    file handle during replacement. Retries use bounded backoff
    (20, 40, 80, 120, 160 ms). If a ``.docx`` target remains locked after all
    attempts, raises ``PermissionError`` advising the user to close Microsoft Word.
    """
    dst_path = Path(dst)
    max_retries = max(0, int(retries))
    attempt = 0
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            is_retryable_win = sys.platform == "win32" and (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in _RETRYABLE_REPLACE_WINERRORS
            )
            if not is_retryable_win or attempt >= max_retries:
                if is_retryable_win and dst_path.suffix.casefold() == ".docx":
                    raise PermissionError(
                        exc.errno,
                        f"Cannot replace '{dst_path.name}' because it is open in another program. "
                        "Close Microsoft Word and try again.",
                        str(dst_path),
                    ) from exc
                raise
            delay = _REPLACE_BACKOFF_SECONDS[min(attempt, len(_REPLACE_BACKOFF_SECONDS) - 1)]
            attempt += 1
            time.sleep(delay)


class RepoSaveRefused(Exception):
    """A student save landed in the code checkout."""


def repo_root() -> Path:
    """The code checkout. Not a student save location."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[3]


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _resolved_repo_refused(resolved: Path, root: Path) -> bool:
    if resolved == root:
        return True
    if not _is_under(resolved, root):
        return False
    try:
        parts = resolved.relative_to(root).parts
    except ValueError:
        return False
    if not parts:
        return True
    if parts[0] in _CODE_ROOTS or parts[0].startswith("."):
        return True
    if parts[0] in _PRODUCT_ROOTS:
        return False
    return True


def repo_save_refused(path: Path) -> bool:
    """True when a student save would land in the code checkout.

    Product folders (Essay-writer, uploads, loose, KB1) stay allowed,
    including when the cloud computer keeps them beside the checkout.
    A save under src, tests, docs, or any other checkout file is refused.
    """
    root = repo_root().resolve()
    candidates: list[Path] = []
    for raw in (Path(path), Path(path).expanduser()):
        try:
            candidates.append(raw.resolve())
        except OSError:
            candidates.append(raw)
    return any(_resolved_repo_refused(cand, root) for cand in candidates)


def refuse_repo_write(path: Path) -> None:
    """Backstop for writers that do not return a door reply."""
    if repo_save_refused(path):
        raise RepoSaveRefused("The code checkout is not a student save.")


def require_fcntl(module: Any = _UNSET) -> Any:
    """The POSIX ``fcntl`` module, or a clear unsupported-platform refusal.

    This module imports on every platform. Callers that check POSIX ``fcntl``
    directly receive a clear error naming the platform when it is unavailable.
    """
    resolved = fcntl if module is _UNSET else module
    if resolved is None:
        raise RuntimeError(
            "Cross-process file locking needs POSIX fcntl, which this platform "
            f"({sys.platform}) does not provide."
        )
    return resolved


def _lock_fd_exclusive(fd: int, *, nonblocking: bool) -> None:
    fcntl_mod: Any = fcntl
    if fcntl_mod is not None:
        op = fcntl_mod.LOCK_EX | (fcntl_mod.LOCK_NB if nonblocking else 0)
        fcntl_mod.flock(fd, op)
        return
    if _win32_locking_available():
        _win32_lock_fd(fd, nonblocking=nonblocking)
        return
    raise require_fcntl(None)


def try_flock_nonblocking(fd: int) -> None:
    """Acquire an exclusive non-blocking file lock on ``fd`` (raises ``BlockingIOError`` if contended)."""
    _lock_fd_exclusive(fd, nonblocking=True)


def unlock_fd(fd: int) -> None:
    """Release an exclusive file lock on ``fd``."""
    fcntl_mod: Any = fcntl
    if fcntl_mod is not None:
        fcntl_mod.flock(fd, fcntl_mod.LOCK_UN)
        return
    if _win32_locking_available():
        _win32_unlock_fd(fd)
        return
    raise require_fcntl(None)


def _held_locks() -> set[str]:
    held = getattr(_LOCKS, "held", None)
    if held is None:
        held = set()
        _LOCKS.held = held
    return held


def _lock_key(path: Path) -> str:
    try:
        resolved = str(path.expanduser().resolve())
    except OSError:
        resolved = os.path.abspath(str(path.expanduser()))
    return os.path.normcase(resolved)


def is_lock_held(lock_path: Path | str) -> bool:
    """True when the current thread already holds ``file_lock`` for ``lock_path``."""
    return _lock_key(Path(lock_path)) in _held_locks()


_OS_ROOT_SYMLINK_NAMES = frozenset({"var", "tmp", "etc"})
_WIN32_ALLOWED_HOME_JUNCTION_NAMES = frozenset({"documents", "desktop", "downloads", "appdata"})
_ONEDRIVE_ENV_VARS = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")


def is_link(path: Path | os.PathLike[str] | str) -> bool:
    """Return True when ``path`` is a POSIX symlink or a Windows NTFS junction.

    Uses ``Path.is_symlink()`` and ``Path.is_junction()`` instead of raw
    ``FILE_ATTRIBUTE_REPARSE_POINT`` so OneDrive Files On-Demand cloud
    placeholders are not misclassified as links.
    """
    p = Path(path)
    if p.is_symlink():
        return True
    is_junction = getattr(p, "is_junction", None)
    return bool(is_junction()) if callable(is_junction) else False


def _win32_norm_str(raw: str) -> str:
    return os.path.normcase(os.path.normpath(raw.replace("/", "\\")))


def is_allowed_os_link(path: Path) -> bool:
    """Return True only for OS-managed ancestor links (macOS root or Windows profile/Known-Folder).

    Callers must invoke this strictly for *ancestor* directories, never for a
    leaf target file or folder inside a workspace, install, or cache directory.
    """
    p = Path(path)
    platform_name: str = sys.platform
    if platform_name != "win32":
        return p.is_absolute() and p.parent == p.parent.parent and p.name in _OS_ROOT_SYMLINK_NAMES
    win_p = PureWindowsPath(str(p).replace("/", "\\"))
    if not win_p.is_absolute():
        return False
    p_norm = _win32_norm_str(str(win_p))
    for env_key in _ONEDRIVE_ENV_VARS:
        configured = os.environ.get(env_key, "").strip()
        if configured and p_norm == _win32_norm_str(configured):
            return True
    try:
        win_home = PureWindowsPath(str(Path.home()).replace("/", "\\"))
    except (OSError, RuntimeError):
        return False
    home_norm = _win32_norm_str(str(win_home))
    if p_norm == home_norm:
        return True
    if win_p.name.casefold() == "users" and win_p.parent == win_p.parent.parent:
        sys_drive = os.environ.get("SystemDrive", "").strip()
        allowed_users_norms = {_win32_norm_str(str(win_home.parent))}
        if sys_drive:
            allowed_users_norms.add(_win32_norm_str(f"{sys_drive}\\Users"))
        if p_norm in allowed_users_norms:
            return True
    if _win32_norm_str(str(win_p.parent)) == home_norm:
        name_folded = win_p.name.casefold()
        if (
            name_folded in _WIN32_ALLOWED_HOME_JUNCTION_NAMES
            or name_folded == "onedrive"
            or name_folded.startswith("onedrive - ")
        ):
            return True
    return False


def _is_os_root_symlink(path: Path) -> bool:
    return is_allowed_os_link(path)


def _refuse_symlink_lock(target: Path) -> None:
    if is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if is_link(current) and not is_allowed_os_link(current):
                raise OSError(f"{target.name} cannot live under a symlink.")
            if current.parent == current:
                break
            current = current.parent


@contextmanager
def file_lock(
    lock_path: Path | str,
    *,
    allow_host_config: bool = False,
    dir_mode: int | None = None,
    file_mode: int | None = None,
) -> Iterator[None]:
    """Exclusive, thread-reentrant cross-process lock on ``lock_path``.

    Uses POSIX ``fcntl.flock`` on macOS/Linux and Win32 ``LockFileEx`` on
    Windows. Enforces checkout-write refusal before any ``mkdir``, symlink
    rejection on ``lock_path`` and its parent chain plus ``O_NOFOLLOW``,
    private handle/dir hardening when requested, and thread-local re-entrancy
    keyed on the ``os.path.normcase``-normalized resolved lockfile path.
    """
    target = Path(lock_path)
    _refuse_symlink_lock(target)
    held = _held_locks()
    key = _lock_key(target)
    if key in held:
        yield
        return
    fcntl_mod: Any = fcntl
    if fcntl_mod is None and not _win32_locking_available():
        require_fcntl(None)
    if not allow_host_config:
        refuse_repo_write(target)
    if dir_mode is not None:
        target.parent.mkdir(parents=True, exist_ok=True, mode=dir_mode)
        harden_private_dir(target.parent, dir_mode)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
    )
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    open_mode = NEW_FILE_MODE if file_mode is None else file_mode
    fd = os.open(target, flags, open_mode)
    locked = False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{target.name} must be a regular file.")
        if file_mode is not None:
            harden_private_fd(fd, file_mode)
        _lock_fd_exclusive(fd, nonblocking=False)
        locked = True
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
    finally:
        try:
            if locked:
                unlock_fd(fd)
        finally:
            os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _fsync_dir(directory: Path) -> None:
    """Make the replace durable. A failure here does not remove the new file."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)


def _publish_mode(target: Path) -> int:
    """The mode the published file keeps. A new file is 0644."""
    if is_link(target):
        return NEW_FILE_MODE
    try:
        if target.is_file():
            return stat.S_IMODE(target.stat().st_mode)
    except OSError:
        return NEW_FILE_MODE
    return NEW_FILE_MODE


def _publish_bytes(target: Path, data: bytes) -> None:
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    mode = _publish_mode(target)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(name)
    replaced = False
    try:
        _write_all(descriptor, data)
        os.fsync(descriptor)
        safe_fchmod(descriptor, mode)
        fd = descriptor
        descriptor = -1
        os.close(fd)
        atomic_replace(temporary, target)
        replaced = True
        _fsync_dir(target.parent)
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        if not replaced:
            temporary.unlink(missing_ok=True)
        raise


def replace_bytes(path: Path, data: bytes, *, host_config: bool = False) -> None:
    """Publish ``data`` as ``path``. The previous file stays until replace.

    A path inside the code checkout is refused. ``host_config`` is the
    exception for Grok attach files written into the install.
    The published mode is the previous file's mode, or 0644 when the file
    is new. Secret files do not use this function.
    """
    target = Path(path)
    if not host_config:
        refuse_repo_write(target)
    _publish_bytes(target, data)


def replace_secret_bytes(path: Path, data: bytes) -> None:
    """Create or replace a secret file atomically with mode 0600 / private ACL before any content exists.

    Refuses checkout paths and symlinks. Uses ``tempfile.mkstemp`` (mode 0600)
    in the target directory, applies ``harden_private_fd(fd, 0o600)`` before
    writing any bytes, fsyncs bytes, and swaps into place with ``atomic_replace``.
    """
    target = Path(path)
    refuse_repo_write(target)
    if is_link(target):
        raise OSError("refusing symlink secret path")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        harden_private_fd(fd, 0o600)
        handle = os.fdopen(fd, "wb")
        fd = -1
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if is_link(target):
            raise OSError("refusing symlink secret path")
        atomic_replace(tmp_path, target)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def replace_secret_text(path: Path, text: str) -> None:
    """Create or replace a UTF-8 secret file atomically with mode 0600 / private ACL."""
    replace_secret_bytes(path, text.encode("utf-8"))


def replace_text(
    path: Path,
    text: str,
    *,
    mkdir: bool = False,
    host_config: bool = False,
) -> None:
    """Publish UTF-8 text. ``mkdir`` creates the parent when the store is new."""
    target = Path(path)
    if not host_config:
        refuse_repo_write(target)
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    _publish_bytes(target, text.encode("utf-8"))


def read_json(
    path: Path | str,
    default: dict[str, Any] | None = None,
    *,
    validate: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Read one JSON object, or return default.

    A missing file, an unreadable file, invalid JSON, and a non-object all
    return default. ``validate`` is the store's own structural check: a record
    that fails it is treated as absent.
    """
    target = Path(path)
    if not target.is_file():
        return default
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(data, dict):
        return default
    if validate is not None and not validate(data):
        return default
    return data


def write_json(
    path: Path | str,
    record: dict[str, Any],
    *,
    mkdir: bool = False,
    guard: bool = True,
) -> None:
    """Write one JSON object atomically.

    ``guard`` refuses a destination in the code checkout before anything is
    written. ``mkdir`` creates the parent folder for callers whose store lives
    in a folder that may not exist yet.
    """
    target = Path(path)
    if guard:
        refuse_repo_write(target)
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _publish_bytes(target, payload)
