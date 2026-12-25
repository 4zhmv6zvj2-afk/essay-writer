"""Pure Mac handoff: Documents/Essay Bot folder lookup and safe deliverable copies.

Zero imports from legacy 10-stage workflow or mid-office build-status modules.
Quarantine clearing on a copy is scoped to app-generated sequence deliverables.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from essay_writer.install import host_env
from essay_writer.install import quarantine as _quarantine
from essay_writer.install.host_env import internal_volume, under
from essay_writer.prompt_loader import text
from essay_writer.store.sequence_db import is_recorded_compiled_deliverable
from essay_writer.student_voice import say
from essay_writer.workspace import paths as essay_paths
from essay_writer.workspace import setup_store
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    is_allowed_os_link,
    is_link,
    refuse_repo_write,
    replace_bytes,
    replace_text,
    repo_save_refused,
)
from essay_writer.workspace.known_paths import is_roam_root
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    kb1_root,
    module_code,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES

MAC_HANDOFF_SECRET = "ESSAY_WRITER_MAC_DIR"
RECOMMENDED_MAC_HANDOFF_NAME = "Essay Bot"
MAC_FOUR_WAY_CARD = text("install/operator.md", "four_way_card")
MAC_FOUR_WAY_FRIEND_SPEECH = text("install/operator.md", "four_way_friend")
MAC_DELIVERABLES_NAME = "mac-deliverables.json"
STAGE_DELIVERABLES = (
    "annotation.docx",
    "download-list.docx",
    "papers.zip",
    "critical-reviews.zip",
)
KNOWN_MAC_DELIVERABLE_NAMES = (
    *STAGE_DELIVERABLES,
    "writing-sheet.docx",
)
DELIVERABLE_SUFFIXES = frozenset({".docx", ".zip"})
MAX_DELIVERABLE_BYTES = 200 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_SYSTEM_EXACT_ROOTS = (
    Path("/"),
    Path("/", "tmp"),
    Path("/", "var"),
    Path("/", "var", "tmp"),
    Path("/", "Applications"),
    Path("/", "Library"),
    Path("/", "opt"),
    Path("/", "root"),
    Path("/", "Users"),
    Path("/", "home"),
)
_SYSTEM_TREE_ROOTS = (
    Path("/", "etc"),
    Path("/", "private", "etc"),
    Path("/", "System"),
    Path("/", "usr"),
    Path("/", "bin"),
    Path("/", "sbin"),
    Path("/", "dev"),
    Path("/", "proc"),
    Path("/", "sys"),
    Path("/", "boot"),
)

MAC_RESIDUAL = (
    "No Mac folder is available. Set ESSAY_WRITER_MAC_DIR to a folder on the Mac. "
    "This helper only copies an existing .docx or .zip."
)
MAC_NOT_MOUNTED_CHAT = (
    "The Mac folder is not available now. "
    "The file stays in the chat and on this sequence. "
    "You can ask the person installing the tool to set up the Mac folder, or copy the file yourself."
)
UPGRADE_REREAD_SPEECH = text("install/operator.md", "upgrade_reread")
UPGRADE_REREAD_MARKER = ".essay-writer-upgrade-reread.json"


def _process_home() -> Path:
    """Home of this process. On Grok Bot that is the Linux computer, not the Mac."""
    return Path.home()


def _one_mounted_mac_home() -> Path | None:
    """One Mac home already visible on this computer. Never creates /Users."""
    if sys.platform == "win32":
        return None
    users = Path("/Users")
    if not users.is_dir():
        return None
    found: list[Path] = []
    try:
        children = list(users.iterdir())
    except OSError:
        return None
    for child in children:
        if not child.is_dir() or child.name.startswith(".") or child.name in {"Shared", "root"}:
            continue
        if (child / "Documents").is_dir() or (child / "Library").is_dir():
            found.append(child)
    if len(found) == 1:
        return found[0]
    return None


def friend_mac_home(
    *,
    discover_mounted: bool = True,
    process_home_fn: Callable[[], Path] | None = None,
    mounted_home_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Home folder on the friend's Mac when this computer can already see it."""
    if host_env.on_mac():
        home = (process_home_fn or _process_home)()
        return home if home.is_dir() else None
    override = os.environ.get("ESSAY_WRITER_MAC_HOME")
    if host_env.on_windows() and not essay_paths.has_cloud_workspace() and override is None:
        home = (process_home_fn or _process_home)()
        return home if home.is_dir() else None
    if override is not None:
        raw_text = override.strip()
        if not raw_text or raw_text.casefold() == "open":
            return None
        home = Path(raw_text).expanduser()
        return home if home.is_dir() else None
    if not discover_mounted:
        return None
    return (mounted_home_fn or _one_mounted_mac_home)()


def recommended_mac_handoff_dir(
    *,
    home_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Documents/Essay Bot on the friend's Mac or Windows PC. Not the Grok Bot Linux home."""
    if (
        home_fn is None
        and host_env.on_windows()
        and not essay_paths.has_cloud_workspace()
        and os.environ.get("ESSAY_WRITER_MAC_HOME") is None
    ):
        return essay_paths.user_documents_dir() / RECOMMENDED_MAC_HANDOFF_NAME
    home = (home_fn or friend_mac_home)()
    if home is None:
        return None
    return home / "Documents" / RECOMMENDED_MAC_HANDOFF_NAME


def visible_canonical_mac_handoff_dir(
    *,
    recommended_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Documents/Essay Bot when this computer already sees that folder on the Mac."""
    target = (recommended_fn or recommended_mac_handoff_dir)()
    if target is None or not target.is_dir():
        return None
    return target


def upgrade_reread_tip_sha() -> str:
    """Stable id for the one-shot upgrade FO card. PR bodies cite this."""
    return hashlib.sha256(UPGRADE_REREAD_SPEECH.encode("utf-8")).hexdigest()[:12]


def _upgrade_reread_marker_path(root: Path) -> Path:
    return Path(root) / UPGRADE_REREAD_MARKER


def _take_upgrade_reread_card(root: Path) -> str | None:
    path = _upgrade_reread_marker_path(root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict) and data.get("shown") is True:
            return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_text(
            path,
            json.dumps({"shown": True}, indent=2) + "\n",
            host_config=True,
        )
    except (OSError, RepoSaveRefused):
        return UPGRADE_REREAD_SPEECH
    return UPGRADE_REREAD_SPEECH


def attach_friend_upgrade_fo_card(result: dict[str, Any], *, root: Path) -> dict[str, Any]:
    """One-shot operator card after friend install or Custom MCP upgrade. Not student chat."""
    if not result.get("ok"):
        return result
    card = _take_upgrade_reread_card(root)
    if card:
        result["fo_card"] = card
        result["upgrade_reread_tip_sha"] = upgrade_reread_tip_sha()
    return result


def _folder_on_friend_mac(
    path: Path | str,
    *,
    home_fn: Callable[[], Path | None] | None = None,
    process_home_fn: Callable[[], Path] | None = None,
) -> tuple[Path | None, str | None]:
    """Where a handoff path is created. The second value blocks a Linux mkdir."""
    raw = str(path).strip()
    if raw.casefold() == "open":
        return Path(raw), None
    get_home = home_fn or friend_mac_home
    if host_env.on_mac():
        if raw.startswith("~") or Path(raw).is_absolute():
            return Path(raw).expanduser(), None
        home = get_home()
        if home is None:
            return None, "mac-not-mounted"
        return home / raw, None
    home = get_home()
    if raw.startswith("~"):
        if home is None:
            return None, "mac-not-mounted"
        rest = raw[1:].lstrip("/")
        return (home / rest) if rest else home, None
    folder = Path(raw).expanduser()
    if not folder.is_absolute():
        if home is None:
            return None, "mac-not-mounted"
        return home / folder, None
    process = (process_home_fn or _process_home)()
    cloud = essay_paths.CLOUD_WORKSPACE
    if under(folder, process):
        if home is None:
            return None, "mac-not-mounted"
        tail = folder.resolve().relative_to(process.resolve())
        return home / tail, None
    if essay_paths.has_cloud_workspace() and under(folder, cloud):
        return None, "mac-not-mounted"
    return folder, None


def read_mac_handoff_dir() -> Path | None:
    """Mac handoff folder from ESSAY_WRITER_MAC_DIR or setup.secrets.json."""
    override = os.environ.get(MAC_HANDOFF_SECRET)
    if override is not None:
        raw_text = override.strip()
        if not raw_text or raw_text.casefold() == "open":
            return None
        return Path(raw_text).expanduser()

    stored = setup_store.read_setup_secret(MAC_HANDOFF_SECRET)
    if stored:
        return Path(stored).expanduser()
    return None


_SKIP_HANDOFF = frozenset({"later", "skip", "decline"})
_OK_HANDOFF = frozenset({"ok", "okay", "confirm"})
_ANOTHER_HANDOFF = frozenset({"another", "another folder", "another path"})


def choose_mac_handoff(
    choice: str,
    *,
    folder: str | None = None,
    recommended_fn: Callable[[], Path | None] | None = None,
    remember_fn: Callable[[Path | str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Apply the four-way Mac card. OK and a named folder are created on the Mac."""
    raw_text = choice.strip()
    folded = raw_text.casefold()
    if folded in _SKIP_HANDOFF:
        return {
            "ok": True,
            "remembered": False,
            "created": False,
            "choice": "skip",
            "chat_only": True,
            "mac_folder_ready": False,
        }
    do_remember = remember_fn or remember_mac_handoff_dir
    if folded in _OK_HANDOFF or folded == f"documents/{RECOMMENDED_MAC_HANDOFF_NAME}".casefold():
        target = (recommended_fn or recommended_mac_handoff_dir)()
        if target is None:
            return {
                "ok": False,
                "remembered": False,
                "created": False,
                "choice": "ok",
                "reason": "mac-not-mounted",
                "chat_only": False,
                "mac_folder_ready": False,
            }
        result = do_remember(target)
        result["choice"] = "ok"
        result["remembered"] = bool(result.get("ok"))
        result["created"] = bool(result.get("ok"))
        result["chat_only"] = False
        result["mac_folder_ready"] = bool(result.get("ok"))
        return result
    if folded in _ANOTHER_HANDOFF and (not isinstance(folder, str) or not folder.strip()):
        return {
            "ok": False,
            "remembered": False,
            "created": False,
            "choice": "another",
            "reason": "Name the Mac folder.",
            "chat_only": False,
            "mac_folder_ready": False,
        }
    named = folder.strip() if folded in _ANOTHER_HANDOFF and isinstance(folder, str) else raw_text
    if not named:
        return {
            "ok": False,
            "remembered": False,
            "created": False,
            "reason": "Name the Mac folder.",
            "chat_only": False,
            "mac_folder_ready": False,
        }
    result = do_remember(named)
    result["choice"] = "another"
    result["remembered"] = bool(result.get("ok"))
    result["created"] = bool(result.get("ok"))
    result["chat_only"] = False
    result["mac_folder_ready"] = bool(result.get("ok"))
    return result


def _has_symlink_ancestor(path: Path) -> bool:
    """True if ``path`` or any ancestor (ignoring OS ancestor links) is a symlink or junction."""
    leaf = path
    cur = leaf
    while True:
        is_ancestor = cur != leaf
        try:
            if is_link(cur) and not (is_ancestor and is_allowed_os_link(cur)):
                return True
        except OSError:
            return True
        if cur.parent == cur:
            break
        cur = cur.parent
    return False


def _validate_mac_handoff_dir(
    folder: Path,
    *,
    raw: str | None = None,
    confine_to_handoff_root: bool = False,
) -> str | None:
    """Reject traversal, NUL, symlinks, dotfiles, repo, roam roots, internal volumes, and unsafe targets."""
    if (raw is not None and ("\x00" in raw or "\n" in raw or "\r" in raw)) or any(
        ch in str(folder) for ch in ("\x00", "\n", "\r")
    ):
        return "That Mac handoff folder path is not valid."
    if (raw is not None and ".." in Path(raw.replace("\\", "/")).parts) or ".." in folder.parts:
        return "That Mac handoff folder path is not valid."
    expanded = folder.expanduser()
    anchored = expanded if expanded.is_absolute() else (Path.cwd() / expanded)
    if _has_symlink_ancestor(anchored):
        return "The Mac handoff folder cannot be or sit inside a symbolic link."
    if internal_volume(anchored):
        return "That folder is not a copy path on this computer."
    if repo_save_refused(anchored):
        return "The code checkout is not a Mac handoff folder."
    if is_roam_root(anchored):
        return "Name a dedicated Mac handoff folder, not home, whole Documents, or whole Volumes."
    try:
        resolved = anchored.resolve()
    except (OSError, ValueError):
        return "That Mac handoff folder path is not valid."
    if any(part.startswith(".") for part in resolved.parts if part not in {"", "."}):
        return "Choose a dedicated Mac handoff folder, not a hidden or dot-directory."
    posix_raw = (raw if raw is not None else str(folder)).replace("\\", "/")
    if posix_raw.startswith("/") and not posix_raw.startswith("//"):
        posix_folded = tuple(part.casefold() for part in PurePosixPath(posix_raw).parts)
        for exact in _SYSTEM_EXACT_ROOTS:
            if posix_folded == tuple(
                part.casefold() for part in PurePosixPath(exact.as_posix()).parts
            ):
                return "Choose a dedicated Mac handoff folder, not a system directory."
        for tree in _SYSTEM_TREE_ROOTS:
            tree_parts = tuple(part.casefold() for part in PurePosixPath(tree.as_posix()).parts)
            if posix_folded[: len(tree_parts)] == tree_parts:
                return "Choose a dedicated Mac handoff folder, not a system directory."
    system_exact: set[Path] = set()
    for candidate in (*_SYSTEM_EXACT_ROOTS, Path(tempfile.gettempdir())):
        try:
            system_exact.add(candidate.resolve())
        except OSError:
            system_exact.add(candidate)
    if resolved in system_exact:
        return "Choose a dedicated Mac handoff folder, not a system directory."
    win_trees: list[Path] = []
    if sys.platform == "win32":
        sys_root = Path(os.environ.get("SystemRoot", "C:\\Windows"))
        win_trees.append(sys_root)
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            raw_env = os.environ.get(env_key, "").strip()
            if raw_env:
                win_trees.append(Path(raw_env))
        win_trees.extend(essay_paths.onedrive_roots())
    for tree in (*_SYSTEM_TREE_ROOTS, *win_trees):
        try:
            tree_resolved = tree.resolve()
        except OSError:
            tree_resolved = tree
        if resolved == tree_resolved or resolved.is_relative_to(tree_resolved):
            return "Choose a dedicated Mac handoff folder, not a system directory."
    try:
        kb_resolved = kb1_root().resolve()
    except OSError:
        kb_resolved = None
    if kb_resolved is not None and (
        resolved == kb_resolved or resolved.is_relative_to(kb_resolved)
    ):
        return "Choose a Mac handoff folder outside the KB1 folder."
    workspace_roots = [workspace_root()]
    if essay_paths.has_cloud_workspace():
        workspace_roots.append(essay_paths.CLOUD_WORKSPACE)
    for root in workspace_roots:
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        if resolved == root_resolved:
            return "Choose a Mac handoff folder outside the essay workspace root."
    try:
        ws_resolved = workspace_root().resolve()
    except OSError:
        ws_resolved = None
    if ws_resolved is not None:
        if confine_to_handoff_root and resolved.is_relative_to(ws_resolved):
            return "Choose a Mac handoff folder outside the essay workspace."
        for sub in (SETUP_DIRNAME, "uploads", "loose", "KB1"):
            sub_resolved = (ws_resolved / sub).resolve()
            if resolved == sub_resolved or resolved.is_relative_to(sub_resolved):
                return "Choose a Mac handoff folder outside the essay workspace."
    if confine_to_handoff_root:
        allowed_roots = _allowed_mac_handoff_roots()
        if not allowed_roots or not any(
            resolved == root or resolved.is_relative_to(root) for root in allowed_roots
        ):
            return (
                "Deliverables can only be copied into your configured Documents/Essay Bot "
                "handoff folder."
            )
    return None


def _read_deliverable_bytes(
    path: Path,
    *,
    max_bytes: int | None = None,
    open_fn: Callable[..., int] | None = None,
) -> bytes:
    """Read a regular deliverable file with O_NOFOLLOW and a hard byte cap."""
    cap = MAX_DELIVERABLE_BYTES if max_bytes is None else max_bytes
    opener = open_fn or os.open
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = opener(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("deliverable is not a regular file")
        if st.st_size > cap:
            raise OSError("deliverable exceeds size cap")
        handle = os.fdopen(fd, "rb")
        fd = -1
        with handle:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = handle.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    raise OSError("deliverable exceeds size cap")
                chunks.append(chunk)
            return b"".join(chunks)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def remember_mac_handoff_dir(
    path: Path | str,
    *,
    home_fn: Callable[[], Path | None] | None = None,
    process_home_fn: Callable[[], Path] | None = None,
) -> dict[str, Any]:
    """Remember the Mac handoff folder for copy_to_mac and mac_deliverables_dir."""
    raw = str(path)
    if "\x00" in raw or ".." in Path(raw.replace("\\", "/")).parts:
        return {"ok": False, "reason": "That Mac handoff folder path is not valid."}
    located, blocked = _folder_on_friend_mac(
        path,
        home_fn=home_fn,
        process_home_fn=process_home_fn,
    )
    if blocked:
        return {"ok": False, "reason": blocked, "remembered": False, "created": False}
    folder = located if located is not None else Path(path).expanduser()
    if folder.name.casefold() == "open":
        return {
            "ok": False,
            "reason": "Name the Mac handoff folder. The word open is not a folder.",
        }
    unsafe = _validate_mac_handoff_dir(folder, raw=raw)
    if unsafe is not None:
        return {"ok": False, "reason": unsafe}
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "reason": str(exc)}
    if not folder.is_dir():
        return {"ok": False, "reason": "The Mac handoff path is not a folder."}
    resolved = str(folder.resolve())
    record_path = setup_store.canonical_record_path()

    try:
        setup_store.update_setup_secrets(
            lambda current: {**current, MAC_HANDOFF_SECRET: resolved},
            record_path=record_path,
            sync_record_booleans=False,
            mirror_beside=True,
        )
    except (OSError, RepoSaveRefused) as exc:
        return {"ok": False, "reason": str(exc), "path": resolved}
    return {"ok": True, "path": resolved}


def mac_deliverables_dir(
    *,
    read_remembered: bool | None = None,
    read_fn: Callable[[], Path | None] | None = None,
    visible_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Mac handoff root: ESSAY_WRITER_MAC_DIR, else visible Documents/Essay Bot on the Mac."""
    override = os.environ.get(MAC_HANDOFF_SECRET)
    if override is not None:
        raw_text = override.strip()
        if not raw_text or raw_text.casefold() == "open":
            return None
        return Path(raw_text).expanduser()
    if read_remembered is None:
        read_remembered = not os.environ.get("ESSAY_WRITER_ROOT")
    remembered = (read_fn or read_mac_handoff_dir)() if read_remembered else None
    if remembered is not None:
        return remembered
    return (visible_fn or visible_canonical_mac_handoff_dir)()


def module_mac_deliverables_dir(
    module: str,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Documents/Essay Bot/<module> when the Mac handoff root is remembered."""
    if not isinstance(module, str) or not module.strip():
        return None
    base = (mac_dir_fn or mac_deliverables_dir)()
    return base / module.strip() if base is not None else None


def module_shared_mac_deliverables_dir(
    essay_id: str,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Documents/Essay Bot/<module>/shared for module-common Mac copies."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    module = essay_paths.module_code(essay_id.strip())
    parent = module_mac_deliverables_dir(module, mac_dir_fn=mac_dir_fn)
    return parent / "shared" if parent is not None else None


def sequence_mac_deliverables_dir(
    essay_id: str,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
) -> Path | None:
    """Documents/Essay Bot/<module>/<essay_id> when the Mac handoff root is remembered."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    module = essay_paths.module_code(essay_id.strip())
    parent = module_mac_deliverables_dir(module, mac_dir_fn=mac_dir_fn)
    return parent / essay_id.strip() if parent is not None else None


def sequence_mac_handoff_place(essay_id: str, leaf: str) -> str:
    """Chat display path under Documents/Essay Bot/<module>/<essay_id>/."""
    raw_text = essay_id.strip()
    module = essay_paths.module_code(raw_text)
    return f"Documents/Essay Bot/{module}/{raw_text}/{leaf}"


def ensure_sequence_mac_folder(
    essay_id: str,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
    shared_dir_fn: Callable[[str], Path | None] | None = None,
) -> dict[str, Any]:
    """Create module, shared, and per-sequence Mac folders."""
    module_dir = module_mac_deliverables_dir(
        essay_paths.module_code(essay_id), mac_dir_fn=mac_dir_fn
    )
    shared_dir = (
        shared_dir_fn(essay_id)
        if shared_dir_fn is not None
        else module_shared_mac_deliverables_dir(essay_id, mac_dir_fn=mac_dir_fn)
    )
    folder = sequence_mac_deliverables_dir(essay_id, mac_dir_fn=mac_dir_fn)
    if folder is None or module_dir is None or shared_dir is None:
        return {
            "ok": True,
            "created": False,
            "remembered": False,
            "reason": "mac-not-mounted",
        }
    for target in (module_dir, shared_dir, folder):
        if internal_volume(target):
            return {
                "ok": False,
                "created": False,
                "remembered": True,
                "reason": "That folder is not a copy path on this computer.",
            }
    existed = folder.is_dir()
    try:
        module_dir.mkdir(parents=True, exist_ok=True)
        shared_dir.mkdir(parents=True, exist_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return {
            "ok": False,
            "created": False,
            "remembered": True,
            "reason": "Could not create the Mac copy folder.",
        }
    if not folder.is_dir():
        return {
            "ok": False,
            "created": False,
            "remembered": True,
            "reason": "The Mac copy path is not a folder.",
        }
    return {
        "ok": True,
        "created": not existed,
        "remembered": True,
        "path": str(folder.resolve()),
        "module_path": str(module_dir.resolve()),
        "shared_path": str(shared_dir.resolve()),
    }


def essay_id_from_deliverable_path(source: Path) -> str | None:
    """Sequence id when source sits under Essay-writer/<module>/versions/<n>."""
    if is_link(source):
        return None
    try:
        root = (workspace_root() / essay_paths.SETUP_DIRNAME).resolve()
        rel = source.expanduser().resolve().relative_to(root).parts
    except (OSError, ValueError):
        return None
    if len(rel) >= 3 and essay_paths.ESSAY_ID.fullmatch(rel[0]) and rel[1] == "versions":
        if rel[2].isdigit() and int(rel[2]) >= 1:
            return f"{rel[0]}-{int(rel[2])}"
    return None


def mac_deliverables_record(essay_id: str) -> Path:
    """Where this sequence remembers Mac copies. One file. No folder listing."""
    return work_dir(essay_id) / MAC_DELIVERABLES_NAME


def _under_ws_or_kb1(resolved: Path) -> bool:
    for root in (workspace_root(), kb1_root()):
        try:
            base = root.resolve()
        except OSError:
            base = root
        if resolved == base or resolved.is_relative_to(base):
            return True
    return False


def remember_mac_deliverable(source: Path, target: Path) -> None:
    """Store one copied Word or zip path on the sequence it came from."""
    essay_id = essay_id_from_deliverable_path(source)
    if not essay_id or target.suffix.lower() not in DELIVERABLE_SUFFIXES:
        return
    try:
        expanded = target.expanduser()
        if is_link(expanded) or not expanded.is_file():
            return
        resolved = expanded.resolve()
    except OSError:
        return
    if internal_volume(resolved) or _under_ws_or_kb1(resolved):
        return
    path = mac_deliverables_record(essay_id)
    try:
        refuse_repo_write(path)
    except RepoSaveRefused:
        return
    existing: list[str] = []
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        raw = data.get("paths") if isinstance(data, dict) else None
        if isinstance(raw, list):
            existing = [item for item in raw if isinstance(item, str) and item.strip()]
    if (stored := str(resolved)) not in existing:
        existing.append(stored)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_text(path, json.dumps({"paths": existing}, indent=2) + "\n")
    except OSError:
        return


def _allowed_mac_handoff_roots(
    *, mac_dir_fn: Callable[[], Path | None] | None = None
) -> list[Path]:
    roots: list[Path] = []
    for cand in ((mac_dir_fn or mac_deliverables_dir)(), recommended_mac_handoff_dir()):
        if cand is not None:
            with contextlib.suppress(OSError):
                roots.append(cand.expanduser().resolve())
    return roots


def _safe_mac_candidate(
    raw: str, *, mac_dir_fn: Callable[[], Path | None] | None = None
) -> str | None:
    raw_text = raw.strip()
    if not raw_text or "\x00" in raw_text:
        return None
    expanded = Path(raw_text).expanduser()
    if (
        ".." in expanded.parts
        or not expanded.is_absolute()
        or expanded.suffix.lower() not in DELIVERABLE_SUFFIXES
        or internal_volume(expanded)
        or repo_save_refused(expanded)
        or _has_symlink_ancestor(expanded)
    ):
        return None
    try:
        resolved = expanded.resolve()
    except OSError:
        return None
    if _under_ws_or_kb1(resolved):
        return None
    allowed = _allowed_mac_handoff_roots(mac_dir_fn=mac_dir_fn)
    return raw_text if any(resolved != r and resolved.is_relative_to(r) for r in allowed) else None


def sequence_mac_candidates(
    essay_id: str,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
) -> list[str]:
    """Saved copy_to_mac paths, then exact default names in the Mac handoff folder."""
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        raw_text = raw.strip()
        if not raw_text or raw_text in seen:
            return
        seen.add(raw_text)
        found.append(raw_text)

    record = mac_deliverables_record(essay_id)
    if record.is_file():
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        paths = data.get("paths") if isinstance(data, dict) else None
        if isinstance(paths, list):
            for item in paths:
                if isinstance(item, str):
                    safe = _safe_mac_candidate(item, mac_dir_fn=mac_dir_fn)
                    if safe is not None:
                        add(safe)
    folder = sequence_mac_deliverables_dir(essay_id, mac_dir_fn=mac_dir_fn)
    if folder is not None:
        try:
            exp = folder.expanduser()
            base = exp.resolve() if not exp.is_absolute() else exp
        except OSError:
            base = folder
        for name in (f"{essay_id}.docx", *KNOWN_MAC_DELIVERABLE_NAMES):
            add(str(base / name))
    return found


def _app_generated_deliverable(path: Path) -> bool:
    """True ONLY when ``sequence.db`` cryptographically verifies this compiled deliverable (never uploaded/imported files)."""
    try:
        essay_id = essay_id_from_deliverable_path(path)
        if essay_id is None:
            return False
        seq_folder = work_dir(essay_id).resolve()
        resolved = path.expanduser().resolve()
        rel = resolved.relative_to(seq_folder).parts
        mod = module_code(essay_id)
        if len(rel) == 1:
            compiled_names = {
                f"{mod}-final.docx",
                f"{mod}-findings.docx",
                f"{mod}-comments.docx",
            }
            if rel[0] in compiled_names:
                return is_recorded_compiled_deliverable(seq_folder, rel[0], resolved)
        return False
    except (OSError, ValueError):
        return False


def _clear_delivered(path: Path, *, generated: bool) -> dict[str, Any]:
    """Clear quarantine and provenance on an app-generated Documents copy."""
    if Path(path).suffix.lower() == ".zip":
        return {
            "ok": True,
            "cleared": [],
            "absent": [],
            "noop": True,
            "skipped": True,
            "reason": "archive-keeps-quarantine",
        }
    if not generated:
        return {
            "ok": True,
            "cleared": [],
            "absent": [],
            "noop": True,
            "skipped": True,
            "reason": "not-an-app-deliverable",
        }
    result = dict(_quarantine.clear_mac_quarantine(path))
    result["skipped"] = False
    return result


def _mac_copy_folder(
    source: Path,
    mac_dir: Path | None,
    *,
    mac_dir_fn: Callable[[], Path | None] | None = None,
    seq_dir_fn: Callable[[str], Path | None] | None = None,
) -> Path | None:
    if mac_dir is not None:
        return Path(mac_dir).expanduser()
    essay_id = essay_id_from_deliverable_path(source)
    if essay_id:
        seq_folder = (
            seq_dir_fn(essay_id)
            if seq_dir_fn is not None
            else sequence_mac_deliverables_dir(essay_id, mac_dir_fn=mac_dir_fn)
        )
        if seq_folder is not None:
            return seq_folder
    return (mac_dir_fn or mac_deliverables_dir)()


def copy_deliverable_to_mac(
    source: Path,
    *,
    mac_dir: Path | None = None,
    mac_dir_fn: Callable[[], Path | None] | None = None,
    seq_dir_fn: Callable[[str], Path | None] | None = None,
    remember_fn: Callable[[Path, Path], None] | None = None,
    max_bytes: int | None = None,
    open_fn: Callable[..., int] | None = None,
    confine_to_handoff_root: bool = False,
    confine_source_to_workspace: bool = False,
    trusted_generated: bool = False,
) -> dict[str, Any]:
    """Copy an existing .docx or .zip onto the Mac. Other files stay where they are."""
    raw_source = str(source)
    if "\x00" in raw_source or "\n" in raw_source or "\r" in raw_source:
        return {
            "ok": False,
            "copied": False,
            "source": raw_source,
            "reason": "That deliverable path is not valid.",
        }
    if any(part == ".." for part in raw_source.replace("\\", "/").split("/")):
        return {
            "ok": False,
            "copied": False,
            "source": raw_source,
            "reason": "Deliverable paths cannot contain parent-directory traversal.",
        }
    path = Path(source).expanduser()
    anchored_source = path if path.is_absolute() else (Path.cwd() / path)
    if _has_symlink_ancestor(anchored_source):
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Symbolic links are not copied.",
        }
    if internal_volume(anchored_source):
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Files on protected volumes are not copied.",
        }
    if path.name.startswith(".") or path.name.casefold() in {
        *SETUP_SENSITIVE_FILES,
        "incident.jsonl",
    }:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Internal or hidden files are not copied.",
        }
    if path.is_dir():
        if confine_source_to_workspace:
            return {
                "ok": False,
                "copied": False,
                "source": str(path),
                "reason": "Provide a single compiled deliverable file rather than a folder.",
            }
        files = [
            child
            for child in sorted(path.iterdir())
            if not is_link(child)
            and child.is_file()
            and child.suffix.lower() in DELIVERABLE_SUFFIXES
        ]
        copies = [
            copy_deliverable_to_mac(
                child,
                mac_dir=mac_dir,
                mac_dir_fn=mac_dir_fn,
                seq_dir_fn=seq_dir_fn,
                remember_fn=remember_fn,
                max_bytes=max_bytes,
                open_fn=open_fn,
                confine_to_handoff_root=confine_to_handoff_root,
                confine_source_to_workspace=confine_source_to_workspace,
                trusted_generated=trusted_generated,
            )
            for child in files
        ]
        return {
            "ok": all(item.get("ok", False) for item in copies) if copies else True,
            "copied": any(item.get("copied") for item in copies),
            "source": str(path),
            "files": copies,
        }
    if path.suffix.lower() not in DELIVERABLE_SUFFIXES:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Only a Word .docx or a .zip is copied.",
        }
    if not path.is_file():
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "That deliverable is not a file.",
        }
    if confine_source_to_workspace:
        try:
            essays_root = (workspace_root() / SETUP_DIRNAME).resolve()
            if not anchored_source.resolve().is_relative_to(essays_root):
                return {
                    "ok": False,
                    "copied": False,
                    "source": str(path),
                    "reason": "Only deliverables inside the essay workspace can be copied.",
                }
        except OSError:
            return {
                "ok": False,
                "copied": False,
                "source": str(path),
                "reason": "That deliverable path is not valid.",
            }
    generated = bool(trusted_generated) or _app_generated_deliverable(path)
    folder = _mac_copy_folder(path, mac_dir, mac_dir_fn=mac_dir_fn, seq_dir_fn=seq_dir_fn)
    if folder is None:
        return {
            "ok": True,
            "copied": False,
            "source": str(path),
            "reason": "mac-not-mounted",
            "residual": MAC_RESIDUAL,
            "next": say(MAC_NOT_MOUNTED_CHAT),
        }
    raw_mac = str(mac_dir) if mac_dir is not None else None
    unsafe = _validate_mac_handoff_dir(
        folder,
        raw=raw_mac,
        confine_to_handoff_root=confine_to_handoff_root,
    )
    if unsafe is not None:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": unsafe,
        }
    do_remember = remember_fn or remember_mac_deliverable
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / path.name
        if is_link(target):
            return {
                "ok": False,
                "copied": False,
                "source": str(path),
                "reason": "The Mac copy path is a symbolic link.",
            }
        if target.exists() and not target.is_file():
            return {
                "ok": False,
                "copied": False,
                "source": str(path),
                "reason": "The Mac copy path is a folder.",
            }
        if path.resolve() == target.resolve():
            cleared = _clear_delivered(target, generated=generated)
            do_remember(path, target)
            return {
                "ok": True,
                "copied": True,
                "source": str(path),
                "path": str(target),
                "already": True,
                "quarantine": cleared,
            }
        replaced = target.is_file()
        replace_bytes(
            target,
            _read_deliverable_bytes(path, max_bytes=max_bytes, open_fn=open_fn),
        )
        if not generated or path.suffix.lower() == ".zip":
            _quarantine.copy_mac_quarantine(path, target)
        cleared = _clear_delivered(target, generated=generated)
    except OSError:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Could not copy the deliverable to the Mac folder.",
        }
    do_remember(path, target)
    return {
        "ok": True,
        "copied": True,
        "source": str(path),
        "path": str(target),
        "replaced": replaced,
        "quarantine": cleared,
    }
