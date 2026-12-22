"""Human-only, server-enforced Move to Trash / Recycle Bin backend for archived essays.

Strictly stays inside the ``engine/`` compartment with zero MCP, ``ctypes``, or
direct ``sqlite3`` imports. Every database inspection goes through
``SequenceStore.open_readonly`` wrapped in ``store.sequence_db.run_readonly_safe``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.diagnostics.incident import note
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.workspace.durable import RepoSaveRefused, is_link, refuse_repo_write
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    SETUP_DIRNAME,
    essay_dir,
    has_symlink_ancestor,
    is_archived,
    last_saved_path,
    read_last_saved,
    refuse_absolute_symlink_chain,
    sequence_dir,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.vnext_projects import parse_sequence_id

TrashScope = Literal["module", "version"]

DIALOG_TIMEOUT_SECONDS: Final[int] = 120
TRASH_TIMEOUT_SECONDS: Final[int] = 30
COOLDOWN_SECONDS: Final[float] = 10.0
MAX_TITLE_CHARS: Final[int] = 120

DEFAULT_WINDOWS_SYSTEM_ROOT: Final[str] = r"C:\Windows"
MAC_OSASCRIPT_PATH: Final[str] = "/usr/bin/osascript"
JSON_START_MARKER: Final[str] = "<<<EW_TRASH_JSON_START>>>"
JSON_END_MARKER: Final[str] = "<<<EW_TRASH_JSON_END>>>"

_HEX64_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)

_CONFIRM_LOCK = threading.Lock()
_COOLDOWN_STATE_LOCK = threading.Lock()
_LAST_DISMISS_MONOTONIC: float | None = None

_MAC_CONFIRM_APPLESCRIPT: Final[str] = """\
on run argv
    set dlgTitle to item 1 of argv
    set dlgMsg to item 2 of argv
    set reply to display dialog dlgMsg with title dlgTitle buttons {"Cancel", "Move to Trash"} default button "Cancel" cancel button "Cancel" with icon caution
    return button returned of reply
end run
"""

_MAC_TRASH_JXA: Final[str] = """\
function run(argv) {
    ObjC.import('Foundation');
    var path = argv[0];
    var fm = $.NSFileManager.defaultManager;
    var url = $.NSURL.fileURLWithPath(path);
    var err = Ref();
    var ok = fm.trashItemAtURLResultingItemURLError(url, null, err);
    if (!ok) {
        var msg = err[0] ? ObjC.unwrap(err[0].localizedDescription) : 'Move to Trash failed.';
        throw new Error(msg);
    }
    return 'ok';
}
"""

_WIN_PS_PREAMBLE: Final[str] = f"""\
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {{
    Write-Output ('{JSON_START_MARKER}' + '{{"status":"error","code":"constrained_language"}}' + '{JSON_END_MARKER}')
    exit 0
}}
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$__ewStart = '{JSON_START_MARKER}'
$__ewEnd = '{JSON_END_MARKER}'
function Emit-EwJson($Payload) {{
    $json = $Payload | ConvertTo-Json -Compress -Depth 4
    [Console]::Out.Write($__ewStart + $json + $__ewEnd)
}}
"""

_WIN_CONFIRM_SCRIPT: Final[str] = (
    _WIN_PS_PREAMBLE
    + """\
if (-not [Environment]::UserInteractive) {
    Emit-EwJson @{ status = 'error'; code = 'non_interactive' }
    exit 0
}
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
} catch {
    Emit-EwJson @{ status = 'error'; code = 'winforms_unavailable' }
    exit 0
}
$dlgTitle = [string]$env:EW_TRASH_TITLE
$dlgMsg = [string]$env:EW_TRASH_MESSAGE
if ([string]::IsNullOrWhiteSpace($dlgTitle) -or [string]::IsNullOrWhiteSpace($dlgMsg)) {
    Emit-EwJson @{ status = 'error'; code = 'missing_prompt' }
    exit 0
}
$form = New-Object System.Windows.Forms.Form
$form.Text = $dlgTitle
$form.Font = New-Object System.Drawing.Font('Segoe UI', [float]9.5)
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
$form.AutoScaleDimensions = New-Object System.Drawing.SizeF(96, 96)
$form.ClientSize = New-Object System.Drawing.Size(480, 190)
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.ShowInTaskbar = $true
$form.TopMost = $true
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen

$label = New-Object System.Windows.Forms.Label
$label.Location = New-Object System.Drawing.Point(16, 16)
$label.Size = New-Object System.Drawing.Size(448, 114)
$label.Text = $dlgMsg
$form.Controls.Add($label)

$cancelBtn = New-Object System.Windows.Forms.Button
$cancelBtn.Text = 'Cancel'
$cancelBtn.Location = New-Object System.Drawing.Point(380, 144)
$cancelBtn.Size = New-Object System.Drawing.Size(84, 30)
$cancelBtn.TabIndex = 0
$form.Controls.Add($cancelBtn)

$confirmBtn = New-Object System.Windows.Forms.Button
$confirmBtn.Text = 'Move to Recycle Bin'
$confirmBtn.Location = New-Object System.Drawing.Point(226, 144)
$confirmBtn.Size = New-Object System.Drawing.Size(148, 30)
$confirmBtn.TabIndex = 1
$form.Controls.Add($confirmBtn)

# Both Enter (AcceptButton) and Esc (CancelButton) cancel safely so a human must click explicitly.
$form.AcceptButton = $cancelBtn
$form.CancelButton = $cancelBtn

$form.Tag = [ordered]@{
    Result = [ordered]@{ status = 'canceled' }
}

$confirmBtn.Add_Click({
    param($s, $e)
    $f = $s.FindForm()
    $f.Tag.Result = [ordered]@{ status = 'confirmed' }
    $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $f.Close()
})
$cancelBtn.Add_Click({
    param($s, $e)
    $f = $s.FindForm()
    $f.Tag.Result = [ordered]@{ status = 'canceled' }
    $f.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $f.Close()
})
$form.Add_Shown({
    param($s, $e)
    $s.Activate()
    $cancelBtn.Focus() | Out-Null
})
try {
    $form.ShowDialog() | Out-Null
    Emit-EwJson $form.Tag.Result
} finally {
    $form.Dispose()
}
"""
)

_WIN_TRASH_SCRIPT: Final[str] = (
    _WIN_PS_PREAMBLE
    + """\
$target = [string]$env:EW_TRASH_TARGET
if ([string]::IsNullOrWhiteSpace($target)) {
    Emit-EwJson @{ status = 'error'; code = 'missing_target' }
    exit 1
}
try {
    $root = [System.IO.Path]::GetPathRoot($target)
    if ([string]::IsNullOrWhiteSpace($root) -or $root.StartsWith('\\')) {
        Emit-EwJson @{ status = 'error'; code = 'non_fixed_drive' }
        exit 1
    }
    $drive = [System.IO.DriveInfo]::new($root)
    if ($drive.DriveType -ne [System.IO.DriveType]::Fixed) {
        Emit-EwJson @{ status = 'error'; code = 'non_fixed_drive' }
        exit 1
    }
    Add-Type -AssemblyName Microsoft.VisualBasic
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($target, 'AllDialogs', 'SendToRecycleBin')
    Emit-EwJson @{ status = 'ok' }
} catch {
    Emit-EwJson @{ status = 'error'; code = 'trash_failed' }
    exit 1
}
"""
)


class ArchivedTrashError(Exception):
    """Structured error raised when an archived-essay trash request is refused."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        next_step: str = "",
        essay_id: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.essay_id = essay_id
        self.data: dict[str, Any] = dict(data) if data is not None else {}


@dataclass(frozen=True)
class ArchivedTrashPlan:
    """Validated plan for moving an archived essay version or sole-version module to Trash."""

    essay_id: str
    module: str
    seq_num: int
    scope: TrashScope
    target_path: Path
    title: str
    version_archived: bool
    module_archived: bool
    sibling_versions: tuple[int, ...]
    state_sha256: str


def desktop_trash_supported(platform: str | None = None) -> bool:
    """Return True only on platforms with a native reversible Trash / Recycle Bin dialog."""
    resolved = sys.platform if platform is None else platform
    return resolved in {"darwin", "win32"}


def sanitize_dialog_title(raw: str) -> str:
    """Strip control/bidi characters, collapse whitespace, and clamp essay titles for dialogs."""
    cleaned_chars: list[str] = []
    for ch in raw:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split()).strip()
    if len(collapsed) > MAX_TITLE_CHARS:
        return f"{collapsed[: MAX_TITLE_CHARS - 1]}…"
    return collapsed


def _validate_sha256(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if _HEX64_RE.fullmatch(cleaned) is None:
        return None
    return cleaned.lower()


def _parse_canonical_version_dir(name: str) -> int | None:
    if not name or not name.isascii() or not name.isdigit() or name.startswith("0"):
        return None
    num = int(name)
    return num if num >= 1 else None


def _check_no_symlink_and_confined(
    path: Path,
    *,
    essay_root: Path,
    essay_id: str,
    allow_equal_root: bool = False,
) -> None:
    if is_link(path):
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove {essay_id} because a path in this essay folder is a symbolic link.",
            next_step="Remove the symbolic link in Finder or File Explorer and try again.",
            essay_id=essay_id,
        )
    try:
        refuse_absolute_symlink_chain(path)
    except OSError as exc:
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove {essay_id} because a path in this essay folder is a symbolic link.",
            next_step="Remove the symbolic link in Finder or File Explorer and try again.",
            essay_id=essay_id,
        ) from exc
    try:
        resolved_root = essay_root.resolve()
        resolved_target = path.resolve(strict=False)
    except OSError as exc:
        raise ArchivedTrashError(
            "symlink-refused",
            f"Could not verify the folder location for {essay_id}.",
            next_step="Check folder permissions and try again.",
            essay_id=essay_id,
        ) from exc
    if not resolved_target.is_relative_to(resolved_root):
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove {essay_id} because its folder escapes the Essay Writer workspace.",
            next_step="Check your workspace folder in Finder or File Explorer.",
            essay_id=essay_id,
        )
    if not allow_equal_root and resolved_target == resolved_root:
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove the workspace root folder for {essay_id}.",
            next_step="Refresh the Companion UI and select a saved essay version.",
            essay_id=essay_id,
        )


def compute_archived_trash_plan(essay_id: str) -> ArchivedTrashPlan:
    """Validate and compute the reversible Trash plan for an archived essay version."""
    if not isinstance(essay_id, str) or any(
        ch in essay_id for ch in ("\x00", "\n", "\r", "/", "\\")
    ):
        raise ArchivedTrashError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            next_step="Refresh the Companion UI and select a saved essay version.",
            essay_id=None,
        )
    cleaned_id = essay_id.strip()
    parsed = parse_sequence_id(cleaned_id)
    if parsed is None:
        raise ArchivedTrashError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            next_step="Refresh the Companion UI and select a saved essay version.",
            essay_id=None,
        )
    module, seq_num = parsed
    canonical_id = f"{module}-{seq_num}"

    ws_root = workspace_root()
    essay_root = ws_root / SETUP_DIRNAME
    mod_dir = essay_dir(module)
    versions_dir = mod_dir / "versions"
    seq_dir = sequence_dir(module, seq_num)
    db_file = seq_dir / SEQUENCE_DB_NAME

    try:
        refuse_repo_write(mod_dir)
    except RepoSaveRefused as exc:
        raise ArchivedTrashError(
            "repo-write-refused",
            "The code checkout is not a student save.",
            next_step="Switch to your normal Essay Writer workspace and try again.",
            essay_id=canonical_id,
        ) from exc

    _check_no_symlink_and_confined(
        essay_root, essay_root=essay_root, essay_id=canonical_id, allow_equal_root=True
    )
    if not essay_root.is_dir():
        raise ArchivedTrashError(
            "not-found",
            f"No saved essay folder was found for {canonical_id}.",
            next_step="Refresh the Companion UI to see your current essays.",
            essay_id=canonical_id,
        )

    for candidate in (mod_dir, versions_dir, seq_dir, db_file):
        _check_no_symlink_and_confined(candidate, essay_root=essay_root, essay_id=canonical_id)

    if not mod_dir.is_dir() or not versions_dir.is_dir() or not seq_dir.is_dir():
        raise ArchivedTrashError(
            "not-found",
            f"No saved essay folder was found for {canonical_id}.",
            next_step="Refresh the Companion UI to see your current essays.",
            essay_id=canonical_id,
        )
    try:
        db_stat = db_file.lstat()
    except OSError as exc:
        raise ArchivedTrashError(
            "not-found",
            f"No saved essay database was found for {canonical_id}.",
            next_step="Refresh the Companion UI to see your current essays.",
            essay_id=canonical_id,
        ) from exc
    if stat.S_ISLNK(db_stat.st_mode) or not stat.S_ISREG(db_stat.st_mode):
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove {canonical_id} because its saved database is not a regular file.",
            next_step="Check this essay folder in Finder or File Explorer and try again.",
            essay_id=canonical_id,
        )

    archived_marker = mod_dir / ARCHIVED_NAME
    if is_link(archived_marker):
        raise ArchivedTrashError(
            "symlink-refused",
            f"Refusing to remove {canonical_id} because its archive marker is a symbolic link.",
            next_step="Remove the symbolic link in Finder or File Explorer and try again.",
            essay_id=canonical_id,
        )
    module_archived = is_archived(module, folder=mod_dir)

    ro_store = SequenceStore.open_readonly(canonical_id, db_path=db_file)

    def _read_meta() -> tuple[bool, dict[str, Any], str, str]:
        with ro_store._readonly_snapshot():
            v_arch = ro_store.is_version_archived()
            arch_info = ro_store.version_archived_info()
            contract = ro_store.load_contract()
            latest_ms = ro_store.load_latest_manuscript()
            raw_title = ""
            latest_sha = ""
            if latest_ms is not None:
                latest_sha = latest_ms.ir_sha256 or ""
                raw_title = latest_ms.title or ""
            if not raw_title.strip() and contract is not None:
                raw_title = contract.question or ""
            return bool(v_arch), dict(arch_info), raw_title, latest_sha

    try:
        version_archived, archived_info, raw_title, latest_ir_sha256 = run_readonly_safe(_read_meta)
    except (OSError, ValueError) as exc:
        raise ArchivedTrashError(
            "io-error",
            f"Could not read saved data for {canonical_id}.",
            next_step="Refresh the Companion UI and try again.",
            essay_id=canonical_id,
        ) from exc

    if not (version_archived or module_archived):
        note(
            "not-archived",
            severity="info",
            disposition="refuse",
            tool="essay_ui_delete_archived",
            step="trash",
            sequence=canonical_id,
        )
        raise ArchivedTrashError(
            "not-archived",
            f"{canonical_id} is still active and cannot be moved to Trash from the Companion UI.",
            next_step="Archive this essay first if you want to remove it.",
            essay_id=canonical_id,
        )

    try:
        version_children = sorted(versions_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise ArchivedTrashError(
            "io-error",
            f"Could not inspect saved versions for {module}.",
            next_step="Check folder permissions and try again.",
            essay_id=canonical_id,
        ) from exc

    found_versions: list[int] = []
    has_other_version_dirs = False
    for child in version_children:
        if is_link(child):
            raise ArchivedTrashError(
                "symlink-refused",
                f"Refusing to remove {canonical_id} because its versions folder contains a symbolic link.",
                next_step="Remove the symbolic link in Finder or File Explorer and try again.",
                essay_id=canonical_id,
            )
        if not child.is_dir():
            continue
        ver_num = _parse_canonical_version_dir(child.name)
        if ver_num is not None:
            found_versions.append(ver_num)
        elif child.name != str(seq_num):
            has_other_version_dirs = True
    sibling_versions = tuple(sorted(set(found_versions)))
    if seq_num not in sibling_versions:
        raise ArchivedTrashError(
            "not-found",
            f"No saved essay folder was found for {canonical_id}.",
            next_step="Refresh the Companion UI to see your current essays.",
            essay_id=canonical_id,
        )

    scope: TrashScope = (
        "module" if (sibling_versions == (seq_num,) and not has_other_version_dirs) else "version"
    )
    target_path = mod_dir if scope == "module" else seq_dir
    clean_title = sanitize_dialog_title(raw_title)

    state_doc = {
        "essay_id": canonical_id,
        "module": module,
        "scope": scope,
        "version_archived": bool(version_archived),
        "module_archived": bool(module_archived),
        "sibling_versions": list(sibling_versions),
        "has_other_version_dirs": has_other_version_dirs,
        "db_stat": {
            "size": int(db_stat.st_size),
            "mtime_ns": int(db_stat.st_mtime_ns),
        },
        "latest_ir_sha256": latest_ir_sha256,
        "archived_at": str(archived_info.get("archived_at") or ""),
    }
    canonical_json = json.dumps(state_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    state_sha256 = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()

    return ArchivedTrashPlan(
        essay_id=canonical_id,
        module=module,
        seq_num=seq_num,
        scope=scope,
        target_path=target_path,
        title=clean_title,
        version_archived=version_archived,
        module_archived=module_archived,
        sibling_versions=sibling_versions,
        state_sha256=state_sha256,
    )


def _format_dialog_copy(plan: ArchivedTrashPlan, *, platform: str) -> tuple[str, str]:
    trash_label = "Recycle Bin" if platform == "win32" else "Trash"
    dlg_title = f"Move Archived Essay to {trash_label}?"
    title_suffix = f" ({plan.title})" if plan.title else ""
    if plan.scope == "module":
        dlg_message = (
            f"Move {plan.essay_id}{title_suffix} and its module folder to the {trash_label}?\n\n"
            f"You can restore it from the {trash_label} later. "
            "Any Word files copied to your Documents folder will not be touched."
        )
    else:
        dlg_message = (
            f"Move version {plan.essay_id}{title_suffix} to the {trash_label}?\n\n"
            f"Other saved versions in {plan.module} will stay untouched. "
            f"You can restore this version from the {trash_label} later. "
            "Any Word files copied to your Documents folder will not be touched."
        )
    return dlg_title, dlg_message


def _resolve_windows_powershell_exe(environ: Mapping[str, str] | None = None) -> Path:
    source = os.environ if environ is None else environ
    raw_root = ""
    for key, value in source.items():
        if key.casefold() == "systemroot" and value.strip():
            raw_root = value.strip()
            break
    if raw_root:
        if raw_root.startswith(("\\\\", "//")):
            raise OSError("Windows PowerShell path is unsafe.")
        if ".." in raw_root.replace("\\", "/").split("/"):
            raise OSError("Windows PowerShell path is unsafe.")
        root_path = Path(raw_root)
        if not root_path.is_absolute() or ".." in root_path.parts:
            raise OSError("Windows PowerShell path is unsafe.")
    else:
        root_path = Path(DEFAULT_WINDOWS_SYSTEM_ROOT)
    ps_exe = root_path / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if sys.platform == "win32":
        cur = ps_exe
        while True:
            if is_link(cur):
                raise OSError("Windows PowerShell path is unsafe.")
            if cur.parent == cur:
                break
            cur = cur.parent
    elif is_link(ps_exe) or has_symlink_ancestor(ps_exe):
        raise OSError("Windows PowerShell path is unsafe.")
    st = ps_exe.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise OSError("Windows PowerShell path is unsafe.")
    return ps_exe


def _build_windows_child_env(
    extra: Mapping[str, str],
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    source = os.environ if environ is None else environ
    blocked = {"psmodulepath", *(key.casefold() for key in extra)}
    env = {k: v for k, v in source.items() if k.casefold() not in blocked}
    env.update(extra)
    return env


def _encode_powershell_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _build_powershell_argv(ps_exe: Path | str, script: str) -> list[str]:
    return [
        str(ps_exe),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-STA",
        "-EncodedCommand",
        _encode_powershell_command(script),
    ]


def _parse_framed_json(raw_stdout: str | None) -> tuple[str, dict[str, Any] | None]:
    text = raw_stdout if isinstance(raw_stdout, str) else ""
    if text.count(JSON_START_MARKER) != 1 or text.count(JSON_END_MARKER) != 1:
        return "error", None
    start_idx = text.find(JSON_START_MARKER)
    end_idx = text.find(JSON_END_MARKER)
    if end_idx <= start_idx:
        return "error", None
    if text[:start_idx].strip() or text[end_idx + len(JSON_END_MARKER) :].strip():
        return "error", None
    inner = text[start_idx + len(JSON_START_MARKER) : end_idx]
    try:
        parsed = json.loads(inner)
    except (json.JSONDecodeError, ValueError):
        return "error", None
    if not isinstance(parsed, dict):
        return "error", None
    status = parsed.get("status")
    if not isinstance(status, str):
        return "error", None
    return status, parsed


def _run_mac_confirm(
    plan: ArchivedTrashPlan,
    runner: Callable[..., Any],
) -> Literal["confirmed", "canceled", "timeout", "unavailable"]:
    dlg_title, dlg_message = _format_dialog_copy(plan, platform="darwin")
    argv = [MAC_OSASCRIPT_PATH, "-", dlg_title, dlg_message]
    try:
        completed = runner(
            argv,
            input=_MAC_CONFIRM_APPLESCRIPT,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=DIALOG_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except (FileNotFoundError, OSError):
        return "unavailable"

    returncode = getattr(completed, "returncode", 1)
    stdout = getattr(completed, "stdout", "") or ""
    stderr = getattr(completed, "stderr", "") or ""
    if returncode == 0 and stdout.strip() == "Move to Trash":
        return "confirmed"
    if "-128" in stderr:
        return "canceled"
    return "unavailable"


def _run_win_confirm(
    plan: ArchivedTrashPlan,
    runner: Callable[..., Any],
) -> Literal["confirmed", "canceled", "timeout", "unavailable"]:
    try:
        ps_exe = _resolve_windows_powershell_exe()
    except OSError:
        return "unavailable"
    dlg_title, dlg_message = _format_dialog_copy(plan, platform="win32")
    argv = _build_powershell_argv(ps_exe, _WIN_CONFIRM_SCRIPT)
    env = _build_windows_child_env({"EW_TRASH_TITLE": dlg_title, "EW_TRASH_MESSAGE": dlg_message})
    try:
        completed = runner(
            argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=DIALOG_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=env,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except (FileNotFoundError, OSError):
        return "unavailable"

    returncode = getattr(completed, "returncode", 1)
    stdout = getattr(completed, "stdout", "") or ""
    if returncode != 0:
        return "unavailable"
    status, _payload = _parse_framed_json(stdout)
    if status == "confirmed":
        return "confirmed"
    if status == "canceled":
        return "canceled"
    return "unavailable"


def _run_mac_trash(target_path: Path, runner: Callable[..., Any]) -> bool:
    argv = [MAC_OSASCRIPT_PATH, "-l", "JavaScript", "-", str(target_path)]
    try:
        completed = runner(
            argv,
            input=_MAC_TRASH_JXA,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=TRASH_TIMEOUT_SECONDS,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False
    return getattr(completed, "returncode", 1) == 0


def _run_win_trash(target_path: Path, runner: Callable[..., Any]) -> tuple[bool, str | None]:
    try:
        ps_exe = _resolve_windows_powershell_exe()
    except OSError:
        return False, None
    argv = _build_powershell_argv(ps_exe, _WIN_TRASH_SCRIPT)
    env = _build_windows_child_env({"EW_TRASH_TARGET": str(target_path)})
    try:
        completed = runner(
            argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=TRASH_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=env,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False, None
    status, payload = _parse_framed_json(getattr(completed, "stdout", "") or "")
    if getattr(completed, "returncode", 1) != 0:
        err_code = payload.get("code") if isinstance(payload, dict) else None
        return False, err_code if isinstance(err_code, str) else None
    return status == "ok", None


def _record_dismiss_time(now_fn: Callable[[], float]) -> None:
    global _LAST_DISMISS_MONOTONIC
    with _COOLDOWN_STATE_LOCK:
        _LAST_DISMISS_MONOTONIC = now_fn()


def _check_cooldown(now_fn: Callable[[], float], *, essay_id: str) -> None:
    with _COOLDOWN_STATE_LOCK:
        last = _LAST_DISMISS_MONOTONIC
    if last is None:
        return
    elapsed = now_fn() - last
    if 0 <= elapsed < COOLDOWN_SECONDS:
        remaining = max(1, int(COOLDOWN_SECONDS - elapsed + 0.999))
        note(
            "delete-confirmation-cooldown",
            severity="info",
            disposition="refuse",
            tool="essay_ui_delete_archived",
            step="trash",
            sequence=essay_id,
        )
        raise ArchivedTrashError(
            "delete-confirmation-cooldown",
            f"Please wait {remaining} second(s) before trying to remove another archived essay.",
            next_step="Wait a few seconds, then click Move to Trash again if you still want to remove it.",
            essay_id=essay_id,
            data={"retry_after_seconds": remaining},
        )


def _trash_unavailable_error(essay_id: str, *, message: str | None = None) -> ArchivedTrashError:
    note(
        "desktop-confirmation-unavailable",
        severity="info",
        disposition="refuse",
        tool="essay_ui_delete_archived",
        step="trash",
        sequence=essay_id,
    )
    return ArchivedTrashError(
        "desktop-confirmation-unavailable",
        message
        or "A native confirmation dialog is not available on this computer, so nothing was removed.",
        next_step="Remove the archived essay folder manually in Finder or File Explorer if you want it gone.",
        essay_id=essay_id,
    )


def _stale_state_error(essay_id: str) -> ArchivedTrashError:
    note(
        "stale-trash-state",
        severity="info",
        disposition="refuse",
        tool="essay_ui_delete_archived",
        step="trash",
        sequence=essay_id,
    )
    return ArchivedTrashError(
        "stale-trash-state",
        f"Saved data for {essay_id} changed before it could be moved to Trash, so nothing was removed.",
        next_step="Refresh the Companion UI and review the essay before trying again.",
        essay_id=essay_id,
    )


def trash_archived_essay(
    *,
    essay_id: str,
    expected_state_sha256: str,
    confirm_runner: Callable[..., Any] | None = None,
    trash_runner: Callable[..., Any] | None = None,
    platform: str | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Confirm out-of-band with a human and move an archived essay to OS Trash / Recycle Bin."""
    expected_norm = _validate_sha256(expected_state_sha256)
    if expected_norm is None:
        raise ArchivedTrashError(
            "invalid-input",
            "The confirmation fingerprint was missing or invalid.",
            next_step="Refresh the Companion UI and try again.",
            essay_id=essay_id if isinstance(essay_id, str) else None,
        )

    plat = sys.platform if platform is None else platform
    if not desktop_trash_supported(plat):
        raise _trash_unavailable_error(essay_id if isinstance(essay_id, str) else "")

    now_fn = time.monotonic if monotonic_fn is None else monotonic_fn
    c_runner = subprocess.run if confirm_runner is None else confirm_runner
    t_runner = subprocess.run if trash_runner is None else trash_runner

    if not _CONFIRM_LOCK.acquire(blocking=False):
        note(
            "delete-confirmation-in-progress",
            severity="info",
            disposition="refuse",
            tool="essay_ui_delete_archived",
            step="trash",
            sequence=essay_id if isinstance(essay_id, str) else "",
        )
        raise ArchivedTrashError(
            "delete-confirmation-in-progress",
            "Another remove confirmation dialog is already open.",
            next_step="Finish or cancel the open confirmation dialog first.",
            essay_id=essay_id if isinstance(essay_id, str) else None,
        )

    try:
        _check_cooldown(now_fn, essay_id=essay_id if isinstance(essay_id, str) else "")
        plan = compute_archived_trash_plan(essay_id)
        if not hmac.compare_digest(plan.state_sha256, expected_norm):
            raise _stale_state_error(plan.essay_id)

        if plat == "darwin":
            outcome = _run_mac_confirm(plan, c_runner)
        else:
            outcome = _run_win_confirm(plan, c_runner)

        if outcome == "canceled":
            _record_dismiss_time(now_fn)
            trash_label = "Recycle Bin" if plat == "win32" else "Trash"
            return {
                "trashed": False,
                "canceled": True,
                "scope": plan.scope,
                "module": plan.module,
                "essay_id": plan.essay_id,
                "summary": f"Canceled. {plan.essay_id} was kept and not moved to the {trash_label}.",
                "next_step": "Nothing was changed.",
            }
        if outcome == "timeout":
            _record_dismiss_time(now_fn)
            raise _trash_unavailable_error(
                plan.essay_id,
                message="The confirmation dialog timed out, so nothing was removed.",
            )
        if outcome != "confirmed":
            raise _trash_unavailable_error(plan.essay_id)

        # TOCTOU re-check immediately after human confirmation.
        refreshed = compute_archived_trash_plan(plan.essay_id)
        if (
            not hmac.compare_digest(refreshed.state_sha256, expected_norm)
            or refreshed.target_path != plan.target_path
            or refreshed.scope != plan.scope
        ):
            raise _stale_state_error(plan.essay_id)

        essay_root = workspace_root() / SETUP_DIRNAME
        _check_no_symlink_and_confined(
            refreshed.target_path, essay_root=essay_root, essay_id=refreshed.essay_id
        )
        try:
            refuse_repo_write(refreshed.target_path)
        except RepoSaveRefused as exc:
            raise ArchivedTrashError(
                "repo-write-refused",
                "The code checkout is not a student save.",
                next_step="Switch to your normal Essay Writer workspace and try again.",
                essay_id=refreshed.essay_id,
            ) from exc

        ls_path_pre = last_saved_path(refreshed.module)
        prior_last_saved = (
            read_last_saved(refreshed.module)
            if refreshed.scope == "version" and not is_link(ls_path_pre)
            else None
        )

        win_err_code: str | None = None
        if plat == "darwin":
            ok = _run_mac_trash(refreshed.target_path, t_runner)
        else:
            ok, win_err_code = _run_win_trash(refreshed.target_path, t_runner)

        trash_label = "Recycle Bin" if plat == "win32" else "Trash"
        if not ok or refreshed.target_path.exists() or is_link(refreshed.target_path):
            if win_err_code == "non_fixed_drive":
                raise ArchivedTrashError(
                    "io-error",
                    (
                        f"{refreshed.essay_id} is on a removable or network drive where Windows "
                        "cannot guarantee a reversible Recycle Bin move, so nothing was removed."
                    ),
                    next_step="Remove the archived essay folder manually in File Explorer if you want it gone.",
                    essay_id=refreshed.essay_id,
                )
            raise ArchivedTrashError(
                "io-error",
                f"Could not move {refreshed.essay_id} to the {trash_label}.",
                next_step=(
                    "Close any files open in this essay folder and try again, "
                    "or remove it manually in Finder or File Explorer."
                ),
                essay_id=refreshed.essay_id,
            )

        if refreshed.scope == "version" and prior_last_saved == refreshed.seq_num:
            remaining = [v for v in refreshed.sibling_versions if v != refreshed.seq_num]
            if remaining:
                ls_path = last_saved_path(refreshed.module)
                if not is_link(ls_path):
                    try:
                        refuse_absolute_symlink_chain(ls_path)
                        write_last_saved(refreshed.module, max(remaining))
                    except OSError:
                        pass  # Non-fatal post-trash last-saved pointer refresh failure.

        if refreshed.scope == "module":
            summary = f"Moved archived essay {refreshed.essay_id} to the {trash_label}."
        else:
            summary = (
                f"Moved archived version {refreshed.essay_id} to the {trash_label}. "
                f"Other saved versions in {refreshed.module} were kept."
            )
        return {
            "trashed": True,
            "canceled": False,
            "scope": refreshed.scope,
            "module": refreshed.module,
            "essay_id": refreshed.essay_id,
            "summary": summary,
            "next_step": f"You can restore it from the {trash_label} if you change your mind.",
        }
    finally:
        _CONFIRM_LOCK.release()
