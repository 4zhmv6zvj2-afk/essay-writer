"""Tests for the macOS native search-keys dialog helper and CLI wiring."""

from __future__ import annotations

import json
import re
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from essay_writer.install import mac_keys_dialog
from essay_writer.install.mac_keys_dialog import (
    DIALOG_TIMEOUT_SECONDS,
    OSASCRIPT_PATH,
    VALID_KEY_CHOICES,
    set_keys_via_mac_dialog,
)
from essay_writer.server import main as server_main
from essay_writer.workspace import known_paths
from essay_writer.workspace import paths as essay_paths

JARGON_RE = re.compile(
    r"\b(?:packs?|doors?|shelf|seats?|spine|canon|mint(?:ed)?|house|EQR|invent-forbid)\b",
    re.IGNORECASE,
)


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate Path.home(), ESSAY_WRITER_ROOT, and CLOUD_WORKSPACE under tmp_path."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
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
    for plat in ("linux", "win32"):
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
        "secrets_present": {
            "openalex": True,
            "unpaywall": True,
            "consensus": True,
            "consensus_plan": True,
        },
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
    assert stat.S_IMODE(dot_dir.stat().st_mode) == 0o700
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
    assert result["secrets_present"] == {
        "openalex": True,
        "unpaywall": True,
        "consensus": False,
        "consensus_plan": False,
    }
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
    assert stat.S_IMODE(home_secret.stat().st_mode) == 0o600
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
        "secrets_present": {
            "openalex": False,
            "unpaywall": False,
            "consensus": False,
            "consensus_plan": False,
        },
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
        "secrets_present": {
            "openalex": False,
            "unpaywall": False,
            "consensus": False,
            "consensus_plan": False,
        },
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
    assert mac_keys_dialog._PICKER_LABELS == (
        ("OpenAlex API key (free)", "openalex"),
        ("Unpaywall email (free PDFs)", "unpaywall"),
        ("Consensus API key (optional)", "consensus"),
    )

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
        assert "usage: essay-writer --set-keys [--key openalex|unpaywall|consensus]" in str(
            caught_bad.value
        )

    with pytest.raises(SystemExit) as caught_usage:
        server_main(["--not-a-flag"])
    assert "--set-keys [--key openalex|unpaywall|consensus]" in str(caught_usage.value)


def test_server_main_end_to_end_never_leaks_secret_to_stdout_or_stderr(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    raw_key = "oa-e2e-top-secret-999"
    runner = _ScriptedRunner([f"{raw_key}\n"])
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setattr(sys, "platform", "darwin")

    server_main(["--set-keys", "--key", "openalex"])

    captured = capsys.readouterr()
    assert raw_key not in captured.out
    assert raw_key not in captured.err
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["saved"] == ["openalex"]
    secret_file = isolated_home / ".essay-writer" / "setup.secrets.json"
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
    target_dir = known_paths.repo_root() / "src" / "essay_writer" / "nonexistent_keys_dir"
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
    assert saved_result["secrets_present"] == {
        "openalex": True,
        "unpaywall": True,
        "consensus": True,
        "consensus_plan": True,
    }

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
    assert mac_keys_dialog._PICKER_LABELS == (
        ("OpenAlex API key (free)", "openalex"),
        ("Unpaywall email (free PDFs)", "unpaywall"),
        ("Consensus API key (optional)", "consensus"),
    )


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
    assert result["secrets_present"] == {
        "openalex": True,
        "unpaywall": False,
        "consensus": False,
        "consensus_plan": False,
    }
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
    assert result["secrets_present"] == {
        "openalex": True,
        "unpaywall": True,
        "consensus": False,
        "consensus_plan": False,
    }
    serialized = json.dumps(result)
    for raw in (existing_email, oa_val, bad_email):
        assert raw not in serialized
    assert json.loads(secret_file.read_text(encoding="utf-8")) == {
        "ESSAY_WRITER_UNPAYWALL_EMAIL": existing_email,
        "OPENALEX_API_KEY": oa_val,
    }
