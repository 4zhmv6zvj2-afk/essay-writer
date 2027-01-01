"""Cross-platform durability, locking, ACL, O_BINARY, replace-retry, and link-fallback tests.

Runs on both POSIX and Windows (no ``pytest.importorskip("fcntl")``). On real
Windows NTFS runners, verifies actual DACL read-back via PowerShell ``Get-Acl``
and real Win32 ``LockFileEx`` contention across child processes.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from decision_model.cache import HardenedFileCacheStore
from essay_writer.diagnostics import incident, log_io
from essay_writer.workspace import durable, setup_store, windows_acl

_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "src"


def _run_python(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_SRC)
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=_REPO,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def test_file_lock_is_exclusive_across_processes(tmp_path: Path) -> None:
    """Real cross-process lock contention using LockFileEx on Windows and flock on POSIX."""
    lock_path = tmp_path / "exclusive.lock"
    child = """
import sys
from pathlib import Path
from essay_writer.workspace import durable

lock_path = Path(sys.argv[1])
fd = durable.os.open(
    lock_path,
    durable.os.O_RDWR
    | durable.os.O_CREAT
    | getattr(durable.os, "O_BINARY", 0)
    | getattr(durable.os, "O_NOINHERIT", 0),
    0o600,
)
try:
    try:
        durable.try_flock_nonblocking(fd)
    except BlockingIOError:
        sys.exit(0)
    else:
        durable.unlock_fd(fd)
        sys.exit(2)
finally:
    durable.os.close(fd)
"""
    with durable.file_lock(lock_path, allow_host_config=True, file_mode=0o600):
        assert lock_path.is_file()
        blocked = _run_python(child, str(lock_path))
        assert blocked.returncode == 0, f"stderr={blocked.stderr!r} stdout={blocked.stdout!r}"
    released = _run_python(child, str(lock_path))
    assert released.returncode == 2, f"stderr={released.stderr!r} stdout={released.stdout!r}"


def test_lock_key_normalizes_case_and_reenters_on_same_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``_lock_key`` uses ``os.path.normcase`` so case variants re-enter cleanly."""
    seen: list[str] = []

    def _fake_normcase(value: str) -> str:
        seen.append(value)
        return value.lower()

    monkeypatch.setattr(durable.os.path, "normcase", _fake_normcase)
    target_lower = tmp_path / "case.lock"
    target_upper = tmp_path / "CASE.LOCK"
    assert durable._lock_key(target_lower) == durable._lock_key(target_upper)
    assert seen

    from helpers import is_lock_held

    with durable.file_lock(target_lower, allow_host_config=True):
        assert is_lock_held(target_upper)
        with durable.file_lock(target_upper, allow_host_config=True):
            assert is_lock_held(target_lower)
    assert not is_lock_held(target_lower)


def test_binary_round_trip_preserves_crlf_and_ctrl_z(tmp_path: Path) -> None:
    """Raw file reads/writes preserve CRLF and 0x1A (Ctrl-Z) bytes verbatim."""
    payload = b"header\r\nmiddle\x1atrailer\r\n\x00\xffend"
    target = tmp_path / "binary.dat"
    durable.replace_bytes(target, payload, host_config=True)
    assert target.read_bytes() == payload

    secret_target = tmp_path / "secret.bin"
    durable.replace_secret_bytes(secret_target, payload)
    assert secret_target.read_bytes() == payload

    # Verify raw os.open with O_BINARY flag reads the exact bytes back.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags)
    try:
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 16)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(fd)
    assert b"".join(chunks) == payload


def test_atomic_replace_retries_transient_sharing_violations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bounded backoff retries transient Windows PermissionError / sharing violations."""
    src = tmp_path / "src.tmp"
    dst = tmp_path / "dst.txt"
    src.write_bytes(b"new-bytes")
    dst.write_bytes(b"old-bytes")

    attempts = 0
    sleeps: list[float] = []
    real_replace = os.replace

    def _flaky_replace(a: os.PathLike[str] | str, b: os.PathLike[str] | str) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise PermissionError(errno.EACCES, "sharing violation")
        real_replace(a, b)

    monkeypatch.setattr(durable.sys, "platform", "win32")
    monkeypatch.setattr(durable.os, "replace", _flaky_replace)
    monkeypatch.setattr(durable.time, "sleep", lambda secs: sleeps.append(secs))

    durable.atomic_replace(src, dst)
    assert attempts == 4
    assert len(sleeps) == 3
    assert dst.read_bytes() == b"new-bytes"


def test_atomic_replace_persistent_docx_lock_mentions_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Persistent lock on a ``.docx`` (case-insensitive) tells the user to close Microsoft Word."""
    src = tmp_path / "draft.tmp"
    dst = tmp_path / "Essay.DOCX"
    src.write_bytes(b"docx")
    dst.write_bytes(b"locked")

    def _always_locked(_a: os.PathLike[str] | str, _b: os.PathLike[str] | str) -> None:
        raise PermissionError(errno.EACCES, "locked by Word")

    monkeypatch.setattr(durable.sys, "platform", "win32")
    monkeypatch.setattr(durable.os, "replace", _always_locked)
    monkeypatch.setattr(durable.time, "sleep", lambda _secs: None)

    with pytest.raises(PermissionError, match=r"Microsoft Word"):
        durable.atomic_replace(src, dst, retries=3)


def test_sequence_restore_db_bytes_sharing_violation_message(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Persistent PermissionError on restore_db_bytes raises a clear reader/window OSError."""
    from essay_writer.store.sequence_db import SequenceStore

    store = SequenceStore("MOD1004AA")
    store.initialize()
    snapshot = store.read_db_bytes()
    assert snapshot is not None

    def _locked_replace(_path: Path, _data: bytes) -> None:
        raise PermissionError(errno.EACCES, "sharing violation")

    monkeypatch.setattr("essay_writer.store.sequence_db.replace_bytes", _locked_replace)
    with pytest.raises(OSError, match=r"open in another reader or window"):
        store.restore_db_bytes(snapshot)


def test_camp_cite_os_link_non_ntfs_fallback_preserves_no_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unsupported ``os.link`` falls back to O_CREAT|O_EXCL without overwriting existing files."""
    from camp_cite import _docx_security

    class _Refusal(Exception):
        def __init__(self, code: str, message: str, next_step: str = "") -> None:
            super().__init__(message)
            self.code = code
            self.next_step = next_step

    def _unsupported_link(_src: Any, _dst: Any) -> None:
        err = OSError(errno.ENOTSUP, "hard links not supported on this volume")
        raise err

    monkeypatch.setattr(_docx_security.os, "link", _unsupported_link)

    dest = tmp_path / "out.docx"
    _docx_security.write_bytes_atomic(dest, b"first", overwrite=False, refusal_cls=_Refusal)
    assert dest.read_bytes() == b"first"

    with pytest.raises(_Refusal) as exc_info:
        _docx_security.write_bytes_atomic(dest, b"second", overwrite=False, refusal_cls=_Refusal)
    assert exc_info.value.code == "file-exists"
    assert dest.read_bytes() == b"first"


def test_tool_camp_cite_os_link_non_ntfs_fallback_allocates_unique_name(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``_finalize_auto_convert_output`` handles non-NTFS ``os.link`` without overwriting."""
    from essay_writer.mcp import tool_camp_cite

    def _unsupported_link(_src: Any, _dst: Any) -> None:
        raise OSError(errno.EOPNOTSUPP, "not supported")

    monkeypatch.setattr(tool_camp_cite.os, "link", _unsupported_link)
    (workspace / "camp-cite").mkdir(parents=True, exist_ok=True)

    staging1 = workspace / "stage1.docx"
    staging1.write_bytes(b"one")
    out1 = tool_camp_cite._finalize_auto_convert_output(
        staging1, stem="paper", target_style_id="apa7", review_copy=False
    )
    assert out1.read_bytes() == b"one"
    assert not staging1.exists()

    staging2 = workspace / "stage2.docx"
    staging2.write_bytes(b"two")
    out2 = tool_camp_cite._finalize_auto_convert_output(
        staging2, stem="paper", target_style_id="apa7", review_copy=False
    )
    assert out2 != out1
    assert out1.read_bytes() == b"one"
    assert out2.read_bytes() == b"two"
    assert not staging2.exists()


def test_win32_acl_status_ignores_non_ntfs_and_raises_unexpected() -> None:
    """ERROR_INVALID_FUNCTION (1) and ERROR_NOT_SUPPORTED (50) are ignored; others raise OSError."""
    windows_acl.check_win32_acl_status(0, "ok")
    windows_acl.check_win32_acl_status(1, "fat32")
    windows_acl.check_win32_acl_status(50, "exfat")
    with pytest.raises(OSError):
        windows_acl.check_win32_acl_status(5, "access-denied")


def test_safe_fchmod_and_write_private_zip_survive_missing_fchmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing ``os.fchmod`` (Windows) never aborts ``write_private_zip`` or ``append_private_bytes``."""
    monkeypatch.delattr(durable.os, "fchmod", raising=False)
    monkeypatch.delattr(incident.os, "fchmod", raising=False)
    monkeypatch.delattr(log_io.os, "fchmod", raising=False)

    zip_dest = tmp_path / "support.zip"
    incident.write_private_zip(zip_dest, [("manifest.json", b"{}\n")])
    assert zip_dest.is_file()

    log_file = tmp_path / "incident.jsonl"
    log_io.append_private_bytes(log_file, b'{"ok":true}\n')
    assert log_file.read_bytes() == b'{"ok":true}\n'

    op_file = tmp_path / "ml-events.jsonl"
    log_io.append_private_bytes(op_file, b'{"ok":true}\n')
    assert op_file.read_text(encoding="utf-8") == '{"ok":true}\n'


def test_decision_model_cache_survives_missing_fchmod_and_round_trips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``HardenedFileCacheStore`` writes and reads cleanly without ``os.fchmod``."""
    monkeypatch.delattr(os, "fchmod", raising=False)
    store = HardenedFileCacheStore(tmp_path)
    store.put_many([("plan", "k1", {"verdict": "supported"})], tenant="t1")
    assert store.get("plan", "k1", tenant="t1") == {"verdict": "supported"}


def test_decision_model_cache_cross_process_lock_is_exclusive(tmp_path: Path) -> None:
    """``decision_model.cache._cross_process_lock`` blocks a contending child process."""
    lock_path = tmp_path / ".decision-model-cache.lock"
    child = """
import sys
from pathlib import Path
from decision_model import cache

with cache._cross_process_lock(Path(sys.argv[1])):
    sys.exit(2)
"""
    from decision_model import cache

    entered = threading.Event()
    done = threading.Event()
    child_results: list[subprocess.CompletedProcess[str]] = []

    def _holder() -> None:
        with cache._cross_process_lock(lock_path):
            entered.set()
            done.wait(timeout=10)

    t = threading.Thread(target=_holder)
    t.start()
    assert entered.wait(timeout=5)
    t_start = time.monotonic()

    def _waiter() -> None:
        child_results.append(_run_python(child, str(lock_path)))

    w = threading.Thread(target=_waiter)
    w.start()
    try:
        time.sleep(0.55)
        # Child must still be blocked while parent holds the lock.
        early = child_results[0] if child_results else None
        assert w.is_alive(), (
            f"child waiter exited early: rc={early.returncode if early else None} "
            f"stdout={early.stdout if early else ''!r} stderr={early.stderr if early else ''!r}"
        )
    finally:
        done.set()
        t.join(timeout=5)
        w.join(timeout=10)
    assert time.monotonic() - t_start >= 0.5
    assert len(child_results) == 1
    proc = child_results[0]
    assert proc.returncode == 2, (
        f"unexpected child rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )


def _win32_acl_report(path: Path) -> dict[str, Any]:
    ps = (
        "$ErrorActionPreference = 'Stop'; "
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "$target = $env:ACL_TARGET_PATH; "
        "if ([string]::IsNullOrWhiteSpace($target)) { throw 'ACL_TARGET_PATH is empty' }; "
        "if ([System.IO.Directory]::Exists($target)) { "
        "  $acl = [System.IO.Directory]::GetAccessControl($target); "
        "} elseif ([System.IO.File]::Exists($target)) { "
        "  $acl = [System.IO.File]::GetAccessControl($target); "
        "} else { "
        "  throw ('Path does not exist: ' + $target); "
        "}; "
        "$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
        "$rawRules = $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]); "
        "$rules = @($rawRules | ForEach-Object { "
        "  [PSCustomObject]@{ "
        "    Sid = $_.IdentityReference.Value; "
        "    Rights = $_.FileSystemRights.ToString(); "
        "    Type = $_.AccessControlType.ToString(); "
        "    IsInherited = [bool]$_.IsInherited "
        "  } "
        "}); "
        "[PSCustomObject]@{ "
        "  CurrentUserSid = $me; "
        "  AreAccessRulesProtected = [bool]$acl.AreAccessRulesProtected; "
        "  Sddl = $acl.GetSecurityDescriptorSddlForm("
        "    [System.Security.AccessControl.AccessControlSections]::Access"
        "  ); "
        "  Rules = $rules "
        "} | ConvertTo-Json -Depth 4 -Compress"
    )
    env = {k: v for k, v in os.environ.items() if k.casefold() != "psmodulepath"}
    env["ACL_TARGET_PATH"] = str(path)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0 and not proc.stderr.strip(), (
        f"ACL check failed for {path.name} ({path}) "
        f"(rc={proc.returncode}): stderr={proc.stderr!r} stdout={proc.stdout!r}"
    )
    return json.loads(proc.stdout)


@pytest.mark.skipif(sys.platform != "win32", reason="Real NTFS DACL check runs on Windows")
def test_windows_ntfs_private_dacls_allow_only_current_user_and_system(
    workspace: Path,
) -> None:
    """Private files, ``.essay-writer``, and decision cache have protected user+SYSTEM DACLs."""
    setup_dir = workspace / ".essay-writer"
    setup_store.ensure_setup_dir(setup_dir)
    secret_path = setup_dir / "setup.secrets.json"
    durable.replace_secret_text(secret_path, '{"TEST_KEY":"secret"}\n')
    incident_path = setup_dir / "incident.jsonl"
    log_io.append_private_bytes(incident_path, b'{"code":"test"}\n')
    zip_path = setup_dir / "support.zip"
    incident.write_private_zip(zip_path, [("manifest.json", b"{}\n")])
    cache_store = HardenedFileCacheStore(setup_dir)
    cache_store.put_many([("plan", "k1", {"verdict": "supported"})], tenant="t1")
    cache_lock = setup_dir / ".decision-model-cache.lock"

    system_sid = "S-1-5-18"
    for target in (
        setup_dir,
        secret_path,
        incident_path,
        zip_path,
        cache_store.cache_path,
        cache_lock,
    ):
        assert target.exists(), f"Missing expected private target {target.name} ({target})"
        report = _win32_acl_report(target)
        assert report["AreAccessRulesProtected"] is True, f"{target.name}: {report}"
        allowed = {report["CurrentUserSid"], system_sid}
        rules = report["Rules"]
        assert rules, f"{target.name}: {report}"
        for rule in rules:
            assert rule["IsInherited"] is False, f"{target.name}: {rule}"
            assert rule["Sid"] in allowed, f"{target.name}: {rule}"
            assert rule["Type"] == "Allow", f"{target.name}: {rule}"


def test_win32_set_handle_dacl_uses_reopen_write_dac_and_refuses_null_dacl() -> None:
    """``win32_set_handle_dacl`` reopens with ``WRITE_DAC`` and refuses NULL DACLs."""
    calls: list[tuple[str, Any]] = []

    class _FakeKernel32:
        def ReOpenFile(self, orig: Any, access: int, share: int, flags: int) -> int:
            calls.append(("ReOpenFile", (orig, access, share, flags)))
            return 99

        def CloseHandle(self, handle: Any) -> int:
            calls.append(("CloseHandle", handle))
            return 1

    class _FakeAdvapi32:
        def SetSecurityInfo(
            self,
            handle: Any,
            obj_type: int,
            sec_info: int,
            owner: Any,
            group: Any,
            dacl: Any,
            sacl: Any,
        ) -> int:
            calls.append(("SetSecurityInfo", (handle, obj_type, sec_info, dacl)))
            return 0

    windows_acl.win32_set_handle_dacl(
        _FakeKernel32(),
        _FakeAdvapi32(),
        42,
        object(),
        1234,
        "fd:42",
        invalid_handle=-1,
        get_last_error=lambda: 0,
    )
    assert calls[0][0] == "ReOpenFile"
    assert calls[0][1][1] & windows_acl.WRITE_DAC
    assert calls[1][0] == "SetSecurityInfo"
    assert calls[1][1][0] == 99
    assert calls[2] == ("CloseHandle", 99)

    with pytest.raises(OSError, match="NULL"):
        windows_acl.win32_set_handle_dacl(
            _FakeKernel32(),
            _FakeAdvapi32(),
            42,
            None,
            0,
            "fd:42",
            invalid_handle=-1,
            get_last_error=lambda: 0,
        )

    # Non-NTFS error from ReOpenFile is ignored; unexpected error raises OSError.
    class _NonNtfsKernel32:
        def ReOpenFile(self, *_args: Any) -> int:
            return -1

        def CloseHandle(self, _handle: Any) -> int:
            raise AssertionError("must not close invalid handle")

    windows_acl.win32_set_handle_dacl(
        _NonNtfsKernel32(),
        _FakeAdvapi32(),
        42,
        object(),
        1234,
        "fat32",
        invalid_handle=-1,
        get_last_error=lambda: 50,
    )
    with pytest.raises(OSError):
        windows_acl.win32_set_handle_dacl(
            _NonNtfsKernel32(),
            _FakeAdvapi32(),
            42,
            object(),
            1234,
            "denied",
            invalid_handle=-1,
            get_last_error=lambda: 5,
        )


def test_harden_private_fd_fails_closed_on_posix_fchmod_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POSIX ``harden_private_fd`` propagates ``OSError`` instead of silently ignoring it."""
    monkeypatch.setattr(durable, "_win32_locking_available", lambda: False)

    def _boom(_fd: int, _mode: int) -> None:
        raise OSError(errno.EPERM, "operation not permitted")

    monkeypatch.setattr(durable.os, "fchmod", _boom)
    with pytest.raises(OSError, match="operation not permitted"):
        durable.harden_private_fd(3, 0o600)


def test_durable_imports_on_win32_when_msvcrt_is_none() -> None:
    """``durable.py`` imports cleanly even when ``sys.platform == 'win32'`` and ``msvcrt`` is None."""
    code = """
import sys
import tempfile  # preload stdlib before spoofing sys.platform on POSIX
import shutil  # noqa: F401
sys.platform = "win32"
sys.modules["msvcrt"] = None
from essay_writer.workspace import durable
assert durable.msvcrt is None
print("ok")
"""
    res = _run_python(code)
    assert res.returncode == 0, f"stdout={res.stdout!r} stderr={res.stderr!r}"
    assert res.stdout.strip() == "ok"


def test_decision_model_cache_calls_win32_acl_helper_before_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On ``win32``, ``HardenedFileCacheStore`` calls ``_win32_harden_private_fd`` before writing."""
    from decision_model import cache

    hardened: list[int] = []
    monkeypatch.setattr(cache.sys, "platform", "win32")
    monkeypatch.setattr(cache, "_win32_harden_private_fd", lambda fd: hardened.append(fd))
    store = HardenedFileCacheStore(tmp_path)
    store._atomic_write_unlocked('{"schema_version":2,"tenants":{}}\n')
    assert len(hardened) == 1
    assert store.cache_path.is_file()


def test_win32_reopen_file_zero_last_error_raises() -> None:
    """NULL/invalid ``ReOpenFile`` handle with ``err == 0`` raises instead of succeeding."""

    class _ZeroErrKernel32:
        def ReOpenFile(self, *_args: Any) -> int:
            return 0

        def CloseHandle(self, _handle: Any) -> int:
            raise AssertionError("must not close NULL handle")

    class _UnusedAdvapi32:
        def SetSecurityInfo(self, *_args: Any) -> int:
            raise AssertionError("must not call SetSecurityInfo")

    with pytest.raises(OSError, match="unknown error"):
        windows_acl.win32_set_handle_dacl(
            _ZeroErrKernel32(),
            _UnusedAdvapi32(),
            42,
            object(),
            1234,
            "fd:42",
            invalid_handle=-1,
            get_last_error=lambda: 0,
        )


def test_safe_source_record_stem_is_windows_safe_and_collision_free() -> None:
    """Source record stems never contain Windows-illegal chars and avoid collisions."""
    from essay_writer.research import sources

    colon_stem = sources.safe_source_record_stem("doi:10.1000/repair-sync")
    underscore_stem = sources.safe_source_record_stem("doi_10.1000_repair-sync")
    assert colon_stem is not None
    assert underscore_stem is not None
    assert not any(ch in colon_stem for ch in '<>:"/\\|?*')
    assert colon_stem != underscore_stem

    # Trailing dot/space triggers stripping + collision-free digest.
    dot_stem = sources.safe_source_record_stem("paper.")
    plain_stem = sources.safe_source_record_stem("paper")
    assert dot_stem is not None and not dot_stem.endswith((".", " "))
    assert dot_stem != plain_stem


@pytest.mark.skipif(sys.platform == "win32", reason="Legacy colon filenames cannot exist on NTFS")
def test_load_source_record_posix_legacy_fallback(workspace: Path) -> None:
    """On POSIX, ``_load_source_record`` still reads legacy colon-named records."""
    from helpers import open_sequence

    from essay_writer.research import saved_sources, sources
    from essay_writer.workspace.paths import work_dir

    seq = open_sequence("SYN4099AA")
    source_id = "doi:10.1000/legacy-fallback"
    legacy_stem = sources.legacy_source_record_stem(source_id)
    assert legacy_stem is not None
    assert ":" in legacy_stem
    legacy_path = work_dir(seq) / "output" / "source-records" / f"{legacy_stem}.record.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(
        json.dumps({"source_id": source_id, "author": "Legacy"}), encoding="utf-8"
    )

    loaded = saved_sources._load_source_record(seq, source_id)
    assert loaded == {"source_id": source_id, "author": "Legacy"}


def test_tracked_paths_are_windows_safe() -> None:
    """Every tracked git path is valid and case-unique on Windows NTFS."""
    if not (_REPO / ".git").exists():
        pytest.skip("Not a git checkout")
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=_REPO,
        check=True,
        capture_output=True,
    )
    raw_paths = [p.decode("utf-8") for p in proc.stdout.split(b"\x00") if p]
    assert raw_paths

    illegal = set('<>:"|?*')
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    violations: list[str] = []
    seen_casefold: dict[str, str] = {}
    for rel in raw_paths:
        folded = rel.casefold()
        if folded in seen_casefold and seen_casefold[folded] != rel:
            violations.append(f"casefold collision: {seen_casefold[folded]} vs {rel}")
        seen_casefold[folded] = rel
        for part in rel.split("/"):
            if any(ch in illegal for ch in part):
                violations.append(f"illegal Windows char in {rel!r}")
            if part.endswith((".", " ")):
                violations.append(f"trailing dot/space in {rel!r}")
            stem = part.split(".", 1)[0].upper()
            if stem in reserved:
                violations.append(f"DOS reserved stem {stem} in {rel!r}")
    assert violations == [], "\n".join(violations)
