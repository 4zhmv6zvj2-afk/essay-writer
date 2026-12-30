"""Tests for the macOS native search-keys dialog helper and CLI wiring."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from essay_writer.install import mac_keys_dialog
from essay_writer.install.mac_keys_dialog import (
    DIALOG_TIMEOUT_SECONDS,
    OSASCRIPT_PATH,
    VALID_KEY_CHOICES,
    clear_saved_key,
    set_keys_via_mac_dialog,
)
from essay_writer.research import safe_url
from essay_writer.server import main as server_main
from essay_writer.workspace import durable
from essay_writer.workspace import paths as essay_paths

JARGON_RE = re.compile(
    r"\b(?:packs?|doors?|shelf|seats?|spine|canon|mint(?:ed)?|house|EQR|invent-forbid)\b",
    re.IGNORECASE,
)


EXPECTED_USAGE_CHOICES = "openalex|unpaywall|consensus|google_cloud|gemini|typesafe|openrouter"

EXPECTED_PICKER_LABELS = (
    ("OpenAlex API key (free)", "openalex"),
    ("Unpaywall email (free PDFs)", "unpaywall"),
    ("Consensus API key (optional)", "consensus"),
    ("Google Cloud Project (Gemini Decision 2)", "google_cloud"),
    ("Google AI Studio API key (Gemini Decision 2)", "gemini"),
    ("TypeSafe AI API key (Jev 1.16 text only)", "typesafe"),
    ("OpenRouter API key (auto-fallback models)", "openrouter"),
)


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


def _forbid_runner(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("subprocess runner must not be invoked")


class _ScriptedRunner:
    """Fake subprocess.run verifying static /usr/bin/osascript invocations."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> Any:
        assert cmd == [OSASCRIPT_PATH, "-"]
        assert kwargs.get("shell") is False
        assert kwargs.get("capture_output") is True
        assert kwargs.get("text") is True
        assert kwargs.get("check") is False
        assert kwargs.get("timeout") == DIALOG_TIMEOUT_SECONDS
        assert isinstance(kwargs.get("input"), str)
        self.calls.append({"cmd": cmd, **kwargs})
        if not self._responses:
            raise AssertionError("unexpected extra osascript call")
        nxt = self._responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        if isinstance(nxt, tuple):
            returncode, stdout, stderr = nxt
            return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)
        return SimpleNamespace(returncode=0, stdout=nxt, stderr="")


def test_refuses_non_macos_without_subprocess_or_files(isolated_home: Path) -> None:
    for plat in ("linux", "freebsd"):
        result = set_keys_via_mac_dialog(runner=_forbid_runner, platform=plat)
        assert result["ok"] is False
        assert result["saved"] == []
        assert result["secret_file_written"] is False
        assert isinstance(result.get("reason"), str) and result["reason"]
    assert not (isolated_home / ".essay-writer").exists()


def test_refuses_invalid_only_choice(isolated_home: Path) -> None:
    result = set_keys_via_mac_dialog(only="bogus", runner=_forbid_runner, platform="darwin")
    assert result["ok"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert not (isolated_home / ".essay-writer").exists()


@pytest.mark.parametrize(
    ("plan_button", "expected_paid"),
    [
        ("Free\n", "0"),
        ("Pro / Paid\n", "1"),
    ],
)
def test_full_multiselect_flow_saves_secrets_and_hides_keys(
    isolated_home: Path,
    plan_button: str,
    expected_paid: str,
) -> None:
    oa_val = "oa-secret-alpha-123"
    email_val = "student@example.org"
    con_val = "con-secret-beta-456"

    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\nConsensus API key (optional)\n",
            f"{oa_val}\n",
            f"{email_val}\n",
            f"{con_val}\n",
            plan_button,
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result == {
        "ok": True,
        "canceled": False,
        "saved": ["openalex", "unpaywall", "consensus"],
        "secret_file_written": True,
        "secrets_present": _empty_present(
            openalex=True,
            unpaywall=True,
            consensus=True,
            consensus_plan=True,
        ),
    }
    serialized = json.dumps(result)
    for raw in (oa_val, email_val, con_val):
        assert raw not in serialized

    assert len(runner.calls) == 5
    picker_script = runner.calls[0]["input"]
    oa_script = runner.calls[1]["input"]
    email_script = runner.calls[2]["input"]
    con_script = runner.calls[3]["input"]

    assert "Essay Writer — Search Keys" in picker_script
    assert "OpenAlex API key (free)" in picker_script
    assert "Unpaywall email (free PDFs)" in picker_script
    assert "Consensus API key (optional)" in picker_script
    assert "with hidden answer" in oa_script
    assert "with hidden answer" in con_script
    assert 'default answer ""' in email_script
    assert "with hidden answer" not in email_script

    dot_dir = isolated_home / ".essay-writer"
    secret_file = dot_dir / "setup.secrets.json"
    if os.name != "nt":
        assert stat.S_IMODE(dot_dir.stat().st_mode) == 0o700
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    stored = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored == {
        "OPENALEX_API_KEY": oa_val,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
        "CONSENSUS_API_KEY": con_val,
        "ESSAY_WRITER_CONSENSUS_PAID": expected_paid,
    }


def test_comma_separated_picker_output_parses_selected_items(isolated_home: Path) -> None:
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free), Unpaywall email (free PDFs)\n",
            "oa-comma-key\n",
            "comma@example.com\n",
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is True
    assert result["canceled"] is False
    assert result["saved"] == ["openalex", "unpaywall"]
    assert result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
    )
    stored = json.loads((isolated_home / ".essay-writer" / "setup.secrets.json").read_text())
    assert stored == {
        "OPENALEX_API_KEY": "oa-comma-key",
        "ESSAY_WRITER_UNPAYWALL_EMAIL": "comma@example.com",
    }


def test_single_item_only_skips_picker(isolated_home: Path) -> None:
    runner_oa = _ScriptedRunner(["oa-single\n"])
    res_oa = set_keys_via_mac_dialog(only="openalex", runner=runner_oa, platform="darwin")
    assert len(runner_oa.calls) == 1
    assert res_oa["saved"] == ["openalex"]

    runner_uw = _ScriptedRunner(["reader@example.net\n"])
    res_uw = set_keys_via_mac_dialog(only="unpaywall", runner=runner_uw, platform="darwin")
    assert len(runner_uw.calls) == 1
    assert res_uw["saved"] == ["unpaywall"]

    runner_con = _ScriptedRunner(["con-single\n", "Free\n"])
    res_con = set_keys_via_mac_dialog(only="consensus", runner=runner_con, platform="darwin")
    assert len(runner_con.calls) == 2
    assert res_con["saved"] == ["consensus"]


def test_preserves_mac_dir_and_existing_secrets(isolated_home: Path) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "ESSAY_WRITER_MAC_DIR": "/Users/student/Documents/Essay Bot",
                "OPENALEX_API_KEY": "existing-oa-key",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    runner = _ScriptedRunner(["fresh@example.org\n"])
    result = set_keys_via_mac_dialog(only="unpaywall", runner=runner, platform="darwin")

    assert result["ok"] is True
    assert result["saved"] == ["unpaywall"]
    assert result["secret_file_written"] is True
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    stored = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored == {
        "ESSAY_WRITER_MAC_DIR": "/Users/student/Documents/Essay Bot",
        "OPENALEX_API_KEY": "existing-oa-key",
        "ESSAY_WRITER_UNPAYWALL_EMAIL": "fresh@example.org",
    }


def test_respects_essay_writer_root_run_record(
    isolated_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_base = tmp_path / "run-store"
    app_dir = run_base / "app"
    app_dir.mkdir(parents=True)
    run_record = run_base / "setup.json"
    run_record.write_text(
        json.dumps(
            {
                "app_path": str(app_dir),
                "consensus_key": False,
                "unpaywall_email": False,
                "openalex_key": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(app_dir))

    runner = _ScriptedRunner(["oa-run-root\n"])
    result = set_keys_via_mac_dialog(only="openalex", runner=runner, platform="darwin")

    assert result["ok"] is True
    assert result["saved"] == ["openalex"]
    run_secret = run_base / "setup.secrets.json"
    assert run_secret.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(run_secret.stat().st_mode) == 0o600
    assert json.loads(run_secret.read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": "oa-run-root",
    }
    assert json.loads(run_record.read_text(encoding="utf-8"))["openalex_key"] is True
    assert not (isolated_home / ".essay-writer").exists()


def test_mirrors_beside_app_and_syncs_setup_json_booleans(
    isolated_home: Path, tmp_path: Path
) -> None:
    app_parent = tmp_path / "EssayWriter"
    app_dir = app_parent / "app"
    app_dir.mkdir(parents=True)

    home_dir = isolated_home / ".essay-writer"
    home_dir.mkdir(mode=0o700)
    home_record = home_dir / "setup.json"
    beside_record = app_parent / "setup.json"
    initial_record = {
        "app_path": str(app_dir),
        "app": str(app_dir),
        "kb1": str(app_parent / "KB1"),
        "consensus_key": False,
        "unpaywall_email": False,
        "openalex_key": False,
    }
    home_record.write_text(json.dumps(initial_record, indent=2) + "\n", encoding="utf-8")
    beside_record.write_text(json.dumps(initial_record, indent=2) + "\n", encoding="utf-8")

    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\n",
            "oa-mirror-key\n",
            "mirror@example.test\n",
        ]
    )
    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is True
    assert result["saved"] == ["openalex", "unpaywall"]

    home_secret = home_dir / "setup.secrets.json"
    beside_secret = app_parent / "setup.secrets.json"
    if os.name != "nt":
        assert stat.S_IMODE(home_secret.stat().st_mode) == 0o600
    if os.name != "nt":
        assert stat.S_IMODE(beside_secret.stat().st_mode) == 0o600
    assert home_secret.read_text(encoding="utf-8") == beside_secret.read_text(encoding="utf-8")

    for rec_path in (home_record, beside_record):
        updated = json.loads(rec_path.read_text(encoding="utf-8"))
        assert updated["openalex_key"] is True
        assert updated["unpaywall_email"] is True
        assert updated["consensus_key"] is False


@pytest.mark.parametrize(
    "picker_reply",
    [
        (1, "", "execution error: User canceled. (-128)"),
        (0, "false\n", ""),
    ],
)
def test_cancel_on_picker_writes_no_files(isolated_home: Path, picker_reply: Any) -> None:
    runner = _ScriptedRunner([picker_reply])
    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result == {
        "ok": True,
        "canceled": True,
        "saved": [],
        "secret_file_written": False,
        "secrets_present": _empty_present(),
    }
    assert not (isolated_home / ".essay-writer").exists()


@pytest.mark.parametrize(
    "plan_reply",
    [
        (1, "", "execution error: User canceled. (-128)"),
        (0, "Cancel\n", ""),
    ],
)
def test_cancel_on_consensus_plan_refuses_to_store_key_without_plan(
    isolated_home: Path, plan_reply: Any
) -> None:
    con_val = "con-unsaved-without-plan"
    runner_solo = _ScriptedRunner([f"{con_val}\n", plan_reply])
    solo = set_keys_via_mac_dialog(only="consensus", runner=runner_solo, platform="darwin")

    assert solo == {
        "ok": True,
        "canceled": True,
        "saved": [],
        "secret_file_written": False,
        "secrets_present": _empty_present(),
    }
    assert con_val not in json.dumps(solo)
    assert not (isolated_home / ".essay-writer").exists()

    runner_multi = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nConsensus API key (optional)\n",
            "oa-kept-key\n",
            f"{con_val}\n",
            plan_reply,
        ]
    )
    multi = set_keys_via_mac_dialog(runner=runner_multi, platform="darwin")
    assert multi["ok"] is True
    assert multi["canceled"] is False
    assert multi["saved"] == ["openalex"]
    assert multi["secret_file_written"] is True
    assert multi["secrets_present"]["consensus"] is False
    assert multi["secrets_present"]["consensus_plan"] is False
    stored = json.loads((isolated_home / ".essay-writer" / "setup.secrets.json").read_text())
    assert stored == {"OPENALEX_API_KEY": "oa-kept-key"}


@pytest.mark.parametrize(
    "bad_email",
    [
        "not-an-email",
        "bad email@example.invalid",
        "bad@example.invalid\tmore",
        "bad@example.invalid\x07",
        "@example.invalid",
        "student@",
        "a@b@example.invalid",
    ],
)
def test_invalid_unpaywall_email_fails_closed_without_echo(
    isolated_home: Path, bad_email: str
) -> None:
    runner = _ScriptedRunner([f"{bad_email}\n"])
    result = set_keys_via_mac_dialog(only="unpaywall", runner=runner, platform="darwin")

    assert result["ok"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert bad_email not in json.dumps(result)
    assert not (isolated_home / ".essay-writer").exists()


def test_headless_and_subprocess_failures_fail_closed_without_leaking_stdout(
    isolated_home: Path,
) -> None:
    secret_leak = "secret-on-stdout-do-not-leak"
    failures: list[Any] = [
        (1, secret_leak, "execution error: No user interaction allowed. (-1713)"),
        (2, secret_leak, "osascript error"),
        FileNotFoundError("/usr/bin/osascript"),
        subprocess.TimeoutExpired(cmd=[OSASCRIPT_PATH, "-"], timeout=DIALOG_TIMEOUT_SECONDS),
    ]
    for failure in failures:
        runner = _ScriptedRunner([failure])
        result = set_keys_via_mac_dialog(only="openalex", runner=runner, platform="darwin")
        assert result["ok"] is False
        assert result["saved"] == []
        assert result["secret_file_written"] is False
        assert isinstance(result.get("reason"), str) and result["reason"]
        assert secret_leak not in json.dumps(result)
    assert not (isolated_home / ".essay-writer").exists()


def test_applescripts_are_static_standardadditions_without_jargon(isolated_home: Path) -> None:
    oa_val = "oa-never-interpolated-xyz"
    email_val = "never-interpolated@example.org"
    con_val = "con-never-interpolated-xyz"
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\nConsensus API key (optional)\n",
            f"{oa_val}\n",
            f"{email_val}\n",
            f"{con_val}\n",
            "Free\n",
        ]
    )
    set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert runner.calls
    for call in runner.calls:
        script = call["input"]
        assert "tell application" not in script.casefold()
        assert not JARGON_RE.search(script), script
        for entered in (oa_val, email_val, con_val):
            assert entered not in script


def test_dialog_prompts_explain_usefulness_and_optionality_in_plain_language(
    isolated_home: Path,
) -> None:
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\nConsensus API key (optional)\n",
            "oa-plain-123\n",
            "plain@example.org\n",
            "con-plain-456\n",
            "Free\n",
        ]
    )
    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")
    assert result["ok"] is True
    assert len(runner.calls) == 5

    picker, oa, uw, con, plan = (call["input"].casefold() for call in runner.calls)

    # Picker order and labels stay clear and stable.
    assert mac_keys_dialog._PICKER_LABELS == EXPECTED_PICKER_LABELS

    # Every dialog states usefulness and optionality in plain language with zero jargon.
    assert "optional" in picker and "papers" in picker and "skip" in picker
    assert "optional" in oa and "daily search limit" in oa
    assert "optional" in uw and "free" in uw and "pdf" in uw
    assert "optional" in con and "academic search" in con
    assert "optional" in plan and "search limits" in plan
    for script in (picker, oa, uw, con, plan):
        assert not JARGON_RE.search(script), script


def test_server_main_cli_routing_exit_codes_and_usage(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorded_only: list[str | None] = []

    def _fake_dialog(*, only: str | None = None, **_kwargs: Any) -> dict[str, Any]:
        recorded_only.append(only)
        return {
            "ok": True,
            "canceled": False,
            "saved": [only] if only else [],
            "secret_file_written": bool(only),
            "secrets_present": {
                "openalex": only == "openalex",
                "unpaywall": only == "unpaywall",
                "consensus": only == "consensus",
                "consensus_plan": only == "consensus",
            },
        }

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.set_keys_via_mac_dialog", _fake_dialog
    )

    server_main(["--set-keys"])
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True

    for choice in VALID_KEY_CHOICES:
        server_main(["--set-keys", "--key", choice])
        out = json.loads(capsys.readouterr().out)
        assert out["saved"] == [choice]

    assert recorded_only == [None, *VALID_KEY_CHOICES]

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.set_keys_via_mac_dialog",
        lambda **_kwargs: {
            "ok": False,
            "canceled": False,
            "saved": [],
            "secret_file_written": False,
            "secrets_present": {
                "openalex": False,
                "unpaywall": False,
                "consensus": False,
                "consensus_plan": False,
            },
            "reason": "dialog failed",
        },
    )
    with pytest.raises(SystemExit) as caught_fail:
        server_main(["--set-keys"])
    assert caught_fail.value.code == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    for bad_args in (
        ["--set-keys", "--key"],
        ["--set-keys", "--key", "bad"],
        ["--set-keys", "--extra"],
    ):
        with pytest.raises(SystemExit) as caught_bad:
            server_main(bad_args)
        assert f"usage: essay-writer --set-keys [--key {EXPECTED_USAGE_CHOICES}]" in str(
            caught_bad.value
        )

    with pytest.raises(SystemExit) as caught_usage:
        server_main(["--not-a-flag"])
    assert f"--set-keys [--key {EXPECTED_USAGE_CHOICES}]" in str(caught_usage.value)


def test_server_main_end_to_end_never_leaks_secret_to_stdout_or_stderr(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    raw_key = "oa-e2e-top-secret-999"
    runner = _ScriptedRunner([f"{raw_key}\n"])
    monkeypatch.setattr(subprocess, "run", runner)
    if os.name == "nt":
        monkeypatch.setattr(durable, "_win32_locking_available", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")

    server_main(["--set-keys", "--key", "openalex"])

    captured = capsys.readouterr()
    assert raw_key not in captured.out
    assert raw_key not in captured.err
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["saved"] == ["openalex"]
    secret_file = isolated_home / ".essay-writer" / "setup.secrets.json"
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": raw_key}


def test_mac_keys_dialog_does_not_mirror_into_uploads_or_essay(workspace: Path) -> None:
    secret_path = workspace / ".essay-writer" / "setup.secrets.json"
    record_path = workspace / ".essay-writer" / "setup.json"
    record_path.parent.mkdir(parents=True, exist_ok=True)
    evil_app = workspace / "uploads" / "MOD1004AA" / "app"
    evil_app.mkdir(parents=True, exist_ok=True)
    record_path.write_text(json.dumps({"app_path": str(evil_app)}), encoding="utf-8")

    mac_keys_dialog._persist_updates(record_path, secret_path, {"CONSENSUS_API_KEY": "secret-val"})
    assert secret_path.is_file()
    assert not (evil_app.parent / "setup.secrets.json").exists()


def test_mac_keys_dialog_refuses_repo_mkdir(tmp_path: Path) -> None:
    target_dir = durable.repo_root() / "src" / "essay_writer" / "nonexistent_keys_dir"
    assert not target_dir.exists()
    with pytest.raises(mac_keys_dialog.RepoSaveRefused):
        mac_keys_dialog._persist_updates(
            tmp_path / "setup.json",
            target_dir / "setup.secrets.json",
            {"OPENALEX_API_KEY": "ok-123"},
        )
    assert not target_dir.exists()


def test_mac_keys_dialog_skips_beside_secret_mirror_without_setup_json(
    isolated_home: Path, tmp_path: Path
) -> None:
    mac_parent = tmp_path / "isolated-parent"
    mac_app = mac_parent / "app"
    mac_app.mkdir(parents=True)
    home_rec = isolated_home / ".essay-writer" / "setup.json"
    home_rec.parent.mkdir(parents=True, exist_ok=True)
    home_rec.write_text(json.dumps({"app_path": str(mac_app)}), encoding="utf-8")
    mirrored = mac_keys_dialog._persist_updates(
        home_rec,
        home_rec.parent / "setup.secrets.json",
        {"OPENALEX_API_KEY": "oa-123"},
    )
    assert mirrored is False
    assert not (mac_parent / "setup.secrets.json").exists()


def test_every_applescript_starts_with_bare_activate(isolated_home: Path) -> None:
    oa_val = "oa-activate-secret-123"
    email_val = "activate@example.org"
    con_val = "con-activate-secret-456"
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\nConsensus API key (optional)\n",
            f"{oa_val}\n",
            f"{email_val}\n",
            f"{con_val}\n",
            "Free\n",
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is True
    assert len(runner.calls) == 5
    for call in runner.calls:
        script = call["input"]
        assert script.startswith("activate\n"), script
        assert script.splitlines()[0] == "activate"
        assert "tell application" not in script.casefold()
        for entered in (oa_val, email_val, con_val):
            assert entered not in script


def test_picker_shows_saved_indicator_without_secret_interpolation(isolated_home: Path) -> None:
    # Fresh Mac: picker uses exact _PICKER_LABELS with no " — saved" indicator.
    fresh_runner = _ScriptedRunner([(0, "false\n", "")])
    fresh_result = set_keys_via_mac_dialog(runner=fresh_runner, platform="darwin")
    assert fresh_result["ok"] is True
    assert fresh_result["canceled"] is True
    fresh_picker = fresh_runner.calls[0]["input"]
    assert fresh_picker.startswith("activate\n")
    assert '"OpenAlex API key (free)"' in fresh_picker
    assert '"Unpaywall email (free PDFs)"' in fresh_picker
    assert '"Consensus API key (optional)"' in fresh_picker
    assert " — saved" not in fresh_picker

    # Existing secrets: saved helpers get " — saved" without interpolating raw secret values.
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    existing_oa = "oa-existing-top-secret-777"
    existing_email = "existing-secret@example.org"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": existing_oa,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": existing_email,
                "CONSENSUS_API_KEY": "   ",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    new_oa = "oa-updated-secret-888"
    new_con = "con-new-secret-999"
    saved_runner = _ScriptedRunner(
        [
            "OpenAlex API key (free) — saved\nConsensus API key (optional)\n",
            f"{new_oa}\n",
            f"{new_con}\n",
            "Free\n",
        ]
    )
    saved_result = set_keys_via_mac_dialog(runner=saved_runner, platform="darwin")

    assert saved_result["ok"] is True
    assert saved_result["canceled"] is False
    assert saved_result["saved"] == ["openalex", "consensus"]
    assert saved_result["secret_file_written"] is True
    assert saved_result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
        consensus=True,
        consensus_plan=True,
    )

    picker_script = saved_runner.calls[0]["input"]
    assert picker_script.startswith("activate\n")
    assert "tell application" not in picker_script.casefold()
    assert not JARGON_RE.search(picker_script), picker_script
    assert '"OpenAlex API key (free) — saved"' in picker_script
    assert '"Unpaywall email (free PDFs) — saved"' in picker_script
    assert '"Consensus API key (optional)"' in picker_script
    assert '"Consensus API key (optional) — saved"' not in picker_script
    for raw in (existing_oa, existing_email, new_oa, new_con):
        assert raw not in picker_script
        assert raw not in json.dumps(saved_result)

    stored = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored == {
        "OPENALEX_API_KEY": new_oa,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": existing_email,
        "CONSENSUS_API_KEY": new_con,
        "ESSAY_WRITER_CONSENSUS_PAID": "0",
    }

    # Re-opening when all three helpers are saved marks every entry with " — saved".
    all_saved_runner = _ScriptedRunner([(0, "false\n", "")])
    all_saved_result = set_keys_via_mac_dialog(runner=all_saved_runner, platform="darwin")
    assert all_saved_result["ok"] is True
    assert all_saved_result["canceled"] is True
    all_saved_picker = all_saved_runner.calls[0]["input"]
    assert all_saved_picker.startswith("activate\n")
    assert '"OpenAlex API key (free) — saved"' in all_saved_picker
    assert '"Unpaywall email (free PDFs) — saved"' in all_saved_picker
    assert '"Consensus API key (optional) — saved"' in all_saved_picker
    for raw in (new_oa, existing_email, new_con):
        assert raw not in all_saved_picker


@pytest.mark.parametrize(
    ("raw_output", "expected"),
    [
        ("OpenAlex API key (free)\n", ["openalex"]),
        ("OpenAlex API key (free) — saved\n", ["openalex"]),
        (
            "OpenAlex API key (free) — saved, Unpaywall email (free PDFs) — saved\n",
            ["openalex", "unpaywall"],
        ),
        (
            "Consensus API key (optional) — saved\nOpenAlex API key (free)\n",
            ["openalex", "consensus"],
        ),
        ("OpenAlex API key (free) — bogus\n", None),
        ("false\n", None),
    ],
)
def test_parse_picker_selection_accepts_plain_and_saved_labels(
    raw_output: str, expected: list[str] | None
) -> None:
    assert mac_keys_dialog._parse_picker_selection(raw_output) == expected
    assert mac_keys_dialog._PICKER_LABELS == EXPECTED_PICKER_LABELS


def test_invalid_unpaywall_email_preserves_earlier_valid_keys_and_syncs_setup_json(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    record_path = dot_dir / "setup.json"
    record_path.write_text(
        json.dumps(
            {
                "openalex_key": False,
                "unpaywall_email": False,
                "consensus_key": False,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    oa_val = "oa-valid-before-bad-email"
    bad_email = "bad email@example.invalid"
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\n",
            f"{oa_val}\n",
            f"{bad_email}\n",
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is False
    assert result["canceled"] is False
    assert result["saved"] == ["openalex"]
    assert result["secret_file_written"] is True
    assert result["secrets_present"] == _empty_present(openalex=True)
    reason = result.get("reason")
    assert isinstance(reason, str) and reason
    assert "unpaywall" in reason.casefold()
    assert "saved" in reason.casefold()
    assert not JARGON_RE.search(reason), reason

    serialized = json.dumps(result)
    assert oa_val not in serialized
    assert bad_email not in serialized

    secret_file = dot_dir / "setup.secrets.json"
    assert secret_file.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": oa_val,
    }

    updated_record = json.loads(record_path.read_text(encoding="utf-8"))
    assert updated_record["openalex_key"] is True
    assert updated_record["unpaywall_email"] is False
    assert updated_record["consensus_key"] is False


def test_invalid_unpaywall_email_after_skipped_openalex_remains_fail_closed(
    isolated_home: Path,
) -> None:
    bad_email = "not-valid-email"
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs)\n",
            (1, "", "execution error: User canceled. (-128)"),
            f"{bad_email}\n",
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is False
    assert result["canceled"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    assert bad_email not in json.dumps(result)
    assert not (isolated_home / ".essay-writer").exists()


def test_invalid_unpaywall_email_preserves_existing_valid_email_and_new_openalex(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    existing_email = "kept@example.org"
    secret_file.write_text(
        json.dumps({"ESSAY_WRITER_UNPAYWALL_EMAIL": existing_email}) + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    oa_val = "oa-new-kept-key"
    bad_email = "broken@"
    runner = _ScriptedRunner(
        [
            "OpenAlex API key (free)\nUnpaywall email (free PDFs) — saved\n",
            f"{oa_val}\n",
            f"{bad_email}\n",
        ]
    )

    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")

    assert result["ok"] is False
    assert result["saved"] == ["openalex"]
    assert result["secret_file_written"] is True
    assert result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
    )
    serialized = json.dumps(result)
    for raw in (existing_email, oa_val, bad_email):
        assert raw not in serialized
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "ESSAY_WRITER_UNPAYWALL_EMAIL": existing_email,
        "OPENALEX_API_KEY": oa_val,
    }


def _forbid_fetcher(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("network fetcher must not be invoked")


def test_clear_saved_key_removes_target_and_consensus_paid_preserves_others(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name == "nt":
        monkeypatch.setattr(durable, "_win32_locking_available", lambda: True)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(subprocess, "run", _forbid_runner)

    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    oa_val = "oa-secret-clear-111"
    email_val = "clear-test@example.org"
    con_val = "con-secret-clear-222"
    mac_dir = "/Users/student/Documents/Essay Bot"
    secret_file.write_text(
        json.dumps(
            {
                "ESSAY_WRITER_MAC_DIR": mac_dir,
                "OPENALEX_API_KEY": oa_val,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
                "CONSENSUS_API_KEY": con_val,
                "ESSAY_WRITER_CONSENSUS_PAID": "1",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    res_con = clear_saved_key("consensus")
    assert res_con == {
        "ok": True,
        "cleared": ["consensus"],
        "secret_file_written": True,
        "secrets_present": _empty_present(openalex=True, unpaywall=True),
    }
    serialized = json.dumps(res_con)
    for raw in (oa_val, email_val, con_val, mac_dir):
        assert raw not in serialized
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "ESSAY_WRITER_MAC_DIR": mac_dir,
        "OPENALEX_API_KEY": oa_val,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
    }

    res_oa = clear_saved_key("openalex")
    assert res_oa["ok"] is True
    assert res_oa["cleared"] == ["openalex"]
    assert res_oa["secret_file_written"] is True
    assert res_oa["secrets_present"]["openalex"] is False
    assert res_oa["secrets_present"]["unpaywall"] is True
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "ESSAY_WRITER_MAC_DIR": mac_dir,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
    }

    res_uw = clear_saved_key("unpaywall")
    assert res_uw["ok"] is True
    assert res_uw["cleared"] == ["unpaywall"]
    assert res_uw["secret_file_written"] is True
    assert res_uw["secrets_present"] == _empty_present()
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "ESSAY_WRITER_MAC_DIR": mac_dir,
    }


def test_clear_saved_key_syncs_setup_json_and_beside_app_mirror(
    isolated_home: Path,
    tmp_path: Path,
) -> None:
    app_parent = tmp_path / "EssayWriter"
    app_dir = app_parent / "app"
    app_dir.mkdir(parents=True)

    home_dir = isolated_home / ".essay-writer"
    home_dir.mkdir(mode=0o700)
    home_record = home_dir / "setup.json"
    beside_record = app_parent / "setup.json"
    initial_record = {
        "app_path": str(app_dir),
        "app": str(app_dir),
        "kb1": str(app_parent / "KB1"),
        "consensus_key": True,
        "unpaywall_email": True,
        "openalex_key": True,
    }
    home_record.write_text(json.dumps(initial_record, indent=2) + "\n", encoding="utf-8")
    beside_record.write_text(json.dumps(initial_record, indent=2) + "\n", encoding="utf-8")

    initial_secrets = {
        "OPENALEX_API_KEY": "oa-mirror-clear",
        "ESSAY_WRITER_UNPAYWALL_EMAIL": "mirror-clear@example.org",
        "CONSENSUS_API_KEY": "con-mirror-clear",
        "ESSAY_WRITER_CONSENSUS_PAID": "0",
    }
    home_secret = home_dir / "setup.secrets.json"
    beside_secret = app_parent / "setup.secrets.json"
    for sp in (home_secret, beside_secret):
        sp.write_text(json.dumps(initial_secrets, indent=2) + "\n", encoding="utf-8")
        sp.chmod(0o600)

    result = clear_saved_key("consensus")
    assert result["ok"] is True
    assert result["cleared"] == ["consensus"]
    assert result["secret_file_written"] is True
    assert result["mirrored_beside_app"] is True
    assert result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
    )

    if os.name != "nt":
        assert stat.S_IMODE(home_secret.stat().st_mode) == 0o600
    if os.name != "nt":
        assert stat.S_IMODE(beside_secret.stat().st_mode) == 0o600
    assert home_secret.read_text(encoding="utf-8") == beside_secret.read_text(encoding="utf-8")
    assert json.loads(beside_secret.read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": "oa-mirror-clear",
        "ESSAY_WRITER_UNPAYWALL_EMAIL": "mirror-clear@example.org",
    }
    for rec_path in (home_record, beside_record):
        updated = json.loads(rec_path.read_text(encoding="utf-8"))
        assert updated["openalex_key"] is True
        assert updated["unpaywall_email"] is True
        assert updated["consensus_key"] is False


def test_clear_saved_key_is_idempotent_when_absent(isolated_home: Path) -> None:
    empty_res = clear_saved_key("openalex")
    assert empty_res == {
        "ok": True,
        "cleared": [],
        "secret_file_written": False,
        "secrets_present": _empty_present(),
    }
    assert not (isolated_home / ".essay-writer").exists()

    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(json.dumps({"OPENALEX_API_KEY": "oa-only"}) + "\n", encoding="utf-8")
    secret_file.chmod(0o600)

    absent_res = clear_saved_key("unpaywall")
    assert absent_res == {
        "ok": True,
        "cleared": [],
        "secret_file_written": False,
        "secrets_present": _empty_present(openalex=True),
    }
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": "oa-only"}

    first_clear = clear_saved_key("openalex")
    assert first_clear["cleared"] == ["openalex"]
    assert first_clear["secret_file_written"] is True
    second_clear = clear_saved_key("openalex")
    assert second_clear["ok"] is True
    assert second_clear["cleared"] == []
    assert second_clear["secret_file_written"] is False


def test_clear_saved_key_refuses_invalid_choice(isolated_home: Path) -> None:
    result = clear_saved_key("bogus")
    assert result["ok"] is False
    assert result["cleared"] == []
    assert result["secret_file_written"] is False
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert not (isolated_home / ".essay-writer").exists()


def test_clear_saved_key_respects_essay_writer_root(
    isolated_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_base = tmp_path / "run-clear-store"
    app_dir = run_base / "app"
    app_dir.mkdir(parents=True)
    run_record = run_base / "setup.json"
    run_record.write_text(
        json.dumps(
            {
                "app_path": str(app_dir),
                "openalex_key": True,
                "unpaywall_email": False,
                "consensus_key": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    run_secret = run_base / "setup.secrets.json"
    run_secret.write_text(json.dumps({"OPENALEX_API_KEY": "oa-root-secret"}) + "\n")
    run_secret.chmod(0o600)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(app_dir))

    result = clear_saved_key("openalex")
    assert result["ok"] is True
    assert result["cleared"] == ["openalex"]
    assert result["secret_file_written"] is True
    assert json.loads(run_secret.read_text(encoding="utf-8")) == {}
    assert json.loads(run_record.read_text(encoding="utf-8"))["openalex_key"] is False
    assert not (isolated_home / ".essay-writer").exists()


def test_clear_saved_key_write_failure_fails_closed(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(json.dumps({"OPENALEX_API_KEY": "oa-write-fail"}) + "\n")
    secret_file.chmod(0o600)

    def _boom(*_args: Any, **_kwargs: Any) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr(mac_keys_dialog, "_persist_updates", _boom)
    result = clear_saved_key("openalex")
    assert result["ok"] is False
    assert result["cleared"] == []
    assert result["secret_file_written"] is False
    assert result["secrets_present"]["openalex"] is True
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert "oa-write-fail" not in json.dumps(result)


def test_test_saved_keys_unconfigured_skips_network(isolated_home: Path) -> None:
    all_res = mac_keys_dialog.test_saved_keys(fetcher=_forbid_fetcher)
    assert all_res["ok"] is True
    assert all_res["secrets_present"] == _empty_present()
    assert set(all_res["results"].keys()) == set(VALID_KEY_CHOICES)
    for choice in VALID_KEY_CHOICES:
        entry = all_res["results"][choice]
        assert entry["configured"] is False
        assert entry["status"] == "not_configured"
        assert isinstance(entry["message"], str) and entry["message"]
        assert not JARGON_RE.search(entry["message"]), entry["message"]

    single_res = mac_keys_dialog.test_saved_keys(only="unpaywall", fetcher=_forbid_fetcher)
    assert single_res["ok"] is True
    assert list(single_res["results"].keys()) == ["unpaywall"]
    assert single_res["results"]["unpaywall"]["status"] == "not_configured"


def test_test_saved_keys_refuses_invalid_only_choice(isolated_home: Path) -> None:
    result = mac_keys_dialog.test_saved_keys(only="bogus", fetcher=_forbid_fetcher)
    assert result["ok"] is False
    assert result["results"] == {}
    assert isinstance(result.get("reason"), str) and result["reason"]


def test_test_saved_keys_probes_all_helpers_with_expected_requests(isolated_home: Path) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    oa_val = "oa-probe-secret-777"
    email_val = "probe-user@example.org"
    con_val = "con-probe-secret-888"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": oa_val,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
                "CONSENSUS_API_KEY": con_val,
                "ESSAY_WRITER_CONSENSUS_PAID": "0",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    seen_calls: list[dict[str, Any]] = []

    def _ok_fetcher(url: str, **kwargs: Any) -> safe_url.Response:
        seen_calls.append({"url": url, **kwargs})
        return safe_url.Response(200, {}, b'{"ok":true}')

    result = mac_keys_dialog.test_saved_keys(fetcher=_ok_fetcher)
    assert result["ok"] is True
    assert result["secrets_present"] == _empty_present(
        openalex=True,
        unpaywall=True,
        consensus=True,
        consensus_plan=True,
    )
    assert len(seen_calls) == 3

    oa_call, uw_call, con_call = seen_calls
    assert oa_call["url"].startswith("https://api.openalex.org/works?")
    oa_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(oa_call["url"]).query)
    assert oa_qs["api_key"] == [oa_val]
    assert oa_qs["per_page"] == ["1"]
    assert oa_call["headers"]["User-Agent"] == "essay-writer"
    assert oa_call["max_attempts"] == 1
    assert 0 < oa_call["timeout"] <= 15.0

    assert uw_call["url"].startswith("https://api.unpaywall.org/v2/")
    uw_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(uw_call["url"]).query)
    assert uw_qs["email"] == [email_val]
    assert uw_call["headers"]["User-Agent"] == "essay-writer"
    assert uw_call["max_attempts"] == 1

    assert con_call["url"].startswith("https://api.consensus.app/v1/search?")
    assert con_call["headers"]["x-api-key"] == con_val
    assert con_call["headers"]["User-Agent"] == "essay-writer"
    assert con_val not in con_call["url"]
    assert con_call["max_attempts"] == 1

    for choice in ("openalex", "unpaywall", "consensus"):
        entry = result["results"][choice]
        assert entry["configured"] is True
        assert entry["status"] == "ok"
        assert isinstance(entry["message"], str) and entry["message"]
        assert not JARGON_RE.search(entry["message"]), entry["message"]
    for choice in ("google_cloud", "gemini", "openrouter"):
        assert result["results"][choice]["status"] == "not_configured"

    serialized = json.dumps(result)
    for raw in (oa_val, email_val, con_val, "api_key=", "email="):
        assert raw not in serialized


@pytest.mark.parametrize(
    ("outcome", "expected_status"),
    [
        (safe_url.Response(401, {}, b'{"error":"invalid api_key"}'), "unauthorized"),
        (safe_url.Response(403, {}, b'{"error":"forbidden"}'), "unauthorized"),
        (
            urllib.error.HTTPError(
                "https://api.openalex.org/works?api_key=oa-leak-test-999",
                401,
                "Unauthorized for oa-leak-test-999",
                {},  # type: ignore[arg-type]
                None,
            ),
            "unauthorized",
        ),
        (safe_url.Response(429, {}, b'{"error":"usage limit"}'), "rate_limited"),
        (safe_url.GaveUp(safe_url.RATE_COPY), "rate_limited"),
        (safe_url.Response(500, {}, b"internal error"), "error"),
        (safe_url.Response(422, {}, b"bad email leak-email@example.org"), "error"),
        (TimeoutError("timed out oa-leak-test-999 leak-email@example.org"), "error"),
        (safe_url.GaveUp(safe_url.TIMEOUT_COPY), "error"),
        (
            safe_url.BlockedURL("blocked https://api.openalex.org/works?api_key=oa-leak-test-999"),
            "error",
        ),
        (
            urllib.error.URLError(
                "network down for leak-email@example.org?api_key=oa-leak-test-999"
            ),
            "error",
        ),
    ],
)
def test_test_saved_keys_classifies_failures_without_leaking_secrets(
    isolated_home: Path,
    outcome: Any,
    expected_status: str,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    oa_val = "oa-leak-test-999"
    email_val = "leak-email@example.org"
    con_val = "con-leak-test-999"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": oa_val,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": email_val,
                "CONSENSUS_API_KEY": con_val,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    def _failing_fetcher(_url: str, **_kwargs: Any) -> Any:
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    result = mac_keys_dialog.test_saved_keys(fetcher=_failing_fetcher)
    assert result["ok"] is False
    for choice in ("openalex", "unpaywall", "consensus"):
        entry = result["results"][choice]
        assert entry["configured"] is True
        assert entry["status"] == expected_status
        assert isinstance(entry["message"], str) and entry["message"]
        assert not JARGON_RE.search(entry["message"]), entry["message"]

    serialized = json.dumps(result)
    for sensitive in (oa_val, email_val, con_val, "api_key=", "email=", "x-api-key"):
        assert sensitive not in serialized


def test_test_saved_keys_mixed_configured_and_unconfigured_ok_logic(isolated_home: Path) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps({"OPENALEX_API_KEY": "oa-mixed-ok"}) + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    calls: list[str] = []

    def _mixed_fetcher(url: str, **_kwargs: Any) -> safe_url.Response:
        calls.append(url)
        if "consensus.app" in url:
            return safe_url.Response(401, {}, b"")
        return safe_url.Response(200, {}, b"{}")

    res_pass = mac_keys_dialog.test_saved_keys(fetcher=_mixed_fetcher)
    assert res_pass["ok"] is True
    assert len(calls) == 1
    assert res_pass["results"]["openalex"]["status"] == "ok"
    assert res_pass["results"]["unpaywall"]["status"] == "not_configured"
    assert res_pass["results"]["consensus"]["status"] == "not_configured"

    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": "oa-mixed-ok",
                "CONSENSUS_API_KEY": "con-mixed-bad",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    calls.clear()
    res_fail = mac_keys_dialog.test_saved_keys(fetcher=_mixed_fetcher)
    assert res_fail["ok"] is False
    assert len(calls) == 2
    assert res_fail["results"]["openalex"]["status"] == "ok"
    assert res_fail["results"]["unpaywall"]["status"] == "not_configured"
    assert res_fail["results"]["consensus"]["status"] == "unauthorized"


def test_test_saved_keys_default_fetcher_routes_through_safe_url(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(json.dumps({"OPENALEX_API_KEY": "oa-safe-url-check"}) + "\n")
    secret_file.chmod(0o600)

    routed: list[str] = []

    def _fake_open_url(url: str, **_kwargs: Any) -> safe_url.Response:
        routed.append(url)
        return safe_url.Response(200, {}, b"{}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)
    result = mac_keys_dialog.test_saved_keys(only="openalex")
    assert result["ok"] is True
    assert result["results"]["openalex"]["status"] == "ok"
    assert len(routed) == 1
    assert routed[0].startswith("https://api.openalex.org/works?")


def test_server_main_clear_key_cli_routing_and_exit_codes(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorded_choices: list[str] = []

    def _fake_clear(choice: str) -> dict[str, Any]:
        recorded_choices.append(choice)
        return {
            "ok": True,
            "cleared": [choice],
            "secret_file_written": True,
            "secrets_present": {
                "openalex": False,
                "unpaywall": False,
                "consensus": False,
                "consensus_plan": False,
            },
        }

    monkeypatch.setattr("essay_writer.install.mac_keys_dialog.clear_saved_key", _fake_clear)

    for choice in VALID_KEY_CHOICES:
        server_main(["--clear-key", choice])
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["cleared"] == [choice]
    assert recorded_choices == list(VALID_KEY_CHOICES)

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.clear_saved_key",
        lambda _choice: {
            "ok": False,
            "cleared": [],
            "secret_file_written": False,
            "secrets_present": {
                "openalex": False,
                "unpaywall": False,
                "consensus": False,
                "consensus_plan": False,
            },
            "reason": "write failed",
        },
    )
    with pytest.raises(SystemExit) as caught_fail:
        server_main(["--clear-key", "openalex"])
    assert caught_fail.value.code == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    for bad_args in (
        ["--clear-key"],
        ["--clear-key", "bad"],
        ["--clear-key", "openalex", "--extra"],
        ["--clear-key", "--key", "openalex"],
    ):
        with pytest.raises(SystemExit) as caught_bad:
            server_main(bad_args)
        assert caught_bad.value.code == 2
        captured = capsys.readouterr()
        assert f"usage: essay-writer --clear-key {EXPECTED_USAGE_CHOICES}" in captured.err


def test_server_main_test_keys_cli_routing_and_exit_codes(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorded_only: list[str | None] = []

    def _fake_test(*, only: str | None = None, **_kwargs: Any) -> dict[str, Any]:
        recorded_only.append(only)
        return {
            "ok": True,
            "results": {
                only or "openalex": {
                    "configured": False,
                    "status": "not_configured",
                    "message": "Not configured.",
                }
            },
            "secrets_present": {
                "openalex": False,
                "unpaywall": False,
                "consensus": False,
                "consensus_plan": False,
            },
        }

    monkeypatch.setattr("essay_writer.install.mac_keys_dialog.test_saved_keys", _fake_test)

    server_main(["--test-keys"])
    assert json.loads(capsys.readouterr().out)["ok"] is True

    for choice in VALID_KEY_CHOICES:
        server_main(["--test-keys", "--key", choice])
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert choice in out["results"]
    assert recorded_only == [None, *VALID_KEY_CHOICES]

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.test_saved_keys",
        lambda **_kwargs: {
            "ok": False,
            "results": {
                "openalex": {
                    "configured": True,
                    "status": "unauthorized",
                    "message": "Rejected.",
                }
            },
            "secrets_present": {
                "openalex": True,
                "unpaywall": False,
                "consensus": False,
                "consensus_plan": False,
            },
        },
    )
    with pytest.raises(SystemExit) as caught_fail:
        server_main(["--test-keys", "--key", "openalex"])
    assert caught_fail.value.code == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    for bad_args in (
        ["--test-keys", "--key"],
        ["--test-keys", "--key", "bad"],
        ["--test-keys", "--extra"],
        ["--test-keys", "openalex"],
    ):
        with pytest.raises(SystemExit) as caught_bad:
            server_main(bad_args)
        assert caught_bad.value.code == 2
        captured = capsys.readouterr()
        assert f"usage: essay-writer --test-keys [--key {EXPECTED_USAGE_CHOICES}]" in captured.err

    with pytest.raises(SystemExit) as caught_usage:
        server_main(["--not-a-flag"])
    usage_text = str(caught_usage.value)
    assert f"--clear-key {EXPECTED_USAGE_CHOICES}" in usage_text
    assert f"--test-keys [--key {EXPECTED_USAGE_CHOICES}]" in usage_text
    assert "--set-provider auto|google_cloud|gemini|typesafe|openrouter|local" in usage_text


def test_server_main_clear_and_test_end_to_end_never_leak_secrets(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    oa_val = "oa-cli-e2e-secret-555"
    con_val = "con-cli-e2e-secret-666"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": oa_val,
                "CONSENSUS_API_KEY": con_val,
                "ESSAY_WRITER_CONSENSUS_PAID": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    def _fake_open_url(url: str, **_kwargs: Any) -> safe_url.Response:
        if "consensus.app" in url:
            return safe_url.Response(401, {}, b'{"error":"invalid key"}')
        return safe_url.Response(200, {}, b"{}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    with pytest.raises(SystemExit) as caught_test:
        server_main(["--test-keys"])
    assert caught_test.value.code == 1
    captured_test = capsys.readouterr()
    for secret in (oa_val, con_val):
        assert secret not in captured_test.out
        assert secret not in captured_test.err
    test_payload = json.loads(captured_test.out)
    assert test_payload["ok"] is False
    assert test_payload["results"]["openalex"]["status"] == "ok"
    assert test_payload["results"]["consensus"]["status"] == "unauthorized"

    server_main(["--clear-key", "consensus"])
    captured_clear = capsys.readouterr()
    for secret in (oa_val, con_val):
        assert secret not in captured_clear.out
        assert secret not in captured_clear.err
    clear_payload = json.loads(captured_clear.out)
    assert clear_payload["ok"] is True
    assert clear_payload["cleared"] == ["consensus"]
    assert clear_payload["secrets_present"]["consensus"] is False
    assert clear_payload["secrets_present"]["consensus_plan"] is False

    server_main(["--test-keys"])
    captured_retest = capsys.readouterr()
    assert oa_val not in captured_retest.out
    assert json.loads(captured_retest.out)["ok"] is True


@pytest.mark.parametrize("choice", ["openalex", "consensus", "gemini", "openrouter"])
@pytest.mark.parametrize(
    "bad_key",
    [
        "bad key with space",
        "bad\tkey",
        "bad\nX-Injected: 1",
        "bad\rkey",
        "bad\x00key",
        "bad\x07key",
        "bad\x7fkey",
        "bad-key-é",
    ],
)
def test_invalid_api_keys_rejected_without_echo_in_dialog(
    isolated_home: Path, choice: str, bad_key: str
) -> None:
    runner = _ScriptedRunner([f"{bad_key}\n"])
    result = set_keys_via_mac_dialog(only=choice, runner=runner, platform="darwin")
    assert result["ok"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert not JARGON_RE.search(result["reason"])
    serialized = json.dumps(result)
    assert bad_key not in serialized
    assert "bad" not in serialized.casefold()
    assert not (isolated_home / ".essay-writer").exists()


def test_probe_helper_catches_value_error_without_leaking_secret(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    bad_secret = "con-bad-secret-value\nX-Injected: 1"
    secret_file.write_text(
        json.dumps({"CONSENSUS_API_KEY": bad_secret}) + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    def _raise_val(_url: str, **_kwargs: Any) -> Any:
        raise ValueError(f"Invalid header value {bad_secret!r}")

    res = mac_keys_dialog.test_saved_keys(only="consensus", fetcher=_raise_val)
    assert res["ok"] is False
    assert res["results"]["consensus"]["status"] == "error"
    serialized = json.dumps(res)
    assert "con-bad-secret-value" not in serialized
    assert "X-Injected" not in serialized


def test_persist_updates_rolls_back_primary_on_mirror_write_failure(
    isolated_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_parent = tmp_path / "EssayWriter"
    app_dir = app_parent / "app"
    app_dir.mkdir(parents=True)

    home_dir = isolated_home / ".essay-writer"
    home_dir.mkdir(mode=0o700)
    home_record = home_dir / "setup.json"
    beside_record = app_parent / "setup.json"
    initial_record = {
        "app_path": str(app_dir),
        "app": str(app_dir),
        "kb1": str(app_parent / "KB1"),
        "consensus_key": False,
        "unpaywall_email": False,
        "openalex_key": True,
    }
    initial_record_text = json.dumps(initial_record, indent=2) + "\n"
    home_record.write_text(initial_record_text, encoding="utf-8")
    beside_record.write_text(initial_record_text, encoding="utf-8")

    home_secret = home_dir / "setup.secrets.json"
    beside_secret = app_parent / "setup.secrets.json"
    initial_secret_text = json.dumps({"OPENALEX_API_KEY": "oa-original"}, indent=2) + "\n"
    for sp in (home_secret, beside_secret):
        sp.write_text(initial_secret_text, encoding="utf-8")
        sp.chmod(0o600)

    real_write = mac_keys_dialog.setup_store.write_secret_text

    def _fail_on_mirror(path: Path, text: str) -> None:
        if path.resolve() == beside_secret.resolve():
            raise OSError("mirror read-only")
        real_write(path, text)

    monkeypatch.setattr(mac_keys_dialog.setup_store, "write_secret_text", _fail_on_mirror)

    runner = _ScriptedRunner(["con-new-secret\n", "Free\n"])
    result = set_keys_via_mac_dialog(only="consensus", runner=runner, platform="darwin")

    assert result["ok"] is False
    assert result["secret_file_written"] is False
    assert "con-new-secret" not in json.dumps(result)
    assert home_secret.read_text(encoding="utf-8") == initial_secret_text
    assert beside_secret.read_text(encoding="utf-8") == initial_secret_text
    assert home_record.read_text(encoding="utf-8") == initial_record_text
    assert beside_record.read_text(encoding="utf-8") == initial_record_text


# ---------------------------------------------------------------------------
# Decision Reranker Choices: google_cloud, gemini, openrouter
# ---------------------------------------------------------------------------


def test_picker_labels_have_no_commas_quotes_backslashes_and_parse_all_six() -> None:
    assert VALID_KEY_CHOICES == (
        "openalex",
        "unpaywall",
        "consensus",
        "google_cloud",
        "gemini",
        "typesafe",
        "openrouter",
    )
    assert mac_keys_dialog._PICKER_LABELS == EXPECTED_PICKER_LABELS
    for label, choice in mac_keys_dialog._PICKER_LABELS:
        assert "," not in label, label
        assert '"' not in label, label
        assert "\\" not in label, label
        assert not JARGON_RE.search(label), label
        assert choice in VALID_KEY_CHOICES
        if choice in {"google_cloud", "gemini", "openrouter"}:
            assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", label, re.IGNORECASE), label

    comma_all = ", ".join(label for label, _ in EXPECTED_PICKER_LABELS) + "\n"
    assert mac_keys_dialog._parse_picker_selection(comma_all) == list(VALID_KEY_CHOICES)

    saved_comma = (
        "Google Cloud Project (Gemini Decision 2) — saved, "
        "OpenRouter API key (auto-fallback models)\n"
    )
    assert mac_keys_dialog._parse_picker_selection(saved_comma) == ["google_cloud", "openrouter"]


def test_google_cloud_dialog_saves_offline_checks_adc_and_never_calls_gcloud(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(safe_url, "open_url", _forbid_fetcher)

    # 1. Missing ADC: Save succeeds offline, sets ESSAY_WRITER_DECISION_RERANK="1", reports adc_ready=False.
    runner_no_adc = _ScriptedRunner(["essay-student-2026\n"])
    res_no_adc = set_keys_via_mac_dialog(
        only="google_cloud", runner=runner_no_adc, platform="darwin"
    )
    assert res_no_adc["ok"] is True
    assert res_no_adc["canceled"] is False
    assert res_no_adc["saved"] == ["google_cloud"]
    assert res_no_adc["secret_file_written"] is True
    assert res_no_adc["secrets_present"] == _empty_present(google_cloud=True)
    assert res_no_adc["adc_ready"] is False
    assert "docs/decision-reranker-setup.md" in res_no_adc.get("next", "")
    assert "essay-student-2026" not in json.dumps(res_no_adc)

    script = runner_no_adc.calls[0]["input"]
    assert script.startswith("activate\n")
    assert "tell application" not in script.casefold()
    assert "with hidden answer" not in script
    assert "optional" in script.casefold()
    assert not JARGON_RE.search(script), script
    assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", script, re.IGNORECASE), script

    secret_file = isolated_home / ".essay-writer" / "setup.secrets.json"
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "GOOGLE_CLOUD_PROJECT": "essay-student-2026",
        "ESSAY_WRITER_DECISION_RERANK": "1",
    }

    # 2. Valid authorized_user ADC present: Save reports adc_ready=True and omits missing-ADC next note.
    gcloud_dir = isolated_home / ".config" / "gcloud"
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    (gcloud_dir / "application_default_credentials.json").write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid-local",
                "client_secret": "csec-local",
                "refresh_token": "rtok-local",
            }
        ),
        encoding="utf-8",
    )
    runner_with_adc = _ScriptedRunner(["123456789012\n"])
    res_with_adc = set_keys_via_mac_dialog(
        only="google_cloud", runner=runner_with_adc, platform="darwin"
    )
    assert res_with_adc["ok"] is True
    assert res_with_adc["adc_ready"] is True
    assert "next" not in res_with_adc
    assert "123456789012" not in json.dumps(res_with_adc)
    assert json.loads(secret_file.read_text(encoding="utf-8"))["GOOGLE_CLOUD_PROJECT"] == (
        "123456789012"
    )


@pytest.mark.parametrize(
    "bad_project",
    [
        "UPPER-CASE-123",
        "short",
        "-leading-dash",
        "trailing-dash-",
        "has space-123",
        "bad_underscore_1",
        "my-proj\nX-Injected: 1",
        "a" * 35,
    ],
)
def test_google_cloud_dialog_rejects_invalid_project_id_without_echo(
    isolated_home: Path,
    bad_project: str,
) -> None:
    runner = _ScriptedRunner([f"{bad_project}\n"])
    result = set_keys_via_mac_dialog(only="google_cloud", runner=runner, platform="darwin")
    assert result["ok"] is False
    assert result["saved"] == []
    assert result["secret_file_written"] is False
    assert isinstance(result.get("reason"), str) and result["reason"]
    assert bad_project not in json.dumps(result)
    assert not (isolated_home / ".essay-writer").exists()


def test_gemini_and_openrouter_dialogs_hide_input_and_save_opt_in(
    isolated_home: Path,
) -> None:
    gem_val = "gem-secret-dialog-12345"
    or_val = "or-secret-dialog-67890"
    runner = _ScriptedRunner(
        [
            (
                "Google AI Studio API key (Gemini Decision 2)\n"
                "OpenRouter API key (auto-fallback models)\n"
            ),
            f"{gem_val}\n",
            f"{or_val}\n",
        ]
    )
    result = set_keys_via_mac_dialog(runner=runner, platform="darwin")
    assert result == {
        "ok": True,
        "canceled": False,
        "saved": ["gemini", "openrouter"],
        "secret_file_written": True,
        "secrets_present": _empty_present(gemini=True, openrouter=True),
    }
    serialized = json.dumps(result)
    assert gem_val not in serialized
    assert or_val not in serialized

    assert len(runner.calls) == 3
    for dialog_call in runner.calls[1:]:
        script = dialog_call["input"]
        assert script.startswith("activate\n")
        assert "with hidden answer" in script
        assert "tell application" not in script.casefold()
        assert "optional" in script.casefold()
        assert not JARGON_RE.search(script), script
        assert not re.search(r"\b(?:hong\s+kong|hk|pro|ultra)\b", script, re.IGNORECASE), script

    secret_file = isolated_home / ".essay-writer" / "setup.secrets.json"
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "GEMINI_API_KEY": gem_val,
        "OPENROUTER_API_KEY": or_val,
        "ESSAY_WRITER_DECISION_RERANK": "1",
    }


def test_clear_saved_key_clears_decision_opt_in_only_when_no_decision_key_remains(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": "oa-keep-1",
                "GOOGLE_CLOUD_PROJECT": "essay-proj-123",
                "OPENROUTER_API_KEY": "or-key-456",
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    # Clearing openalex keeps decision keys and opt-in intact.
    res_oa = clear_saved_key("openalex")
    assert res_oa["ok"] is True
    assert res_oa["cleared"] == ["openalex"]
    stored_after_oa = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored_after_oa["ESSAY_WRITER_DECISION_RERANK"] == "1"

    # Clearing google_cloud while openrouter remains keeps ESSAY_WRITER_DECISION_RERANK.
    res_gcp = clear_saved_key("google_cloud")
    assert res_gcp["ok"] is True
    assert res_gcp["cleared"] == ["google_cloud"]
    assert res_gcp["secrets_present"] == _empty_present(openrouter=True)
    stored_after_gcp = json.loads(secret_file.read_text(encoding="utf-8"))
    assert "GOOGLE_CLOUD_PROJECT" not in stored_after_gcp
    assert stored_after_gcp["OPENROUTER_API_KEY"] == "or-key-456"
    assert stored_after_gcp["ESSAY_WRITER_DECISION_RERANK"] == "1"

    # Clearing the last decision key (openrouter) also removes ESSAY_WRITER_DECISION_RERANK.
    res_or = clear_saved_key("openrouter")
    assert res_or["ok"] is True
    assert res_or["cleared"] == ["openrouter"]
    assert res_or["secrets_present"] == _empty_present()
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {}


def test_clear_saved_key_cleans_orphaned_decision_opt_in_when_no_decision_keys_exist(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": "oa-keep-orphan",
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    # Clearing a non-decision choice must not touch orphaned ESSAY_WRITER_DECISION_RERANK.
    res_unpaywall = clear_saved_key("unpaywall")
    assert res_unpaywall["ok"] is True
    assert res_unpaywall["cleared"] == []
    assert res_unpaywall["secret_file_written"] is False
    assert (
        json.loads(secret_file.read_text(encoding="utf-8"))["ESSAY_WRITER_DECISION_RERANK"] == "1"
    )

    # Clearing any decision choice removes the orphaned opt-in flag while preserving non-decision keys.
    res_orphan = clear_saved_key("google_cloud")
    assert res_orphan["ok"] is True
    assert res_orphan["cleared"] == ["google_cloud"]
    assert res_orphan["secret_file_written"] is True
    assert res_orphan["secrets_present"] == _empty_present(openalex=True)
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": "oa-keep-orphan",
    }

    # A second call is now an idempotent no-op.
    res_second = clear_saved_key("google_cloud")
    assert res_second["ok"] is True
    assert res_second["cleared"] == []
    assert res_second["secret_file_written"] is False


def test_test_saved_keys_decision_providers_use_free_endpoints_only(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subprocess, "run", _forbid_runner)

    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    gem_val = "gem-probe-secret-111"
    or_val = "or-probe-secret-222"
    proj_val = "essay-proj-9999"
    secret_file.write_text(
        json.dumps(
            {
                "GOOGLE_CLOUD_PROJECT": proj_val,
                "GEMINI_API_KEY": gem_val,
                "OPENROUTER_API_KEY": or_val,
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    # 1. Missing ADC: google_cloud returns adc_missing with ZERO network calls.
    res_missing_adc = mac_keys_dialog.test_saved_keys(only="google_cloud", fetcher=_forbid_fetcher)
    assert res_missing_adc["ok"] is False
    gc_missing = res_missing_adc["results"]["google_cloud"]
    assert gc_missing["configured"] is True
    assert gc_missing["status"] == "adc_missing"
    assert "docs/decision-reranker-setup.md" in gc_missing["message"]
    assert proj_val not in json.dumps(res_missing_adc)

    # 2. Symlink ADC: google_cloud returns offline error with ZERO network calls.
    gcloud_dir = isolated_home / ".config" / "gcloud"
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    real_adc = isolated_home / "real-adc.json"
    real_adc.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid-1",
                "client_secret": "csec-secret-1",
                "refresh_token": "rtok-secret-1",
            }
        ),
        encoding="utf-8",
    )
    adc_path = gcloud_dir / "application_default_credentials.json"
    adc_path.symlink_to(real_adc)
    res_sym = mac_keys_dialog.test_saved_keys(only="google_cloud", fetcher=_forbid_fetcher)
    assert res_sym["ok"] is False
    assert res_sym["results"]["google_cloud"]["status"] == "error"
    assert "docs/decision-reranker-setup.md" in res_sym["results"]["google_cloud"]["message"]

    # 3. Service-account ADC: google_cloud returns offline error with ZERO network calls.
    adc_path.unlink()
    adc_path.write_text(
        json.dumps({"type": "service_account", "client_email": "sa@example.invalid"}),
        encoding="utf-8",
    )
    res_sa = mac_keys_dialog.test_saved_keys(only="google_cloud", fetcher=_forbid_fetcher)
    assert res_sa["ok"] is False
    assert res_sa["results"]["google_cloud"]["status"] == "error"
    assert "docs/decision-reranker-setup.md" in res_sa["results"]["google_cloud"]["message"]

    # 4. Valid authorized_user ADC + gemini + openrouter: ONLY free probes, ZERO /decisions calls.
    adc_path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid-valid",
                "client_secret": "csec-secret-valid",
                "refresh_token": "rtok-secret-valid",
            }
        ),
        encoding="utf-8",
    )

    seen_calls: list[dict[str, Any]] = []
    oauth_token_secret = "oauth-access-token-never-echo-999"

    def _free_probe_fetcher(url: str, **kwargs: Any) -> safe_url.Response:
        seen_calls.append({"url": url, **kwargs})
        assert "/decisions" not in url
        if url == "https://oauth2.googleapis.com/token":
            return safe_url.Response(
                200,
                {"Content-Type": "application/json"},
                json.dumps({"access_token": oauth_token_secret, "expires_in": 3600}).encode(),
            )
        return safe_url.Response(200, {"Content-Type": "application/json"}, b'{"ok":true}')

    res_all = mac_keys_dialog.test_saved_keys(fetcher=_free_probe_fetcher)
    assert res_all["ok"] is True
    assert len(seen_calls) == 3

    gc_call, gem_call, or_call = seen_calls
    assert gc_call["url"] == "https://oauth2.googleapis.com/token"
    assert gc_call["method"] == "POST"
    assert gc_call["allowed_hosts"] == frozenset({"oauth2.googleapis.com"})
    assert gc_call["allow_redirects"] is False
    assert gc_call["max_attempts"] == 1
    assert gc_call["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert b"grant_type=refresh_token" in gc_call["data"]

    assert gem_call["url"] == "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
    assert gem_call["headers"]["x-goog-api-key"] == gem_val
    assert gem_val not in gem_call["url"]
    assert gem_call["allowed_hosts"] == frozenset({"generativelanguage.googleapis.com"})
    assert gem_call["allow_redirects"] is False
    assert gem_call["max_attempts"] == 1

    assert or_call["url"] == "https://openrouter.ai/api/v1/key"
    assert or_call["headers"]["Authorization"] == f"Bearer {or_val}"
    assert or_val not in or_call["url"]
    assert or_call["allowed_hosts"] == frozenset({"openrouter.ai"})
    assert or_call["allow_redirects"] is False
    assert or_call["max_attempts"] == 1

    for choice in ("google_cloud", "gemini", "openrouter"):
        assert res_all["results"][choice]["configured"] is True
        assert res_all["results"][choice]["status"] == "ok"

    serialized = json.dumps(res_all)
    for sensitive in (
        gem_val,
        or_val,
        proj_val,
        oauth_token_secret,
        "csec-secret-valid",
        "rtok-secret-valid",
    ):
        assert sensitive not in serialized


def test_test_saved_keys_rejects_malformed_saved_decision_values_without_network(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    bad_proj = "INVALID_PROJECT_ID"
    bad_gem = "gem-bad\nX-Injected: 1"
    bad_or = "or-bad key"
    secret_file.write_text(
        json.dumps(
            {
                "GOOGLE_CLOUD_PROJECT": bad_proj,
                "GEMINI_API_KEY": bad_gem,
                "OPENROUTER_API_KEY": bad_or,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    res = mac_keys_dialog.test_saved_keys(fetcher=_forbid_fetcher)
    assert res["ok"] is False
    for choice in ("google_cloud", "gemini", "openrouter"):
        assert res["results"][choice]["configured"] is True
        assert res["results"][choice]["status"] == "error"
    serialized = json.dumps(res)
    for raw in (bad_proj, bad_gem, bad_or, "X-Injected"):
        assert raw not in serialized


def test_set_decision_provider_cross_platform_local_pin_auto_and_mirrors(
    isolated_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subprocess, "run", _forbid_runner)
    monkeypatch.setattr(safe_url, "open_url", _forbid_fetcher)

    assert mac_keys_dialog.VALID_PROVIDER_PREFERENCES == (
        "auto",
        "google_cloud",
        "gemini",
        "typesafe",
        "openrouter",
        "local",
    )

    # Works cross-platform (linux, win32, darwin) without AppleScript or gcloud.
    for plat in ("linux", "win32", "darwin"):
        monkeypatch.setattr(sys, "platform", plat)
        bad_res = mac_keys_dialog.set_decision_provider("not_a_provider\nsecret")
        assert bad_res["ok"] is False
        assert bad_res["secret_file_written"] is False
        assert isinstance(bad_res.get("reason"), str) and bad_res["reason"]
        assert not JARGON_RE.search(bad_res["reason"]), bad_res["reason"]
        assert "not_a_provider" not in json.dumps(bad_res)
        assert not (isolated_home / ".essay-writer").exists()

    # Empty / whitespace provider rejected without writing anything.
    for empty_val in ("", "   "):
        res_empty = mac_keys_dialog.set_decision_provider(empty_val)
        assert res_empty["ok"] is False
        assert res_empty["secret_file_written"] is False
        assert not (isolated_home / ".essay-writer").exists()

    # Setting "auto" when no secrets file exists is a clean no-op with helpful note.
    res_auto_empty = mac_keys_dialog.set_decision_provider("auto")
    assert res_auto_empty["ok"] is True
    assert res_auto_empty["provider"] == "auto"
    assert res_auto_empty["secret_file_written"] is False
    assert res_auto_empty["decision_reranker"]["provider_preference"] == "auto"
    assert res_auto_empty["decision_reranker"]["enabled"] is False
    assert isinstance(res_auto_empty.get("note"), str) and res_auto_empty["note"]
    assert not (isolated_home / ".essay-writer").exists()

    # Set up beside-app mirror + saved keys for google_cloud and openrouter + openalex.
    app_parent = tmp_path / "EssayWriter"
    app_dir = app_parent / "app"
    app_dir.mkdir(parents=True)
    home_dir = isolated_home / ".essay-writer"
    home_dir.mkdir(mode=0o700)
    home_record = home_dir / "setup.json"
    beside_record = app_parent / "setup.json"
    rec = (
        json.dumps(
            {
                "app_path": str(app_dir),
                "app": str(app_dir),
                "kb1": str(app_parent / "KB1"),
                "openalex_key": False,
                "unpaywall_email": False,
                "consensus_key": False,
            },
            indent=2,
        )
        + "\n"
    )
    home_record.write_text(rec, encoding="utf-8")
    beside_record.write_text(rec, encoding="utf-8")

    home_secret = home_dir / "setup.secrets.json"
    beside_secret = app_parent / "setup.secrets.json"
    or_val = "or-provider-secret-999"
    oa_val = "oa-provider-secret-111"
    proj_val = "essay-proj-provider-1"
    home_secret.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": oa_val,
                "GOOGLE_CLOUD_PROJECT": proj_val,
                "OPENROUTER_API_KEY": or_val,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    home_secret.chmod(0o600)

    # Pinning "openrouter" on Linux sets provider + opt-in, mirrors beside app, and syncs record booleans.
    if os.name == "nt":
        monkeypatch.setattr(durable, "_win32_locking_available", lambda: True)
    monkeypatch.setattr(sys, "platform", "linux")
    res_or = mac_keys_dialog.set_decision_provider("OpenRouter")
    assert res_or["ok"] is True
    assert res_or["provider"] == "openrouter"
    assert res_or["secret_file_written"] is True
    assert res_or["mirrored_beside_app"] is True
    assert res_or["secrets_present"] == _empty_present(
        openalex=True, google_cloud=True, openrouter=True
    )
    assert res_or["decision_reranker"]["enabled"] is True
    assert res_or["decision_reranker"]["mode"] == "openrouter"
    assert res_or["decision_reranker"]["provider_preference"] == "openrouter"
    assert "note" not in res_or
    if os.name != "nt":
        assert stat.S_IMODE(home_secret.stat().st_mode) == 0o600
    if os.name != "nt":
        assert stat.S_IMODE(beside_secret.stat().st_mode) == 0o600
    for sensitive in (or_val, oa_val, proj_val, str(isolated_home), str(tmp_path)):
        assert sensitive not in json.dumps(res_or)
    assert json.loads(home_secret.read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": oa_val,
        "GOOGLE_CLOUD_PROJECT": proj_val,
        "OPENROUTER_API_KEY": or_val,
        "ESSAY_WRITER_DECISION_PROVIDER": "openrouter",
        "ESSAY_WRITER_DECISION_RERANK": "1",
    }
    assert json.loads(home_record.read_text(encoding="utf-8"))["openalex_key"] is True
    assert json.loads(beside_record.read_text(encoding="utf-8"))["openalex_key"] is True

    # Switching to "local" (and aliases "free" / "free_only" / "free-only") pauses onto local_only while keeping all saved keys intact.
    monkeypatch.setattr(sys, "platform", "win32")
    for raw_local in ("local", "free", "free_only", "free-only"):
        res_local = mac_keys_dialog.set_decision_provider(raw_local)
        assert res_local["ok"] is True
        assert res_local["provider"] == "local"
        assert res_local["secret_file_written"] is True
        assert res_local["decision_reranker"]["enabled"] is False
        assert res_local["decision_reranker"]["mode"] == "local_only"
        assert res_local["decision_reranker"]["provider_preference"] == "local"
        assert res_local["secrets_present"] == _empty_present(
            openalex=True, google_cloud=True, openrouter=True
        )
        assert "note" not in res_local
        stored_local = json.loads(home_secret.read_text(encoding="utf-8"))
        assert stored_local["GOOGLE_CLOUD_PROJECT"] == proj_val
        assert stored_local["OPENROUTER_API_KEY"] == or_val
        assert stored_local["ESSAY_WRITER_DECISION_PROVIDER"] == "local"

    # Switching to "google_ai_studio" normalizes to "gemini" and adds a note since no Gemini key is saved.
    res_gem = mac_keys_dialog.set_decision_provider("google_ai_studio")
    assert res_gem["ok"] is True
    assert res_gem["provider"] == "gemini"
    assert res_gem["secret_file_written"] is True
    assert res_gem["decision_reranker"]["enabled"] is False
    assert res_gem["decision_reranker"]["mode"] == "local_only"
    assert res_gem["decision_reranker"]["provider_preference"] == "gemini"
    assert "note" in res_gem and "gemini" in res_gem["note"].casefold()

    # Switching to "google_cloud" when ADC is missing includes a helpful note.
    res_gcp = mac_keys_dialog.set_decision_provider("google_cloud")
    assert res_gcp["ok"] is True
    assert res_gcp["provider"] == "google_cloud"
    assert res_gcp["decision_reranker"]["enabled"] is False
    assert res_gcp["decision_reranker"]["mode"] == "local_only"
    assert "note" in res_gcp

    # Switching back to "auto" removes ESSAY_WRITER_DECISION_PROVIDER and keeps ESSAY_WRITER_DECISION_RERANK="1".
    res_auto = mac_keys_dialog.set_decision_provider("auto")
    assert res_auto["ok"] is True
    assert res_auto["provider"] == "auto"
    assert res_auto["secret_file_written"] is True
    stored_auto = json.loads(home_secret.read_text(encoding="utf-8"))
    assert "ESSAY_WRITER_DECISION_PROVIDER" not in stored_auto
    assert stored_auto["ESSAY_WRITER_DECISION_RERANK"] == "1"
    assert res_auto["decision_reranker"]["provider_preference"] == "auto"
    assert res_auto["decision_reranker"]["mode"] == "openrouter"

    # Setting "auto" when only non-decision keys exist does NOT set ESSAY_WRITER_DECISION_RERANK="1".
    home_secret.write_text(
        json.dumps({"OPENALEX_API_KEY": oa_val, "ESSAY_WRITER_DECISION_PROVIDER": "local"}) + "\n",
        encoding="utf-8",
    )
    res_auto_no_dec = mac_keys_dialog.set_decision_provider("auto")
    assert res_auto_no_dec["ok"] is True
    assert res_auto_no_dec["secret_file_written"] is True
    assert json.loads(home_secret.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": oa_val}
    assert "note" in res_auto_no_dec


def test_clear_saved_key_also_clears_provider_preference_when_last_decision_key_removed(
    isolated_home: Path,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": "oa-keep",
                "GOOGLE_CLOUD_PROJECT": "essay-proj-keep",
                "OPENROUTER_API_KEY": "or-keep",
                "ESSAY_WRITER_DECISION_RERANK": "1",
                "ESSAY_WRITER_DECISION_PROVIDER": "openrouter",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    # Clearing one decision key while another remains preserves ESSAY_WRITER_DECISION_PROVIDER.
    res_partial = clear_saved_key("google_cloud")
    assert res_partial["ok"] is True
    stored_partial = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored_partial["ESSAY_WRITER_DECISION_PROVIDER"] == "openrouter"
    assert stored_partial["ESSAY_WRITER_DECISION_RERANK"] == "1"

    # Clearing the last decision key removes BOTH ESSAY_WRITER_DECISION_RERANK and ESSAY_WRITER_DECISION_PROVIDER.
    res_last = clear_saved_key("openrouter")
    assert res_last["ok"] is True
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": "oa-keep"}

    # Orphaned non-local ESSAY_WRITER_DECISION_PROVIDER with zero decision keys is cleaned up
    # by clearing any decision choice, while an explicit "local" pause is preserved.
    secret_file.write_text(
        json.dumps(
            {
                "OPENALEX_API_KEY": "oa-keep",
                "ESSAY_WRITER_DECISION_PROVIDER": "openrouter",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    res_non_dec = clear_saved_key("unpaywall")
    assert res_non_dec["secret_file_written"] is False
    assert (
        json.loads(secret_file.read_text(encoding="utf-8"))["ESSAY_WRITER_DECISION_PROVIDER"]
        == "openrouter"
    )

    res_orphan = clear_saved_key("gemini")
    assert res_orphan["ok"] is True
    assert res_orphan["secret_file_written"] is True
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": "oa-keep"}


def test_server_main_set_provider_cli_routing_and_exit_codes(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorded: list[str] = []

    def _fake_set_provider(provider: str) -> dict[str, Any]:
        recorded.append(provider)
        norm = (
            "gemini"
            if provider.strip().casefold() == "google_ai_studio"
            else provider.strip().casefold()
        )
        return {
            "ok": True,
            "provider": norm,
            "decision_reranker": {
                "enabled": False,
                "mode": "local_only",
                "provider_preference": norm,
                "google_cloud_project_present": False,
                "adc_present": False,
                "adc_authorized_user": False,
                "gemini_key_present": False,
                "openrouter_key_present": False,
            },
            "secret_file_written": True,
            "secrets_present": _empty_present(),
        }

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.set_decision_provider", _fake_set_provider
    )

    for choice in (
        *mac_keys_dialog.VALID_PROVIDER_PREFERENCES,
        "google_ai_studio",
        "OpenRouter",
        "free",
        "free_only",
    ):
        server_main(["--set-provider", choice])
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
    assert recorded == [
        *mac_keys_dialog.VALID_PROVIDER_PREFERENCES,
        "google_ai_studio",
        "OpenRouter",
        "free",
        "free_only",
    ]

    monkeypatch.setattr(
        "essay_writer.install.mac_keys_dialog.set_decision_provider",
        lambda _p: {
            "ok": False,
            "secret_file_written": False,
            "secrets_present": _empty_present(),
            "reason": "Could not write.",
        },
    )
    with pytest.raises(SystemExit) as caught_fail:
        server_main(["--set-provider", "local"])
    assert caught_fail.value.code == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    for bad_args in (
        ["--set-provider"],
        ["--set-provider", "bogus"],
        ["--set-provider", "local", "--extra"],
        ["--set-provider", "--key", "local"],
    ):
        with pytest.raises(SystemExit) as caught_bad:
            server_main(bad_args)
        assert caught_bad.value.code == 2
        captured = capsys.readouterr()
        assert (
            "usage: essay-writer --set-provider auto|google_cloud|gemini|typesafe|openrouter|local"
            in captured.err
        )


def test_clear_saved_key_removes_stale_provider_pin_and_preserves_explicit_local(
    isolated_home: Path,
) -> None:
    from essay_writer.decisions import adapter as decision_client

    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"

    # 1. Clearing the pinned provider removes the stale pin so remaining provider stays active under auto.
    secret_file.write_text(
        json.dumps(
            {
                "GOOGLE_CLOUD_PROJECT": "essay-proj-pinned",
                "OPENROUTER_API_KEY": "or-remaining-key",
                "ESSAY_WRITER_DECISION_RERANK": "1",
                "ESSAY_WRITER_DECISION_PROVIDER": "google_cloud",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    res_gc = clear_saved_key("google_cloud")
    assert res_gc["ok"] is True
    assert res_gc["cleared"] == ["google_cloud"]
    assert res_gc["secret_file_written"] is True
    stored_gc = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored_gc == {
        "OPENROUTER_API_KEY": "or-remaining-key",
        "ESSAY_WRITER_DECISION_RERANK": "1",
    }
    health_after_gc = decision_client.decision_reranker_health()
    assert health_after_gc["enabled"] is True
    assert health_after_gc["mode"] == "openrouter"
    assert health_after_gc["provider_preference"] == "auto"

    # 2. Alias pin ("google_ai_studio") pointing to cleared "gemini" is also removed.
    secret_file.write_text(
        json.dumps(
            {
                "GEMINI_API_KEY": "gem-pinned-key",
                "OPENROUTER_API_KEY": "or-remaining-key",
                "ESSAY_WRITER_DECISION_RERANK": "1",
                "ESSAY_WRITER_DECISION_PROVIDER": "google_ai_studio",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    res_gem = clear_saved_key("gemini")
    assert res_gem["ok"] is True
    assert res_gem["cleared"] == ["gemini"]
    stored_gem = json.loads(secret_file.read_text(encoding="utf-8"))
    assert "ESSAY_WRITER_DECISION_PROVIDER" not in stored_gem
    assert stored_gem["OPENROUTER_API_KEY"] == "or-remaining-key"
    assert stored_gem["ESSAY_WRITER_DECISION_RERANK"] == "1"

    # 3. Clearing the last decision key preserves an explicit "local" or "free_only" opt-out
    # while still removing ESSAY_WRITER_DECISION_RERANK.
    for local_val in ("local", "free_only"):
        secret_file.write_text(
            json.dumps(
                {
                    "OPENALEX_API_KEY": "oa-keep-local",
                    "OPENROUTER_API_KEY": "or-last-key",
                    "ESSAY_WRITER_DECISION_RERANK": "1",
                    "ESSAY_WRITER_DECISION_PROVIDER": local_val,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        res_last = clear_saved_key("openrouter")
        assert res_last["ok"] is True
        assert res_last["cleared"] == ["openrouter"]
        assert res_last["secret_file_written"] is True
        stored_last = json.loads(secret_file.read_text(encoding="utf-8"))
        assert stored_last == {
            "OPENALEX_API_KEY": "oa-keep-local",
            "ESSAY_WRITER_DECISION_PROVIDER": local_val,
        }
        health_local = decision_client.decision_reranker_health()
        assert health_local["enabled"] is False
        assert health_local["mode"] == "local_only"
        assert health_local["provider_preference"] == "local"

        # A subsequent clear of another decision choice leaves explicit local intact (no-op).
        res_noop = clear_saved_key("gemini")
        assert res_noop["ok"] is True
        assert res_noop["cleared"] == []
        assert res_noop["secret_file_written"] is False
        assert (
            json.loads(secret_file.read_text(encoding="utf-8"))["ESSAY_WRITER_DECISION_PROVIDER"]
            == local_val
        )


@pytest.mark.parametrize(
    ("choice", "env_key", "extra_replies"),
    [
        ("openalex", "OPENALEX_API_KEY", []),
        ("consensus", "CONSENSUS_API_KEY", ["Free\n"]),
        ("gemini", "GEMINI_API_KEY", []),
        ("openrouter", "OPENROUTER_API_KEY", []),
    ],
)
def test_set_keys_dialog_strips_outer_whitespace_and_rejects_embedded_controls(
    isolated_home: Path,
    choice: str,
    env_key: str,
    extra_replies: list[str],
) -> None:
    # Leading/trailing spaces and tabs around a pasted key are stripped before saving.
    clean_key = f"{choice}-trimmed-secret-789"
    padded_runner = _ScriptedRunner([f"  \t {clean_key} \t  \n", *extra_replies])
    res_ok = set_keys_via_mac_dialog(only=choice, runner=padded_runner, platform="darwin")
    assert res_ok["ok"] is True
    assert res_ok["canceled"] is False
    assert res_ok["saved"] == [choice]
    assert res_ok["secret_file_written"] is True
    assert clean_key not in json.dumps(res_ok)
    secret_file = isolated_home / ".essay-writer" / "setup.secrets.json"
    stored = json.loads(secret_file.read_text(encoding="utf-8"))
    assert stored[env_key] == clean_key

    # Whitespace-only input is treated as skipped/canceled without rewriting the file.
    prior_bytes = secret_file.read_bytes()
    ws_runner = _ScriptedRunner(["   \t  \n"])
    res_ws = set_keys_via_mac_dialog(only=choice, runner=ws_runner, platform="darwin")
    assert res_ws["ok"] is True
    assert res_ws["canceled"] is True
    assert res_ws["saved"] == []
    assert res_ws["secret_file_written"] is False
    assert secret_file.read_bytes() == prior_bytes

    # Embedded newlines, control chars, or inner spaces remain rejected even with outer padding.
    for bad_padded in (
        f"  {choice}-bad\nX-Injected: 1  ",
        f"  {choice}-bad\x00key  ",
        f"  {choice}-bad key  ",
    ):
        bad_runner = _ScriptedRunner([f"{bad_padded}\n"])
        res_bad = set_keys_via_mac_dialog(only=choice, runner=bad_runner, platform="darwin")
        assert res_bad["ok"] is False
        assert res_bad["saved"] == []
        assert res_bad["secret_file_written"] is False
        assert "X-Injected" not in json.dumps(res_bad)
        assert f"{choice}-bad" not in json.dumps(res_bad)
        assert secret_file.read_bytes() == prior_bytes


def test_set_decision_provider_surfaces_env_override_notes(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "OPENROUTER_API_KEY": "or-env-note-key",
                "GEMINI_API_KEY": "gem-env-note-key",
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)

    # 1. Explicit disable via ESSAY_WRITER_DECISION_RERANK (0/false/off/no) surfaces an override note.
    for off_val in ("0", "false", "off", "no", "FALSE"):
        monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", off_val)
        monkeypatch.delenv("ESSAY_WRITER_DECISION_PROVIDER", raising=False)
        res = mac_keys_dialog.set_decision_provider("openrouter")
        assert res["ok"] is True
        assert res["provider"] == "openrouter"
        assert res["decision_reranker"]["enabled"] is False
        note = res.get("note")
        assert isinstance(note, str) and note
        assert "ESSAY_WRITER_DECISION_RERANK" in note
        assert "override" in note.casefold()
        assert not JARGON_RE.search(note), note

    # 2. Differing ESSAY_WRITER_DECISION_PROVIDER in env surfaces an override note without leaking raw invalid values.
    monkeypatch.delenv("ESSAY_WRITER_DECISION_RERANK", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "local")
    res_diff = mac_keys_dialog.set_decision_provider("openrouter")
    assert res_diff["ok"] is True
    assert res_diff["decision_reranker"]["provider_preference"] == "local"
    assert res_diff["decision_reranker"]["enabled"] is False
    note_diff = res_diff.get("note")
    assert isinstance(note_diff, str) and note_diff
    assert "ESSAY_WRITER_DECISION_PROVIDER" in note_diff
    assert "override" in note_diff.casefold()
    assert not JARGON_RE.search(note_diff), note_diff

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "bogus_raw_env_secret")
    res_bogus_env = mac_keys_dialog.set_decision_provider("openrouter")
    assert res_bogus_env["ok"] is True
    note_bogus = res_bogus_env.get("note")
    assert isinstance(note_bogus, str) and note_bogus
    assert "ESSAY_WRITER_DECISION_PROVIDER" in note_bogus
    assert "bogus_raw_env_secret" not in json.dumps(res_bogus_env)

    # 3. Matching ESSAY_WRITER_DECISION_PROVIDER (including canonical alias) does NOT trigger an override note.
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_ai_studio")
    res_same = mac_keys_dialog.set_decision_provider("gemini")
    assert res_same["ok"] is True
    assert res_same["decision_reranker"]["mode"] == "gemini_api_key"
    assert "note" not in res_same

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "free_only")
    res_same_local = mac_keys_dialog.set_decision_provider("local")
    assert res_same_local["ok"] is True
    assert "note" not in res_same_local


@pytest.mark.parametrize(
    ("body", "expected_message"),
    [
        (
            b'{"data":{"free_model_daily_requests":37}}',
            "OpenRouter API key worked. 37 free requests left today.",
        ),
        (
            b'{"data":{"free_model_daily_requests":1}}',
            "OpenRouter API key worked. 1 free request left today.",
        ),
        (
            b'{"data":{"free_model_daily_requests":0}}',
            "OpenRouter API key worked, though your free request limit is currently reached.",
        ),
        (b"{}", "OpenRouter API key worked."),
        (b"not-json", "OpenRouter API key worked."),
        (b'{"data":{"free_model_daily_requests":"37"}}', "OpenRouter API key worked."),
        (b'{"data":{"free_model_daily_requests":true}}', "OpenRouter API key worked."),
    ],
)
def test_test_saved_keys_openrouter_formats_live_free_quota_without_stale_tiers(
    isolated_home: Path,
    body: bytes,
    expected_message: str,
) -> None:
    dot_dir = isolated_home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    or_val = "or-live-quota-test-secret"
    secret_file.write_text(json.dumps({"OPENROUTER_API_KEY": or_val}) + "\n", encoding="utf-8")
    secret_file.chmod(0o600)

    def _fetcher(url: str, **_kwargs: Any) -> safe_url.Response:
        assert url == "https://openrouter.ai/api/v1/key"
        return safe_url.Response(200, {"Content-Type": "application/json"}, body)

    res = mac_keys_dialog.test_saved_keys(only="openrouter", fetcher=_fetcher)
    assert res["ok"] is True
    entry = res["results"]["openrouter"]
    assert entry["status"] == "ok"
    assert entry["message"] == expected_message
    for forbidden in ("\u00b7", "\u2014", "\u2013", or_val):
        assert forbidden not in entry["message"]
    assert not JARGON_RE.search(entry["message"]), entry["message"]
