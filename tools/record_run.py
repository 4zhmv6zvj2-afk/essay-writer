"""Record one run of the essay tool on each brief in tests/fixtures."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from essay_writer.citations.cite_open import open_for_citation  # noqa: E402
from essay_writer.install.first_run_host import attach_build_mcp  # noqa: E402
from essay_writer.install.setup import essay_setup  # noqa: E402
from essay_writer.stages.stage_launch import stage_launch  # noqa: E402
from essay_writer.stages.writing_basics import STAGE_ORDER  # noqa: E402
from essay_writer.workspace.fingerprint import file_sha256  # noqa: E402

BRIEFS = (
    _ROOT / "tests" / "fixtures" / "okavango-brief-v1.md",
    _ROOT / "tests" / "fixtures" / "synth-mark-brief-v1.md",
)
_KEEP_ROOTS = {"Essay-writer", "uploads", "loose"}
_TEXT_SUFFIXES = {".csv", ".json", ".md", ".txt"}
_COPY_SUFFIXES = _TEXT_SUFFIXES | {".docx"}
_SKIP_NAMES = {"setup.secrets.json"}
_LOG_KEYS = ("XAI_API_KEY", "CONSENSUS_API_KEY", "OPENALEX_API_KEY", "ESSAY_WRITER_UNPAYWALL_EMAIL")
_SEARCH_KEYS = ("CONSENSUS_API_KEY", "OPENALEX_API_KEY")
_PASS = ("ESSAY_WRITER_TRUSTED_EGRESS", "ESSAY_WRITER_UNPAYWALL_EMAIL")
_PROXY = (
    "http_proxy",
    "https_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)
CONNECTORS = (
    "Agentmail",
    "banana-email",
    "cursor-testing",
    "Google Docs",
    "Google Sheets",
    "Google Slides",
    "Vercel",
    "Clerk",
    "Composio",
    "1231FS",
    "parallel-search",
)
_ESSAY = {"essay-writer", "essay-reviewer"}
_BUILTIN = {"builtin", "built-in", "grok", "file", "shell", "tools"}
_CALLS = {"CallDynamicTool", "GetDynamicTools", "SendToAgent", "SendToCall", "ConnectScm"}
_DISALLOWED = (
    "Execute,FetchMcpResource,update_goal,workflow,image_gen,image_edit,"
    "image_to_video,reference_to_video,video_gen,XSearch,SendFeedback"
)
_STAGE_TIMEOUT = 1800
_LIGHT_STAGES = frozenset({"1", "2", "3", "8", "9", "10"})
_LIGHT_STAGE_TIMEOUT = 300
_PROBE_TIMEOUT = 180
_AUTH_FILES = ("auth.json", "agent_id", "sign-in-page.json")
_PREPARE_LOCK = threading.Lock()
_VERSION = re.compile(r"\b(\d+)\.(\d+)(?:\.\d+)*\b")
_BARE_VERSION = re.compile(r"2\.\d+(?:\.\d+)*")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_HOME = re.compile(r"(?<![A-Za-z0-9._-])/(?:Users|home)/[^/\s]+")
_TOKEN = re.compile(r"\b(?:sk|pk|xai|ghp|gho)-[A-Za-z0-9_\-]{8,}\b")
_BEARER = re.compile(r"(?i)Bearer\s+\S+")
_ASSIGN = re.compile(r"export\s+ESSAY_WRITER_[A-Z0-9_]+|ESSAY_WRITER_[A-Z0-9_]+\s*=")
_SHELL = re.compile(r"python3?\s+-m\s+essay_writer|(?:^|[\s\"'])src/")
_SESSION_IN_USE = re.compile(r"Session ID \S+ is already in use\.")
_XML_ENCODING = {
    "utf-8": "UTF-8",
    "utf-16": "UTF-16",
    "utf-16-le": "UTF-16LE",
    "utf-16-be": "UTF-16BE",
    "utf-16-be-bom": "UTF-16BE",
    "utf-32": "UTF-32",
    "utf-32-le": "UTF-32LE",
    "utf-32-be": "UTF-32BE",
    "utf-32-be-bom": "UTF-32BE",
}
_ROTATION_SUFFIX = " must be rotated"
_TOOLS = _SRC / "essay_writer" / "prompts" / "chat" / "tools.json"
_STAGE_PROMPT = (
    "Use the essay-writer tools for stage {stage} only. "
    "The assignment brief is loose/brief.md. "
    "The file-work choice is Grok Build. "
    "Confirm a step when the tool asks for it. "
    "Use OpenAlex, Crossref, and Unpaywall. "
    "Use Consensus only when a key is already available. "
    "When a Word file needs the independent review, use the reviewer tool. "
    "Do not invent a student name. "
    "Do not change a tool file by hand. "
    "If the tool refuses this step, stop and repeat the refusal."
)
_ISOLATION = """\
[cli]
use_leader = false
[features]
shared_daemon = false
managed_config = false
image_gen = false
video_gen = false
[goal]
enabled = false
[managed_mcps]
enabled = false
gateway_tools_enabled = false
[compat.cursor]
skills = false
rules = false
agents = false
mcps = false
hooks = false
[compat.claude]
skills = false
rules = false
agents = false
mcps = false
hooks = false
[compat.codex]
skills = false
hooks = false
"""


def require_grok_2(line: str) -> None:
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
    return list(open_for_citation(path).printed_pages)


def save_paper(path: Path, dest: Path, env: Mapping[str, str] | None = None) -> Path | None:
    keys = dict(_search_needles(env or {}))
    if _name_leak((path.name,), keys):
        return None
    target = dest / "papers" / f"{path.name}.json"
    if target.exists():
        if _name_leak((path.parent.name,), keys):
            return None
        target = dest / "papers" / f"{path.parent.name}-{path.name}.json"
    note = {"name": path.name, "sha256": file_sha256(path), "printed_pages": printed_pages(path)}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(note, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}", flush=True)
    return target


def _search_needles(env: Mapping[str, str]) -> list[tuple[str, str]]:
    """Full values of the search keys held for the essay server, longest first.

    A host variable, and ESSAY_WRITER_UNPAYWALL_EMAIL, are not needles.
    The full value is the only needle.
    """
    found: list[tuple[str, str]] = []
    for name in _SEARCH_KEYS:
        raw = env.get(name, "")
        value = raw.strip() if isinstance(raw, str) else ""
        if value:
            found.append((name, value))
    found.sort(key=lambda item: len(item[1]), reverse=True)
    return found


def redact(text: str, env: Mapping[str, str]) -> str:
    cleaned = text
    for _name, value in _search_needles(env):
        cleaned = cleaned.replace(value, "")
    cleaned = _EMAIL.sub("", cleaned)
    cleaned = _HOME.sub("", cleaned)
    cleaned = _TOKEN.sub("", cleaned)
    cleaned = _BEARER.sub("", cleaned)
    return cleaned


def rotation_line(name: str) -> str:
    return f"{name}{_ROTATION_SUFFIX}"


def _rotation_notice(text: str) -> str | None:
    lines = text.splitlines()
    if not lines:
        return None
    for line in lines:
        if not line.endswith(_ROTATION_SUFFIX):
            return None
        name = line[: -len(_ROTATION_SUFFIX)]
        if not name or any(char.isspace() for char in name) or name not in _SEARCH_KEYS:
            return None
    return "".join(f"{line}\n" for line in lines)


def key_leak(text: str, keys: Mapping[str, str]) -> str | None:
    for name, value in _search_needles(keys):
        if value in text:
            return name
    return None


def _name_leak(parts: tuple[str, ...] | list[str], keys: Mapping[str, str]) -> str | None:
    for part in parts:
        found = key_leak(part, keys)
        if found:
            return found
    return None


_KEY_ENCODINGS = ("utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")


def _content_leak(path: Path, keys: Mapping[str, str]) -> str | None:
    data = path.read_bytes()
    opened = _open_text(data)
    if opened is not None:
        text = opened[0]
        return key_leak(text, keys) or key_leak(html.unescape(text), keys)
    for name, value in _search_needles(keys):
        for encoding in _KEY_ENCODINGS:
            if value.encode(encoding) in data:
                return name
    return None


def _path_leak(path: Path, root: Path, keys: Mapping[str, str]) -> str | None:
    found = _name_leak(path.relative_to(root).parts, keys)
    if found is None and path.is_file():
        return _content_leak(path, keys)
    return found


def _drop_leaking_tree(root: Path, env: Mapping[str, str]) -> None:
    keys = dict(_search_needles(env))
    if not keys or not root.is_dir():
        return
    paths = sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True)
    for path in paths:
        if not path.exists():
            continue
        found = _path_leak(path, root, keys)
        if not found:
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def render_run_log(facts: Mapping[str, object], env: Mapping[str, str]) -> str:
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
    ]
    tail = [
        f"cross-session memory: {'on' if facts.get('memory') else 'off'}",
        f"brief: {facts.get('brief', '')}",
    ]
    warning = facts.get("warning")
    if isinstance(warning, str) and warning:
        tail.append(f"warning: {warning}")
    text = (
        redact("\n".join(lines), env)
        + f"\nkey variable: {key_line}\n"
        + redact("\n".join(tail) + "\n", env)
    )
    rotate = facts.get("rotate")
    if isinstance(rotate, list):
        text += "".join(rotation_line(str(name)) + "\n" for name in rotate)
    return text


def write_log(dest: Path, facts: Mapping[str, object], env: Mapping[str, str]) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "run-log.txt"
    path.write_text(render_run_log(facts, env), encoding="utf-8")
    print(f"wrote {path}", flush=True)
    return path


def _scrub_roots(student: Path) -> tuple[str, ...]:
    return tuple(sorted({str(student), str(student.resolve())}, key=len, reverse=True))


def _scrub_with_roots(text: str, roots: tuple[str, ...]) -> str:
    if not text:
        return text
    cleaned = text
    for old in roots:
        cleaned = cleaned.replace(old, "/student")
    return cleaned


def scrub(text: str, student: Path) -> str:
    return _scrub_with_roots(text, _scrub_roots(student))


def _write_text(dest: Path, name: str, body: str) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / name
    path.write_text(body, encoding="utf-8")
    print(f"wrote {path}", flush=True)
    return path


def save_refusal(
    dest: Path,
    text: str,
    env: Mapping[str, str] | None = None,
    name: str = "refusal.txt",
    student: Path | None = None,
) -> Path:
    body = scrub(text, student) if student is not None else text
    if env is not None:
        body = redact(body, env)
    return _write_text(dest, name, body)


def save_error(
    dest: Path,
    text: str,
    env: Mapping[str, str] | None = None,
    student: Path | None = None,
) -> Path:
    notice = _rotation_notice(text)
    if notice is not None:
        written = _write_text(dest, "error.txt", notice)
    else:
        written = save_refusal(dest, text, env, "error.txt", student)
    if env is not None:
        _drop_leaking_tree(dest, env)
    return written


def child_env(parent: Mapping[str, str], home: Path) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "GROK_HOME": str(home),
        "PATH": parent.get("PATH", ""),
        "LANG": parent.get("LANG") or "C.UTF-8",
    }
    for name in _PROXY + _PASS:
        value = parent.get(name, "").strip()
        if value:
            env[name] = parent[name]
    return env


class SearchKeySocket:
    """Hands search keys to the essay-writer process over a localhost socket.

    The bytes are not written down.
    """

    def __init__(self, keys: Mapping[str, str]) -> None:
        self._keys = {name: value for name, value in keys.items() if value}
        self.token = secrets.token_hex(16)
        while any(len(value) >= 4 and value[-4:] in self.token for value in self._keys.values()):
            self.token = secrets.token_hex(16)
        self._open = True
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while self._open:
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with conn:
                token = conn.recv(128).decode(errors="replace")
                body = self._keys if token == self.token else {}
                conn.sendall(json.dumps(body).encode())

    def close(self) -> None:
        self._open = False
        self._sock.close()


def write_key_wrapper(student: Path, relay: SearchKeySocket) -> Path:
    path = student / ".bin" / "essay-writer"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, socket, sys\n"
        f"_s = socket.create_connection(('127.0.0.1', {relay.port}))\n"
        f"_s.sendall({relay.token!r}.encode())\n"
        "os.environ.update(json.loads(_s.recv(65536).decode() or '{}'))\n"
        "_s.close()\n"
        f"os.environ['PYTHONPATH'] = {str(_SRC)!r}\n"
        f"os.environ['ESSAY_WRITER_ROOT'] = {str(student)!r}\n"
        f"os.execv({sys.executable!r}, [{sys.executable!r}, '-m', 'essay_writer', *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    path.chmod(0o700)
    return path


def _servers(student: Path, writer: tuple[str, list[str]]) -> str:
    blocks = []
    command, cmd_args = writer
    specs = (
        ("essay-writer", command, cmd_args),
        ("essay-reviewer", sys.executable, ["-m", "essay_writer", "--reviewer"]),
    )
    for name, command, args in specs:
        rendered = ", ".join(json.dumps(arg) for arg in args)
        env = (
            f"PYTHONPATH = {json.dumps(str(_SRC))}, ESSAY_WRITER_ROOT = {json.dumps(str(student))}"
        )
        blocks.append(
            f"[mcp_servers.{name}]\n"
            f"command = {json.dumps(command)}\n"
            f"args = [{rendered}]\n"
            f"cwd = {json.dumps(str(student))}\n"
            f"enabled = true\n"
            f"env = {{ {env} }}\n"
        )
    return "\n".join(blocks)


def writer_tools() -> frozenset[str]:
    data = json.loads(_TOOLS.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else []
    return frozenset(
        row["tool"] for row in rows if isinstance(row, dict) and isinstance(row.get("tool"), str)
    )


def reviewer_tools() -> frozenset[str]:
    return frozenset({"essay_review"})


def _group_id(name: str) -> str:
    return name[len("inline:") :] if name.startswith("inline:") else name


def _groups(payload: Mapping[str, object]) -> dict[str, set[str]] | None:
    raw = payload.get("groups")
    if raw is None:
        raw = payload.get("toolGroups")
    if not isinstance(raw, list):
        return None
    groups: dict[str, set[str]] = {}
    for item in raw:
        if not isinstance(item, dict):
            return None
        name = item.get("name") or item.get("server")
        tools = item.get("tools")
        if not isinstance(name, str) or not isinstance(tools, list):
            return None
        groups.setdefault(_group_id(name), set()).update(
            tool for tool in tools if isinstance(tool, str)
        )
    return groups


def probe_problem(payload: Mapping[str, object]) -> str | None:
    groups = _groups(payload)
    if groups is None:
        return "The probe did not report tool groups."
    prompt = payload.get("prompt")
    if isinstance(prompt, str):
        for name in CONNECTORS:
            if name in prompt:
                return f"The probe prompt has a connector catalog ({name})."
    expected = {"essay-writer": writer_tools(), "essay-reviewer": reviewer_tools()}
    for group, tools in expected.items():
        got = groups.get(group)
        if got is None:
            return f"The probe did not report {group}."
        missing = sorted(tools - got)
        if missing:
            listed = ", ".join(missing)
            return f"The session is missing {listed}. grok mcp doctor may skip a dotted tool name."
    for name, tools in groups.items():
        if name not in _ESSAY and name not in _BUILTIN:
            return f"The probe listed {name}."
        for tool in tools:
            if any(tool == catalog or catalog in tool for catalog in CONNECTORS):
                return f"The probe listed {tool}."
    return None


def inspect_problem(sources: object) -> str | None:
    if isinstance(sources, str):
        listed = mcp_sources(sources)
    elif isinstance(sources, (list, tuple, set, frozenset)):
        listed = [item for item in sources if isinstance(item, str)]
    else:
        listed = []
    if any(_group_id(name) == "essay-writer" for name in listed):
        return None
    return "grok inspect did not list essay-writer."


def _objects(raw: str) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    start = 0
    decoder = json.JSONDecoder()
    while True:
        mark = raw.find("{", start)
        if mark < 0:
            return found
        try:
            obj, end = decoder.raw_decode(raw, mark)
        except json.JSONDecodeError:
            start = mark + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        start = end


def _calls(text: str) -> list[tuple[str, str, str]]:
    calls: list[tuple[str, str, str]] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            inner = node.get("input") if isinstance(node.get("input"), dict) else {}
            if not inner and isinstance(node.get("arguments"), dict):
                inner = node["arguments"]
            namespace = inner.get("namespace") or inner.get("server") or node.get("server") or ""
            tool = inner.get("toolName") or node.get("toolName") or ""
            name = node.get("name") if isinstance(node.get("name"), str) else ""
            if name in _CALLS:
                calls.append((name, str(namespace), str(tool)))
            elif node.get("isDynamicToolCall") is True or node.get("harnessToolName") == "mcp":
                calls.append(("mcp", str(namespace), str(tool)))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for obj in _objects(text):
        walk(obj)
    return calls


def _connect_auth(namespace: str, tool: str) -> bool:
    pair = f"{namespace} {tool}".casefold()
    return "connect" in pair and "auth" in pair


def scan_calls(text: str) -> tuple[str | None, str | None]:
    void = None
    warning = None
    for kind, namespace, tool in _calls(text):
        if kind in {"SendToAgent", "SendToCall", "ConnectScm"}:
            void = void or kind
        elif _connect_auth(namespace, tool):
            void = void or "connect"
        elif kind == "GetDynamicTools" and namespace not in _ESSAY:
            warning = warning or "GetDynamicTools"
        elif kind in {"CallDynamicTool", "mcp"} and namespace not in _ESSAY:
            void = void or (namespace or kind)
    return void, warning


def saw_essay_call(text: str) -> bool:
    return any(
        namespace == "essay-writer" and kind in {"CallDynamicTool", "mcp"}
        for kind, namespace, _tool in _calls(text)
    )


def session_rules(home: Path) -> list[str]:
    """Rules for the probe and every stage. No stage allows Bash, Write, or Edit.

    Read is denied for the recording home, this checkout, the operator home, and
    /cursor. essay-writer and essay-reviewer write the temporary student folder.
    A file-tool allow is not added for any stage.
    """
    denies = [
        "MCPTool(cursor__*)",
        "Bash",
        "WebFetch",
        "WebSearch",
        "Write",
        "Edit",
    ]
    folders: list[str] = []
    for folder in (
        str(home.expanduser().resolve()),
        str(_ROOT),
        str(Path.home().resolve()),
        "/cursor",
    ):
        if folder not in folders:
            folders.append(folder)
    denies.extend(f"Read({folder}/**)" for folder in folders)
    args = [
        "--permission-mode",
        "dontAsk",
        "--allow",
        "MCPTool(essay-writer__*)",
        "--allow",
        "MCPTool(essay-reviewer__*)",
        "--allow",
        "MCPTool(user-essay-writer-*)",
        "--allow",
        "MCPTool(user-essay-reviewer-*)",
    ]
    for rule in denies:
        args.extend(["--deny", rule])
    args.extend(
        [
            "--disallowed-tools",
            _DISALLOWED,
            "--no-memory",
            "--no-subagents",
            "--disable-web-search",
            "--no-auto-update",
        ]
    )
    return args


def recorded_stage_argv(
    stage: str,
    args: list[str],
    *,
    version_line: str | None = None,
) -> list[str]:
    """Stage flags plus the recorded-run arguments.

    The recorded rules already carry --no-memory. A unified 2.x stage command
    also ends with that flag, so the joined command would carry it twice.
    Keep one. An older stage command is unchanged.
    """
    launch = stage_launch(stage, version_line=version_line)["command"][1:]
    if launch[-1:] == ["--no-memory"] and "--no-memory" in args:
        launch = launch[:-1]
    return [*launch, *args]


def stage_timeout(stage: str) -> int:
    return _LIGHT_STAGE_TIMEOUT if stage in _LIGHT_STAGES else _STAGE_TIMEOUT


def stage_args(
    stage: str,
    prompt: str,
    *,
    home: Path,
    turns: str | None = None,
    cwd: str | None = None,
    session: str | None = None,
) -> list[str]:
    if turns:
        limit = turns
    elif stage in {"annotated-bibliography", "critical-review"}:
        limit = "120"
    elif stage in _LIGHT_STAGES:
        limit = "20"
    else:
        limit = "60"
    text = prompt
    if "Never set or export" not in text:
        text += " Never set or export an ESSAY_WRITER_ variable."
    args = [*session_rules(home), "--max-turns", limit, "--output-format", "json"]
    if cwd:
        args[0:0] = ["--cwd", cwd]
    if session:
        args[0:0] = ["--session-id", session]
    args.extend(["-p", text])
    return args


def _primary(raw: str) -> dict[str, object]:
    chosen: dict[str, object] = {}
    for obj in _objects(raw):
        if "stopReason" in obj or "stop_reason" in obj or "text" in obj:
            chosen = obj
    return chosen


def _reason(text: str) -> str | None:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        obj = None
    if isinstance(obj, dict) and obj.get("ok") is False:
        reason = obj.get("reason") or obj.get("refused")
        return str(reason) if isinstance(reason, str) and reason else text
    if "The current stage is " in text:
        return text
    return None


def _advanced(before: dict | None, after: dict | None, stage: str) -> bool:
    if not isinstance(after, dict):
        return False
    saved = after.get("saved")
    if not isinstance(saved, list) or stage not in saved:
        return False
    if stage == STAGE_ORDER[-1]:
        return True
    current = after.get("current")
    previous = before.get("current") if isinstance(before, dict) else None
    return current not in (None, stage, previous)


def judge(
    raw: str,
    before: dict | None,
    after: dict | None,
    stage: str,
    exit_code: int = 0,
) -> dict[str, object]:
    obj = _primary(raw)
    stop = str(obj.get("stopReason") or obj.get("stop_reason") or "")
    turns = obj.get("num_turns", obj.get("turns", 0))
    text = obj.get("text") if isinstance(obj.get("text"), str) else raw
    message = text.strip()[:500]
    base: dict[str, object] = {
        "stop_reason": stop,
        "turns": turns if isinstance(turns, int) else 0,
        "exit_code": exit_code,
        "message": message,
    }
    if stop == "max_turn_requests":
        note = "stop: max_turn_requests"
        return {**base, "kind": "error", "text": note + "\n", "message": note}
    if _ASSIGN.search(raw) or _SHELL.search(raw):
        return {
            **base,
            "kind": "error",
            "text": "The session changed the tool or ran it from the shell.\n",
        }
    void, _warning = scan_calls(raw)
    if void:
        return {**base, "kind": "error", "text": f"The session called {void}.\n"}
    reason = _reason(text)
    if reason and not _advanced(before, after, stage):
        body = reason if reason.endswith("\n") else reason + "\n"
        return {**base, "kind": "refusal", "text": body, "message": reason.strip()[:500]}
    if not _advanced(before, after, stage):
        return {**base, "kind": "error", "text": "The stage did not advance.\n"}
    if not saw_essay_call(raw):
        return {**base, "kind": "error", "text": "The session made no essay-writer call.\n"}
    return {**base, "kind": "ok", "text": message}


def _cursor_path(path: Path) -> bool:
    text = str(path).casefold()
    return ".cursor" in text or "/cursor/" in text or "cursor-agent" in text


def find_grok(home: Path) -> Path:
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
        if candidate.is_file() and candidate.name == "grok" and not _cursor_path(candidate):
            return candidate.resolve()
    raise SystemExit(
        "The grok program was not found. Install Grok Build before running this script."
    )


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
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=dict(env),
        timeout=timeout,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _launch(binary: Path, env: Mapping[str, str], args: list[str], timeout: int) -> tuple[int, str]:
    try:
        return _run([str(binary), *args], env, timeout)
    except subprocess.TimeoutExpired as exc:
        text = exc.stdout if isinstance(exc.stdout, str) else ""
        return 1, text or "The step stopped.\n"


def mcp_sources(raw: str) -> list[str]:
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if "mcp" in str(key).casefold() and isinstance(value, dict):
                    found.extend(
                        name.strip() for name in value if isinstance(name, str) and name.strip()
                    )
                elif "mcp" in str(key).casefold() and isinstance(value, list):
                    for item in value:
                        if isinstance(item, str) and item.strip():
                            found.append(item.strip())
                        elif isinstance(item, dict):
                            name = item.get("name") or item.get("id")
                            if isinstance(name, str) and name.strip():
                                found.append(name.strip())
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    try:
        walk(json.loads(raw))
    except json.JSONDecodeError:
        capture = False
        for line in raw.splitlines():
            folded = line.strip().casefold()
            if "mcp" in folded and folded.endswith(":"):
                capture = True
                continue
            if not capture or not line.startswith((" ", "\t", "-", "*")):
                capture = False if capture and line.strip() else capture
                continue
            token = line.strip(" -*\t").split()
            if token and re.fullmatch(r"[A-Za-z0-9_.:-]+", token[0]):
                found.append(token[0])
    unique: list[str] = []
    for name in found:
        if name not in unique:
            unique.append(name)
    return unique


def _refusal_slice(raw: str) -> str | None:
    start = 0
    failed: str | None = None
    while True:
        mark = raw.find("{", start)
        if mark < 0:
            return failed
        depth = 0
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
                    break
        else:
            return failed


def gate_refusal(text: str) -> str | None:
    if not text or _SESSION_IN_USE.search(text):
        return None
    found = _refusal_slice(text)
    if found:
        return found
    if "essay.product." in text:
        return text
    return None


def _pointer(student: Path) -> dict | None:
    found = [path for path in student.rglob("stage.json") if path.parent.name == "tracking"]
    if not found:
        return None
    try:
        data = json.loads(found[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _stage_open(pointer: dict | None, stage: str) -> bool:
    if pointer is None:
        return stage == STAGE_ORDER[0]
    return pointer.get("current") == stage


def _save_stage(
    dest: Path,
    stage: str,
    judged: Mapping[str, object],
    keys: Mapping[str, str],
    leaks: list[str] | None = None,
) -> None:
    path = dest / "stages" / f"{stage}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {key: judged.get(key) for key in ("exit_code", "stop_reason", "message", "turns")}
    for key, value in list(body.items()):
        if not isinstance(value, str):
            continue
        found = key_leak(value, keys)
        if leaks is not None and found and found not in leaks:
            leaks.append(found)
        body[key] = redact(value, keys)
    path.write_text(json.dumps(body) + "\n", encoding="utf-8")
    print(f"wrote {path}", flush=True)


def _word_parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=False,
        remove_blank_text=False,
        huge_tree=False,
    )


def _word_slots(root: etree._Element) -> list[tuple[etree._Element, str]]:
    slots: list[tuple[etree._Element, str]] = []

    def walk(el: etree._Element) -> None:
        if isinstance(el.tag, str):
            slots.append((el, "text"))
        for child in el:
            walk(child)
            slots.append((child, "tail"))

    walk(root)
    return slots


def _slot_text(el: etree._Element, kind: str) -> str:
    raw = el.text if kind == "text" else el.tail
    return raw or ""


def _set_slot(el: etree._Element, kind: str, value: str) -> None:
    stored = value or None
    if kind == "text":
        el.text = stored
    else:
        el.tail = stored


def _word_character_data(data: bytes) -> str:
    root = etree.fromstring(data, _word_parser())
    return "".join(_slot_text(el, kind) for el, kind in _word_slots(root))


def _cut_needles(pieces: list[str], needles: list[str]) -> list[str]:
    if not pieces or not needles:
        return list(pieces)
    joined = "".join(pieces)
    drop = [False] * len(joined)
    for needle in needles:
        start = 0
        while start <= len(joined) - len(needle):
            at = joined.find(needle, start)
            if at < 0:
                break
            for index in range(at, at + len(needle)):
                drop[index] = True
            start = at + 1
    if not any(drop):
        return list(pieces)
    kept: list[str] = []
    pos = 0
    for piece in pieces:
        chars: list[str] = []
        for char in piece:
            if not drop[pos]:
                chars.append(char)
            pos += 1
        kept.append("".join(chars))
    return kept


def _rewrite_word_part(
    data: bytes,
    needles: list[str],
    student: Path,
    encoding: str,
    *,
    roots: tuple[str, ...] | None = None,
) -> bytes | None:
    root = etree.fromstring(data, _word_parser())
    slots = _word_slots(root)
    original = [_slot_text(el, kind) for el, kind in slots]
    resolved_roots = _scrub_roots(student) if roots is None else roots
    cut = _cut_needles([_scrub_with_roots(piece, resolved_roots) for piece in original], needles)
    if cut == original:
        return None
    for (el, kind), value in zip(slots, cut, strict=True):
        _set_slot(el, kind, value)
    rewritten = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    text = rewritten.decode("utf-8")
    declared = _XML_ENCODING[encoding]
    text = text.replace("encoding='UTF-8'", f"encoding='{declared}'", 1)
    text = text.replace('encoding="UTF-8"', f'encoding="{declared}"', 1)
    return _encode_text(_drop_stored_text(text, needles), encoding)


def _text_part(name: str) -> bool:
    folded = name.casefold()
    return folded.endswith(".xml") or folded.endswith(".rels")


def _bom_encoding(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\xff\xfe\x00\x00"):
        return "utf-32", "utf-32"
    if data.startswith(b"\x00\x00\xfe\xff"):
        return "utf-32", "utf-32-be-bom"
    if data.startswith(b"\xff\xfe"):
        return "utf-16", "utf-16"
    if data.startswith(b"\xfe\xff"):
        return "utf-16", "utf-16-be-bom"
    return None


def _nul_at(data: bytes, width: int, index: int) -> bool:
    return set(data[index::width]) == {0}


def _wide_encoding(data: bytes) -> str | None:
    if len(data) >= 4 and len(data) % 4 == 0 and data.startswith(b"<\x00\x00\x00"):
        return "utf-32-le"
    if len(data) >= 4 and len(data) % 4 == 0 and data.startswith(b"\x00\x00\x00<"):
        return "utf-32-be"
    if len(data) >= 2 and len(data) % 2 == 0 and data.startswith(b"<\x00"):
        return "utf-16-le"
    if len(data) >= 2 and len(data) % 2 == 0 and data.startswith(b"\x00<"):
        return "utf-16-be"
    if len(data) >= 8 and len(data) % 4 == 0:
        if _nul_at(data, 4, 1) and _nul_at(data, 4, 2) and _nul_at(data, 4, 3):
            return "utf-32-le"
        if _nul_at(data, 4, 0) and _nul_at(data, 4, 1) and _nul_at(data, 4, 2):
            return "utf-32-be"
    if len(data) >= 4 and len(data) % 2 == 0:
        if _nul_at(data, 2, 1):
            return "utf-16-le"
        if _nul_at(data, 2, 0):
            return "utf-16-be"
    return None


def _open_text(data: bytes) -> tuple[str, str] | None:
    marked = _bom_encoding(data)
    if marked is not None:
        codec, write_as = marked
        return data.decode(codec), write_as
    wide = _wide_encoding(data)
    if wide is not None:
        return data.decode(wide), wide
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return None


def _encode_text(text: str, encoding: str) -> bytes:
    if encoding == "utf-32-be-bom":
        return b"\x00\x00\xfe\xff" + text.encode("utf-32-be")
    if encoding == "utf-16-be-bom":
        return b"\xfe\xff" + text.encode("utf-16-be")
    return text.encode(encoding)


def _drop_stored_text(text: str, needles: list[str]) -> str:
    forms: list[str] = []
    for value in needles:
        for form in (escape(value), value):
            if form and form not in forms:
                forms.append(form)
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, "")
    return text


def _stored_forms(needles: list[str]) -> list[bytes]:
    texts: list[str] = []
    for value in needles:
        for text in (escape(value), value):
            if text not in texts:
                texts.append(text)
    texts.sort(key=len, reverse=True)
    forms: list[bytes] = []
    for text in texts:
        for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
            encoded = text.encode(encoding)
            if encoded not in forms:
                forms.append(encoded)
    return forms


def _docx_plain(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            chunks: list[str] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                data = archive.read(info.filename)
                opened = _open_text(data)
                if opened is None:
                    if _text_part(info.filename):
                        return None
                    chunks.append(data.decode("latin-1"))
                    continue
                text, _encoding = opened
                chunks.append(text)
                chunks.append(html.unescape(text))
                if _text_part(info.filename):
                    chunks.append(_word_character_data(data))
            return "\n".join(chunks)
    except Exception:
        return None


def _strip_part(
    name: str,
    data: bytes,
    needles: list[str],
    student: Path,
    *,
    roots: tuple[str, ...] | None = None,
) -> bytes:
    opened = _open_text(data)
    if opened is None:
        if _text_part(name) and data:
            raise UnicodeError(name)
        for form in _stored_forms(needles):
            data = data.replace(form, b"")
        return data
    text, encoding = opened
    if _text_part(name):
        updated = _rewrite_word_part(data, needles, student, encoding, roots=roots)
        if updated is not None:
            return updated
    return _encode_text(_drop_stored_text(text, needles), encoding)


def _write_redacted_docx(source: Path, target: Path, env: Mapping[str, str], student: Path) -> None:
    needles = [value for _name, value in _search_needles(env)]
    roots = _scrub_roots(student)
    with zipfile.ZipFile(source) as archive, zipfile.ZipFile(target, "w") as copied:
        for info in archive.infolist():
            if info.is_dir():
                continue
            data = _strip_part(
                info.filename, archive.read(info.filename), needles, student, roots=roots
            )
            copied.writestr(info, data)


def _copy_tree(
    student: Path, dest: Path, env: Mapping[str, str], leaks: list[str] | None = None
) -> str | None:
    word_blocked = False
    text_blocked = False
    keys = dict(_search_needles(env))
    for path in sorted(student.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(student)
        if not relative.parts or relative.parts[0] not in _KEEP_ROOTS:
            continue
        if (
            path.name in _SKIP_NAMES
            or path.suffix.casefold() == ".zip"
            or ".grok" in relative.parts
        ):
            continue
        named = _name_leak(relative.parts, keys)
        if named:
            if leaks is not None and named not in leaks:
                leaks.append(named)
            continue
        if path.suffix.casefold() == ".pdf":
            save_paper(path, dest, env)
            continue
        if path.suffix.casefold() not in _COPY_SUFFIXES:
            continue
        target = dest / relative
        if path.suffix.casefold() == ".docx":
            plain = _docx_plain(path)
            if plain is None:
                word_blocked = True
                continue
            found = key_leak(plain, keys)
            if leaks is not None and found and found not in leaks:
                leaks.append(found)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                if found:
                    _write_redacted_docx(path, target, env, student)
                else:
                    target.write_bytes(path.read_bytes())
            except Exception:
                word_blocked = True
                target.unlink(missing_ok=True)
                continue
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                opened = _open_text(path.read_bytes())
            except UnicodeError:
                text_blocked = True
                continue
            if opened is None:
                text_blocked = True
                continue
            text, encoding = opened
            found = key_leak(text, keys) or key_leak(html.unescape(text), keys)
            if leaks is not None and found and found not in leaks:
                leaks.append(found)
            cleaned = _drop_stored_text(redact(scrub(text, student), env), list(keys.values()))
            target.write_bytes(_encode_text(cleaned, encoding))
        print(f"wrote {target}", flush=True)
    if word_blocked:
        return "A Word file could not be scanned.\n"
    if text_blocked:
        return "A text file could not be scanned.\n"
    return None


def _scan_dir(root: Path) -> tuple[str | None, str | None]:
    void = None
    warning = None
    if not root.is_dir():
        return None, None
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in {".json", ".jsonl", ".txt", ".log"}:
            continue
        opened = _open_text(path.read_bytes())
        if opened is None:
            continue
        found, warn = scan_calls(opened[0])
        void = void or found
        warning = warning or warn
    return void, warning


def _leak_dir(root: Path, keys: Mapping[str, str]) -> list[str]:
    names: list[str] = []
    if not root.is_dir():
        return names
    for path in root.rglob("*"):
        found = _path_leak(path, root, keys)
        if found and found not in names:
            names.append(found)
    return names


def _enable(binary: Path, env: Mapping[str, str], name: str) -> dict[str, object]:
    try:
        code, _text = _run([str(binary), "mcp", "enable", name], env, 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"identifier": name, "enabled": False, "reason": str(exc)}
    return {"identifier": name, "enabled": code == 0, "returncode": code}


def _prepare(
    student: Path,
    brief: Path,
    home: Path,
    env: dict[str, str],
    binary: Path,
    relay: SearchKeySocket,
) -> str | None:
    with _PREPARE_LOCK:
        previous = os.environ.get("ESSAY_WRITER_ROOT")
        os.environ["ESSAY_WRITER_ROOT"] = str(student)
        try:
            return _prepare_student(student, brief, home, env, binary, relay)
        finally:
            if previous is None:
                os.environ.pop("ESSAY_WRITER_ROOT", None)
            else:
                os.environ["ESSAY_WRITER_ROOT"] = previous


def _prepare_student(
    student: Path,
    brief: Path,
    home: Path,
    env: dict[str, str],
    binary: Path,
    relay: SearchKeySocket,
) -> str | None:
    kwargs = {
        "app_path": str(student),
        "kb1_path": str(student / "KB1"),
        "acknowledge_skipped_searches": True,
    }
    draft = essay_setup(step="preview", **kwargs)
    if draft.get("ok") is not True:
        return json.dumps(draft, indent=2) + "\n"
    saved = essay_setup(step="save", **kwargs)
    if saved.get("ok") is not True:
        return json.dumps(saved, indent=2) + "\n"
    loose = student / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "brief.md").write_bytes(brief.read_bytes())
    clean = child_env(env, home)
    attach_build_mcp(
        student,
        reviewer=True,
        user_config=home / "config.toml",
        include_user=True,
        enable=lambda name: _enable(binary, clean, name),
    )
    writer = write_key_wrapper(student, relay)
    table = _servers(student, (str(writer), []))
    (home / "config.toml").write_text(_ISOLATION + "\n" + table, encoding="utf-8")
    (student / ".grok").mkdir(parents=True, exist_ok=True)
    (student / ".grok" / "config.toml").write_text(table, encoding="utf-8")
    return None


def _host_error(output: str, code: int) -> str | None:
    if gate_refusal(output):
        return None
    if code != 0 or _SESSION_IN_USE.search(output):
        return output or "The step stopped.\n"
    return None


def _run_stages(
    binary: Path,
    student: Path,
    env: Mapping[str, str],
    dest: Path,
    home: Path,
    keys: Mapping[str, str] | None = None,
    leaks: list[str] | None = None,
    sources: object = None,
) -> tuple[str | None, str | None]:
    problem = inspect_problem(sources)
    if problem:
        return None, problem if problem.endswith("\n") else problem + "\n"
    for stage in STAGE_ORDER:
        before = _pointer(student)
        if not _stage_open(before, stage):
            return None, "The tool's stage pointer does not allow this step.\n"
        print(f"{dest.name}: stage {stage}", flush=True)
        args = stage_args(
            stage,
            _STAGE_PROMPT.format(stage=stage),
            home=home,
            cwd=str(student),
            session=str(uuid.uuid4()),
        )
        code, output = _launch(binary, env, recorded_stage_argv(stage, args), stage_timeout(stage))
        gate = gate_refusal(output)
        if gate:
            return gate, None
        failed = _host_error(output, code)
        if failed:
            return None, scrub(failed, student)
        judged = judge(output, before, _pointer(student), stage, code)
        judged["message"] = scrub(str(judged["message"]), student)
        _save_stage(dest, stage, judged, keys or {}, leaks)
        if judged["kind"] == "refusal":
            return scrub(str(judged["text"]), student), None
        if judged["kind"] == "error":
            return None, scrub(str(judged["text"]), student)
    return None, None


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
    clean = child_env(env, home)
    keys = dict(_search_needles(env))
    relay = SearchKeySocket(keys)
    stopped: str | None = None
    failed: str | None = None
    leaks: list[str] = []
    void = None
    warning = None
    unread: str | None = None
    student: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="record-run-") as temporary:
            student = Path(temporary) / "student"
            student.mkdir()
            try:
                prepared = _prepare(student, brief, home, env, binary, relay)
                if prepared is None:
                    stopped, failed = _run_stages(
                        binary,
                        student,
                        clean,
                        dest,
                        home,
                        keys,
                        leaks,
                        sources=brief_facts.get("mcp_sources"),
                    )
                else:
                    gate = gate_refusal(prepared)
                    stopped, failed = (gate, None) if gate else (None, prepared)
            finally:
                unread = _copy_tree(student, dest, env, leaks)
                for folder in (home / "sessions", home / "logs"):
                    found, warn = _scan_dir(folder)
                    void = void or found
                    warning = warning or warn
                for folder in (home / "sessions", home / "logs", dest):
                    for name in _leak_dir(folder, keys):
                        if name not in leaks:
                            leaks.append(name)
    except Exception as exc:
        stopped, failed = None, f"{exc}\n"
    finally:
        relay.close()
    if leaks:
        failed = "".join(rotation_line(name) + "\n" for name in leaks)
        stopped = None
        brief_facts["rotate"] = leaks
    elif void:
        failed = f"The session called {void}.\n"
        stopped = None
    elif failed is None and unread:
        failed = unread
    if warning:
        brief_facts["warning"] = warning
    if failed:
        save_error(dest, failed, env, student)
    elif stopped:
        save_refusal(dest, stopped, env, student=student)
    write_log(dest, brief_facts, env)
    if failed:
        return 1
    return 0 if stopped is None or gate_refusal(stopped) else 1


def _model_accepted(
    binary: Path, env: Mapping[str, str], home: Path, model: str, effort: str | None
) -> bool:
    command = [
        str(binary),
        "--model",
        model,
        *session_rules(home),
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
    return [name for name in _LOG_KEYS if env.get(name, "").strip()]


def _sign_in(env: Mapping[str, str], accepted: bool) -> str:
    if not accepted:
        return "none"
    if env.get("XAI_API_KEY", "").strip():
        return "api key"
    return "saved sign-in"


def _isolated_home(source: Path, target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    for name in _AUTH_FILES:
        item = source / name
        if item.is_file():
            shutil.copy2(item, target / name)
    (target / "config.toml").write_text(_ISOLATION, encoding="utf-8")
    return target


def _record_briefs(
    binary: Path,
    home: Path,
    briefs: tuple[Path, ...] | list[Path],
    output: Path,
    env: dict[str, str],
    facts: dict[str, object],
) -> int:
    def _one(brief: Path) -> int:
        with tempfile.TemporaryDirectory(prefix=f"record-home-{brief.stem}-") as temporary:
            brief_home = _isolated_home(home, Path(temporary) / "home")
            return _record_brief(binary, brief_home, brief, output / brief.stem, env, facts)

    if not briefs:
        return 0
    status = 0
    with ThreadPoolExecutor(max_workers=len(briefs)) as pool:
        for code in pool.map(_one, briefs):
            status |= code
    return status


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
    parent = dict(os.environ)
    remembered = memory_enabled(parent, home)
    binary = find_grok(home)
    env = child_env(parent, home)
    os.environ["GROK_HOME"] = str(home)
    os.environ.pop("ESSAY_WRITER_RESOLVERS", None)
    (home / "config.toml").write_text(_ISOLATION, encoding="utf-8")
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
    effort_ok = _model_accepted(binary, env, home, "grok-4.7", "high")
    high_ok = _model_accepted(binary, env, home, "grok-4.7-high", None)
    facts: dict[str, object] = {
        "version": version_line,
        "mcp_sources": mcp_sources(inspect_text),
        "effort_accepted": effort_ok,
        "high_accepted": high_ok,
        "sign_in": _sign_in(parent, effort_ok or high_ok),
        "key_variables": _key_variables(parent),
        "memory": remembered,
    }
    return _record_briefs(binary, home, BRIEFS, output, parent, facts)


if __name__ == "__main__":
    raise SystemExit(main())
