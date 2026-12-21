"""Update an installed copy from the public GitHub release.

First-run unpacks a new tree and attaches MCP. This module upgrades the package
in the environment that is already installed: the setup record, the stored
keys, the remembered Mac folder, and the essays are not touched.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import ntpath
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import IO, Any, BinaryIO, cast

from essay_writer import __version__
from essay_writer.diagnostics import redaction
from essay_writer.diagnostics.vnext_health import health_read
from essay_writer.install import host_env
from essay_writer.install.antigravity_plugin import default_antigravity_plugin_dir
from essay_writer.install.dsh_plugin import default_dsh_plugin_dir, dsh_reviewer_enabled
from essay_writer.research import safe_url
from essay_writer.workspace.durable import (
    harden_private_dir,
    harden_private_fd,
    try_flock_nonblocking,
    unlock_fd,
)
from essay_writer.workspace.paths import (
    has_symlink_ancestor,
    is_link,
    validate_windows_safe_relative_path,
)

REPO = "4zhmv6zvj2-afk/essay-writer"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
RELEASES_FEED = f"https://github.com/{REPO}/releases.atom"
RUNTIME_REQUIREMENTS = "requirements-runtime.txt"
API_TIMEOUT = 20.0
JSON_BYTES = 1024 * 1024
FEED_BYTES = 2 * 1024 * 1024
ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 2000
MAX_ARCHIVE_UNPACKED_BYTES = 128 * 1024 * 1024
_TAR_CHUNK_BYTES = 64 * 1024
PIP_TIMEOUT = 600
COSIGN_TIMEOUT = 120
SIGSTORE_BUNDLE_NAME = "SHA256SUMS.sigstore.json"
CERTIFICATE_IDENTITY = f"https://github.com/{REPO}/.github/workflows/release.yml@refs/heads/main"
CERTIFICATE_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
_VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)$")
_PLAIN_VERSION = re.compile(r"^v?(\d+\.\d+\.\d+)$")
_API_HOSTS = frozenset({"api.github.com", "github.com"})
_ASSET_HOSTS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)


class UpdateError(RuntimeError):
    """A check failed before anything on disk changed."""


def version_tuple(text: object) -> tuple[int, ...] | None:
    """The numeric parts of a release tag. None when the tag is not a version."""
    if not isinstance(text, str):
        return None
    match = _VERSION.fullmatch(text.strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _padded(parts: tuple[int, ...], width: int) -> tuple[int, ...]:
    return parts + (0,) * (width - len(parts))


def is_newer(latest: str, current: str) -> bool:
    """True when latest is a later release than current."""
    left = version_tuple(latest)
    right = version_tuple(current)
    if left is None or right is None:
        return False
    width = max(len(left), len(right))
    return _padded(left, width) > _padded(right, width)


def _get_json(url: str) -> dict[str, Any]:
    try:
        with safe_url.open_url(
            url,
            timeout=API_TIMEOUT,
            max_bytes=JSON_BYTES,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "essay-writer",
            },
            allowed_hosts=_API_HOSTS,
        ) as response:
            body = response.read()
            status = int(getattr(response, "status", 200) or 200)
    except (safe_url.Refused, urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"the release check did not answer: {exc}") from None
    if status != 200:
        raise UpdateError(f"the release check returned HTTP {status}")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UpdateError("the release check did not return JSON") from None
    if not isinstance(payload, dict):
        raise UpdateError("the release check did not return an object")
    return payload


def _get_text(url: str) -> str:
    """GET one public text page, such as the releases feed."""
    try:
        with safe_url.open_url(
            url,
            timeout=API_TIMEOUT,
            max_bytes=FEED_BYTES,
            headers={"User-Agent": "essay-writer"},
            allowed_hosts=_API_HOSTS,
        ) as response:
            body = response.read()
            status = int(getattr(response, "status", 200) or 200)
    except (safe_url.Refused, urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"the release feed did not answer: {exc}") from None
    if status != 200:
        raise UpdateError(f"the release feed returned HTTP {status}")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        raise UpdateError("the release feed was not text") from None


def _local_name(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _version_from_release_href(href: str) -> str | None:
    """A plain X.Y.Z tag when it is the last segment of a releases/tag path."""
    try:
        path = urllib.parse.urlsplit(href).path.rstrip("/")
    except ValueError:
        return None
    marker = "/releases/tag/"
    if marker not in path:
        return None
    tag = path.rsplit(marker, 1)[-1]
    if not tag or "/" in tag:
        return None
    match = _PLAIN_VERSION.fullmatch(tag)
    if match is None:
        return None
    return match.group(1)


def _feed_tag(text: str) -> str | None:
    """The version in the first Atom entry's alternate link. Notes are ignored."""
    if len(text) > FEED_BYTES or re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
        return None
    try:
        # DTD and entity declarations are rejected above. The feed is also size-capped.
        root = ElementTree.fromstring(text)  # noqa: S314
    except ElementTree.ParseError:
        return None
    entry = next((child for child in root if _local_name(child.tag) == "entry"), None)
    if entry is None:
        return None
    for link in entry:
        if _local_name(link.tag) != "link":
            continue
        if link.attrib.get("rel", "alternate") != "alternate":
            continue
        href = link.attrib.get("href")
        if not isinstance(href, str) or not href.strip():
            continue
        return _version_from_release_href(href.strip())
    return None


def _release_from_tag(latest: str) -> dict[str, Any]:
    """A release record built from the tag when only the feed is reachable."""
    base = f"https://github.com/{REPO}/releases/download/v{latest}"
    return {
        "tag_name": f"v{latest}",
        "html_url": f"https://github.com/{REPO}/releases/tag/v{latest}",
        "assets": [
            {"name": _archive_name(latest), "url": f"{base}/{_archive_name(latest)}"},
            {"name": "SHA256SUMS", "url": f"{base}/SHA256SUMS"},
            {"name": SIGSTORE_BUNDLE_NAME, "url": f"{base}/{SIGSTORE_BUNDLE_NAME}"},
        ],
    }


def _release_assets(release: dict[str, Any]) -> list[dict[str, str]]:
    assets: list[dict[str, str]] = []
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        url = asset.get("browser_download_url") or asset.get("url")
        if isinstance(name, str) and isinstance(url, str):
            assets.append({"name": name, "url": url})
    return assets


def check_update(
    fetcher: Callable[[str], dict[str, Any]] | None = None,
    feed_fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Name the newest release and whether this copy is behind it. Reads only.

    The REST API is the first source. When it is blocked or rate-limited, the
    public releases feed gives the tag, and the asset URLs are built from it.
    """
    get = fetcher or _get_json
    try:
        release = get(LATEST_API)
    except UpdateError as exc:
        feed = feed_fetcher or _get_text
        try:
            latest_from_feed = _feed_tag(feed(RELEASES_FEED))
        except UpdateError:
            latest_from_feed = None
        if latest_from_feed is None:
            return {
                "ok": False,
                "current": __version__,
                "reason": str(exc),
                "url": RELEASES_PAGE,
            }
        release = _release_from_tag(latest_from_feed)
    latest = version_tuple(release.get("tag_name"))
    if latest is None:
        return {
            "ok": False,
            "current": __version__,
            "reason": "the release tag was not a version",
            "url": RELEASES_PAGE,
        }
    latest_text = ".".join(str(part) for part in latest)
    html_url = release.get("html_url")
    return {
        "ok": True,
        "current": __version__,
        "latest": latest_text,
        "update_available": is_newer(latest_text, __version__),
        "url": html_url if isinstance(html_url, str) and html_url else RELEASES_PAGE,
        "assets": _release_assets(release),
    }


def is_developer_checkout() -> bool:
    """True when this package runs from a git checkout.

    A friend install is editable too, so editability alone is not the signal.
    The release archive has no .git folder; a developer checkout does.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return True
        if parent.name == "site-packages" or parent.name == "dist-packages":
            return False
    return False


def _is_windows_style_path(raw: str) -> bool:
    return sys.platform == "win32" or "\\" in raw or (len(raw) >= 2 and raw[1] == ":")


def is_dsh_managed_runtime(
    executable: str | Path | None = None,
    *,
    home: str | Path | None = None,
) -> bool:
    """Return whether ``executable`` lives under ``~/.essay-writer/dsh-runtime/``.

    Checks both unresolved paths (catching POSIX venv ``bin/python`` symlinks
    whose target lives outside ``dsh-runtime``) and resolved paths, and handles
    both POSIX and case-insensitive Windows paths.
    """
    raw_exe = str(sys.executable if executable is None else executable).strip()
    raw_home = str(Path.home() if home is None else home).strip()
    if not raw_exe or not raw_home:
        return False

    if _is_windows_style_path(raw_exe) or _is_windows_style_path(raw_home):
        norm_exe = ntpath.normpath(raw_exe.replace("/", "\\"))
        norm_root = ntpath.normpath(
            ntpath.join(raw_home.replace("/", "\\"), ".essay-writer", "dsh-runtime")
        )
        exe_parts = tuple(p.casefold() for p in PureWindowsPath(norm_exe).parts)
        root_parts = tuple(p.casefold() for p in PureWindowsPath(norm_root).parts)
        if len(exe_parts) > len(root_parts) and exe_parts[: len(root_parts)] == root_parts:
            return True

    exe_path = Path(raw_exe)
    runtime_root = Path(raw_home) / ".essay-writer" / "dsh-runtime"
    candidates = [
        (Path(os.path.abspath(str(exe_path))), Path(os.path.abspath(str(runtime_root)))),
    ]
    try:
        candidates.append((exe_path.resolve(), runtime_root.resolve()))
    except OSError:
        pass
    for exe_cand, root_cand in candidates:
        if exe_cand != root_cand and exe_cand.is_relative_to(root_cand):
            return True
    return False


def _archive_name(latest: str) -> str:
    return f"essay_writer-{latest}.tar.gz"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sum_for(text: str, name: str) -> str | None:
    """The SHA-256 for name. Conflicting or non-hex entries are refused."""
    found: str | None = None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[1].lstrip("*").strip() != name:
            continue
        digest = parts[0].casefold()
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise UpdateError(f"SHA256SUMS has an unusable entry for {name}")
        if found is not None and found != digest:
            raise UpdateError(f"SHA256SUMS has conflicting entries for {name}")
        found = digest
    return found


def _checked_asset_url(url: str) -> str:
    """An https asset URL on a GitHub release host, or an UpdateError naming the host."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise UpdateError("the release asset host is not allowed: missing host") from None
    host = (parts.hostname or "").casefold().rstrip(".")
    if "@" in parts.netloc:
        raise UpdateError(f"the release asset host is not allowed: {host or 'missing host'}")
    if port not in (None, 443):
        raise UpdateError(f"the release asset host is not allowed: {host or 'missing host'}")
    if parts.scheme != "https" or host not in _ASSET_HOSTS:
        raise UpdateError(f"the release asset host is not allowed: {host or 'missing host'}")
    if host == "github.com":
        raw_path = parts.path
        decoded_path = urllib.parse.unquote(raw_path)
        expected_prefix = f"/{REPO}/releases/download/"
        for candidate in (raw_path, decoded_path):
            if (
                not candidate.startswith(expected_prefix)
                or "\\" in candidate
                or "\x00" in candidate
                or ".." in candidate.split("/")
            ):
                raise UpdateError(f"the release asset host is not allowed: {host}")
    return url


def _download(url: str, path: Path) -> None:
    allowed = _checked_asset_url(url)
    try:
        with safe_url.open_url(
            allowed,
            timeout=API_TIMEOUT,
            max_bytes=ARCHIVE_BYTES,
            headers={"User-Agent": "essay-writer"},
            allowed_hosts=_ASSET_HOSTS,
        ) as response:
            body = response.read()
            status = int(getattr(response, "status", 200) or 200)
    except (safe_url.Refused, urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"the release download did not answer: {exc}") from None
    if status != 200:
        raise UpdateError(f"the release download returned HTTP {status}")
    path.write_bytes(body)


class _BoundedTarStream:
    """Decompressing stream wrapper capping uncompressed tar stream bytes (including PAX headers)."""

    def __init__(self, inner: Any, max_bytes: int) -> None:
        self._inner = inner
        self._max_bytes = max_bytes
        self._high_water = 0

    def read(self, size: int = -1) -> bytes:
        pos = self._inner.tell()
        if pos > self._max_bytes:
            raise UpdateError("the release archive exceeds the unpacked size limit")
        remaining = self._max_bytes - pos
        to_read = remaining + 1 if (size < 0 or size > remaining + 1) else size
        chunk = self._inner.read(to_read)
        new_pos = self._inner.tell()
        if new_pos > self._high_water:
            self._high_water = new_pos
        if new_pos > self._max_bytes or (pos + len(chunk)) > self._max_bytes:
            raise UpdateError("the release archive exceeds the unpacked size limit")
        return chunk

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            target = offset
        elif whence == os.SEEK_CUR:
            target = self._inner.tell() + offset
        else:
            raise UpdateError("the release archive seek mode is not supported")
        if target < 0 or target > self._max_bytes:
            raise UpdateError("the release archive exceeds the unpacked size limit")
        pos = self._inner.seek(target, os.SEEK_SET)
        if pos > self._max_bytes:
            raise UpdateError("the release archive exceeds the unpacked size limit")
        return pos

    def tell(self) -> int:
        return self._inner.tell()


def _safe_extract(archive: tarfile.TarFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    planned: list[tuple[tarfile.TarInfo, Path]] = []
    seen_folded: set[str] = set()
    declared_bytes = 0
    pax_total_bytes = 0
    for member in archive:
        if len(planned) >= MAX_ARCHIVE_MEMBERS:
            raise UpdateError("the release archive has too many entries")
        if member.issym() or member.islnk():
            raise UpdateError("the release archive carries a link, not a plain file")
        if not (member.isfile() or member.isdir()):
            raise UpdateError("the release archive carries an unsupported entry")
        if not member.name or "\x00" in member.name:
            raise UpdateError("the release archive has a path outside its folder")
        trimmed_name = (
            member.name[:-1]
            if member.isdir() and member.name.endswith(("/", "\\"))
            else member.name
        )
        if member.isdir() and trimmed_name in {"", "."}:
            pass
        else:
            try:
                validate_windows_safe_relative_path(trimmed_name)
            except ValueError as exc:
                raise UpdateError(f"the release archive has a Windows-unsafe path: {exc}") from None
        if member.pax_headers:
            for k, v in member.pax_headers.items():
                pax_total_bytes += len(str(k).encode("utf-8", errors="replace")) + len(
                    str(v).encode("utf-8", errors="replace")
                )
            if pax_total_bytes > MAX_ARCHIVE_UNPACKED_BYTES:
                raise UpdateError("the release archive exceeds the unpacked size limit")
        pure = Path(member.name.replace("\\", "/"))
        if pure.is_absolute() or ".." in pure.parts:
            raise UpdateError("the release archive has a path outside its folder")
        target = (dest_resolved / pure).resolve()
        if target != dest_resolved and dest_resolved not in target.parents:
            raise UpdateError("the release archive has a path outside its folder")
        rel_key = target.relative_to(dest_resolved).as_posix().casefold()
        if rel_key in seen_folded:
            raise UpdateError("the release archive contains duplicate entries")
        seen_folded.add(rel_key)
        if member.isfile():
            if member.size < 0:
                raise UpdateError("the release archive has an invalid entry size")
            declared_bytes += member.size
            if declared_bytes + pax_total_bytes > MAX_ARCHIVE_UNPACKED_BYTES:
                raise UpdateError("the release archive exceeds the unpacked size limit")
        planned.append((member, target))
    extracted_bytes = 0
    for member, target in planned:
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        src = archive.extractfile(member)
        if src is None:
            raise UpdateError("the release archive could not read an entry")
        with src, target.open("wb") as dst:
            while True:
                chunk = src.read(_TAR_CHUNK_BYTES)
                if not chunk:
                    break
                extracted_bytes += len(chunk)
                if extracted_bytes + pax_total_bytes > MAX_ARCHIVE_UNPACKED_BYTES:
                    raise UpdateError("the release archive exceeds the unpacked size limit")
                dst.write(chunk)


def _project_root(dest: Path) -> Path | None:
    children = sorted(dest.iterdir(), key=lambda item: item.name)
    for candidate in [dest, *children]:
        pyproject = candidate / "pyproject.toml"
        if not candidate.is_dir() or is_link(pyproject) or not pyproject.is_file():
            continue
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        project = data.get("project")
        if isinstance(project, dict) and project.get("name") == "essay-writer":
            return candidate
    return None


def _lock_path() -> Path:
    override = os.environ.get("ESSAY_WRITER_UPDATE_LOCK", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".essay-writer" / "update.lock"


def _acquire_update_lock(handle: BinaryIO) -> None:
    """Take the process-wide lock, or say that another update is running."""
    try:
        try_flock_nonblocking(handle.fileno())
    except (OSError, RuntimeError):
        raise UpdateError("another update is already running") from None


def _release_update_lock(handle: BinaryIO) -> None:
    try:
        unlock_fd(handle.fileno())
    except (OSError, RuntimeError):
        pass


@contextmanager
def _update_lock() -> Iterator[None]:
    """One update installs at a time. The lock is released on every path."""
    path = _lock_path()
    parent = path.parent
    override = os.environ.get("ESSAY_WRITER_UPDATE_LOCK", "").strip()
    if has_symlink_ancestor(path) or (not path.is_absolute() and has_symlink_ancestor(Path.cwd())):
        raise UpdateError("update lock directory is a symbolic link")
    existed = parent.exists()
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise UpdateError(f"update lock directory unavailable: {exc}") from None
    if has_symlink_ancestor(path):
        raise UpdateError("update lock directory is a symbolic link")
    try:
        st = parent.lstat()
    except OSError as exc:
        raise UpdateError(f"update lock directory unavailable: {exc}") from None
    if stat.S_ISLNK(st.st_mode):
        raise UpdateError("update lock directory is a symbolic link")
    if not stat.S_ISDIR(st.st_mode):
        raise UpdateError("update lock directory is not a directory")
    if hasattr(os, "getuid"):
        if st.st_uid != os.getuid():
            raise UpdateError("update lock directory is not owned by the current user")
        if (st.st_mode & 0o022) != 0:
            raise UpdateError("update lock directory has unsafe permissions")
        if not override and (st.st_mode & 0o077) != 0:
            try:
                harden_private_dir(parent, 0o700)
                st = parent.lstat()
            except OSError as exc:
                raise UpdateError(f"update lock directory has unsafe permissions: {exc}") from None
            if (st.st_mode & 0o077) != 0:
                raise UpdateError("update lock directory has unsafe permissions")
        elif not existed:
            harden_private_dir(parent, 0o700)
    elif not override or not existed:
        harden_private_dir(parent, 0o700)
    if is_link(path):
        raise UpdateError("update lock path is a symbolic link")
    flags = (
        os.O_RDWR
        | os.O_CREAT
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
    )
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        fd = os.open(path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise UpdateError("update lock path is not a regular file")
            harden_private_fd(fd, 0o600)
            handle = os.fdopen(fd, "a+b")
        except BaseException:
            os.close(fd)
            raise
    except UpdateError:
        raise
    except OSError as exc:
        raise UpdateError(f"update lock path is unsafe: {exc}") from None
    locked = False
    try:
        _acquire_update_lock(handle)
        locked = True
        yield
    finally:
        if locked:
            _release_update_lock(handle)
        handle.close()


def _pip(command: list[str], cwd: Path) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=PIP_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": 1, "stdout": "", "stderr": redaction.scrub(str(exc))}
    return {
        "returncode": completed.returncode,
        "stdout": redaction.scrub(completed.stdout or "")[-2000:],
        "stderr": redaction.scrub(completed.stderr or "")[-2000:],
    }


def _health_report() -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "essay_writer", "--health"],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "reason": redaction.scrub(str(exc))}
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "reason": "essay_health did not return JSON"}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "essay_health did not return an object"}
    return payload


def _antigravity_reviewer_enabled(plugin_dir: Path) -> bool:
    """Preserve whether the installed Antigravity plugin includes essay-reviewer."""
    mcp_path = plugin_dir / "mcp_config.json"
    if not mcp_path.is_file() or is_link(mcp_path):
        return True
    try:
        payload = json.loads(mcp_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    servers = payload.get("mcpServers") if isinstance(payload, dict) else None
    if isinstance(servers, dict) and servers:
        return "essay-reviewer" in servers
    return True


def _refresh_antigravity_plugin() -> dict[str, Any] | None:
    """Refresh an existing Antigravity plugin using the newly installed code.

    Returns None when no Antigravity plugin is installed in this user's home.
    """
    plugin_dir = default_antigravity_plugin_dir()
    if is_link(plugin_dir):
        return {"ok": False, "reason": "Antigravity plugin directory is a symbolic link"}
    manifest_path = plugin_dir / "plugin.json"
    mcp_path = plugin_dir / "mcp_config.json"
    if not (manifest_path.is_file() or mcp_path.is_file()):
        return None
    command = [sys.executable, "-m", "essay_writer", "--attach-antigravity"]
    if not _antigravity_reviewer_enabled(plugin_dir):
        command.append("--no-reviewer")
    env = dict(os.environ)
    env.setdefault("ESSAY_WRITER_INTERPRETER", sys.executable)
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "reason": f"Antigravity plugin refresh did not finish: {redaction.scrub(str(exc))}",
        }
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "reason": "Antigravity plugin refresh did not return JSON"}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "Antigravity plugin refresh did not return an object"}
    return payload


def _refresh_dsh_plugin() -> dict[str, Any] | None:
    """Refresh an existing DeepSeek Harness plugin bundle using the newly installed code.

    Returns None when no DeepSeek Harness plugin bundle is installed in this user's home.
    """
    plugin_dir = default_dsh_plugin_dir()
    if is_link(plugin_dir) or has_symlink_ancestor(plugin_dir):
        return {"ok": False, "reason": "DeepSeek Harness plugin directory is a symbolic link"}
    manifest_path = plugin_dir / "package.json"
    patch_path = plugin_dir / "cordis.patch.yml"
    if not (manifest_path.is_file() or patch_path.is_file()):
        return None
    command = [sys.executable, "-m", "essay_writer", "--attach-dsh"]
    if not dsh_reviewer_enabled(plugin_dir):
        command.append("--no-reviewer")
    env = dict(os.environ)
    env.setdefault("ESSAY_WRITER_INTERPRETER", sys.executable)
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "reason": (
                f"DeepSeek Harness plugin refresh did not finish: {redaction.scrub(str(exc))}"
            ),
        }
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "reason": "DeepSeek Harness plugin refresh did not return JSON"}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "DeepSeek Harness plugin refresh did not return an object"}
    return payload


def _verify_cosign_bundle(artifact: Path, bundle: Path) -> None:
    """Verify artifact against its Sigstore bundle using the pinned release workflow identity."""
    cosign = shutil.which("cosign")
    if not cosign:
        raise UpdateError("cosign is not on PATH; install cosign or omit --verify-signature")
    try:
        completed = subprocess.run(
            [
                cosign,
                "verify-blob",
                "--bundle",
                str(bundle),
                "--certificate-identity",
                CERTIFICATE_IDENTITY,
                "--certificate-oidc-issuer",
                CERTIFICATE_OIDC_ISSUER,
                str(artifact),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=COSIGN_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(
            f"cosign signature verification did not finish: {redaction.scrub(str(exc))}"
        ) from None
    if completed.returncode != 0:
        detail = redaction.scrub((completed.stderr or completed.stdout or "").strip())[-400:]
        if detail:
            raise UpdateError(f"cosign did not verify {artifact.name}: {detail}")
        raise UpdateError(f"cosign did not verify {artifact.name}")


def apply_update(
    force: bool = False,
    *,
    verify_signature: bool = False,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
    downloader: Callable[[str, Path], None] | None = None,
    signature_verifier: Callable[[Path, Path], None] | None = None,
    pip_runner: Callable[[list[str], Path], dict[str, Any]] | None = None,
    health_runner: Callable[[], dict[str, Any]] | None = None,
    antigravity_refresher: Callable[[], dict[str, Any] | None] | None = None,
    dsh_refresher: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Install the newest release over this copy. Never touches the essay tree."""
    current = __version__
    if is_dsh_managed_runtime():
        return {
            "ok": False,
            "updated": False,
            "current": current,
            "reason": (
                "This installation is managed by the DeepSeek Harness plugin "
                "(dsh-essay-writer) under ~/.essay-writer/dsh-runtime/. Update "
                "dsh-essay-writer from DeepSeek Harness -> Plugins instead of "
                "mutating the managed runtime in place."
            ),
            "url": RELEASES_PAGE,
        }
    check = check_update(fetcher)
    if check.get("ok") is not True:
        return {**check, "updated": False}
    if check.get("update_available") is not True:
        return {
            "ok": True,
            "updated": False,
            "current": current,
            "latest": check["latest"],
            "reason": "up-to-date",
            "url": check["url"],
        }
    if is_developer_checkout() and not force:
        return {
            "ok": False,
            "updated": False,
            "current": current,
            "latest": check["latest"],
            "reason": (
                "This is a source checkout. Run git pull, or pass --force to replace "
                "it with the release package."
            ),
            "url": check["url"],
        }
    latest = str(check["latest"])
    wanted = _archive_name(latest)
    assets = {asset["name"]: asset["url"] for asset in check.get("assets") or []}
    if wanted not in assets or "SHA256SUMS" not in assets:
        return {
            "ok": False,
            "updated": False,
            "current": current,
            "latest": latest,
            "reason": f"the release has no {wanted} or SHA256SUMS asset",
            "url": check["url"],
        }
    if verify_signature and SIGSTORE_BUNDLE_NAME not in assets:
        return {
            "ok": False,
            "updated": False,
            "current": current,
            "latest": latest,
            "reason": f"the release has no {SIGSTORE_BUNDLE_NAME} asset",
            "url": check["url"],
        }
    download = downloader or _download
    verify_sig = signature_verifier or _verify_cosign_bundle
    run_pip = pip_runner or _pip
    run_health = health_runner or _health_report
    refresh_antigravity = antigravity_refresher or _refresh_antigravity_plugin
    refresh_dsh = dsh_refresher or _refresh_dsh_plugin
    with tempfile.TemporaryDirectory(prefix="essay-writer-update-") as temporary:
        folder = Path(temporary)
        archive = folder / wanted
        sums = folder / "SHA256SUMS"
        try:
            download(assets[wanted], archive)
            download(assets["SHA256SUMS"], sums)
            if verify_signature:
                bundle_path = folder / SIGSTORE_BUNDLE_NAME
                download(assets[SIGSTORE_BUNDLE_NAME], bundle_path)
                verify_sig(sums, bundle_path)
            expected = _sum_for(sums.read_text(encoding="utf-8"), wanted)
        except (UpdateError, OSError, UnicodeDecodeError) as exc:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": str(exc),
                "url": check["url"],
            }
        if expected is None:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": f"SHA256SUMS does not list {wanted}",
                "url": check["url"],
            }
        if _sha256(archive) != expected:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": f"{wanted} did not match its SHA-256",
                "url": check["url"],
            }
        unpacked = folder / "unpacked"
        try:
            unpacked.mkdir()
            with gzip.open(archive, "rb") as gz_stream:
                bounded = _BoundedTarStream(gz_stream, MAX_ARCHIVE_UNPACKED_BYTES)
                with tarfile.open(fileobj=cast(IO[bytes], bounded), mode="r:") as bundle:
                    _safe_extract(bundle, unpacked)
        except (OSError, EOFError, zlib.error, tarfile.TarError, UpdateError) as exc:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": f"the release archive did not unpack: {exc}",
                "url": check["url"],
            }
        root = _project_root(unpacked)
        if root is None:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": "the release archive has no essay-writer project",
                "url": check["url"],
            }
        if (
            not (root / RUNTIME_REQUIREMENTS).is_file()
            or not (root / "requirements-build.txt").is_file()
        ):
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": "the release archive is missing hash-pinned requirements",
                "url": check["url"],
            }
        try:
            commands = [
                host_env.pip_install_command(
                    [
                        "--require-hashes",
                        "-r",
                        "requirements-build.txt",
                        "-r",
                        RUNTIME_REQUIREMENTS,
                    ]
                ),
                host_env.pip_install_command(
                    [
                        "--no-deps",
                        "--no-build-isolation",
                        "--upgrade",
                        str(root),
                    ]
                ),
            ]
        except host_env.InstallerUnavailableError as exc:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": exc.reason,
                "detail": str(exc),
                "url": check["url"],
            }
        steps: list[dict[str, Any]] = []
        try:
            with _update_lock():
                for index, command in enumerate(commands):
                    report = run_pip(command, root)
                    steps.append({"command": command, **report})
                    if report.get("returncode") != 0:
                        requirements_done = index > 0
                        reason = "the release install did not finish"
                        if requirements_done:
                            reason += ". The runtime dependencies were installed and were not rolled back."
                        windows_file_lock = False
                        if sys.platform == "win32":
                            combined_output = "\n".join(
                                str(report.get(key) or "") for key in ("stderr", "stdout")
                            ).casefold()
                            if any(
                                marker in combined_output
                                for marker in (
                                    "winerror 5",
                                    "winerror 32",
                                    "access is denied",
                                    "being used by another process",
                                )
                            ):
                                windows_file_lock = True
                                reason += (
                                    " A running Essay Writer process may still have files open on Windows — "
                                    "quit and reopen Antigravity (or your editor), then retry the update."
                                )
                        body: dict[str, Any] = {
                            "ok": False,
                            "updated": False,
                            "current": current,
                            "latest": latest,
                            "reason": reason,
                            "pip": steps,
                            "url": check["url"],
                        }
                        if windows_file_lock:
                            body["windows_file_lock"] = True
                        if requirements_done:
                            body["environment_changed"] = True
                            body["rolled_back"] = False
                        return body
                health = health_read(run_health())
                installed = health["version"]
                if health["ok"] is not True or installed != latest:
                    return {
                        "ok": False,
                        "updated": False,
                        "installed": True,
                        "environment_changed": True,
                        "rolled_back": False,
                        "current": current,
                        "latest": latest,
                        "reason": (
                            "essay_health did not report the new version. "
                            "The new code is on disk but unverified, and the environment was not rolled back."
                        ),
                        "health": health,
                        "url": check["url"],
                    }
                antigravity_plugin = refresh_antigravity()
                if antigravity_plugin is not None and antigravity_plugin.get("ok") is not True:
                    return {
                        "ok": False,
                        "updated": False,
                        "installed": True,
                        "environment_changed": True,
                        "rolled_back": False,
                        "current": current,
                        "latest": latest,
                        "reason": (
                            "The new version installed, but refreshing the Antigravity plugin failed. "
                            "The environment was not rolled back."
                        ),
                        "health": health,
                        "antigravity_plugin": antigravity_plugin,
                        "url": check["url"],
                    }
                dsh_plugin = refresh_dsh()
                if dsh_plugin is not None and dsh_plugin.get("ok") is not True:
                    failed_body: dict[str, Any] = {
                        "ok": False,
                        "updated": False,
                        "installed": True,
                        "environment_changed": True,
                        "rolled_back": False,
                        "current": current,
                        "latest": latest,
                        "reason": (
                            "The new version installed, but refreshing the DeepSeek Harness plugin failed. "
                            "The environment was not rolled back."
                        ),
                        "health": health,
                        "dsh_plugin": dsh_plugin,
                        "url": check["url"],
                    }
                    if antigravity_plugin is not None:
                        failed_body["antigravity_plugin"] = antigravity_plugin
                    return failed_body
        except UpdateError as exc:
            return {
                "ok": False,
                "updated": False,
                "current": current,
                "latest": latest,
                "reason": str(exc),
                "url": check["url"],
            }
    result: dict[str, Any] = {
        "ok": True,
        "updated": True,
        "from": current,
        "to": latest,
        "signature_verified": verify_signature,
        "pip": steps,
        "health": health,
        "restart_required": True,
        "url": check["url"],
    }
    if antigravity_plugin is not None:
        result["antigravity_plugin"] = antigravity_plugin
    if dsh_plugin is not None:
        result["dsh_plugin"] = dsh_plugin
    return result
