"""Check the GitHub release and upgrade this copy in place.

The checks are hermetic: the release JSON, the archive, pip, and essay_health
are injected, so no test reaches GitHub or changes the environment.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from essay_writer.install import update

CURRENT = "1.2.4"
LATEST = "9.9.9"


def _release(tag: str = "v9.9.9", *, with_assets: bool = True) -> dict:
    assets = []
    if with_assets:
        assets = [
            {
                "name": f"essay_writer-{LATEST}.tar.gz",
                "browser_download_url": f"https://example.org/essay_writer-{LATEST}.tar.gz",
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": "https://example.org/SHA256SUMS",
            },
        ]
    return {"tag_name": tag, "html_url": "https://example.org/release", "assets": assets}


def _sdist_bytes(tmp_path: Path) -> bytes:
    root = tmp_path / f"essay_writer-{LATEST}"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "9.9.9"\n', encoding="utf-8"
    )
    (root / "requirements-build.txt").write_text("", encoding="utf-8")
    (root / "requirements-runtime.txt").write_text("", encoding="utf-8")
    archive = tmp_path / f"essay_writer-{LATEST}.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(root, arcname=root.name)
    return archive.read_bytes()


def _health_payload(version: str) -> dict:
    """An essay_health payload as the official door returns it."""
    return {
        "ok": True,
        "alive": True,
        "version": version,
        "doors": [{"id": "essay_health", "tool": "essay_health"}],
    }


def test_version_compare_reads_a_tag_and_ignores_noise():
    assert update.version_tuple("v1.2.5") == (1, 2, 5)
    assert update.version_tuple("1.2.5") == (1, 2, 5)
    assert update.version_tuple("release") is None
    assert update.is_newer("1.2.10", "1.2.9")
    assert update.is_newer("1.10.0", "1.9.9")
    assert not update.is_newer("1.2.4", "1.2.4")
    assert not update.is_newer("1.2.3", "1.2.4")


def test_check_update_names_the_newer_release(monkeypatch):
    monkeypatch.setattr(update, "__version__", CURRENT)
    body = update.check_update(lambda url: _release())
    assert body["ok"] is True
    assert body["current"] == CURRENT
    assert body["latest"] == LATEST
    assert body["update_available"] is True
    assert body["url"] == "https://example.org/release"
    assert {asset["name"] for asset in body["assets"]} == {
        f"essay_writer-{LATEST}.tar.gz",
        "SHA256SUMS",
    }


def test_check_update_reports_an_unreachable_release(monkeypatch):
    monkeypatch.setattr(update, "__version__", CURRENT)

    def refused(url):
        raise update.UpdateError("the release check returned HTTP 403")

    def feed_refused(url):
        raise update.UpdateError("the release feed returned HTTP 403")

    body = update.check_update(refused, feed_fetcher=feed_refused)
    assert body["ok"] is False
    assert "403" in body["reason"]
    assert body["url"] == update.RELEASES_PAGE


def test_check_update_keeps_the_current_copy(monkeypatch):
    monkeypatch.setattr(update, "__version__", LATEST)
    body = update.check_update(lambda url: _release(tag=f"v{LATEST}"))
    assert body["update_available"] is False


def test_feed_tag_reads_a_normal_atom_entry():
    feed = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        "<title>v9.9.9</title>"
        '<link rel="alternate" type="text/html" '
        'href="https://github.com/4zhmv6zvj2-afk/grokbot-essay-writer/releases/tag/v9.9.9"/>'
        "</entry></feed>"
    )
    assert update._feed_tag(feed) == LATEST


def test_feed_tag_ignores_a_note_that_appears_before_the_link():
    feed = (
        "<feed><title>Also see releases/tag/v8.8.8</title><entry>"
        "<content>Ship notes mention releases/tag/v1.2.3 before the real link.</content>"
        '<link rel="alternate" '
        'href="https://github.com/4zhmv6zvj2-afk/grokbot-essay-writer/releases/tag/v1.2.12"/>'
        "</entry>"
        '<entry><link rel="alternate" '
        'href="https://github.com/4zhmv6zvj2-afk/grokbot-essay-writer/releases/tag/v9.9.9"/>'
        "</entry></feed>"
    )
    assert update._feed_tag(feed) == "1.2.12"


def test_feed_tag_rejects_a_prerelease_suffix():
    feed = (
        '<feed><entry><link rel="alternate" '
        'href="https://github.com/org/repo/releases/tag/v1.2.12-rc1"/>'
        "</entry></feed>"
    )
    assert update._feed_tag(feed) is None
    longer = (
        '<feed><entry><link rel="alternate" '
        'href="https://github.com/org/repo/releases/tag/v1.2.12/notes"/>'
        "</entry></feed>"
    )
    assert update._feed_tag(longer) is None


def test_feed_tag_rejects_malformed_or_missing_xml():
    assert update._feed_tag("") is None
    assert update._feed_tag("<feed>") is None
    assert update._feed_tag("not xml") is None
    assert update._feed_tag("<feed><entry><title>v9.9.9</title></entry></feed>") is None
    missing_href = '<feed><entry><link rel="alternate"/></entry></feed>'
    assert update._feed_tag(missing_href) is None
    declared = '<!DOCTYPE feed [<!ENTITY x "v9.9.9">]><feed>&x;</feed>'
    assert update._feed_tag(declared) is None


def test_check_update_falls_back_to_the_releases_feed(monkeypatch):
    monkeypatch.setattr(update, "__version__", CURRENT)

    def refused(url):
        raise update.UpdateError("the release check returned HTTP 403")

    feed = (
        "<feed><entry><title>v9.9.9</title>"
        '<link href="https://github.com/4zhmv6zvj2-afk/grokbot-essay-writer/releases/tag/v9.9.9"/>'
        "</entry></feed>"
    )
    body = update.check_update(refused, feed_fetcher=lambda url: feed)
    assert body["ok"] is True
    assert body["latest"] == LATEST
    assert body["update_available"] is True
    assets = {asset["name"]: asset["url"] for asset in body["assets"]}
    assert f"essay_writer-{LATEST}.tar.gz" in assets
    assert assets["SHA256SUMS"].endswith(f"/v{LATEST}/SHA256SUMS")


def test_check_update_reports_when_both_sources_fail(monkeypatch):
    monkeypatch.setattr(update, "__version__", CURRENT)

    def refused(url):
        raise update.UpdateError("the release check returned HTTP 403")

    def feed_refused(url):
        raise update.UpdateError("the release feed returned HTTP 403")

    body = update.check_update(refused, feed_fetcher=feed_refused)
    assert body["ok"] is False
    assert "403" in body["reason"]


def test_apply_refuses_a_developer_checkout(monkeypatch):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: True)
    body = update.apply_update(fetcher=lambda url: _release())
    assert body["ok"] is False
    assert body["updated"] is False
    assert "source checkout" in body["reason"].casefold()
    assert "git pull" in body["reason"]


def test_apply_says_up_to_date(monkeypatch):
    monkeypatch.setattr(update, "__version__", LATEST)
    body = update.apply_update(fetcher=lambda url: _release(tag=f"v{LATEST}"))
    assert body["ok"] is True
    assert body["updated"] is False
    assert body["reason"] == "up-to-date"


def test_download_refuses_a_non_github_asset_host(monkeypatch, tmp_path):
    seen: list[str] = []

    def fake(url, **kwargs):
        seen.append(url)
        return update.safe_url.Response(200, {}, b"archive")

    monkeypatch.setattr(update.safe_url, "open_url", fake)
    with pytest.raises(update.UpdateError, match=r"evil\.example"):
        update._download("https://evil.example/essay_writer-9.9.9.tar.gz", tmp_path / "asset")
    with pytest.raises(update.UpdateError, match=r"github\.com"):
        update._download("http://github.com/owner/repo/archive.tar.gz", tmp_path / "asset")
    assert seen == []


@pytest.mark.parametrize(
    "host",
    [
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    ],
)
def test_download_accepts_a_github_asset_host(monkeypatch, tmp_path, host):
    seen: list[str] = []

    def fake(url, **kwargs):
        seen.append(url)
        return update.safe_url.Response(200, {}, b"archive")

    monkeypatch.setattr(update.safe_url, "open_url", fake)
    dest = tmp_path / "asset"
    url = f"https://{host}/{update.REPO}/releases/download/v9.9.9/file.tar.gz"
    update._download(url, dest)
    assert seen == [url]
    assert dest.read_bytes() == b"archive"


def test_sum_for_refuses_a_conflicting_or_unusable_entry():
    name = f"essay_writer-{LATEST}.tar.gz"
    real = "ab" * 32
    other = "cd" * 32
    assert update._sum_for(f"{real}  {name}\n{real}  *{name}\n", name) == real
    assert update._sum_for(f"{real}  {name}.evil\n", name) is None
    with pytest.raises(update.UpdateError, match="conflicting"):
        update._sum_for(f"{real}  {name}\n{other}  {name}\n", name)
    with pytest.raises(update.UpdateError, match="unusable"):
        update._sum_for(f"deadbeef  {name}\n{real}  {name}\n", name)


def test_apply_refuses_conflicting_checksums(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    real = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(
                f"{real}  essay_writer-{LATEST}.tar.gz\n{'cd' * 32}  essay_writer-{LATEST}.tar.gz\n",
                encoding="utf-8",
            )
        else:
            path.write_bytes(archive_bytes)

    pip_calls: list[list[str]] = []
    body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: pip_calls.append(command) or {"returncode": 0},
    )
    assert body["ok"] is False
    assert "conflicting" in body["reason"]
    assert pip_calls == []


def test_apply_refuses_a_checksum_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{'0' * 64}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    pip_calls: list[list[str]] = []

    def pip_runner(command, cwd):
        pip_calls.append(command)
        return {"returncode": 0, "stdout": "", "stderr": ""}

    body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=pip_runner,
    )
    assert body["ok"] is False
    assert body["updated"] is False
    assert "SHA-256" in body["reason"]
    assert pip_calls == []


def test_apply_installs_the_archive_and_checks_health(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    calls: list[tuple[list[str], Path]] = []

    def pip_runner(command, cwd):
        calls.append((command, Path(cwd)))
        return {"returncode": 0, "stdout": "", "stderr": ""}

    body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=pip_runner,
        health_runner=lambda: _health_payload(LATEST),
    )
    assert body["ok"] is True
    assert body["updated"] is True
    assert body["from"] == CURRENT
    assert body["to"] == LATEST
    assert body["signature_verified"] is False
    assert body["restart_required"] is True
    assert "--require-hashes" in calls[0][0]
    assert "requirements-build.txt" in calls[0][0]
    assert "-r" in calls[0][0]
    assert "--no-deps" in calls[1][0]
    assert "--no-build-isolation" in calls[1][0]
    assert "--upgrade" in calls[1][0]
    assert calls[1][1].name == f"essay_writer-{LATEST}"


_HOLD_LOCK = """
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
    durable.try_flock_nonblocking(fd)
    print("held", flush=True)
    sys.stdin.readline()
    durable.unlock_fd(fd)
finally:
    durable.os.close(fd)
"""

_PROBE_LOCK = """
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
    except OSError:
        print("busy")
    else:
        print("acquired")
        durable.unlock_fd(fd)
finally:
    durable.os.close(fd)
"""


def _lock_child_env() -> dict[str, str]:
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (src, existing) if part)
    return env


def _probe_lock(path: Path) -> str:
    probe = subprocess.run(
        [sys.executable, "-c", _PROBE_LOCK, str(path)],
        env=_lock_child_env(),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return probe.stdout.strip()


def test_a_second_update_is_refused_and_the_lock_is_released(monkeypatch, tmp_path):
    """Another process holding the lock stops the install, and a failed install releases it."""
    lock = tmp_path / "update.lock"
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(lock))
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD_LOCK, str(lock)],
        env=_lock_child_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    pip_calls: list[str] = []
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        blocked = update.apply_update(
            fetcher=lambda url: _release(),
            downloader=download,
            pip_runner=lambda command, cwd: pip_calls.append("pip") or {"returncode": 0},
            health_runner=lambda: _health_payload(LATEST),
        )
    finally:
        if holder.stdin is not None:
            holder.stdin.close()
        if holder.stdout is not None:
            holder.stdout.close()
        holder.wait(timeout=5)
    assert blocked["ok"] is False
    assert blocked["reason"] == "another update is already running"
    assert pip_calls == []

    def pip_runner(command, cwd):
        pip_calls.append(_probe_lock(lock))
        return {"returncode": 1, "stdout": "", "stderr": ""}

    failed = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=pip_runner,
        health_runner=lambda: _health_payload(LATEST),
    )
    assert failed["ok"] is False
    assert "did not finish" in failed["reason"]
    assert pip_calls == ["busy"]
    assert _probe_lock(lock) == "acquired"


def test_apply_reports_a_partial_install_when_the_second_pip_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    def pip_runner(command, cwd):
        if "--require-hashes" in command:
            return {"returncode": 0, "stdout": "", "stderr": ""}
        return {"returncode": 1, "stdout": "", "stderr": "package install failed"}

    body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=pip_runner,
        health_runner=lambda: _health_payload(LATEST),
    )
    assert body["ok"] is False
    assert body["updated"] is False
    assert body["environment_changed"] is True
    assert body["rolled_back"] is False
    assert "not rolled back" in body["reason"]
    assert len(body["pip"]) == 2


def test_apply_refuses_when_health_names_the_old_version(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(CURRENT),
    )
    assert body["ok"] is False
    assert body["updated"] is False
    assert body["installed"] is True
    assert body["environment_changed"] is True
    assert body["rolled_back"] is False
    assert "new version" in body["reason"]
    assert "on disk but unverified" in body["reason"]


def test_the_cli_prints_the_check(monkeypatch, capsys):
    from essay_writer import server

    monkeypatch.setattr(update, "check_update", lambda: {"ok": True, "latest": LATEST})
    server.main(["--check-update"])
    printed = json.loads(capsys.readouterr().out)
    assert printed["latest"] == LATEST


def test_a_symlink_in_the_archive_is_refused(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        link = tarfile.TarInfo("essay_writer-9.9.9/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        bundle.addfile(link)
    with pytest.raises(update.UpdateError):
        with tarfile.open(archive, "r:gz") as bundle:
            update._safe_extract(bundle, tmp_path / "out")


def _release_with_sigstore(tag: str = "v9.9.9") -> dict:
    payload = _release(tag=tag, with_assets=True)
    payload["assets"].append(
        {
            "name": update.SIGSTORE_BUNDLE_NAME,
            "browser_download_url": f"https://example.org/{update.SIGSTORE_BUNDLE_NAME}",
        }
    )
    return payload


def test_apply_verify_signature_verifies_bundle_before_install(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        elif path.name == update.SIGSTORE_BUNDLE_NAME:
            path.write_text(
                '{"mediaType":"application/vnd.dev.sigstore.bundle.v0.3+json"}', encoding="utf-8"
            )
        else:
            path.write_bytes(archive_bytes)

    verified: list[tuple[str, str]] = []

    def verifier(artifact: Path, bundle: Path) -> None:
        assert artifact.is_file()
        assert bundle.is_file()
        verified.append((artifact.name, bundle.name))

    body = update.apply_update(
        verify_signature=True,
        fetcher=lambda url: _release_with_sigstore(),
        downloader=download,
        signature_verifier=verifier,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(LATEST),
    )
    assert body["ok"] is True
    assert body["updated"] is True
    assert body["signature_verified"] is True
    assert verified == [("SHA256SUMS", update.SIGSTORE_BUNDLE_NAME)]


def test_apply_verify_signature_refuses_missing_bundle_or_bad_signature(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    pip_calls: list[list[str]] = []

    missing = update.apply_update(
        verify_signature=True,
        fetcher=lambda url: _release(),
        pip_runner=lambda command, cwd: pip_calls.append(command) or {"returncode": 0},
    )
    assert missing["ok"] is False
    assert missing["updated"] is False
    assert update.SIGSTORE_BUNDLE_NAME in missing["reason"]
    assert pip_calls == []

    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path):
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        elif path.name == update.SIGSTORE_BUNDLE_NAME:
            path.write_text("{}", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    def failing_verifier(artifact: Path, bundle: Path) -> None:
        raise update.UpdateError("cosign did not verify SHA256SUMS")

    bad = update.apply_update(
        verify_signature=True,
        fetcher=lambda url: _release_with_sigstore(),
        downloader=download,
        signature_verifier=failing_verifier,
        pip_runner=lambda command, cwd: pip_calls.append(command) or {"returncode": 0},
    )
    assert bad["ok"] is False
    assert bad["updated"] is False
    assert "cosign did not verify" in bad["reason"]
    assert pip_calls == []


def test_verify_cosign_bundle_requires_cosign_and_pins_identity(monkeypatch, tmp_path):
    artifact = tmp_path / "SHA256SUMS"
    bundle = tmp_path / update.SIGSTORE_BUNDLE_NAME
    artifact.write_text("abc", encoding="utf-8")
    bundle.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(update.shutil, "which", lambda name: None)
    with pytest.raises(update.UpdateError, match="omit --verify-signature"):
        update._verify_cosign_bundle(artifact, bundle)

    seen_argv: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        seen_argv.append(argv)

        class _Result:
            returncode = 0
            stdout = "Verified OK\n"
            stderr = ""

        return _Result()

    monkeypatch.setattr(update.shutil, "which", lambda name: "/usr/local/bin/cosign")
    monkeypatch.setattr(update.subprocess, "run", fake_run)
    update._verify_cosign_bundle(artifact, bundle)
    assert seen_argv == [
        [
            "/usr/local/bin/cosign",
            "verify-blob",
            "--bundle",
            str(bundle),
            "--certificate-identity",
            update.CERTIFICATE_IDENTITY,
            "--certificate-oidc-issuer",
            update.CERTIFICATE_OIDC_ISSUER,
            str(artifact),
        ]
    ]

    def fail_run(argv, **_kwargs):
        class _Result:
            returncode = 1
            stdout = ""
            stderr = "bad signature"

        return _Result()

    monkeypatch.setattr(update.subprocess, "run", fail_run)
    with pytest.raises(update.UpdateError, match="bad signature"):
        update._verify_cosign_bundle(artifact, bundle)


def test_server_main_parses_update_verify_signature_flags(monkeypatch, capsys):
    from essay_writer import server

    calls: list[tuple[bool, bool]] = []

    def fake_apply_update(*, force: bool = False, verify_signature: bool = False) -> dict:
        calls.append((force, verify_signature))
        return {"ok": True, "updated": False, "latest": LATEST}

    monkeypatch.setattr(update, "apply_update", fake_apply_update)

    server.main(["--update", "--verify-signature"])
    capsys.readouterr()
    server.main(["--update", "--force", "--verify-signature"])
    capsys.readouterr()
    server.main(["--update", "--verify-signature", "--force"])
    capsys.readouterr()
    assert calls == [(False, True), (True, True), (True, True)]

    with pytest.raises(SystemExit, match="usage: essay-writer"):
        server.main(["--update", "--verify-signature", "--verify-signature"])


def test_update_lock_private_dir_and_rejects_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UPDATE_LOCK", raising=False)
    monkeypatch.setattr(update.tempfile, "gettempdir", lambda: str(tmp_path))
    lock_path = update._lock_path()
    assert lock_path.parent != tmp_path
    with update._update_lock():
        assert lock_path.is_file()
        if sys.platform != "win32":
            assert stat.S_IMODE(lock_path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

    sym_target = tmp_path / "real.lock"
    sym_target.write_bytes(b"")
    sym_lock = tmp_path / "sym.lock"
    sym_lock.symlink_to(sym_target)
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(sym_lock))
    with pytest.raises(update.UpdateError, match="symbolic link"):
        with update._update_lock():
            pass


def test_repo_and_certificate_identity_point_to_essay_writer() -> None:
    assert update.REPO == "4zhmv6zvj2-afk/essay-writer"
    assert (
        update.CERTIFICATE_IDENTITY
        == "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main"
    )


def test_refresh_antigravity_plugin_skips_when_absent_and_refreshes_when_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin_dir = tmp_path / ".gemini" / "config" / "plugins" / "essay-writer"
    monkeypatch.setattr(update, "default_antigravity_plugin_dir", lambda: plugin_dir)

    # Absent plugin dir -> no-op (returns None, does not invoke subprocess).
    assert update._refresh_antigravity_plugin() is None

    # Installed plugin with reviewer -> invokes --attach-antigravity and pins interpreter.
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text('{"name": "essay-writer"}\n', encoding="utf-8")
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"essay-writer": {}, "essay-reviewer": {}}}),
        encoding="utf-8",
    )
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(argv, **kwargs):
        seen.append((list(argv), dict(kwargs.get("env") or {})))

        class _Result:
            returncode = 0
            stdout = json.dumps({"ok": True, "host": "antigravity", "written": ["plugin.json"]})
            stderr = ""

        return _Result()

    monkeypatch.setattr(update.subprocess, "run", fake_run)
    refreshed = update._refresh_antigravity_plugin()
    assert refreshed == {"ok": True, "host": "antigravity", "written": ["plugin.json"]}
    assert seen[0][0] == [sys.executable, "-m", "essay_writer", "--attach-antigravity"]
    assert seen[0][1]["ESSAY_WRITER_INTERPRETER"] == sys.executable

    # Installed plugin without reviewer -> preserves --no-reviewer.
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"essay-writer": {}}}),
        encoding="utf-8",
    )
    seen.clear()
    update._refresh_antigravity_plugin()
    assert seen[0][0] == [
        sys.executable,
        "-m",
        "essay_writer",
        "--attach-antigravity",
        "--no-reviewer",
    ]

    # Symlinked plugin dir -> refused.
    sym_dir = tmp_path / "sym-plugin"
    sym_dir.symlink_to(plugin_dir)
    monkeypatch.setattr(update, "default_antigravity_plugin_dir", lambda: sym_dir)
    bad = update._refresh_antigravity_plugin()
    assert bad is not None and bad["ok"] is False
    assert "symbolic link" in bad["reason"]


def test_apply_update_reports_antigravity_plugin_refresh_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path) -> None:
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    ok_body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(LATEST),
        antigravity_refresher=lambda: {"ok": True, "host": "antigravity"},
        dsh_refresher=lambda: None,
    )
    assert ok_body["ok"] is True
    assert ok_body["updated"] is True
    assert ok_body["antigravity_plugin"] == {"ok": True, "host": "antigravity"}

    fail_body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(LATEST),
        antigravity_refresher=lambda: {"ok": False, "reason": "disk full"},
        dsh_refresher=lambda: None,
    )
    assert fail_body["ok"] is False
    assert fail_body["updated"] is False
    assert fail_body["installed"] is True
    assert fail_body["environment_changed"] is True
    assert fail_body["rolled_back"] is False
    assert fail_body["antigravity_plugin"] == {"ok": False, "reason": "disk full"}


def test_refresh_dsh_plugin_skips_when_absent_and_refreshes_when_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin_dir = tmp_path / ".essay-writer" / "dsh-plugin"
    monkeypatch.setattr(update, "default_dsh_plugin_dir", lambda: plugin_dir)

    # Absent bundle dir -> no-op (returns None, does not invoke subprocess).
    assert update._refresh_dsh_plugin() is None

    # Installed bundle with reviewer -> invokes --attach-dsh and pins interpreter.
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "package.json").write_text(
        '{"name": "@local/essay-writer-mcp"}\n', encoding="utf-8"
    )
    (plugin_dir / "cordis.patch.yml").write_text(
        "- insert:\n"
        "    - id: essay-writer-mcp\n"
        "      serverName: essay_writer\n"
        "    - id: essay-writer-reviewer-mcp\n"
        "      serverName: essay_reviewer\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    seen: list[tuple[list[str], dict[str, str], str | None, str | None]] = []

    def fake_run(argv, **kwargs):
        seen.append(
            (
                list(argv),
                dict(kwargs.get("env") or {}),
                kwargs.get("encoding"),
                kwargs.get("errors"),
            )
        )

        class _Result:
            returncode = 0
            stdout = json.dumps({"ok": True, "host": "dsh", "written": ["package.json"]})
            stderr = ""

        return _Result()

    monkeypatch.setattr(update.subprocess, "run", fake_run)
    refreshed = update._refresh_dsh_plugin()
    assert refreshed == {"ok": True, "host": "dsh", "written": ["package.json"]}
    assert seen[0][0] == [sys.executable, "-m", "essay_writer", "--attach-dsh"]
    assert seen[0][1]["ESSAY_WRITER_INTERPRETER"] == sys.executable
    assert seen[0][2] == "utf-8"
    assert seen[0][3] == "replace"

    # Installed bundle without reviewer -> preserves --no-reviewer.
    (plugin_dir / "cordis.patch.yml").write_text(
        "- insert:\n    - id: essay-writer-mcp\n      serverName: essay_writer\n",
        encoding="utf-8",
    )
    seen.clear()
    update._refresh_dsh_plugin()
    assert seen[0][0] == [
        sys.executable,
        "-m",
        "essay_writer",
        "--attach-dsh",
        "--no-reviewer",
    ]

    # Symlinked bundle dir -> refused.
    sym_dir = tmp_path / "sym-dsh-plugin"
    sym_dir.symlink_to(plugin_dir)
    monkeypatch.setattr(update, "default_dsh_plugin_dir", lambda: sym_dir)
    bad = update._refresh_dsh_plugin()
    assert bad is not None and bad["ok"] is False
    assert "symbolic link" in bad["reason"]


def test_apply_update_reports_dsh_plugin_refresh_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(url, path: Path) -> None:
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-{LATEST}.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    ok_body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(LATEST),
        antigravity_refresher=lambda: None,
        dsh_refresher=lambda: {"ok": True, "host": "dsh"},
    )
    assert ok_body["ok"] is True
    assert ok_body["updated"] is True
    assert ok_body["dsh_plugin"] == {"ok": True, "host": "dsh"}

    fail_body = update.apply_update(
        fetcher=lambda url: _release(),
        downloader=download,
        pip_runner=lambda command, cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload(LATEST),
        antigravity_refresher=lambda: {"ok": True, "host": "antigravity"},
        dsh_refresher=lambda: {"ok": False, "reason": "profile locked"},
    )
    assert fail_body["ok"] is False
    assert fail_body["updated"] is False
    assert fail_body["installed"] is True
    assert fail_body["environment_changed"] is True
    assert fail_body["rolled_back"] is False
    assert fail_body["antigravity_plugin"] == {"ok": True, "host": "antigravity"}
    assert fail_body["dsh_plugin"] == {"ok": False, "reason": "profile locked"}


def test_release_tar_safe_extract_enforces_member_and_byte_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    many_tar = tmp_path / "many.tar.gz"
    with tarfile.open(many_tar, "w:gz") as bundle:
        for i in range(6):
            data = b"ok"
            info = tarfile.TarInfo(f"essay_writer-9.9.9/f{i}.txt")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))

    monkeypatch.setattr(update, "MAX_ARCHIVE_MEMBERS", 5)
    out_many = tmp_path / "out-many"
    out_many.mkdir()
    with pytest.raises(update.UpdateError, match="too many"):
        with tarfile.open(many_tar, "r:gz") as bundle:
            update._safe_extract(bundle, out_many)
    assert list(out_many.iterdir()) == []

    big_tar = tmp_path / "big.tar.gz"
    with tarfile.open(big_tar, "w:gz") as bundle:
        for name in ("a.txt", "b.txt"):
            data = b"x" * 20
            info = tarfile.TarInfo(f"essay_writer-9.9.9/{name}")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))

    monkeypatch.setattr(update, "MAX_ARCHIVE_MEMBERS", 100)
    monkeypatch.setattr(update, "MAX_ARCHIVE_UNPACKED_BYTES", 32)
    out_big = tmp_path / "out-big"
    out_big.mkdir()
    with pytest.raises(update.UpdateError, match="size"):
        with tarfile.open(big_tar, "r:gz") as bundle:
            update._safe_extract(bundle, out_big)
    assert list(out_big.iterdir()) == []


def test_checked_asset_url_pins_repo_and_rejects_userinfo_and_ports() -> None:
    good = f"https://github.com/{update.REPO}/releases/download/v9.9.9/essay_writer-9.9.9.tar.gz"
    assert update._checked_asset_url(good) == good
    for bad in (
        "https://github.com/attacker-org/evil-repo/releases/download/v9.9.9/essay_writer-9.9.9.tar.gz",
        "https://alice:secret@" + f"github.com/{update.REPO}/releases/download/v9.9.9/a.tar.gz",
        f"https://github.com:8443/{update.REPO}/releases/download/v9.9.9/a.tar.gz",
        f"https://github.com/{update.REPO}/releases/download/../evil/a.tar.gz",
        f"https://github.com/{update.REPO}/releases/download/%2e%2e/evil/a.tar.gz",
        f"https://github.com/{update.REPO}/releases/download/v9.9.9/a%5cb.tar.gz",
        f"https://github.com/{update.REPO}/releases/download/v9.9.9/a%00b.tar.gz",
    ):
        with pytest.raises(update.UpdateError, match="not allowed"):
            update._checked_asset_url(bad)


def test_bounded_tar_stream_caps_inner_read_and_seek_before_calling_inner() -> None:
    calls: list[int] = []

    class _FakeStream:
        def __init__(self, data: bytes) -> None:
            self._data = data
            self._pos = 0

        def read(self, size: int = -1) -> bytes:
            calls.append(size)
            if size < 0:
                chunk = self._data[self._pos :]
            else:
                chunk = self._data[self._pos : self._pos + size]
            self._pos += len(chunk)
            return chunk

        def seek(self, offset: int, whence: int = 0) -> int:
            if whence == 0:
                self._pos = offset
            elif whence == 1:
                self._pos += offset
            return self._pos

        def tell(self) -> int:
            return self._pos

    fake = _FakeStream(b"A" * 500)
    bounded = update._BoundedTarStream(fake, max_bytes=64)
    with pytest.raises(update.UpdateError, match="size limit"):
        bounded.read(10**9)
    assert calls == [65]

    fake2 = _FakeStream(b"B" * 32)
    bounded2 = update._BoundedTarStream(fake2, max_bytes=64)
    assert bounded2.read(16) == b"B" * 16
    assert bounded2.seek(8, 0) == 8
    with pytest.raises(update.UpdateError, match="size limit"):
        bounded2.seek(65, 0)
    with pytest.raises(update.UpdateError, match="seek mode"):
        bounded2.seek(0, 2)


def test_apply_update_handles_truncated_archive_and_symlink_lock_ancestor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(update, "__version__", CURRENT)
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    full_bytes = _sdist_bytes(tmp_path)
    trunc_bytes = full_bytes[: len(full_bytes) // 2]
    trunc_sha = hashlib.sha256(trunc_bytes).hexdigest()

    body = update.apply_update(
        fetcher=lambda _u: _release(),
        downloader=lambda _u, p: p.write_bytes(
            f"{trunc_sha}  essay_writer-{LATEST}.tar.gz\n".encode()
            if p.name == "SHA256SUMS"
            else trunc_bytes
        ),
    )
    assert body["ok"] is False
    assert body["updated"] is False
    assert "did not unpack" in body["reason"]

    real_dir = tmp_path / "real_lock"
    real_dir.mkdir()
    sym_parent = tmp_path / "sym_lock"
    sym_parent.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(sym_parent / "nested" / "update.lock"))
    with pytest.raises(update.UpdateError, match="symbolic link"):
        with update._update_lock():
            pass


def test_safe_extract_rejects_duplicate_members_and_pax_header_bomb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    dup_tar = tmp_path / "dup.tar.gz"
    with tarfile.open(dup_tar, "w:gz") as bundle:
        for name in ("essay_writer-9.9.9/ReadMe.txt", "essay_writer-9.9.9/readme.txt"):
            info = tarfile.TarInfo(name)
            info.size = 2
            bundle.addfile(info, io.BytesIO(b"ok"))
    with pytest.raises(update.UpdateError, match="duplicate"):
        with tarfile.open(dup_tar, "r:gz") as bundle:
            update._safe_extract(bundle, tmp_path / "out-dup")

    pax_tar = tmp_path / "pax_bomb.tar.gz"
    with tarfile.open(pax_tar, "w:gz", format=tarfile.PAX_FORMAT) as bundle:
        info = tarfile.TarInfo("essay_writer-9.9.9/pyproject.toml")
        info.pax_headers = {"comment": "A" * 200_000}
        payload = b'[project]\nname = "essay-writer"\n'
        info.size = len(payload)
        bundle.addfile(info, io.BytesIO(payload))
    monkeypatch.setattr(update, "MAX_ARCHIVE_UNPACKED_BYTES", 50_000)
    with pytest.raises(update.UpdateError, match="size"):
        with tarfile.open(pax_tar, "r:gz") as bundle:
            update._safe_extract(bundle, tmp_path / "out-pax")


def test_sum_for_project_root_and_error_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = f"essay_writer-{LATEST}.tar.gz"
    digest = "ab" * 32
    assert update._sum_for(f"{digest}  {name}  extra\n", name) is None

    fake_proj = tmp_path / "01_fake"
    fake_proj.mkdir()
    (fake_proj / "pyproject.toml").write_text(
        '# name = "essay-writer"\n[project]\nname = "other"\n', encoding="utf-8"
    )
    real_proj = tmp_path / "02_real"
    real_proj.mkdir()
    (real_proj / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\n', encoding="utf-8"
    )
    assert update._project_root(tmp_path) == real_proj

    from essay_writer.install import subprocess_helpers

    def raise_secret(*_args, **_kwargs):
        fake_key = "sk-or-" + "v1-" + ("0" * 20)
        raise OSError(f"failed with {fake_key} for student@example.org")

    monkeypatch.setattr(subprocess_helpers.subprocess, "run", raise_secret)
    report = subprocess_helpers.installed_health_report()
    assert report["ok"] is False
    assert "sk-or-v1-" not in report["reason"]
    assert "student@example.org" not in report["reason"]


def test_is_dsh_managed_runtime_detects_posix_symlinks_and_windows_paths_and_refuses_apply_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    venv_bin = home / ".essay-writer" / "dsh-runtime" / "v1.2.3" / "bin"
    venv_bin.mkdir(parents=True)
    external_base = tmp_path / "external-python" / "python3.12"
    external_base.parent.mkdir(parents=True)
    external_base.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_python = venv_bin / "python"
    venv_python.symlink_to(external_base)

    # 1. POSIX venv symlink inside ~/.essay-writer/dsh-runtime/ MUST be detected even though target is outside.
    assert update.is_dsh_managed_runtime(venv_python, home=home) is True

    # 2. Sibling prefix (~/.essay-writer/dsh-runtime-other/...) MUST NOT false-positive.
    sibling_py = home / ".essay-writer" / "dsh-runtime-other" / "bin" / "python"
    assert update.is_dsh_managed_runtime(sibling_py, home=home) is False
    assert update.is_dsh_managed_runtime(external_base, home=home) is False

    # 3. Windows paths (backslash and case-insensitive) MUST be detected.
    assert (
        update.is_dsh_managed_runtime(
            r"C:\Users\student\.essay-writer\DSH-Runtime\v1.2.3\Scripts\python.exe",
            home=r"C:\Users\student",
        )
        is True
    )
    assert (
        update.is_dsh_managed_runtime(
            r"C:\Users\student\.essay-writer\dsh-runtime-copy\Scripts\python.exe",
            home=r"C:\Users\student",
        )
        is False
    )
    assert (
        update.is_dsh_managed_runtime(
            r"C:\Users\student\.essay-writer\dsh-runtime\..\dsh-runtime-other\Scripts\python.exe",
            home=r"C:\Users\student",
        )
        is False
    )
    assert (
        update.is_dsh_managed_runtime(
            r"C:\Users\student\.essay-writer\dsh-runtime\v1.2.3\..\v1.2.4\Scripts\python.exe",
            home=r"C:\Users\student",
        )
        is True
    )

    # 4. apply_update() refuses in-place pip mutation even with force=True, without calling fetcher/downloader/pip.
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(update.sys, "executable", str(venv_python))

    def forbid(*_args, **_kwargs):
        raise AssertionError("network and pip must never run for a DSH-managed runtime")

    res = update.apply_update(
        force=True,
        fetcher=forbid,
        downloader=forbid,
        pip_runner=forbid,
    )
    assert res["ok"] is False
    assert res["updated"] is False
    assert "dsh-essay-writer" in res["reason"]
    assert "DeepSeek Harness" in res["reason"]
    assert "Plugins" in res["reason"]
