"""Bounded, float-free, tenant-scoped qualitative cache implementations."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Any, ClassVar, Final

from decision_model.scrubber import ChainedTextScrubber, DefaultTextScrubber
from decision_model.types import TextScrubber

DEFAULT_CACHE_SCHEMA_VERSION: Final[int] = 2
DEFAULT_CACHE_FILENAME: Final[str] = ".decision-model-cache.json"
DEFAULT_CACHE_LOCK_FILENAME: Final[str] = ".decision-model-cache.lock"
DEFAULT_MAX_CACHE_BYTES: Final[int] = 256 * 1024
DEFAULT_NAMESPACE_CAP: Final[int] = 256
DEFAULT_MAX_BUCKETS: Final[int] = 128

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows fallback
    _fcntl = None  # type: ignore[assignment]

if sys.platform == "win32":  # pragma: no cover - Windows LockFileEx
    import ctypes as _ctypes
    import msvcrt as _msvcrt
    from ctypes import wintypes as _wintypes

    _LOCKFILE_EXCLUSIVE_LOCK: Final[int] = 0x00000002
    _ERROR_INVALID_FUNCTION: Final[int] = 1
    _ERROR_LOCK_VIOLATION: Final[int] = 33
    _ERROR_NOT_SUPPORTED: Final[int] = 50
    _NON_NTFS_ACL_WINERRORS: Final[frozenset[int]] = frozenset(
        {_ERROR_INVALID_FUNCTION, _ERROR_NOT_SUPPORTED}
    )
    _TOKEN_QUERY: Final[int] = 0x0008
    _TOKEN_USER: Final[int] = 1
    _SDDL_REVISION_1: Final[int] = 1
    _SE_FILE_OBJECT: Final[int] = 1
    _DACL_SECURITY_INFORMATION: Final[int] = 0x00000004
    _PROTECTED_DACL_SECURITY_INFORMATION: Final[int] = 0x80000000
    _READ_CONTROL: Final[int] = 0x00020000
    _WRITE_DAC: Final[int] = 0x00040000
    _FILE_SHARE_READ: Final[int] = 0x00000001
    _FILE_SHARE_WRITE: Final[int] = 0x00000002
    _FILE_SHARE_DELETE: Final[int] = 0x00000004

    class _OverlappedOffset(_ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Offset", _wintypes.DWORD),
            ("OffsetHigh", _wintypes.DWORD),
        ]

    class _OverlappedUnion(_ctypes.Union):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("s", _OverlappedOffset),
            ("Pointer", _ctypes.c_void_p),
        ]

    class _Overlapped(_ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Internal", _ctypes.c_size_t),
            ("InternalHigh", _ctypes.c_size_t),
            ("u", _OverlappedUnion),
            ("hEvent", _ctypes.c_void_p),
        ]

    class _SidAndAttributes(_ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [
            ("Sid", _ctypes.c_void_p),
            ("Attributes", _wintypes.DWORD),
        ]

    class _TokenUser(_ctypes.Structure):
        _fields_: ClassVar[list[tuple[str, Any]]] = [("User", _SidAndAttributes)]

    _WIN32_LIBS_LOCK = threading.Lock()
    _WIN32_K32: Any = None
    _WIN32_A32: Any = None

    def _win32_libs() -> tuple[Any, Any]:
        global _WIN32_K32, _WIN32_A32
        if _WIN32_K32 is not None and _WIN32_A32 is not None:
            return _WIN32_K32, _WIN32_A32
        with _WIN32_LIBS_LOCK:
            if _WIN32_K32 is None:
                k32 = _ctypes.WinDLL("kernel32", use_last_error=True)
                k32.LockFileEx.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _ctypes.POINTER(_Overlapped),
                ]
                k32.LockFileEx.restype = _wintypes.BOOL
                k32.UnlockFileEx.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _ctypes.POINTER(_Overlapped),
                ]
                k32.UnlockFileEx.restype = _wintypes.BOOL
                k32.GetCurrentProcess.argtypes = []
                k32.GetCurrentProcess.restype = _ctypes.c_void_p
                k32.CloseHandle.argtypes = [_ctypes.c_void_p]
                k32.CloseHandle.restype = _wintypes.BOOL
                k32.ReOpenFile.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                ]
                k32.ReOpenFile.restype = _ctypes.c_void_p
                k32.LocalFree.argtypes = [_ctypes.c_void_p]
                k32.LocalFree.restype = _ctypes.c_void_p
                _WIN32_K32 = k32
            if _WIN32_A32 is None:
                a32 = _ctypes.WinDLL("advapi32", use_last_error=True)
                a32.OpenProcessToken.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _ctypes.POINTER(_ctypes.c_void_p),
                ]
                a32.OpenProcessToken.restype = _wintypes.BOOL
                a32.GetTokenInformation.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _ctypes.POINTER(_wintypes.DWORD),
                ]
                a32.GetTokenInformation.restype = _wintypes.BOOL
                a32.ConvertSidToStringSidW.argtypes = [
                    _ctypes.c_void_p,
                    _ctypes.POINTER(_ctypes.c_void_p),
                ]
                a32.ConvertSidToStringSidW.restype = _wintypes.BOOL
                a32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
                    _wintypes.LPCWSTR,
                    _wintypes.DWORD,
                    _ctypes.POINTER(_ctypes.c_void_p),
                    _ctypes.POINTER(_wintypes.DWORD),
                ]
                a32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = _wintypes.BOOL
                a32.GetSecurityDescriptorDacl.argtypes = [
                    _ctypes.c_void_p,
                    _ctypes.POINTER(_wintypes.BOOL),
                    _ctypes.POINTER(_ctypes.c_void_p),
                    _ctypes.POINTER(_wintypes.BOOL),
                ]
                a32.GetSecurityDescriptorDacl.restype = _wintypes.BOOL
                a32.SetSecurityInfo.argtypes = [
                    _ctypes.c_void_p,
                    _wintypes.DWORD,
                    _wintypes.DWORD,
                    _ctypes.c_void_p,
                    _ctypes.c_void_p,
                    _ctypes.c_void_p,
                    _ctypes.c_void_p,
                ]
                a32.SetSecurityInfo.restype = _wintypes.DWORD
                _WIN32_A32 = a32
        return _WIN32_K32, _WIN32_A32

    def _win32_osfhandle(fd: int) -> _ctypes.c_void_p:
        raw = _msvcrt.get_osfhandle(fd)
        invalid = _ctypes.c_void_p(-1).value
        if raw in (-1, 0, invalid):
            raise OSError(errno.EBADF, "Invalid Win32 file handle")
        return _ctypes.c_void_p(raw)

    def _win32_lock_ex(fd: int) -> None:
        k32, _a32 = _win32_libs()
        handle = _win32_osfhandle(fd)
        overlapped = _Overlapped()
        if not k32.LockFileEx(handle, _LOCKFILE_EXCLUSIVE_LOCK, 0, 1, 0, _ctypes.byref(overlapped)):
            err = _ctypes.get_last_error()
            if err == _ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EAGAIN, _ctypes.FormatError(err), None, err)
            raise _ctypes.WinError(err)

    def _win32_unlock_ex(fd: int) -> None:
        k32, _a32 = _win32_libs()
        handle = _win32_osfhandle(fd)
        overlapped = _Overlapped()
        if not k32.UnlockFileEx(handle, 0, 1, 0, _ctypes.byref(overlapped)):
            raise _ctypes.WinError(_ctypes.get_last_error())

    def _win32_harden_private_fd(fd: int) -> None:
        k32, a32 = _win32_libs()
        token = _ctypes.c_void_p()
        if not a32.OpenProcessToken(k32.GetCurrentProcess(), _TOKEN_QUERY, _ctypes.byref(token)):
            raise _ctypes.WinError(_ctypes.get_last_error())
        try:
            needed = _wintypes.DWORD(0)
            a32.GetTokenInformation(token, _TOKEN_USER, None, 0, _ctypes.byref(needed))
            if needed.value <= 0:
                raise _ctypes.WinError(_ctypes.get_last_error())
            buf = _ctypes.create_string_buffer(needed.value)
            if not a32.GetTokenInformation(token, _TOKEN_USER, buf, needed, _ctypes.byref(needed)):
                raise _ctypes.WinError(_ctypes.get_last_error())
            token_user = _TokenUser.from_buffer(buf)
            sid_ptr = _ctypes.c_void_p()
            if not a32.ConvertSidToStringSidW(token_user.User.Sid, _ctypes.byref(sid_ptr)):
                raise _ctypes.WinError(_ctypes.get_last_error())
            try:
                sid = str(_ctypes.wstring_at(sid_ptr.value))
            finally:
                k32.LocalFree(sid_ptr)
        finally:
            k32.CloseHandle(token)
        sddl = f"D:P(A;;FA;;;{sid})(A;;FA;;;SY)"
        sd_ptr = _ctypes.c_void_p()
        if not a32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, _ctypes.byref(sd_ptr), None
        ):
            raise _ctypes.WinError(_ctypes.get_last_error())
        try:
            dacl_present = _wintypes.BOOL(False)
            dacl_ptr = _ctypes.c_void_p()
            dacl_defaulted = _wintypes.BOOL(False)
            if not a32.GetSecurityDescriptorDacl(
                sd_ptr,
                _ctypes.byref(dacl_present),
                _ctypes.byref(dacl_ptr),
                _ctypes.byref(dacl_defaulted),
            ):
                raise _ctypes.WinError(_ctypes.get_last_error())
            if not dacl_present.value or not dacl_ptr.value:
                raise OSError(errno.EINVAL, "Refusing to apply missing or NULL NTFS DACL")
            orig_handle = _win32_osfhandle(fd)
            access = _READ_CONTROL | _WRITE_DAC
            share = _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE
            reopened = k32.ReOpenFile(orig_handle, access, share, 0)
            invalid = _ctypes.c_void_p(-1).value
            if not reopened or reopened == invalid:
                err = int(_ctypes.get_last_error())
                if err in _NON_NTFS_ACL_WINERRORS:
                    return
                raise _ctypes.WinError(err)
            sec_info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
            try:
                status = int(
                    a32.SetSecurityInfo(
                        reopened, _SE_FILE_OBJECT, sec_info, None, None, dacl_ptr, None
                    )
                )
                if status != 0 and status not in _NON_NTFS_ACL_WINERRORS:
                    raise _ctypes.WinError(status)
            finally:
                k32.CloseHandle(reopened)
        finally:
            k32.LocalFree(sd_ptr)

else:
    _ctypes = None
    _msvcrt = None
    _wintypes = None

    def _win32_lock_ex(fd: int) -> None:
        del fd
        raise RuntimeError("No cross-process file locking mechanism available on this platform")

    def _win32_unlock_ex(fd: int) -> None:
        del fd

    def _win32_harden_private_fd(fd: int) -> None:
        del fd


_REPLACE_BACKOFF_SECONDS: Final[tuple[float, ...]] = (0.02, 0.04, 0.08, 0.12, 0.16)
_RETRYABLE_REPLACE_WINERRORS: Final[frozenset[int]] = frozenset({5, 32, 33})


def _atomic_replace(src: Path, dst: Path) -> None:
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
            if not is_retryable_win or attempt >= len(_REPLACE_BACKOFF_SECONDS):
                raise
            time.sleep(_REPLACE_BACKOFF_SECONDS[attempt])
            attempt += 1


def has_any_float(obj: Any, *, max_depth: int = 32) -> bool:
    """True when ``obj`` contains any Python ``float`` or exceeds ``max_depth``."""
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        current, depth = stack.pop()
        if isinstance(current, float):
            return True
        if isinstance(current, Mapping):
            if depth >= max_depth:
                return True
            for k, v in current.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(current, (list, tuple, set, frozenset)):
            if depth >= max_depth:
                return True
            for item in current:
                stack.append((item, depth + 1))
    return False


def sha256_canonical(obj: object) -> str:
    """Return a SHA-256 hex digest of a canonical sorted-key JSON serialization."""
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def build_composite_cache_key(
    *,
    spec_id: str,
    spec_version: str = "v1",
    criteria_digest: str = "",
    prompt_version: str = "",
    reducer_version: str = "v1",
    provider: str = "",
    model: str = "",
    credential_fp: str = "",
    tenant: str = "default",
    payload_digest: str = "",
    include_sentinel: bool = False,
    sentinel_digest: str = "",
) -> str:
    """Build a versioned composite cache key binding spec, criteria, prompt, reducer, provider, credential, and tenant."""
    payload: dict[str, Any] = {
        "spec_id": spec_id,
        "spec_version": spec_version,
        "criteria_digest": criteria_digest,
        "prompt_version": prompt_version,
        "reducer_version": reducer_version,
        "provider": provider,
        "model": model,
        "credential_fp": credential_fp,
        "tenant": tenant or "default",
        "payload_digest": payload_digest,
    }
    if include_sentinel:
        payload["include_sentinel"] = True
        if sentinel_digest:
            payload["sentinel_digest"] = sentinel_digest
    return sha256_canonical(payload)


def _scrub_entry(value: Any, scrubber: TextScrubber) -> Any:
    if isinstance(value, str):
        return scrubber.scrub(value)
    if isinstance(value, dict):
        return {scrubber.scrub(str(k)): _scrub_entry(v, scrubber) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_entry(item, scrubber) for item in value]
    return value


def _sanitize_for_cache(raw: Mapping[str, Any], scrubber: TextScrubber) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or has_any_float(raw):
        return None
    scrubbed = _scrub_entry(dict(raw), scrubber)
    if has_any_float(scrubbed):
        return None
    try:
        json.dumps(scrubbed, sort_keys=True, ensure_ascii=True)
    except (TypeError, ValueError):
        return None
    return scrubbed if isinstance(scrubbed, dict) else None


class InMemoryCacheStore:
    """Thread-safe bounded LRU ``CacheStore`` enforcing float-free scrubbed values."""

    def __init__(
        self,
        *,
        max_entries_per_namespace: int = DEFAULT_NAMESPACE_CAP,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
        scrubber: TextScrubber | None = None,
    ) -> None:
        self._cap = max(1, int(max_entries_per_namespace))
        self._max_buckets = max(1, int(max_buckets))
        self._scrubber: TextScrubber = (
            ChainedTextScrubber(scrubber) if scrubber is not None else DefaultTextScrubber()
        )
        self._lock = threading.Lock()
        self._buckets: OrderedDict[tuple[str, str], OrderedDict[str, dict[str, Any]]] = (
            OrderedDict()
        )

    def get(
        self,
        namespace: str,
        key: str,
        *,
        tenant: str = "default",
    ) -> dict[str, Any] | None:
        bucket_key = (tenant or "default", namespace)
        with self._lock:
            bucket = self._buckets.get(bucket_key)
            if bucket is None:
                return None
            entry = bucket.get(key)
            if entry is None:
                return None
            self._buckets.move_to_end(bucket_key)
            bucket.move_to_end(key)
            return dict(entry)

    def put_many(
        self,
        items: Sequence[tuple[str, str, Mapping[str, Any]]],
        *,
        tenant: str = "default",
    ) -> None:
        eff_tenant = tenant or "default"
        sanitized: list[tuple[str, str, dict[str, Any]]] = []
        for ns, key, raw in items:
            if not isinstance(ns, str) or not ns or not isinstance(key, str) or not key:
                continue
            cleaned = _sanitize_for_cache(raw, self._scrubber)
            if cleaned is not None:
                sanitized.append((ns, key, cleaned))
        if not sanitized:
            return
        with self._lock:
            for ns, key, entry in sanitized:
                bucket_key = (eff_tenant, ns)
                bucket = self._buckets.get(bucket_key)
                if bucket is None:
                    bucket = OrderedDict()
                    self._buckets[bucket_key] = bucket
                else:
                    self._buckets.move_to_end(bucket_key)
                bucket[key] = entry
                bucket.move_to_end(key)
                while len(bucket) > self._cap:
                    bucket.popitem(last=False)
                while len(self._buckets) > self._max_buckets:
                    self._buckets.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


_OS_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
_WIN32_ALLOWED_HOME_JUNCTION_NAMES: Final[frozenset[str]] = frozenset(
    {"documents", "desktop", "downloads", "appdata"}
)
_ONEDRIVE_ENV_VARS: Final[tuple[str, ...]] = (
    "OneDrive",
    "OneDriveCommercial",
    "OneDriveConsumer",
)


def _is_link(path: Path) -> bool:
    """Return True when ``path`` is a POSIX symlink or a Windows NTFS junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction()) if callable(is_junction) else False


def _win32_norm_str(raw: str) -> str:
    return os.path.normcase(os.path.normpath(raw.replace("/", "\\")))


def _is_allowed_os_link(path: Path) -> bool:
    """Allow only OS-managed ancestor links (macOS root or Windows profile/Known-Folder)."""
    platform_name: str = sys.platform
    if platform_name != "win32":
        return (
            path.is_absolute()
            and path.parent == path.parent.parent
            and path.name in _OS_ROOT_SYMLINK_NAMES
        )
    win_p = PureWindowsPath(str(path).replace("/", "\\"))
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
        folded = win_p.name.casefold()
        if (
            folded in _WIN32_ALLOWED_HOME_JUNCTION_NAMES
            or folded == "onedrive"
            or folded.startswith("onedrive - ")
        ):
            return True
    return False


def _is_safe_regular_dir(directory: Path) -> bool:
    if _is_link(directory):
        return False
    try:
        st = directory.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _has_symlink_ancestor(path: Path) -> bool:
    leaf = Path(path)
    current = leaf
    platform_name: str = sys.platform
    while True:
        is_ancestor = current != leaf
        is_posix_root_link = (
            platform_name != "win32"
            and current.is_absolute()
            and current.parent == current.parent.parent
            and current.name in _OS_ROOT_SYMLINK_NAMES
        )
        try:
            if _is_link(current) and not (
                is_posix_root_link or (is_ancestor and _is_allowed_os_link(current))
            ):
                return True
        except OSError:
            return True
        if current.parent == current:
            return False
        current = current.parent


def _open_dir_fd_nofollow(directory: Path) -> int | None:
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        return None
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        return os.open(directory, flags)
    except OSError:
        return None


@contextmanager
def _cross_process_lock(lock_path: Path) -> Iterator[None]:
    if _has_symlink_ancestor(lock_path):
        raise OSError("Cache lock path cannot traverse symlinks")
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
    )
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = os.open(lock_path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Cache lock path is not a regular file")
        fcntl_mod: Any = _fcntl
        if fcntl_mod is not None:
            fcntl_mod.flock(fd, fcntl_mod.LOCK_EX)
            try:
                yield
            finally:
                with contextlib.suppress(OSError):
                    fcntl_mod.flock(fd, fcntl_mod.LOCK_UN)
        elif sys.platform == "win32" and _ctypes is not None and _msvcrt is not None:
            _win32_harden_private_fd(fd)
            _win32_lock_ex(fd)
            try:
                yield
            finally:
                with contextlib.suppress(OSError):
                    _win32_unlock_ex(fd)
        else:
            raise RuntimeError("No cross-process file locking mechanism available on this platform")
    finally:
        os.close(fd)


class HardenedFileCacheStore:
    """Explicit-root, symlink-safe, float-free, tenant-scoped bounded FIFO (write-order eviction) file cache.

    Evicts oldest-written entries first so ``get()`` never takes a write lock or
    mutates disk. Never silently writes under ``cwd``, ``~``, or ``/tmp``: callers
    must pass an explicit absolute ``root_dir``.
    """

    def __init__(
        self,
        root_dir: Path,
        *,
        filename: str = DEFAULT_CACHE_FILENAME,
        lock_filename: str = DEFAULT_CACHE_LOCK_FILENAME,
        schema_version: int = DEFAULT_CACHE_SCHEMA_VERSION,
        max_bytes: int = DEFAULT_MAX_CACHE_BYTES,
        default_namespace_cap: int = DEFAULT_NAMESPACE_CAP,
        namespace_caps: Mapping[str, int] | None = None,
        scrubber: TextScrubber | None = None,
    ) -> None:
        raw_root: object = root_dir
        if not isinstance(raw_root, (str, os.PathLike)):
            raise TypeError("Cache root directory must be a string or PathLike.")
        root_fspath = os.fspath(raw_root)
        if not isinstance(root_fspath, str):
            raise TypeError("Cache root directory must be a string path.")
        root_dir = Path(root_fspath)
        if not str(root_dir).strip() or not root_dir.is_absolute():
            raise ValueError("HardenedFileCacheStore requires an explicit absolute root_dir")
        if not filename or "/" in filename or "\\" in filename or filename in {".", ".."}:
            raise ValueError("Invalid cache filename")
        if (
            not lock_filename
            or "/" in lock_filename
            or "\\" in lock_filename
            or lock_filename in {".", ".."}
        ):
            raise ValueError("Invalid cache lock filename")
        self._root_dir = root_dir
        self._filename = filename
        self._lock_filename = lock_filename
        self._schema_version = int(schema_version)
        self._max_bytes = max(1024, int(max_bytes))
        self._default_cap = max(1, int(default_namespace_cap))
        self._namespace_caps = {str(k): max(1, int(v)) for k, v in (namespace_caps or {}).items()}
        self._scrubber: TextScrubber = (
            ChainedTextScrubber(scrubber) if scrubber is not None else DefaultTextScrubber()
        )
        self._thread_lock = threading.Lock()
        self._fallback_mem = InMemoryCacheStore(
            max_entries_per_namespace=self._default_cap,
            scrubber=self._scrubber,
        )

    @property
    def root_dir(self) -> Path:
        return self._root_dir

    @property
    def cache_path(self) -> Path:
        return self._root_dir / self._filename

    def _cap_for(self, namespace: str) -> int:
        return self._namespace_caps.get(namespace, self._default_cap)

    def _empty_doc(self) -> dict[str, Any]:
        return {"schema_version": self._schema_version, "tenants": {}}

    def _read_doc_unlocked(self) -> dict[str, Any] | None:
        if not _is_safe_regular_dir(self._root_dir) or _has_symlink_ancestor(self._root_dir):
            return None
        dir_fd = _open_dir_fd_nofollow(self._root_dir)
        fd: int | None = None
        lstat_st: os.stat_result | None = None
        try:
            if dir_fd is not None:
                try:
                    fd = os.open(
                        self._filename,
                        os.O_RDONLY
                        | os.O_NOFOLLOW
                        | getattr(os, "O_CLOEXEC", 0)
                        | getattr(os, "O_BINARY", 0)
                        | getattr(os, "O_NOINHERIT", 0),
                        dir_fd=dir_fd,
                    )
                except OSError:
                    return None
            else:
                path = self.cache_path
                if _is_link(path):
                    return None
                try:
                    lstat_st = path.lstat()
                except OSError:
                    return None
                if stat.S_ISLNK(lstat_st.st_mode) or not stat.S_ISREG(lstat_st.st_mode):
                    return None
                flags = (
                    os.O_RDONLY
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_BINARY", 0)
                    | getattr(os, "O_NOINHERIT", 0)
                )
                try:
                    fd = os.open(path, flags)
                except OSError:
                    return None
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size <= 0 or fst.st_size > self._max_bytes:
                return None
            if lstat_st is not None and not os.path.samestat(lstat_st, fst):
                return None
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(fd, 8192)
                if not chunk:
                    break
                total += len(chunk)
                if total > self._max_bytes:
                    return None
                chunks.append(chunk)
            raw_bytes = b"".join(chunks)
        except OSError:
            return None
        finally:
            if fd is not None:
                os.close(fd)
            if dir_fd is not None:
                os.close(dir_fd)
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if (
            not isinstance(payload, dict)
            or has_any_float(payload)
            or payload.get("schema_version") != self._schema_version
        ):
            return None
        tenants = payload.get("tenants")
        if not isinstance(tenants, dict):
            return None
        for tenant_name, ns_map in tenants.items():
            if not isinstance(tenant_name, str) or not isinstance(ns_map, dict):
                return None
            for ns_name, ns_obj in ns_map.items():
                if not isinstance(ns_name, str) or not isinstance(ns_obj, dict):
                    return None
                entries = ns_obj.get("entries")
                order = ns_obj.get("order")
                if not isinstance(entries, dict) or not isinstance(order, list):
                    return None
                if not all(isinstance(k, str) and isinstance(v, dict) for k, v in entries.items()):
                    return None
                if not all(isinstance(k, str) for k in order):
                    return None
        return payload

    def _fit_and_encode(self, doc: dict[str, Any]) -> str | None:
        tenants: dict[str, Any] = doc.setdefault("tenants", {})
        for tenant_name, ns_map in list(tenants.items()):
            if not isinstance(ns_map, dict):
                tenants.pop(tenant_name, None)
                continue
            for ns_name, ns_obj in list(ns_map.items()):
                if not isinstance(ns_obj, dict):
                    ns_map.pop(ns_name, None)
                    continue
                entries = ns_obj.get("entries")
                order = ns_obj.get("order")
                if not isinstance(entries, dict) or not isinstance(order, list):
                    ns_map.pop(ns_name, None)
                    continue
                seen: set[str] = set()
                clean_order: list[str] = []
                for key in order:
                    if isinstance(key, str) and key in entries and key not in seen:
                        seen.add(key)
                        clean_order.append(key)
                clean_entries = {k: entries[k] for k in clean_order}
                cap = self._cap_for(ns_name)
                while len(clean_order) > cap:
                    evicted = clean_order.pop(0)
                    clean_entries.pop(evicted, None)
                ns_map[ns_name] = {"entries": clean_entries, "order": clean_order}

        def _encode() -> str:
            return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

        encoded = _encode()
        while len(encoded.encode("utf-8")) > self._max_bytes:
            victim: tuple[int, str, str] | None = None
            for tenant_name, ns_map in tenants.items():
                for ns_name, ns_obj in ns_map.items():
                    order = ns_obj.get("order", [])
                    if order:
                        cand = (len(order), tenant_name, ns_name)
                        if victim is None or cand > victim:
                            victim = cand
            if victim is None:
                return None
            _count, v_tenant, v_ns = victim
            ns_obj = tenants[v_tenant][v_ns]
            evicted_key = ns_obj["order"].pop(0)
            ns_obj["entries"].pop(evicted_key, None)
            encoded = _encode()
        return encoded

    def _atomic_write_unlocked(self, payload_text: str) -> None:
        encoded = payload_text.encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._root_dir),
            prefix=f".{self._filename}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            if sys.platform == "win32":
                _win32_harden_private_fd(fd)
            else:
                fchmod = getattr(os, "fchmod", None)
                if fchmod is not None:
                    try:
                        fchmod(fd, 0o600)
                    except AttributeError:
                        pass
            view = memoryview(encoded)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise OSError("Short write to cache temp file")
                written += n
            os.fsync(fd)
            os.close(fd)
            fd = -1
            if not _is_safe_regular_dir(self._root_dir):
                raise OSError("Cache directory became unsafe")
            if _is_link(self.cache_path):
                raise OSError("Cache path is not a regular file")
            try:
                st = self.cache_path.lstat()
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    raise OSError("Cache path is not a regular file")
            except FileNotFoundError:
                pass
            _atomic_replace(tmp_path, self.cache_path)
            with contextlib.suppress(AttributeError, OSError):
                os.chmod(self.cache_path, 0o600)
        except Exception:
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise

    def get(
        self,
        namespace: str,
        key: str,
        *,
        tenant: str = "default",
    ) -> dict[str, Any] | None:
        eff_tenant = tenant or "default"
        mem_hit = self._fallback_mem.get(namespace, key, tenant=eff_tenant)
        if mem_hit is not None:
            return mem_hit
        with self._thread_lock:
            doc = self._read_doc_unlocked()
        if doc is None:
            return None
        tenants = doc.get("tenants")
        if not isinstance(tenants, dict):
            return None
        ns_map = tenants.get(eff_tenant)
        if not isinstance(ns_map, dict):
            return None
        ns_obj = ns_map.get(namespace)
        if not isinstance(ns_obj, dict):
            return None
        entries = ns_obj.get("entries")
        if not isinstance(entries, dict):
            return None
        entry = entries.get(key)
        return dict(entry) if isinstance(entry, dict) else None

    def put_many(
        self,
        items: Sequence[tuple[str, str, Mapping[str, Any]]],
        *,
        tenant: str = "default",
    ) -> None:
        eff_tenant = tenant or "default"
        sanitized: list[tuple[str, str, dict[str, Any]]] = []
        for ns, key, raw in items:
            if not isinstance(ns, str) or not ns or not isinstance(key, str) or not key:
                continue
            cleaned = _sanitize_for_cache(raw, self._scrubber)
            if cleaned is not None:
                sanitized.append((ns, key, cleaned))
        if not sanitized:
            return

        if not _is_safe_regular_dir(self._root_dir) or _has_symlink_ancestor(self._root_dir):
            self._fallback_mem.put_many(sanitized, tenant=eff_tenant)
            return

        lock_path = self._root_dir / self._lock_filename
        for candidate in (self.cache_path, lock_path):
            try:
                st = candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                self._fallback_mem.put_many(sanitized, tenant=eff_tenant)
                return
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                self._fallback_mem.put_many(sanitized, tenant=eff_tenant)
                return

        try:
            with self._thread_lock, _cross_process_lock(lock_path):
                doc = self._read_doc_unlocked() or self._empty_doc()
                tenants = doc.get("tenants")
                if not isinstance(tenants, dict):
                    tenants = {}
                    doc["tenants"] = tenants
                ns_map = tenants.get(eff_tenant)
                if not isinstance(ns_map, dict):
                    ns_map = {}
                    tenants[eff_tenant] = ns_map
                for ns, key, entry in sanitized:
                    ns_obj = ns_map.get(ns)
                    if not isinstance(ns_obj, dict):
                        ns_obj = {"entries": {}, "order": []}
                        ns_map[ns] = ns_obj
                    entries = ns_obj.get("entries")
                    if not isinstance(entries, dict):
                        entries = {}
                        ns_obj["entries"] = entries
                    order = ns_obj.get("order")
                    if not isinstance(order, list):
                        order = []
                    entries[key] = entry
                    order = [k for k in order if isinstance(k, str) and k != key and k in entries]
                    order.append(key)
                    ns_obj["order"] = order
                payload_text = self._fit_and_encode(doc)
                if payload_text is None:
                    self._fallback_mem.put_many(sanitized, tenant=eff_tenant)
                    return
                self._atomic_write_unlocked(payload_text)
        except (OSError, RuntimeError):
            self._fallback_mem.put_many(sanitized, tenant=eff_tenant)

    def clear(self) -> None:
        self._fallback_mem.clear()
        with self._thread_lock:
            if _is_safe_regular_dir(self._root_dir) and not _has_symlink_ancestor(self._root_dir):
                with contextlib.suppress(OSError):
                    st = self.cache_path.lstat()
                    if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                        self.cache_path.unlink()
