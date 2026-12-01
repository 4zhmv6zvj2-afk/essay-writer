"""Record one run of the essay tool on each brief in tests/fixtures.

Pass the grok 2 home and the output folder. A gate stop is refusal.txt.
A grok or script failure is error.txt and a non-zero exit. Downloaded papers
are not copied.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.build_office import stage_launch  # noqa: E402
from essay_writer.canon import file_sha256  # noqa: E402
from essay_writer.cite_open import open_for_citation  # noqa: E402
from essay_writer.first_run_host import attach_build_mcp  # noqa: E402
from essay_writer.setup import essay_setup  # noqa: E402
from essay_writer.writing_basics import STAGE_ORDER  # noqa: E402

BRIEFS = (
    _ROOT / "tests" / "fixtures" / "okavango-brief-v1.md",
    _ROOT / "tests" / "fixtures" / "synth-mark-brief-v1.md",
)
_KEEP_ROOTS = {"Essay-writer", "uploads", "unassigned"}
_TEXT_SUFFIXES = {".json", ".md", ".txt"}
_COPY_SUFFIXES = _TEXT_SUFFIXES | {".docx"}
_SKIP_NAMES = {"setup.secrets.json"}
_KEY_NAMES = (
    "XAI_API_KEY",
    "CONSENSUS_API_KEY",
    "OPENALEX_API_KEY",
    "ESSAY_WRITER_UNPAYWALL_EMAIL",
)
_STAGE_TIMEOUT = 1800
_PROBE_TIMEOUT = 180
_VERSION = re.compile(r"\b(\d+)\.(\d+)(?:\.\d+)*\b")
_BARE_VERSION = re.compile(r"2\.\d+(?:\.\d+)*")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_HOME = re.compile(r"(?<![A-Za-z0-9._-])/(?:Users|home)/[^/\s]+")
_TOKEN = re.compile(r"\b(?:sk|pk|xai|ghp|gho)-[A-Za-z0-9_\-]{8,}\b")
_BEARER = re.compile(r"(?i)Bearer\s+\S+")
_STAGE_PROMPT = (
    "Use the essay-writer tools for stage {stage} only. "
    "The assignment brief is unassigned/brief.md. "
    "The file-work choice is Grok Build. "
    "Confirm a step when the tool asks for it. "
    "Use OpenAlex, Crossref, and Unpaywall. "
    "Use Consensus only when a key is already available. "
    "When a Word file needs the independent review, use the reviewer tool. "
    "Do not invent a student name. "
    "Do not change a tool file by hand. "
    "If the tool refuses this step, stop and repeat the refusal."
)


def require_grok_2(line: str) -> None:
    """Stop unless this line is grok major version 2."""
    first = " ".join(line.strip().split())
    folded = first.casefold()
    if re.search(r"\b(agent|cursor)\b", folded) or "grok" not in folded:
        if _BARE_VERSION.fullmatch(first):
            return
        raise SystemExit(f"The host is not grok 2.x. grok --version said: {first or '(empty)'}")
    match = _VERSION.search(first)
    if match is None or match.group(1) != "2":
        raise SystemExit(f"The host is not grok 2.x. grok --version said: {first}")


def printed_pages(path: Path) -> list[str]:
    """Printed page list from the tool's paper reader."""
    return list(open_for_citation(path).printed_pages)


def save_paper(path: Path, dest: Path) -> Path:
    """Write the fingerprint note. The paper file itself is not copied."""
    note = {
        "name": path.name,
        "sha256": file_sha256(path),
        "printed_pages": printed_pages(path),
    }
    target = dest / "papers" / f"{path.name}.json"
    if target.exists():
        target = dest / "papers" / f"{path.parent.name}-{path.name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(note, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}", flush=True)
    return target


def _secret_name(name: str) -> bool:
    folded = name.casefold()
    return any(part in folded for part in ("key", "token", "secret", "password", "email"))


def redact(text: str, env: Mapping[str, str]) -> str:
    """Drop key values, emails, home directories, and tokens."""
    cleaned = text
    values = [
        value for name, value in env.items() if value and len(value) >= 8 and _secret_name(name)
    ]
    for value in sorted(values, key=len, reverse=True):
        cleaned = cleaned.replace(value, "")
    cleaned = _EMAIL.sub("", cleaned)
    cleaned = _HOME.sub("", cleaned)
    cleaned = _TOKEN.sub("", cleaned)
    cleaned = _BEARER.sub("", cleaned)
    return cleaned


def render_run_log(facts: Mapping[str, object], env: Mapping[str, str]) -> str:
    """One run log. Key names may appear. Values do not."""
    sources = facts.get("mcp_sources")
    listed = ", ".join(sources) if isinstance(sources, list) and sources else "(none)"
    keys = facts.get("key_variables")
    key_line = ", ".join(keys) if isinstance(keys, list) and keys else "(none)"
    lines = [
        f"grok --version: {facts.get('version', '')}",
        f"mcp sources: {listed}",
        f"grok-4.7 with --effort accepted: {'yes' if facts.get('effort_accepted') else 'no'}",
        f"grok-4.7-high accepted: {'yes' if facts.get('high_accepted') else 'no'}",
        f"sign-in: {facts.get('sign_in', '')}",
        f"key variable: {key_line}",
        f"cross-session memory: {'on' if facts.get('memory') else 'off'}",
        f"brief: {facts.get('brief', '')}",
    ]
    return redact("\n".join(lines) + "\n", env)


def write_log(dest: Path, facts: Mapping[str, object], env: Mapping[str, str]) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "run-log.txt"
    path.write_text(render_run_log(facts, env), encoding="utf-8")
    print(f"wrote {path}", flush=True)
    return path


def save_refusal(
    dest: Path,
    text: str,
    env: Mapping[str, str] | None = None,
    name: str = "refusal.txt",
) -> Path:
    """Store a stop as given. Secret values are removed when an environment is passed."""
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / name
    path.write_text(text if env is None else redact(text, env), encoding="utf-8")
    print(f"wrote {path}", flush=True)
    return path


def save_error(dest: Path, text: str, env: Mapping[str, str] | None = None) -> Path:
    """Store a grok or script failure. This is not a gate refusal."""
    return save_refusal(dest, text, env, "error.txt")


def _cursor_path(path: Path) -> bool:
    text = str(path).casefold()
    return ".cursor" in text or "/cursor/" in text or "cursor-agent" in text


def find_grok(home: Path) -> Path:
    """The grok program. A Cursor path is not this host."""
    candidates: list[Path] = []
    found = shutil.which("grok")
    if found:
        candidates.append(Path(found))
    candidates.extend(
        [
            home / "bin" / "grok",
            Path.home() / ".local" / "bin" / "grok",
            Path.home() / ".grok" / "bin" / "grok",
        ]
    )
    for candidate in candidates:
        if not candidate.is_file() or candidate.name != "grok" or _cursor_path(candidate):
            continue
        return candidate.resolve()
    raise SystemExit("The grok program was not found. This script does not use the Cursor host.")


def has_saved_memory(home: Path) -> bool:
    for name in ("memory", "memories", "MEMORY.md", "memory-v2"):
        path = home / name
        if path.is_file() and path.stat().st_size:
            return True
        if path.is_dir() and any(item.is_file() for item in path.rglob("*")):
            return True
    return False


def memory_enabled(env: Mapping[str, str], home: Path) -> bool:
    raw = env.get("GROK_MEMORY", "").strip().casefold()
    if raw in {"1", "true", "on", "yes"}:
        return True
    config = home / "config.toml"
    if not config.is_file():
        return False
    text = config.read_text(encoding="utf-8", errors="replace")
    return re.search(r"(?im)^\s*(?:experimental[-_])?memory\s*=\s*true\b", text) is not None


def _run(args: list[str], env: Mapping[str, str], timeout: int) -> tuple[int, str]:
    completed = subprocess.run(
        args,
        check=False,
        capture_output=True,
        text=True,
        env=dict(env),
        timeout=timeout,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _collect_mcp(node: object, names: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            label = str(key).casefold().replace("-", "_")
            if "mcp" in label and isinstance(value, dict):
                for name in value:
                    if isinstance(name, str) and name.strip():
                        names.append(name.strip())
                _collect_mcp(value, names)
            elif "mcp" in label and isinstance(value, list):
                for item in value:
                    if isinstance(item, str) and item.strip():
                        names.append(item.strip())
                    elif isinstance(item, dict):
                        name = item.get("name") or item.get("id")
                        if isinstance(name, str) and name.strip():
                            names.append(name.strip())
            else:
                _collect_mcp(value, names)
        return
    if isinstance(node, list):
        for item in node:
            _collect_mcp(item, names)


def mcp_sources(raw: str) -> list[str]:
    names: list[str] = []
    try:
        _collect_mcp(json.loads(raw), names)
    except json.JSONDecodeError:
        names = []
    if not names:
        capture = False
        for line in raw.splitlines():
            folded = line.strip().casefold()
            if "mcp" in folded and folded.endswith(":"):
                capture = True
                continue
            if not capture:
                continue
            if not line.startswith((" ", "\t", "-", "*")):
                capture = False
                continue
            token = line.strip(" -*\t").split()
            if token and re.fullmatch(r"[A-Za-z0-9_.:-]+", token[0]):
                names.append(token[0])
    found: list[str] = []
    for name in names:
        if name not in found:
            found.append(name)
    return found


def _model_accepted(binary: Path, env: Mapping[str, str], model: str, effort: str | None) -> bool:
    command = [
        str(binary),
        "--model",
        model,
        "--no-auto-update",
        "--no-memory",
        "--disable-web-search",
        "--max-turns",
        "1",
        "--output-format",
        "json",
        "-p",
        "Reply with the single word ready.",
    ]
    if effort:
        command[3:3] = ["--effort", effort]
    try:
        code, _text = _run(command, env, _PROBE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return code == 0


def _key_variables(env: Mapping[str, str]) -> list[str]:
    return [name for name in _KEY_NAMES if env.get(name, "").strip()]


def _sign_in(env: Mapping[str, str], accepted: bool) -> str:
    if not accepted:
        return "none"
    if env.get("XAI_API_KEY", "").strip():
        return "api key"
    return "saved sign-in"


def _refusal_slice(raw: str) -> str | None:
    """The last tool object that stopped, when nothing after it succeeded."""
    start = 0
    failed: str | None = None
    while True:
        mark = raw.find("{", start)
        if mark < 0:
            return failed
        depth = 0
        closed = False
        for index in range(mark, len(raw)):
            char = raw[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    chunk = raw[mark : index + 1]
                    false_at = [item.start() for item in re.finditer(r'"ok"\s*:\s*false', chunk)]
                    true_at = [item.start() for item in re.finditer(r'"ok"\s*:\s*true', chunk)]
                    last_false = false_at[-1] if false_at else -1
                    last_true = true_at[-1] if true_at else -1
                    if last_false > last_true:
                        failed = chunk
                    elif last_true > last_false:
                        failed = None
                    start = index + 1
                    closed = True
                    break
        if not closed:
            return failed


_SESSION_IN_USE = re.compile(r"Session ID \S+ is already in use\.")


def gate_refusal(text: str) -> str | None:
    """The essay tool's own stop. A grok session error is not one."""
    if not text or _SESSION_IN_USE.search(text):
        return None
    found = _refusal_slice(text)
    if found:
        return found
    if "essay.product." in text:
        return text
    return None


def _copy_tree(student: Path, dest: Path, env: Mapping[str, str]) -> None:
    for path in sorted(student.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(student)
        if not relative.parts or relative.parts[0] not in _KEEP_ROOTS:
            continue
        if path.name in _SKIP_NAMES or path.suffix.casefold() == ".zip":
            continue
        if ".grok" in relative.parts:
            continue
        if path.suffix.casefold() == ".pdf":
            save_paper(path, dest)
            continue
        if path.suffix.casefold() not in _COPY_SUFFIXES:
            continue
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.casefold() in _TEXT_SUFFIXES:
            text = path.read_text(encoding="utf-8", errors="replace")
            # The temp folder name changes every run. Keep the saved file stable.
            for old in sorted({str(student), str(student.resolve())}, key=len, reverse=True):
                text = text.replace(old, "/student")
            target.write_text(redact(text, env), encoding="utf-8")
        else:
            target.write_bytes(path.read_bytes())
        print(f"wrote {target}", flush=True)


def _prepare(student: Path, brief: Path, home: Path, env: dict[str, str]) -> str | None:
    env["ESSAY_WRITER_ROOT"] = str(student)
    os.environ["ESSAY_WRITER_ROOT"] = str(student)
    kwargs = {
        "app_path": str(student),
        "kb1_path": str(student / "KB1"),
        "mid_office_shell": "Grok Build",
        "acknowledge_skipped_searches": True,
    }
    draft = essay_setup(confirmPhase="draft", **kwargs)
    if draft.get("ok") is not True:
        return json.dumps(draft, indent=2) + "\n"
    saved = essay_setup(confirmPhase="confirm", **kwargs)
    if saved.get("ok") is not True:
        return json.dumps(saved, indent=2) + "\n"
    unassigned = student / "unassigned"
    unassigned.mkdir(parents=True, exist_ok=True)
    (unassigned / "brief.md").write_bytes(brief.read_bytes())
    attach_build_mcp(
        student,
        reviewer=True,
        user_config=home / "config.toml",
        include_user=True,
    )
    return None


def _tool_env(student: Path, env: dict[str, str]) -> dict[str, str]:
    child = dict(env)
    bin_dir = student / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "essay-writer"
    wrapper.write_text(
        f'#!/bin/sh\nexec {sys.executable} -m essay_writer "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    child["PATH"] = str(bin_dir) + os.pathsep + child.get("PATH", "")
    child["PYTHONPATH"] = str(_SRC) + os.pathsep + child.get("PYTHONPATH", "")
    child["ESSAY_WRITER_ROOT"] = str(student)
    return child


def _record_brief(
    binary: Path,
    home: Path,
    brief: Path,
    dest: Path,
    env: dict[str, str],
    facts: dict[str, object],
) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    brief_facts = dict(facts)
    brief_facts["brief"] = brief.stem
    stopped: str | None = None
    failed: str | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="record-run-") as temporary:
            student = Path(temporary) / "student"
            student.mkdir()
            try:
                prepared = _prepare(student, brief, home, env)
                if prepared is None:
                    child = _tool_env(student, env)
                    stopped, failed = _run_stages(binary, student, child)
                else:
                    gate = gate_refusal(prepared)
                    stopped, failed = (gate, None) if gate else (None, prepared)
            finally:
                _copy_tree(student, dest, env)
    except Exception as exc:
        stopped, failed = None, f"{exc}\n"
    if failed:
        save_error(dest, failed, env)
    elif stopped:
        save_refusal(dest, stopped, env)
    write_log(dest, brief_facts, env)
    return 1 if failed else 0


def _run_stages(
    binary: Path, student: Path, env: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """Run every stage in its own grok session. Return a gate stop or a host error."""
    for stage in STAGE_ORDER:
        print(f"stage {stage}", flush=True)
        command = [str(binary), *stage_launch(stage)["command"][1:]]
        command.extend(
            [
                "--cwd",
                str(student),
                "--session-id",
                str(uuid.uuid4()),
                "--always-approve",
                "--no-memory",
                "--no-auto-update",
                "--disable-web-search",
                "--max-turns",
                "60",
                "--output-format",
                "json",
                "-p",
                _STAGE_PROMPT.format(stage=stage),
            ]
        )
        try:
            code, output = _run(command, env, _STAGE_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout if isinstance(exc.stdout, str) else ""
            code = 1
        gate = gate_refusal(output)
        if gate is None and (code != 0 or _SESSION_IN_USE.search(output)):
            return None, output or "The step stopped.\n"
        if gate:
            return gate, None
    return None, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record a run on both briefs.")
    parser.add_argument("--grok-home", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    home = args.grok_home.expanduser().resolve()
    output = args.output.expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    if has_saved_memory(home):
        raise SystemExit(f"The grok home has saved memory: {home}")
    remembered = memory_enabled(os.environ, home)
    binary = find_grok(home)
    env = dict(os.environ)
    env["GROK_HOME"] = str(home)
    env["GROK_MEMORY"] = "0"
    env.pop("ESSAY_WRITER_RESOLVERS", None)
    os.environ["GROK_HOME"] = str(home)
    os.environ["GROK_MEMORY"] = "0"
    os.environ.pop("ESSAY_WRITER_RESOLVERS", None)
    try:
        _code, version_text = _run([str(binary), "--version"], env, 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit("The host is not grok 2.x.") from exc
    version_line = next((line.strip() for line in version_text.splitlines() if line.strip()), "")
    require_grok_2(version_line)
    try:
        _code, inspect_text = _run([str(binary), "inspect", "--json"], env, 60)
    except (OSError, subprocess.TimeoutExpired):
        inspect_text = ""
    if not inspect_text.strip():
        try:
            _code, inspect_text = _run([str(binary), "inspect"], env, 60)
        except (OSError, subprocess.TimeoutExpired):
            inspect_text = ""
    effort_ok = _model_accepted(binary, env, "grok-4.7", "high")
    high_ok = _model_accepted(binary, env, "grok-4.7-high", None)
    facts: dict[str, object] = {
        "version": version_line,
        "mcp_sources": mcp_sources(inspect_text),
        "effort_accepted": effort_ok,
        "high_accepted": high_ok,
        "sign_in": _sign_in(env, effort_ok or high_ok),
        "key_variables": _key_variables(env),
        "memory": remembered,
    }
    status = 0
    for brief in BRIEFS:
        status |= _record_brief(binary, home, brief, output / brief.stem, env, facts)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
