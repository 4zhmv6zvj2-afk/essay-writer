"""Leaf store for local setup secrets, sensitive-file exclusions, and search-key status.

Sits below ``install/``, ``research/``, and ``diagnostics/`` so reading a stored
secret or Consensus toggle never pulls the ``essay_setup`` tool into research
or creates a cycle back into ``research/search.py``.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from essay_writer.workspace import durable as _durable
from essay_writer.workspace import paths as _paths

SETUP_SENSITIVE_FILES = frozenset({"setup.json", "setup.secrets.json"})


def _is_roam_root(path: Path) -> bool:
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        resolved = Path(path.expanduser())
    home = Path.home().resolve()
    if resolved == home or resolved == (home / "Documents").resolve():
        return True
    if resolved == Path("/Volumes").resolve() or resolved == Path("/").resolve():
        return True
    parts = resolved.parts
    return len(parts) == 3 and parts[1] == "Volumes"


def secrets_path(record_path: Path) -> Path:
    return record_path.parent / "setup.secrets.json"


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
    """Create or replace a secret file atomically with mode 0600 before any content exists.

    ``tempfile.mkstemp`` creates the temp file at mode 0600 in the target folder,
    ``fchmod`` tightens it, bytes are fsynced, and ``os.replace`` swaps it in
    atomically. The caller owns mkdir and maps OSError onto its failure message.
    """
    _durable.refuse_repo_write(path)
    if path.is_symlink():
        raise OSError("refusing symlink secret path")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, 0o600)
        except AttributeError:
            pass
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd = -1
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise OSError("refusing symlink secret path")
        os.replace(tmp_path, path)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def read_setup_secret(name: str) -> str | None:
    """Local setup secret. Never returned from a door reply.

    When ESSAY_WRITER_ROOT is set, this still reads the file confirm wrote
    beside the chosen app folder, including when the cloud workspace is missing.
    """
    if os.environ.get("ESSAY_WRITER_ROOT"):
        record = _paths.setup_record_for_run()
    else:
        record = _paths.resolve_setup_record()
    if record is None:
        return None
    path = secrets_path(record)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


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


def safe_beside_mirror_dir(app_parent: Path) -> bool:
    """True only when mirroring setup files into app_parent stays off shared, home, or workspace trees."""
    if (
        app_parent.is_symlink()
        or (app_parent / "setup.json").is_symlink()
        or (app_parent / "setup.secrets.json").is_symlink()
    ):
        return False
    try:
        resolved = app_parent.expanduser().resolve()
    except OSError:
        return False
    if (
        _durable.repo_save_refused(resolved / "setup.secrets.json")
        or _is_roam_root(resolved)
        or _paths.refuse_internal_volume(resolved)
    ):
        return False
    if resolved in {
        Path(tempfile.gettempdir()).resolve(),
        Path("/", "tmp").resolve(),
        Path("/", "var", "tmp").resolve(),
    }:
        return False
    try:
        docs_root = (Path.home() / "Documents").resolve()
        if resolved == docs_root or resolved.is_relative_to(docs_root):
            return False
    except OSError:
        return False
    try:
        if _paths.CLOUD_WORKSPACE.is_dir() and resolved.is_relative_to(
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
