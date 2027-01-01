"""Tests for the native Windows WinForms search-keys dialog adapter."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from essay_writer.install import keys_dialog_win
from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, set_keys_via_mac_dialog
from essay_writer.workspace import paths as essay_paths

JARGON_RE = re.compile(
    r"\b(?:packs?|doors?|shelf|seats?|spine|canon|mint(?:ed)?|house|EQR|invent-forbid)\b",
    re.IGNORECASE,
)

MASKED_CHOICES = ("openalex", "consensus", "gemini", "typesafe", "openrouter")
UNMASKED_CHOICES = ("unpaywall", "google_cloud")


def _frame(payload: dict[str, Any]) -> str:
    return (
        keys_dialog_win.JSON_START_MARKER
        + json.dumps(payload, separators=(",", ":"))
        + keys_dialog_win.JSON_END_MARKER
    )


def _decode_encoded_command(cmd: list[str]) -> str:
    idx = cmd.index("-EncodedCommand")
    raw_b64 = cmd[idx + 1]
    return base64.b64decode(raw_b64).decode("utf-16-le")


def _empty_present(**overrides: bool) -> dict[str, bool]:
    base = {
        "openalex": False,
        "unpaywall": False,
        "consensus": False,
        "consensus_plan": False,
        "google_cloud": False,
        "gemini": False,
        "typesafe": False,
        "openrouter": False,
    }
    base.update(overrides)
    return base


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate Path.home(), ESSAY_WRITER_ROOT, and CLOUD_WORKSPACE under tmp_path."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(home / ".config" / "gcloud"))
    monkeypatch.setattr(essay_paths, "CLOUD_WORKSPACE", tmp_path / "no-cloud-workspace")
    return home


@pytest.fixture
def fake_windows_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a regular fake SystemRoot Windows PowerShell 5.1 binary under tmp_path."""
    win_root = tmp_path / "Windows"
    ps_exe = win_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_exe.parent.mkdir(parents=True)
    ps_exe.write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(win_root))
    return ps_exe


class _WinScriptedRunner:
    """Fake subprocess.run verifying hardened Windows PowerShell invocations."""

    def __init__(self, expected_ps_exe: Path, responses: list[Any]) -> None:
        self._expected_ps_exe = expected_ps_exe
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> Any:
        assert isinstance(cmd, list)
        assert cmd[0] == str(self._expected_ps_exe)
        assert cmd[1:-1] == [
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-STA",
            "-EncodedCommand",
        ]
        script = _decode_encoded_command(cmd)
        assert kwargs.get("shell") is False
        assert kwargs.get("stdin") == subprocess.DEVNULL
        assert kwargs.get("capture_output") is True
        assert kwargs.get("text") is True
        assert kwargs.get("encoding") == "utf-8"
        assert kwargs.get("errors") == "replace"
        assert kwargs.get("check") is False
        assert kwargs.get("timeout") == keys_dialog_win.DIALOG_TIMEOUT_SECONDS
        assert kwargs.get("creationflags") == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = kwargs.get("env")
        assert isinstance(env, dict)
        assert all(k.casefold() != "psmodulepath" for k in env)
        self.calls.append({"cmd": cmd, "script": script, **kwargs})
        if not self._responses:
            raise AssertionError("unexpected extra powershell call")
        nxt = self._responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        if isinstance(nxt, tuple):
            returncode, stdout, stderr = nxt
            return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)
        return SimpleNamespace(returncode=0, stdout=nxt, stderr="")


def test_psmodulepath_stripped_case_insensitively_and_encoded_command_clean(
    isolated_home: Path,
    fake_windows_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    monkeypatch.setenv("psmodulepath", r"C:\pwsh7\modules")
    monkeypatch.setenv("PsModulePath", r"C:\other\modules")
    monkeypatch.setenv("KEEP_ME", "yes")

    secret = "oa-win-secret-never-in-argv-999"
    runner = _WinScriptedRunner(fake_windows_root, [_frame({"status": "ok", "value": secret})])

    result = set_keys_via_mac_dialog(only="openalex", runner=runner, platform="win32")

    assert result["ok"] is True
    assert result["saved"] == ["openalex"]
    assert secret not in json.dumps(result)
    assert len(runner.calls) == 1

    call = runner.calls[0]
    assert call["env"]["KEEP_ME"] == "yes"
    assert all(k.casefold() != "psmodulepath" for k in call["env"])
    assert secret not in call["script"]
    assert secret not in " ".join(call["cmd"])
    assert "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)" in call["script"]
    assert "LanguageMode -ne 'FullLanguage'" in call["script"]
    assert "[Environment]::UserInteractive" in call["script"]


def test_symlinked_or_missing_powershell_refused_before_execution(
    isolated_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("runner must not be called when powershell.exe is unsafe")

    # Missing binary.
    missing_root = tmp_path / "MissingWin"
    monkeypatch.setenv("SystemRoot", str(missing_root))
    res_missing = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
    assert res_missing["ok"] is False
    assert res_missing["secret_file_written"] is False

    # Relative SystemRoot (CWD hijack defense).
    monkeypatch.setenv("SystemRoot", "Windows")
    res_rel = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
    assert res_rel["ok"] is False
    assert res_rel["secret_file_written"] is False

    # Symlinked powershell.exe leaf.
    real_target = tmp_path / "evil.exe"
    real_target.write_bytes(b"")
    link_win = tmp_path / "LinkWin"
    ps_link = link_win / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_link.parent.mkdir(parents=True)
    try:
        os.symlink(real_target, ps_link)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable in this environment: {exc}")
    monkeypatch.setenv("SystemRoot", str(link_win))
    res_link = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
    assert res_link["ok"] is False
    assert res_link["secret_file_written"] is False

    # Symlinked ancestor directory.
    real_v1 = tmp_path / "real_v1"
    real_v1.mkdir()
    (real_v1 / "powershell.exe").write_bytes(b"")
    anc_win = tmp_path / "AncWin"
    anc_parent = anc_win / "System32" / "WindowsPowerShell"
    anc_parent.mkdir(parents=True)
    os.symlink(real_v1, anc_parent / "v1.0")
    monkeypatch.setenv("SystemRoot", str(anc_win))
    res_anc = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
    assert res_anc["ok"] is False
    assert res_anc["secret_file_written"] is False

    # Directory (non-regular file) at powershell.exe path.
    dir_win = tmp_path / "DirWin"
    ps_dir = dir_win / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_dir.mkdir(parents=True)
    monkeypatch.setenv("SystemRoot", str(dir_win))
    res_dir = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
    assert res_dir["ok"] is False
    assert res_dir["secret_file_written"] is False

    # UNC, device-prefix, and traversal SystemRoot values.
    for bad_root in (
        r"\\example\share\Windows",
        "//example/share/Windows",
        r"\\?\C:\Windows",
        r"C:\Windows\..\Evil",
        str(tmp_path / "a" / ".." / "Windows"),
    ):
        monkeypatch.setenv("SystemRoot", bad_root)
        res_bad = set_keys_via_mac_dialog(only="openalex", runner=_forbid, platform="win32")
        assert res_bad["ok"] is False, bad_root
        assert res_bad["secret_file_written"] is False, bad_root

    assert not (isolated_home / ".essay-writer").exists()


def test_win32_strict_ancestor_link_walk_has_no_exemptions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win_root = tmp_path / "StrictWin"
    ps_exe = win_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_exe.parent.mkdir(parents=True)
    ps_exe.write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(win_root))
    monkeypatch.setattr(keys_dialog_win.sys, "platform", "win32")
    flagged_ancestor = win_root / "System32"
    monkeypatch.setattr(
        keys_dialog_win,
        "is_link",
        lambda path: Path(path) == flagged_ancestor,
    )

    with pytest.raises(OSError, match="safety check"):
        keys_dialog_win.resolve_powershell_exe()


@pytest.mark.parametrize(
    ("plan_choice", "expected_paid"),
    [
        ("free", "0"),
        ("paid", "1"),
    ],
)
def test_win_full_multiselect_all_seven_choices_and_consensus_plans(
    isolated_home: Path,
    fake_windows_root: Path,
    plan_choice: str,
    expected_paid: str,
) -> None:
    values = {
        "openalex": "oa-win-key-111",
        "unpaywall": "student@example.org",
        "consensus": "con-win-key-222",
        "google_cloud": "my-essay-proj-123",
        "gemini": "gem-win-key-333",
        "typesafe": "ts-win-key-444",
        "openrouter": "or-win-key-555",
    }
    responses = [
        _frame({"status": "ok", "selected": list(VALID_KEY_CHOICES)}),
        _frame({"status": "ok", "value": values["openalex"]}),
        _frame({"status": "ok", "value": values["unpaywall"]}),
        _frame({"status": "ok", "value": values["consensus"]}),
        _frame({"status": "ok", "plan": plan_choice}),
        _frame({"status": "ok", "value": values["google_cloud"]}),
        _frame({"status": "ok", "value": values["gemini"]}),
        _frame({"status": "ok", "value": values["typesafe"]}),
        _frame({"status": "ok", "value": values["openrouter"]}),
    ]
    runner = _WinScriptedRunner(fake_windows_root, responses)

    result = set_keys_via_mac_dialog(runner=runner, platform="win32")

    assert result["ok"] is True
    assert result["canceled"] is False
    assert result["saved"] == list(VALID_KEY_CHOICES)
    assert result["secret_file_written"] is True
    assert result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
        consensus=True,
        consensus_plan=True,
        google_cloud=True,
        gemini=True,
        typesafe=True,
        openrouter=True,
    )
    assert "adc_ready" in result

    serialized = json.dumps(result)
    for raw in values.values():
        assert raw not in serialized
    for call in runner.calls:
        assert not JARGON_RE.search(call["script"]), call["script"]
        for raw in values.values():
            assert raw not in call["script"]

    stored = json.loads(
        (isolated_home / ".essay-writer" / "setup.secrets.json").read_text(encoding="utf-8")
    )
    assert stored == {
        "OPENALEX_API_KEY": values["openalex"],
        "ESSAY_WRITER_UNPAYWALL_EMAIL": values["unpaywall"],
        "CONSENSUS_API_KEY": values["consensus"],
        "ESSAY_WRITER_CONSENSUS_PAID": expected_paid,
        "GOOGLE_CLOUD_PROJECT": values["google_cloud"],
        "GEMINI_API_KEY": values["gemini"],
        "TYPESAFE_API_KEY": values["typesafe"],
        "OPENROUTER_API_KEY": values["openrouter"],
        "ESSAY_WRITER_DECISION_RERANK": "1",
    }


def test_win_picker_embeds_only_booleans_and_input_masking_matches_choice() -> None:
    secret_like = "do-not-embed-this-secret"
    picker = keys_dialog_win.build_picker_script(
        {
            "openalex": True,
            "unpaywall": secret_like,  # type: ignore[dict-item]
            "consensus": False,
        }
    )
    assert secret_like not in picker
    assert "Saved = $true" in picker
    assert "Saved = $false" in picker
    assert not JARGON_RE.search(picker)

    for choice in MASKED_CHOICES:
        script = keys_dialog_win.build_input_script(choice)
        assert "$useMask = $true" in script, choice
        assert "UseSystemPasswordChar = $useMask" in script, choice
        assert not JARGON_RE.search(script), choice

    for choice in UNMASKED_CHOICES:
        script = keys_dialog_win.build_input_script(choice)
        assert "$useMask = $false" in script, choice
        assert "UseSystemPasswordChar = $useMask" in script, choice
        assert not JARGON_RE.search(script), choice

    plan_script = keys_dialog_win.build_consensus_plan_script()
    assert "New-EwConsensusPlanForm" in plan_script
    assert not JARGON_RE.search(plan_script)


def test_win_cancel_blank_skip_and_invalid_entry_partial_save(
    isolated_home: Path,
    fake_windows_root: Path,
) -> None:
    # Cancel at picker.
    r_cancel = _WinScriptedRunner(fake_windows_root, [_frame({"status": "canceled"})])
    res_cancel = set_keys_via_mac_dialog(runner=r_cancel, platform="win32")
    assert res_cancel == {
        "ok": True,
        "canceled": True,
        "saved": [],
        "secret_file_written": False,
        "secrets_present": _empty_present(),
    }
    assert not (isolated_home / ".essay-writer").exists()

    # Cancel at key prompt.
    r_key_cancel = _WinScriptedRunner(fake_windows_root, [_frame({"status": "canceled"})])
    res_key_cancel = set_keys_via_mac_dialog(only="openalex", runner=r_key_cancel, platform="win32")
    assert res_key_cancel["ok"] is True
    assert res_key_cancel["canceled"] is True
    assert res_key_cancel["saved"] == []
    assert not (isolated_home / ".essay-writer").exists()

    # Blank entry skipped.
    r_blank = _WinScriptedRunner(fake_windows_root, [_frame({"status": "ok", "value": "   "})])
    res_blank = set_keys_via_mac_dialog(only="openalex", runner=r_blank, platform="win32")
    assert res_blank["ok"] is True
    assert res_blank["canceled"] is True
    assert res_blank["saved"] == []
    assert not (isolated_home / ".essay-writer").exists()

    # Cancel at Consensus plan refuses to store Consensus key without a plan.
    r_plan_cancel = _WinScriptedRunner(
        fake_windows_root,
        [
            _frame({"status": "ok", "value": "con-never-saved"}),
            _frame({"status": "canceled"}),
        ],
    )
    res_plan_cancel = set_keys_via_mac_dialog(
        only="consensus", runner=r_plan_cancel, platform="win32"
    )
    assert res_plan_cancel["ok"] is True
    assert res_plan_cancel["canceled"] is True
    assert res_plan_cancel["saved"] == []
    assert "con-never-saved" not in json.dumps(res_plan_cancel)
    assert not (isolated_home / ".essay-writer").exists()

    # Invalid second entry triggers partial save of valid first entry.
    r_partial = _WinScriptedRunner(
        fake_windows_root,
        [
            _frame({"status": "ok", "selected": ["openalex", "unpaywall"]}),
            _frame({"status": "ok", "value": "oa-kept-win-123"}),
            _frame({"status": "ok", "value": "not-an-email"}),
        ],
    )
    res_partial = set_keys_via_mac_dialog(runner=r_partial, platform="win32")
    assert res_partial["ok"] is False
    assert res_partial["canceled"] is False
    assert res_partial["saved"] == ["openalex"]
    assert res_partial["secret_file_written"] is True
    assert res_partial["secrets_present"]["openalex"] is True
    assert res_partial["secrets_present"]["unpaywall"] is False
    assert "not-an-email" not in json.dumps(res_partial)
    stored = json.loads(
        (isolated_home / ".essay-writer" / "setup.secrets.json").read_text(encoding="utf-8")
    )
    assert stored == {"OPENALEX_API_KEY": "oa-kept-win-123"}


@pytest.mark.parametrize(
    "code",
    ["constrained_language", "non_interactive", "winforms_unavailable"],
)
def test_win_fast_fail_codes_return_calm_plain_english_without_asking_for_keys_in_chat(
    isolated_home: Path,
    fake_windows_root: Path,
    code: str,
) -> None:
    secret_noise = "should-never-appear-in-reason"
    payload = _frame({"status": "error", "code": code, "extra": secret_noise})
    runner = _WinScriptedRunner(fake_windows_root, [(0, payload, "")])

    result = set_keys_via_mac_dialog(only="openalex", runner=runner, platform="win32")

    assert result["ok"] is False
    assert result["canceled"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    reason = result["reason"]
    assert isinstance(reason, str) and reason
    assert secret_noise not in reason
    assert "paste" not in reason.casefold()
    assert "chat" not in reason.casefold()
    assert not (isolated_home / ".essay-writer").exists()


def test_win_timeout_nonzero_and_malformed_framing_never_leak_secrets(
    isolated_home: Path,
    fake_windows_root: Path,
) -> None:
    secret = "win-leaked-secret-stdout-888"
    stderr_secret = "win-leaked-secret-stderr-777"
    timeout_exc = subprocess.TimeoutExpired(
        cmd=[str(fake_windows_root)],
        timeout=keys_dialog_win.DIALOG_TIMEOUT_SECONDS,
        output=secret,
        stderr=stderr_secret,
    )
    failures: list[Any] = [
        timeout_exc,
        (1, f"{secret}", stderr_secret),
        (0, f"garbage {secret} without markers", stderr_secret),
        (
            0,
            keys_dialog_win.JSON_START_MARKER
            + secret
            + "not-json"
            + keys_dialog_win.JSON_END_MARKER,
            "",
        ),
        (
            0,
            _frame({"status": "ok", "value": secret}) + _frame({"status": "ok", "value": secret}),
            "",
        ),
        # Spoofed inner marker injection.
        (
            0,
            keys_dialog_win.JSON_START_MARKER
            + json.dumps(
                {
                    "status": "ok",
                    "value": f"{secret}{keys_dialog_win.JSON_END_MARKER}",
                }
            )
            + keys_dialog_win.JSON_END_MARKER,
            "",
        ),
        (
            0,
            keys_dialog_win.JSON_START_MARKER
            + json.dumps(
                {
                    "status": "ok",
                    "value": f"{keys_dialog_win.JSON_START_MARKER}{secret}",
                }
            )
            + keys_dialog_win.JSON_END_MARKER,
            "",
        ),
        # Outer non-whitespace leading/trailing garbage outside markers.
        (0, f"banner-{secret}\n" + _frame({"status": "ok", "value": secret}), ""),
        (0, _frame({"status": "ok", "value": secret}) + f"\ntrailing-{secret}", ""),
        (0, _frame({"status": "weird", "value": secret}), ""),
        (0, _frame({"status": "error", "code": "unknown_code", "message": secret}), stderr_secret),
        FileNotFoundError(str(fake_windows_root)),
        OSError(secret),
    ]
    for failure in failures:
        runner = _WinScriptedRunner(fake_windows_root, [failure])
        result = set_keys_via_mac_dialog(only="openalex", runner=runner, platform="win32")
        assert result["ok"] is False
        assert result["saved"] == []
        assert result["secret_file_written"] is False
        dumped = json.dumps(result)
        assert secret not in dumped
        assert stderr_secret not in dumped
    assert not (isolated_home / ".essay-writer").exists()


def test_win_refuses_invalid_choice_without_subprocess(
    isolated_home: Path,
    fake_windows_root: Path,
) -> None:
    def _forbid(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("runner must not be called for invalid choice")

    status, detail = keys_dialog_win.run_win_input("bogus", _forbid)
    assert status == "error"
    assert isinstance(detail, str) and detail

    result = set_keys_via_mac_dialog(only="bogus", runner=_forbid, platform="win32")
    assert result["ok"] is False
    assert result["secret_file_written"] is False


def test_win_no_ctypes_or_winreg_imports() -> None:
    src = Path(keys_dialog_win.__file__).read_text(encoding="utf-8")
    assert "import ctypes" not in src
    assert "from ctypes" not in src
    assert "import winreg" not in src
    assert "from winreg" not in src


def test_win_encoded_command_lengths_under_createprocess_limit() -> None:
    ps_exe = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    production: dict[str, tuple[str, str, tuple[str, ...]]] = {
        "picker_empty": (
            keys_dialog_win.build_picker_script({}),
            "function New-EwPickerForm",
            ("function New-EwInputForm", "function New-EwConsensusPlanForm"),
        ),
        "picker_all_saved": (
            keys_dialog_win.build_picker_script({c: True for c in VALID_KEY_CHOICES}),
            "function New-EwPickerForm",
            ("function New-EwInputForm", "function New-EwConsensusPlanForm"),
        ),
        "consensus_plan": (
            keys_dialog_win.build_consensus_plan_script(),
            "function New-EwConsensusPlanForm",
            ("function New-EwPickerForm", "function New-EwInputForm"),
        ),
    }
    for choice in VALID_KEY_CHOICES:
        production[f"input_{choice}"] = (
            keys_dialog_win.build_input_script(choice),
            "function New-EwInputForm",
            ("function New-EwPickerForm", "function New-EwConsensusPlanForm"),
        )

    for name, (script, required_helper, forbidden_helpers) in production.items():
        assert required_helper in script, name
        for forbidden in forbidden_helpers:
            assert forbidden not in script, f"{name} must not bundle {forbidden}"
        argv = keys_dialog_win.build_powershell_argv(ps_exe, script)
        encoded_b64 = argv[-1]
        assert len(encoded_b64) < 20_000, f"{name} b64={len(encoded_b64)}"
        assert len(" ".join(argv)) < 20_000, f"{name} argv={len(' '.join(argv))}"


def _build_selftest_script() -> str:
    """Build a headless self-test script exercising the real WinForms builders without ShowDialog."""
    items_ps = keys_dialog_win._picker_items_literal({"openalex": True})
    winforms_helpers = (
        keys_dialog_win._PS_PICKER_HELPER
        + keys_dialog_win._PS_INPUT_HELPER
        + keys_dialog_win._PS_CONSENSUS_PLAN_HELPER
    )
    lines: list[str] = [
        keys_dialog_win._PS_PREAMBLE,
        keys_dialog_win._PS_LOAD_WINFORMS,
        winforms_helpers,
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
    for choice_id, _label in keys_dialog_win.PICKER_ITEMS:
        title, prompt, use_mask = keys_dialog_win._INPUT_SPECS[choice_id]
        mask_ps = "$true" if use_mask else "$false"
        sample_val = "student@example.org" if choice_id == "unpaywall" else "selftest-placeholder"
        lines.extend(
            [
                f"$useMask = {mask_ps}",
                f"$f_{choice_id} = New-EwInputForm -Title {keys_dialog_win._ps_single_quote(title)} "
                f"-Prompt {keys_dialog_win._ps_single_quote(prompt)} -useMask $useMask",
                "try {",
                f"    $f_{choice_id}.Tag.InputBox.Text = {keys_dialog_win._ps_single_quote(sample_val)}",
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


def _all_generated_scripts() -> dict[str, str]:
    scripts: dict[str, str] = {
        "picker_empty": keys_dialog_win.build_picker_script({}),
        "picker_some_saved": keys_dialog_win.build_picker_script(
            {"openalex": True, "consensus": True, "openrouter": True}
        ),
        "consensus_plan": keys_dialog_win.build_consensus_plan_script(),
        "selftest": _build_selftest_script(),
    }
    for choice in VALID_KEY_CHOICES:
        scripts[f"input_{choice}"] = keys_dialog_win.build_input_script(choice)
    return scripts


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell AST check runs on win32")
def test_windows_powershell_ast_parses_all_generated_scripts(tmp_path: Path) -> None:
    ps_exe = keys_dialog_win.resolve_powershell_exe()
    base_env = keys_dialog_win.build_child_env()
    assert all(k.casefold() != "psmodulepath" for k in base_env)
    check_script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$tokens = $null\n"
        "$errors = $null\n"
        "[System.Management.Automation.Language.Parser]::ParseFile("
        "$env:EW_CHECK_SCRIPT_PATH, [ref]$tokens, [ref]$errors) | Out-Null\n"
        "if ($errors -and $errors.Count -gt 0) {\n"
        "    $errors | ForEach-Object { [Console]::Error.WriteLine($_.Message) }\n"
        "    exit 1\n"
        "}\n"
    )
    check_file = tmp_path / "ast_check.ps1"
    check_file.write_text(check_script, encoding="utf-8")
    for name, script in _all_generated_scripts().items():
        script_file = tmp_path / f"{name}.ps1"
        script_file.write_text(script, encoding="utf-8")
        env = dict(base_env)
        env["EW_CHECK_SCRIPT_PATH"] = str(script_file)
        completed = subprocess.run(
            [
                str(ps_exe),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-STA",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(check_file),
            ],
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=env,
        )
        assert completed.returncode == 0, f"{name} failed AST parse: {completed.stderr}"


@pytest.mark.skipif(sys.platform != "win32", reason="Live WinForms self-test runs on win32")
def test_windows_live_winforms_selftest_roundtrip(tmp_path: Path) -> None:
    ps_exe = keys_dialog_win.resolve_powershell_exe()
    env = keys_dialog_win.build_child_env()
    assert all(k.casefold() != "psmodulepath" for k in env)
    script_file = tmp_path / "selftest.ps1"
    script_file.write_text(_build_selftest_script(), encoding="utf-8")
    completed = subprocess.run(
        [
            str(ps_exe),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-STA",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_file),
        ],
        shell=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    status, payload, reason = keys_dialog_win.parse_framed_json(completed.stdout)
    assert status == "ok", f"status={status} reason={reason} stdout={completed.stdout!r}"
    assert payload is not None
    assert payload["picker_single"] == {"status": "ok", "selected": ["openalex"]}
    assert payload["picker_multi"] == {"status": "ok", "selected": ["openalex", "consensus"]}
    assert payload["picker_cancel"] == {"status": "canceled"}
    for choice in MASKED_CHOICES:
        assert payload[f"input_{choice}"]["masked"] is True
        assert payload[f"input_{choice}"]["result"] == {
            "status": "ok",
            "value": "selftest-placeholder",
        }
    for choice in UNMASKED_CHOICES:
        assert payload[f"input_{choice}"]["masked"] is False
        assert payload[f"input_{choice}"]["result"]["status"] == "ok"
    assert payload["plan_free"] == {"status": "ok", "plan": "free"}
    assert payload["plan_paid"] == {"status": "ok", "plan": "paid"}
    assert payload["plan_cancel"] == {"status": "canceled"}
