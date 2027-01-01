"""Regression tests for pre-confinement lexical path guards and private file handling."""

from __future__ import annotations

import os
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence, write_standard_pdf

from essay_writer.engine import compiler, compiler_paths, roll_forward
from essay_writer.install import mac_handoff, setup
from essay_writer.mcp import intake_upload
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace import lexical_guards, sequence_handoff, vnext_projects

BAD_LEXICAL_PATHS = (
    r"\\example\share\a.docx",
    "//example/share/a.docx",
    r"\\?\UNC\example\share\a.docx",
    r"\\.\C:\Windows\foo",
    "/etc/passwd",
    "/System/Library/CoreServices/foo",
    r"C:\Windows\System32\config\SAM",
)


def _trap_fs_io(monkeypatch: pytest.MonkeyPatch, target_substring: str) -> list[str]:
    """Fail immediately if stat/lstat/resolve/open touches a path matching target_substring."""
    hits: list[str] = []
    needle = target_substring.replace("\\", "/").casefold()
    real_resolve = Path.resolve
    real_lstat = Path.lstat
    real_stat = Path.stat
    real_is_symlink = Path.is_symlink
    real_is_file = Path.is_file
    real_os_open = os.open

    def _matches(raw: object) -> bool:
        text = os.fsdecode(raw) if isinstance(raw, (str, bytes, os.PathLike)) else str(raw)
        return needle in text.replace("\\", "/").casefold()

    def _wrap_path(name: str, real: Any) -> Any:
        def _checked(self: Path, *args: Any, **kwargs: Any) -> Any:
            if _matches(self):
                hits.append(f"{name}:{self}")
                raise AssertionError(f"Unexpected filesystem {name} before lexical refusal: {self}")
            return real(self, *args, **kwargs)

        return _checked

    def _checked_open(path: Any, *args: Any, **kwargs: Any) -> int:
        if _matches(path):
            hits.append(f"os.open:{path}")
            raise AssertionError(f"Unexpected os.open before lexical refusal: {path}")
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", _wrap_path("resolve", real_resolve))
    monkeypatch.setattr(Path, "lstat", _wrap_path("lstat", real_lstat))
    monkeypatch.setattr(Path, "stat", _wrap_path("stat", real_stat))
    monkeypatch.setattr(Path, "is_symlink", _wrap_path("is_symlink", real_is_symlink))
    monkeypatch.setattr(Path, "is_file", _wrap_path("is_file", real_is_file))
    monkeypatch.setattr(os, "open", _checked_open)
    return hits


@pytest.mark.parametrize(
    "bad_path",
    [
        *BAD_LEXICAL_PATHS,
        r"\\example\share\a.zip",
        "//example/share/a.zip",
        r"\\?\UNC\example\share\a.zip",
        r"\\.\C:\Windows\foo.zip",
        "/etc/passwd.zip",
        "/System/Library/CoreServices/foo.zip",
        r"C:\Windows\System32\config\a.zip",
    ],
)
def test_sequence_handoff_inspect_refuses_lexical_bad_paths_without_io(
    monkeypatch: pytest.MonkeyPatch, bad_path: str
) -> None:
    hits = _trap_fs_io(monkeypatch, bad_path)
    parsed, err = sequence_handoff._inspect_archive(bad_path)
    assert parsed is None
    assert err is not None and err["ok"] is False
    assert hits == []


def test_sequence_handoff_inspect_refuses_hidden_and_traversal_without_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for bad in ("/tmp/.hidden/bundle.zip", "/tmp/sub/.secret.zip", "/tmp/a/../b.zip", "a\x00b.zip"):
        hits = _trap_fs_io(monkeypatch, bad)
        parsed, err = sequence_handoff._inspect_archive(bad)
        assert parsed is None
        assert err is not None and err["ok"] is False
        assert hits == []


@pytest.mark.parametrize("bad_path", BAD_LEXICAL_PATHS)
def test_setup_and_system_tools_refuse_lexical_bad_paths_without_io(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_path: str
) -> None:
    good_dir = tmp_path / "good-dir"
    good_dir.mkdir()

    hits = _trap_fs_io(monkeypatch, bad_path)

    # essay_system(action='setup')
    res_setup = dispatch_writer_tool(
        "essay_system",
        {"action": "setup", "app_path": bad_path, "kb1_path": str(good_dir)},
    )
    assert res_setup.structured_content["ok"] is False

    # direct install.setup._resolve_save_folders
    direct_setup = setup._resolve_save_folders(bad_path, str(good_dir))
    assert isinstance(direct_setup, dict) and direct_setup["ok"] is False

    # direct install.setup._check_path
    assert setup._check_path(Path(bad_path)) is not None

    # essay_system(action='support_bundle')
    res_bundle = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "output_path": bad_path},
    )
    assert res_bundle.structured_content["ok"] is False

    # essay_system(action='copy_to_documents') source_path & documents_dir
    res_copy_src = dispatch_writer_tool(
        "essay_system",
        {"action": "copy_to_documents", "source_path": bad_path},
    )
    assert res_copy_src.structured_content["ok"] is False

    res_copy_dst = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": f"{ESSAY}-1",
            "documents_dir": bad_path,
        },
    )
    assert res_copy_dst.structured_content["ok"] is False

    # direct mac_handoff._validate_mac_handoff_dir
    assert mac_handoff._validate_mac_handoff_dir(Path(bad_path), raw=bad_path) is not None

    assert hits == []


@pytest.mark.parametrize("tilde_path", ["~/something", "~user/something"])
def test_compile_and_track_changes_reject_tilde_output_dir_without_expansion_or_io(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, tilde_path: str
) -> None:
    seq = open_sequence()
    hits = _trap_fs_io(monkeypatch, "something")

    def _fail_expanduser(self: Path) -> Path:
        if str(self).startswith("~"):
            hits.append(f"expanduser:{self}")
            raise AssertionError(f"Unexpected expanduser before tilde refusal: {self}")
        return self

    def _fail_symlink_ancestor(path: Path) -> bool:
        hits.append(f"has_symlink_ancestor:{path}")
        raise AssertionError(f"Unexpected has_symlink_ancestor before tilde refusal: {path}")

    monkeypatch.setattr(Path, "expanduser", _fail_expanduser)
    monkeypatch.setattr(compiler_paths, "has_symlink_ancestor", _fail_symlink_ancestor)

    res_comp = dispatch_writer_tool(
        "essay_compile",
        {"action": "compile", "essay_id": seq, "output_dir": tilde_path},
    )
    assert res_comp.structured_content["ok"] is False

    res_tc = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": seq,
            "from_version": 1,
            "to_version": 2,
            "output_dir": tilde_path,
        },
    )
    assert res_tc.structured_content["ok"] is False

    with pytest.raises(compiler.CompileError):
        compiler.compile_deliverables(seq, output_dir=Path(tilde_path))

    with pytest.raises(compiler.CompileError):
        compiler.generate_version_track_changes(workspace, seq, 1, 2, output_dir=Path(tilde_path))

    assert hits == []


def test_support_bundle_rejects_backslash_rooted_path(workspace: Path) -> None:
    res = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "output_path": r"\Windows\System32\bundle.zip"},
    )
    assert res.structured_content["ok"] is False


@pytest.mark.parametrize("bad_path", BAD_LEXICAL_PATHS)
def test_compile_and_track_changes_refuse_lexical_bad_paths_without_io(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, bad_path: str
) -> None:
    seq = open_sequence()
    hits = _trap_fs_io(monkeypatch, bad_path)

    res_comp = dispatch_writer_tool(
        "essay_compile",
        {"action": "compile", "essay_id": seq, "output_dir": bad_path},
    )
    assert res_comp.structured_content["ok"] is False

    res_tc = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": seq,
            "from_version": 1,
            "to_version": 2,
            "output_dir": bad_path,
        },
    )
    assert res_tc.structured_content["ok"] is False

    res_tc_docs = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": seq,
            "from_version": 1,
            "to_version": 2,
            "copy_to_documents": True,
            "documents_dir": bad_path,
        },
    )
    assert res_tc_docs.structured_content["ok"] is False

    with pytest.raises(compiler.CompileError):
        compiler.compile_deliverables(seq, output_dir=Path(bad_path))

    with pytest.raises(compiler.CompileError):
        compiler.generate_version_track_changes(workspace, seq, 1, 2, output_dir=Path(bad_path))

    assert hits == []


@pytest.mark.parametrize("bad_path", BAD_LEXICAL_PATHS)
def test_project_delete_local_paths_refuses_lexical_bad_paths_without_io(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, bad_path: str
) -> None:
    seq = open_sequence()
    hits = _trap_fs_io(monkeypatch, bad_path)

    res = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": ESSAY,
            "version": seq,
            "where": "local",
            "localPaths": [bad_path],
        },
    )
    assert res.structured_content["ok"] is False

    direct = vnext_projects.vnext_project_delete(
        ESSAY,
        step="preview",
        where="local",
        version=seq,
        localPaths=[bad_path],
    )
    assert direct["ok"] is False
    assert hits == []


def test_project_delete_local_paths_no_existence_or_symlink_oracle(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    outside_real = tmp_path / "outside-secret.docx"
    outside_real.write_bytes(b"PK\x03\x04secret")
    outside_missing = tmp_path / "outside-missing.docx"
    outside_link = tmp_path / "outside-link.docx"
    outside_link.symlink_to(outside_real)

    for candidate in (outside_real, outside_missing, outside_link):
        hits = _trap_fs_io(monkeypatch, str(candidate))
        res = dispatch_writer_tool(
            "essay_project",
            {
                "action": "delete",
                "module": ESSAY,
                "version": seq,
                "where": "local",
                "localPaths": [str(candidate)],
            },
        )
        assert res.structured_content["ok"] is False
        assert hits == []


@pytest.mark.parametrize("bad_path", BAD_LEXICAL_PATHS)
def test_intake_upload_and_roll_forward_refuse_lexical_bad_paths_without_io(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, bad_path: str
) -> None:
    seq = open_sequence()
    hits = _trap_fs_io(monkeypatch, bad_path)

    with pytest.raises(ValueError):
        intake_upload.upload_file_to_vnext_folder(seq, {"source_path": bad_path})

    with pytest.raises(ValueError):
        roll_forward.resolve_roll_forward_source_docx(
            {"source_path": bad_path},
            require_file=True,
            active_module=ESSAY,
            parent_id=seq,
        )

    with pytest.raises(ValueError):
        roll_forward.execute_roll_forward_payload(
            {
                "kind": "roll_forward",
                "module": ESSAY,
                "parent_id": seq,
                "target_stage": 4,
                "edited_docx_path": bad_path,
            }
        )

    assert hits == []


@pytest.mark.parametrize(
    "blocked_name",
    [
        "debug.zip",
        "DEBUG.ZIP",
        "support.zip",
        "SUPPORT.ZIP",
        "debug.log",
        "debug.log.1",
        "incident.jsonl",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "setup.secrets.json",
    ],
)
def test_copy_to_documents_blocks_private_diagnostic_files(
    workspace: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    blocked_name: str,
) -> None:
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    bad_file = seq_dir / blocked_name
    bad_file.write_bytes(b"PK\x03\x04private")
    mac_dir = tmp_path_factory.mktemp("mac-handoff") / "Essay Bot"
    mac_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac_dir))

    res = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": seq,
            "source_path": str(bad_file),
            "documents_dir": str(mac_dir),
        },
    )
    assert res.structured_content["ok"] is False
    assert not (mac_dir / blocked_name).exists()

    direct = mac_handoff.copy_deliverable_to_mac(
        bad_file,
        mac_dir=mac_dir,
        confine_to_handoff_root=True,
        confine_source_to_workspace=True,
    )
    assert direct["ok"] is False
    assert direct["copied"] is False


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_copy_to_documents_preserves_0600_mode(
    workspace: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    private_zip = seq_dir / "papers.zip"
    with zipfile.ZipFile(private_zip, "w") as zf:
        zf.writestr("paper.txt", "private content")
    os.chmod(private_zip, 0o600)

    mac_dir = tmp_path_factory.mktemp("mac-handoff") / "Essay Bot"
    mac_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac_dir))

    res = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": seq,
            "source_path": str(private_zip),
            "documents_dir": str(mac_dir),
        },
    )
    assert res.structured_content["ok"] is True
    copied = mac_dir / "papers.zip"
    assert copied.is_file()
    assert stat.S_IMODE(copied.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_intake_upload_and_roll_forward_preserve_0600_and_allow_external_student_files(
    workspace: Path, tmp_path: Path
) -> None:
    seq = open_sequence()
    SequenceStore(seq).initialize()
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    private_pdf = write_standard_pdf(downloads, "brief.pdf", [["Private student brief."]])
    os.chmod(private_pdf, 0o600)

    uploaded = intake_upload.upload_file_to_vnext_folder(seq, {"source_path": str(private_pdf)})
    target = Path(uploaded["path"])
    assert target.is_file()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    # Roll-forward preserves 0600 on imported-edits.docx from external student folder.
    from docx import Document

    edited = downloads / "edited.docx"
    doc = Document()
    doc.add_paragraph("Edited essay paragraph for testing.")
    doc.save(edited)
    os.chmod(edited, 0o600)

    rolled = roll_forward.roll_forward_sequence(
        seq,
        target_stage=4,
        edited_docx_path=edited,
    )
    imported_docx = (
        workspace
        / "Essay-writer"
        / ESSAY
        / "versions"
        / rolled["essay_id"].rpartition("-")[2]
        / "imported-edits.docx"
    )
    assert imported_docx.is_file()
    assert stat.S_IMODE(imported_docx.stat().st_mode) == 0o600


def test_intake_upload_blocks_private_diagnostic_names(workspace: Path, tmp_path: Path) -> None:
    seq = open_sequence()
    src = tmp_path / "payload.bin"
    src.write_bytes(b"payload")
    for blocked in (
        "debug.log",
        "debug.log.1",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "debug.zip",
        "support.zip",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
    ):
        with pytest.raises(ValueError):
            intake_upload.upload_file_to_vnext_folder(
                seq, {"source_path": str(src), "name": blocked}
            )


def test_sequence_handoff_export_excludes_private_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )

    seq_id = "MOD2050AA-1"
    seq_dir = ws / "Essay-writer" / "MOD2050AA" / "versions" / "1"
    seq_dir.mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()
    (seq_dir / "notes.txt").write_text("keep me\n", encoding="utf-8")

    excluded = (
        "debug.log",
        "debug.log.1",
        "incident.jsonl",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "debug.zip",
        "support.zip",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
        "mac-deliverables.json",
        "download-run.json",
        "archived.json",
    )
    for name in excluded:
        (seq_dir / name).write_text("private\n", encoding="utf-8")

    assert sequence_handoff.essay_handoff("export", step="preview", essay_id=seq_id)["ok"] is True
    saved = sequence_handoff.essay_handoff("export", step="save", essay_id=seq_id)
    assert saved["ok"] is True

    with zipfile.ZipFile(ws / saved["path"], "r") as zf:
        names = set(zf.namelist())
    assert "sequence/notes.txt" in names
    for name in excluded:
        assert not any(entry.casefold().endswith(f"/{name.casefold()}") for entry in names), (
            f"{name} leaked into handoff zip: {sorted(names)}"
        )


def test_is_lexically_under_any_windows_backslashes_and_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")

    class _FakeNtPath:
        @staticmethod
        def normpath(p: str) -> str:
            return str(p).replace("/", "\\")

    class _FakeOs:
        path = _FakeNtPath()

        def __getattr__(self, name: str) -> Any:
            return getattr(os, name)

    monkeypatch.setattr(lexical_guards, "os", _FakeOs())

    root = Path(r"C:\Users\alice\Documents\Essay Bot")
    inside = Path(r"C:\Users\alice\Documents\Essay Bot\MOD\draft.docx")
    mixed_case = Path(r"c:\USERS\alice\DOCUMENTS\essay bot\mod\DRAFT.docx")
    sibling = Path(r"C:\Users\alice\Documents\Essay Bot-example\draft.docx")

    assert lexical_guards.is_lexically_under_any(inside, [root]) is True
    assert lexical_guards.is_lexically_under_any(mixed_case, [root]) is True
    assert lexical_guards.is_lexically_under_any(sibling, [root]) is False
    assert lexical_guards.is_lexically_under_any(root, [root]) is False


def test_read_upload_source_bytes_bounded_single_fd_flags_samestat_privacy_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno
    from types import SimpleNamespace

    from essay_writer.workspace import upload_io

    src = tmp_path / "brief.txt"
    src.write_bytes(b"hello world")

    # 1. Verifies O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC flags passed to os.open.
    seen_flags: list[int] = []
    orig_open = os.open

    def _spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == src:
            seen_flags.append(flags)
        return orig_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(upload_io.os, "open", _spy_open)
    data, is_priv = upload_io.read_upload_source_bytes_bounded(src, max_bytes=1024)
    assert data == b"hello world"
    assert len(seen_flags) == 1
    expected_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )
    assert (seen_flags[0] & expected_flags) == expected_flags
    if os.name != "nt":
        assert is_priv is False

    # 2. ELOOP from os.open maps to symlink OSError.
    def _eloop_open(_path: Any, _flags: int, *_args: Any) -> int:
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(upload_io.os, "open", _eloop_open)
    with pytest.raises(OSError, match="symlinks"):
        upload_io.read_upload_source_bytes_bounded(src, max_bytes=1024)

    # 3. samestat mismatch refuses and closes fd.
    closed_fds: list[int] = []
    fake_fd = 9001
    monkeypatch.setattr(upload_io.os, "open", lambda *_a, **_kw: fake_fd)
    monkeypatch.setattr(upload_io.os, "close", closed_fds.append)
    orig_fstat = os.fstat
    monkeypatch.setattr(
        upload_io.os,
        "fstat",
        lambda _fd: SimpleNamespace(
            st_mode=stat.S_IFREG | 0o600, st_ino=999999, st_dev=999999, st_size=11
        ),
    )
    with pytest.raises(OSError, match="changed while being read"):
        upload_io.read_upload_source_bytes_bounded(src, max_bytes=1024)
    assert closed_fds == [fake_fd]

    # 4. Privacy is derived from fstat mode (no Path.lstat after os.open; works on Python 3.12+ where is_symlink calls lstat).
    if os.name != "nt":
        real_lstat = src.lstat()
        os.chmod(src, 0o644)
        closed_fds.clear()
        opened = False
        lstat_calls_after_open = 0
        orig_path_lstat = Path.lstat

        def _spy_open_after(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            nonlocal opened
            if Path(path) == src:
                opened = True
            return orig_open(path, flags, *args, **kwargs)

        def _spy_lstat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
            nonlocal lstat_calls_after_open
            if opened and self == src:
                lstat_calls_after_open += 1
            return orig_path_lstat(self, *args, **kwargs)

        monkeypatch.setattr(Path, "lstat", _spy_lstat)
        monkeypatch.setattr(upload_io.os, "open", _spy_open_after)
        monkeypatch.setattr(upload_io.os, "close", os.close)
        monkeypatch.setattr(
            upload_io.os,
            "fstat",
            lambda _fd: SimpleNamespace(
                st_mode=stat.S_IFREG | 0o600,
                st_ino=real_lstat.st_ino,
                st_dev=real_lstat.st_dev,
                st_size=real_lstat.st_size,
            ),
        )
        data2, is_priv2 = upload_io.read_upload_source_bytes_bounded(src, max_bytes=1024)
        assert opened is True
        assert data2 == b"hello world"
        assert is_priv2 is True
        assert lstat_calls_after_open == 0
        monkeypatch.setattr(Path, "lstat", orig_path_lstat)

    # 5. Oversized stream exceeding max_bytes raises ValueError without full read.
    monkeypatch.setattr(upload_io.os, "open", orig_open)
    monkeypatch.setattr(upload_io.os, "fstat", orig_fstat)
    monkeypatch.setattr(upload_io.os, "close", os.close)
    big = tmp_path / "oversized.bin"
    big.write_bytes(b"A" * 100)
    with pytest.raises(ValueError, match="too large to upload"):
        upload_io.read_upload_source_bytes_bounded(big, max_bytes=50, chunk_bytes=16)

    # Even if fstat.st_size lies (reports 10 bytes), streaming stops at max_bytes + 1.
    real_big_lstat = big.lstat()
    read_sizes: list[int] = []
    orig_read = os.read

    def _spy_read(fd: int, n: int) -> bytes:
        read_sizes.append(n)
        return orig_read(fd, n)

    monkeypatch.setattr(upload_io.os, "read", _spy_read)
    monkeypatch.setattr(
        upload_io.os,
        "fstat",
        lambda _fd: SimpleNamespace(
            st_mode=real_big_lstat.st_mode,
            st_ino=real_big_lstat.st_ino,
            st_dev=real_big_lstat.st_dev,
            st_size=10,
        ),
    )
    with pytest.raises(ValueError, match="too large to upload"):
        upload_io.read_upload_source_bytes_bounded(big, max_bytes=32, chunk_bytes=16)
    assert sum(read_sizes) <= 33

    # 6. Symlink leaf is refused.
    monkeypatch.setattr(upload_io.os, "fstat", orig_fstat)
    monkeypatch.setattr(upload_io.os, "read", orig_read)
    sym = tmp_path / "link.txt"
    sym.symlink_to(src)
    with pytest.raises(OSError, match="symlinks"):
        upload_io.read_upload_source_bytes_bounded(sym, max_bytes=1024)


def test_upload_file_to_vnext_folder_uses_single_fd_bounded_reader(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    SequenceStore(seq).initialize()
    src = tmp_path / "note.txt"
    src.write_bytes(b"student note")

    calls: list[tuple[Path, int]] = []
    orig_read_bytes = Path.read_bytes

    def _forbid_read_bytes(self: Path) -> bytes:
        if self == src:
            raise AssertionError("upload_file_to_vnext_folder must not call Path.read_bytes()")
        return orig_read_bytes(self)

    def _spy_reader(path: Path, *, max_bytes: int, chunk_bytes: int = 65_536) -> tuple[bytes, bool]:
        calls.append((path, max_bytes))
        return b"student note", False

    monkeypatch.setattr(Path, "read_bytes", _forbid_read_bytes)
    monkeypatch.setattr(intake_upload, "read_upload_source_bytes_bounded", _spy_reader)

    uploaded = intake_upload.upload_file_to_vnext_folder(seq, {"source_path": str(src)})
    assert uploaded["size_bytes"] == len(b"student note")
    assert calls == [(src, intake_upload.MAX_UPLOAD_FILE_BYTES)]
