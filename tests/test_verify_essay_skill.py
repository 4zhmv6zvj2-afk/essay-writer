"""The student-path skill stays on the public tree and drives the live vNext MCP surface.

AC-ver-1, AC-ver-2, AC-ver-3, AC-ver-5, AC-ver-6, AC-ver-7, and AC-public-1.
Opaque ids name a deny-list hit. The phrases stay in the hashed lists.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import essay_writer
from essay_writer.mcp.schemas import WRITER_TOOL_NAMES

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / ".cursor" / "skills" / "verify-essay-writer"
HELPER = SKILL / "scripts" / "verify-essay-writer"


def _grams(text: str) -> set[str]:
    folded = text.casefold()
    tokens = re.findall(r"[a-z0-9]+(?:[._+-][a-z0-9]+)*", folded)
    found = set(tokens)
    found.update(f"{left} {right}" for left, right in zip(tokens, tokens[1:], strict=False))
    found.update(line.strip() for line in folded.splitlines() if line.strip())
    return found


def _deny() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted((REPO / "tests").glob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            target = None
            value = None
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                if isinstance(node.targets[0], ast.Name):
                    target = node.targets[0].id
                    value = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target = node.target.id
                value = node.value
            if target != "_DENY" or not isinstance(value, ast.Dict):
                continue
            for key, item in zip(value.keys, value.values, strict=False):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(item, ast.Constant)
                    and isinstance(key.value, str)
                    and isinstance(item.value, str)
                ):
                    found[f"{path.stem}:{key.value}"] = item.value
    return found


def test_skill_tree_stays_public():
    """AC-ver-6 and AC-public-1. The skill, helper, and feature map carry no deny-list phrase."""
    denied = _deny()
    assert denied
    hits: list[str] = []
    for path in sorted(SKILL.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        digests = {hashlib.sha256(gram.encode()).hexdigest() for gram in _grams(text)}
        hits.extend(
            f"{path.relative_to(REPO)} {opaque}"
            for opaque, digest in denied.items()
            if digest in digests
        )
    assert hits == []


def test_skill_names_the_student_path():
    """AC-ver-1 and AC-ver-2. Frontmatter, the six sections, and the four helper commands are in the skill."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "name: verify-essay-writer" in text
    assert "Essay Writer" in text
    assert "MCP" in text
    for heading in (
        "## Launch",
        "## Doctor",
        "## Drive",
        "## Evidence",
        "## Cleanup",
        "## Helpers",
    ):
        assert heading in text
    assert "ESSAY_WRITER_ROOT" in text
    assert "installed package version" in text
    assert essay_writer.__version__ not in text
    assert "scripts/verify-essay-writer launch" in text
    assert "scripts/verify-essay-writer check-setup" in text
    assert "scripts/verify-essay-writer cleanup" in text
    assert "scripts/verify-essay-writer scan-public" in text
    assert "drive-research-gather" not in text
    assert HELPER.is_file()
    assert HELPER.stat().st_mode & 0o111


def _load_harness(env: dict[str, str] | None = None):
    previous: dict[str, str | None] = {}
    if env:
        for key, value in env.items():
            previous[key] = os.environ.get(key)
            os.environ[key] = value
    try:
        loader = importlib.machinery.SourceFileLoader(
            "essay_verify_harness_under_test", str(HELPER)
        )
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    finally:
        for key, old in previous.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
    return module


def test_cli_exposes_strictly_four_subcommands(monkeypatch: pytest.MonkeyPatch):
    """Only launch, check-setup, cleanup, and scan-public remain on the CLI."""
    harness = _load_harness()
    called: list[str] = []
    monkeypatch.setattr(harness, "cmd_launch", lambda: called.append("launch"))
    monkeypatch.setattr(harness, "cmd_doctor", lambda: called.append("check-setup"))
    monkeypatch.setattr(harness, "cmd_cleanup", lambda: called.append("cleanup"))
    monkeypatch.setattr(harness, "cmd_scan", lambda paths: called.append(f"scan:{','.join(paths)}"))
    for command in ("launch", "check-setup", "cleanup"):
        harness.main([command])
    harness.main(["scan-public", "README.md"])
    assert called == ["launch", "check-setup", "cleanup", "scan:README.md"]
    for removed in ("drive-research-gather", "conversations"):
        with pytest.raises(SystemExit) as excinfo:
            harness.main([removed])
        assert excinfo.value.code == 2


def test_secret_forwarding_and_redaction(monkeypatch: pytest.MonkeyPatch):
    """Catalog/provider env vars are forwarded safely and values are redacted from output."""
    harness = _load_harness()
    for name in (
        "ESSAY_WRITER_CONSENSUS",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
    ):
        assert name in harness.FORWARDED
    monkeypatch.setenv("CONSENSUS_API_KEY", "test-secret-value-123")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-456")
    redacted = harness.redact_obj(
        {
            "key": "test-secret-value-123",
            "mail": "student@example.org",
            "url": "https://example.com/search?api_key=oa-secret-456&q=ports",
        }
    )
    assert "test-secret-value-123" not in json.dumps(redacted)
    assert "oa-secret-456" not in json.dumps(redacted)
    assert "student@example.org" not in json.dumps(redacted)
    assert redacted["key"] == "[redacted]"
    assert redacted["mail"] == "[redacted]"
    assert "api_key=[redacted]" in redacted["url"]


def test_tool_payload_reads_sdk2_structured_content_and_json_fallback():
    """tool_payload handles MCP SDK 2.x structured_content, camelCase, errors, and JSON text blocks."""
    harness = _load_harness()
    sdk2 = SimpleNamespace(
        is_error=False,
        structured_content={"ok": True, "data": {"health": {"alive": True}}},
        content=[],
    )
    assert harness.tool_payload(sdk2) == {"ok": True, "data": {"health": {"alive": True}}}

    camel = SimpleNamespace(
        isError=False,
        structuredContent={"ok": True, "data": {"setup": {"stored": True}}},
        content=[],
    )
    assert harness.tool_payload(camel) == {"ok": True, "data": {"setup": {"stored": True}}}

    dual_text = SimpleNamespace(
        is_error=False,
        structured_content=None,
        content=[
            SimpleNamespace(text="Essay Writer is healthy and ready to use."),
            SimpleNamespace(text='{"ok": true, "tool": "essay_system", "action": "health"}'),
        ],
    )
    assert harness.tool_payload(dual_text) == {
        "ok": True,
        "tool": "essay_system",
        "action": "health",
    }

    for err in (
        SimpleNamespace(is_error=True, content=[SimpleNamespace(text="boom")]),
        SimpleNamespace(isError=True, content=[SimpleNamespace(text="boom")]),
    ):
        with pytest.raises(SystemExit):
            harness.tool_payload(err)


def test_cleanup_leaves_the_named_evidence():
    """AC-ver-5. The skill names launch, check-setup, scan-public, and cleanup.

    Cleanup removes the run folder and leaves the evidence files in place.
    """
    skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for command in (
        "scripts/verify-essay-writer launch",
        "scripts/verify-essay-writer check-setup",
        "scripts/verify-essay-writer cleanup",
        "scripts/verify-essay-writer scan-public",
    ):
        assert command in skill
    assert "does not delete `/tmp/essay-verify-evidence/`." in skill
    run = Path("/tmp") / f"essay-verify-ac-{os.getpid()}"
    evidence = Path("/tmp") / f"essay-verify-evidence-ac-{os.getpid()}"
    if run.exists():
        shutil.rmtree(run)
    if evidence.exists():
        shutil.rmtree(evidence)
    token = "ac-marker"
    try:
        evidence.mkdir()
        (run / "student").mkdir(parents=True)
        (run / ".essay-verify-created").write_text(token + "\n", encoding="utf-8")
        (run / "student" / "marker.txt").write_text("run", encoding="utf-8")
        (evidence / "keep.txt").write_text("keep", encoding="utf-8")
        for name in ("launch.json", "doctor.json"):
            (evidence / name).write_text("{}\n", encoding="utf-8")
        (evidence / "run-state.json").write_text(
            json.dumps(
                {
                    "student_root": str(run / "student"),
                    "kb1": str(run / "KB1"),
                    "run_dir": str(run),
                    "deps": str(run / "deps"),
                    "marker": token,
                }
            ),
            encoding="utf-8",
        )
        harness = _load_harness(
            {
                "ESSAY_WRITER_EVIDENCE": str(evidence),
                "ESSAY_WRITER_VERIFY_RUN": str(run),
                "ESSAY_WRITER_ROOT": str(run / "student"),
                "ESSAY_WRITER_VERIFY_KB1": str(run / "KB1"),
                "ESSAY_WRITER_VERIFY_DEPS": str(run / "deps"),
            }
        )
        harness.cmd_cleanup()
        assert not run.exists()
        assert (evidence / "keep.txt").read_text(encoding="utf-8") == "keep"
        for name in ("launch.json", "doctor.json"):
            assert (evidence / name).is_file()
        note = (evidence / "cleanup.txt").read_text(encoding="utf-8")
        assert "Evidence files still present:" in note
        assert "keep.txt" in note
    finally:
        if run.exists():
            shutil.rmtree(run)
        if evidence.exists():
            shutil.rmtree(evidence)


def test_package_version_matches_the_skill():
    """AC-ver-7. The package version has one source. The skill does not copy the number."""
    version = essay_writer.__version__
    project = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{version}"' in project
    skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    helper = HELPER.read_text(encoding="utf-8")
    assert "installed package version" in skill
    assert version not in skill
    assert version not in helper
    assert "package_version()" in helper
    assert "Expected {expected}." in helper


def test_feature_map_names_the_three_journeys():
    """AC-ver-3. The map has a readme and the three student-facing features."""
    readme = (SKILL / "features" / "README.md").read_text(encoding="utf-8")
    assert "research-gather.md" in readme
    assert "first-draft-word.md" in readme
    assert "stage-10-word.md" in readme
    for name in ("research-gather.md", "first-draft-word.md", "stage-10-word.md"):
        text = (SKILL / "features" / name).read_text(encoding="utf-8")
        assert "## Sub-features" in text
        assert "## How to get to it (user POV)" in text
        assert "## Driving it with verify-essay-writer" in text
        assert "## Gotchas" in text


def _outside(tmp_path: Path) -> dict[str, str]:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    return {
        "ESSAY_WRITER_EVIDENCE": str(evidence),
        "ESSAY_WRITER_ROOT": str(tmp_path / "student"),
        "ESSAY_WRITER_VERIFY_KB1": str(tmp_path / "KB1"),
        "ESSAY_WRITER_VERIFY_DEPS": str(tmp_path / "deps"),
        "ESSAY_WRITER_VERIFY_RUN": str(tmp_path / "essay-verify-run"),
    }


def _proof(evidence: Path, run: Path, token: str, pid: int | None = None) -> None:
    evidence.mkdir(parents=True, exist_ok=True)
    for name in ("launch.json", "doctor.json", "keep.txt"):
        (evidence / name).write_text("keep\n", encoding="utf-8")
    body: dict[str, object] = {
        "student_root": str(run / "student"),
        "kb1": str(run / "KB1"),
        "run_dir": str(run),
        "deps": str(run / "deps"),
        "marker": token,
    }
    if pid is not None:
        body["server_pid"] = pid
    (evidence / "run-state.json").write_text(json.dumps(body), encoding="utf-8")


def test_cleanup_refuses_a_shared_parent(tmp_path: Path):
    """A run dir that is the parent of the student folder is not deleted."""
    docs = tmp_path / "Documents"
    student = docs / "student"
    student.mkdir(parents=True)
    (docs / "KB1").mkdir()
    (docs / "keep-me.txt").write_text("stay", encoding="utf-8")
    (docs / ".essay-verify-created").write_text("parent-token\n", encoding="utf-8")
    evidence = tmp_path / "evidence"
    _proof(evidence, docs, "parent-token")
    harness = _load_harness(
        {
            "ESSAY_WRITER_EVIDENCE": str(evidence),
            "ESSAY_WRITER_ROOT": str(student),
            "ESSAY_WRITER_VERIFY_KB1": str(docs / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(docs / "deps"),
            "ESSAY_WRITER_VERIFY_RUN": str(tmp_path / "essay-verify-run"),
        }
    )
    harness.launch_paths()
    assert harness.RUN_DIR.resolve() != docs.resolve()
    with pytest.raises(SystemExit):
        harness.cmd_cleanup()
    assert (docs / "keep-me.txt").read_text(encoding="utf-8") == "stay"
    assert student.is_dir()


def test_a_preexisting_directory_is_left_in_place(tmp_path: Path):
    """Launch does not claim a directory this script did not create."""
    run = tmp_path / "already"
    run.mkdir()
    (run / "keep.txt").write_text("stay", encoding="utf-8")
    harness = _load_harness(_outside(tmp_path))
    with pytest.raises(SystemExit):
        harness.claim_run_dir(run)
    assert (run / "keep.txt").read_text(encoding="utf-8") == "stay"
    assert list(run.iterdir()) == [run / "keep.txt"]


def test_cleanup_refuses_a_missing_marker():
    """A verify-shaped directory without the launch marker stays in place."""
    run = Path("/tmp") / f"essay-verify-missing-{os.getpid()}"
    evidence = Path("/tmp") / f"essay-verify-evidence-missing-{os.getpid()}"
    if run.exists():
        shutil.rmtree(run)
    if evidence.exists():
        shutil.rmtree(evidence)
    try:
        (run / "student").mkdir(parents=True)
        (run / "keep.txt").write_text("stay", encoding="utf-8")
        _proof(evidence, run, "absent-token")
        harness = _load_harness(
            {
                "ESSAY_WRITER_EVIDENCE": str(evidence),
                "ESSAY_WRITER_VERIFY_RUN": str(run),
                "ESSAY_WRITER_ROOT": str(run / "student"),
                "ESSAY_WRITER_VERIFY_KB1": str(run / "KB1"),
                "ESSAY_WRITER_VERIFY_DEPS": str(run / "deps"),
            }
        )
        with pytest.raises(SystemExit):
            harness.cmd_cleanup()
        assert (run / "keep.txt").read_text(encoding="utf-8") == "stay"
    finally:
        if run.exists():
            shutil.rmtree(run)
        if evidence.exists():
            shutil.rmtree(evidence)


def test_cleanup_refuses_a_run_dir_that_overlaps_evidence(tmp_path: Path):
    """Cleanup leaves a run directory that sits inside the evidence directory or contains it."""
    evidence = tmp_path / "evidence"
    inside = evidence / "essay-verify-inside"
    inside.mkdir(parents=True)
    token = "overlap-token"
    (inside / ".essay-verify-created").write_text(token + "\n", encoding="utf-8")
    (inside / "keep.txt").write_text("stay", encoding="utf-8")
    _proof(evidence, inside, token)
    harness = _load_harness(
        {
            "ESSAY_WRITER_EVIDENCE": str(evidence),
            "ESSAY_WRITER_VERIFY_RUN": str(inside),
            "ESSAY_WRITER_ROOT": str(inside / "student"),
            "ESSAY_WRITER_VERIFY_KB1": str(inside / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(inside / "deps"),
        }
    )
    harness.EXPLICIT_RUN_DIR = inside.resolve()
    with pytest.raises(SystemExit):
        harness.cmd_cleanup()
    assert (inside / "keep.txt").read_text(encoding="utf-8") == "stay"

    outer = tmp_path / "essay-verify-outer"
    nested = outer / "evidence"
    outer.mkdir()
    (outer / ".essay-verify-created").write_text(token + "\n", encoding="utf-8")
    (outer / "keep.txt").write_text("stay", encoding="utf-8")
    _proof(nested, outer, token)
    harness = _load_harness(
        {
            "ESSAY_WRITER_EVIDENCE": str(nested),
            "ESSAY_WRITER_VERIFY_RUN": str(outer),
            "ESSAY_WRITER_ROOT": str(outer / "student"),
            "ESSAY_WRITER_VERIFY_KB1": str(outer / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(outer / "deps"),
        }
    )
    harness.EXPLICIT_RUN_DIR = outer.resolve()
    with pytest.raises(SystemExit):
        harness.cmd_cleanup()
    assert (outer / "keep.txt").read_text(encoding="utf-8") == "stay"


def test_cleanup_removes_only_the_explicit_run_dir(tmp_path: Path):
    """--run-dir removes that directory and leaves its parent."""
    parent = tmp_path / "Documents"
    run = parent / "student-run"
    evidence = tmp_path / "evidence"
    token = "explicit-marker"
    parent.mkdir()
    (parent / "keep.txt").write_text("stay", encoding="utf-8")
    (run / "student").mkdir(parents=True)
    (run / ".essay-verify-created").write_text(token + "\n", encoding="utf-8")
    _proof(evidence, run, token)
    harness = _load_harness(
        {
            "ESSAY_WRITER_EVIDENCE": str(evidence),
            "ESSAY_WRITER_VERIFY_RUN": str(run),
            "ESSAY_WRITER_ROOT": str(run / "student"),
            "ESSAY_WRITER_VERIFY_KB1": str(run / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(run / "deps"),
        }
    )
    with pytest.raises(SystemExit):
        harness.cmd_cleanup()
    assert (parent / "keep.txt").read_text(encoding="utf-8") == "stay"
    assert run.is_dir()
    harness.EXPLICIT_RUN_DIR = run.resolve()
    harness.cmd_cleanup()
    assert not run.exists()
    assert (parent / "keep.txt").read_text(encoding="utf-8") == "stay"
    assert (evidence / "keep.txt").read_text(encoding="utf-8") == "keep\n"


def _ps_is_available() -> bool:
    """True when the host allows inspecting processes via ``ps -ww``."""
    try:
        one = subprocess.run(
            ["ps", "-ww", "-p", str(os.getpid()), "-o", "args="],
            check=False,
            capture_output=True,
            text=True,
        )
        all_procs = subprocess.run(
            ["ps", "-ww", "-e", "-o", "pid=,ppid=,args="],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return False
    return (
        one.returncode == 0
        and bool(one.stdout.strip())
        and all_procs.returncode == 0
        and bool(all_procs.stdout.strip())
    )


def test_cleanup_stops_the_stored_server_and_leaves_another_process():
    """The stored pid is stopped when its command is essay_writer. Another process stays."""
    if not _ps_is_available():
        pytest.skip("host sandbox forbids ps; live process-table cleanup test skipped")
    run = Path("/tmp") / f"essay-verify-pid-{os.getpid()}"
    evidence = Path("/tmp") / f"essay-verify-evidence-pid-{os.getpid()}"
    target = None
    decoy = None
    try:
        if run.exists():
            shutil.rmtree(run)
        if evidence.exists():
            shutil.rmtree(evidence)
        token = "pid-marker"
        (run / "student").mkdir(parents=True)
        (run / ".essay-verify-created").write_text(token + "\n", encoding="utf-8")
        target = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)", "-m", "essay_writer"],
            start_new_session=True,
        )
        decoy = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
        )
        _proof(evidence, run, token, pid=target.pid)
        harness = _load_harness(
            {
                "ESSAY_WRITER_EVIDENCE": str(evidence),
                "ESSAY_WRITER_VERIFY_RUN": str(run),
                "ESSAY_WRITER_ROOT": str(run / "student"),
                "ESSAY_WRITER_VERIFY_KB1": str(run / "KB1"),
                "ESSAY_WRITER_VERIFY_DEPS": str(run / "deps"),
            }
        )
        assert "essay_writer" not in harness.process_command(decoy.pid)
        assert harness.current_server_pid() == target.pid
        assert "/proc" not in HELPER.read_text(encoding="utf-8")
        harness.cmd_cleanup()
        assert target.wait(timeout=5) is not None or target.poll() is not None
        assert decoy.poll() is None
        assert not run.exists()
    finally:
        for proc in (target, decoy):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        if run.exists():
            shutil.rmtree(run)
        if evidence.exists():
            shutil.rmtree(evidence)


def test_cleanup_process_inspection_and_sandboxed_ps_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deterministic process inspection and safe fallback when a sandbox blocks ``ps``."""
    import signal

    harness = _load_harness(_outside(tmp_path))
    assert "/proc" not in HELPER.read_text(encoding="utf-8")

    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(harness.os, "kill", lambda pid, sig: killed.append((pid, sig)))

    me = os.getpid()

    def _fake_ps(args: list[str]) -> str:
        if "-e" in args:
            return (
                f" 42424 {me} {sys.executable} -c import\\ time -m essay_writer\n"
                f" 42425 {me} {sys.executable} -c import\\ time\n"
            )
        if "-p" in args:
            idx = args.index("-p") + 1
            pid = args[idx]
            if pid == "42424":
                return f"{sys.executable} -m essay_writer\n"
            if pid == "42425":
                return f"{sys.executable} -c import time\n"
        return ""

    with monkeypatch.context() as m:
        m.setattr(harness, "_ps", _fake_ps)
        assert harness.current_server_pid() == 42424
        harness.terminate_server(42424)
        harness.terminate_server(42425)
    assert killed == [(42424, signal.SIGTERM)]

    killed.clear()
    monkeypatch.setattr(
        harness.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            ["ps"], returncode=1, stdout="", stderr="Operation not permitted"
        ),
    )
    assert harness.process_command(42424) == ""
    assert harness.current_server_pid() is None
    harness.terminate_server(42424)
    assert killed == []

    def _raise_perm(*_a: object, **_kw: object) -> object:
        raise PermissionError("ps blocked by sandbox")

    monkeypatch.setattr(harness.subprocess, "run", _raise_perm)
    assert harness.process_command(42424) == ""
    assert harness.current_server_pid() is None
    harness.terminate_server(42424)
    assert killed == []


def test_a_missing_deps_dir_inside_the_checkout_is_refused(tmp_path: Path):
    """The dependency check runs before the folder exists."""
    missing = REPO / "deps-not-created"
    assert not missing.exists()
    env = _outside(tmp_path)
    env["ESSAY_WRITER_VERIFY_DEPS"] = str(missing)
    harness = _load_harness(env)
    with pytest.raises(SystemExit):
        harness.launch_paths()
    assert not missing.exists()


def test_evidence_defaults_to_tmp_and_the_override_is_kept(tmp_path: Path, monkeypatch):
    """The evidence root is a tmp path unless ESSAY_WRITER_EVIDENCE names another."""
    monkeypatch.delenv("ESSAY_WRITER_EVIDENCE", raising=False)
    harness = _load_harness()
    assert harness.EVIDENCE == harness.tmp_root() / "essay-verify-evidence"
    chosen = tmp_path / "proof"
    over = _load_harness({"ESSAY_WRITER_EVIDENCE": str(chosen)})
    assert over.EVIDENCE == chosen


def test_deps_install_uses_the_hashed_runtime_file():
    """Runtime packages come from the hash-pinned requirements file."""
    harness = _load_harness()
    cmd = harness.deps_install_command()
    assert "--require-hashes" in cmd
    assert str(REPO / "requirements-runtime.txt") in cmd
    helper = HELPER.read_text(encoding="utf-8")
    assert "mcp==" not in helper
    assert "DEPS.exists() or True" not in helper


def test_doctor_requires_alive_and_the_seven_tools(tmp_path: Path, monkeypatch):
    """Alive, all 7 live writer tools, and absence of essay_review are required."""
    student = tmp_path / "student"
    (student / "Essay-writer").mkdir(parents=True)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    harness = _load_harness(
        {
            "ESSAY_WRITER_EVIDENCE": str(evidence),
            "ESSAY_WRITER_ROOT": str(student),
            "ESSAY_WRITER_VERIFY_KB1": str(tmp_path / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(tmp_path / "deps"),
            "ESSAY_WRITER_VERIFY_RUN": str(tmp_path / "essay-verify-run"),
        }
    )
    harness.launch_paths()

    def report(**overrides: object) -> dict[str, object]:
        body: dict[str, object] = {
            "ok": True,
            "alive": True,
            "version": harness.package_version(),
            "app_path": str(harness.STUDENT),
            "has_project": True,
            "has_intake": True,
            "has_research": True,
            "has_draft": True,
            "has_compile": True,
            "has_system": True,
            "has_camp_cite": True,
            "has_reviewer": False,
            "door_count": 7,
            "consensus_enabled": False,
            "openalex_key_present": False,
            "unpaywall_email_present": False,
        }
        body.update(overrides)
        return body

    def answer(body: dict[str, object]):
        def run(coro):
            coro.close()
            return body

        return run

    monkeypatch.setattr(harness.asyncio, "run", answer(report(has_camp_cite=False)))
    with pytest.raises(SystemExit):
        harness.cmd_doctor()
    assert not (evidence / "doctor.json").exists()
    monkeypatch.setattr(harness.asyncio, "run", answer(report(has_reviewer=True)))
    with pytest.raises(SystemExit):
        harness.cmd_doctor()
    monkeypatch.setattr(harness.asyncio, "run", answer(report(alive=False)))
    with pytest.raises(SystemExit):
        harness.cmd_doctor()
    monkeypatch.setattr(harness.asyncio, "run", answer(report()))
    harness.cmd_doctor()
    assert (evidence / "doctor.json").is_file()


def test_skill_docs_match_the_script():
    """The skill names the same 7 live writer tools, install, and evidence path as the script."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for tool in WRITER_TOOL_NAMES:
        assert tool in text, tool
    assert "essay_review" in text
    assert "/tmp/essay-verify-evidence" in text
    assert "requirements-runtime.txt" in text
    assert "--require-hashes" in text
    assert "--run-dir" in text
    for path in SKILL.rglob("*.md"):
        body = path.read_text(encoding="utf-8")
        assert "/opt/cursor/artifacts" not in body, path
        assert essay_writer.__version__ not in body, path
        assert "drive-research-gather" not in body, path
        assert "verify-essay-writer conversations" not in body, path
    helper = HELPER.read_text(encoding="utf-8")
    assert "mcp==" not in helper
    assert "/proc" not in helper
    assert 'f"src-' not in helper
    for stale in (
        "essay.dig",
        "essay.pack.render_word",
        "essay.sequence.new",
        "confirmPhase",
        "cardDigest",
        "unassigned",
        "dig-card.json",
        '"sequences"',
        "essay_search",
        "essay_health",
        "essay_research_full",
        "essay_draft_render_word",
        "essay_version_new",
        "essay_setup",
        "drive-research-gather",
        "cmd_conversations",
        "do_drive",
    ):
        assert stale not in helper, stale
    for current in (*WRITER_TOOL_NAMES, "structured_content", "list_tools"):
        assert current in helper, current
    harness = _load_harness()
    assert [door for door, _flag in harness.DOOR_FLAGS] == list(WRITER_TOOL_NAMES)

    readme = (SKILL / "features" / "README.md").read_text(encoding="utf-8")
    assert "The Build shell mounts" in readme
    assert "Cursor" not in readme
    for needle in (*WRITER_TOOL_NAMES, "essay_review", "loose/", "sequence.db"):
        assert needle in readme, needle
    for stale in (
        "essay.dig",
        "confirmPhase",
        "cardDigest",
        "unassigned",
        "dig-card.json",
        "essay_search",
        "essay_research_full",
        "essay_version_new",
        "drive-research-gather",
    ):
        assert stale not in readme, stale

    gather = (SKILL / "features" / "research-gather.md").read_text(encoding="utf-8")
    for needle in ("essay_intake", "essay_project", "essay_research", "loose/", "sequence.db"):
        assert needle in gather, needle
    for stale in (
        "essay_version_new",
        "essay_search",
        "essay_research_full",
        "drive-research-gather",
        "essay.dig",
        "essay.sequence.new",
        "confirmPhase",
        "cardDigest",
        "unassigned",
        "dig-card.json",
        "/sequences/",
    ):
        assert stale not in gather, stale

    first_word = (SKILL / "features" / "first-draft-word.md").read_text(encoding="utf-8")
    for needle in ("essay_draft", "essay_review", "essay_compile", "sequence.db", "versions/"):
        assert needle in first_word, needle
    for stale in (
        "essay.dig",
        "essay.pack.validate",
        "essay.pack.render_word",
        "confirmPhase",
        "/sequences/",
        "drive-research-gather",
    ):
        assert stale not in first_word, stale

    stage10 = (SKILL / "features" / "stage-10-word.md").read_text(encoding="utf-8")
    for needle in (
        "essay_compile",
        "approve_draft",
        "essay_review",
        "sequence.db",
        "versions/<n>/",
        "student-approval-required",
    ):
        assert needle in stage10, needle
    for stale in ("cardDigest", "/sequences/", "--stage-launch", "drive-research-gather"):
        assert stale not in stage10, stale
    assert "grok" not in stage10.casefold()


def test_ci_compiles_the_verify_script(monkeypatch: pytest.MonkeyPatch):
    """The extensionless helper compiles, and run_gates compiles and lints that exact path."""
    script = ".cursor/skills/verify-essay-writer/scripts/verify-essay-writer"
    completed = subprocess.run(
        [sys.executable, "-m", "py_compile", str(HELPER)],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr

    spec = importlib.util.spec_from_file_location(
        "run_gates_under_test", REPO / "tools" / "run_gates.py"
    )
    assert spec is not None and spec.loader is not None
    run_gates = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_gates)
    assert run_gates.VERIFY_SCRIPT == script

    recorded: list[list[str]] = []

    def fake_command(args: list[str], **_kwargs: object) -> tuple[int, str]:
        recorded.append(list(args))
        return 0, ""

    monkeypatch.setattr(run_gates, "command", fake_command)
    assert run_gates._run_step("ruff", REPO) == (0, "")
    assert run_gates._run_step("format", REPO) == (0, "")
    assert any(cmd[1:3] == ["-m", "py_compile"] and script in cmd for cmd in recorded)
    assert any(cmd[1:4] == ["-m", "ruff", "check"] and script in cmd for cmd in recorded)
    assert any(
        cmd[1:5] == ["-m", "ruff", "format", "--check"] and script in cmd for cmd in recorded
    )

    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f"py_compile {script}" in ci


def test_live_launch_doctor_cleanup_roundtrip(tmp_path: Path):
    """launch -> check-setup -> cleanup passes end-to-end against the live stdio MCP server."""
    evidence = tmp_path / "evidence"
    run = Path("/tmp") / f"essay-verify-pytest-{os.getpid()}"
    if run.exists():
        shutil.rmtree(run)
    env = dict(os.environ)
    for var in (
        "PYTHONPATH",
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "XAI_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
    ):
        env.pop(var, None)
    env.update(
        {
            "ESSAY_WRITER_EVIDENCE": str(evidence),
            "ESSAY_WRITER_VERIFY_RUN": str(run),
            "ESSAY_WRITER_ROOT": str(run / "student"),
            "ESSAY_WRITER_VERIFY_KB1": str(run / "KB1"),
            "ESSAY_WRITER_VERIFY_DEPS": str(run / "deps"),
        }
    )
    try:
        for command in ("launch", "check-setup", "cleanup"):
            result = subprocess.run(
                [sys.executable, str(HELPER), command],
                cwd=REPO,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            assert result.returncode == 0, (command, result.stdout, result.stderr)
        assert not run.exists()
        launch = json.loads((evidence / "launch.json").read_text(encoding="utf-8"))
        doctor = json.loads((evidence / "doctor.json").read_text(encoding="utf-8"))
        assert launch["alive"] is True
        assert launch["setup_stored"] is True
        assert set(WRITER_TOOL_NAMES).issubset(set(launch["doors"]))
        assert "essay_review" not in launch["doors"]
        assert doctor["alive"] is True
        assert doctor["door_count"] == len(WRITER_TOOL_NAMES)
        assert doctor["has_reviewer"] is False
    finally:
        if run.exists():
            shutil.rmtree(run)
