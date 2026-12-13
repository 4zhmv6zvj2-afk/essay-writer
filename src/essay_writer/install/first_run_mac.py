"""Mac handoff: the friend's Documents/Essay Bot folder and copies to it.

Everything here answers one question: where does a delivered Word or zip file
land on the friend's Mac, and how is that place remembered? The quarantine
clearing on a copy is scoped to paths the product generated.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from essay_writer.install import host_env
from essay_writer.install.host_env import RESIDUALS, internal_volume, under
from essay_writer.prompt_loader import text
from essay_writer.student_voice import say
from essay_writer.workspace import paths as essay_paths
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    refuse_repo_write,
    replace_bytes,
    replace_text,
    repo_save_refused,
)
from essay_writer.workspace.known_paths import is_roam_root
from essay_writer.workspace.paths import SETUP_DIRNAME, kb1_root, work_dir, workspace_root

MAC_DIRNAME = "Essay-writer-deliverables"
MAC_HANDOFF_SECRET = "ESSAY_WRITER_MAC_DIR"
RECOMMENDED_MAC_HANDOFF_NAME = "Essay Bot"
MAC_FOUR_WAY_CARD = text("install/operator.md", "four_way_card")
MAC_FOUR_WAY_FRIEND_SPEECH = text("install/operator.md", "four_way_friend")
MAC_DELIVERABLES_NAME = "mac-deliverables.json"
# Four research stage deliverables written into output/ for a sequence.
_STAGE_DELIVERABLES = (
    "annotation.docx",
    "download-list.docx",
    "papers.zip",
    "critical-reviews.zip",
)
# Names copy_to_mac writes for a sequence. Not a directory listing.
KNOWN_MAC_DELIVERABLE_NAMES = (
    *_STAGE_DELIVERABLES,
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


def friend_mac_home(*, discover_mounted: bool = True) -> Path | None:
    """Home folder on the friend's Mac when this computer can already see it.

    Darwin uses this process home. Grok Bot Linux does not: that home is the
    bot computer. A mounted Mac home is ESSAY_WRITER_MAC_HOME when that
    directory already exists, or the one /Users home this computer can see.
    This function does not create the home. Tests that must assert an unmounted
    Mac pass ``discover_mounted=False`` or replace ``_one_mounted_mac_home``.
    """
    if host_env.on_mac():
        home = _process_home()
        return home if home.is_dir() else None
    override = os.environ.get("ESSAY_WRITER_MAC_HOME")
    if override is not None:
        text = override.strip()
        if not text or text.casefold() == "open":
            return None
        home = Path(text).expanduser()
        return home if home.is_dir() else None
    if not discover_mounted:
        return None
    return _one_mounted_mac_home()


def recommended_mac_handoff_dir() -> Path | None:
    """Documents/Essay Bot on the friend's Mac. Not the Grok Bot Linux home."""
    home = friend_mac_home()
    if home is None:
        return None
    return home / "Documents" / RECOMMENDED_MAC_HANDOFF_NAME


def visible_canonical_mac_handoff_dir() -> Path | None:
    """Documents/Essay Bot when this computer already sees that folder on the Mac."""
    target = recommended_mac_handoff_dir()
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
        # Install state, not a student save. A checkout-shaped install keeps the dotfile.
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


def _folder_on_friend_mac(path: Path | str) -> tuple[Path | None, str | None]:
    """Where a handoff path is created. The second value blocks a Linux mkdir."""
    raw = str(path).strip()
    if raw.casefold() == "open":
        return Path(raw), None
    if host_env.on_mac():
        if raw.startswith("~") or Path(raw).is_absolute():
            return Path(raw).expanduser(), None
        home = friend_mac_home()
        if home is None:
            return None, "mac-not-mounted"
        return home / raw, None
    home = friend_mac_home()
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
    process = _process_home()
    cloud = essay_paths.CLOUD_WORKSPACE
    if under(folder, process):
        if home is None:
            return None, "mac-not-mounted"
        tail = folder.resolve().relative_to(process.resolve())
        return home / tail, None
    if under(folder, cloud):
        return None, "mac-not-mounted"
    return folder, None


def _mac_handoff_store_path() -> Path | None:
    from essay_writer.workspace.setup_store import secrets_path

    record = essay_paths.saved_setup_path()
    if record is not None:
        return secrets_path(record)
    if essay_paths.CLOUD_WORKSPACE.is_dir():
        return essay_paths.CLOUD_WORKSPACE / SETUP_DIRNAME / "setup.secrets.json"
    return None


def read_mac_handoff_dir() -> Path | None:
    """Mac handoff folder from ESSAY_WRITER_MAC_DIR or setup.secrets.json."""
    override = os.environ.get(MAC_HANDOFF_SECRET)
    if override is not None:
        text = override.strip()
        if not text or text.casefold() == "open":
            return None
        return Path(text).expanduser()
    from essay_writer.workspace import setup_store

    stored = setup_store.read_setup_secret(MAC_HANDOFF_SECRET)
    if stored:
        return Path(stored).expanduser()
    return None


_SKIP_HANDOFF = frozenset({"later", "skip", "decline"})
_OK_HANDOFF = frozenset({"ok", "okay", "confirm"})
_ANOTHER_HANDOFF = frozenset({"another", "another folder", "another path"})


def choose_mac_handoff(choice: str, *, folder: str | None = None) -> dict[str, Any]:
    """Apply the four-way Mac card. OK and a named folder are created on the Mac.

    Later, skip, and decline do not create a folder and do not set
    ESSAY_WRITER_MAC_DIR. Grok Bot and Grok Build both call this function.
    """
    text = choice.strip()
    folded = text.casefold()
    if folded in _SKIP_HANDOFF:
        return {
            "ok": True,
            "remembered": False,
            "created": False,
            "choice": "skip",
            "chat_only": True,
            "mac_folder_ready": False,
        }
    if folded in _OK_HANDOFF or folded == f"documents/{RECOMMENDED_MAC_HANDOFF_NAME}".casefold():
        target = recommended_mac_handoff_dir()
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
        result = remember_mac_handoff_dir(target)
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
    named = folder.strip() if folded in _ANOTHER_HANDOFF and isinstance(folder, str) else text
    if not named:
        return {
            "ok": False,
            "remembered": False,
            "created": False,
            "reason": "Name the Mac folder.",
            "chat_only": False,
            "mac_folder_ready": False,
        }
    result = remember_mac_handoff_dir(named)
    result["choice"] = "another"
    result["remembered"] = bool(result.get("ok"))
    result["created"] = bool(result.get("ok"))
    result["chat_only"] = False
    result["mac_folder_ready"] = bool(result.get("ok"))
    return result


def _validate_mac_handoff_dir(folder: Path, *, raw: str | None = None) -> str | None:
    """Reject traversal, NUL, symlinks, repo, roam roots, internal volumes, and system/workspace roots."""
    if (raw is not None and "\x00" in raw) or "\x00" in str(folder):
        return "That Mac handoff folder path is not valid."
    if (raw is not None and ".." in Path(raw.replace("\\", "/")).parts) or ".." in folder.parts:
        return "That Mac handoff folder path is not valid."
    for candidate in (folder, *folder.parents):
        try:
            if candidate.is_symlink():
                return "The Mac handoff folder cannot be or sit inside a symbolic link."
        except OSError:
            return "That Mac handoff folder path is not valid."
    if internal_volume(folder):
        return "That folder is not a copy path on this computer."
    if repo_save_refused(folder):
        return "The code checkout is not a Mac handoff folder."
    if is_roam_root(folder):
        return "Name a dedicated Mac handoff folder, not home, whole Documents, or whole Volumes."
    try:
        resolved = folder.expanduser().resolve()
    except (OSError, ValueError):
        return "That Mac handoff folder path is not valid."
    system_exact: set[Path] = set()
    for candidate in (*_SYSTEM_EXACT_ROOTS, Path(tempfile.gettempdir())):
        try:
            system_exact.add(candidate.resolve())
        except OSError:
            system_exact.add(candidate)
    if resolved in system_exact:
        return "Choose a dedicated Mac handoff folder, not a system directory."
    for tree in _SYSTEM_TREE_ROOTS:
        try:
            tree_resolved = tree.resolve()
        except OSError:
            tree_resolved = tree
        if resolved == tree_resolved or resolved.is_relative_to(tree_resolved):
            return "Choose a dedicated Mac handoff folder, not a system directory."
    workspace_roots = [workspace_root(), kb1_root()]
    if essay_paths.CLOUD_WORKSPACE.is_dir():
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
        for sub in (SETUP_DIRNAME, "uploads", "loose", "KB1"):
            sub_resolved = (ws_resolved / sub).resolve()
            if resolved == sub_resolved or resolved.is_relative_to(sub_resolved):
                return "Choose a Mac handoff folder outside the essay workspace."
    return None


def _read_deliverable_bytes(path: Path) -> bytes:
    """Read a regular deliverable file with O_NOFOLLOW and a hard byte cap."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("deliverable is not a regular file")
        if st.st_size > MAX_DELIVERABLE_BYTES:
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
                if total > MAX_DELIVERABLE_BYTES:
                    raise OSError("deliverable exceeds size cap")
                chunks.append(chunk)
            return b"".join(chunks)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def remember_mac_handoff_dir(path: Path | str) -> dict[str, Any]:
    """Remember the Mac handoff folder for copy_to_mac and mac_deliverables_dir.

    The folder is created on the friend's Mac. A Grok Bot Linux home path is
    not created and is not stored as ESSAY_WRITER_MAC_DIR.
    """
    raw = str(path)
    if "\x00" in raw or ".." in Path(raw.replace("\\", "/")).parts:
        return {"ok": False, "reason": "That Mac handoff folder path is not valid."}
    located, blocked = _folder_on_friend_mac(path)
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
    store = _mac_handoff_store_path()
    if store is not None:
        existing: dict[str, str] = {}
        if store.is_file():
            try:
                data = json.loads(store.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            if isinstance(data, dict):
                existing = {
                    key: value
                    for key, value in data.items()
                    if isinstance(key, str) and isinstance(value, str) and value.strip()
                }
        existing[MAC_HANDOFF_SECRET] = resolved
        from essay_writer.workspace.setup_store import write_secret_text

        try:
            store.parent.mkdir(parents=True, exist_ok=True)
            write_secret_text(store, json.dumps(existing, indent=2) + "\n")
        except OSError as exc:
            return {"ok": False, "reason": str(exc), "path": resolved}
    return {"ok": True, "path": resolved}


def mac_deliverables_dir(*, read_remembered: bool | None = None) -> Path | None:
    """Mac handoff root: ESSAY_WRITER_MAC_DIR, else visible Documents/Essay Bot on the Mac.

    ``read_remembered`` is an explicit policy. The default reads the remembered
    folder from setup.secrets.json unless ESSAY_WRITER_ROOT isolates this run to
    a test ledger; a caller that must not consult it passes False. The
    documented ESSAY_WRITER_MAC_DIR override still wins.
    """
    override = os.environ.get(MAC_HANDOFF_SECRET)
    if override is not None:
        text = override.strip()
        if not text or text.casefold() == "open":
            return None
        return Path(text).expanduser()
    if read_remembered is None:
        read_remembered = not os.environ.get("ESSAY_WRITER_ROOT")
    remembered = read_mac_handoff_dir() if read_remembered else None
    if remembered is not None:
        return remembered
    return visible_canonical_mac_handoff_dir()


def module_mac_deliverables_dir(module: str) -> Path | None:
    """Documents/Essay Bot/<module> when the Mac handoff root is remembered."""
    if not isinstance(module, str) or not module.strip():
        return None
    base = mac_deliverables_dir()
    if base is None:
        return None
    return base / module.strip()


def module_shared_mac_deliverables_dir(essay_id: str) -> Path | None:
    """Documents/Essay Bot/<module>/shared for module-common Mac copies."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    module = essay_paths.module_code(essay_id.strip())
    parent = module_mac_deliverables_dir(module)
    if parent is None:
        return None
    return parent / "shared"


def sequence_mac_deliverables_dir(essay_id: str) -> Path | None:
    """Documents/Essay Bot/<module>/<essay_id> when the Mac handoff root is remembered."""
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    module = essay_paths.module_code(essay_id.strip())
    parent = module_mac_deliverables_dir(module)
    if parent is None:
        return None
    return parent / essay_id.strip()


def sequence_mac_handoff_place(essay_id: str, leaf: str) -> str:
    """Chat display path under Documents/Essay Bot/<module>/<essay_id>/."""
    text = essay_id.strip()
    module = essay_paths.module_code(text)
    return f"Documents/Essay Bot/{module}/{text}/{leaf}"


def ensure_sequence_mac_folder(essay_id: str) -> dict[str, Any]:
    """Create module, shared, and per-sequence Mac folders. Stage 1 Confirm calls this."""
    module_dir = module_mac_deliverables_dir(essay_paths.module_code(essay_id))
    shared_dir = module_shared_mac_deliverables_dir(essay_id)
    folder = sequence_mac_deliverables_dir(essay_id)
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


def _mac_copy_folder(source: Path, mac_dir: Path | None) -> Path | None:
    if mac_dir is not None:
        return Path(mac_dir).expanduser()
    essay_id = essay_id_from_deliverable_path(source)
    if essay_id:
        seq_folder = sequence_mac_deliverables_dir(essay_id)
        if seq_folder is not None:
            return seq_folder
    return mac_deliverables_dir()


def mac_deliverables_record(essay_id: str) -> Path:
    """Where this sequence remembers Mac copies. One file. No folder listing."""

    return work_dir(essay_id) / MAC_DELIVERABLES_NAME


def remember_mac_deliverable(source: Path, target: Path) -> None:
    """Store one copied Word or zip path on the sequence it came from."""
    essay_id = essay_id_from_deliverable_path(source)
    if not essay_id or target.suffix.lower() not in DELIVERABLE_SUFFIXES:
        return
    try:
        expanded = target.expanduser()
    except OSError:
        return
    if expanded.is_symlink() or not expanded.is_file():
        return
    try:
        resolved = expanded.resolve()
    except OSError:
        return
    if internal_volume(resolved):
        return
    for root in (workspace_root(), kb1_root()):
        try:
            base = root.resolve()
        except OSError:
            base = root
        if resolved == base or resolved.is_relative_to(base):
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
    stored = str(resolved)
    if stored not in existing:
        existing.append(stored)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_text(path, json.dumps({"paths": existing}, indent=2) + "\n")
    except OSError:
        return


def _safe_mac_candidate(raw: str) -> str | None:
    text = raw.strip()
    if not text or "\x00" in text:
        return None
    expanded = Path(text).expanduser()
    if ".." in expanded.parts or not expanded.is_absolute():
        return None
    if expanded.suffix.lower() not in DELIVERABLE_SUFFIXES:
        return None
    if internal_volume(expanded) or repo_save_refused(expanded):
        return None
    for candidate in (expanded, *expanded.parents):
        if candidate.is_symlink():
            return None
    try:
        resolved = expanded.resolve()
        for root in (workspace_root(), kb1_root()):
            if resolved == root.resolve() or resolved.is_relative_to(root.resolve()):
                return None
    except OSError:
        return None
    return text


def sequence_mac_candidates(essay_id: str) -> list[str]:
    """Saved copy_to_mac paths, then exact default names in the Mac handoff folder.

    Does not list Documents, home, or the handoff folder.
    """
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        text = raw.strip()
        if not text or text in seen:
            return
        seen.add(text)
        found.append(text)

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
                    safe = _safe_mac_candidate(item)
                    if safe is not None:
                        add(safe)
    folder = sequence_mac_deliverables_dir(essay_id)
    if folder is not None:
        try:
            base = folder.expanduser()
        except OSError:
            base = folder
        if not base.is_absolute():
            base = base.resolve()
        for name in (f"{essay_id}.docx", *KNOWN_MAC_DELIVERABLE_NAMES):
            add(str(base / name))
    return found


def copy_deliverable_to_mac(source: Path, *, mac_dir: Path | None = None) -> dict[str, Any]:
    """Copy an existing .docx or .zip onto the Mac. Other files stay where they are.

    A directory copies each Word file and zip sitting directly in it. Quarantine
    and provenance are only cleared on a copy the product generated for a
    sequence (a path under ``Essay-writer/<module>/versions/<n>``); an
    operator-named file keeps its marks and the report says the clearing was
    skipped.
    """
    if "\x00" in str(source):
        return {
            "ok": False,
            "copied": False,
            "source": str(source),
            "reason": "That deliverable path is not valid.",
        }
    path = Path(source).expanduser()
    if path.is_symlink():
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Symbolic links are not copied.",
        }
    if path.is_dir():
        files = [
            child
            for child in sorted(path.iterdir())
            if not child.is_symlink()
            and child.is_file()
            and child.suffix.lower() in DELIVERABLE_SUFFIXES
        ]
        copies = [copy_deliverable_to_mac(child, mac_dir=mac_dir) for child in files]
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
    generated = _app_generated_deliverable(path)
    folder = _mac_copy_folder(path, mac_dir)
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
    unsafe = _validate_mac_handoff_dir(folder, raw=raw_mac)
    if unsafe is not None:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": unsafe,
        }
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / path.name
        if target.is_symlink():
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
            remember_mac_deliverable(path, target)
            return {
                "ok": True,
                "copied": True,
                "source": str(path),
                "path": str(target),
                "already": True,
                "quarantine": cleared,
            }
        replaced = target.is_file()
        replace_bytes(target, _read_deliverable_bytes(path))
        if not generated or path.suffix.lower() == ".zip":
            from essay_writer.install.quarantine import copy_mac_quarantine

            copy_mac_quarantine(path, target)
        cleared = _clear_delivered(target, generated=generated)
    except OSError:
        return {
            "ok": False,
            "copied": False,
            "source": str(path),
            "reason": "Could not copy the deliverable to the Mac folder.",
        }
    remember_mac_deliverable(path, target)
    return {
        "ok": True,
        "copied": True,
        "source": str(path),
        "path": str(target),
        "replaced": replaced,
        "quarantine": cleared,
    }


def _app_generated_deliverable(path: Path) -> bool:
    """True when the product wrote this path for a sequence."""
    try:
        return essay_id_from_deliverable_path(path) is not None
    except (OSError, ValueError):
        return False


def _mac_missing(result: dict[str, Any]) -> bool:
    if result.get("reason") == "mac-not-mounted":
        return True
    files = result.get("files")
    if isinstance(files, list):
        return any(isinstance(item, dict) and _mac_missing(item) for item in files)
    return False


def essay_id_from_deliverable_path(source: Path) -> str | None:
    """Sequence id when source sits under Essay-writer/<module>/versions/<n>."""
    if source.is_symlink():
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


def write_stage_deliverables(essay_id: str) -> list[str]:
    """Write the annotated bibliography and critical review files from sources already stored."""
    from essay_writer.word.essay_draft import deliver_saved_sources

    if not deliver_saved_sources(essay_id):
        return []
    return list(_STAGE_DELIVERABLES)


def _stage_files(essay_id: str) -> list[Path]:
    """The four stage files already in output/. A missing name stays missing."""
    folder = work_dir(essay_id) / "output"
    return [folder / name for name in _STAGE_DELIVERABLES if (folder / name).is_file()]


def _copy_many(paths: list[Path], *, mac_dir: Path | None) -> dict[str, Any]:
    copies = [dict(copy_deliverable_to_mac(path, mac_dir=mac_dir)) for path in paths]
    return {
        "ok": all(item.get("ok", False) for item in copies) if copies else True,
        "copied": any(item.get("copied") for item in copies),
        "files": copies,
        "source": str(paths[0].parent) if paths else "",
    }


def build_deliverable_handoff(source: Path, *, mac_dir: Path | None = None) -> dict[str, Any]:
    """Copy existing annotated bibliography and critical review files for a sequence. Otherwise copy one docx or zip."""
    essay_id = essay_id_from_deliverable_path(source)
    if essay_id:
        staged = _stage_files(essay_id)
        result = _copy_many(staged, mac_dir=mac_dir)
        result["handoff"] = "stage-deliverables"
        result["essay_id"] = essay_id
        result["deliverables"] = [path.name for path in staged]
        from essay_writer.diagnostics.build_status import saved_pack_status

        result["status"] = saved_pack_status(essay_id)
        ids: list[str] = []
        notes: list[str] = []
        if _mac_missing(result):
            ids.append("mac-handoff")
            notes.append(RESIDUALS["mac-handoff"])
        result["residual_ids"] = ids
        extra = " ".join(notes)
        prior = result.get("residual")
        result["residual"] = (
            f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
        )
        return result

    result = dict(copy_deliverable_to_mac(source, mac_dir=mac_dir))
    result["handoff"] = "copy_deliverable_to_mac"
    ids = ["deliverable-packing"]
    notes = [RESIDUALS["deliverable-packing"]]
    if _mac_missing(result):
        ids.append("mac-handoff")
        notes.append(RESIDUALS["mac-handoff"])
    result["residual_ids"] = ids
    extra = " ".join(notes)
    prior = result.get("residual")
    result["residual"] = f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
    return result


def _clear_delivered(path: Path, *, generated: bool) -> dict[str, Any]:
    """Clear quarantine and provenance on an app-generated Documents copy.

    An operator-named .docx or .zip crossing the same copy path keeps its
    marks: ``skipped`` and ``reason`` report that nothing was cleared.
    """
    from essay_writer.install.quarantine import clear_mac_quarantine

    if not generated:
        return {
            "ok": True,
            "cleared": [],
            "absent": [],
            "noop": True,
            "skipped": True,
            "reason": "not-an-app-deliverable",
        }
    if Path(path).suffix.lower() == ".zip":
        return {
            "ok": True,
            "cleared": [],
            "absent": [],
            "noop": True,
            "skipped": True,
            "reason": "archive-keeps-quarantine",
        }
    result = dict(clear_mac_quarantine(path))
    result["skipped"] = False
    return result
