"""Windows native WinForms dialog adapter for collecting optional search credentials privately."""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from essay_writer.workspace.durable import is_link
from essay_writer.workspace.paths import has_symlink_ancestor

DIALOG_TIMEOUT_SECONDS = 300
DEFAULT_SYSTEM_ROOT = r"C:\Windows"
JSON_START_MARKER = "<<<ESSAY_WRITER_DIALOG_JSON_START>>>"
JSON_END_MARKER = "<<<ESSAY_WRITER_DIALOG_JSON_END>>>"

PICKER_ITEMS: tuple[tuple[str, str], ...] = (
    ("openalex", "OpenAlex API key (free)"),
    ("unpaywall", "Unpaywall email (free PDFs)"),
    ("consensus", "Consensus API key (optional)"),
    ("google_cloud", "Google Cloud Project (Gemini Decision 2)"),
    ("gemini", "Google AI Studio API key (Gemini Decision 2)"),
    ("typesafe", "TypeSafe AI API key (Jev 1.16 text only)"),
    ("openrouter", "OpenRouter API key (auto-fallback models)"),
)
_VALID_CHOICE_IDS: tuple[str, ...] = tuple(choice for choice, _label in PICKER_ITEMS)

_INPUT_SPECS: dict[str, tuple[str, str, bool]] = {
    "openalex": (
        "Essay Writer - OpenAlex",
        (
            "A free OpenAlex key gives you a higher daily search limit for academic papers, "
            "and it is completely optional (leave blank or click Skip to use OpenAlex without a key):"
        ),
        True,
    ),
    "unpaywall": (
        "Essay Writer - Unpaywall",
        (
            "Unpaywall uses your email address to unlock free legal PDF copies of journal articles, "
            "and it is completely optional (leave blank or click Skip):"
        ),
        False,
    ),
    "consensus": (
        "Essay Writer - Consensus",
        (
            "A Consensus key adds an extra evidence-focused academic search alongside OpenAlex, "
            "and it is completely optional (leave blank or click Skip):"
        ),
        True,
    ),
    "google_cloud": (
        "Essay Writer - Google Cloud Project",
        (
            "Enter your Google Cloud Project ID to turn on optional smarter paper filtering with "
            "Gemini Decision 2 (leave blank or click Skip):"
        ),
        False,
    ),
    "gemini": (
        "Essay Writer - Google AI Studio",
        (
            "Enter your Google AI Studio API key to turn on optional smarter paper filtering with "
            "Gemini Decision 2 (leave blank or click Skip):"
        ),
        True,
    ),
    "typesafe": (
        "Essay Writer - TypeSafe AI",
        (
            "Enter your TypeSafe AI API key to turn on optional smarter paper filtering and text "
            "checks with Jev 1.16 (leave blank or click Skip):"
        ),
        True,
    ),
    "openrouter": (
        "Essay Writer - OpenRouter",
        (
            "Enter your OpenRouter API key to turn on optional smarter paper filtering "
            "(leave blank or click Skip):"
        ),
        True,
    ),
}

_ERROR_MESSAGES: dict[str, str] = {
    "constrained_language": (
        "Windows PowerShell is restricted by your device policy (Constrained Language mode), "
        "so the private search-keys popup could not open. You can keep using Essay Writer with "
        "free built-in search."
    ),
    "non_interactive": (
        "No interactive Windows desktop session is available to show the search-keys dialog. "
        "Open Essay Writer from a normal Windows desktop session to add optional keys."
    ),
    "winforms_unavailable": (
        "The Windows dialog components could not be loaded on this computer. You can keep using "
        "Essay Writer with free built-in search."
    ),
    "invalid_choice": "Could not open that search-keys dialog option.",
}

_UNEXPECTED_RESPONSE_ERROR = "The Windows search-keys dialog returned an unexpected response."
_POWERSHELL_UNAVAILABLE_ERROR = "Windows PowerShell 5.1 is not available on this computer."
_POWERSHELL_UNSAFE_ERROR = "Windows PowerShell 5.1 failed a safety check and was not launched."
_GENERIC_LAUNCH_ERROR = "Could not open the Windows search-keys dialog."
_TIMEOUT_ERROR = "The Windows search-keys dialog timed out before saving."

_PS_PREAMBLE = f"""\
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

_PS_INTERACTIVE_GUARD = """\
if (-not [Environment]::UserInteractive) {
    Emit-EwJson @{ status = 'error'; code = 'non_interactive' }
    exit 0
}
"""

_PS_LOAD_WINFORMS = """\
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
} catch {
    Emit-EwJson @{ status = 'error'; code = 'winforms_unavailable' }
    exit 0
}
"""

_PS_PICKER_HELPER = """\
function New-EwPickerForm {
    param([object[]]$Items)
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'Essay Writer - Search Keys'
    $form.Font = New-Object System.Drawing.Font('Segoe UI', [float]9.5)
    $form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
    $form.AutoScaleDimensions = New-Object System.Drawing.SizeF(96, 96)
    $form.ClientSize = New-Object System.Drawing.Size(480, 340)
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.ShowInTaskbar = $true
    $form.TopMost = $true
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen

    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(16, 14)
    $label.Size = New-Object System.Drawing.Size(448, 50)
    $label.Text = 'These optional helpers find more academic papers and free PDFs for your essay. Check any to add or update, or click Cancel to skip for now:'
    $form.Controls.Add($label)

    $listBox = New-Object System.Windows.Forms.CheckedListBox
    $listBox.Location = New-Object System.Drawing.Point(16, 70)
    $listBox.Size = New-Object System.Drawing.Size(448, 210)
    $listBox.CheckOnClick = $true
    $listBox.IntegralHeight = $false
    $choiceIds = New-Object 'System.Collections.Generic.List[string]'
    foreach ($item in $Items) {
        $display = [string]$item.Label
        if ([bool]$item.Saved) {
            $display = $display + ' - saved'
        }
        $listBox.Items.Add($display) | Out-Null
        $choiceIds.Add([string]$item.Id)
    }
    $form.Controls.Add($listBox)

    $continueBtn = New-Object System.Windows.Forms.Button
    $continueBtn.Text = 'Continue'
    $continueBtn.Location = New-Object System.Drawing.Point(290, 294)
    $continueBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($continueBtn)

    $cancelBtn = New-Object System.Windows.Forms.Button
    $cancelBtn.Text = 'Cancel'
    $cancelBtn.Location = New-Object System.Drawing.Point(380, 294)
    $cancelBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($cancelBtn)

    $form.AcceptButton = $continueBtn
    $form.CancelButton = $cancelBtn

    $onSave = {
        param($f)
        $selectedList = New-Object 'System.Collections.Generic.List[string]'
        foreach ($idx in $f.Tag.ListBox.CheckedIndices) {
            $selectedList.Add([string]$f.Tag.ChoiceIds[$idx])
        }
        if ($selectedList.Count -eq 0) {
            $f.Tag.Result = [ordered]@{ status = 'canceled' }
            $f.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
        } else {
            $selectedArr = [string[]]@($selectedList.ToArray())
            $f.Tag.Result = [ordered]@{ status = 'ok'; selected = $selectedArr }
            $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
        }
        $f.Close()
    }
    $onCancel = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'canceled' }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
        $f.Close()
    }

    $form.Tag = [ordered]@{
        ListBox = $listBox
        ChoiceIds = $choiceIds
        FocusControl = $listBox
        Result = [ordered]@{ status = 'canceled' }
        OnSave = $onSave
        OnCancel = $onCancel
    }

    $continueBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnSave $f
    })
    $cancelBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnCancel $f
    })
    $form.Add_Shown({
        param($s, $e)
        $s.Activate()
        if ($null -ne $s.Tag.FocusControl) {
            $s.Tag.FocusControl.Focus() | Out-Null
        }
    })
    return $form
}
"""

_PS_INPUT_HELPER = """\
function New-EwInputForm {
    param(
        [string]$Title,
        [string]$Prompt,
        [bool]$useMask
    )
    $form = New-Object System.Windows.Forms.Form
    $form.Text = $Title
    $form.Font = New-Object System.Drawing.Font('Segoe UI', [float]9.5)
    $form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
    $form.AutoScaleDimensions = New-Object System.Drawing.SizeF(96, 96)
    $form.ClientSize = New-Object System.Drawing.Size(460, 178)
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.ShowInTaskbar = $true
    $form.TopMost = $true
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen

    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(16, 14)
    $label.Size = New-Object System.Drawing.Size(428, 66)
    $label.Text = $Prompt
    $form.Controls.Add($label)

    $textBox = New-Object System.Windows.Forms.TextBox
    $textBox.Location = New-Object System.Drawing.Point(16, 88)
    $textBox.Size = New-Object System.Drawing.Size(428, 26)
    $textBox.UseSystemPasswordChar = $useMask
    $form.Controls.Add($textBox)

    $saveBtn = New-Object System.Windows.Forms.Button
    $saveBtn.Text = 'Save'
    $saveBtn.Location = New-Object System.Drawing.Point(270, 132)
    $saveBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($saveBtn)

    $skipBtn = New-Object System.Windows.Forms.Button
    $skipBtn.Text = 'Skip'
    $skipBtn.Location = New-Object System.Drawing.Point(360, 132)
    $skipBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($skipBtn)

    $form.AcceptButton = $saveBtn
    $form.CancelButton = $skipBtn

    $onSave = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'ok'; value = [string]$f.Tag.InputBox.Text }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
        $f.Close()
    }
    $onCancel = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'canceled' }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
        $f.Close()
    }

    $form.Tag = [ordered]@{
        InputBox = $textBox
        FocusControl = $textBox
        Result = [ordered]@{ status = 'canceled' }
        OnSave = $onSave
        OnCancel = $onCancel
    }

    $saveBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnSave $f
    })
    $skipBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnCancel $f
    })
    $form.Add_Shown({
        param($s, $e)
        $s.Activate()
        if ($null -ne $s.Tag.FocusControl) {
            $s.Tag.FocusControl.Focus() | Out-Null
        }
    })
    return $form
}
"""

_PS_CONSENSUS_PLAN_HELPER = """\
function New-EwConsensusPlanForm {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'Essay Writer - Consensus Plan'
    $form.Font = New-Object System.Drawing.Font('Segoe UI', [float]9.5)
    $form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
    $form.AutoScaleDimensions = New-Object System.Drawing.SizeF(96, 96)
    $form.ClientSize = New-Object System.Drawing.Size(460, 148)
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.ShowInTaskbar = $true
    $form.TopMost = $true
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen

    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(16, 16)
    $label.Size = New-Object System.Drawing.Size(428, 62)
    $label.Text = "Choose your Consensus plan so Essay Writer stays within your account's search limits (optional - click Cancel to skip saving this key):"
    $form.Controls.Add($label)

    $freeBtn = New-Object System.Windows.Forms.Button
    $freeBtn.Text = 'Free'
    $freeBtn.Location = New-Object System.Drawing.Point(170, 98)
    $freeBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($freeBtn)

    $paidBtn = New-Object System.Windows.Forms.Button
    $paidBtn.Text = 'Pro / Paid'
    $paidBtn.Location = New-Object System.Drawing.Point(260, 98)
    $paidBtn.Size = New-Object System.Drawing.Size(94, 30)
    $form.Controls.Add($paidBtn)

    $cancelBtn = New-Object System.Windows.Forms.Button
    $cancelBtn.Text = 'Cancel'
    $cancelBtn.Location = New-Object System.Drawing.Point(360, 98)
    $cancelBtn.Size = New-Object System.Drawing.Size(84, 30)
    $form.Controls.Add($cancelBtn)

    $form.AcceptButton = $freeBtn
    $form.CancelButton = $cancelBtn

    $onFree = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'ok'; plan = 'free' }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
        $f.Close()
    }
    $onPaid = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'ok'; plan = 'paid' }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
        $f.Close()
    }
    $onCancel = {
        param($f)
        $f.Tag.Result = [ordered]@{ status = 'canceled' }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
        $f.Close()
    }

    $form.Tag = [ordered]@{
        FocusControl = $freeBtn
        Result = [ordered]@{ status = 'canceled' }
        OnFree = $onFree
        OnPaid = $onPaid
        OnCancel = $onCancel
    }

    $freeBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnFree $f
    })
    $paidBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnPaid $f
    })
    $cancelBtn.Add_Click({
        param($s, $e)
        $f = $s.FindForm()
        & $f.Tag.OnCancel $f
    })
    $form.Add_Shown({
        param($s, $e)
        $s.Activate()
        if ($null -ne $s.Tag.FocusControl) {
            $s.Tag.FocusControl.Focus() | Out-Null
        }
    })
    return $form
}
"""

_PS_WINFORMS_HELPERS = _PS_PICKER_HELPER + _PS_INPUT_HELPER + _PS_CONSENSUS_PLAN_HELPER


def _ps_single_quote(text: str) -> str:
    """Format a static string safely as a PowerShell single-quoted literal."""
    return "'" + text.replace("'", "''") + "'"


def _picker_items_literal(secrets_present: Mapping[str, bool]) -> str:
    """Render the static picker metadata list using strictly boolean saved flags."""
    entries: list[str] = []
    for choice_id, label in PICKER_ITEMS:
        saved_flag = "$true" if bool(secrets_present.get(choice_id)) else "$false"
        entries.append(
            "    @{ Id = "
            + _ps_single_quote(choice_id)
            + "; Label = "
            + _ps_single_quote(label)
            + "; Saved = "
            + saved_flag
            + " }"
        )
    return "@(\n" + ",\n".join(entries) + "\n)"


def build_picker_script(secrets_present: Mapping[str, bool]) -> str:
    """Build the WinForms picker script with strictly boolean saved indicators."""
    items_ps = _picker_items_literal(secrets_present)
    return (
        _PS_PREAMBLE
        + _PS_INTERACTIVE_GUARD
        + _PS_LOAD_WINFORMS
        + _PS_PICKER_HELPER
        + f"$items = {items_ps}\n"
        + "$form = New-EwPickerForm -Items $items\n"
        + "try {\n"
        + "    $form.ShowDialog() | Out-Null\n"
        + "    Emit-EwJson $form.Tag.Result\n"
        + "} finally {\n"
        + "    $form.Dispose()\n"
        + "}\n"
    )


def build_input_script(choice: str) -> str:
    """Build the static zero-secret WinForms input script for one helper choice."""
    if choice not in _INPUT_SPECS:
        raise ValueError(f"unsupported choice: {choice}")
    title, prompt, use_mask = _INPUT_SPECS[choice]
    mask_ps = "$true" if use_mask else "$false"
    return (
        _PS_PREAMBLE
        + _PS_INTERACTIVE_GUARD
        + _PS_LOAD_WINFORMS
        + _PS_INPUT_HELPER
        + f"$useMask = {mask_ps}\n"
        + f"$form = New-EwInputForm -Title {_ps_single_quote(title)} "
        + f"-Prompt {_ps_single_quote(prompt)} -useMask $useMask\n"
        + "try {\n"
        + "    $form.ShowDialog() | Out-Null\n"
        + "    Emit-EwJson $form.Tag.Result\n"
        + "} finally {\n"
        + "    $form.Dispose()\n"
        + "}\n"
    )


def build_consensus_plan_script() -> str:
    """Build the static WinForms Consensus plan selector script."""
    return (
        _PS_PREAMBLE
        + _PS_INTERACTIVE_GUARD
        + _PS_LOAD_WINFORMS
        + _PS_CONSENSUS_PLAN_HELPER
        + "$form = New-EwConsensusPlanForm\n"
        + "try {\n"
        + "    $form.ShowDialog() | Out-Null\n"
        + "    Emit-EwJson $form.Tag.Result\n"
        + "} finally {\n"
        + "    $form.Dispose()\n"
        + "}\n"
    )


def build_selftest_script() -> str:
    """Build a headless self-test script exercising the real WinForms builders without ShowDialog."""
    items_ps = _picker_items_literal({"openalex": True})
    lines: list[str] = [
        _PS_PREAMBLE,
        _PS_LOAD_WINFORMS,
        _PS_WINFORMS_HELPERS,
        f"$items = {items_ps}",
        "$out = [ordered]@{ status = 'ok' }",
        "$p1 = New-EwPickerForm -Items $items",
        "try {",
        "    if ($p1.AutoScaleMode -ne [System.Windows.Forms.AutoScaleMode]::Dpi) { throw 'bad AutoScaleMode' }",
        "    if (-not $p1.TopMost) { throw 'TopMost must be true' }",
        "    if ($p1.StartPosition -ne [System.Windows.Forms.FormStartPosition]::CenterScreen) { throw 'bad StartPosition' }",
        "    $p1.Tag.ListBox.SetItemChecked(0, $true)",
        "    & $p1.Tag.OnSave $p1",
        "    $out['picker_single'] = $p1.Tag.Result",
        "} finally { $p1.Dispose() }",
        "$p2 = New-EwPickerForm -Items $items",
        "try {",
        "    $p2.Tag.ListBox.SetItemChecked(0, $true)",
        "    $p2.Tag.ListBox.SetItemChecked(2, $true)",
        "    & $p2.Tag.OnSave $p2",
        "    $out['picker_multi'] = $p2.Tag.Result",
        "} finally { $p2.Dispose() }",
        "$p3 = New-EwPickerForm -Items $items",
        "try {",
        "    & $p3.Tag.OnCancel $p3",
        "    $out['picker_cancel'] = $p3.Tag.Result",
        "} finally { $p3.Dispose() }",
    ]
    for choice_id, _label in PICKER_ITEMS:
        title, prompt, use_mask = _INPUT_SPECS[choice_id]
        mask_ps = "$true" if use_mask else "$false"
        sample_val = "student@example.org" if choice_id == "unpaywall" else "selftest-placeholder"
        lines.extend(
            [
                f"$useMask = {mask_ps}",
                f"$f_{choice_id} = New-EwInputForm -Title {_ps_single_quote(title)} "
                f"-Prompt {_ps_single_quote(prompt)} -useMask $useMask",
                "try {",
                f"    $f_{choice_id}.Tag.InputBox.Text = {_ps_single_quote(sample_val)}",
                f"    & $f_{choice_id}.Tag.OnSave $f_{choice_id}",
                f"    $out['input_{choice_id}'] = [ordered]@{{ "
                f"masked = [bool]$f_{choice_id}.Tag.InputBox.UseSystemPasswordChar; "
                f"result = $f_{choice_id}.Tag.Result }}",
                f"}} finally {{ $f_{choice_id}.Dispose() }}",
            ]
        )
    lines.extend(
        [
            "$pf = New-EwConsensusPlanForm",
            "try { & $pf.Tag.OnFree $pf; $out['plan_free'] = $pf.Tag.Result } finally { $pf.Dispose() }",
            "$pp = New-EwConsensusPlanForm",
            "try { & $pp.Tag.OnPaid $pp; $out['plan_paid'] = $pp.Tag.Result } finally { $pp.Dispose() }",
            "$pc = New-EwConsensusPlanForm",
            "try { & $pc.Tag.OnCancel $pc; $out['plan_cancel'] = $pc.Tag.Result } finally { $pc.Dispose() }",
            "Emit-EwJson $out",
        ]
    )
    return "\n".join(lines) + "\n"


def resolve_powershell_exe() -> Path:
    """Resolve and validate pinned Windows PowerShell 5.1 under SystemRoot."""
    raw_root = ""
    for key, value in os.environ.items():
        if key.casefold() == "systemroot" and value.strip():
            raw_root = value.strip()
            break
    if raw_root:
        if raw_root.startswith(("\\\\", "//")):
            raise OSError(_POWERSHELL_UNSAFE_ERROR)
        if ".." in raw_root.replace("\\", "/").split("/"):
            raise OSError(_POWERSHELL_UNSAFE_ERROR)
        root_path = Path(raw_root)
        if not root_path.is_absolute() or ".." in root_path.parts:
            raise OSError(_POWERSHELL_UNSAFE_ERROR)
    else:
        root_path = Path(DEFAULT_SYSTEM_ROOT)
    ps_exe = root_path / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if sys.platform == "win32":
        cur = ps_exe
        while True:
            if is_link(cur):
                raise OSError(_POWERSHELL_UNSAFE_ERROR)
            if cur.parent == cur:
                break
            cur = cur.parent
    elif is_link(ps_exe) or has_symlink_ancestor(ps_exe):
        raise OSError(_POWERSHELL_UNSAFE_ERROR)
    try:
        st = ps_exe.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(_POWERSHELL_UNAVAILABLE_ERROR) from None
    except OSError:
        raise OSError(_POWERSHELL_UNAVAILABLE_ERROR) from None
    if not stat.S_ISREG(st.st_mode):
        raise OSError(_POWERSHELL_UNSAFE_ERROR)
    return ps_exe


def build_child_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy environment stripping PSModulePath case-insensitively to avoid pwsh 7 module clashes."""
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items() if k.casefold() != "psmodulepath"}


def encode_powershell_command(script: str) -> str:
    """Encode a static PowerShell script as UTF-16LE base64 for -EncodedCommand."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def build_powershell_argv(ps_exe: Path | str, script: str) -> list[str]:
    """Build hardened Windows PowerShell 5.1 argv using -EncodedCommand."""
    return [
        str(ps_exe),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-STA",
        "-EncodedCommand",
        encode_powershell_command(script),
    ]


def parse_framed_json(raw_stdout: str | None) -> tuple[str, dict[str, Any] | None, str | None]:
    """Strictly parse a single framed UTF-8 JSON object without echoing raw stdout."""
    text = raw_stdout if isinstance(raw_stdout, str) else ""
    if text.count(JSON_START_MARKER) != 1 or text.count(JSON_END_MARKER) != 1:
        return "error", None, _UNEXPECTED_RESPONSE_ERROR
    start_idx = text.find(JSON_START_MARKER)
    end_idx = text.find(JSON_END_MARKER)
    if end_idx <= start_idx:
        return "error", None, _UNEXPECTED_RESPONSE_ERROR
    if text[:start_idx].strip() or text[end_idx + len(JSON_END_MARKER) :].strip():
        return "error", None, _UNEXPECTED_RESPONSE_ERROR
    inner = text[start_idx + len(JSON_START_MARKER) : end_idx]
    try:
        parsed = json.loads(inner)
    except (json.JSONDecodeError, ValueError):
        return "error", None, _UNEXPECTED_RESPONSE_ERROR
    if not isinstance(parsed, dict):
        return "error", None, _UNEXPECTED_RESPONSE_ERROR
    status = parsed.get("status")
    if status == "error":
        code = parsed.get("code")
        reason = (
            _ERROR_MESSAGES.get(code, _GENERIC_LAUNCH_ERROR)
            if isinstance(code, str)
            else _GENERIC_LAUNCH_ERROR
        )
        return "error", None, reason
    if status == "canceled":
        return "canceled", {"status": "canceled"}, None
    if status == "ok":
        return "ok", parsed, None
    return "error", None, _UNEXPECTED_RESPONSE_ERROR


def _run_powershell(script: str, runner: Any) -> tuple[str, dict[str, Any] | None, str | None]:
    """Run a static WinForms PowerShell 5.1 script with zero secret leakage on errors."""
    try:
        ps_exe = resolve_powershell_exe()
    except FileNotFoundError:
        return "error", None, _POWERSHELL_UNAVAILABLE_ERROR
    except OSError as exc:
        msg = str(exc)
        if msg in {_POWERSHELL_UNSAFE_ERROR, _POWERSHELL_UNAVAILABLE_ERROR}:
            return "error", None, msg
        return "error", None, _POWERSHELL_UNAVAILABLE_ERROR

    argv = build_powershell_argv(ps_exe, script)
    env = build_child_env()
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
    except FileNotFoundError:
        return "error", None, _POWERSHELL_UNAVAILABLE_ERROR
    except subprocess.TimeoutExpired:
        return "error", None, _TIMEOUT_ERROR
    except OSError:
        return "error", None, _GENERIC_LAUNCH_ERROR

    returncode = getattr(completed, "returncode", 1)
    stdout = getattr(completed, "stdout", "")
    if returncode != 0:
        status, _payload, reason = parse_framed_json(stdout)
        if status == "error" and reason and reason != _UNEXPECTED_RESPONSE_ERROR:
            return "error", None, reason
        return "error", None, f"The Windows search-keys dialog failed (exit code {returncode})."

    return parse_framed_json(stdout)


def run_win_picker(
    secrets_present: dict[str, bool],
    runner: Any,
) -> tuple[str, list[str] | str | None]:
    """Show the native Windows multi-select picker and return ordered ASCII choice IDs."""
    status, payload, reason = _run_powershell(build_picker_script(secrets_present), runner)
    if status == "error":
        return "error", reason or _GENERIC_LAUNCH_ERROR
    if status == "canceled" or payload is None:
        return "canceled", None
    raw_selected = payload.get("selected")
    if not isinstance(raw_selected, list) or not all(
        isinstance(item, str) for item in raw_selected
    ):
        return "error", _UNEXPECTED_RESPONSE_ERROR
    chosen_set = set(raw_selected)
    ordered = [choice for choice in _VALID_CHOICE_IDS if choice in chosen_set]
    if not ordered:
        return "canceled", None
    return "ok", ordered


def run_win_input(choice: str, runner: Any) -> tuple[str, str | None]:
    """Show the native Windows input dialog for one helper choice."""
    if choice not in _INPUT_SPECS:
        return "error", _ERROR_MESSAGES["invalid_choice"]
    status, payload, reason = _run_powershell(build_input_script(choice), runner)
    if status == "error":
        return "error", reason or _GENERIC_LAUNCH_ERROR
    if status == "canceled" or payload is None:
        return "canceled", None
    value = payload.get("value")
    if not isinstance(value, str):
        return "error", _UNEXPECTED_RESPONSE_ERROR
    return "ok", value


def run_win_consensus_plan(runner: Any) -> tuple[str, str | None]:
    """Show the native Windows Consensus plan selector ('free' or 'paid')."""
    status, payload, reason = _run_powershell(build_consensus_plan_script(), runner)
    if status == "error":
        return "error", reason or _GENERIC_LAUNCH_ERROR
    if status == "canceled" or payload is None:
        return "canceled", None
    plan = payload.get("plan")
    if plan not in {"free", "paid"}:
        return "error", _UNEXPECTED_RESPONSE_ERROR
    return "ok", plan
