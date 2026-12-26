"""Windows NTFS private ACL and atomic secret temp-file creation helpers.

Pure leaf module imported by ``workspace/durable.py``. Keeps Win32 security
descriptor construction, DACL upgrades via ``ReOpenFile``, and atomic
``CreateFileW`` creation with protected ``SECURITY_ATTRIBUTES`` isolated from
generic locking and atomic replace logic.
"""

from __future__ import annotations

import errno
import os
import secrets
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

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

_ERROR_INVALID_FUNCTION = 1
_ERROR_NOT_SUPPORTED = 50
_ERROR_FILE_EXISTS = 80
_ERROR_ALREADY_EXISTS = 183
_NON_NTFS_ACL_WINERRORS = frozenset({_ERROR_INVALID_FUNCTION, _ERROR_NOT_SUPPORTED})
_FILE_EXISTS_WINERRORS = frozenset({_ERROR_FILE_EXISTS, _ERROR_ALREADY_EXISTS})
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SDDL_REVISION_1 = 1
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_READ_CONTROL = 0x00020000
WRITE_DAC = 0x00040000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_TEMP_CREATE_ATTEMPTS = 64


def _win32_os_error(code: int, message: str | None = None) -> OSError:
    """Build an ``OSError`` preserving a Win32 error code when available."""
    if sys.platform == "win32" and ctypes is not None:  # pragma: no cover - Windows only
        if message is None:
            return ctypes.WinError(code)
        return OSError(None, message, None, code)
    return OSError(code, message or f"Win32 error {code}")


def check_win32_acl_status(status: int, target: str) -> None:
    """Ignore non-NTFS ACL errors (FAT32/exFAT); fail loudly on unexpected failures."""
    if status == 0 or status in _NON_NTFS_ACL_WINERRORS:
        return
    raise _win32_os_error(status, f"Failed to apply private NTFS ACL on {target} (error {status})")


def _require_non_null_dacl(dacl_present: bool, dacl_ptr_value: Any) -> None:
    """Refuse absent or NULL DACLs before applying security descriptors."""
    if not dacl_present or not dacl_ptr_value:
        raise OSError(errno.EINVAL, "Refusing to apply missing or NULL NTFS DACL")


def _build_private_sddl(sid: str, *, is_dir: bool) -> str:
    """Return protected DACL SDDL granting full control only to ``sid`` and ``SYSTEM``."""
    if is_dir:
        return f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)"
    return f"D:P(A;;FA;;;{sid})(A;;FA;;;SY)"


def win32_set_handle_dacl(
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
    access = _READ_CONTROL | WRITE_DAC
    share = _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE
    reopened = k32.ReOpenFile(orig_handle, access, share, 0)
    if not reopened or reopened == invalid_handle:
        err = int(get_last_error())
        if err == 0:
            raise OSError(f"ReOpenFile failed with unknown error on {label}")
        check_win32_acl_status(err, label)
        return
    sec_info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
    try:
        status = int(
            a32.SetSecurityInfo(reopened, _SE_FILE_OBJECT, sec_info, None, None, dacl_ptr, None)
        )
        check_win32_acl_status(status, label)
    finally:
        k32.CloseHandle(reopened)


def win32_set_dir_dacl(
    k32: Any,
    a32: Any,
    path: Path,
    dacl_ptr: Any,
    dacl_ptr_value: Any,
    *,
    invalid_handle: Any,
    get_last_error: Callable[[], int],
    get_file_attributes: Callable[[Any, Any], int],
) -> None:
    """Open ``path`` without following reparse points and apply a protected DACL via handle."""
    _require_non_null_dacl(True, dacl_ptr_value)
    access = _READ_CONTROL | WRITE_DAC
    share = _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE
    flags = _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT
    handle = k32.CreateFileW(str(path), access, share, None, _OPEN_EXISTING, flags, None)
    if not handle or handle == invalid_handle:
        err = int(get_last_error())
        if err == 0:
            raise OSError(f"CreateFileW failed with unknown error on {path}")
        check_win32_acl_status(err, str(path))
        return
    sec_info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
    try:
        attrs = int(get_file_attributes(k32, handle))
        if attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(errno.ELOOP, f"Refusing to harden reparse point directory: {path}")
        if not (attrs & _FILE_ATTRIBUTE_DIRECTORY):
            raise OSError(errno.ENOTDIR, f"Refusing to harden non-directory: {path}")
        status = int(
            a32.SetSecurityInfo(handle, _SE_FILE_OBJECT, sec_info, None, None, dacl_ptr, None)
        )
        check_win32_acl_status(status, str(path))
    finally:
        k32.CloseHandle(handle)


def _create_secret_temp_with_create_file(
    directory: Path,
    prefix: str,
    suffix: str,
    *,
    create_file: Callable[[str], Any],
    close_handle: Callable[[Any], Any],
    open_osfhandle: Callable[[Any, int], int],
    invalid_handle: Any,
    get_last_error: Callable[[], int],
    fallback_mkstemp: Callable[[], tuple[int, str]],
) -> tuple[int, Path, bool]:
    """Create a secret temp file atomically via ``CreateFileW`` with protected ACL.

    Returns ``(fd, path, already_hardened)``. Falls back to ``fallback_mkstemp``
    only when the volume returns ``ERROR_INVALID_FUNCTION`` or ``ERROR_NOT_SUPPORTED``
    (e.g. FAT32/exFAT). Closes the raw Win32 handle if ``open_osfhandle`` fails.
    """
    fd_flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    for _ in range(_TEMP_CREATE_ATTEMPTS):
        candidate = directory / f"{prefix}{secrets.token_hex(12)}{suffix}"
        handle = create_file(str(candidate))
        if not handle or handle == invalid_handle:
            err = int(get_last_error())
            if err in _FILE_EXISTS_WINERRORS:
                continue
            if err in _NON_NTFS_ACL_WINERRORS:
                fd, tmp_name = fallback_mkstemp()
                return fd, Path(tmp_name), False
            if err == 0:
                raise OSError(f"CreateFileW failed with unknown error on {candidate}")
            raise _win32_os_error(
                err, f"Failed to create private secret temp file {candidate} (error {err})"
            )
        try:
            fd = open_osfhandle(handle, fd_flags)
        except BaseException:
            close_handle(handle)
            raise
        return fd, candidate, True
    raise FileExistsError(errno.EEXIST, "Could not allocate unique secret temp file")


if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI

    class _SidAndAttributes(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Sid", ctypes.c_void_p),
            ("Attributes", wintypes.DWORD),
        ]

    class _TokenUser(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [("User", _SidAndAttributes)]

    class _SecurityAttributes(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    def _win32_get_file_attributes(k32: Any, handle: Any) -> int:
        info = _ByHandleFileInformation()
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(info.dwFileAttributes)

    _ACL_LOCK = threading.Lock()
    _ACL_KERNEL32: Any = None
    _ACL_ADVAPI32: Any = None

    def _win32_acl_libs() -> tuple[Any, Any]:
        global _ACL_KERNEL32, _ACL_ADVAPI32
        if _ACL_KERNEL32 is not None and _ACL_ADVAPI32 is not None:
            return _ACL_KERNEL32, _ACL_ADVAPI32
        with _ACL_LOCK:
            if _ACL_KERNEL32 is None:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
                k32.CreateFileW.argtypes = [
                    wintypes.LPCWSTR,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.POINTER(_SecurityAttributes),
                    wintypes.DWORD,
                    wintypes.DWORD,
                    ctypes.c_void_p,
                ]
                k32.CreateFileW.restype = ctypes.c_void_p
                k32.GetFileInformationByHandle.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(_ByHandleFileInformation),
                ]
                k32.GetFileInformationByHandle.restype = wintypes.BOOL
                k32.LocalFree.argtypes = [ctypes.c_void_p]
                k32.LocalFree.restype = ctypes.c_void_p
                _ACL_KERNEL32 = k32
            if _ACL_ADVAPI32 is None:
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
                _ACL_ADVAPI32 = a32
        return _ACL_KERNEL32, _ACL_ADVAPI32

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

    def _win32_build_private_sd(k32: Any, a32: Any, *, is_dir: bool) -> tuple[Any, Any]:
        sid = _win32_current_user_sid(k32, a32)
        sddl = _build_private_sddl(sid, is_dir=is_dir)
        sd_ptr = ctypes.c_void_p()
        if not a32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(sd_ptr), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        dacl_present = wintypes.BOOL(False)
        dacl_ptr = ctypes.c_void_p()
        dacl_defaulted = wintypes.BOOL(False)
        if not a32.GetSecurityDescriptorDacl(
            sd_ptr,
            ctypes.byref(dacl_present),
            ctypes.byref(dacl_ptr),
            ctypes.byref(dacl_defaulted),
        ):
            err = ctypes.get_last_error()
            k32.LocalFree(sd_ptr)
            raise ctypes.WinError(err)
        try:
            _require_non_null_dacl(bool(dacl_present.value), dacl_ptr.value)
        except BaseException:
            k32.LocalFree(sd_ptr)
            raise
        return sd_ptr, dacl_ptr

    def apply_private_acl_win32(path: Path | None, fd: int | None, *, is_dir: bool) -> None:
        """Apply a protected user+SYSTEM DACL to an open ``fd`` or directory ``path``."""
        k32, a32 = _win32_acl_libs()
        sd_ptr, dacl_ptr = _win32_build_private_sd(k32, a32, is_dir=is_dir)
        invalid = ctypes.c_void_p(-1).value
        try:
            if fd is not None:
                if msvcrt is None:
                    raise OSError(errno.ENOSYS, "msvcrt is unavailable on this platform")
                raw = msvcrt.get_osfhandle(fd)
                if raw in (-1, 0, invalid):
                    raise OSError(errno.EBADF, "Invalid Win32 file handle")
                win32_set_handle_dacl(
                    k32,
                    a32,
                    ctypes.c_void_p(raw),
                    dacl_ptr,
                    dacl_ptr.value,
                    f"fd:{fd}",
                    invalid_handle=invalid,
                    get_last_error=ctypes.get_last_error,
                )
            elif path is not None:
                win32_set_dir_dacl(
                    k32,
                    a32,
                    path,
                    dacl_ptr,
                    dacl_ptr.value,
                    invalid_handle=invalid,
                    get_last_error=ctypes.get_last_error,
                    get_file_attributes=_win32_get_file_attributes,
                )
            else:
                raise ValueError("Either path or fd must be provided")
        finally:
            k32.LocalFree(sd_ptr)

    def create_secret_temp_file_win32(
        directory: Path, prefix: str, suffix: str
    ) -> tuple[int, Path, bool]:
        """Atomically create a secret temp file with protected DACL at creation time."""
        if msvcrt is None:
            raise OSError(errno.ENOSYS, "msvcrt is unavailable on this platform")
        k32, a32 = _win32_acl_libs()
        sd_ptr, _dacl_ptr = _win32_build_private_sd(k32, a32, is_dir=False)
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), sd_ptr.value, False)
        invalid = ctypes.c_void_p(-1).value
        flags = _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT
        try:
            return _create_secret_temp_with_create_file(
                directory,
                prefix,
                suffix,
                create_file=lambda name: k32.CreateFileW(
                    name,
                    _GENERIC_READ | _GENERIC_WRITE,
                    0,
                    ctypes.byref(sa),
                    _CREATE_NEW,
                    flags,
                    None,
                ),
                close_handle=k32.CloseHandle,
                open_osfhandle=msvcrt.open_osfhandle,
                invalid_handle=invalid,
                get_last_error=ctypes.get_last_error,
                fallback_mkstemp=lambda: tempfile.mkstemp(
                    prefix=prefix, suffix=suffix, dir=directory
                ),
            )
        finally:
            k32.LocalFree(sd_ptr)

else:

    def apply_private_acl_win32(path: Path | None, fd: int | None, *, is_dir: bool) -> None:
        del path, fd, is_dir

    def create_secret_temp_file_win32(
        directory: Path, prefix: str, suffix: str
    ) -> tuple[int, Path, bool]:
        fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
        return fd, Path(tmp_name), False
