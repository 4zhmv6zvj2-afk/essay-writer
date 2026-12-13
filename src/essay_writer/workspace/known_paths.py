"""Known paths for the research stages.

Mid-office Grok Build opens a research file only when that path is already
allowed. The repo checkout is code. It is not a student save. Research
does not search home, whole Documents, or whole Volumes, and it does not
invent a student folder.
"""

from __future__ import annotations

import json
from pathlib import Path

from essay_writer.research.download_state import load_download_state
from essay_writer.workspace import durable as _durable
from essay_writer.workspace.paths import (
    essay_dir,
    kb1_module_dir,
    kb1_root,
    kb1_sequence_dir,
    module_code,
    refuse_internal_volume,
    sequence_number,
    uploads_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _SENSITIVE_NAMES
from essay_writer.workspace.state import read_folder_state

RESEARCH_STAGES = ("annotated-bibliography", "critical-review")

KNOWN_PATHS_LINE = "\n".join(
    (
        "Research file work on this computer opens only a path already allowed for this sequence.",
        "Allowed: the code checkout, and that checkout is code only, not a student save.",
        "Essay-writer/<module>/ workflow files.",
        "uploads/<module>/ when that is the product path.",
        "a path already named on the download list, the annotation, or a known project file for this sequence.",
        "local subject notes for this module when the module needs it.",
        "Do not search the home folder, whole Documents, or whole Volumes for papers.",
        "Do not invent a student folder path.",
        "Do not save student work in the code checkout.",
    )
)

_PATH_KEYS = frozenset({"path", "locator", "file"})

_LOG_FILENAMES = frozenset(
    {"incident.jsonl", "debug.log", "ml-events.jsonl", "debug.zip", "support.zip"}
)


def _is_sensitive_or_hidden(path: Path, raw: str | None = None) -> bool:
    if path.name.casefold() in _SENSITIVE_NAMES:
        return True
    if raw is not None:
        cleaned = raw.strip().replace("\\", "/")
        if "\x00" in cleaned:
            return True
        if any(part == ".." for part in cleaned.split("/")):
            return True
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    return False


def _is_cross_essay_product_path(essay_id: str, path: Path) -> bool:
    """True when path sits under another essay's product folder."""
    module = module_code(essay_id)
    seq_num = sequence_number(essay_id)
    essay_writer_root = (workspace_root() / "Essay-writer").resolve()
    kb1_base = kb1_root().resolve()
    kb1_ew_root = (kb1_root() / "Essay-writer").resolve()
    allowed_kb1 = (
        kb1_sequence_dir(essay_id, seq_num) if seq_num is not None else kb1_module_dir(essay_id)
    )
    allowed_kb1_ew = (
        kb1_root() / "Essay-writer" / module / "versions" / str(seq_num)
        if seq_num is not None
        else kb1_root() / "Essay-writer" / module
    )
    roots = (
        workspace_root() / "Essay-writer",
        workspace_root() / "uploads",
        kb1_root(),
        kb1_root() / "Essay-writer",
    )
    for root in roots:
        if _is_under(path, root):
            try:
                rel = path.resolve().relative_to(root.resolve()).parts
            except (OSError, ValueError):
                continue
            if (
                rel
                and rel[0].casefold() != module.casefold()
                and rel[0].casefold() != "essay-writer"
            ):
                return True
            try:
                root_resolved = root.resolve()
            except OSError:
                root_resolved = root
            if (
                len(rel) >= 3
                and rel[0].casefold() == module.casefold()
                and rel[1].casefold() == "versions"
            ):
                if root_resolved == essay_writer_root and not _is_under(path, work_dir(essay_id)):
                    return True
                if root_resolved == kb1_base and not _is_under(path, allowed_kb1):
                    return True
                if root_resolved == kb1_ew_root and not _is_under(path, allowed_kb1_ew):
                    return True
    return False


def is_roam_root(path: Path) -> bool:
    """True for home, whole Documents, a volume, or the Volumes folder.

    A file inside those trees is not a roam root. Searching the tree is.
    """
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


def _resolve(raw: str) -> Path | None:
    text = raw.strip().replace("\\", "/")
    if not text:
        return None
    try:
        path = Path(text).expanduser()
    except OSError:
        return None
    if not path.is_absolute():
        path = workspace_root() / path
    try:
        return path.resolve()
    except OSError:
        return path


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


_MAC_ROOT_SYMLINKS = frozenset({Path("/", "var"), Path("/", "tmp"), Path("/", "etc")})


def _has_symlink_component(raw_path: Path, *, relative_root: Path | None = None) -> bool:
    """True when ``raw_path`` or any intermediate component below its root is a symlink."""
    if raw_path.is_symlink():
        return True
    if relative_root is not None:
        try:
            rel_parts = raw_path.relative_to(relative_root).parts
        except ValueError:
            rel_parts = ()
        if rel_parts:
            cur = relative_root
            for part in rel_parts:
                cur = cur / part
                if cur.is_symlink():
                    return True
            return False
    cur = Path(raw_path.anchor) if raw_path.anchor else Path(".")
    for part in raw_path.parts[1:] if raw_path.anchor else raw_path.parts:
        cur = cur / part
        if cur in _MAC_ROOT_SYMLINKS:
            continue
        if cur.is_symlink():
            return True
    return False


def _collect_paths(value: object, found: set[Path], essay_id: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _PATH_KEYS and isinstance(item, str):
                raw_text = item.strip()
                if not raw_text or "\x00" in raw_text:
                    continue
                if any(part == ".." for part in raw_text.replace("\\", "/").split("/")):
                    continue
                raw_path = Path(raw_text).expanduser()
                rel_root: Path | None = None
                if not raw_path.is_absolute():
                    rel_root = workspace_root()
                    raw_path = rel_root / raw_text.replace("\\", "/")
                if _has_symlink_component(raw_path, relative_root=rel_root):
                    continue
                resolved = _resolve(raw_text)
                if resolved is None or _is_sensitive_or_hidden(resolved, raw_text):
                    continue
                if refuse_internal_volume(raw_path) or refuse_internal_volume(resolved):
                    continue
                if any(part.startswith(".") for part in raw_path.parts):
                    continue
                if _is_cross_essay_product_path(essay_id, resolved):
                    continue
                if _durable.repo_save_refused(resolved):
                    continue
                found.add(resolved)
            elif isinstance(item, (dict, list)):
                _collect_paths(item, found, essay_id)
    elif isinstance(value, list):
        for item in value:
            _collect_paths(item, found, essay_id)


def known_recorded_paths(essay_id: str) -> set[Path]:
    """Paths already stored for this sequence. Does not search the disk."""
    found: set[Path] = set()
    folder = work_dir(essay_id)
    dl_state = load_download_state(essay_id)
    for section in ("papers", "failures"):
        _collect_paths(dl_state.get(section), found, essay_id)
    state = read_folder_state(folder) or {}
    research = state.get("research")
    if isinstance(research, dict):
        for depth in ("summary", "full"):
            rec = research.get(depth)
            if isinstance(rec, dict) and "sources" in rec:
                _collect_paths(rec.get("sources"), found, essay_id)
    output = folder / "output"
    for name in ("annotation.docx", "download-list.docx", "papers.zip", "critical-reviews.zip"):
        found.add((output / name).resolve())
    return found


def _product_kind(essay_id: str, path: Path) -> str | None:
    if _is_cross_essay_product_path(essay_id, path):
        return None
    module = module_code(essay_id)
    checks = (
        (kb1_module_dir(essay_id), "kb1"),
        (kb1_root() / "Essay-writer" / module, "kb1"),
        (essay_dir(essay_id) / "kb1", "kb1"),
        (uploads_dir(essay_id), "uploads"),
        (essay_dir(essay_id), "workflow"),
    )
    for root, kind in checks:
        if _is_under(path, root):
            try:
                rel_parts = path.resolve().relative_to(root.resolve()).parts
            except (OSError, ValueError):
                return None
            if any(part.startswith(".") for part in rel_parts):
                return None
            return kind
    return None


def allow_research_path(essay_id: str, raw: object, *, save: bool = False) -> dict[str, object]:
    """Decide one research path. This does not look for other files."""
    if not isinstance(raw, str) or not raw.strip():
        return {"allowed": False, "kind": "missing", "reason": "No path was named.", "path": ""}
    raw_text = raw.strip()
    if "\x00" in raw_text:
        return {"allowed": False, "kind": "invented", "reason": "Invalid path.", "path": ""}
    raw_path = Path(raw_text).expanduser()
    rel_root: Path | None = None
    if not raw_path.is_absolute():
        rel_root = workspace_root()
        raw_path = rel_root / raw_text.replace("\\", "/")
    if _has_symlink_component(raw_path, relative_root=rel_root):
        return {
            "allowed": False,
            "kind": "invented",
            "reason": "Symbolic links are not allowed.",
            "path": raw_text,
        }
    path = _resolve(raw_text)
    if path is None:
        return {"allowed": False, "kind": "missing", "reason": "No path was named.", "path": ""}
    if path.name.casefold() in _SENSITIVE_NAMES:
        return {
            "allowed": False,
            "kind": "invented",
            "reason": "Setup files are not research files.",
            "path": path.as_posix(),
        }
    if refuse_internal_volume(raw_path) or refuse_internal_volume(path):
        return {
            "allowed": False,
            "kind": "roam",
            "reason": "Internal volumes are not research folders.",
            "path": path.as_posix(),
        }
    if is_roam_root(path):
        return {
            "allowed": False,
            "kind": "roam",
            "reason": "Do not search the home folder, whole Documents, or whole Volumes.",
            "path": path.as_posix(),
        }
    if save and _durable.repo_save_refused(path):
        return {
            "allowed": False,
            "kind": "repo-not-save",
            "reason": "The code checkout is not a student save.",
            "path": path.as_posix(),
        }
    kind = _product_kind(essay_id, path)
    if kind:
        return {"allowed": True, "kind": kind, "reason": "", "path": path.as_posix()}
    if not save and path in known_recorded_paths(essay_id):
        return {"allowed": True, "kind": "listed", "reason": "", "path": path.as_posix()}
    if _is_under(path, _durable.repo_root()):
        if save:
            return {
                "allowed": False,
                "kind": "repo-not-save",
                "reason": "The code checkout is not a student save.",
                "path": path.as_posix(),
            }
        try:
            repo_parts = path.resolve().relative_to(_durable.repo_root().resolve()).parts
        except (OSError, ValueError):
            repo_parts = ()
        ws = workspace_root()
        under_product_root = any(
            _is_under(path, ws / name) for name in ("Essay-writer", "uploads", "KB1", "loose")
        )
        if (
            _is_cross_essay_product_path(essay_id, path)
            or under_product_root
            or any(part.startswith(".") for part in repo_parts)
            or path.name.casefold() in _LOG_FILENAMES
        ):
            return {
                "allowed": False,
                "kind": "invented",
                "reason": "Do not invent a student folder path.",
                "path": path.as_posix(),
            }
        return {"allowed": True, "kind": "repo", "reason": "", "path": path.as_posix()}
    return {
        "allowed": False,
        "kind": "invented",
        "reason": "Do not invent a student folder path.",
        "path": path.as_posix(),
    }


def research_file(essay_id: str, raw: object, *, save: bool = False) -> Path | None:
    """Open or save one research path only when allow_research_path allows it."""
    decision = allow_research_path(essay_id, raw, save=save)
    if decision.get("allowed") is not True:
        return None
    text = decision.get("path")
    if not isinstance(text, str) or not text:
        return None
    return Path(text)
