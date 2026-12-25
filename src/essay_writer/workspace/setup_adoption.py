"""Legacy setup discovery, locked adoption, and beside-app record verification.

Kept strictly below ``workspace/paths.py`` so adoption locking and shared-parent
safety checks live in one cohesive module without circular imports.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from essay_writer.workspace.durable import (
    file_lock,
    harden_private_dir,
    is_link,
    refuse_repo_write,
    replace_secret_bytes,
    replace_text,
)
from essay_writer.workspace.path_case import paths_equal_folded
from essay_writer.workspace.system_paths import (
    is_in_shared_temp_dir,
    is_world_writable_dir,
)

IGNORE_SETUP_SECRETS_ENV: Final[str] = "ESSAY_WRITER_IGNORE_SETUP_SECRETS"

_LEGACY_SKIP = frozenset(
    {
        ".essay-writer",
        ".git",
        ".venv",
        "Desktop",
        "Downloads",
        "Library",
        "Movies",
        "Music",
        "Pictures",
        "Public",
        "node_modules",
        "venv",
    }
)


def folder_from_setup(saved: dict[str, object]) -> str | None:
    """app_path is the folder later tools load. The word open is not a folder."""
    for key in ("app_path", "app"):
        raw = saved.get(key)
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text or text.casefold() == "open":
            continue
        return text
    return None


def _product_checkout(folder: Path) -> bool:
    """True when folder is an essay-writer checkout: pyproject and the package."""
    try:
        return (folder / "pyproject.toml").is_file() and (folder / "src" / "essay_writer").is_dir()
    except OSError:
        return False


def _essay_writer_named(folder: Path) -> bool:
    """True when a path part names the product folder, such as Essay-writer."""
    for part in folder.parts:
        folded = part.casefold().replace("_", "-").replace(" ", "-")
        if folded in {"essay-writer", "essaywriter"}:
            return True
    return False


def _is_legacy_roaming_root(folder: Path) -> bool:
    try:
        home = Path.home().resolve()
        resolved = folder.expanduser().resolve()
    except OSError:
        return True
    roots = (
        Path("/").resolve(),
        home,
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
    )
    return any(paths_equal_folded(resolved, root) for root in roots)


def _legacy_app_is_product(app: Path) -> bool:
    """True when the record names a real product folder, not a writer's folder.

    A genuine old install names an Essay-writer app path, or sits beside a
    product checkout (pyproject.toml and src/essay_writer in the app folder or
    its parent). Anything else is not adopted, so a stray home record cannot
    redirect the workspace root or copy its secrets home.
    """
    return _essay_writer_named(app) or _product_checkout(app) or _product_checkout(app.parent)


def _legacy_record(path: Path) -> bool:
    """True when setup.json is the old beside-app record for a product app folder."""
    if path.name != "setup.json" or is_link(path) or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    folder = folder_from_setup(data)
    if not folder:
        return False
    try:
        record_dir = path.resolve().parent
        app_raw = Path(folder).expanduser()
        if is_link(app_raw):
            return False
        app = app_raw.resolve()
        if not app.is_dir() or _is_legacy_roaming_root(app):
            return False
        if not paths_equal_folded(record_dir, app.parent) or not _legacy_app_is_product(app):
            return False
        for key in ("kb1_path", "kb1"):
            raw_kb1 = data.get(key)
            if isinstance(raw_kb1, str) and raw_kb1.strip():
                kb1_raw = Path(raw_kb1.strip()).expanduser()
                if is_link(kb1_raw):
                    return False
                kb1 = kb1_raw.resolve()
                if (
                    _is_legacy_roaming_root(kb1)
                    or _product_checkout(kb1)
                    or _product_checkout(kb1.parent)
                    or not paths_equal_folded(kb1.parent, record_dir)
                ):
                    return False
        return True
    except OSError:
        return False


def legacy_beside_setup() -> Path | None:
    """A setup.json written beside a product app before the home record existed.

    The search stays two folders under the home directory, and only a record
    that names a real product folder is adopted. The newest match wins.
    """
    home = Path.home()
    if not home.is_dir():
        return None
    found: list[Path] = []

    def consider(path: Path) -> None:
        if _legacy_record(path):
            found.append(path)

    try:
        children = list(home.iterdir())
    except OSError:
        return None
    for child in children:
        if (
            is_link(child)
            or not child.is_dir()
            or child.name.startswith(".")
            or child.name in _LEGACY_SKIP
        ):
            continue
        consider(child / "setup.json")
        try:
            nested = list(child.iterdir())
        except OSError:
            continue
        for grand in nested:
            if (
                is_link(grand)
                or not grand.is_dir()
                or grand.name.startswith(".")
                or grand.name in _LEGACY_SKIP
            ):
                continue
            consider(grand / "setup.json")
    if not found:
        return None
    found.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return found[0]


def adopt_legacy_setup(legacy: Path, dest: Path, *, secret_filename: str) -> None:
    """Copy a product beside-app record into the home record under ``.setup.lock``."""
    if is_link(legacy) or is_link(dest):
        raise OSError("refusing symlink setup adoption path")
    refuse_repo_write(dest)
    dir_mode = 0o700 if (not dest.parent.exists() and dest.parent.name == ".essay-writer") else None
    with file_lock(dest.parent / ".setup.lock", dir_mode=dir_mode, file_mode=0o600):
        if is_link(dest):
            raise OSError("refusing symlink setup adoption path")
        if dest.is_file():
            return
        if is_link(legacy) or not legacy.is_file():
            return
        existed = dest.parent.exists()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if (not existed or dir_mode is not None) and dest.parent.name == ".essay-writer":
            harden_private_dir(dest.parent, 0o700)
        replace_text(dest, legacy.read_text(encoding="utf-8"))
        if os.environ.get(IGNORE_SETUP_SECRETS_ENV, "").strip() == "1":
            return
        secret = legacy.parent / secret_filename
        if is_link(secret) or not secret.is_file():
            return
        dest_secret = dest.parent / secret_filename
        if is_link(dest_secret):
            raise OSError("refusing symlink secret destination")
        if dest_secret.exists():
            return
        replace_secret_bytes(dest_secret, secret.read_bytes())


def _is_unsafe_setup_parent(
    parent: Path,
    *,
    is_roam_root_fn: Callable[[Path], bool],
) -> bool:
    """True when ``parent`` is a roaming root, world-writable dir, or shared temp folder."""
    if is_roam_root_fn(parent):
        return True
    if is_world_writable_dir(parent):
        return True
    if is_in_shared_temp_dir(parent):
        return True
    return False


def _setup_names_app(
    path: Path,
    *,
    has_symlink_ancestor_fn: Callable[[Path], bool],
    is_roam_root_fn: Callable[[Path], bool],
) -> Path | None:
    """App folder named by a safe non-symlink ``setup.json`` sitting beside that folder."""
    if (
        path.name != "setup.json"
        or is_link(path)
        or is_link(path.parent)
        or has_symlink_ancestor_fn(path)
        or not path.is_file()
    ):
        return None
    if _is_unsafe_setup_parent(path.parent, is_roam_root_fn=is_roam_root_fn):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    folder = folder_from_setup(data)
    if not folder:
        return None
    try:
        app_raw = Path(folder).expanduser()
        if is_link(app_raw):
            return None
        app = app_raw.resolve()
        record = path.resolve()
    except OSError:
        return None
    if _is_unsafe_setup_parent(record.parent, is_roam_root_fn=is_roam_root_fn):
        return None
    if not paths_equal_folded(record.parent, app.parent):
        return None
    return app


def beside_app_setup(
    root: Path,
    *,
    has_symlink_ancestor_fn: Callable[[Path], bool],
    is_roam_root_fn: Callable[[Path], bool],
) -> Path | None:
    """setup.json beside the chosen app folder for this run.

    The run root is that app folder, or a sibling of it when the root is only
    isolating this run. Symlinked setup/parents and shared/world-writable temp
    or roaming parent directories are rejected.
    """
    root_expanded = root.expanduser()
    if is_link(root_expanded) or has_symlink_ancestor_fn(root_expanded):
        return None
    try:
        root_resolved = root_expanded.resolve()
    except OSError:
        root_resolved = root_expanded
    candidate = root_resolved.parent / "setup.json"
    app = _setup_names_app(
        candidate,
        has_symlink_ancestor_fn=has_symlink_ancestor_fn,
        is_roam_root_fn=is_roam_root_fn,
    )
    if app is None:
        return None
    if paths_equal_folded(root_resolved, app):
        return candidate
    if paths_equal_folded(root_resolved.parent, app.parent):
        if _is_unsafe_setup_parent(candidate.parent, is_roam_root_fn=is_roam_root_fn):
            return None
        return candidate
    return None
