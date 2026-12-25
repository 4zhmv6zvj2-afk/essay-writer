"""Essay roots, module ids, and path confinement."""

from __future__ import annotations

import json
import ntpath
import os
import re
import stat
import sys
import threading
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final

from essay_writer.workspace import durable as _durable
from essay_writer.workspace.durable import (
    is_allowed_os_link,
    is_link,
    read_json,
    refuse_repo_write,
    replace_secret_bytes,
    replace_text,
)

__all__ = ["is_allowed_os_link", "is_link"]

# A brief code such as URB7010, CS1001, or MOD1004AA, or a short id assigned from a title.
_COURSE_CODE = r"[A-Z]{2,6}\d{3,4}(?:[A-Z]{2,8})?"
_MINTED_CODE = r"[A-Z]{4,16}"
ESSAY_ID = re.compile(rf"^(?:{_COURSE_CODE}|{_MINTED_CODE})$")
SEQUENCE_ID = re.compile(rf"^({_COURSE_CODE}|{_MINTED_CODE})-([1-9][0-9]*)$")
BRIEF_NAMES = frozenset({"brief.md", "brief.txt", "brief.docx", "brief.pdf"})
SCHEME_NAMES = (
    "mark-scheme.md",
    "mark-scheme.txt",
    "mark-scheme.docx",
    "mark-scheme.pdf",
    "marking-scheme.md",
    "marking-scheme.txt",
    "marking-scheme.docx",
    "marking-scheme.pdf",
    "marking-guideline.md",
    "marking-guideline.txt",
    "marking-guideline.docx",
    "marking-guideline.pdf",
    "rubric.md",
    "rubric.txt",
    "rubric.docx",
    "rubric.pdf",
    "marking-table.md",
    "marking-table.txt",
)
TEXT_SUFFIXES = frozenset({".md", ".txt", ".csv", ".json", ".html", ".htm"})
SETUP_DIRNAME = "Essay-writer"
ARCHIVED_NAME = "archived.json"
STATE_FILENAME = "state.json"
STAGE_POINTER_REL = "tracking/stage.json"
STAGE_ORDER: tuple[str, ...] = (
    "1",
    "2",
    "3",
    "annotated-bibliography",
    "critical-review",
    "5",
    "6",
    "7",
    "8",
    "9",
    "10",
)
# Grok Bot keeps durable files on its cloud computer, in /workspace.
CLOUD_WORKSPACE = Path("/workspace")


def has_cloud_workspace() -> bool:
    """True only on POSIX when the Grok Bot cloud workspace (``/workspace``) exists."""
    if sys.platform == "win32":
        return False
    return CLOUD_WORKSPACE.is_dir()


def recommended_base() -> Path | None:
    """Parent of the app store and the KB1 vault.

    The Grok Bot cloud computer is /workspace. There is no Documents fallback.
    A user-local save is an explicit path passed to essay_setup.
    """
    if has_cloud_workspace():
        return CLOUD_WORKSPACE / SETUP_DIRNAME
    return None


def recommended_paths() -> tuple[Path, Path] | None:
    base = recommended_base()
    if base is None:
        return None
    return base / "app", base / "KB1"


def local_setup_record() -> Path:
    """Setup record used when this computer has no cloud workspace."""
    return Path.home() / ".essay-writer" / "setup.json"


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
    roots = {
        Path("/").resolve(),
        home,
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
    }
    return resolved in roots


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
    folder = _folder_from_setup(data)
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
        if record_dir != app.parent or not _legacy_app_is_product(app):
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
                    or kb1.parent != record_dir
                ):
                    return False
        return True
    except OSError:
        return False


def _legacy_beside_setup() -> Path | None:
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


def _adopt_legacy_setup(legacy: Path, dest: Path) -> None:
    """Copy a product beside-app record into the home record later tools read."""
    if is_link(legacy) or is_link(dest):
        raise OSError("refusing symlink setup adoption path")
    refuse_repo_write(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    replace_text(dest, legacy.read_text(encoding="utf-8"))
    secret = legacy.parent / "setup.secrets.json"
    if is_link(secret) or not secret.is_file():
        return
    dest_secret = dest.parent / "setup.secrets.json"
    if is_link(dest_secret):
        raise OSError("refusing symlink secret destination")
    replace_secret_bytes(dest_secret, secret.read_bytes())


def _host_setup_file() -> Path:
    """Host cloud setup record. A test root must not read or replace this file."""
    return Path("/workspace") / SETUP_DIRNAME / "setup.json"


def _normalise_volume(part: str) -> str:
    return part.casefold().replace("-", "").replace("_", "").replace(" ", "")


def _env_root_writes_beside(cloud: Path) -> bool:
    """True when confirm leaves the cloud record alone and writes beside the app."""
    if not os.environ.get("ESSAY_WRITER_ROOT"):
        return False
    try:
        return cloud.resolve() == _host_setup_file().resolve()
    except OSError:
        return True


def _setup_names_app(path: Path) -> Path | None:
    """App folder named by a setup.json that sits beside that folder."""
    if path.name != "setup.json" or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    folder = _folder_from_setup(data)
    if not folder:
        return None
    try:
        app = Path(folder).expanduser().resolve()
        record = path.resolve()
    except OSError:
        return None
    if record.parent != app.parent:
        return None
    return app


def _beside_app_setup(root: Path) -> Path | None:
    """setup.json beside the chosen app folder for this run.

    The run root is that app folder, or a sibling of it when the root is only
    isolating this run. The host cloud record and the home record are not read.
    """
    try:
        root_resolved = root.expanduser().resolve()
    except OSError:
        root_resolved = root.expanduser()
    candidate = root_resolved.parent / "setup.json"
    app = _setup_names_app(candidate)
    if app is None:
        return None
    if root_resolved == app or root_resolved.parent == app.parent:
        return candidate
    return None


def setup_record_for_run() -> Path | None:
    """Setup file confirm wrote. ESSAY_WRITER_ROOT does not skip this read.

    With no cloud workspace, confirm writes beside the chosen app folder.
    A test root writes beside the app folder and leaves the host cloud record
    unchanged. A cloud workspace that is not that host file is the file confirm wrote.
    """
    if not os.environ.get("ESSAY_WRITER_ROOT"):
        return None
    cloud = saved_setup_path()
    if cloud is not None and not _env_root_writes_beside(cloud):
        return cloud if cloud.is_file() else None
    raw = os.environ.get("ESSAY_WRITER_ROOT")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return _beside_app_setup(Path(raw))


def resolve_setup_record() -> Path | None:
    """The setup file later tools read, after a beside-app record is copied home.

    ESSAY_WRITER_ROOT keeps this reader off the host record and the home
    record. Stored keys still load through setup_record_for_run, from the
    file confirm wrote. A missing cloud record does not search the home
    directory. With no cloud workspace, a record left beside the app is copied
    to the home file and then read from there.
    """
    if os.environ.get("ESSAY_WRITER_ROOT"):
        return None
    path = saved_setup_path()
    if path is None:
        return None
    if path.is_file():
        return path
    if has_cloud_workspace():
        return None
    legacy = _legacy_beside_setup()
    if legacy is None:
        return None
    try:
        _adopt_legacy_setup(legacy, path)
    except OSError:
        return legacy
    return path if path.is_file() else legacy


def saved_setup_path() -> Path | None:
    """Where setup.json lives when later tools are not using a test root.

    The cloud computer wins. With no cloud workspace, a user-local confirm is
    read from the home record. While ESSAY_WRITER_ROOT is set and there is no
    cloud workspace, this is None; setup_record_for_run reads the file confirm
    wrote beside the chosen app folder instead.
    """
    if has_cloud_workspace():
        return CLOUD_WORKSPACE / SETUP_DIRNAME / "setup.json"
    if os.environ.get("ESSAY_WRITER_ROOT"):
        return None
    return local_setup_record()


def _folder_from_setup(saved: dict) -> str | None:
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


def load_saved_setup() -> dict | None:
    """Read the setup record. A test root does not use the host record.

    When ESSAY_WRITER_ROOT is set and the host or home record is not used,
    this reads the file confirm wrote. An unset override root does not add
    that extra source. A stored file-work choice is read from that file.
    """
    path = resolve_setup_record()
    if path is None and os.environ.get("ESSAY_WRITER_ROOT"):
        path = setup_record_for_run()
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


# One mid-office reader can still be finishing after ESSAY_WRITER_ROOT moves.
# That thread keeps the folder it started with. Other threads follow the env.
_bound_root = threading.local()
_root_lock = threading.RLock()


def bind_workspace_root(root: Path | None) -> None:
    """Keep this thread on one run folder.

    Pass None to follow ESSAY_WRITER_ROOT again. A mid-office reader binds the
    folder that was current when it started, so a later root does not receive
    its log or its sequence files.
    """
    if root is None:
        if hasattr(_bound_root, "path"):
            del _bound_root.path
        return
    _bound_root.path = Path(root).resolve()


def bound_workspace_root() -> Path | None:
    """The folder this thread is bound to, or None when it follows the env."""
    path = getattr(_bound_root, "path", None)
    return path if isinstance(path, Path) else None


@contextmanager
def workspace_root_lock() -> Iterator[None]:
    """Hold a root change until a mid-office finish has left this folder."""
    with _root_lock:
        yield


def live_workspace_root() -> Path:
    """The run folder ESSAY_WRITER_ROOT names now, ignoring a thread bind."""
    override = os.environ.get("ESSAY_WRITER_ROOT")
    if override:
        return Path(override).resolve()
    saved = load_saved_setup()
    app = _folder_from_setup(saved) if saved else None
    if app:
        return Path(app).expanduser().resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[3]


def workspace_root() -> Path:
    bound = bound_workspace_root()
    if bound is not None:
        return bound
    return live_workspace_root()


def essay_id_error(value: object) -> str | None:
    if not isinstance(value, str) or not ESSAY_ID.fullmatch(value):
        return (
            "essay_id must be one module code, such as MOD1004AA, "
            "or the code the brief prints. "
            "One id per essay; briefs and uploads are not shared."
        )
    return None


def _validate_id_segment(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value.strip() != value
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or ".." in value
        or value.startswith(".")
        or ":" in value
    ):
        raise ValueError(f"Invalid essay id: {value!r}")
    return value


def module_code(value: str) -> str:
    """Module folder name. A sequence id such as MOD1011AA-5 uses the module MOD1011AA."""
    cleaned = _validate_id_segment(value)
    match = SEQUENCE_ID.fullmatch(cleaned)
    if match:
        return match.group(1)
    return cleaned


def sequence_number(value: str) -> int | None:
    match = SEQUENCE_ID.fullmatch(value)
    if match:
        return int(match.group(2))
    return None


def sequence_numbers(module: str) -> list[int]:
    """Sequence folders named 1, 2, 3, … Partial clone folders are not included."""
    root = essay_dir(module) / "versions"
    if not root.is_dir():
        return []
    numbers: list[int] = []
    for child in root.iterdir():
        if child.is_dir() and child.name.isdigit() and int(child.name) >= 1:
            numbers.append(int(child.name))
    return sorted(numbers)


def last_saved_path(module: str) -> Path:
    return essay_dir(module) / "last-saved.json"


def read_last_saved(module: str) -> int | None:
    """Sequence whose state was saved last. Never the highest folder number."""
    data = read_json(last_saved_path(module))
    if not isinstance(data, dict):
        return None
    number = data.get("sequence")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return None
    if number not in sequence_numbers(module):
        return None
    return number


def write_last_saved(module: str, number: int) -> None:
    path = last_saved_path(module)
    payload = (
        json.dumps(
            {"sequence": number, "sequence_id": f"{module}-{number}"},
            indent=2,
        )
        + "\n"
    )
    replace_text(path, payload, mkdir=True)


def sequence_write_error(value: object) -> str | None:
    """Research, validation, revise, Word, and the shelf write only on a real sequence.

    The reply is for Essay Bot to say to the user. A bare module code writes nothing.
    """
    if not isinstance(value, str):
        return "I can't find that sequence. Start a new one with essay_version_new?"
    number = sequence_number(value)
    if number is None:
        if essay_id_error(value):
            return "I can't find that module. Start a new sequence with essay_version_new?"
        if is_archived(value):
            return f"{value} is archived. Unarchive it before continuing."
        saved = read_last_saved(value)
        if saved is not None:
            saved_id = f"{value}-{saved}"
            return (
                f"I can't write {value} beside its versions. "
                f"The last-saved sequence is {saved_id}. "
                "Tell me that id to continue, or say if you want a new sequence."
            )
        if sequence_numbers(value):
            return (
                f"I can't write {value} beside its versions. "
                "Name the sequence id, or start a new one with essay_version_new?"
            )
        return f"I can't find a sequence for {value}. Start a new one with essay_version_new?"
    module = module_code(value)
    if not sequence_dir(module, number).is_dir():
        return f"I can't find {value}. Start a new sequence with essay_version_new?"
    if is_archived(module):
        return f"{module} is archived. Unarchive it before continuing."
    return None


def target_error(value: object) -> str | None:
    """Accept a module code, or a sequence id whose folder is already on disk."""
    if not isinstance(value, str):
        return essay_id_error(value)
    number = sequence_number(value)
    if number is None:
        error = essay_id_error(value)
        if error:
            return error
        module = value
    else:
        module = module_code(value)
        if not sequence_dir(module, number).is_dir():
            return f"{value} is not on disk. Start it with essay_version_new."
    if is_archived(module):
        return f"{module} is archived. Unarchive it before continuing."
    return None


def essay_dir(essay_id: str) -> Path:
    return workspace_root() / "Essay-writer" / module_code(essay_id)


def archived_path(module: str) -> Path:
    """Path to a module's archived.json marker."""
    return essay_dir(module) / ARCHIVED_NAME


def is_archived(module: str, *, folder: Path | None = None) -> bool:
    """True when a module carries an archived.json marker."""
    path = (folder / ARCHIVED_NAME) if folder is not None else archived_path(module)
    return path.is_file()


def work_dir(essay_id: str) -> Path:
    """State, drafts, shelf, and Word output. Shared uploads stay on the module."""
    _validate_id_segment(essay_id)
    number = sequence_number(essay_id)
    if number is None:
        return essay_dir(essay_id)
    return sequence_dir(module_code(essay_id), number)


def uploads_dir(essay_id: str) -> Path:
    return workspace_root() / "uploads" / module_code(essay_id)


def uploads_root() -> Path:
    return workspace_root() / "uploads"


def unassigned_dir() -> Path:
    return workspace_root() / "loose"


def kb1_root() -> Path:
    saved = load_saved_setup()
    kb1 = saved.get("kb1") if saved else None
    if isinstance(kb1, str) and kb1.strip():
        return Path(kb1).expanduser().resolve()
    return workspace_root() / "KB1"


def kb1_module_dir(essay_id: str) -> Path:
    return kb1_root() / module_code(essay_id)


def sequence_dir(essay_id: str, number: int) -> Path:
    return essay_dir(essay_id) / "versions" / str(number)


def kb1_sequence_dir(essay_id: str, number: int) -> Path:
    return kb1_module_dir(essay_id) / "versions" / str(number)


def local_pack_index() -> list[dict[str, str]]:
    """KB1-style markdown the research door may name. Names come from disk only."""
    root = workspace_root() / "Essay-writer"
    found: list[dict[str, str]] = []
    if not root.is_dir():
        return found
    for essay in sorted(
        path for path in root.iterdir() if path.is_dir() and ESSAY_ID.fullmatch(path.name)
    ):
        if is_archived(essay.name, folder=essay):
            continue
        kb1 = essay / "kb1"
        if not kb1.is_dir():
            continue
        for path in sorted(kb1.rglob("*.md")):
            if any(part.startswith(".") for part in path.relative_to(kb1).parts):
                continue
            found.append({"essay_id": essay.name, "name": relative(path)})
    return found


def local_pack_names(essay_id: str) -> list[str]:
    module = module_code(essay_id)
    return [item["name"] for item in local_pack_index() if item["essay_id"] == module]


def relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(workspace_root()).as_posix()
    except ValueError:
        return path.name


_INTERNAL_VOLUME_PARTS = frozenset({"researchdrive", "backupdrive", "archivedrive"})


def refuse_internal_volume(path: Path) -> bool:
    """True for ResearchDrive, BackupDrive, and ArchiveDrive path parts.

    Checks both unresolved path parts and resolved target parts so a symlink
    cannot hide an internal volume. Hyphens, underscores, and spaces in that
    one part are ignored, so Backup-Drive and Archive-Drive are the same drives.
    """
    if any(_normalise_volume(part) in _INTERNAL_VOLUME_PARTS for part in path.parts):
        return True
    try:
        resolved = path.expanduser().resolve()
    except (OSError, ValueError):
        return False
    return any(_normalise_volume(part) in _INTERNAL_VOLUME_PARTS for part in resolved.parts)


def user_documents_dir() -> Path:
    """User's Documents folder, following OneDrive Known Folder redirection on Windows."""
    home = Path.home()
    if sys.platform == "win32":
        known_docs = _durable.windows_documents_dir()
        known_profile = _durable.windows_profile_dir()
        if known_docs is not None and known_profile is not None:
            try:
                home_norm = os.path.normcase(os.path.normpath(str(home.resolve())))
                profile_norm = os.path.normcase(os.path.normpath(str(known_profile.resolve())))
            except OSError:
                home_norm = os.path.normcase(os.path.normpath(str(home)))
                profile_norm = os.path.normcase(os.path.normpath(str(known_profile)))
            if home_norm == profile_norm:
                return known_docs
    return home / "Documents"


def documents_root(override: Path | None = None) -> Path | None:
    """Documents when this computer can see it. Tests pass the folder.

    ESSAY_WRITER_ROOT stays the isolation switch for a test ledger; this
    function does not key on the test runner itself.
    """

    if override is not None:
        return override
    env = os.environ.get("ESSAY_WRITER_MAC_DIR")
    if env is not None:
        text = env.strip()
        if not text or text.casefold() == "open":
            return None
        return Path(text).expanduser()
    if os.environ.get("ESSAY_WRITER_ROOT"):
        return None
    platform_name: str = sys.platform
    if platform_name not in {"darwin", "win32"}:
        return None
    folder = user_documents_dir()
    if folder.is_dir():
        return folder
    return None


_WIN_DEVICE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2,4}[?.][\\/](?P<extra>[\\/]*)")
_WIN_DEVICE_UNC_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^[\\/]{2,4}[?.][\\/]+UNC[\\/]+", re.IGNORECASE
)


def _strip_win_device_prefix(raw: str) -> tuple[str, bool]:
    """Strip Windows ``\\\\?\\`` / ``\\\\.\\`` / ``\\\\?\\UNC\\`` device prefixes for matching."""
    unc_match = _WIN_DEVICE_UNC_PREFIX_RE.match(raw)
    if unc_match:
        return "//" + raw[unc_match.end() :], True
    dev_match = _WIN_DEVICE_PREFIX_RE.match(raw)
    if dev_match:
        tail = raw[dev_match.end() :]
        if dev_match.group("extra") and not _is_windows_drive_prefix(tail):
            return "/" + tail, False
        return tail, False
    return raw, False


def _win_user_documents_chat_label(stripped_text: str) -> str | None:
    """Render a drive-qualified Windows path under ``user_documents_dir()`` without leaking prefix."""
    platform_name: str = sys.platform
    if platform_name != "win32":
        return None
    docs_text = str(user_documents_dir()).strip().replace("\\", "/").rstrip("/")
    if not re.match(r"^[A-Za-z]:/", docs_text) or not re.match(r"^[A-Za-z]:/", stripped_text):
        return None
    docs_parts = [part for part in docs_text.split("/") if part]
    cand_parts = [part for part in stripped_text.split("/") if part]
    if ".." in cand_parts or len(cand_parts) < len(docs_parts):
        return None
    if [part.casefold() for part in cand_parts[: len(docs_parts)]] != [
        part.casefold() for part in docs_parts
    ]:
        return None
    if any(_normalise_volume(part) in _INTERNAL_VOLUME_PARTS for part in cand_parts):
        return None
    tail = "/".join(part for part in cand_parts[len(docs_parts) :] if part != ".")
    return f"Documents/{tail}" if tail else "Documents"


def _same_path_norm(first: Path, second: Path) -> bool:
    """Compare two paths case-insensitively on Windows (including device prefixes)."""
    first_exp = first.expanduser()
    second_exp = second.expanduser()
    try:
        first_resolved = first_exp.resolve()
    except OSError:
        first_resolved = first_exp
    try:
        second_resolved = second_exp.resolve()
    except OSError:
        second_resolved = second_exp
    first_norm = os.path.normcase(os.path.normpath(str(first_resolved)))
    second_norm = os.path.normcase(os.path.normpath(str(second_resolved)))
    if first_norm == second_norm:
        return True
    platform_name: str = sys.platform
    if platform_name == "win32":
        first_stripped, first_unc = _strip_win_device_prefix(str(first_exp))
        second_stripped, second_unc = _strip_win_device_prefix(str(second_exp))
        first_raw = (
            ntpath.normpath(first_stripped.strip()).replace("\\", "/").rstrip("/").casefold()
        )
        second_raw = (
            ntpath.normpath(second_stripped.strip()).replace("\\", "/").rstrip("/").casefold()
        )
        if (
            first_raw
            and first_raw == second_raw
            and (
                first_unc
                or second_unc
                or first_raw.startswith("//")
                or re.match(r"^[a-z]:/", first_raw)
            )
        ):
            return True
    return False


def student_chat_path(raw: object) -> str:
    """Path wording for student chat. Never a volume or internal drive path.

    Folders on the cloud computer stay distinct. The app, KB1, and the setup
    record are not collapsed into one phrase.
    """
    if not isinstance(raw, str) or not raw.strip():
        return "" if raw is None else str(raw)
    text = raw.strip().replace("\\", "/")
    if text.casefold() == "open":
        return text
    if len(text) > 1024:
        return "a folder you named on this computer"
    stripped_text, is_device_unc = _strip_win_device_prefix(text)
    is_win_drive = bool(re.match(r"^[A-Za-z]:", stripped_text))
    if (
        not is_device_unc
        and not stripped_text.startswith("//")
        and stripped_text == text
        and has_cloud_workspace()
        and (not is_win_drive or Path(stripped_text).is_absolute())
    ):
        try:
            cloud_expanded = Path(text).expanduser()
            cloud_resolved = (
                cloud_expanded.resolve()
                if cloud_expanded.is_absolute() or text.startswith("~")
                else cloud_expanded
            )
        except OSError:
            cloud_resolved = Path(text).expanduser()
        if refuse_internal_volume(cloud_resolved):
            return "a folder you named on this computer"
        cloud = CLOUD_WORKSPACE
        try:
            tail = cloud_resolved.resolve().relative_to(cloud.resolve())
        except (OSError, ValueError):
            tail = None
        if tail is not None:
            spoken = tail.as_posix()
            if spoken and spoken != ".":
                return spoken
            return "the cloud computer"
    if is_device_unc or stripped_text.startswith("//") or is_win_drive:
        win_parts = [part for part in stripped_text.split("/") if part]
        if (
            not is_device_unc
            and not stripped_text.startswith("//")
            and stripped_text == text
            and re.match(r"^[A-Za-z]:/", stripped_text)
        ):
            if any(_normalise_volume(part) in _INTERNAL_VOLUME_PARTS for part in win_parts):
                return "a folder you named on this computer"
            redirected_label = _win_user_documents_chat_label(stripped_text)
            if redirected_label is not None:
                return redirected_label
            if len(win_parts) >= 3 and win_parts[1].casefold() == "users":
                if len(win_parts) >= 4 and win_parts[3].casefold() == "documents":
                    documents_tail = "/".join(win_parts[4:])
                    return f"Documents/{documents_tail}" if documents_tail else "Documents"
        return "a folder you named on this computer"
    try:
        expanded = Path(text).expanduser()
        resolved = (
            expanded.resolve() if expanded.is_absolute() or text.startswith("~") else expanded
        )
    except OSError:
        resolved = Path(text).expanduser()
    if refuse_internal_volume(resolved):
        return "a folder you named on this computer"
    home = Path.home()
    if sys.platform == "win32":
        try:
            under_docs = resolved.resolve().relative_to(user_documents_dir().resolve())
        except (OSError, ValueError):
            under_docs = None
        if under_docs is not None:
            documents_tail = "/".join(under_docs.parts)
            return f"Documents/{documents_tail}" if documents_tail else "Documents"
    try:
        under_home = resolved.resolve().relative_to(home.resolve())
    except (OSError, ValueError):
        under_home = None
    if under_home is not None:
        if under_home.parts and under_home.parts[0].casefold() == "documents":
            documents_tail = "/".join(under_home.parts[1:])
            return f"Documents/{documents_tail}" if documents_tail else "Documents"
        return "a folder you named on this computer"
    part_candidates: list[tuple[str, ...]] = []
    if text.startswith("/") and not text.startswith("//"):
        part_candidates.append(PurePosixPath(text).parts)
    part_candidates.append(Path(text).expanduser().parts)
    part_candidates.append(resolved.parts)
    for parts in part_candidates:
        folded = tuple(part.casefold() for part in parts)
        if folded[:2] == ("/", "volumes") or folded[:3] == ("/", "private", "volumes"):
            return "a folder you named on this computer"
        if folded[:2] == ("/", "private"):
            parts = ("/",) + parts[2:]
            folded = ("/",) + folded[2:]
        elif folded[:4] == ("/", "system", "volumes", "data"):
            parts = ("/",) + parts[4:]
            folded = ("/",) + folded[4:]
        if folded[:2] in {("/", "users"), ("/", "home")} and len(parts) >= 3:
            if len(parts) >= 4 and folded[3] == "documents":
                documents_tail = "/".join(parts[4:])
                return f"Documents/{documents_tail}" if documents_tail else "Documents"
            return "a folder you named on this computer"
    return resolved.as_posix()


_WINDOWS_ILLEGAL_CHARS: Final[frozenset[str]] = frozenset('<>:"|?*')
_WINDOWS_RESERVED_STEMS: Final[frozenset[str]] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_WINDOWS_SYSTEM_ROOT_NAMES: Final[frozenset[str]] = frozenset(
    {"users", "windows", "program files", "program files (x86)", "programdata"}
)
_ONEDRIVE_ENV_VARS: Final[tuple[str, ...]] = (
    "OneDrive",
    "OneDriveCommercial",
    "OneDriveConsumer",
)


def _is_windows_drive_prefix(raw: str) -> bool:
    return len(raw) >= 2 and raw[0].isascii() and raw[0].isalpha() and raw[1] == ":"


def validate_windows_safe_segment(segment: str, *, reject_control_chars: bool = True) -> str:
    """Validate a single path segment for cross-platform Windows NTFS safety.

    Rejects empty/parent segments, colons/NTFS Alternate Data Streams, illegal
    Windows filename characters, NUL/CR/LF (and all ASCII control chars ``0x00``–``0x1F``
    unless ``reject_control_chars=False``), trailing dots or spaces, and DOS
    reserved device names (bare or with any extension).
    """
    if not isinstance(segment, str) or not segment:
        raise ValueError("Invalid empty path segment.")
    if segment in {".", ".."}:
        raise ValueError(f"Invalid path segment: {segment!r}")
    if "/" in segment or "\\" in segment:
        raise ValueError(f"Path segment cannot contain separators: {segment!r}")
    if any(
        (ord(ch) <= 0x1F if reject_control_chars else ch in ("\x00", "\n", "\r"))
        or ch in _WINDOWS_ILLEGAL_CHARS
        for ch in segment
    ):
        raise ValueError(f"Path segment contains characters not allowed on Windows: {segment!r}")
    if segment.endswith((".", " ")):
        raise ValueError(f"Path segment cannot end with a dot or space: {segment!r}")
    stem = segment.split(".", 1)[0].rstrip(" ").casefold()
    if stem in _WINDOWS_RESERVED_STEMS:
        raise ValueError(f"Path segment uses a reserved Windows device name: {segment!r}")
    return segment


def validate_windows_safe_relative_path(raw: str) -> tuple[str, ...]:
    """Validate a relative path against Windows-unsafe prefixes, ADS, chars, and device names."""
    if not isinstance(raw, str) or not raw:
        raise ValueError("Invalid empty path.")
    if any(ord(ch) <= 0x1F for ch in raw):
        raise ValueError("Path contains forbidden control characters.")
    if raw.startswith(("\\\\", "//")):
        raise ValueError("UNC paths are not allowed.")
    if _is_windows_drive_prefix(raw):
        raise ValueError("Drive-rooted or drive-relative paths are not allowed.")
    if raw.startswith(("/", "\\", "~")):
        raise ValueError("Absolute paths are not allowed.")
    normalized = raw.replace("\\", "/")
    parts: list[str] = []
    for raw_part in normalized.split("/"):
        if raw_part in {"", "."}:
            continue
        if raw_part == "..":
            raise ValueError("path escapes the essay folder")
        parts.append(validate_windows_safe_segment(raw_part))
    if not parts:
        raise ValueError("Invalid empty path.")
    return tuple(parts)


def onedrive_roots() -> tuple[Path, ...]:
    """Configured or standard OneDrive root folders under env vars or ``Path.home()``."""
    roots: list[Path] = []
    seen: set[str] = set()
    for var in _ONEDRIVE_ENV_VARS:
        raw = os.environ.get(var, "").strip()
        if not raw:
            continue
        cand = Path(raw)
        key = os.path.normcase(os.path.normpath(str(cand)))
        if key not in seen:
            seen.add(key)
            roots.append(cand)
    try:
        home = Path.home()
        if home.is_dir():
            for child in home.iterdir():
                if child.name.casefold().startswith("onedrive"):
                    key = os.path.normcase(os.path.normpath(str(child)))
                    if key not in seen:
                        seen.add(key)
                        roots.append(child)
    except (OSError, RuntimeError):
        pass
    return tuple(roots)


_BLOCKED_POSIX_SYSTEM_ROOT_PARTS: Final[tuple[tuple[str, ...], ...]] = tuple(
    tuple(part.casefold() for part in root.parts)
    for root in (
        PurePosixPath("/etc"),
        PurePosixPath("/private/etc"),
        PurePosixPath("/System"),
        PurePosixPath("/usr"),
        PurePosixPath("/bin"),
        PurePosixPath("/sbin"),
        PurePosixPath("/proc"),
        PurePosixPath("/sys"),
        PurePosixPath("/dev"),
    )
)
_BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES: Final[frozenset[str]] = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "system volume information",
        "$recycle.bin",
        "recovery",
    }
)


def _check_system_or_unc_candidate(candidate: Path) -> None:
    raw_text = str(candidate)
    stripped, is_device_unc = _strip_win_device_prefix(raw_text)
    has_device_prefix = stripped != raw_text
    raw_norm = raw_text.replace("\\", "/")
    stripped_norm = stripped.replace("\\", "/")
    if is_device_unc or stripped_norm.startswith("//"):
        raise ValueError("Cannot upload files from network UNC paths.")
    is_drive_path = (
        len(stripped) >= 3
        and stripped[0].isascii()
        and stripped[0].isalpha()
        and stripped[1:3] in {":\\", ":/"}
    )
    if has_device_prefix:
        if not is_drive_path:
            raise ValueError("Cannot upload files from Windows device paths.")
    elif raw_norm.startswith("//"):
        raise ValueError("Cannot upload files from network UNC paths.")
    if is_drive_path:
        win_path = PureWindowsPath(stripped.replace("/", "\\"))
        if win_path == win_path.parent:
            raise ValueError("Cannot upload files from a drive root.")
        if (
            len(win_path.parts) >= 2
            and win_path.parts[1].casefold() in _BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES
        ):
            raise ValueError("Cannot upload files from operating-system directories.")
    if stripped_norm.startswith("/") and not stripped_norm.startswith("//"):
        posix_folded = tuple(part.casefold() for part in PurePosixPath(stripped_norm).parts)
        for root_parts in _BLOCKED_POSIX_SYSTEM_ROOT_PARTS:
            if posix_folded[: len(root_parts)] == root_parts:
                raise ValueError("Cannot upload files from operating-system directories.")
    if not candidate.is_absolute():
        return
    folded_parts = tuple(part.casefold() for part in PurePosixPath(candidate.as_posix()).parts)
    for root_parts in _BLOCKED_POSIX_SYSTEM_ROOT_PARTS:
        if folded_parts[: len(root_parts)] == root_parts:
            raise ValueError("Cannot upload files from operating-system directories.")


def refuse_system_source_path(src: Path) -> None:
    """Reject uploads sourced from POSIX or Windows OS directories, drive roots, or UNC paths.

    Checks the raw lexical path first so UNC and OS-system paths are refused before
    any ``resolve()`` or ``lstat()`` call touches the filesystem or network.
    """
    _check_system_or_unc_candidate(src)
    try:
        resolved = src.resolve()
    except OSError:
        return
    _check_system_or_unc_candidate(resolved)


def _is_windows_roam_root(raw_text: str) -> bool:
    if not raw_text:
        return False
    stripped, is_device_unc = _strip_win_device_prefix(raw_text)
    if is_device_unc or stripped.startswith(("\\\\", "//")):
        win_path = PureWindowsPath(stripped.replace("/", "\\"))
        return win_path.drive.startswith("\\\\") and len(win_path.parts) <= 1
    if sys.platform == "win32" or (
        len(stripped) >= 3
        and stripped[0].isascii()
        and stripped[0].isalpha()
        and stripped[1:3] in {":\\", ":/"}
    ):
        win_path = PureWindowsPath(stripped.replace("/", "\\"))
        if win_path == win_path.parent:
            return True
        if len(win_path.parts) == 2 and win_path.parts[1].casefold() in _WINDOWS_SYSTEM_ROOT_NAMES:
            return True
    return False


def confine(base: Path, relative_name: str) -> Path:
    """Resolve relative_name inside base, or raise ValueError."""
    if not isinstance(relative_name, str) or not relative_name.strip():
        raise ValueError("missing file name")
    if any(ord(ch) <= 0x1F for ch in relative_name):
        raise ValueError("Path contains forbidden control characters.")
    raw_input = relative_name
    if raw_input.lstrip() != raw_input and raw_input.strip():
        raw_input = raw_input.lstrip()
    parts = validate_windows_safe_relative_path(raw_input)
    if any(part.startswith(".") for part in parts):
        raise ValueError("hidden or empty path parts are not allowed")
    base_resolved = base.resolve()
    target = base_resolved.joinpath(*parts).resolve()
    if not target.is_relative_to(base_resolved):
        raise ValueError("path escapes the essay folder")
    return target


def locator_target(essay_id: str, locator: str) -> tuple[str, Path | None]:
    """Return (kind, path) for a gathered locator.

    kind is upload, brief, or kb1-file. A KB1 note is the file on disk.
    Raises ValueError with a short reason.
    """
    if not isinstance(locator, str) or not locator.strip():
        raise ValueError("locator is required")
    raw = locator.strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("absolute locators are not allowed")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise ValueError("locator escapes the essay folder")
    lowered = raw.casefold()
    if "samples-study" in lowered or lowered.startswith("docs/"):
        raise ValueError("sample-reference")
    if len(parts) < 3 or parts[0] not in {"uploads", "Essay-writer", "kb1"}:
        raise ValueError(
            "locator must start with uploads/, Essay-writer/, or kb1/ for this essay id"
        )
    if parts[1] != module_code(essay_id):
        raise ValueError("cross-essay")
    if parts[0] == "uploads":
        return "upload", confine(uploads_dir(essay_id), "/".join(parts[2:]))
    if parts[0] == "kb1":
        relative_name = "/".join(parts[2:])
        if not relative_name:
            raise ValueError("KB1 locators name a note file for this essay")
        return "kb1-file", confine(kb1_module_dir(essay_id), relative_name)
    if len(parts) >= 4 and parts[2] == "kb1" and parts[-1].lower().endswith(".md"):
        return "kb1-file", confine(essay_dir(essay_id) / "kb1", "/".join(parts[3:]))
    filename = parts[-1].lower()
    if filename not in BRIEF_NAMES or len(parts) != 3:
        raise ValueError(
            "Essay-writer locators can only be the brief or a kb1 markdown note for this essay"
        )
    if parts[2] in {"state.json"}:
        raise ValueError("that file is not a source")
    return "brief", confine(essay_dir(essay_id), parts[2])


def is_roam_root(path: Path) -> bool:
    """True for home, whole Documents, a volume, a drive/system/OneDrive root, or Volumes.

    A file inside those trees is not a roam root. Searching the tree is.
    """
    raw_str = str(path)
    if _is_windows_roam_root(raw_str):
        return True
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        resolved = Path(path.expanduser())
    if resolved == resolved.parent or _is_windows_roam_root(str(resolved)):
        return True
    home = Path.home().resolve()
    if resolved == home or resolved == (home / "Documents").resolve():
        return True
    user_docs = user_documents_dir()
    if _same_path_norm(path, user_docs) or _same_path_norm(resolved, user_docs):
        return True
    if resolved.parent == home and resolved.name.casefold().startswith("onedrive"):
        return True
    resolved_norm = os.path.normcase(os.path.normpath(str(resolved)))
    for od_root in onedrive_roots():
        try:
            od_resolved = od_root.resolve()
        except OSError:
            od_resolved = od_root
        if resolved_norm == os.path.normcase(os.path.normpath(str(od_resolved))):
            return True
    posix_raw = raw_str.replace("\\", "/")
    if posix_raw.startswith("/") and not posix_raw.startswith("//"):
        posix_parts = tuple(part.casefold() for part in PurePosixPath(posix_raw).parts)
        if posix_parts == ("/",) or (len(posix_parts) in (2, 3) and posix_parts[1] == "volumes"):
            return True
    if resolved == Path("/Volumes").resolve() or resolved == Path("/").resolve():
        return True
    parts = resolved.parts
    return len(parts) == 3 and parts[1] == "Volumes"


OS_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
MAX_UPLOAD_FILE_BYTES: Final[int] = 50 * 1024 * 1024
_SEQUENCE_DB_NAME: Final[str] = "sequence.db"
_SENSITIVE_UPLOAD_SOURCE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "setup.json",
        "setup.secrets.json",
        "incident.jsonl",
        _SEQUENCE_DB_NAME,
        ".sequence.db.lock",
    }
)


def _first_symlink_ancestor(path: Path, *, stop_at: Path | None = None) -> Path | None:
    leaf = Path(path)
    cur = leaf
    platform_name: str = sys.platform
    while True:
        is_ancestor = cur != leaf
        is_posix_root_link = (
            platform_name != "win32"
            and cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in OS_ROOT_SYMLINK_NAMES
        )
        if is_link(cur) and not (is_posix_root_link or (is_ancestor and is_allowed_os_link(cur))):
            return cur
        if (stop_at is not None and cur == stop_at) or cur.parent == cur:
            break
        cur = cur.parent
    return None


def has_symlink_ancestor(path: Path) -> bool:
    """Return True when ``path`` or any ancestor is a symlink/junction (ignoring OS ancestor links)."""
    return _first_symlink_ancestor(path) is not None


def refuse_symlink_chain(path: Path, stop_at: Path) -> None:
    """Reject symlinks/junctions on ``path`` or any intermediate parent down to ``stop_at``."""
    bad = _first_symlink_ancestor(path, stop_at=stop_at)
    if bad is not None:
        raise OSError(f"{bad.name or str(bad)} cannot be a symlink.")


def refuse_absolute_symlink_chain(path: Path) -> None:
    """Reject symlinks/junctions on ``path`` or any ancestor (ignoring OS ancestor links)."""
    bad = _first_symlink_ancestor(path)
    if bad is not None:
        raise OSError(f"{bad.name or str(bad)} cannot be a symlink.")


def path_has_symlink_from(path: Path, root: Path) -> bool:
    """Return True when ``root``, ``path``, or any component beneath ``root`` is a symlink/junction."""
    if is_link(root) or is_link(path):
        return True
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    if ".." in rel.parts:
        return True
    cur = root
    return any(is_link(cur := cur / part) for part in rel.parts)


def validate_upload_source_path(
    src: Path,
    *,
    active_essay_id: str | None = None,
    active_module: str | None = None,
    max_bytes: int = MAX_UPLOAD_FILE_BYTES,
) -> Path:
    """Validate an uploaded or roll-forward source path against secrets, dotfiles, volumes, cross-essay reads, and size."""
    if refuse_internal_volume(src):
        raise ValueError("Files on protected volumes cannot be read here.")
    refuse_system_source_path(src)
    if is_link(src):
        raise OSError("Uploaded files cannot be symlinks.")
    refuse_absolute_symlink_chain(src)
    src_anchor = src.anchor
    # Keep non-NUL/CR/LF C0 checks scoped to win32 so macOS roll_forward previews can sanitize ugly host filenames.
    reject_ctrl = sys.platform == "win32"
    for part in src.parts[1:] if src_anchor else src.parts:
        if part in {"", "."}:
            continue
        validate_windows_safe_segment(part, reject_control_chars=reject_ctrl)
    try:
        resolved = src.resolve(strict=True)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ValueError("That file path is not valid.") from exc
    _check_system_or_unc_candidate(resolved)

    leaf_folded = resolved.name.strip().casefold()
    if (
        leaf_folded in _SENSITIVE_UPLOAD_SOURCE_NAMES
        or leaf_folded.startswith(f"{_SEQUENCE_DB_NAME}-")
        or resolved.name.startswith(".")
    ):
        raise ValueError("Internal setup, secret, or database files cannot be uploaded.")

    try:
        ew_home = (Path.home() / ".essay-writer").resolve()
        if resolved == ew_home or resolved.is_relative_to(ew_home):
            raise ValueError("Internal Essay Writer configuration files cannot be uploaded.")
    except OSError:
        pass

    ws_resolved = workspace_root().resolve()
    in_ws = resolved == ws_resolved or resolved.is_relative_to(ws_resolved)
    parts_to_check = resolved.relative_to(ws_resolved).parts if in_ws else resolved.parts
    if any(part.startswith(".") for part in parts_to_check if part not in {"", "."}):
        raise ValueError("Hidden files and dot-directories cannot be uploaded.")

    effective_mod = active_module
    if effective_mod is None and active_essay_id:
        try:
            effective_mod = module_code(active_essay_id)
        except ValueError:
            effective_mod = None

    # Block cross-essay reads inside Essay-writer/ and uploads/
    essays_root = (ws_resolved / SETUP_DIRNAME).resolve()
    if resolved.is_relative_to(essays_root):
        rel_parts = resolved.relative_to(essays_root).parts
        if rel_parts:
            target_mod = rel_parts[0]
            if effective_mod and target_mod != effective_mod:
                raise ValueError("Files from another essay project cannot be uploaded here.")
            if active_essay_id and len(rel_parts) >= 3 and rel_parts[1] == "versions":
                active_dir = work_dir(active_essay_id).resolve()
                if not resolved.is_relative_to(active_dir):
                    raise ValueError("Files from another essay version cannot be uploaded here.")

    uploads_root_resolved = (ws_resolved / "uploads").resolve()
    if resolved.is_relative_to(uploads_root_resolved):
        rel_up = resolved.relative_to(uploads_root_resolved).parts
        if rel_up and effective_mod and rel_up[0] != effective_mod:
            raise ValueError("Files from another module's uploads folder cannot be uploaded here.")

    st = src.lstat()
    if stat.S_ISLNK(st.st_mode):
        raise OSError("Uploaded files cannot be symlinks.")
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(src)
    if st.st_size > max_bytes:
        raise ValueError(
            f"That file is too large to upload (maximum {max_bytes // (1024 * 1024)} MB)."
        )
    return src


def _relative_upload_parts(raw: str, *, error_message: str) -> tuple[str, tuple[str, ...]]:
    normalized = raw.replace("\\", "/")
    if not normalized.strip():
        raise ValueError(error_message)
    parts = validate_windows_safe_relative_path(raw)
    if not parts:
        raise ValueError(error_message)
    return normalized, parts


def resolve_upload_source_path(
    *,
    source_path: str | None = None,
    name: str | None = None,
    active_essay_id: str | None = None,
    active_module: str | None = None,
    allowed_suffixes: Collection[str] | None = None,
    invalid_suffix_message: str | None = None,
    missing_source_message: str = "Please provide the file name or source path to add.",
    max_bytes: int = MAX_UPLOAD_FILE_BYTES,
) -> Path:
    """Resolve and validate an upload or roll-forward source path with strict confinement and symlink checks."""
    source_raw = (
        source_path.strip() if isinstance(source_path, str) and source_path.strip() else None
    )
    name_raw = name.strip() if isinstance(name, str) and name.strip() else None
    if not source_raw and not name_raw:
        raise ValueError(missing_source_message)

    src: Path
    if source_raw is not None:
        if "\x00" in source_raw or "\n" in source_raw or "\r" in source_raw:
            raise ValueError("That file path is not valid.")
        norm_source = source_raw.replace("\\", "/")
        if any(part == ".." for part in norm_source.split("/")):
            raise ValueError("File paths cannot climb out of their folder.")
        raw_path = Path(norm_source).expanduser()
        if raw_path.is_absolute():
            refuse_absolute_symlink_chain(raw_path)
            src = raw_path
        else:
            norm_rel, rel_parts = _relative_upload_parts(
                norm_source, error_message="That file path is not valid."
            )
            loose_root = unassigned_dir()
            ws_root = workspace_root()
            if is_link(loose_root) or is_link(ws_root):
                raise OSError("The uploads folder cannot be a symlink.")
            refuse_absolute_symlink_chain(loose_root)
            refuse_absolute_symlink_chain(ws_root)
            raw_loose = loose_root.joinpath(*rel_parts)
            if (
                raw_loose.exists()
                or is_link(raw_loose)
                or _first_symlink_ancestor(raw_loose, stop_at=loose_root) is not None
            ):
                refuse_symlink_chain(raw_loose, loose_root)
                src = confine(loose_root, norm_rel)
            else:
                raw_ws = ws_root.joinpath(*rel_parts)
                refuse_symlink_chain(raw_ws, ws_root)
                src = confine(ws_root, norm_rel)
    elif name_raw is not None:
        if "\x00" in name_raw or "\n" in name_raw or "\r" in name_raw:
            raise ValueError("That file name is not valid.")
        norm_name, name_parts = _relative_upload_parts(
            name_raw, error_message="That file name is not valid."
        )
        loose_root = unassigned_dir()
        if is_link(loose_root):
            raise OSError("The loose uploads folder cannot be a symlink.")
        refuse_absolute_symlink_chain(loose_root)
        raw_loose = loose_root.joinpath(*name_parts)
        refuse_symlink_chain(raw_loose, loose_root)
        src = confine(loose_root, norm_name)
    else:
        raise ValueError(missing_source_message)

    if is_link(src):
        raise OSError("Uploaded files cannot be symlinks.")
    if allowed_suffixes is not None:
        folded_allowed = {suffix.lower() for suffix in allowed_suffixes}
        if src.suffix.lower() not in folded_allowed:
            raise ValueError(
                invalid_suffix_message
                or f"Only files ending in {', '.join(sorted(folded_allowed))} are supported."
            )
    return validate_upload_source_path(
        src,
        active_essay_id=active_essay_id,
        active_module=active_module,
        max_bytes=max_bytes,
    )
