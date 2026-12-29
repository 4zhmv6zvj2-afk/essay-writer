"""Stamp and tag refusals, with git and the suite faked.

These tests do not run pytest, ruff, mypy, or the network. ``tag_release``
reads a stamp file and the git commands the fake records.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = ROOT / "tools" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tag_release = _load("_essay_writer_tag_release", "tag_release.py")
run_gates = tag_release.run_gates

HEAD = "e21f6ed9053afc9cafbd5fd792732dcc1984b2db"
OTHER = "0000000000000000000000000000000000000001"
NOW = datetime(2026, 11, 24, 4, 10, tzinfo=timezone(timedelta(hours=8)))
VERSIONS = {"python": "3.15.2", "ruff": "0.17.4", "mypy": "2.4.1"}


@pytest.fixture
def git_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    git_dir = tmp_path / "gitdir"
    repo = tmp_path / "repo"
    git_dir.mkdir()
    repo.mkdir()
    recorded: list[list[str]] = []
    state = {
        "git_dir": git_dir,
        "repo": repo,
        "recorded": recorded,
        "dirty": False,
        "head": HEAD,
        "branch": "main",
        "docs_code": 0,
        "docs_output": "ok\n",
        "tag_exists": False,
        "remote_tag": "",
        "fail_unknown": True,
    }

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        recorded.append(list(args))
        if args == ["git", "rev-parse", "--show-toplevel"]:
            return 0, f"{repo}\n"
        if args == ["git", "rev-parse", "--git-dir"]:
            return 0, f"{git_dir}\n"
        if args == ["git", "status", "--porcelain"]:
            return 0, " M src/essay_writer/dig.py\n" if state["dirty"] else ""
        if args == ["git", "rev-parse", "HEAD"]:
            return 0, f"{state['head']}\n"
        if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
            return 0, f"{state['branch']}\n"
        if args[:3] == ["git", "rev-parse", "--verify"]:
            return (0, f"{HEAD}\n") if state["tag_exists"] else (1, "")
        if args[:3] == ["git", "ls-remote", "--tags"]:
            return 0, str(state["remote_tag"])
        if args[:3] == ["git", "tag", "-a"]:
            return 0, ""
        if any(token.endswith("generate_docs.py") for token in args):
            return int(state["docs_code"]), str(state["docs_output"])
        if args and args[0] != "git":
            if state["fail_unknown"]:
                raise AssertionError(args)
            return 0, "ok\n"
        raise AssertionError(args)

    monkeypatch.setattr(run_gates, "command", fake)
    monkeypatch.setattr(run_gates, "now", lambda: NOW)
    monkeypatch.setattr(run_gates, "current_versions", lambda: dict(VERSIONS))
    monkeypatch.setattr(tag_release, "version_check", lambda tag, root: (0, ""))
    return state


def _write_stamp(git_dir: Path, **overrides: object) -> None:
    steps = {name: "pass" for name in run_gates.FULL_STEPS}
    body: dict[str, object] = {
        "head_sha": HEAD,
        "branch": "p05-local-gate",
        "mode": "full",
        "clean": True,
        "when": NOW.isoformat(),
        "python": VERSIONS["python"],
        "ruff": VERSIONS["ruff"],
        "mypy": VERSIONS["mypy"],
        "steps": steps,
    }
    extra_steps = overrides.pop("steps", None)
    body.update(overrides)
    if isinstance(extra_steps, dict):
        body["steps"] = extra_steps
    (git_dir / run_gates.STAMP_NAME).write_text(json.dumps(body), encoding="utf-8")


def _stamp_path(git_box: dict[str, object]) -> Path:
    return Path(str(git_box["git_dir"])) / run_gates.STAMP_NAME


def test_no_stamp_refuses(git_box: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    assert tag_release.main(["v1.2.3", "--dry-run"]) == 1
    assert "no gate stamp" in capsys.readouterr().err
    assert not _pushed(git_box)


def test_stamp_for_another_sha_refuses(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    _write_stamp(Path(str(git_box["git_dir"])), head_sha=OTHER)
    assert tag_release.main(["v1.2.3"]) == 1
    assert "different commit" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_dirty_tree_refuses(git_box: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    git_box["dirty"] = True
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3"]) == 1
    assert "the tree is dirty" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_stale_stamp_refuses(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    when = (NOW - timedelta(minutes=61)).isoformat()
    _write_stamp(Path(str(git_box["git_dir"])), when=when)
    assert tag_release.main(["v1.2.3"]) == 1
    assert "older than 60 minutes" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_fast_mode_refuses(git_box: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    _write_stamp(Path(str(git_box["git_dir"])), mode="fast")
    assert tag_release.main(["v1.2.3"]) == 1
    assert "mode is not full" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_failed_step_refuses(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    steps = {name: "pass" for name in run_gates.FULL_STEPS}
    steps["pytest"] = "fail"
    _write_stamp(Path(str(git_box["git_dir"])), steps=steps)
    assert tag_release.main(["v1.2.3"]) == 1
    assert "step pytest is not pass" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_version_check_failure_refuses(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_stamp(Path(str(git_box["git_dir"])))
    monkeypatch.setattr(
        tag_release,
        "version_check",
        lambda tag, root: (1, "Tag v1.2.3 does not match pyproject.toml version 1.2.2.\n"),
    )
    assert tag_release.main(["v1.2.3", "--dry-run"]) == 1
    assert "check_release_version" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_feature_branch_refuses(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    git_box["branch"] = "p05-local-gate"
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3"]) == 1
    assert "is not main" in capsys.readouterr().err
    assert not _tagged(git_box)


def test_main_branch_with_a_valid_stamp_creates_a_tag(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    git_box["branch"] = "main"
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3"]) == 0
    assert "branch main" in capsys.readouterr().out
    assert _tagged(git_box)


def test_allow_branch_creates_a_tag_off_main(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    git_box["branch"] = "p05-local-gate"
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3", "--allow-branch"]) == 0
    assert "allowed by --allow-branch" in capsys.readouterr().out
    assert _tagged(git_box)
    assert not _pushed(git_box)


def test_dry_run_on_an_allowed_branch_creates_nothing(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    git_box["branch"] = "p05-local-gate"
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3", "--allow-branch", "--dry-run"]) == 0
    assert "dry-run: no tag created" in capsys.readouterr().out
    assert not _tagged(git_box)


def test_valid_stamp_dry_run_creates_no_tag(
    git_box: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3", "--dry-run"]) == 0
    assert "dry-run: no tag created" in capsys.readouterr().out
    assert not _tagged(git_box)
    assert not _pushed(git_box)


def test_valid_stamp_creates_a_tag_and_does_not_push(
    git_box: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_stamp(Path(str(git_box["git_dir"])))
    assert tag_release.main(["v1.2.3"]) == 0
    out = capsys.readouterr().out
    assert "created annotated tag v1.2.3" in out
    assert "Dispatch the Release workflow" in out
    assert _tagged(git_box)
    assert not _pushed(git_box)
    message = next(args for args in _recorded(git_box) if args[:3] == ["git", "tag", "-a"])
    assert message[-1] == f"full gate stamp at {NOW.isoformat()}"


def test_run_gates_records_a_failed_step_and_writes_no_stamp(
    git_box: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_stamp(Path(str(git_box["git_dir"])))
    git_box["docs_code"] = 1
    git_box["docs_output"] = "\n".join(f"line {index}" for index in range(50))
    assert run_gates.main([]) == 1
    assert not _stamp_path(git_box).exists()
    out = capsys.readouterr().out
    assert "docs fail" in out
    assert "line 49" in out
    assert "line 0\n" not in out
    assert "gate failed at docs" in out


def test_run_gates_keeps_a_stamp_for_a_different_commit(git_box: dict[str, object]) -> None:
    _write_stamp(Path(str(git_box["git_dir"])), head_sha=OTHER)
    git_box["docs_code"] = 1
    git_box["docs_output"] = "docs broke\n"
    assert run_gates.main([]) == 1
    assert _stamp_path(git_box).is_file()


def test_allow_dirty_does_not_write_a_stamp(git_box: dict[str, object]) -> None:
    git_box["dirty"] = True
    git_box["fail_unknown"] = False
    assert run_gates.main(["--allow-dirty"]) == 0
    assert not _stamp_path(git_box).exists()


def test_run_gates_exits_2_outside_a_git_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        if args == ["git", "rev-parse", "--show-toplevel"]:
            return 128, "fatal: not a git repository\n"
        raise AssertionError(args)

    monkeypatch.setattr(run_gates, "command", fake)
    assert run_gates.main([]) == 2


def test_run_gates_uses_xdist_only_when_installed(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git_box["fail_unknown"] = False
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: object())
    assert run_gates.main(["--allow-dirty"]) == 0
    pytest_cmd = next(args for args in _recorded(git_box) if args[1:3] == ["-m", "pytest"])
    assert pytest_cmd[3:] == ["-q", "-n", "auto", "--dist=worksteal"]

    _recorded(git_box).clear()
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: None)
    assert run_gates.main(["--allow-dirty"]) == 0
    pytest_cmd_serial = next(args for args in _recorded(git_box) if args[1:3] == ["-m", "pytest"])
    assert pytest_cmd_serial[3:] == ["-q"]


def test_run_gates_full_runs_single_pass_coverage_and_sdist(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "coverage312" not in run_gates.FULL_STEPS
    assert run_gates.FULL_STEPS == run_gates.FAST_STEPS + (
        "dsh_node",
        "js_typecheck",
        "ui_browser",
        "sdist",
    )

    recorded: list[tuple[list[str], dict[str, str] | None]] = []

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        del cwd
        recorded.append((list(args), env))
        if args == ["git", "rev-parse", "--show-toplevel"]:
            return 0, f"{git_box['repo']}\n"
        if args == ["git", "rev-parse", "--git-dir"]:
            return 0, f"{git_box['git_dir']}\n"
        if args == ["git", "rev-parse", "HEAD"]:
            return 0, f"{HEAD}\n"
        if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
            return 0, "main\n"
        if args == ["git", "status", "--porcelain"]:
            return 0, " M src/essay_writer/dig.py\n" if git_box["dirty"] else ""
        return 0, "ok\n"

    repo = Path(str(git_box["repo"]))
    tsc_bin = (
        repo
        / "ui"
        / "sources"
        / "node_modules"
        / ".bin"
        / ("tsc.cmd" if os.name == "nt" else "tsc")
    )
    tsc_bin.parent.mkdir(parents=True)
    tsc_bin.write_text("", encoding="utf-8")
    expected_npm = [
        "npm.cmd" if os.name == "nt" else "npm",
        "--prefix",
        "ui/sources",
        "run",
        "typecheck",
    ]
    expected_tsc = _expected_tsc_argv(tsc_bin)

    git_box["dirty"] = True
    monkeypatch.setenv("ESSAY_WRITER_SKIP_SUBPROCESS_LINT_TESTS", "0")
    monkeypatch.setattr(run_gates, "command", fake)
    monkeypatch.setattr(run_gates, "_run_sdist", lambda root: (0, "sdist ok\n"))
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: object())
    assert run_gates.main(["--allow-dirty"]) == 0
    assert not any(args[:2] == ["node", "--test"] for args, _env in recorded)
    assert not any(args == expected_npm for args, _env in recorded)
    assert not any(args == expected_tsc for args, _env in recorded)

    recorded.clear()
    assert run_gates.main(["--full", "--allow-dirty"]) == 0
    assert not _stamp_path(git_box).exists()
    pytest_calls = [(args, env) for args, env in recorded if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_calls) == 1
    args, env = pytest_calls[0]
    assert args[1:] == [
        "-m",
        "pytest",
        "-q",
        "-n",
        "auto",
        "--dist=worksteal",
        "--cov=essay_writer",
        "--cov=camp_cite",
        "--cov=decision_model",
        "--cov=essay_ui",
        "--cov-report=term",
        "--cov-fail-under=83",
    ]
    assert env is not None
    assert env.get("ESSAY_WRITER_SKIP_SUBPROCESS_LINT_TESTS") == "1"
    assert not any(cmd[0] == "uv" for cmd, _env in recorded)
    assert any(
        cmd == ["node", "--test", "tests/dsh_bridge.test.mjs", "tests/dsh_launcher.test.mjs"]
        for cmd, _env in recorded
    )
    assert any(cmd == expected_npm for cmd, _env in recorded)
    assert any(cmd == expected_tsc for cmd, _env in recorded)
    ui_browser_calls = [
        (cmd, call_env)
        for cmd, call_env in recorded
        if cmd == ["node", "ui/sources/browser_test.mjs"]
    ]
    assert len(ui_browser_calls) == 1
    assert ui_browser_calls[0][1] is not None
    assert ui_browser_calls[0][1].get("ESSAY_WRITER_REQUIRE_UI_BROWSER") == "1"

    recorded.clear()
    git_box["dirty"] = False
    monkeypatch.setattr(
        run_gates.importlib.util,
        "find_spec",
        lambda name: None if name == "xdist" else object(),
    )
    assert run_gates.main(["--full"]) == 0
    pytest_serial = [args for args, _env in recorded if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_serial) == 1
    assert pytest_serial[0][3:] == ["-q", *run_gates.COVERAGE_ARGS]
    stamp = json.loads(_stamp_path(git_box).read_text(encoding="utf-8"))
    assert stamp["mode"] == "full"
    assert list(stamp["steps"]) == list(run_gates.FULL_STEPS)
    assert all(state == "pass" for state in stamp["steps"].values())


def _expected_tsc_argv(tsc_bin: Path) -> list[str]:
    return [
        str(tsc_bin),
        "--strict",
        "--noEmit",
        "--allowJs",
        "--checkJs",
        "--noUnusedLocals",
        "--noUnusedParameters",
        "--allowUnreachableCode",
        "false",
        "--module",
        "nodenext",
        "--moduleResolution",
        "nodenext",
        "--target",
        "es2022",
        "tools/dsh-types/dsh-bridge.d.ts",
        "src/essay_writer/install/dsh_plugin/assets/host.mjs",
        "src/essay_writer/install/dsh_plugin/assets/client.cjs",
        "src/essay_writer/install/dsh_plugin/assets/launcher.mjs",
    ]


def test_run_js_typecheck_hints_when_tsc_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        del cwd, env
        calls.append(list(args))
        return 0, "ok\n"

    monkeypatch.setattr(run_gates, "command", fake)
    code, output = run_gates._run_js_typecheck(tmp_path)
    assert code == 127
    assert "npm --prefix ui/sources ci --ignore-scripts" in output
    assert calls == []


def test_run_js_typecheck_uses_cmd_wrappers_on_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tsc_bin = tmp_path / "ui" / "sources" / "node_modules" / ".bin" / "tsc.cmd"
    tsc_bin.parent.mkdir(parents=True)
    tsc_bin.write_text("", encoding="utf-8")
    calls: list[list[str]] = []

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        del cwd, env
        calls.append(list(args))
        return 0, "ok\n"

    monkeypatch.setattr(run_gates.os, "name", "nt")
    monkeypatch.setattr(run_gates, "command", fake)
    code, _output = run_gates._run_js_typecheck(tmp_path)
    assert code == 0
    assert calls == [
        ["npm.cmd", "--prefix", "ui/sources", "run", "typecheck"],
        _expected_tsc_argv(tsc_bin),
    ]


@pytest.mark.parametrize(
    ("npm_code", "npm_output"),
    [(1, "type error\n"), (127, "npm not found\n")],
)
def test_run_js_typecheck_stops_on_npm_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    npm_code: int,
    npm_output: str,
) -> None:
    tsc_bin = (
        tmp_path
        / "ui"
        / "sources"
        / "node_modules"
        / ".bin"
        / ("tsc.cmd" if os.name == "nt" else "tsc")
    )
    tsc_bin.parent.mkdir(parents=True)
    tsc_bin.write_text("", encoding="utf-8")
    calls: list[list[str]] = []

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        del cwd, env
        calls.append(list(args))
        return npm_code, npm_output

    monkeypatch.setattr(run_gates, "command", fake)
    code, output = run_gates._run_js_typecheck(tmp_path)
    assert code == npm_code
    assert output == npm_output
    assert "npm --prefix ui/sources ci --ignore-scripts" not in output
    assert len(calls) == 1


def test_run_gates_full_exits_2_without_coverage_plugin(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del git_box
    monkeypatch.setattr(
        run_gates.importlib.util,
        "find_spec",
        lambda name: None if name == "coverage" else object(),
    )
    assert run_gates.main(["--full", "--allow-dirty"]) == 2
    assert "coverage" in capsys.readouterr().out

    monkeypatch.setattr(
        run_gates.importlib.util,
        "find_spec",
        lambda name: None if name == "pytest_cov" else object(),
    )
    assert run_gates.main(["--full", "--allow-dirty"]) == 2
    assert "pytest-cov" in capsys.readouterr().out


def test_run_sdist_uses_xdist_only_when_installed_and_skips_duplicate_lint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[tuple[list[str], dict[str, str] | None]] = []

    def fake(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        del cwd
        recorded.append((list(args), env))
        if args == ["git", "log", "-1", "--format=%ct"]:
            return 0, "1700000000\n"
        if args == ["git", "ls-files", "-z"]:
            return 0, "pyproject.toml\0"
        if len(args) >= 4 and args[1] == "tools/reproducible_build.py":
            outdir = Path(args[3])
            outdir.mkdir(parents=True, exist_ok=True)
            (outdir / "essay_writer-0.0.0.tar.gz").write_bytes(b"tar")
            (outdir / "essay_writer-0.0.0-py3-none-any.whl").write_bytes(b"same-wheel")
            return 0, ""
        if args[:2] == ["tar", "xzf"]:
            extract = Path(args[4])
            (extract / "pyproject.toml").write_text("", encoding="utf-8")
            for required in run_gates.SDIST_REQUIRED:
                target = extract / required
                if required.endswith(("fixtures",)):
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("", encoding="utf-8")
            return 0, ""
        if len(args) >= 6 and args[1:5] == ["-m", "build", "--no-isolation", "--wheel"]:
            outdir = Path(args[6])
            outdir.mkdir(parents=True, exist_ok=True)
            (outdir / "essay_writer-0.0.0-py3-none-any.whl").write_bytes(b"same-wheel")
            return 0, ""
        return 0, "ok\n"

    monkeypatch.setattr(run_gates, "command", fake)
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: object())
    code, _out = run_gates._run_sdist(tmp_path)
    assert code == 0
    pytest_calls = [(args, env) for args, env in recorded if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_calls) == 1
    assert pytest_calls[0][0][3:] == ["-q", "-n", "auto", "--dist=worksteal"]
    assert pytest_calls[0][1] is not None
    assert pytest_calls[0][1].get("ESSAY_WRITER_SKIP_SUBPROCESS_LINT_TESTS") == "1"

    recorded.clear()
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: None)
    code_serial, _out_serial = run_gates._run_sdist(tmp_path)
    assert code_serial == 0
    pytest_calls_serial = [(args, env) for args, env in recorded if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_calls_serial) == 1
    assert pytest_calls_serial[0][0][3:] == ["-q"]
    assert pytest_calls_serial[0][1] is not None
    assert pytest_calls_serial[0][1].get("ESSAY_WRITER_SKIP_SUBPROCESS_LINT_TESTS") == "1"


def _recorded(git_box: dict[str, object]) -> list[list[str]]:
    recorded = git_box["recorded"]
    assert isinstance(recorded, list)
    return recorded


def _tagged(git_box: dict[str, object]) -> bool:
    return any(args[:3] == ["git", "tag", "-a"] for args in _recorded(git_box))


def _pushed(git_box: dict[str, object]) -> bool:
    return any(args[:2] == ["git", "push"] for args in _recorded(git_box))


def test_run_gates_e2e_runs_contract_and_all_buckets_without_touching_stamp(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_gates.E2E_BUCKETS == (
        "lifecycle",
        "elicitation",
        "ui_app",
        "archive_recovery",
        "student_files",
    )
    _write_stamp(Path(str(git_box["git_dir"])))
    stamp_before = _stamp_path(git_box).read_text(encoding="utf-8")
    git_box["dirty"] = True
    git_box["fail_unknown"] = False
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: object())

    assert run_gates.main(["--e2e", "--allow-dirty", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["mode"] == "e2e"
    assert list(payload["steps"]) == ["contract", "e2e"]

    pytest_cmds = [args for args in _recorded(git_box) if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_cmds) == 2
    assert pytest_cmds[0][1:] == [
        "-m",
        "pytest",
        "-m",
        "contract",
        "-q",
        "-n",
        "auto",
        "--dist=worksteal",
    ]
    assert pytest_cmds[1][1:] == [
        "-m",
        "pytest",
        "-q",
        "-n",
        "auto",
        "--dist=worksteal",
        run_gates.E2E_TARGET,
    ]
    assert _stamp_path(git_box).read_text(encoding="utf-8") == stamp_before


def test_run_gates_e2e_only_filters_buckets_and_rejects_invalid_combinations(
    git_box: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    git_box["dirty"] = True
    git_box["fail_unknown"] = False
    monkeypatch.setattr(run_gates.importlib.util, "find_spec", lambda name: None)

    assert run_gates.main(["--e2e", "--only=elicitation,ui_app", "--allow-dirty"]) == 0
    pytest_cmds = [args for args in _recorded(git_box) if args[1:3] == ["-m", "pytest"]]
    assert len(pytest_cmds) == 2
    assert pytest_cmds[1][1:] == [
        "-m",
        "pytest",
        "-q",
        run_gates.E2E_TARGET,
        "-k",
        "test_e2e_bucket_elicitation or test_e2e_bucket_ui_app",
    ]
    capsys.readouterr()

    assert run_gates.main(["--e2e", "--only=unknown_bucket", "--allow-dirty"]) == 2
    err_out = capsys.readouterr().out
    assert "unknown_bucket" in err_out
    for bucket in run_gates.E2E_BUCKETS:
        assert bucket in err_out

    assert run_gates.main(["--only=elicitation", "--allow-dirty"]) == 2
    assert "--only" in capsys.readouterr().out

    assert run_gates.main(["--full", "--e2e", "--allow-dirty"]) == 2
    assert "--full" in capsys.readouterr().out


def test_run_gates_verify_stamp_accepts_fresh_full_stamp_and_rejects_mismatch(
    git_box: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_gates.main(["--verify-stamp", HEAD]) == 1
    assert "no gate stamp" in capsys.readouterr().out

    _write_stamp(Path(str(git_box["git_dir"])))
    assert run_gates.main(["--verify-stamp", HEAD]) == 0
    assert "valid" in capsys.readouterr().out

    assert run_gates.main(["--verify-stamp", OTHER]) == 1
    assert "different commit" in capsys.readouterr().out


def _setup_pre_push_repo(
    tmp_path: Path,
    *,
    verify_stamp_rc: int = 0,
    version_rc: int = 0,
) -> tuple[Path, Path]:
    import shutil
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    log_path = tmp_path / "invocations.jsonl"

    def _git(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    _git("init", "-b", "main")
    _git("config", "user.name", "Test User")
    _git("config", "user.email", "test@example.invalid")

    hook_dst = repo / ".githooks" / "pre-push"
    hook_dst.parent.mkdir(parents=True)
    shutil.copy2(ROOT / ".githooks" / "pre-push", hook_dst)
    hook_dst.chmod(0o755)

    tools_dir = repo / "tools"
    tools_dir.mkdir(parents=True)
    (tools_dir / "run_gates.py").write_text(
        (
            "import json, pathlib, sys\n"
            f"log = pathlib.Path({str(log_path)!r})\n"
            "with log.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(['run_gates.py', *sys.argv[1:]]) + '\\n')\n"
            f"if '--verify-stamp' in sys.argv[1:]:\n"
            f"    sys.exit({verify_stamp_rc})\n"
            "sys.exit(0)\n"
        ),
        encoding="utf-8",
    )
    (tools_dir / "check_release_version.py").write_text(
        (
            "import json, pathlib, sys\n"
            f"log = pathlib.Path({str(log_path)!r})\n"
            "with log.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(['check_release_version.py', *sys.argv[1:]]) + '\\n')\n"
            f"sys.exit({version_rc})\n"
        ),
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-m", "initial")
    return repo, log_path


def _run_pre_push(repo: Path, stdin_lines: str) -> tuple[int, str]:
    import subprocess

    env = dict(os.environ)
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    proc = subprocess.run(
        [
            "/bin/sh",
            str(repo / ".githooks" / "pre-push"),
            "origin",
            "https://example.invalid/repo.git",
        ],
        cwd=repo,
        input=stdin_lines,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return proc.returncode, f"{proc.stdout}\n{proc.stderr}"


def _read_invocations(log_path: Path) -> list[list[str]]:
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell hook test")
def test_pre_push_hook_path_filtering_and_release_tag_enforcement(tmp_path: Path) -> None:
    import subprocess

    zero_sha = "0" * 40
    repo, log_path = _setup_pre_push_repo(tmp_path / "case1", verify_stamp_rc=0)

    def _git(cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()

    base_sha = _git(repo, "rev-parse", "HEAD")

    rc, out = _run_pre_push(repo, f"(delete) {zero_sha} refs/heads/old-branch {base_sha}\n")
    assert rc == 0, out
    assert _read_invocations(log_path) == []

    _git(repo, "checkout", "-b", "feat-docs")
    (repo / "docs" / "guide with spaces.md").write_text("# Updated guide\n", encoding="utf-8")
    _git(repo, "add", "docs/guide with spaces.md")
    _git(repo, "commit", "-m", "docs update")
    docs_sha = _git(repo, "rev-parse", "HEAD")
    rc, out = _run_pre_push(
        repo, f"refs/heads/feat-docs {docs_sha} refs/heads/feat-docs {base_sha}\n"
    )
    assert rc == 0, out
    assert "skip" in out.casefold()
    assert _read_invocations(log_path) == []

    prev_sha = docs_sha
    for rel_path, content in (
        ("src/app.py", "x = 2\n"),
        ("MANIFEST.in", "include README.md\n"),
        ("ui/sources/app.ts", "export const v = 1;\n"),
        ("contracts/policy.json", "{}\n"),
    ):
        target = repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _git(repo, "add", rel_path)
        _git(repo, "commit", "-m", f"update {rel_path}")
        next_sha = _git(repo, "rev-parse", "HEAD")
        rc, out = _run_pre_push(
            repo, f"refs/heads/feat-docs {next_sha} refs/heads/feat-docs {prev_sha}\n"
        )
        assert rc == 0, (rel_path, out)
        assert _read_invocations(log_path) == [["run_gates.py", "--e2e", "--allow-dirty"]], rel_path
        log_path.unlink()
        prev_sha = next_sha
    code_sha = prev_sha

    rc, out = _run_pre_push(repo, f"refs/heads/main {code_sha} refs/heads/main {docs_sha}\n")
    assert rc == 0, out
    assert _read_invocations(log_path) == [["run_gates.py"]]
    log_path.unlink()

    _git(repo, "tag", "-a", "v1.2.3", "-m", "release v1.2.3")
    tag_obj_sha = _git(repo, "rev-parse", "refs/tags/v1.2.3")
    rc, out = _run_pre_push(repo, f"refs/tags/v1.2.3 {tag_obj_sha} refs/tags/v1.2.3 {zero_sha}\n")
    assert rc == 0, out
    assert _read_invocations(log_path) == [
        ["check_release_version.py", "--tag", "v1.2.3"],
        ["run_gates.py", "--verify-stamp", code_sha],
        ["run_gates.py", "--e2e", "--allow-dirty"],
    ]

    repo2, log2 = _setup_pre_push_repo(tmp_path / "case2", verify_stamp_rc=1)
    head2 = _git(repo2, "rev-parse", "HEAD")
    _git(repo2, "tag", "-a", "v1.2.3", "-m", "release")
    tag2 = _git(repo2, "rev-parse", "refs/tags/v1.2.3")
    rc2, out2 = _run_pre_push(repo2, f"refs/tags/v1.2.3 {tag2} refs/tags/v1.2.3 {zero_sha}\n")
    assert rc2 == 0, out2
    assert _read_invocations(log2) == [
        ["check_release_version.py", "--tag", "v1.2.3"],
        ["run_gates.py", "--verify-stamp", head2],
        ["run_gates.py", "--full"],
        ["run_gates.py", "--e2e", "--allow-dirty"],
    ]

    (repo2 / "src" / "app.py").write_text("x = 99\n", encoding="utf-8")
    _git(repo2, "add", "src/app.py")
    _git(repo2, "commit", "-m", "advance head")
    log2.unlink()
    rc3, out3 = _run_pre_push(repo2, f"refs/tags/v1.2.3 {tag2} refs/tags/v1.2.3 {zero_sha}\n")
    assert rc3 != 0, out3
    assert ["run_gates.py", "--full"] not in _read_invocations(log2)
    assert ["run_gates.py", "--e2e", "--allow-dirty"] not in _read_invocations(log2)

    repo_cli, log_cli = _setup_pre_push_repo(tmp_path / "case_cli_missing", verify_stamp_rc=0)
    locator_stub = repo_cli / "src" / "camp_cite" / "styles" / "harvard_ctr" / "_lean_locator.py"
    locator_stub.parent.mkdir(parents=True, exist_ok=True)
    for pkg in (
        repo_cli / "src" / "camp_cite",
        repo_cli / "src" / "camp_cite" / "styles",
        repo_cli / "src" / "camp_cite" / "styles" / "harvard_ctr",
    ):
        (pkg / "__init__.py").write_text("", encoding="utf-8")
    locator_stub.write_text(
        "def locate_camp_cite_cli():\n    raise RuntimeError('missing camp-cite-cli')\n",
        encoding="utf-8",
    )
    _git(repo_cli, "tag", "-a", "v1.2.3", "-m", "release v1.2.3")
    tag_cli = _git(repo_cli, "rev-parse", "refs/tags/v1.2.3")
    rc_cli, out_cli = _run_pre_push(
        repo_cli, f"refs/tags/v1.2.3 {tag_cli} refs/tags/v1.2.3 {zero_sha}\n"
    )
    assert rc_cli != 0, out_cli
    assert "camp-cite-cli pre-flight check" in out_cli
    assert _read_invocations(log_cli) == []

    repo3, log3 = _setup_pre_push_repo(tmp_path / "case3", verify_stamp_rc=0, version_rc=1)
    _git(repo3, "tag", "v1.2.3")
    tag3 = _git(repo3, "rev-parse", "refs/tags/v1.2.3")
    rc4, out4 = _run_pre_push(repo3, f"refs/tags/v1.2.3 {tag3} refs/tags/v1.2.3 {zero_sha}\n")
    assert rc4 != 0, out4
    assert _read_invocations(log3) == [["check_release_version.py", "--tag", "v1.2.3"]]
