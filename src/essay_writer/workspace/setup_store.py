"""Leaf store for local setup secrets, sensitive-file exclusions, and search-key status.

Sits below ``install/``, ``research/``, and ``diagnostics/`` so reading a stored
secret or Consensus toggle never pulls the ``essay_setup`` tool into research
or creates a cycle back into ``research/search.py``.
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from essay_writer.workspace import durable as _durable
from essay_writer.workspace import paths as _paths

SETUP_SENSITIVE_FILES = frozenset({"setup.json", "setup.secrets.json"})
IGNORE_SETUP_SECRETS_ENV: Final[str] = "ESSAY_WRITER_IGNORE_SETUP_SECRETS"
_SETUP_LOCK = ".setup.lock"


def secrets_path(record_path: Path) -> Path:
    return record_path.parent / "setup.secrets.json"


def canonical_record_path() -> Path:
    """Resolve canonical setup.json path across saved setup, ESSAY_WRITER_ROOT, cloud, and home."""
    record = _paths.saved_setup_path()
    if record is not None:
        return record
    run_record = _paths.setup_record_for_run()
    if run_record is not None:
        return run_record
    env_root = os.environ.get("ESSAY_WRITER_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser() / _paths.SETUP_DIRNAME / "setup.json"
    if _paths.has_cloud_workspace():
        return _paths.CLOUD_WORKSPACE / _paths.SETUP_DIRNAME / "setup.json"
    return _paths.local_setup_record()


def ensure_setup_dir(parent: Path) -> None:
    """Create setup directory after repo-write guard, enforcing 0700 on new .essay-writer."""
    _durable.refuse_repo_write(parent / "setup.secrets.json")
    existed = parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    if not existed and parent.name == ".essay-writer":
        _durable.harden_private_dir(parent, 0o700)


@contextmanager
def setup_lock(record_path: Path) -> Iterator[None]:
    """Cross-process exclusive lock for setup.json and setup.secrets.json in ``record_path.parent``."""
    parent = Path(record_path).parent
    dir_mode = 0o700 if (not parent.exists() and parent.name == ".essay-writer") else None
    with _durable.file_lock(
        parent / _SETUP_LOCK,
        dir_mode=dir_mode,
        file_mode=0o600,
    ):
        yield


def secrets_present(secrets: Mapping[str, str]) -> dict[str, bool]:
    """Non-secret presence booleans for search and optional reranker credentials."""
    return {
        "openalex": bool(secrets.get("OPENALEX_API_KEY", "").strip()),
        "unpaywall": bool(secrets.get("ESSAY_WRITER_UNPAYWALL_EMAIL", "").strip()),
        "consensus": bool(secrets.get("CONSENSUS_API_KEY", "").strip()),
        "google_cloud": bool(secrets.get("GOOGLE_CLOUD_PROJECT", "").strip()),
        "gemini": bool(secrets.get("GEMINI_API_KEY", "").strip()),
        "typesafe": bool(secrets.get("TYPESAFE_API_KEY", "").strip()),
        "openrouter": bool(secrets.get("OPENROUTER_API_KEY", "").strip()),
    }


def read_secret_dict(path: Path) -> dict[str, str]:
    """Secrets already on disk. A missing, damaged, or non-object file keeps none."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: value
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str) and value.strip()
    }


def is_valid_api_key(value: str) -> bool:
    """True when an API key is non-empty printable ASCII without whitespace or control chars."""
    if not isinstance(value, str) or not value:
        return False
    return all(not ch.isspace() and 32 <= ord(ch) < 127 for ch in value)


def write_secret_text(path: Path, text: str) -> None:
    """Create or replace a secret file atomically with mode 0600 before any content exists."""
    _durable.replace_secret_text(path, text)


def _paths_differ(first: Path, second: Path) -> bool:
    try:
        return first.resolve() != second.resolve()
    except OSError:
        return True


def restore_file_bytes(path: Path, prior: bytes | None, *, secret: bool) -> None:
    """Best-effort rollback of a secret or setup record file to its prior bytes."""
    with contextlib.suppress(OSError, _durable.RepoSaveRefused):
        if prior is None:
            path.unlink(missing_ok=True)
        elif secret:
            _durable.replace_secret_bytes(path, prior)
        else:
            _durable.replace_bytes(path, prior)


def _sync_record_booleans(record_path: Path, present: Mapping[str, bool]) -> dict[str, Any] | None:
    if not record_path.is_file():
        return None
    loaded = _durable.read_json(record_path)
    if not isinstance(loaded, dict):
        return None
    loaded["openalex_key"] = bool(present["openalex"])
    loaded["unpaywall_email"] = bool(present["unpaywall"])
    loaded["consensus_key"] = bool(present["consensus"])
    _durable.replace_text(record_path, json.dumps(loaded, indent=2) + "\n")
    return loaded


def _beside_mirror_paths(
    record_path: Path, record_data: Mapping[str, Any] | None
) -> tuple[Path, Path] | None:
    if not isinstance(record_data, Mapping):
        return None
    app_raw = record_data.get("app_path") or record_data.get("app")
    if not isinstance(app_raw, str) or not app_raw.strip() or "\x00" in app_raw:
        return None
    try:
        app_path = Path(app_raw).expanduser()
    except (OSError, RuntimeError, ValueError):
        return None
    if not app_path.is_absolute():
        return None
    app_parent = app_path.parent
    beside_record = app_parent / "setup.json"
    if (
        _paths.is_link(beside_record)
        or not beside_record.is_file()
        or not safe_beside_mirror_dir(app_parent)
    ):
        return None
    return beside_record, app_parent / "setup.secrets.json"


def beside_mirror_record_path(
    record_path: Path, record_data: Mapping[str, Any] | None
) -> Path | None:
    """Return the safe existing beside-app ``setup.json`` mirror path, or ``None``."""
    beside = _beside_mirror_paths(record_path, record_data)
    return beside[0] if beside is not None else None


def update_setup_secrets(
    mutator: Callable[[dict[str, str]], dict[str, str] | None],
    *,
    record_path: Path | None = None,
    secret_path: Path | None = None,
    sync_record_booleans: bool = True,
    mirror_beside: bool = True,
    secret_writer: Callable[[Path, str], None] | None = None,
) -> tuple[dict[str, str], bool]:
    """Atomically read-modify-write setup.secrets.json under ``setup_lock``.

    Re-reads disk state inside the lock immediately before calling ``mutator``,
    updates search-key booleans on ``record_path`` when requested, mirrors to
    a safe beside-app folder when present, and rolls back primary writes if a
    subsequent record or mirror write fails.

    When ``mutator`` returns ``None``, nothing is written and ``(current, False)``
    is returned.
    """
    target_record = Path(record_path) if record_path is not None else canonical_record_path()
    target_secret = Path(secret_path) if secret_path is not None else secrets_path(target_record)
    writer = secret_writer if secret_writer is not None else write_secret_text

    _durable.refuse_repo_write(target_secret)
    with setup_lock(target_record):
        ensure_setup_dir(target_secret.parent)
        current = read_secret_dict(target_secret)
        updated = mutator(dict(current))
        if updated is None:
            return current, False

        prior_secret = (
            target_secret.read_bytes()
            if target_secret.is_file() and not _paths.is_link(target_secret)
            else None
        )
        prior_record = (
            target_record.read_bytes()
            if target_record.is_file() and not _paths.is_link(target_record)
            else None
        )

        secret_text = json.dumps(updated, indent=2) + "\n"
        writer(target_secret, secret_text)

        present = secrets_present(updated)
        record_data: dict[str, Any] | None
        if sync_record_booleans:
            try:
                record_data = _sync_record_booleans(target_record, present)
            except (OSError, _durable.RepoSaveRefused):
                restore_file_bytes(target_secret, prior_secret, secret=True)
                raise
        else:
            record_data = _durable.read_json(target_record)

        if not mirror_beside:
            return updated, False

        beside = _beside_mirror_paths(target_record, record_data)
        if beside is None:
            return updated, False

        beside_record, beside_secret = beside
        mirrored = False
        prior_beside_secret = (
            beside_secret.read_bytes()
            if beside_secret.is_file() and not _paths.is_link(beside_secret)
            else None
        )
        try:
            if _paths_differ(beside_secret, target_secret):
                beside_secret.parent.mkdir(parents=True, exist_ok=True)
                writer(beside_secret, secret_text)
                mirrored = True
            if sync_record_booleans and _paths_differ(beside_record, target_record):
                _sync_record_booleans(beside_record, present)
        except (OSError, _durable.RepoSaveRefused):
            if mirrored:
                restore_file_bytes(beside_secret, prior_beside_secret, secret=True)
            restore_file_bytes(target_secret, prior_secret, secret=True)
            if sync_record_booleans:
                restore_file_bytes(target_record, prior_record, secret=False)
            raise
        return updated, mirrored


def ignore_setup_secrets_enabled() -> bool:
    """True when an embedded host disables fallback reads from setup.secrets.json."""
    return os.environ.get(IGNORE_SETUP_SECRETS_ENV, "").strip() == "1"


def read_setup_secret(name: str) -> str | None:
    """Local setup secret. Never returned from a door reply.

    When ESSAY_WRITER_ROOT is set, this still reads the file confirm wrote
    beside the chosen app folder, including when the cloud workspace is missing.
    When ESSAY_WRITER_IGNORE_SETUP_SECRETS is ``"1"``, returns ``None`` so
    embedded hosts never fall back to stored setup secrets; redaction scans
    via ``candidate_secret_files()`` and ``read_secret_dict()`` are unaffected.
    """
    if ignore_setup_secrets_enabled():
        return None
    env_root = os.environ.get("ESSAY_WRITER_ROOT", "").strip()
    if env_root:
        record = _paths.setup_record_for_run()
        if record is None:
            record = Path(env_root).expanduser() / _paths.SETUP_DIRNAME / "setup.json"
    else:
        record = _paths.resolve_setup_record()
        if record is None and not _paths.has_cloud_workspace():
            record = _paths.local_setup_record()
    if record is None:
        return None
    value = read_secret_dict(secrets_path(record)).get(name)
    return value.strip() if value else None


def candidate_secret_files() -> list[Path]:
    """Candidate ``setup.secrets.json`` locations for redaction scans."""
    secret_files: list[Path] = []
    record = (
        _paths.setup_record_for_run()
        if os.environ.get("ESSAY_WRITER_ROOT")
        else _paths.resolve_setup_record()
    )
    if record is not None:
        secret_files.append(secrets_path(record))
    if not os.environ.get("ESSAY_WRITER_ROOT"):
        with contextlib.suppress(OSError):
            secret_files.append(secrets_path(_paths.local_setup_record()))
    with contextlib.suppress(OSError):
        root = _paths.workspace_root()
        secret_files.append(root / _paths.SETUP_DIRNAME / "setup.secrets.json")
        secret_files.append(root.parent / "setup.secrets.json")
    return secret_files


def _has_private_user_ancestor(resolved: Path, shared_root: Path) -> bool:
    """True when an existing non-symlink directory strictly under shared_root is owner-only (0700)."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    uid = geteuid()
    candidate = resolved
    while candidate != shared_root and candidate.is_relative_to(shared_root):
        try:
            st = os.lstat(candidate)
        except OSError:
            candidate = candidate.parent
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and (st.st_mode & 0o077) == 0:
            return True
        candidate = candidate.parent
    return False


def safe_beside_mirror_dir(app_parent: Path) -> bool:
    """True only when mirroring setup files into app_parent stays off shared, home, or workspace trees."""
    if (
        _paths.is_link(app_parent)
        or _paths.is_link(app_parent / "setup.json")
        or _paths.is_link(app_parent / "setup.secrets.json")
    ):
        return False
    try:
        _paths.refuse_absolute_symlink_chain(app_parent)
    except OSError:
        return False
    try:
        resolved = app_parent.expanduser().resolve()
    except OSError:
        return False
    if (
        _durable.repo_save_refused(resolved / "setup.secrets.json")
        or _paths.is_roam_root(resolved)
        or _paths.refuse_internal_volume(resolved)
    ):
        return False
    tempdir = Path(tempfile.gettempdir()).resolve()
    shared_temp_roots: list[Path] = []
    raw_temp_roots: list[Path] = [
        Path("/", "tmp"),
        Path("/", "private", "tmp"),
        Path("/", "var", "tmp"),
        Path("/", "private", "var", "tmp"),
    ]
    if sys.platform == "win32":
        sys_root = Path((os.environ.get("SystemRoot") or "").strip() or "C:\\Windows")
        sys_drive = (os.environ.get("SystemDrive") or "").strip() or "C:"
        win_temp_dir = sys_root / "Temp"
        drive_temp_dir = Path(f"{sys_drive}\\Temp")
        raw_temp_roots.extend((win_temp_dir, drive_temp_dir))
    for raw_root in raw_temp_roots:
        try:
            resolved_root = raw_root.resolve()
        except OSError:
            resolved_root = raw_root
        if resolved_root not in shared_temp_roots:
            shared_temp_roots.append(resolved_root)
    if resolved == tempdir or resolved in shared_temp_roots:
        return False
    if sys.platform == "win32":
        try:
            home_resolved = Path.home().resolve()
        except (OSError, RuntimeError):
            home_resolved = None
        # Reject ALL subdirectories when tempdir itself is shared (outside Path.home()).
        if home_resolved is None or not tempdir.is_relative_to(home_resolved):
            if resolved.is_relative_to(tempdir):
                return False
        sys_root = Path((os.environ.get("SystemRoot") or "").strip() or "C:\\Windows")
        sys_drive = (os.environ.get("SystemDrive") or "").strip() or "C:"
        public_dir = Path((os.environ.get("PUBLIC") or "").strip() or f"{sys_drive}\\Users\\Public")
        win_system_trees: list[Path] = [
            sys_root,
            Path((os.environ.get("ProgramFiles") or "").strip() or "C:\\Program Files"),
            Path((os.environ.get("ProgramFiles(x86)") or "").strip() or "C:\\Program Files (x86)"),
            Path((os.environ.get("ProgramData") or "").strip() or "C:\\ProgramData"),
            public_dir,
            Path(f"{sys_drive}\\Users\\Default"),
            Path(f"{sys_drive}\\Temp"),
        ]
        for win_tree in win_system_trees:
            try:
                tree_resolved = win_tree.resolve()
            except OSError:
                tree_resolved = win_tree
            if resolved == tree_resolved or resolved.is_relative_to(tree_resolved):
                return False
        for od_root in _paths.onedrive_roots():
            try:
                od_resolved = od_root.resolve()
            except OSError:
                od_resolved = od_root
            if resolved == od_resolved or resolved.is_relative_to(od_resolved):
                return False
    else:
        try:
            if (
                tempdir not in shared_temp_roots
                and tempdir.is_dir()
                and (tempdir.stat().st_mode & 0o002) != 0
            ):
                shared_temp_roots.append(tempdir)
        except OSError:
            pass
    for root in shared_temp_roots:
        if resolved.is_relative_to(root) and not _has_private_user_ancestor(resolved, root):
            return False
    try:
        home_docs = (Path.home() / "Documents").resolve()
        if resolved == home_docs or resolved.is_relative_to(home_docs):
            return False
        user_docs_raw = _paths.user_documents_dir().expanduser()
        blocked_roots: list[Path] = [user_docs_raw]
        parent_name = user_docs_raw.parent.name.casefold()
        if parent_name == "onedrive" or parent_name.startswith("onedrive - "):
            blocked_roots.append(user_docs_raw.parent)
        cand_stripped, cand_unc = _paths._strip_win_device_prefix(str(app_parent.expanduser()))
        cand_win = PureWindowsPath(ntpath.normpath(cand_stripped))
        cand_is_win = (
            cand_unc
            or cand_win.drive.startswith("\\\\")
            or (len(cand_win.drive) == 2 and cand_win.drive[1] == ":")
        )
        for blocked_raw in blocked_roots:
            blocked_resolved = blocked_raw.resolve()
            if resolved == blocked_resolved or resolved.is_relative_to(blocked_resolved):
                return False
            if sys.platform == "win32" and cand_is_win:
                root_stripped, root_unc = _paths._strip_win_device_prefix(str(blocked_raw))
                root_win = PureWindowsPath(ntpath.normpath(root_stripped))
                root_is_win = (
                    root_unc
                    or root_win.drive.startswith("\\\\")
                    or (len(root_win.drive) == 2 and root_win.drive[1] == ":")
                )
                if root_is_win and (cand_win == root_win or cand_win.is_relative_to(root_win)):
                    return False
    except OSError:
        return False
    try:
        if _paths.has_cloud_workspace() and resolved.is_relative_to(
            _paths.CLOUD_WORKSPACE.resolve()
        ):
            return False
    except OSError:
        return False
    if resolved.name.casefold() in {"essay-writer", "uploads", "kb1", "loose"}:
        return False
    try:
        ws = _paths.workspace_root().resolve()
        if resolved.is_relative_to(ws) and resolved != ws:
            rel = resolved.relative_to(ws).parts
            if rel and rel[0].casefold() in {"essay-writer", "uploads", "kb1", "loose"}:
                return False
    except OSError:
        return False
    return True


def consensus_api_key() -> str | None:
    raw = os.environ.get("CONSENSUS_API_KEY", "").strip()
    if raw:
        return raw
    return read_setup_secret("CONSENSUS_API_KEY")


def consensus_paid_flag() -> str | None:
    """ESSAY_WRITER_CONSENSUS_PAID: 0 free, 1 paid. The key is not included."""
    raw = os.environ.get("ESSAY_WRITER_CONSENSUS_PAID", "").strip()
    if raw in {"0", "1"}:
        return raw
    stored = read_setup_secret("ESSAY_WRITER_CONSENSUS_PAID")
    if stored in {"0", "1"}:
        return stored
    return None


def consensus_status_for(key_present: bool) -> dict[str, Any]:
    """Whether dig calls Consensus. The key itself is never included.

    A key turns Consensus on for the search. No key leaves Consensus off and the search stays
    on OpenAlex. ESSAY_WRITER_CONSENSUS=0 turns Consensus off. ESSAY_WRITER_CONSENSUS=1
    turns it on when a key is present. Any other value leaves Consensus off.
    """
    switch = os.environ.get("ESSAY_WRITER_CONSENSUS", "").strip()
    if switch == "0":
        remind = (
            "Consensus is off (ESSAY_WRITER_CONSENSUS=0). "
            "Dig still uses OpenAlex. Set ESSAY_WRITER_CONSENSUS=1 to allow Consensus when a key is present."
        )
        return {"switch": "0", "enabled": False, "key_present": key_present, "remind": remind}
    if switch == "1":
        if key_present:
            remind = "Consensus is on (ESSAY_WRITER_CONSENSUS=1) and a key is present. Set 0 to turn it off."
            return {"switch": "1", "enabled": True, "key_present": True, "remind": remind}
        remind = (
            "ESSAY_WRITER_CONSENSUS=1 but no Consensus key is stored. "
            "Consensus is off. OpenAlex still runs. Set 0 to turn the reminder off."
        )
        return {"switch": "1", "enabled": False, "key_present": False, "remind": remind}
    if switch:
        remind = "ESSAY_WRITER_CONSENSUS must be 0 or 1. Consensus is off until it is."
        return {"switch": switch, "enabled": False, "key_present": key_present, "remind": remind}
    if key_present:
        remind = (
            "Consensus is on for dig because a key is present. "
            "ESSAY_WRITER_CONSENSUS=0 turns it off."
        )
        return {"switch": "unset", "enabled": True, "key_present": True, "remind": remind}
    remind = (
        "No Consensus key. Consensus is off. Dig uses OpenAlex. "
        "A stored key turns Consensus on. ESSAY_WRITER_CONSENSUS=0 keeps it off."
    )
    return {"switch": "unset", "enabled": False, "key_present": False, "remind": remind}


def consensus_status() -> dict[str, Any]:
    """Kill switch for dig and health. The key itself is never included."""
    body = consensus_status_for(consensus_api_key() is not None)
    body["paid"] = consensus_paid_flag()
    return body
