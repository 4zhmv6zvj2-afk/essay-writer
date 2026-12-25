"""Known paths for the research stages.

Mid-office Grok Build opens a research file only when that path is already
allowed. The repo checkout is code. It is not a student save. Research
does not search home, whole Documents, or whole Volumes, and it does not
invent a student folder.
"""

from __future__ import annotations

from pathlib import Path

from essay_writer.research.download_state import load_download_state
from essay_writer.workspace import durable as _durable
from essay_writer.workspace.path_case import (
    is_relative_to_folded,
    relative_parts_folded,
)
from essay_writer.workspace.paths import (
    is_allowed_os_link,
    is_link,
    is_roam_root,
    kb1_root,
    module_code,
    refuse_internal_volume,
    sequence_number,
    validate_windows_safe_segment,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _SENSITIVE_NAMES
from essay_writer.workspace.state import read_folder_state
from essay_writer.workspace.system_paths import (
    is_windows_drive_prefix,
    refuse_system_source_path,
)

__all__ = [
    "KNOWN_PATHS_LINE",
    "allow_research_path",
    "is_roam_root",
    "known_recorded_paths",
    "research_file",
]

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
        if is_link(path):
            return True
    except OSError:
        return True
    return False


def _resolve_safe(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _is_under_resolved(resolved_path: Path, resolved_root: Path) -> bool:
    return is_relative_to_folded(resolved_path, resolved_root)


class _EssayRoots:
    """Per-call workspace, KB1, and module context (zero cross-call caching)."""

    __slots__ = ("ws", "kb1", "module", "module_fold", "seq_num", "_resolved")

    def __init__(self, essay_id: str, *, ws: Path | None = None, kb1: Path | None = None) -> None:
        self.ws = ws if ws is not None else workspace_root()
        self.kb1 = kb1 if kb1 is not None else kb1_root()
        self.module = module_code(essay_id)
        self.module_fold = self.module.casefold()
        self.seq_num = sequence_number(essay_id)
        self._resolved: dict[Path, Path] = {}

    def resolve(self, path: Path) -> Path:
        cached = self._resolved.get(path)
        if cached is None:
            cached = _resolve_safe(path)
            self._resolved[path] = cached
        return cached

    def seq_or_mod(self, base: Path) -> Path:
        target = base / self.module
        return target / "versions" / str(self.seq_num) if self.seq_num is not None else target


def _is_cross_essay_product_path(
    essay_id: str,
    path: Path,
    *,
    _resolved_path: Path | None = None,
    _roots: _EssayRoots | None = None,
) -> bool:
    """True when path sits under another essay's product folder."""
    roots = _roots if _roots is not None else _EssayRoots(essay_id)
    resolved_path = _resolved_path if _resolved_path is not None else _resolve_safe(path)
    ew_raw = roots.ws / "Essay-writer"
    kb1_ew_raw = roots.kb1 / "Essay-writer"
    checks = (
        (ew_raw, True),
        (roots.ws / "uploads", False),
        (roots.kb1, True),
        (kb1_ew_raw, True),
    )
    for raw_root, check_versions in checks:
        rel = relative_parts_folded(resolved_path, roots.resolve(raw_root))
        if rel is None:
            continue
        if rel and rel[0] != roots.module_fold and rel[0] != "essay-writer":
            return True
        if (
            check_versions
            and len(rel) >= 3
            and rel[0] == roots.module_fold
            and rel[1] == "versions"
            and not _is_under_resolved(resolved_path, roots.resolve(roots.seq_or_mod(raw_root)))
        ):
            return True
    return False


def _normalize_and_validate_raw(raw_text: str) -> tuple[str, Path] | None:
    """Normalize separators once and reject backslash-rooted, drive-relative, ADS, and DOS-device inputs."""
    if not raw_text or "\x00" in raw_text or raw_text.startswith("\\"):
        return None
    norm = raw_text.replace("\\", "/")
    if norm.startswith("//"):
        return None
    if is_windows_drive_prefix(norm):
        if len(norm) < 3 or norm[2] != "/":
            return None
        tail = norm[3:]
    else:
        tail = norm[1:] if norm.startswith("/") else norm
    for seg in tail.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            return None
        try:
            validate_windows_safe_segment(seg)
        except ValueError:
            return None
    try:
        expanded = Path(norm).expanduser()
    except (OSError, RuntimeError, ValueError):
        return None
    return norm, expanded


_MAC_ROOT_SYMLINKS = frozenset({Path("/", "var"), Path("/", "tmp"), Path("/", "etc")})


def _has_symlink_component(raw_path: Path, *, relative_root: Path | None = None) -> bool:
    """True when ``raw_path`` or any intermediate component below its root is a symlink/junction."""
    if is_link(raw_path):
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
                if is_link(cur):
                    return True
            return False
    cur = Path(raw_path.anchor) if raw_path.anchor else Path(".")
    parts = raw_path.parts[1:] if raw_path.anchor else raw_path.parts
    for idx, part in enumerate(parts):
        cur = cur / part
        is_ancestor = idx < len(parts) - 1
        if is_ancestor and (cur in _MAC_ROOT_SYMLINKS or is_allowed_os_link(cur)):
            continue
        if is_link(cur):
            return True
    return False


def _collect_paths(value: object, found: set[Path], essay_id: str, roots: _EssayRoots) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _PATH_KEYS and isinstance(item, str):
                raw_text = item.strip()
                parsed = _normalize_and_validate_raw(raw_text)
                if parsed is None:
                    continue
                norm_text, raw_path = parsed
                rel_root: Path | None = None
                if not raw_path.is_absolute() and not is_windows_drive_prefix(norm_text):
                    rel_root = roots.ws
                    raw_path = rel_root / norm_text
                try:
                    refuse_system_source_path(raw_path)
                except ValueError:
                    continue
                if _has_symlink_component(raw_path, relative_root=rel_root):
                    continue
                resolved = _resolve_safe(raw_path)
                if _is_sensitive_or_hidden(resolved, norm_text):
                    continue
                try:
                    refuse_system_source_path(resolved)
                except ValueError:
                    continue
                if refuse_internal_volume(raw_path) or refuse_internal_volume(resolved):
                    continue
                if any(part.startswith(".") for part in raw_path.parts):
                    continue
                if _is_cross_essay_product_path(
                    essay_id, resolved, _resolved_path=resolved, _roots=roots
                ):
                    continue
                if (
                    _product_kind(
                        essay_id,
                        resolved,
                        _resolved_path=resolved,
                        _roots=roots,
                        _cross_essay=False,
                    )
                    is None
                ):
                    continue
                if _durable.repo_save_refused(resolved):
                    continue
                found.add(resolved)
            elif isinstance(item, (dict, list)):
                _collect_paths(item, found, essay_id, roots)
    elif isinstance(value, list):
        for item in value:
            _collect_paths(item, found, essay_id, roots)


def known_recorded_paths(essay_id: str, *, _roots: _EssayRoots | None = None) -> set[Path]:
    """Paths already stored for this sequence. Does not search the disk."""
    roots = _roots if _roots is not None else _EssayRoots(essay_id)
    found: set[Path] = set()
    folder = roots.seq_or_mod(roots.ws / "Essay-writer")
    dl_state = load_download_state(essay_id)
    for section in ("papers", "failures"):
        _collect_paths(dl_state.get(section), found, essay_id, roots)
    state = read_folder_state(folder) or {}
    research = state.get("research")
    if isinstance(research, dict):
        for depth in ("summary", "full"):
            rec = research.get(depth)
            if isinstance(rec, dict) and "sources" in rec:
                _collect_paths(rec.get("sources"), found, essay_id, roots)
    output = folder / "output"
    for name in ("annotation.docx", "download-list.docx", "papers.zip", "critical-reviews.zip"):
        found.add(_resolve_safe(output / name))
    return found


def _product_kind(
    essay_id: str,
    path: Path,
    *,
    _resolved_path: Path | None = None,
    _roots: _EssayRoots | None = None,
    _cross_essay: bool | None = None,
) -> str | None:
    roots = _roots if _roots is not None else _EssayRoots(essay_id)
    resolved_path = _resolved_path if _resolved_path is not None else _resolve_safe(path)
    is_cross = (
        _cross_essay
        if _cross_essay is not None
        else _is_cross_essay_product_path(
            essay_id, resolved_path, _resolved_path=resolved_path, _roots=roots
        )
    )
    if is_cross:
        return None
    ew_mod = roots.ws / "Essay-writer" / roots.module
    checks = (
        (roots.kb1 / roots.module, "kb1"),
        (roots.kb1 / "Essay-writer" / roots.module, "kb1"),
        (ew_mod / "kb1", "kb1"),
        (roots.ws / "uploads" / roots.module, "uploads"),
        (ew_mod, "workflow"),
    )
    for raw_root, kind in checks:
        rel_parts = relative_parts_folded(resolved_path, roots.resolve(raw_root))
        if rel_parts is None:
            continue
        if any(part.startswith(".") for part in rel_parts):
            return None
        return kind
    return None


def allow_research_path(essay_id: str, raw: object, *, save: bool = False) -> dict[str, object]:
    """Decide one research path. This does not look for other files."""
    if not isinstance(raw, str) or not raw.strip():
        return {"allowed": False, "kind": "missing", "reason": "No path was named.", "path": ""}
    raw_text = raw.strip()
    parsed = _normalize_and_validate_raw(raw_text)
    if parsed is None:
        return {"allowed": False, "kind": "invented", "reason": "Invalid path.", "path": ""}
    norm_text, raw_path = parsed
    ws: Path | None = None
    rel_root: Path | None = None
    if not raw_path.is_absolute() and not is_windows_drive_prefix(norm_text):
        ws = workspace_root()
        rel_root = ws
        raw_path = rel_root / norm_text
    try:
        refuse_system_source_path(raw_path)
    except ValueError as exc:
        return {
            "allowed": False,
            "kind": "invented",
            "reason": str(exc) or "System paths are not research files.",
            "path": norm_text,
        }
    if _has_symlink_component(raw_path, relative_root=rel_root):
        return {
            "allowed": False,
            "kind": "invented",
            "reason": "Symbolic links are not allowed.",
            "path": norm_text,
        }
    path = _resolve_safe(raw_path)
    try:
        refuse_system_source_path(path)
    except ValueError as exc:
        return {
            "allowed": False,
            "kind": "invented",
            "reason": str(exc) or "System paths are not research files.",
            "path": path.as_posix(),
        }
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
    if is_roam_root(Path(norm_text)) or is_roam_root(path):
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
    roots = _EssayRoots(essay_id, ws=ws)
    cross_essay = _is_cross_essay_product_path(essay_id, path, _resolved_path=path, _roots=roots)
    kind = _product_kind(
        essay_id, path, _resolved_path=path, _roots=roots, _cross_essay=cross_essay
    )
    if kind:
        return {"allowed": True, "kind": kind, "reason": "", "path": path.as_posix()}
    repo_resolved = roots.resolve(_durable.repo_root())
    if _is_under_resolved(path, repo_resolved):
        if save:
            return {
                "allowed": False,
                "kind": "repo-not-save",
                "reason": "The code checkout is not a student save.",
                "path": path.as_posix(),
            }
        repo_parts = relative_parts_folded(path, repo_resolved) or ()
        under_product_root = any(
            _is_under_resolved(path, roots.resolve(roots.ws / name))
            for name in ("Essay-writer", "uploads", "KB1", "loose")
        )
        if (
            cross_essay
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
