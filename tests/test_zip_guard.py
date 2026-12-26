"""Unit vectors and bypass probes for ``essay_writer.workspace.zip_guard``."""

from __future__ import annotations

import errno
import hashlib
import io
import os
import stat
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

from essay_writer.workspace import zip_guard


def _default_policy(**overrides: Any) -> zip_guard.ZipPolicy:
    base: dict[str, Any] = {
        "max_archive_bytes": 10 * 1024 * 1024,
        "max_entries": 100,
        "max_total_uncompressed": 10 * 1024 * 1024,
        "max_member_bytes": 5 * 1024 * 1024,
    }
    base.update(overrides)
    return zip_guard.ZipPolicy(**base)


def _unicode_path_extra(orig_name: bytes, unicode_name: str) -> bytes:
    u_bytes = unicode_name.encode("utf-8")
    crc = zlib.crc32(orig_name) & 0xFFFFFFFF
    return struct.pack("<HHBL", 0x7075, 5 + len(u_bytes), 1, crc) + u_bytes


def _patch_cd_field(raw: bytes, *, target_name: bytes, offset: int, value: int) -> bytes:
    buf = bytearray(raw)
    pos = 0
    patched = False
    while True:
        idx = buf.find(b"PK\x01\x02", pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", buf, idx + 28)[0]
        extra_len = struct.unpack_from("<H", buf, idx + 30)[0]
        comment_len = struct.unpack_from("<H", buf, idx + 32)[0]
        name = bytes(buf[idx + 46 : idx + 46 + name_len])
        if name == target_name:
            struct.pack_into("<I", buf, idx + offset, value)
            patched = True
        pos = idx + 46 + name_len + extra_len + comment_len
    assert patched, f"Central directory entry {target_name!r} not found"
    return bytes(buf)


def test_open_regular_file_nofollow_and_read_bounded_rejects_symlinks_junctions_and_races(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    target = real_dir / "ok.bin"
    target.write_bytes(b"hello-world")

    assert zip_guard.read_file_bytes_bounded(target, max_bytes=1024) == b"hello-world"

    # Missing file propagates FileNotFoundError (OSError).
    with pytest.raises(FileNotFoundError):
        zip_guard.read_file_bytes_bounded(tmp_path / "missing.bin", max_bytes=1024)

    # Directory rejected with code="directory".
    with pytest.raises(zip_guard.ZipGuardError) as exc_dir:
        zip_guard.read_file_bytes_bounded(real_dir, max_bytes=1024)
    assert exc_dir.value.code == "directory"

    # Leaf symlink rejected.
    leaf_link = tmp_path / "leaf.bin"
    leaf_link.symlink_to(target)
    with pytest.raises(zip_guard.ZipGuardError) as exc_leaf:
        zip_guard.read_file_bytes_bounded(leaf_link, max_bytes=1024)
    assert exc_leaf.value.code == "symlink"

    # Symlink ancestor rejected.
    anc_link = tmp_path / "anc"
    anc_link.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(zip_guard.ZipGuardError) as exc_anc:
        zip_guard.read_file_bytes_bounded(anc_link / "ok.bin", max_bytes=1024)
    assert exc_anc.value.code == "symlink"

    # Relative path with symlinked cwd rejected.
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(real_dir)
        mp.setattr(Path, "cwd", classmethod(lambda cls: anc_link))
        with pytest.raises(zip_guard.ZipGuardError) as exc_cwd:
            zip_guard.read_file_bytes_bounded(Path("ok.bin"), max_bytes=1024)
        assert exc_cwd.value.code == "symlink"

    # Mocked Windows directory junction rejected.
    jdir = tmp_path / "jdir"
    jdir.mkdir()
    jfile = jdir / "ok.bin"
    jfile.write_bytes(b"ok")
    jdir_norm = os.path.normcase(os.path.normpath(str(jdir)))
    real_is_junction = getattr(Path, "is_junction", None)

    def _fake_is_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == jdir_norm:
            return True
        return bool(real_is_junction(self)) if callable(real_is_junction) else False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "is_junction", _fake_is_junction, raising=False)
        with pytest.raises(zip_guard.ZipGuardError) as exc_j:
            zip_guard.read_file_bytes_bounded(jfile, max_bytes=1024)
        assert exc_j.value.code == "symlink"

    # ELOOP race during os.open rejected.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            zip_guard.os,
            "open",
            lambda *_a, **_k: (_ for _ in ()).throw(OSError(errno.ELOOP, "Too many links")),
        )
        with pytest.raises(zip_guard.ZipGuardError) as exc_eloop:
            zip_guard.read_file_bytes_bounded(target, max_bytes=1024)
        assert exc_eloop.value.code == "symlink"

    # samestat mismatch (TOCTOU swap) rejected and fd closed cleanly.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(zip_guard.os.path, "samestat", lambda _a, _b: False)
        with pytest.raises(zip_guard.ZipGuardError) as exc_same:
            zip_guard.read_file_bytes_bounded(target, max_bytes=1024)
        assert exc_same.value.code == "symlink"

    # Oversized file refused before os.fdopen runs.
    fdopen_called = False

    def _fail_fdopen(*_a: Any, **_k: Any) -> Any:
        nonlocal fdopen_called
        fdopen_called = True
        raise AssertionError("os.fdopen must not run when st_size exceeds max_bytes")

    monkeypatch.setattr(zip_guard.os, "fdopen", _fail_fdopen)
    with pytest.raises(zip_guard.ZipGuardError) as exc_big:
        zip_guard.read_file_bytes_bounded(target, max_bytes=4)
    assert exc_big.value.code == "archive-too-large"
    assert fdopen_called is False


def test_open_zip_file_bounded_hashes_single_pass_and_preserves_cursor(tmp_path: Path) -> None:
    zpath = tmp_path / "sample.zip"
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("dir/", b"")
        zf.writestr("dir/hello.txt", b"hello archive")

    expected_sha = hashlib.sha256(zpath.read_bytes()).hexdigest()
    policy = _default_policy()
    with zip_guard.open_zip_file_bounded(zpath, policy=policy, compute_sha256=True) as opened:
        assert opened.sha256 == expected_sha
        assert opened.archive_len == zpath.stat().st_size
        assert zip_guard.archive_byte_length(opened.archive) == zpath.stat().st_size
        validated = zip_guard.validate_zip_members(
            opened.archive, policy=policy, archive_len=opened.archive_len
        )
        assert [item.name for item in validated] == ["dir/", "dir/hello.txt"]
        budget = zip_guard.ZipReadBudget(archive_len=opened.archive_len, policy=policy)
        assert (
            zip_guard.read_zip_member_bytes(opened.archive, validated[1].info, budget=budget)
            == b"hello archive"
        )


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        " leading.txt",
        "trailing.txt ",
        "dir/ lead.txt",
        "dir /file.txt",
        "dir/file.txt.",
        "dir./file.txt",
        "../escape.txt",
        "dir/./file.txt",
        "dir//file.txt",
        "dir//",
        "/etc/passwd",
        "~/secret.txt",
        "C:rel.txt",
        "C:/abs.txt",
        "dir\\win.txt",
        "dir/null\x00.txt",
        "dir/ctrl\x07.txt",
        "dir/newline\n.txt",
        "dir/tab\t.txt",
    ],
)
def test_validate_member_name_rejects_unsafe_vectors(bad_name: str) -> None:
    with pytest.raises(zip_guard.ZipGuardError) as exc_info:
        zip_guard.validate_member_name(bad_name)
    assert exc_info.value.code == "unsafe-name"


@pytest.mark.parametrize(
    "win_bad",
    ["CON.txt", "nul", "dir/COM1.md", "dir/file.txt:$DATA", "dir/bad?name.txt", "dir/bad<x>.txt"],
)
def test_validate_member_name_enforces_windows_and_hidden_and_length_policies(
    win_bad: str,
) -> None:
    with pytest.raises(zip_guard.ZipGuardError) as exc_win:
        zip_guard.validate_member_name(win_bad, enforce_windows_safe_names=True)
    assert exc_win.value.code == "unsafe-name"

    with pytest.raises(zip_guard.ZipGuardError) as exc_hidden:
        zip_guard.validate_member_name("pkg/.env", forbid_hidden_segments=True)
    assert exc_hidden.value.code == "unsafe-name"
    assert zip_guard.validate_member_name("pkg/.gitignore", forbid_hidden_segments=False) == (
        "pkg/.gitignore",
        ("pkg", ".gitignore"),
    )

    with pytest.raises(zip_guard.ZipGuardError) as exc_len:
        zip_guard.validate_member_name("a" * 32, max_name_bytes=16)
    assert exc_len.value.code == "name-too-long"

    with pytest.raises(zip_guard.ZipGuardError) as exc_ext:
        zip_guard.validate_member_name("word/document.xml/", forbid_trailing_slash_exts=(".xml",))
    assert exc_ext.value.code == "unsafe-name"


def test_validate_zip_members_rejects_spoof_symlink_duplicate_and_entry_cap(
    tmp_path: Path,
) -> None:
    policy = _default_policy(max_entries=3)

    # 1. Info-ZIP 0x7075 orig_filename != filename spoof
    spoof_buf = io.BytesIO()
    with zipfile.ZipFile(spoof_buf, "w") as zf:
        info = zipfile.ZipInfo("pkg/benign.txt")
        info.extra = _unicode_path_extra(b"pkg/benign.txt", "../evil.txt")
        zf.writestr(info, b"x")
    with zipfile.ZipFile(io.BytesIO(spoof_buf.getvalue()), "r") as zf:
        assert zip_guard.find_safe_zip_member(zf, "../evil.txt") is None
        with pytest.raises(zip_guard.ZipGuardError) as exc_spoof:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_spoof.value.code == "mismatched-name"

    # 2. Symlink entry
    sym_buf = io.BytesIO()
    with zipfile.ZipFile(sym_buf, "w") as zf:
        info = zipfile.ZipInfo("pkg/link.txt")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, b"/etc/passwd")
    with zipfile.ZipFile(io.BytesIO(sym_buf.getvalue()), "r") as zf:
        assert zip_guard.find_safe_zip_member(zf, "pkg/link.txt") is None
        with pytest.raises(zip_guard.ZipGuardError) as exc_sym:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_sym.value.code == "symlink-member"

    # 3. Casefold duplicate
    dup_buf = io.BytesIO()
    with zipfile.ZipFile(dup_buf, "w") as zf:
        zf.writestr("pkg/Readme.md", b"one")
        zf.writestr("pkg/readme.md", b"two")
    with zipfile.ZipFile(io.BytesIO(dup_buf.getvalue()), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_dup:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_dup.value.code == "duplicate-member"

    # 4. Entry count cap
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w") as zf:
        for i in range(4):
            zf.writestr(f"pkg/f{i}.txt", b"x")
    with zipfile.ZipFile(io.BytesIO(many_buf.getvalue()), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_many:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_many.value.code == "too-many-entries"


def test_compression_ratio_bombs_spoofed_headers_and_streaming_caps(tmp_path: Path) -> None:
    policy = _default_policy()

    # 1. Single-member ratio bomb
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/bomb.txt", b"A" * (2 * 1024 * 1024))
    with zipfile.ZipFile(io.BytesIO(bomb_buf.getvalue()), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_bomb:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_bomb.value.code == "compression-ratio"

    # 2. Split-member ratio bomb (each member < 1 MiB, cumulative > 1 MiB & > 100x)
    split_buf = io.BytesIO()
    with zipfile.ZipFile(split_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(8):
            zf.writestr(f"pkg/part-{i}.txt", b"A" * 400_000)
    with zipfile.ZipFile(io.BytesIO(split_buf.getvalue()), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_split:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_split.value.code == "compression-ratio"

    # 3. Spoofed compress_size > archive_len
    ok_buf = io.BytesIO()
    with zipfile.ZipFile(ok_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/ok.txt", b"hello")
    raw_ok = ok_buf.getvalue()
    spoof_over = _patch_cd_field(
        raw_ok, target_name=b"pkg/ok.txt", offset=20, value=len(raw_ok) + 9999
    )
    with zipfile.ZipFile(io.BytesIO(spoof_over), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_over:
            zip_guard.validate_zip_members(zf, policy=policy)
        assert exc_over.value.code == "invalid-compression-header"

    # 4. Small (< 1 MiB) benign repetitive payload passes cleanly
    small_buf = io.BytesIO()
    with zipfile.ZipFile(small_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/small.txt", b"A" * 200_000)
    with zipfile.ZipFile(io.BytesIO(small_buf.getvalue()), "r") as zf:
        validated = zip_guard.validate_zip_members(zf, policy=policy)
        budget = zip_guard.ZipReadBudget(archive_len=len(small_buf.getvalue()), policy=policy)
        data = zip_guard.read_zip_member_bytes(zf, validated[0].info, budget=budget)
        assert len(data) == 200_000

    # 5. Standalone read_zip_member_bounded enforces max_bytes
    with zipfile.ZipFile(io.BytesIO(small_buf.getvalue()), "r") as zf:
        with pytest.raises(zip_guard.ZipGuardError) as exc_cap:
            zip_guard.read_zip_member_bounded(zf, "pkg/small.txt", max_bytes=1024)
        assert exc_cap.value.code == "member-too-large"


def test_validate_member_name_and_archive_reject_unicode_canonical_collisions() -> None:
    nfc = "dir/caf\u00e9.json"
    nfd = "dir/cafe\u0301.json"
    upper_nfc = "dir/CAF\u00c9.json"
    upper_nfd = "dir/CAFE\u0301.json"

    nfc_key, _ = zip_guard.validate_member_name(nfc)
    nfd_key, _ = zip_guard.validate_member_name(nfd)
    upper_nfc_key, _ = zip_guard.validate_member_name(upper_nfc)
    upper_nfd_key, _ = zip_guard.validate_member_name(upper_nfd)
    assert nfc_key == nfd_key == upper_nfc_key == upper_nfd_key == nfc

    policy = _default_policy()
    for first, second in ((nfc, nfd), (upper_nfc, nfd)):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(first, b'{"v": 1}')
            zf.writestr(second, b'{"v": 2}')
        with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zf:
            assert zip_guard.find_safe_zip_member(zf, first) is None
            assert zip_guard.find_safe_zip_member(zf, second) is None
            with pytest.raises(zip_guard.ZipGuardError) as exc:
                zip_guard.validate_zip_members(zf, policy=policy)
            assert exc.value.code == "duplicate-member"

    single_buf = io.BytesIO()
    with zipfile.ZipFile(single_buf, "w") as zf:
        zf.writestr(nfc, b'{"v": 1}')
    with zipfile.ZipFile(io.BytesIO(single_buf.getvalue()), "r") as zf:
        assert zip_guard.find_safe_zip_member(zf, nfd) == nfc
