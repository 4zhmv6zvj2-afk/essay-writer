"""Tests for pinned camp-cite-cli binary locator, installer, health, and packaging."""

from __future__ import annotations

import hashlib
import io
import json
import platform
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = ROOT / "src" / "camp_cite" / "styles" / "harvard_ctr" / "lean_manifest.json"


def _make_manifest_for_bytes(data: bytes, *, filename: str = "camp-cite-cli-macos-arm64") -> Any:
    from camp_cite.styles.harvard_ctr._lean_locator import LeanManifest, PlatformAsset

    digest = hashlib.sha256(data).hexdigest()
    base = "https://github.com/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0"
    asset = PlatformAsset(
        platform_key="macos-arm64",
        filename=filename,
        sha256=digest,
        byte_size=len(data),
        download_url=f"{base}/{filename}",
    )
    return LeanManifest(
        version="0.1.0",
        tag="v0.1.0",
        commit_sha="2ad7c78be23eff8f703e7b94f5f85656505d4cf1",
        lean_toolchain="leanprover/lean4:v4.37.1",
        release_base_url=base,
        platforms={
            "macos-arm64": asset,
            "linux-x64": PlatformAsset(
                platform_key="linux-x64",
                filename="camp-cite-cli-linux-x64",
                sha256=digest,
                byte_size=len(data),
                download_url=f"{base}/camp-cite-cli-linux-x64",
            ),
            "windows-x64": PlatformAsset(
                platform_key="windows-x64",
                filename="camp-cite-cli-windows-x64.exe",
                sha256=digest,
                byte_size=len(data),
                download_url=f"{base}/camp-cite-cli-windows-x64.exe",
            ),
        },
    )


def test_lean_manifest_json_structure_and_exact_pins() -> None:
    assert MANIFEST_PATH.is_file()
    raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert raw["version"] == "0.6.3"
    assert raw["tag"] == "v0.6.3"
    assert raw["commitSha"] == "002718fc38b33a142628b4de198582815ea24f11"
    assert raw["leanToolchain"] == "leanprover/lean4:v4.37.1"
    assert (
        raw["releaseBaseUrl"]
        == "https://github.com/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.6.3"
    )
    platforms = raw["platforms"]
    assert set(platforms) == {"macos-arm64", "linux-x64", "windows-x64"}
    expected = {
        "macos-arm64": (
            "camp-cite-cli-macos-arm64",
            "22b3f4e3d567f15495b9e6793834126c5a395c76aae39ba10f9a6b6f9cff3516",
            4052896,
        ),
        "linux-x64": (
            "camp-cite-cli-linux-x64",
            "71dec9fe327ef0d84b384b4402f28d248aac596f0d1c92b12743f2b34c441ed5",
            6436936,
        ),
        "windows-x64": (
            "camp-cite-cli-windows-x64.exe",
            "77af54a058e37b132162ca71d2e4e642f375f02cc23cb42bb3d59ead047c4233",
            8628736,
        ),
    }
    for key, (filename, sha256, byte_size) in expected.items():
        entry = platforms[key]
        assert entry["filename"] == filename
        assert entry["sha256"] == sha256
        assert len(entry["sha256"]) == 64
        assert all(c in "0123456789abcdef" for c in entry["sha256"])
        assert entry["byteSize"] == byte_size


@pytest.mark.parametrize(
    ("sys_platform", "machine", "expected"),
    [
        ("darwin", "arm64", "macos-arm64"),
        ("darwin", "aarch64", "macos-arm64"),
        ("linux", "x86_64", "linux-x64"),
        ("linux", "AMD64", "linux-x64"),
        ("win32", "AMD64", "windows-x64"),
        ("win32", "x86_64", "windows-x64"),
        ("win32", "ARM64", "windows-x64"),
        ("win32", "aarch64", "windows-x64"),
        ("darwin", "x86_64", None),
        ("linux", "aarch64", None),
        ("win32", "x86", None),
        ("freebsd", "amd64", None),
    ],
)
def test_detect_platform_mapping_and_refusals(
    sys_platform: str, machine: str, expected: str | None
) -> None:
    from camp_cite.styles.harvard_ctr._lean_locator import detect_platform

    assert detect_platform(sys_platform=sys_platform, machine=machine) == expected


@pytest.mark.parametrize(
    ("sys_version", "expected_machine", "expected_platform"),
    [
        ("3.15.3 (tags/v3.15.3) [MSC v.1944 64 bit (AMD64)]", "amd64", "windows-x64"),
        ("3.15.3 (tags/v3.15.3) [MSC v.1944 64 bit (ARM64)]", "arm64", "windows-x64"),
        ("3.15.3 (tags/v3.15.3) [MSC v.1944 32 bit (Intel)]", "x86", None),
        ("3.15.3 unknown compiler banner", "", None),
    ],
)
def test_windows_stripped_env_fallback_via_sys_version(
    sys_version: str,
    expected_machine: str,
    expected_platform: str | None,
) -> None:
    from camp_cite.styles.harvard_ctr._lean_manifest import (
        detect_platform,
        resolve_machine,
    )

    assert (
        resolve_machine(sys_platform="win32", machine="", sys_version=sys_version)
        == expected_machine
    )
    assert (
        detect_platform(sys_platform="win32", machine="", sys_version=sys_version)
        == expected_platform
    )
    assert resolve_machine(sys_platform="linux", machine="", sys_version=sys_version) == ""
    assert resolve_machine(sys_platform="win32", machine="  AMD64  ", sys_version="unknown") == (
        "amd64"
    )


@pytest.mark.parametrize(
    ("sysconfig_platform", "expected_machine"),
    [
        ("win-amd64", "amd64"),
        ("win-arm64", "arm64"),
        ("win32", ""),
    ],
)
def test_windows_stripped_env_fallback_via_sysconfig(
    monkeypatch: pytest.MonkeyPatch,
    sysconfig_platform: str,
    expected_machine: str,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_manifest as manifest_mod

    monkeypatch.setattr(manifest_mod.os, "name", "nt")
    monkeypatch.setattr(manifest_mod.sys, "version", "3.15.3 custom build")
    monkeypatch.setattr(manifest_mod.sysconfig, "get_platform", lambda: sysconfig_platform)

    assert manifest_mod.resolve_machine(sys_platform="win32", machine="") == expected_machine


def test_unsupported_platform_message_uses_windows_sys_version_fallback() -> None:
    from camp_cite.styles.harvard_ctr._lean_manifest import unsupported_platform_message

    msg = unsupported_platform_message(
        "win32",
        "",
        sys_version="3.15.3 [MSC v.1944 32 bit (Intel)]",
    )
    assert "win32/x86" in msg
    assert "windows-x64" in msg


def test_locator_and_status_recover_windows_x64_when_platform_machine_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    good_bytes = b"MZ-verified-windows-x64-binary"
    manifest = _make_manifest_for_bytes(good_bytes)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(platform, "machine", lambda: "")
    monkeypatch.setattr(sys, "version", "3.15.3 [MSC v.1944 64 bit (AMD64)]")
    locator.clear_verified_hash_cache()

    cache_root = tmp_path / "win-cache"
    win_bin = cache_root / "v0.1.0" / "camp-cite-cli-windows-x64.exe"
    win_bin.parent.mkdir(parents=True)
    win_bin.write_bytes(good_bytes)
    env = {"CAMP_CITE_CACHE_DIR": str(cache_root)}

    status = locator.describe_lean_kernel_status(env=env, sys_platform="win32")
    assert status["status"] == "verified"
    assert status["ok"] is True
    assert status["platform"] == "windows-x64"
    assert status["os_arch"] == "win32/amd64"

    located = locator.locate_camp_cite_cli(env=env, sys_platform="win32")
    assert located == win_bin.resolve()


def test_ensure_camp_cite_cli_recovers_windows_arch_when_platform_machine_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import camp_cite_bin

    payload = b"MZ-installed-windows-x64"
    manifest = _make_manifest_for_bytes(payload)
    monkeypatch.setattr(camp_cite_bin, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(camp_cite_bin, "_clear_windows_zone_identifier", lambda _path: True)
    monkeypatch.setattr(platform, "machine", lambda: "")
    monkeypatch.setattr(sys, "version", "3.15.3 [MSC v.1944 64 bit (AMD64)]")

    class _WinResp:
        status = 200

        def __enter__(self) -> _WinResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return payload

    res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(tmp_path / "win-install")},
        sys_platform="win32",
        opener=lambda _u, _m, _t: _WinResp(),
    )
    assert res["ok"] is True
    assert res["platform"] == "windows-x64"

    monkeypatch.setattr(sys, "version", "3.15.3 [MSC v.1944 64 bit (ARM64)]")
    arm_res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(tmp_path / "win-arm")},
        sys_platform="win32",
        opener=lambda _u, _m, _t: _WinResp(),
    )
    assert arm_res["ok"] is True
    assert arm_res["platform"] == "windows-x64"

    monkeypatch.setattr(sys, "version", "3.15.3 [MSC v.1944 32 bit (Intel)]")
    x86_res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(tmp_path / "win-x86")},
        sys_platform="win32",
        opener=lambda _u, _m, _t: (_ for _ in ()).throw(AssertionError("should not download")),
    )
    assert x86_res["ok"] is False
    assert x86_res["status"] == "unsupported"
    assert "win32/x86" in x86_res["message"]


@pytest.mark.parametrize(
    ("sys_platform", "machine", "extra_token"),
    [
        ("darwin", "x86_64", "Intel Mac"),
        ("linux", "aarch64", "linux/aarch64"),
    ],
)
def test_locate_refuses_unsupported_platform_in_plain_english(
    sys_platform: str, machine: str, extra_token: str
) -> None:
    from camp_cite.styles.harvard_ctr._lean_locator import (
        LeanKernelUnavailableError,
        locate_camp_cite_cli,
    )

    with pytest.raises(LeanKernelUnavailableError) as exc_info:
        locate_camp_cite_cli(env={}, sys_platform=sys_platform, machine=machine)

    err = exc_info.value
    assert err.code == "unsupported_platform"
    msg = str(err)
    assert extra_token in msg
    assert "macos-arm64" in msg
    assert "linux-x64" in msg
    assert "windows-x64" in msg
    assert "camp-cite-cli kernel (harvard_ctr, apa7, and harvard_au) is not available" in msg
    assert "Only Australian/UNSW Harvard" not in msg


def test_locate_verifies_sha256_caches_by_stat_and_rechecks_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    good_bytes = b"#!/bin/sh\necho ok\n"
    manifest = _make_manifest_for_bytes(good_bytes)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    locator.clear_verified_hash_cache()

    cache_root = tmp_path / "cache"
    bin_path = cache_root / "v0.1.0" / "camp-cite-cli-macos-arm64"
    bin_path.parent.mkdir(parents=True)
    bin_path.write_bytes(good_bytes)

    hash_calls = 0
    real_hash = locator._hash_fd

    def counting_hash(fd: int) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return real_hash(fd)

    monkeypatch.setattr(locator, "_hash_fd", counting_hash)

    env = {"CAMP_CITE_CACHE_DIR": str(cache_root)}
    first = locator.locate_camp_cite_cli(env=env, sys_platform="darwin", machine="arm64")
    second = locator.locate_camp_cite_cli(env=env, sys_platform="darwin", machine="arm64")
    assert first == bin_path.resolve()
    assert second == bin_path.resolve()
    assert hash_calls == 1

    bin_path.write_bytes(b"tampered-content-longer-than-before")
    with pytest.raises(locator.LeanKernelUnavailableError) as exc_info:
        locator.locate_camp_cite_cli(env=env, sys_platform="darwin", machine="arm64")
    assert exc_info.value.code == "hash_mismatch"
    assert hash_calls == 2


def test_locate_allow_unpinned_only_with_explicit_env_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    manifest = _make_manifest_for_bytes(b"expected-bytes")
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    locator.clear_verified_hash_cache()

    cache_root = tmp_path / "cache"
    cached = cache_root / "v0.1.0" / "camp-cite-cli-macos-arm64"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"unpinned-dev-build")

    with pytest.raises(locator.LeanKernelUnavailableError) as cache_exc:
        locator.locate_camp_cite_cli(
            env={"CAMP_CITE_CACHE_DIR": str(cache_root), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
            sys_platform="darwin",
            machine="arm64",
        )
    assert cache_exc.value.code == "hash_mismatch"

    dev_bin = tmp_path / "dev-bin" / "camp-cite-cli"
    dev_bin.parent.mkdir(parents=True)
    dev_bin.write_bytes(b"unpinned-dev-build")

    located = locator.locate_camp_cite_cli(
        env={"CAMP_CITE_CLI_PATH": str(dev_bin), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
        sys_platform="darwin",
        machine="arm64",
    )
    assert located == dev_bin.resolve()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink semantics")
def test_locate_refuses_symlinks_on_binary_and_cache_dir_even_with_unpinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    good_bytes = b"valid-binary-bytes"
    manifest = _make_manifest_for_bytes(good_bytes)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    locator.clear_verified_hash_cache()

    real_file = tmp_path / "real-bin"
    real_file.write_bytes(good_bytes)
    link_file = tmp_path / "link-bin"
    link_file.symlink_to(real_file)

    with pytest.raises(locator.LeanKernelUnavailableError) as leaf_exc:
        locator.locate_camp_cite_cli(
            env={"CAMP_CITE_CLI_PATH": str(link_file), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
            sys_platform="darwin",
            machine="arm64",
        )
    assert leaf_exc.value.code == "symlink_refused"

    real_dir = tmp_path / "real-cache"
    real_dir.mkdir()
    (real_dir / "v0.1.0").mkdir()
    (real_dir / "v0.1.0" / "camp-cite-cli-macos-arm64").write_bytes(good_bytes)
    link_dir = tmp_path / "link-cache"
    link_dir.symlink_to(real_dir)

    with pytest.raises(locator.LeanKernelUnavailableError) as dir_exc:
        locator.locate_camp_cite_cli(
            env={"CAMP_CITE_CACHE_DIR": str(link_dir)},
            sys_platform="darwin",
            machine="arm64",
        )
    assert dir_exc.value.code == "symlink_refused"

    dir_as_bin = tmp_path / "dir-as-bin"
    dir_as_bin.mkdir()
    with pytest.raises(locator.LeanKernelUnavailableError) as nonreg_exc:
        locator.locate_camp_cite_cli(
            env={"CAMP_CITE_CLI_PATH": str(dir_as_bin), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
            sys_platform="darwin",
            machine="arm64",
        )
    assert nonreg_exc.value.code == "not_regular_file"


def test_run_camp_cite_cli_passes_windows_create_no_window_and_handles_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    captured: dict[str, Any] = {}
    fake_bin = tmp_path / "camp-cite-cli-windows-x64.exe"
    fake_bin.write_bytes(b"fake-exe")

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            args=argv, returncode=0, stdout=b'{"ok": true, "version": "0.1.0"}', stderr=b""
        )

    monkeypatch.setattr(locator.subprocess, "run", fake_run)
    monkeypatch.setattr(locator.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(locator.sys, "platform", "win32")

    out = locator.run_camp_cite_cli_json({"op": "ping"}, binary_path=fake_bin, timeout_s=5.0)
    assert out == {"ok": True, "version": "0.1.0"}
    assert captured["argv"] == [str(fake_bin)]
    assert captured["kwargs"]["shell"] is False
    assert captured["kwargs"]["timeout"] == 5.0
    assert captured["kwargs"]["creationflags"] == 0x08000000


def test_camp_cite_locator_has_zero_network_imports() -> None:
    checked_paths = (
        ROOT / "src" / "camp_cite" / "styles" / "harvard_ctr" / "_lean_locator.py",
        ROOT / "src" / "camp_cite" / "styles" / "harvard_ctr" / "_lean_manifest.py",
        ROOT / "src" / "camp_cite" / "_path_security.py",
    )
    for path in checked_paths:
        source = path.read_text(encoding="utf-8")
        for forbidden in ("urllib", "http.client", "socket", "ssl", "httpx", "requests"):
            assert forbidden not in source, f"{path.name} mentions {forbidden}"


def test_camp_cite_bin_atomic_download_verify_quarantine_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator
    from essay_writer.install import camp_cite_bin

    payload = b"#!/bin/sh\n# fake lean binary\n"
    manifest = _make_manifest_for_bytes(payload)
    monkeypatch.setattr(camp_cite_bin, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    locator.clear_verified_hash_cache()

    quarantine_calls: list[Path] = []
    monkeypatch.setattr(
        camp_cite_bin,
        "clear_mac_quarantine",
        lambda path: (quarantine_calls.append(Path(path)), {"ok": True})[1],
    )

    cache_root = tmp_path / "cache"
    env = {"CAMP_CITE_CACHE_DIR": str(cache_root)}

    class _StreamResponse:
        status = 200

        def __init__(self, body: bytes) -> None:
            self._buf = io.BytesIO(body)

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def __enter__(self) -> _StreamResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    bad_res = camp_cite_bin.ensure_camp_cite_cli(
        env=env,
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _url, _max_bytes, _timeout: _StreamResponse(b"wrong-bytes"),
    )
    assert bad_res["ok"] is False
    assert bad_res["reason"] == "hash_mismatch"
    version_dir = cache_root / "v0.1.0"
    assert list(version_dir.glob("*.tmp")) == []
    assert not (version_dir / "camp-cite-cli-macos-arm64").exists()

    download_calls = 0

    def good_opener(_url: str, _max_bytes: int, _timeout: float) -> _StreamResponse:
        nonlocal download_calls
        download_calls += 1
        return _StreamResponse(payload)

    ok_res = camp_cite_bin.ensure_camp_cite_cli(
        env=env,
        sys_platform="darwin",
        machine="arm64",
        opener=good_opener,
    )
    assert ok_res["ok"] is True
    assert ok_res["status"] == "verified"
    assert ok_res["already_present"] is False
    assert download_calls == 1
    installed_path = Path(ok_res["path"])
    assert installed_path.read_bytes() == payload
    assert quarantine_calls == [installed_path]
    if sys.platform != "win32":
        assert stat.S_IMODE(installed_path.stat().st_mode) & 0o111

    cached_res = camp_cite_bin.ensure_camp_cite_cli(
        env=env,
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _u, _m, _t: (_ for _ in ()).throw(AssertionError("should not download")),
    )
    assert cached_res["ok"] is True
    assert cached_res["already_present"] is True
    assert download_calls == 1


def test_camp_cite_bin_windows_zone_identifier_and_unsupported_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator
    from essay_writer.install import camp_cite_bin

    unsupported = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(tmp_path / "cache")},
        sys_platform="darwin",
        machine="x86_64",
        opener=lambda _u, _m, _t: (_ for _ in ()).throw(AssertionError("should not download")),
    )
    assert unsupported["ok"] is False
    assert unsupported["status"] == "unsupported"
    assert (
        "camp-cite-cli kernel (harvard_ctr, apa7, and harvard_au) is not available"
        in unsupported["message"]
    )
    assert "Only Australian/UNSW Harvard" not in unsupported["message"]

    payload = b"MZ-fake-windows-binary"
    manifest = _make_manifest_for_bytes(payload)
    monkeypatch.setattr(camp_cite_bin, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)

    ads_calls: list[Path] = []
    monkeypatch.setattr(
        camp_cite_bin,
        "_clear_windows_zone_identifier",
        lambda path: (ads_calls.append(Path(path)), True)[1],
    )

    class _WinResp:
        status = 200

        def __enter__(self) -> _WinResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return payload

    res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(tmp_path / "win-cache")},
        sys_platform="win32",
        machine="AMD64",
        opener=lambda _u, _m, _t: _WinResp(),
    )
    assert res["ok"] is True
    assert res["platform"] == "windows-x64"
    assert ads_calls == [Path(res["path"])]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink semantics")
def test_camp_cite_bin_refuses_symlink_cache_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import camp_cite_bin

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "sym-cache"
    link_dir.symlink_to(real_dir)

    res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(link_dir)},
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _u, _m, _t: (_ for _ in ()).throw(AssertionError("must refuse before fetch")),
    )
    assert res["ok"] is False
    assert res["reason"] == "symlink_refused"


def test_vnext_health_reports_camp_cite_kernel_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator
    from essay_writer.diagnostics.vnext_health import vnext_essay_health

    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)
    locator.clear_verified_hash_cache()

    report = vnext_essay_health()
    kernel = report["camp_cite_kernel"]
    assert kernel["manifest_version"] == "0.6.3"
    assert kernel["manifest_tag"] == "v0.6.3"
    assert kernel["status"] in {"missing", "unsupported"}
    if kernel["platform"] is not None:
        assert kernel["status"] == "missing"
        assert str(tmp_path / "empty-cache") in kernel["resolved_path"]


def test_third_party_and_licenses_packaging_metadata() -> None:
    third_party = ROOT / "THIRD_PARTY.md"
    lgpl = ROOT / "LICENSES" / "LGPL-3.0.txt"
    gpl = ROOT / "LICENSES" / "GPL-3.0.txt"
    assert third_party.is_file()
    assert lgpl.is_file()
    assert gpl.is_file()

    tp_text = third_party.read_text(encoding="utf-8")
    for required in (
        "camp-cite-lean",
        "v0.6.3",
        "002718fc38b33a142628b4de198582815ea24f11",
        "leanprover/lean4:v4.37.1",
        "libuv",
        "mimalloc",
        "libgmp",
        "lake build camp-cite-cli",
        "LICENSES/LGPL-3.0.txt",
        "LICENSES/GPL-3.0.txt",
    ):
        assert required in tp_text, required

    lgpl_text = lgpl.read_text(encoding="utf-8")
    gpl_text = gpl.read_text(encoding="utf-8")
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl_text
    assert "Version 3, 29 June 2007" in lgpl_text
    assert len(lgpl_text) > 7000
    assert "GNU GENERAL PUBLIC LICENSE" in gpl_text
    assert "Version 3, 29 June 2007" in gpl_text
    assert len(gpl_text) > 30000

    manifest_in = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "include THIRD_PARTY.md" in manifest_in
    assert "graft LICENSES" in manifest_in

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    license_files = pyproject["project"]["license-files"]
    assert "LICENSE" in license_files
    assert "THIRD_PARTY.md" in license_files
    assert "LICENSES/*" in license_files


def test_describe_lean_kernel_status_all_four_states_zero_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    good = b"verified-kernel-bytes"
    manifest = _make_manifest_for_bytes(good)
    monkeypatch.setattr(locator, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(
        locator.subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("health must not spawn")),
    )
    locator.clear_verified_hash_cache()

    unsupported = locator.describe_lean_kernel_status(
        env={}, sys_platform="darwin", machine="x86_64"
    )
    assert unsupported["status"] == "unsupported"
    assert unsupported["ok"] is False
    assert (
        "camp-cite-cli kernel (harvard_ctr, apa7, and harvard_au) is not available"
        in unsupported["message"]
    )
    assert "Only Australian/UNSW Harvard" not in unsupported["message"]

    cache_root = tmp_path / "cache"
    missing = locator.describe_lean_kernel_status(
        env={"CAMP_CITE_CACHE_DIR": str(cache_root)},
        sys_platform="darwin",
        machine="arm64",
    )
    assert missing["status"] == "missing"
    assert missing["ok"] is False

    bin_path = cache_root / "v0.1.0" / "camp-cite-cli-macos-arm64"
    bin_path.parent.mkdir(parents=True)
    bin_path.write_bytes(good)
    verified = locator.describe_lean_kernel_status(
        env={"CAMP_CITE_CACHE_DIR": str(cache_root)},
        sys_platform="darwin",
        machine="arm64",
    )
    assert verified["status"] == "verified"
    assert verified["ok"] is True

    bin_path.write_bytes(b"corrupted-bytes")
    bad = locator.describe_lean_kernel_status(
        env={"CAMP_CITE_CACHE_DIR": str(cache_root)},
        sys_platform="darwin",
        machine="arm64",
    )
    assert bad["status"] == "unverified"
    assert bad["reason"] == "hash_mismatch"

    unpinned = locator.describe_lean_kernel_status(
        env={"CAMP_CITE_CLI_PATH": str(bin_path), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
        sys_platform="darwin",
        machine="arm64",
    )
    assert unpinned["status"] == "unverified"
    assert unpinned["reason"] == "unpinned_override"


def test_run_camp_cite_cli_error_and_timeout_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator as locator

    fake_bin = tmp_path / "cli"
    fake_bin.write_bytes(b"x")

    def fail_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args=argv, returncode=2, stdout=b"", stderr=b"boom")

    monkeypatch.setattr(locator.subprocess, "run", fail_run)
    with pytest.raises(locator.LeanKernelUnavailableError) as fail_exc:
        locator.run_camp_cite_cli(b"{}", binary_path=fake_bin)
    assert fail_exc.value.code == "execution_failed"
    assert "boom" in str(fail_exc.value)

    def timeout_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(argv, 1.0)

    monkeypatch.setattr(locator.subprocess, "run", timeout_run)
    with pytest.raises(locator.LeanKernelUnavailableError) as to_exc:
        locator.run_camp_cite_cli(b"{}", binary_path=fake_bin, timeout_s=1.0)
    assert to_exc.value.code == "execution_failed"
    assert "timed out" in str(to_exc.value)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://github.com/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0/bin",
        "https://github.com:8443/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0/bin",
        "https://"
        + "user"
        + "@"
        + "github.com/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0/bin",
        "https://evil.example/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0/bin",
        "https://github.com/other/repo/releases/download/v0.1.0/bin",
        "https://github.com/4zhmv6zvj2-afk/camp-cite-lean/releases/download/v0.1.0/../evil",
    ],
)
def test_camp_cite_bin_rejects_unsafe_release_urls(bad_url: str) -> None:
    from essay_writer.install import camp_cite_bin

    with pytest.raises(ValueError):
        camp_cite_bin._checked_release_url(bad_url)


def test_camp_cite_bin_cleans_staging_on_oversize_and_http_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import camp_cite_bin

    manifest = _make_manifest_for_bytes(b"small")
    monkeypatch.setattr(camp_cite_bin, "load_lean_manifest", lambda: manifest)
    monkeypatch.setattr(camp_cite_bin, "_DOWNLOAD_SIZE_MARGIN_BYTES", 4)

    cache_root = tmp_path / "cache"
    env = {"CAMP_CITE_CACHE_DIR": str(cache_root)}

    class _OversizeResp:
        status = 200

        def __init__(self) -> None:
            self._buf = io.BytesIO(b"0123456789abcdef")

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def __enter__(self) -> _OversizeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    over = camp_cite_bin.ensure_camp_cite_cli(
        env=env,
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _u, _m, _t: _OversizeResp(),
    )
    assert over["ok"] is False
    assert over["reason"] == "download_failed"
    assert list((cache_root / "v0.1.0").glob("*.tmp")) == []

    class _Http404Resp:
        status = 404

        def read(self) -> bytes:
            return b"not found"

        def __enter__(self) -> _Http404Resp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    not_found = camp_cite_bin.ensure_camp_cite_cli(
        env=env,
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _u, _m, _t: _Http404Resp(),
    )
    assert not_found["ok"] is False
    assert not_found["reason"] == "download_failed"
    assert list((cache_root / "v0.1.0").glob("*.tmp")) == []


def test_install_and_update_hooks_respect_skip_network_and_callbacks() -> None:
    from essay_writer.install import camp_cite_bin

    custom = {"ok": True, "status": "verified", "installed": True}
    assert camp_cite_bin.ensure_for_install(installer=lambda: custom) == custom
    assert camp_cite_bin.ensure_for_update(refresher=lambda: custom) == custom

    ro_install = camp_cite_bin.ensure_for_install(skip_network=True)
    assert "status" in ro_install
    assert "manifest_version" in ro_install
    ro_update = camp_cite_bin.ensure_for_update(injected=(object(), None))
    assert "status" in ro_update
    assert "manifest_version" in ro_update


def test_camp_cite_bin_handles_filesystem_oserror_and_cleans_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import camp_cite_bin

    payload = b"valid-bytes-for-replace-failure"
    manifest = _make_manifest_for_bytes(payload)
    monkeypatch.setattr(camp_cite_bin, "load_lean_manifest", lambda: manifest)

    def fail_replace(_src: Path, _dst: Path) -> None:
        raise OSError("simulated disk full")

    monkeypatch.setattr(camp_cite_bin.durable, "atomic_replace", fail_replace)

    class _OkResp:
        status = 200

        def read(self) -> bytes:
            return payload

        def __enter__(self) -> _OkResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    cache_root = tmp_path / "cache"
    res = camp_cite_bin.ensure_camp_cite_cli(
        env={"CAMP_CITE_CACHE_DIR": str(cache_root)},
        sys_platform="darwin",
        machine="arm64",
        opener=lambda _u, _m, _t: _OkResp(),
    )
    assert res["ok"] is False
    assert res["reason"] == "install_failed"
    assert "disk full" in res["message"]
    assert list((cache_root / "v0.1.0").glob("*.tmp")) == []


def test_install_uploaded_copy_and_apply_update_populate_camp_cite_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tarfile

    from essay_writer.install import first_run_install, update

    project_dir = tmp_path / "pkg"
    project_dir.mkdir()
    (project_dir / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "99.0.0"\n', encoding="utf-8"
    )
    (project_dir / "requirements-runtime.txt").write_text("mcp==2.3.0\n", encoding="utf-8")
    (project_dir / "requirements-build.txt").write_text("setuptools==84.2.1\n", encoding="utf-8")
    (project_dir / "src" / "essay_writer").mkdir(parents=True)

    monkeypatch.setattr(first_run_install, "_ensure_prompt", lambda _root: True)
    monkeypatch.setattr(
        first_run_install,
        "ensure_grok",
        lambda **_kw: {"ok": True, "installed": False, "reason": "skipped"},
    )
    monkeypatch.setattr(
        first_run_install,
        "install_self_check",
        lambda: {"ok": True, "tool": "essay_health", "alive": True, "tool_count": 7},
    )
    monkeypatch.setattr(
        first_run_install.mac_handoff,
        "attach_friend_upgrade_fo_card",
        lambda payload, **_kw: payload,
    )
    fake_cli_status = {"ok": True, "status": "verified", "installed": True, "version": "0.1.0"}
    installed = first_run_install.install_uploaded_copy(
        project_dir,
        attach=False,
        pip_runner=lambda _cmd, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        path_exposer=lambda: None,
        camp_cite_installer=lambda: fake_cli_status,
    )
    assert installed["ok"] is True
    assert installed["camp_cite_cli"] == fake_cli_status

    archive_path = tmp_path / "essay_writer-99.0.0.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tf:
        tf.add(project_dir, arcname="essay_writer-99.0.0")
    archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    sums_text = f"{archive_sha}  essay_writer-99.0.0.tar.gz\n"
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(tmp_path / "update.lock"))
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    monkeypatch.setattr(update, "is_dsh_managed_runtime", lambda: False)

    def fake_dl(url: str, dest: Path) -> None:
        if url.endswith("SHA256SUMS"):
            dest.write_text(sums_text, encoding="utf-8")
        else:
            dest.write_bytes(archive_path.read_bytes())

    updated = update.apply_update(
        fetcher=lambda _url: {
            "tag_name": "v99.0.0",
            "html_url": "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/tag/v99.0.0",
            "assets": [
                {
                    "name": "essay_writer-99.0.0.tar.gz",
                    "browser_download_url": "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v99.0.0/essay_writer-99.0.0.tar.gz",
                },
                {
                    "name": "SHA256SUMS",
                    "browser_download_url": "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v99.0.0/SHA256SUMS",
                },
            ],
        },
        downloader=fake_dl,
        pip_runner=lambda _cmd, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: {
            "ok": True,
            "alive": True,
            "version": "99.0.0",
            "doors": [{"id": "vnext.project"}],
        },
        antigravity_refresher=lambda: None,
        dsh_refresher=lambda: None,
        camp_cite_refresher=lambda: fake_cli_status,
    )
    assert updated["ok"] is True
    assert updated["camp_cite_cli"] == fake_cli_status
