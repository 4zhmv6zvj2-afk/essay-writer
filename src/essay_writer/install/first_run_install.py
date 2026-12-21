"""Install and update path: unpack a release zip, then install it pinned.

The upload hash is optional: verify it when a pin is available (explicit,
sidecar, or SHA256SUMS), and report the zip as unverified when it is not. The
project install always runs the hash-pinned runtime requirements first. The
Grok Build CLI installer is consent-gated, then hash-pinned before anything runs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from essay_writer.diagnostics import redaction
from essay_writer.install import first_run_host, host_env, mac_handoff
from essay_writer.install import setup as _setup
from essay_writer.install.host_env import (
    RESIDUALS,
    Enable,
    PipRunner,
    clone_url,
    fail,
    internal_volume,
    package_root,
    prompt_path,
    under,
)
from essay_writer.workspace import durable
from essay_writer.workspace import paths as essay_paths

INSTALL_DIRNAME = "essay-writer-install"
BUILD_REQUIREMENTS = "requirements-build.txt"
RUNTIME_REQUIREMENTS = "requirements-runtime.txt"
# Reported as the checksum source when a SHA256SUMS file sits beside the zip but
# does not name it. It is a constant so the caller can recognise the case and
# explain it, and so the wording lives in one place.
UPLOAD_CHECKSUM_OMITTED = "SHA256SUMS (no entry for this zip)"
MAX_GROK_INSTALLER_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_MEMBERS = 2000
MAX_UPLOAD_BYTES = 128 * 1024 * 1024
_EXTRACT_CHUNK_BYTES = 64 * 1024
# Grok Build CLI install. Consent (--install-grok / env) authorises the download
# only. The URL is downloaded to a file and hashed; nothing runs until the
# operator also supplies the expected SHA-256 (--grok-sha256 / env). A match
# runs that file with a fixed argv. It is never piped into a shell.
GROK_INSTALL_URL = "https://x.ai/cli/unified/install.sh"
GROK_INSTALL_CONSENT_ENV = "ESSAY_WRITER_ALLOW_GROK_INSTALL"
GROK_INSTALL_SHA256_ENV = "ESSAY_WRITER_GROK_INSTALL_SHA256"
GROK_INSTALL_NEEDS_CONSENT = "grok-install-needs-consent"
GROK_INSTALL_NEEDS_HASH = "grok-install-needs-hash"
GROK_INSTALL_HASH_MISMATCH = "grok-install-hash-mismatch"
GROK_VERSION_NOT_UNIFIED = "grok-version-not-unified"
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
GROK_MANUAL_INSTALL = (
    f"curl -fsS {GROK_INSTALL_URL} -o grok-install.sh\n"
    "shasum -a 256 grok-install.sh  # Linux: sha256sum grok-install.sh\n"
    "bash grok-install.sh"
)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _member_target(dest: Path, name: str) -> Path:
    if not name or "\x00" in name:
        raise ValueError(name or "empty zip member")
    trimmed = name[:-1] if name.endswith(("/", "\\")) else name
    essay_paths.validate_windows_safe_relative_path(trimmed)
    pure = Path(name.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts:
        raise ValueError(name)
    target = (dest / pure).resolve()
    if not under(target, dest):
        raise ValueError(name)
    return target


def _has_symlink_ancestor(path: Path) -> bool:
    return essay_paths.has_symlink_ancestor(path)


def _open_nofollow_write(path: Path) -> BinaryIO:
    """Open ``path`` for creation/truncation without following a symlink."""
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
    )
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = os.open(path, flags, 0o644)
    return os.fdopen(fd, "wb")


def _publish_staged_tree(stage_dir: Path, dest: Path, rel_paths: list[Path]) -> None:
    """Atomically publish a fully extracted sibling staging directory into ``dest``."""
    if not dest.exists():
        stage_dir.rename(dest)
        return
    if durable.is_link(dest) or not dest.is_dir():
        raise ValueError("install destination must be a real directory")
    checked_dirs: set[Path] = set()
    for rel in rel_paths:
        cur = dest
        for part in rel.parts[:-1]:
            cur = cur / part
            if cur in checked_dirs:
                continue
            if durable.is_link(cur):
                raise ValueError(f"destination directory cannot be a symbolic link: {cur}")
            if cur.exists() and not cur.is_dir():
                raise ValueError(f"destination path is not a directory: {cur}")
            checked_dirs.add(cur)
        dest_file = dest / rel
        if durable.is_link(dest_file):
            raise ValueError(f"destination file cannot be a symbolic link: {dest_file}")
        if dest_file.exists() and dest_file.is_dir():
            raise ValueError(f"destination file collides with directory: {dest_file}")
    for child in sorted(stage_dir.iterdir()):
        target_child = dest / child.name
        if child.is_dir() and not target_child.exists():
            child.rename(target_child)
        elif child.is_file():
            durable.atomic_replace(child, target_child)
        else:
            for dirpath, _dirnames, filenames in os.walk(child):
                rel_dir = Path(dirpath).relative_to(stage_dir)
                dest_dir = dest / rel_dir
                dest_dir.mkdir(parents=True, exist_ok=True)
                for filename in filenames:
                    durable.atomic_replace(Path(dirpath) / filename, dest_dir / filename)


def _safe_extract(archive: zipfile.ZipFile, dest: Path) -> None:
    if _has_symlink_ancestor(dest):
        raise ValueError("install destination cannot be or sit inside a symbolic link")
    if dest.exists() and not dest.is_dir():
        raise ValueError("install destination must be a directory")
    infos = archive.infolist()
    if len(infos) > MAX_UPLOAD_MEMBERS:
        raise ValueError("upload archive has too many entries")
    planned: list[tuple[zipfile.ZipInfo, Path]] = []
    seen_folded: set[str] = set()
    root = dest.resolve()
    declared_bytes = 0
    for info in infos:
        filename = info.filename
        if not filename or filename.endswith("/"):
            continue
        if _is_symlink(info):
            raise ValueError(filename)
        if info.file_size < 0:
            raise ValueError("upload archive has an invalid entry size")
        declared_bytes += info.file_size
        if declared_bytes > MAX_UPLOAD_BYTES:
            raise ValueError("upload archive exceeds decompressed size limit")
        _member_target(root, filename)
        rel_parts = essay_paths.validate_windows_safe_relative_path(filename)
        if not rel_parts:
            raise ValueError(filename)
        rel_key = "/".join(rel_parts).casefold()
        if rel_key in seen_folded:
            raise ValueError("upload archive contains duplicate entries")
        seen_folded.add(rel_key)
        planned.append((info, Path(*rel_parts)))
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".{dest.name}.stage-", dir=dest.parent))
    try:
        os.chmod(stage_dir, 0o700)
        extracted_bytes = 0
        for info, rel in planned:
            staged_target = stage_dir / rel
            staged_target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, _open_nofollow_write(staged_target) as dst:
                while True:
                    chunk = src.read(_EXTRACT_CHUNK_BYTES)
                    if not chunk:
                        break
                    extracted_bytes += len(chunk)
                    if extracted_bytes > MAX_UPLOAD_BYTES:
                        raise ValueError("upload archive exceeds decompressed size limit")
                    dst.write(chunk)
        _publish_staged_tree(stage_dir, dest, [rel for _info, rel in planned])
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)


def _declares_essay_writer(text: str) -> bool:
    return 'name = "essay-writer"' in text or "name = 'essay-writer'" in text


def _project_root(dest: Path) -> Path | None:
    matches = [path.parent for path in dest.rglob("pyproject.toml")]
    if (dest / "pyproject.toml").is_file() and dest not in matches:
        matches.append(dest)
    named = []
    for root in matches:
        try:
            text = (root / "pyproject.toml").read_text(encoding="utf-8")
        except OSError:
            continue
        if _declares_essay_writer(text):
            named.append(root)
    pool = named or matches
    if not pool:
        return None
    pool.sort(key=lambda path: len(path.resolve().relative_to(dest.resolve()).parts))
    return pool[0]


def _archive_project_root(source: Path, dest: Path) -> Path | None:
    """The project folder this zip creates, read from the archive itself.

    The install folder may already hold an older copy from an earlier upload or
    first-run unpack. Scanning the folder after unpacking used to pick whichever
    project root sorted first, so an update could pip install the older tree and
    still report success. The archive names the root unambiguously.
    """
    candidates: list[tuple[Path, bool]] = []
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_UPLOAD_MEMBERS:
            raise ValueError("upload archive has too many entries")
        for info in infos:
            if not info.filename or info.filename.endswith("/") or _is_symlink(info):
                continue
            target = _member_target(dest, info.filename)
            if target.name != "pyproject.toml":
                continue
            try:
                with archive.open(info, "r") as handle:
                    raw_pyproject = handle.read(1024 * 1024 + 1)
                if len(raw_pyproject) > 1024 * 1024:
                    raise ValueError("upload archive exceeds decompressed size limit")
                text = raw_pyproject.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            candidates.append((target.parent, _declares_essay_writer(text)))
    if not candidates:
        return None
    pool = [path for path, named in candidates if named] or [path for path, _named in candidates]
    base = dest.resolve()
    return min(pool, key=lambda path: (len(path.relative_to(base).parts), path.as_posix()))


def _project_version(root: Path) -> str | None:
    """The version the unpacked copy declares, or None when it declares none."""
    try:
        with (root / "pyproject.toml").open("rb") as handle:
            body = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    project = body.get("project")
    version = project.get("version") if isinstance(project, dict) else None
    if isinstance(version, str) and version.strip():
        return version.strip()
    return None


def _saved_app_folder() -> Path | None:
    """App folder named on the setup record later tools read."""
    saved = essay_paths.load_saved_setup()
    if not isinstance(saved, dict):
        return None
    raw = saved.get("app_path") or saved.get("app")
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text.casefold() == "open":
        return None
    return Path(text).expanduser()


def _blocked_dest(dest: Path) -> str | None:
    if _has_symlink_ancestor(dest):
        return "That install path cannot be or sit inside a symbolic link."
    if internal_volume(dest):
        return "That folder is not an install path on this computer. Name a folder on this computer, or use the cloud computer."
    if durable.repo_save_refused(dest):
        return "That folder is inside the code checkout. Install the copy outside the repository."
    save_tree = "That folder is the save tree. Install the copy beside it, not inside it."
    if (dest / "setup.json").is_file() and (dest / "app").is_dir():
        return save_tree
    app = _saved_app_folder()
    if app is not None:
        try:
            dest_resolved = dest.resolve()
            app_resolved = app.resolve()
        except OSError:
            dest_resolved = dest
            app_resolved = app
        inside = False
        try:
            dest_resolved.relative_to(app_resolved)
            inside = True
        except ValueError:
            inside = False
        beside = (
            dest_resolved == app_resolved.parent and (app_resolved.parent / "setup.json").is_file()
        )
        if inside or beside:
            return save_tree
    if dest.exists() and not dest.is_dir():
        return "That install path is a file."
    return None


def install_folder(dest: Path | None = None) -> Path | None:
    """Cloud install folder. A named dest wins. Documents is not a fallback."""
    if dest is not None:
        return Path(dest).expanduser()
    if essay_paths.has_cloud_workspace():
        return essay_paths.CLOUD_WORKSPACE / INSTALL_DIRNAME
    return None


def _run_pip(command: list[str], cwd: Path) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": 1, "stdout": "", "stderr": redaction.scrub(str(exc))}
    return {
        "returncode": completed.returncode,
        "stdout": redaction.scrub(completed.stdout or "")[-2000:],
        "stderr": redaction.scrub(completed.stderr or "")[-2000:],
    }


def _install_commands() -> list[list[str]]:
    """The only install pair for one uploaded copy.

    The hash-pinned build and runtime requirements install first, then the
    project with --no-deps --no-build-isolation. A copy without both
    requirements files is refused before this runs, so there is no unpinned
    ``pip install -e .`` fallback. Falls back to ``uv pip install --python``
    when ``pip`` is absent from ``sys.executable`` (for example, an unseeded
    ``uv`` virtual environment).
    """
    return [
        host_env.pip_install_command(
            [
                "--require-hashes",
                "-r",
                BUILD_REQUIREMENTS,
                "-r",
                RUNTIME_REQUIREMENTS,
            ]
        ),
        host_env.pip_install_command(
            [
                "--no-deps",
                "--no-build-isolation",
                "-e",
                ".",
            ]
        ),
    ]


def _copy_and_sha256(source: Path, dest: Path) -> str:
    """Copy a file once while computing its SHA-256 to avoid TOCTOU races."""
    digest = hashlib.sha256()
    with Path(source).open("rb") as src, Path(dest).open("wb") as dst:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
            dst.write(chunk)
    return digest.hexdigest()


def _zip_has_requirement(path: Path, requirement_name: str) -> bool:
    """True when the zip carries requirement_name at its project root.

    An unreadable zip returns True so the extractor reports the bad archive
    instead of this check masking it.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            return any(
                name == requirement_name or name.endswith("/" + requirement_name)
                for name in archive.namelist()
            )
    except (OSError, zipfile.BadZipFile):
        return True


def _zip_has_runtime_requirements(path: Path) -> bool:
    """True when the zip carries requirements-runtime.txt at its project root."""
    return _zip_has_requirement(path, RUNTIME_REQUIREMENTS)


def _zip_has_build_requirements(path: Path) -> bool:
    """True when the zip carries requirements-build.txt at its project root."""
    return _zip_has_requirement(path, BUILD_REQUIREMENTS)


def _expected_upload_sha256(value: str | None = None) -> str | None:
    """A 64-character hex pin for the uploaded zip, or None. An invalid pin is not a pin."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    return normalized if SHA256_HEX.fullmatch(normalized) else None


def _upload_checksum(source: Path, explicit: str | None) -> tuple[str | None, str | None]:
    """Expected SHA-256 and where it came from, for an uploaded zip.

    The explicit --upload-sha256 wins. Otherwise a sibling ``<zip>.sha256`` file
    or a ``SHA256SUMS`` file beside the zip may carry the expected value.
    ``(None, None)`` means no checksum is available: the caller proceeds and
    reports the zip as unverified. A value that is present but unusable raises
    ValueError so a broken checksum file is loud instead of silently skipped.
    """
    if isinstance(explicit, str) and explicit.strip():
        pinned = _expected_upload_sha256(explicit)
        if pinned is None:
            raise ValueError("--upload-sha256 needs a 64-character hex SHA-256")
        return pinned, "--upload-sha256"
    sidecar = source.with_name(source.name + ".sha256")
    if sidecar.is_file():
        try:
            content = sidecar.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"The checksum file {sidecar.name} was not read: {exc}") from exc
        token = content.split()[0] if content else ""
        if SHA256_HEX.fullmatch(token.casefold()) is None:
            raise ValueError(f"{sidecar.name} is not a usable SHA-256 file.")
        return token.casefold(), sidecar.name
    sums = source.parent / "SHA256SUMS"
    if sums.is_file():
        try:
            lines = sums.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise ValueError(f"The checksum file SHA256SUMS was not read: {exc}") from exc
        matches: list[str] = []
        for raw_line in lines:
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = stripped.split(maxsplit=1)
            if len(parts) != 2:
                raise ValueError("SHA256SUMS contains a malformed entry.")
            candidate, name = parts[0].casefold(), parts[1].strip()
            if name.startswith("*"):
                name = name[1:]
            if SHA256_HEX.fullmatch(candidate) is None or not name:
                raise ValueError("SHA256SUMS contains a malformed entry.")
            if name == source.name:
                matches.append(candidate)
        if matches:
            if len(set(matches)) > 1:
                raise ValueError(f"SHA256SUMS contains conflicting digests for {source.name}.")
            return matches[0], f"SHA256SUMS ({source.name})"
        # A checksum file is present but does not name this zip. Do not treat
        # that as "no checksum": the caller reports the zip as unverified and
        # says why, instead of silently proceeding as if no file existed.
        return None, UPLOAD_CHECKSUM_OMITTED
    return None, None


def _ensure_prompt(root: Path) -> bool:
    if durable.is_link(root):
        raise ValueError("Install root cannot be a symbolic link.")
    target = root / "FIRST-RUN.txt"
    if durable.is_link(target):
        raise ValueError("FIRST-RUN.txt cannot be a symbolic link.")
    if target.is_file():
        return True
    source = prompt_path()
    if durable.is_link(source) or not source.is_file() or source.resolve() == target.resolve():
        return False
    text = source.read_text(encoding="utf-8")
    durable.replace_text(target, text, host_config=True)
    return True


def grok_install_consent(allow: bool | None = None) -> bool:
    """Explicit consent for the Grok Build CLI installer. The env value is an opt-in."""
    if allow is not None:
        return allow is True
    value = os.environ.get(GROK_INSTALL_CONSENT_ENV, "")
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def _download_grok_installer() -> dict[str, Any]:
    """Download the installer to a temp file with a fixed argv. No shell, no execution."""
    curl = shutil.which("curl")
    if not curl:
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": "curl is not on PATH, so the installer was not downloaded",
            "reason": "grok-install-curl-missing",
            "url": GROK_INSTALL_URL,
            "sha256": None,
        }
    folder = Path(tempfile.mkdtemp(prefix="essay-writer-grok-"))
    target = folder / "grok-install.sh"
    try:
        completed = subprocess.run(
            [
                curl,
                "-q",
                "-fsS",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--tlsv1.2",
                "--connect-timeout",
                "15",
                "--max-time",
                "60",
                "--max-filesize",
                str(MAX_GROK_INSTALLER_BYTES),
                GROK_INSTALL_URL,
                "-o",
                str(target),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": f"download-failed: {exc}",
            "reason": "grok-install-download-failed",
            "url": GROK_INSTALL_URL,
            "sha256": None,
        }
    if completed.returncode != 0 or durable.is_link(target) or not target.is_file():
        shutil.rmtree(folder, ignore_errors=True)
        return {
            "returncode": 1,
            "stdout": (completed.stdout or "")[-500:],
            "stderr": (completed.stderr or "")[-500:] or "download-failed",
            "reason": "grok-install-download-failed",
            "url": GROK_INSTALL_URL,
            "sha256": None,
        }
    try:
        size = target.stat().st_size
        if size > MAX_GROK_INSTALLER_BYTES:
            shutil.rmtree(folder, ignore_errors=True)
            return {
                "returncode": 1,
                "stdout": "",
                "stderr": f"download-failed: installer exceeded {MAX_GROK_INSTALLER_BYTES} bytes",
                "reason": "grok-install-download-failed",
                "url": GROK_INSTALL_URL,
                "sha256": None,
            }
        payload = target.read_bytes()
        target.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": f"download-failed: {exc}",
            "reason": "grok-install-download-failed",
            "url": GROK_INSTALL_URL,
            "sha256": None,
        }
    return {
        "returncode": 0,
        "stdout": "",
        "stderr": "",
        "url": GROK_INSTALL_URL,
        "path": str(target),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
    }


def _expected_grok_sha256(value: str | None = None) -> str | None:
    """A 64-character hex pin, or None. An invalid pin is not a pin.

    The explicit value (--grok-sha256) wins over the env fallback. A value
    that is not 64 hex characters is treated as no pin, so execution still
    waits for an explicit hash instead of trusting the download.
    """
    candidate = value if value is not None else os.environ.get(GROK_INSTALL_SHA256_ENV)
    if not isinstance(candidate, str):
        return None
    normalized = candidate.strip().casefold()
    return normalized if SHA256_HEX.fullmatch(normalized) else None


def _run_grok_installer(expected_sha256: str | None = None) -> dict[str, Any]:
    """Download the installer to a file, report its SHA-256, run it only on a match.

    Consent authorises the download; execution also needs an expected SHA-256
    (--grok-sha256 or ESSAY_WRITER_GROK_INSTALL_SHA256). Without a pin the
    file is left on disk and nothing runs. Never pipes the remote payload into
    a shell and never uses bash -lc.
    """
    download = _download_grok_installer()
    if download.get("returncode") != 0:
        return download
    script = Path(str(download["path"]))
    digest = str(download["sha256"])
    pinned = _expected_grok_sha256(expected_sha256)
    if pinned is None:
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": "nothing was executed: execution needs an expected SHA-256",
            "reason": GROK_INSTALL_NEEDS_HASH,
            "url": GROK_INSTALL_URL,
            "path": str(script),
            "sha256": digest,
            "bytes": download.get("bytes"),
            "executed": False,
            "instruction": (
                "The installer was downloaded and hashed but not run. Check that hash, "
                f"then rerun setup with --grok-sha256 {digest} "
                f"(or set {GROK_INSTALL_SHA256_ENV}={digest}) to run this exact file."
            ),
        }
    if pinned != digest:
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": "downloaded installer did not match the expected SHA-256",
            "reason": GROK_INSTALL_HASH_MISMATCH,
            "url": GROK_INSTALL_URL,
            "path": str(script),
            "sha256": digest,
            "bytes": download.get("bytes"),
            "expected_sha256": pinned,
            "executed": False,
            "instruction": (
                "The downloaded file did not match the expected SHA-256, so nothing ran. "
                "Rerun the download later or install manually; do not run this file."
            ),
        }
    shell = shutil.which("bash") or "/bin/bash"
    try:
        completed = subprocess.run(
            [shell, str(script)],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": str(exc),
            "reason": "grok-install-failed",
            "url": GROK_INSTALL_URL,
            "path": str(script),
            "sha256": digest,
            "bytes": download.get("bytes"),
            "expected_sha256": pinned,
            "executed": False,
        }
    return {
        "returncode": completed.returncode,
        "stdout": (completed.stdout or "")[-500:],
        "stderr": (completed.stderr or "")[-500:],
        "url": GROK_INSTALL_URL,
        "path": str(script),
        "sha256": digest,
        "bytes": download.get("bytes"),
        "expected_sha256": pinned,
        "executed": True,
        "command": f"{shell} {script}",
    }


def _install_report(report: dict[str, Any]) -> dict[str, Any]:
    """Installer facts copied into the setup report. The hash is always kept."""
    return {
        "returncode": report.get("returncode"),
        "command": report.get("command"),
        "url": report.get("url"),
        "path": report.get("path"),
        "sha256": report.get("sha256"),
        "bytes": report.get("bytes"),
        "expected_sha256": report.get("expected_sha256"),
        "executed": report.get("executed"),
        "instruction": report.get("instruction"),
        "reason": report.get("reason"),
        "stdout": report.get("stdout"),
        "stderr": report.get("stderr"),
    }


def ensure_grok(
    installer: Callable[[], dict[str, Any]] | None = None,
    *,
    allow_install: bool | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Install the Grok Build CLI when it is missing. Never on the Mac.

    Nothing is downloaded without explicit consent. Consent authorises the
    download only; execution also needs an expected SHA-256. Without consent
    the report says grok-install-needs-consent. With consent and no pin it
    says grok-install-needs-hash and reports the downloaded file's hash.
    """

    binary = _setup.grokbuild_binary()
    if binary:
        version = _setup.grokbuild_version(binary)
        if not version:
            reason: str | None = "grok-version-missing"
        elif not _setup.unified_grok_2(version):
            reason = GROK_VERSION_NOT_UNIFIED
        else:
            reason = None
        result: dict[str, Any] = {
            "ok": reason is None,
            "installed": True,
            "ran_install": False,
            "path": binary,
            "version": version,
            "reason": reason,
        }
        if reason == GROK_VERSION_NOT_UNIFIED:
            result["residual"] = (
                "Grok Build requires a unified grok 2.x CLI (`grok 2.` and `[unified]`). "
                "Update with `cursor-agent update --channel grok` or install from "
                f"{GROK_INSTALL_URL}."
            )
        return result
    if host_env.on_mac():
        return {
            "ok": False,
            "installed": False,
            "ran_install": False,
            "path": None,
            "version": None,
            "reason": "mac-no-install",
        }
    if not grok_install_consent(allow_install):
        return {
            "ok": False,
            "installed": False,
            "ran_install": False,
            "path": None,
            "version": None,
            "reason": GROK_INSTALL_NEEDS_CONSENT,
            "consent_required": True,
            "downloaded": False,
            "manual_install": GROK_MANUAL_INSTALL,
            "residual": (
                "A Grok Build install was not attempted and nothing was downloaded. "
                "Ask before installing it, then rerun setup with --install-grok "
                f"or set {GROK_INSTALL_CONSENT_ENV}=1. Consent only authorises the "
                "download; that rerun also reports the file's SHA-256, and a second "
                "rerun with --grok-sha256 is what runs it."
            ),
        }
    if installer is not None:
        report = installer()
    else:
        report = _run_grok_installer(expected_sha256)
    raw_report: object = report
    if not isinstance(raw_report, dict):
        report = {"returncode": 1}
    binary = _setup.grokbuild_binary()
    version = _setup.grokbuild_version(binary) if binary else None
    installer_reason = report.get("reason")
    if not binary:
        if installer_reason in {GROK_INSTALL_NEEDS_HASH, GROK_INSTALL_HASH_MISMATCH}:
            reason = str(installer_reason)
        else:
            reason = "grok-cli-missing"
    elif not version:
        reason = "grok-version-missing"
    elif not _setup.unified_grok_2(version):
        reason = GROK_VERSION_NOT_UNIFIED
    elif report.get("returncode") != 0:
        reason = "grok-install-failed"
    else:
        reason = None
    return {
        "ok": reason is None,
        "installed": binary is not None,
        "ran_install": True,
        "path": binary,
        "version": version,
        "reason": reason,
        "installer": _install_report(report),
    }


def install_uploaded_copy(
    upload: Path | str | None = None,
    *,
    dest: Path | None = None,
    reviewer: bool = True,
    pip_runner: PipRunner | None = None,
    attach: bool = True,
    enable: Enable | None = None,
    grok_installer: Callable[[], dict[str, Any]] | None = None,
    allow_grok_install: bool | None = None,
    grok_sha256: str | None = None,
    upload_sha256: str | None = None,
    path_exposer: Callable[[], str | None] | None = None,
    include_user: bool = True,
) -> dict[str, Any]:
    """Unpack an uploaded zip, then install the hash-pinned project.

    The zip's SHA-256 is verified when an expected value is available: the
    explicit `upload_sha256`, a sibling ``<zip>.sha256`` file, or a ``SHA256SUMS``
    file beside the zip. A mismatch refuses before anything is written. With no
    checksum the zip is trusted operator input: it installs, and the result says
    `upload_verified` is false so the caller can report that honestly.
    The copy must carry requirements-runtime.txt: the install runs
    `--require-hashes -r requirements-runtime.txt` then `--no-deps -e .`, and a
    copy without that file is refused rather than falling back to an unpinned
    install. The Grok Build CLI install runs only with consent (allow_grok_install
    or ESSAY_WRITER_ALLOW_GROK_INSTALL=1); consent downloads the installer and
    reports its hash, and execution also needs grok_sha256. `path_exposer` and
    `include_user` are injection points: production leaves them at the real
    PATH writer and user config, while tests pass fakes so they never write the
    system PATH or the real home.
    """
    if isinstance(upload, str) and clone_url(upload):
        return fail("Nothing is cloned. Pass the uploaded zip, not a git URL.")
    unpacked = False
    upload_verified: bool | None = None
    upload_checksum_source: str | None = None
    upload_sha256_value: str | None = None
    if upload is None:
        root = package_root()
        if not (root / "pyproject.toml").is_file():
            return fail("This folder has no project to install.")
    else:
        source = Path(upload).expanduser()
        if clone_url(str(source)):
            return fail("Nothing is cloned. Pass the uploaded zip, not a git URL.")
        if source.is_dir():
            found = _project_root(source)
            if found is None:
                return fail(
                    "That folder does not contain the essay-writer project.", upload=str(source)
                )
            root = found
        elif source.is_file():
            folder = install_folder(dest)
            if folder is None:
                return fail(
                    "This computer has no cloud workspace. "
                    "Name dest to install on this computer. Documents is not used.",
                    upload=str(source),
                )
            blocked = _blocked_dest(folder)
            if blocked:
                return fail(blocked, upload=str(source), dest=str(folder))
            try:
                pinned, checksum_source = _upload_checksum(source, upload_sha256)
            except ValueError as exc:
                return fail(str(exc), upload=str(source), dest=str(folder))
            staging_dir = Path(tempfile.mkdtemp(prefix="essay-writer-upload-"))
            try:
                os.chmod(staging_dir, 0o700)
                staged_zip = staging_dir / "upload.zip"
                try:
                    digest = _copy_and_sha256(source, staged_zip)
                except OSError as exc:
                    return fail(
                        f"The upload was not read: {exc}",
                        upload=str(source),
                        dest=str(folder),
                    )
                upload_sha256_value = digest
                if pinned is not None:
                    if digest != pinned:
                        return fail(
                            "The upload zip did not match its checksum. Nothing was unpacked.",
                            upload=str(source),
                            dest=str(folder),
                            expected_sha256=pinned,
                            actual_sha256=digest,
                            checksum_source=checksum_source,
                        )
                    upload_verified = True
                else:
                    upload_verified = False
                upload_checksum_source = checksum_source
                if not _zip_has_runtime_requirements(staged_zip):
                    return fail(
                        "That upload has no requirements-runtime.txt, so nothing was unpacked "
                        "or installed with unpinned dependencies. Use the release zip.",
                        upload=str(source),
                        dest=str(folder),
                        requirements_verified=False,
                    )
                if not _zip_has_build_requirements(staged_zip):
                    return fail(
                        "That upload has no requirements-build.txt, so nothing was unpacked "
                        "or installed with unpinned build dependencies. Use the release zip.",
                        upload=str(source),
                        dest=str(folder),
                        requirements_verified=False,
                    )
                try:
                    found = _archive_project_root(staged_zip, folder)
                    with zipfile.ZipFile(staged_zip) as archive:
                        _safe_extract(archive, folder)
                except (OSError, zipfile.BadZipFile, ValueError) as exc:
                    return fail(
                        f"The upload was not unpacked: {exc}", upload=str(source), dest=str(folder)
                    )
            finally:
                shutil.rmtree(staging_dir, ignore_errors=True)
            if found is None or not (found / "pyproject.toml").is_file():
                return fail(
                    "That upload does not contain the essay-writer project.",
                    upload=str(source),
                    dest=str(folder),
                    unpacked=True,
                )
            root = found
            unpacked = True
        else:
            return fail("That upload is not on disk.", upload=str(source))

    if not (root / RUNTIME_REQUIREMENTS).is_file():
        return fail(
            "That copy has no requirements-runtime.txt, so nothing was installed "
            "with unpinned dependencies. Use the release zip.",
            root=str(root),
            unpacked=unpacked,
            requirements_verified=False,
        )
    if not (root / BUILD_REQUIREMENTS).is_file():
        return fail(
            "That copy has no requirements-build.txt, so nothing was installed "
            "with unpinned build dependencies. Use the release zip.",
            root=str(root),
            unpacked=unpacked,
            requirements_verified=False,
        )

    try:
        prompt_present = _ensure_prompt(root)
    except (OSError, ValueError) as exc:
        return fail(str(exc), unpacked=unpacked, root=str(root))
    runner = pip_runner or _run_pip
    try:
        commands = _install_commands()
    except host_env.InstallerUnavailableError as exc:
        return fail(
            exc.reason,
            detail=str(exc),
            unpacked=unpacked,
            root=str(root),
            prompt_present=prompt_present,
        )
    pip_steps: list[dict[str, Any]] = []
    pip_body: dict[str, Any] = {}
    for index, command in enumerate(commands):
        report = runner(command, root)
        pip_body = {"command": command, "cwd": str(root), **report}
        pip_steps.append(pip_body)
        if report.get("returncode") != 0:
            requirements_done = index > 0
            if index == 0 and len(commands) > 1:
                message = "The hash-pinned runtime install did not finish."
            elif requirements_done:
                message = (
                    "pip install -e . did not finish. The runtime dependencies were "
                    "installed and were not rolled back."
                )
            else:
                message = "pip install -e . did not finish."
            extra: dict[str, Any] = {}
            if requirements_done:
                extra["environment_changed"] = True
                extra["rolled_back"] = False
            return fail(
                message,
                unpacked=unpacked,
                root=str(root),
                pip=pip_body,
                pip_steps=pip_steps,
                requirements_verified=requirements_done,
                prompt_present=prompt_present,
                **extra,
            )
    exposer = path_exposer or first_run_host.expose_writer_on_path
    exposer()
    grok_cli = ensure_grok(
        installer=grok_installer,
        allow_install=allow_grok_install,
        expected_sha256=grok_sha256,
    )
    launch = first_run_host.mcp_launch_command()
    build_mcp = (
        first_run_host.attach_build_mcp(
            root, reviewer=reviewer, include_user=include_user, enable=enable
        )
        if attach
        else None
    )
    unpack_parent = install_folder(dest) if unpacked else None
    expected_version = _project_version(root)
    if pip_runner is None:
        # The running process still holds the package it started with. Ask a
        # fresh interpreter what is installed now, so an update that did not
        # replace the old copy fails loudly instead of reporting success.
        health_check = _health_summary(_installed_health())
    else:
        # An injected runner simulates the install, so there is no new package
        # to probe. Keep the in-process check the caller can fake.
        health_check = install_self_check()
    if not health_check.get("ok"):
        return fail(
            (
                "essay_health did not pass after install. The new code is on disk "
                "but unverified, and the environment was not rolled back."
            ),
            unpacked=unpacked,
            root=str(root),
            pip=pip_body,
            pip_steps=pip_steps,
            prompt_present=prompt_present,
            health_check=health_check,
            environment_changed=True,
            rolled_back=False,
        )
    if pip_runner is None and expected_version and health_check.get("version") != expected_version:
        return fail(
            (
                f"The installed copy reports version {health_check.get('version') or 'unknown'}, "
                f"not the uploaded {expected_version}. The new code is on disk but unverified, "
                "and the environment was not rolled back."
            ),
            unpacked=unpacked,
            root=str(root),
            pip=pip_body,
            pip_steps=pip_steps,
            prompt_present=prompt_present,
            health_check=health_check,
            expected_version=expected_version,
            environment_changed=True,
            rolled_back=False,
        )
    payload: dict[str, Any] = {
        "ok": True,
        "installed": True,
        "unpacked": unpacked,
        "root": str(root),
        "code_install_folder": str(root),
        "unpack_parent": str(unpack_parent) if unpack_parent is not None else None,
        "grok_config_home": first_run_host.grok_config_home(),
        "pip": pip_body,
        "pip_steps": pip_steps,
        "requirements_verified": bool(
            len(commands) > 1 and pip_steps and pip_steps[0]["returncode"] == 0
        ),
        "upload_verified": upload_verified,
        "upload_checksum": upload_checksum_source,
        "upload_sha256": upload_sha256_value,
        "prompt_present": prompt_present,
        "writer_command": launch,
        "grok_cli": grok_cli,
        "mcp": build_mcp,
        "build_mcp": build_mcp,
        "health_check": health_check,
        "install_residual_id": "install-root",
        "install_residual": RESIDUALS["install-root"],
    }
    if upload_verified is False:
        if upload_checksum_source == UPLOAD_CHECKSUM_OMITTED:
            payload["upload_note"] = (
                "A SHA256SUMS file was found beside the zip, but it does not list "
                "this zip, so the zip was not checksum-verified. Add its entry to "
                "SHA256SUMS, pass --upload-sha256, or remove the file to install "
                "it as trusted input from the person installing the tool."
            )
        else:
            payload["upload_note"] = (
                "The zip was not checksum-verified. It is trusted input from the person installing the tool. "
                "Pass --upload-sha256, or place a matching <zip>.sha256 or SHA256SUMS "
                "file beside the zip, to verify it."
            )
    return mac_handoff.attach_friend_upgrade_fo_card(payload, root=root)


def install_self_check() -> dict[str, Any]:
    """Read-only essay_health after install or attach. Grok Bot and Grok Build share this."""
    from essay_writer.diagnostics.vnext_health import health_read, vnext_essay_health

    read = health_read(vnext_essay_health())
    return {key: value for key, value in read.items() if key != "version"}


def _health_summary(health: dict[str, Any]) -> dict[str, Any]:
    """The install report's view of a health payload from a fresh interpreter."""
    from essay_writer.diagnostics.vnext_health import health_read

    return health_read(health)


def _installed_health() -> dict[str, Any]:
    """essay_health from a new interpreter, which sees the package pip installed.

    The caller's interpreter already imported the old package, so its in-process
    health report cannot prove an update landed.
    """
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "essay_writer", "--health"],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "reason": str(exc)}
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "reason": "essay_health did not return JSON"}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "essay_health did not return an object"}
    return payload
