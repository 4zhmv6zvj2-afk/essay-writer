"""Release acceptance for a published essay-writer tag.

Dev-only. The outer path uses the standard library only: it downloads the
release assets, checks them against SHA256SUMS, installs the wheel into one
clean venv and the sdist into another, then runs ``essay-writer --health``
and a probe in each. The ``--probe`` path imports the installed package (and
its python-docx dependency) and is not part of the product runtime.

From the repository root. Pass a tag, or omit ``--tag`` to use the version in
``pyproject.toml``:

    python tools/release_acceptance.py --tag v1.2.3

Exit 0 when every check passes. Exit 1 when a check fails. Exit 2 when the
environment cannot run the harness.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import venv
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_REPO = "4zhmv6zvj2-afk/essay-writer"
ESSAY_SENTINEL = "The fisheries opening stayed on the page."
PATH_SENTINEL = "/Users/student/essay.txt"
OLD_STATE = b'{"kept": 1}\n'
NEW_STATE = b'{"kept": 2}\n'
STDIO_SESSION_TIMEOUT = 60.0
STDIO_EOF_TIMEOUT = 15.0
CI_CREDENTIAL_ENV_VARS = frozenset(
    {
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_URL",
        "ACTIONS_RUNTIME_TOKEN",
        "ACTIONS_RUNTIME_URL",
    }
)
REQUIRED_WRITER_CORE_TOOLS = (
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_compile",
    "essay_system",
    "camp_cite",
)
EXPECTED_WHEEL_WRITER_TOOLS = [
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_compile",
    "essay_system",
    "camp_cite",
    "essay_ui_sources_state",
    "essay_ui_source_set_title_casing",
    "essay_ui_source_set_manual_citation",
    "essay_ui_writing_sheet",
    "essay_ui_draft_state",
    "essay_ui_draft_edit_sentence",
    "essay_ui_draft_save_section",
    "essay_ui_delete_archived",
]


def sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() not in CI_CREDENTIAL_ENV_VARS}
    if extra:
        env.update(extra)
    return env


def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _is_sha256_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdef" for ch in value)
    )


def fail(message: str, code: int = 1) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(code)


def ok(message: str) -> None:
    print(f"PASS: {message}")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def version_of(tag: str) -> str:
    return tag[1:] if tag.startswith("v") else tag


def asset_names(version: str) -> tuple[str, str, str]:
    return (
        f"essay_writer-{version}-py3-none-any.whl",
        f"essay_writer-{version}.tar.gz",
        "SHA256SUMS",
    )


def project_version(root: Path | None = None) -> str:
    base = repo_root() if root is None else root
    text = (base / "pyproject.toml").read_text(encoding="utf-8")
    return str(tomllib.loads(text)["project"]["version"])


def project_tag(root: Path | None = None) -> str:
    return f"v{project_version(root)}"


@dataclass(frozen=True)
class ReleasePin:
    tag: str
    version: str
    wheel_name: str

    def __init__(self, tag: str) -> None:
        version = version_of(tag)
        object.__setattr__(self, "tag", tag)
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "wheel_name", asset_names(version)[0])


def _download_one(url: str, target: Path) -> None:
    """Fetch one release asset. Prefer curl, then urllib."""
    curl = shutil.which("curl")
    if curl is not None:
        subprocess.run(
            [curl, "-fsSL", "-o", str(target), url],
            check=True,
        )
        return
    try:
        with urllib.request.urlopen(url) as response:  # noqa: S310 — fixed GitHub release URL
            target.write_bytes(response.read())
    except urllib.error.URLError as exc:
        fail(f"could not download {target.name}: {exc}", code=2)


def download_assets(tag: str, repo: str, folder: Path) -> tuple[Path, Path, Path]:
    version = version_of(tag)
    wheel_name, sdist_name, sums_name = asset_names(version)
    folder.mkdir(parents=True, exist_ok=True)
    names = (wheel_name, sdist_name, sums_name)
    # gh is the usual maintainer path; curl/urllib cover a machine without it.
    gh = shutil.which("gh")
    if gh is not None:
        print(f"gh release download {tag} --repo {repo}")
        subprocess.run(
            [
                gh,
                "release",
                "download",
                tag,
                "--repo",
                repo,
                "--dir",
                str(folder),
                "--clobber",
                *[item for name in names for item in ("--pattern", name)],
            ],
            check=True,
        )
    else:
        base = f"https://github.com/{repo}/releases/download/{tag}"
        for name in names:
            url = f"{base}/{name}"
            print(f"download {url}")
            _download_one(url, folder / name)
    paths: dict[str, Path] = {}
    for name in names:
        target = folder / name
        if not target.is_file():
            fail(f"download left {name} missing", code=2)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        print(f"  got {name} sha256={digest}")
        paths[name] = target
    compat_name = "desktop-compat.json"
    sums_entries = parse_sha256sums(paths[sums_name])
    if compat_name in sums_entries:
        if gh is not None:
            subprocess.run(
                [
                    gh,
                    "release",
                    "download",
                    tag,
                    "--repo",
                    repo,
                    "--dir",
                    str(folder),
                    "--clobber",
                    "--pattern",
                    compat_name,
                ],
                check=True,
            )
        else:
            url = f"https://github.com/{repo}/releases/download/{tag}/{compat_name}"
            print(f"download {url}")
            _download_one(url, folder / compat_name)
        compat_target = folder / compat_name
        if _is_link(compat_target) or not compat_target.is_file():
            fail(f"download left {compat_name} missing or unsafe", code=2)
        compat_digest = hashlib.sha256(compat_target.read_bytes()).hexdigest()
        print(f"  got {compat_name} sha256={compat_digest}")
    return paths[wheel_name], paths[sdist_name], paths[sums_name]


def parse_sha256sums(sums_path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw in sums_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            fail(f"bad SHA256SUMS line: {raw!r}")
        expected = parts[0].casefold()
        name = parts[1].strip().lstrip("*")
        if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
            fail(f"bad SHA256SUMS digest: {raw!r}")
        if (
            not name
            or "\x00" in name
            or "/" in name
            or "\\" in name
            or name in {".", ".."}
            or ".." in Path(name).parts
            or Path(name).name != name
        ):
            fail(f"unsafe SHA256SUMS entry name: {name!r}")
        if name in entries:
            fail(f"SHA256SUMS has duplicate entry for {name}")
        entries[name] = expected
    if not entries:
        fail("SHA256SUMS listed no files")
    return entries


def verify_sha256sums(
    folder: Path,
    sums_path: Path,
    *,
    expected_names: tuple[str, ...] | list[str] | set[str] | frozenset[str] = (),
) -> dict[str, str]:
    checked: dict[str, str] = {}
    folder_resolved = folder.resolve()
    for name, expected in parse_sha256sums(sums_path).items():
        path = folder / name
        if _is_link(path) or path.resolve().parent != folder_resolved:
            fail(f"unsafe SHA256SUMS path for {name}")
        if not path.is_file():
            fail(f"SHA256SUMS names {name}, but that file is missing")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            fail(f"{name}: expected {expected}, got {actual}")
        checked[name] = actual
        ok(f"hash {name} = {actual}")
    for required in expected_names:
        if required not in checked:
            fail(f"SHA256SUMS did not verify expected asset {required}")
    return checked


def verify_desktop_compat(
    assets_dir: Path,
    wheel_path: Path,
    expected_version: str,
    hashes: dict[str, str],
) -> dict[str, Any] | None:
    compat_name = "desktop-compat.json"
    if compat_name not in hashes:
        return None
    if _is_link(assets_dir):
        fail(f"unsafe assets directory symlink for {compat_name}: {assets_dir}")
    compat_path = assets_dir / compat_name
    if (
        _is_link(compat_path)
        or compat_path.resolve().parent != assets_dir.resolve()
        or not compat_path.is_file()
    ):
        fail(f"unsafe or missing {compat_name} at {compat_path}")
    raw_bytes = compat_path.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if actual_sha != hashes[compat_name]:
        fail(f"{compat_name} digest mismatch: expected {hashes[compat_name]}, got {actual_sha}")
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        fail(f"{compat_name} is not valid UTF-8 JSON: {exc}")
    if not isinstance(data, dict):
        fail(f"{compat_name} top-level JSON must be an object")
    schema_version = data.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        fail(f"{compat_name} schema_version {schema_version!r} != 1")
    if data.get("core_version") != expected_version:
        fail(f"{compat_name} core_version {data.get('core_version')!r} != {expected_version!r}")
    if data.get("wheel_filename") != wheel_path.name:
        fail(f"{compat_name} wheel_filename {data.get('wheel_filename')!r} != {wheel_path.name!r}")
    expected_wheel_sha = hashes.get(wheel_path.name)
    if expected_wheel_sha is None:
        fail(f"SHA256SUMS missing wheel hash for {wheel_path.name}")
    if data.get("wheel_sha256") != expected_wheel_sha:
        fail(f"{compat_name} wheel_sha256 {data.get('wheel_sha256')!r} != {expected_wheel_sha!r}")
    inputs = data.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        fail(f"{compat_name} inputs must be a non-empty object")
    for key, digest in inputs.items():
        if not isinstance(key, str) or not key or not _is_sha256_hex(digest):
            fail(f"{compat_name} inputs[{key!r}] is not a valid SHA-256 hex digest")
    ok(f"desktop-compat.json verified for {expected_version} ({wheel_path.name})")
    return data


def stripped_stdio_env(home: Path, workspace: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if os.name == "nt":
        system_root = (
            os.environ.get("SystemRoot")
            or os.environ.get("SYSTEMROOT")
            or os.environ.get("WINDIR")
            or r"C:\Windows"
        )
        env["PATH"] = f"{system_root}\\System32;{system_root}"
        env["SYSTEMROOT"] = system_root
        env["WINDIR"] = system_root
        for key in ("COMSPEC", "PATHEXT", "TEMP", "TMP"):
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
        env["USERPROFILE"] = str(home)
        env["APPDATA"] = str(home / "AppData" / "Roaming")
        env["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    else:
        env["PATH"] = "/usr/bin:/bin"
        for key in ("LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP"):
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
    env["HOME"] = str(home)
    env["ESSAY_WRITER_ROOT"] = str(workspace)
    env["ESSAY_WRITER_RESOLVERS"] = "off"
    env["PYTHONUTF8"] = "1"
    for key in ("CAMP_CITE_CLI_PATH", "CAMP_CITE_CACHE_DIR"):
        val = os.environ.get(key, "").strip()
        if val:
            env[key] = val
    return env


def resolve_console_command(*, reviewer: bool = False) -> tuple[str, list[str]]:
    scripts_dir = Path(sys.executable).parent
    candidates = (
        (scripts_dir / "essay-writer.exe", scripts_dir / "essay-writer")
        if os.name == "nt"
        else (scripts_dir / "essay-writer",)
    )
    extra = ["--reviewer"] if reviewer else []
    for candidate in candidates:
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return str(candidate), extra
    expected = "essay-writer.exe" if os.name == "nt" else "essay-writer"
    fail(f"installed console script {expected!r} missing beside {sys.executable}")
    raise AssertionError("unreachable")


def check_stdio_eof_exit(env: dict[str, str], *, timeout: float = STDIO_EOF_TIMEOUT) -> None:
    for label, reviewer in (("writer", False), ("reviewer", True)):
        command, args = resolve_console_command(reviewer=reviewer)
        proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        try:
            if proc.stdin is not None:
                proc.stdin.close()
            rc = proc.wait(timeout=timeout)
            stderr_text = (
                proc.stderr.read().decode("utf-8", errors="replace").strip()
                if proc.stderr is not None
                else ""
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            fail(f"{label} stdio process did not exit within {timeout}s after stdin EOF")
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        if rc != 0:
            fail(f"{label} stdio process exited {rc} on stdin EOF: {stderr_text}")
        if proc.poll() != 0:
            fail(f"{label} stdio process poll() returned {proc.poll()} after wait()")
        if os.name != "nt":
            if Path(f"/proc/{proc.pid}").exists():
                fail(f"{label} stdio process {proc.pid} still present in /proc after exit")
            try:
                os.kill(proc.pid, 0)
            except ProcessLookupError:
                pass
            except PermissionError:
                fail(f"{label} stdio process {proc.pid} still alive after exit")
            else:
                fail(f"{label} stdio process {proc.pid} still alive after exit")
    ok("writer and --reviewer exited 0 on stdin EOF with zero orphan processes")


def make_venv(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path)
    builder = venv.EnvBuilder(with_pip=True, clear=True)
    builder.create(path)
    python = path / ("Scripts" if os.name == "nt" else "bin") / "python"
    if not python.is_file():
        fail(f"venv python missing at {python}", code=2)
    return python


def pip_install(python: Path, artifact: Path, *, root: Path | None = None) -> None:
    base = repo_root() if root is None else root
    req_build = base / "requirements-build.txt"
    req_runtime = base / "requirements-runtime.txt"
    for req_file in (req_build, req_runtime):
        if _is_link(req_file) or not req_file.is_file():
            fail(f"required hashed lockfile missing or unsafe: {req_file}")
    env = sanitized_subprocess_env()
    print(f"pip install hashed dependencies + {artifact.name}")
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--require-hashes",
            "-r",
            str(req_build),
            "-r",
            str(req_runtime),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-build-isolation",
            str(artifact),
        ],
        check=True,
        env=env,
    )


def health_version(python: Path, expected: str) -> str:
    env = sanitized_subprocess_env({"ESSAY_WRITER_RESOLVERS": "off"})
    completed = subprocess.run(
        [str(python), "-m", "essay_writer", "--health"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        fail(f"--health was not JSON: {exc}\n{completed.stdout}")
    version = payload.get("version")
    if version != expected:
        fail(f"--health version {version!r} != {expected!r}")
    ok(f"--health version {version}")
    return str(version)


def run_probe(python: Path, *, version: str, fixtures: Path, work: Path) -> None:
    script = Path(__file__).resolve()
    cmd = [
        str(python),
        str(script),
        "--probe",
        "--version",
        version,
        "--fixtures",
        str(fixtures),
        "--workspace",
        str(work),
    ]
    print(f"probe {' '.join(cmd)}")
    completed = subprocess.run(cmd, check=False, env=sanitized_subprocess_env())
    if completed.returncode != 0:
        fail(f"probe failed with exit {completed.returncode}")


def plant_fixture(seq: str, fixtures: Path) -> None:
    from essay_writer.workspace.paths import work_dir

    dest = work_dir(seq)
    dest.mkdir(parents=True, exist_ok=True)
    state = json.loads((fixtures / "state.json").read_text(encoding="utf-8"))
    state["essay_id"] = seq
    pack = state.get("saved_pack")
    if isinstance(pack, dict):
        pack["essay_id"] = seq
    (dest / "state.json").write_text(
        json.dumps(state, indent=2) + "\n",
        encoding="utf-8",
    )
    tracking = dest / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    journal = tracking / ".stage.commit"
    if journal.is_file():
        journal.unlink()
    for path in (fixtures / "tracking").iterdir():
        if path.is_file():
            shutil.copyfile(path, tracking / path.name)


def _assert_no_sequence_db_sidecars(seq_dir: Path, stage: str) -> None:
    db_file = seq_dir / "sequence.db"
    if not db_file.is_file():
        fail(f"sequence.db missing at {db_file} after {stage}")
    sidecars = sorted(p.name for p in seq_dir.glob("sequence.db-*"))
    if sidecars:
        fail(f"lingering SQLite sidecars after {stage}: {sidecars}")


async def _call_stdio_ok(session: Any, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = await session.call_tool(tool, args)
    if res.is_error or not res.structured_content or res.structured_content.get("ok") is not True:
        fail(f"{tool}({args.get('action')}) failed: {res}")
    return dict(res.structured_content)


def _check_vnext_compile_roundtrip(
    expected_paragraph: str,
    env: dict[str, str],
) -> tuple[str, Path]:
    import anyio
    from docx import Document
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    w_cmd, w_args = resolve_console_command(reviewer=False)
    r_cmd, r_args = resolve_console_command(reviewer=True)
    writer_params = StdioServerParameters(command=w_cmd, args=w_args, env=env)
    reviewer_params = StdioServerParameters(command=r_cmd, args=r_args, env=env)

    async def _run() -> tuple[str, Path, Path]:
        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(writer_params) as (w_read, w_write):
                async with ClientSession(w_read, w_write) as writer:
                    w_init = await writer.initialize()
                    if not w_init.instructions or len(w_init.instructions.encode("utf-8")) >= 6144:
                        fail("writer initialize instructions missing or oversized")
                    w_tools = [t.name for t in (await writer.list_tools()).tools]
                    for required_tool in REQUIRED_WRITER_CORE_TOOLS:
                        if required_tool not in w_tools:
                            fail(f"writer missing core tool {required_tool}: {w_tools}")
                    if "essay_review" in w_tools:
                        fail(f"writer exposed reviewer tool: {w_tools}")
                    created = await _call_stdio_ok(
                        writer,
                        "essay_project",
                        {"action": "create", "module": "MOD1004AA"},
                    )
                    seq = str(created["essay_id"])
                    seq_dir = Path(created["data"]["folder"])
                    sources_dir = seq_dir / "sources"
                    sources_dir.mkdir(parents=True, exist_ok=True)
                    (sources_dir / "smith-2024.txt").write_text(
                        "Smith, J. (2024) Maritime Corridors.\n"
                        f"{expected_paragraph}\n"
                        "Narrow straits concentrate shipping risk and insurance costs.\n",
                        encoding="utf-8",
                    )
                    await _call_stdio_ok(
                        writer,
                        "essay_intake",
                        {
                            "action": "save_contract",
                            "essay_id": seq,
                            "question": "How do maritime corridors shape trade resilience?",
                            "genre": "essay",
                            "min_words": 15,
                            "max_words": 400,
                            "target_words": 80,
                            "gather_floor": 1,
                            "required_headings": ["Introduction"],
                            "rubric_criteria": [
                                {
                                    "criterion": "Analysis",
                                    "weight_percent": 100.0,
                                    "top_band_description": "Clear, evidence-backed analysis.",
                                }
                            ],
                        },
                    )
                    await _call_stdio_ok(
                        writer,
                        "essay_research",
                        {
                            "action": "save_evidence",
                            "essay_id": seq,
                            "records": [
                                {
                                    "source_id": "S1",
                                    "title": "Maritime Corridors",
                                    "authors": ["Smith, J."],
                                    "year": "2024",
                                    "locator": "sources/smith-2024.txt",
                                    "quotes": [expected_paragraph],
                                }
                            ],
                        },
                    )
                    await _call_stdio_ok(
                        writer,
                        "essay_research",
                        {
                            "action": "save_claim_graph",
                            "essay_id": seq,
                            "thesis_or_purpose": "Maritime corridors concentrate trade resilience risk.",
                            "nodes": [
                                {
                                    "claim_id": "c1",
                                    "section_id": "sec-1",
                                    "claim_text": "Narrow straits shape coastal trade routes.",
                                    "rhetorical_move": "argument",
                                    "evidence_refs": [{"source_id": "S1"}],
                                }
                            ],
                        },
                    )
                    await _call_stdio_ok(
                        writer, "essay_research", {"action": "approve_plan", "essay_id": seq}
                    )
                    await _call_stdio_ok(
                        writer, "essay_draft", {"action": "writing_sheet_skip", "essay_id": seq}
                    )
                    await _call_stdio_ok(
                        writer,
                        "essay_draft",
                        {
                            "action": "commit_section",
                            "essay_id": seq,
                            "section_id": "sec-1",
                            "heading": "Introduction",
                            "title": "Maritime Corridors and Trade Resilience",
                            "body_markdown": (
                                f'As Smith observes, "{expected_paragraph}" [@S1]. '
                                "Narrow shipping chokepoints elevate insurance costs and delay regional port traffic [@S1]."
                            ),
                        },
                    )
        _assert_no_sequence_db_sidecars(seq_dir, "writer session 1")

        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(reviewer_params) as (r_read, r_write):
                async with ClientSession(r_read, r_write) as reviewer:
                    await reviewer.initialize()
                    r_tools = [t.name for t in (await reviewer.list_tools()).tools]
                    if r_tools != ["essay_review"]:
                        fail(f"reviewer tool list mismatch: {r_tools}")
                    inspected = await _call_stdio_ok(
                        reviewer, "essay_review", {"action": "inspect", "essay_id": seq}
                    )
                    rubric_rows = [
                        {
                            "criterion": str(item["criterion"]),
                            "feedback": "Addressed against the verified source.",
                        }
                        for item in inspected["data"]["review_context"]["rubric_audit_checklist"]
                        if isinstance(item, dict) and item.get("criterion")
                    ]
                    claim_notes = [
                        {
                            "section_id": str(target["section_id"]),
                            "sentence_id": str(target["sentence_id"]),
                            "source_id": str(target["source_id"]),
                            "essay_claim": "Cited claim reviewed against the opened source.",
                            "source_says": "Checked against the opened source excerpt.",
                            "severity": "supported",
                        }
                        for target in inspected["data"].get("required_disposition_targets", ())
                        if isinstance(target, dict)
                    ]
                    verdict = await _call_stdio_ok(
                        reviewer,
                        "essay_review",
                        {
                            "action": "record_verdict",
                            "essay_id": seq,
                            "ir_sha256": inspected["data"]["ir_sha256"],
                            "passed": True,
                            "examiner_summary": (
                                "The draft grounds its maritime corridor claims in the verified "
                                "source and satisfies the saved analysis criterion."
                            ),
                            "rubric_rows": rubric_rows,
                            "claim_support_notes": claim_notes,
                        },
                    )
                    if verdict["data"]["verdict"]["passed"] is not True:
                        fail(f"reviewer verdict did not pass: {verdict}")
        _assert_no_sequence_db_sidecars(seq_dir, "reviewer session")

        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(writer_params) as (w2_read, w2_write):
                async with ClientSession(w2_read, w2_write) as writer2:
                    await writer2.initialize()
                    resumed = await _call_stdio_ok(
                        writer2, "essay_project", {"action": "resume", "essay_id": seq}
                    )
                    if resumed.get("essay_id") != seq:
                        fail(f"writer session 2 resume returned wrong essay_id: {resumed}")
                    if resumed.get("review_passed_for_current_ir") is not True:
                        fail(f"writer session 2 did not observe reviewer verdict: {resumed}")
                    await _call_stdio_ok(
                        writer2, "essay_compile", {"action": "approve_draft", "essay_id": seq}
                    )
                    compiled = await _call_stdio_ok(
                        writer2, "essay_compile", {"action": "compile", "essay_id": seq}
                    )
                    docx_path = Path(compiled["data"]["deliverables"]["docx_path"])
        _assert_no_sequence_db_sidecars(seq_dir, "writer session 2")
        return seq, seq_dir, docx_path

    seq, _seq_dir, path = anyio.run(_run)
    if not path.is_file():
        fail(f"Word file missing at {path}")
    document = Document(str(path))
    full_text = "\n".join(p.text.strip() for p in document.paragraphs if p.text.strip())
    if expected_paragraph not in full_text:
        fail(f"Word document missing {expected_paragraph!r}")
    ok(f"vNext live-stdio compiled Word file {path.name} with restart resume and zero DB sidecars")
    return seq, path


def check_crash(workspace: Path) -> None:
    from essay_writer.workspace.durable import replace_bytes

    path = workspace / "crash-state.json"
    path.write_bytes(OLD_STATE)
    ready = workspace / "crash-ready"
    if ready.exists():
        ready.unlink()
    script = (
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "path = Path(sys.argv[1])\n"
        "ready = Path(sys.argv[2])\n"
        "real = os.replace\n"
        "def pause(src, dst):\n"
        "    ready.write_text('ready', encoding='utf-8')\n"
        "    time.sleep(30)\n"
        "    real(src, dst)\n"
        "os.replace = pause\n"
        "from essay_writer.workspace.durable import replace_bytes\n"
        "replace_bytes(path, b'{\\\"kept\\\": 2}\\n')\n"
    )
    env = sanitized_subprocess_env()
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(path), str(ready)],
        env=env,
    )
    deadline = time.monotonic() + 10
    while not ready.exists():
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            fail(f"crash writer exited {proc.returncode} before replace")
        time.sleep(0.05)
    proc.kill()
    proc.wait(timeout=5)
    if path.read_bytes() != OLD_STATE:
        fail("crash mid-save did not leave the previous state")
    # A normal save after the kill must still load and publish.
    replace_bytes(path, NEW_STATE)
    if path.read_bytes() != NEW_STATE:
        fail("post-crash save did not publish")
    ok("crash mid-save left previous state; next save published")


def check_bundle_and_wipe(workspace: Path) -> None:
    from essay_writer.diagnostics.debug_log import essay_debug_wipe, support_bundle
    from essay_writer.diagnostics.incident import (
        FILENAME,
        ROTATED_NAME,
        incident_path,
        note,
        rotated_path,
    )

    note(
        "read-bad-json",
        severity="warn",
        disposition="fallback",
        tool="read",
        step="json",
    )
    # Force a rotated file the way the product does after a line cap.
    from essay_writer.diagnostics import incident as incident_mod

    previous_max_lines = incident_mod.MAX_LINES
    incident_mod.MAX_LINES = 1
    try:
        note(
            "page-cursor-repeat",
            severity="warn",
            disposition="fallback",
            tool="read",
            step="page",
        )
    finally:
        incident_mod.MAX_LINES = previous_max_lines
    if not incident_path().is_file() or not rotated_path().is_file():
        fail("incident.jsonl and incident.jsonl.1 were not both present before wipe")

    (workspace / "debug.log").write_text(f"debug {ESSAY_SENTINEL}\n", encoding="utf-8")
    (workspace / "ml-events.jsonl").write_text(
        f'{{"look":"{ESSAY_SENTINEL}","path":"{PATH_SENTINEL}"}}\n',
        encoding="utf-8",
    )
    state = workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "state.json"
    if state.is_file():
        # Already planted by the Word path; keep it for files.json.
        pass

    exported = support_bundle()
    if exported.get("ok") is not True:
        fail(f"support bundle failed: {exported}")
    archive = workspace / "support.zip"
    if not archive.is_file():
        fail("support.zip was not written")
    with zipfile.ZipFile(archive) as zip_file:
        names = set(zip_file.namelist())
        blob = b"\n".join(zip_file.read(name) for name in zip_file.namelist())
        text = blob.decode("utf-8", errors="replace")
        manifest = json.loads(zip_file.read("manifest.json"))
        health = json.loads(zip_file.read("health.json"))
    required = {"incident.jsonl", "health.json", "files.json", "manifest.json"}
    if not required <= names:
        fail(f"support.zip missing {required - names}")
    if "debug.log" in names or "ml-events.jsonl" in names:
        fail("support.zip must not include debug logs")
    if ESSAY_SENTINEL in text:
        fail("support.zip leaked essay text")
    if PATH_SENTINEL in text or "/Users/" in text or str(workspace) in text:
        fail("support.zip leaked a path")
    if "soft" not in manifest and "error" not in manifest:
        fail(f"manifest.json missing counts: {manifest}")
    if "version" not in health:
        fail(f"health.json missing version: {health}")
    ok("support bundle has manifest/incident; no debug logs, essay text, or paths")

    wiped = essay_debug_wipe("delete the logs")
    if wiped.get("ok") is not True or wiped.get("cleared_incident") is not True:
        fail(f"wipe failed: {wiped}")
    if incident_path().is_file() or rotated_path().is_file():
        fail(f"{FILENAME} or {ROTATED_NAME} still present after wipe")
    ok("wipe removed incident.jsonl and incident.jsonl.1")


def check_upgrade(fixtures: Path, env: dict[str, str], expected_seq: str) -> None:
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    from essay_writer.workspace.paths import work_dir

    legacy_seq = "MOD1004AA-99"
    plant_fixture(legacy_seq, fixtures)
    before_state = (work_dir(legacy_seq) / "state.json").read_bytes()

    w_cmd, w_args = resolve_console_command(reviewer=False)
    writer_params = StdioServerParameters(command=w_cmd, args=w_args, env=env)

    async def _list_projects() -> list[dict[str, Any]]:
        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(writer_params) as (w_read, w_write):
                async with ClientSession(w_read, w_write) as writer:
                    await writer.initialize()
                    listed = await _call_stdio_ok(writer, "essay_project", {"action": "list"})
                    return list(listed.get("projects") or [])

    projects = anyio.run(_list_projects)
    legacy_row = next((p for p in projects if p.get("essay_id") == legacy_seq), None)
    if legacy_row is not None:
        fail(f"non-DB folder should be ignored by essay_project list: {projects}")
    if not any(p.get("essay_id") == expected_seq for p in projects):
        fail(f"compiled project {expected_seq} missing from live-stdio list: {projects}")
    if (work_dir(legacy_seq) / "state.json").read_bytes() != before_state:
        fail("non-DB folder state.json was mutated!")
    ok("non-DB folder ignored by live-stdio essay_project list and left untouched on disk")


def probe_main(version: str, fixtures: Path, workspace: Path) -> int:
    from essay_writer.workspace.paths import workspace_root_lock

    if not fixtures.is_dir():
        fail(f"fixtures missing: {fixtures}", code=2)
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    (workspace / "uploads").mkdir()
    (workspace / "Essay-writer").mkdir()

    with workspace_root_lock():
        os.environ["ESSAY_WRITER_ROOT"] = str(workspace)
        os.environ["ESSAY_WRITER_RESOLVERS"] = "off"

    print(f"probe workspace={workspace}")
    print(f"probe fixtures={fixtures}")
    print(f"probe expected version={version}")

    probe_home = Path(tempfile.mkdtemp(prefix="ew-probe-home-"))
    try:
        env = stripped_stdio_env(probe_home, workspace)
        check_stdio_eof_exit(env)
        seq, _ = _check_vnext_compile_roundtrip("The corridor depends on a narrow strait.", env)
        check_crash(workspace)
        check_bundle_and_wipe(workspace)
        check_upgrade(fixtures, env, seq)
    finally:
        shutil.rmtree(probe_home, ignore_errors=True)
    ok(f"probe complete for {version}")
    return 0


def load_local_assets(folder: Path, version: str) -> tuple[Path, Path, Path]:
    wheel_name, sdist_name, sums_name = asset_names(version)
    wheel, sdist, sums = folder / wheel_name, folder / sdist_name, folder / sums_name
    for path in (wheel, sdist, sums):
        if not path.is_file():
            fail(f"local assets missing {path.name} under {folder}", code=2)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"  local {path.name} sha256={digest}")
    return wheel, sdist, sums


def accept_main(
    tag: str,
    repo: str,
    workdir: Path | None,
    keep: bool,
    assets_dir: Path | None = None,
) -> int:
    version = version_of(tag)
    fixtures = repo_root() / "tests" / "fixtures" / "state" / "0.9.19"
    if not fixtures.is_dir():
        fail(f"0.9.19 fixtures missing at {fixtures}", code=2)

    if workdir is None:
        root = Path(tempfile.mkdtemp(prefix=f"essay-writer-accept-{version}-"))
    else:
        root = workdir
        root.mkdir(parents=True, exist_ok=True)
    print(f"work dir {root}")

    try:
        if assets_dir is not None:
            print(f"local assets {assets_dir}")
            wheel, sdist, sums = load_local_assets(assets_dir, version)
            assets = assets_dir
        else:
            assets = root / "assets"
            wheel, sdist, sums = download_assets(tag, repo, assets)
        hashes = verify_sha256sums(assets, sums, expected_names=(wheel.name, sdist.name))
        verify_desktop_compat(assets, wheel, version, hashes)
        print("verified hashes:")
        for name, digest in sorted(hashes.items()):
            print(f"  {name}  {digest}")

        for label, artifact in (("wheel", wheel), ("sdist", sdist)):
            print(f"\n=== {label}: {artifact.name} ===")
            venv_path = root / f"venv-{label}"
            python = make_venv(venv_path)
            pip_install(python, artifact)
            health_version(python, version)
            probe_work = root / f"probe-{label}"
            run_probe(python, version=version, fixtures=fixtures, work=probe_work)
            ok(f"{label} install accepted")

        print("\nALL PASS")
        print(f"tag={tag} version={version} repo={repo}")
        print(f"work={root}")
        return 0
    finally:
        if not keep and workdir is None and root.exists():
            shutil.rmtree(root, ignore_errors=True)


def _check_installed_package_data(*, allow_editable_checkout: bool) -> tuple[Path, dict[str, Any]]:
    import camp_cite
    import decision_model
    import essay_ui
    import essay_writer
    from essay_writer.citations.referencing_guide import read_handbook
    from essay_writer.runtime_data import tip_sheet_text

    camp_pkg = Path(camp_cite.__file__).parent
    for name in (
        "py.typed",
        "styles/harvard_ctr/style.json",
        "styles/harvard_ctr/lean_manifest.json",
        "styles/apa7/style.json",
        "styles/harvard_au/style.json",
    ):
        if not (camp_pkg / name).is_file():
            fail(f"wheel is missing camp_cite/{name}")
    for style_key, expected_id in (
        ("harvard_ctr", "harvard_ctr"),
        ("apa7", "apa7"),
        ("harvard_au", "harvard_au"),
        ("unsw_harvard", "harvard_au"),
    ):
        if camp_cite.get_style(style_key).metadata.style_id != expected_id:
            fail(f"unexpected style resolution for {style_key}")

    dm_pkg = Path(decision_model.__file__).parent
    for name in ("py.typed", "README.md"):
        if not (dm_pkg / name).is_file():
            fail(f"wheel is missing decision_model/{name}")
    if decision_model.make_sentinel_question().question_id != decision_model.SENTINEL_QUESTION_ID:
        fail("decision_model sentinel question mismatch")
    if (
        decision_model.CheckSpec(
            spec_id="smoke_check",
            mode="binary",
            instructions="Smoke check?",
        )
        .to_question()
        .kind
        != "noul"
    ):
        fail("decision_model CheckSpec kind mismatch")

    ui_pkg = Path(essay_ui.__file__).parent
    for name in ("py.typed", "assets/sources.html"):
        if not (ui_pkg / name).is_file():
            fail(f"wheel is missing essay_ui/{name}")
    ui_html = essay_ui.load_sources_html(env={})
    if not (0 < len(ui_html.encode("utf-8")) <= essay_ui.MAX_UI_HTML_BYTES):
        fail("essay_ui sources.html size out of bounds")

    package = Path(essay_writer.__file__).parent
    for name in (
        "FIRST-RUN.txt",
        "_vendor/VENDOR.json",
        "install/dsh_plugin/assets/host.mjs",
        "install/dsh_plugin/assets/client.cjs",
        "install/dsh_plugin/assets/launcher.mjs",
        "install/dsh_plugin/assets/icon.svg",
        "prompts/vnext/instructions.md",
        "prompts/vnext/antigravity_skill.md",
        "runtime/mcp.config.json",
        "runtime/mid-status.md",
        "runtime/referencing-harvard.md",
    ):
        if not (package / name).is_file():
            fail(f"wheel is missing {name}")
    if (
        not allow_editable_checkout
        and (package.parents[1] / "docs" / "templates" / "mid-status.md").is_file()
    ):
        fail("wheel smoke unexpectedly imported checkout docs beside site-packages")

    if "start:" not in tip_sheet_text():
        fail("tip_sheet_text() missing expected content")
    checked = read_handbook()
    if checked.get("checked") is not True or checked.get("endnote") != "Harvard":
        fail(f"read_handbook() failed: {checked}")
    return package, dict(checked)


def _check_installed_camp_cite_lean_smoke() -> None:
    import camp_cite
    from camp_cite.model import Contributor, PartialDate, SourceCard, SourceType

    book = SourceCard(
        source_id="SMK_B1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Coastal Engineering",
        publisher="Northbridge Press",
    )
    journal = SourceCard(
        source_id="SMK_J1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2023),
        title="Tidal Barriers",
        container_title="Journal of Policy",
        volume="12",
        issue="3",
        pages="14-28",
        doi="10.1000/tidal",
    )
    plan = camp_cite.get_style("harvard_ctr").plan_document((book, journal))
    if plan.extra.get("lean_backend") != "lean":
        fail(
            f"harvard_ctr plan did not execute via Lean backend: {plan.extra.get('lean_backend')!r}"
        )
    generated = camp_cite.generate((book, journal), style_id="harvard_ctr")
    if (
        len(generated.entries) != 2
        or len(generated.citations) != 2
        or any(c.missing_fields for c in generated.citations)
    ):
        fail(
            f"camp_cite.generate(harvard_ctr) failed: entries={len(generated.entries)} "
            f"citations={len(generated.citations)} warnings={generated.warnings}"
        )
    by_id = {cit.source_id: cit for cit in generated.citations}
    if by_id["SMK_B1"].parenthetical != "(Patel, 2024)":
        fail(f"unexpected book in-text citation: {by_id['SMK_B1'].parenthetical!r}")
    if by_id["SMK_B1"].reference.text != "Patel, R. (2024) Coastal engineering. Northbridge Press.":
        fail(f"unexpected book reference: {by_id['SMK_B1'].reference.text!r}")
    if by_id["SMK_J1"].parenthetical != "(Smith, 2023)":
        fail(f"unexpected journal in-text citation: {by_id['SMK_J1'].parenthetical!r}")
    expected_journal_ref = (
        "Smith, A. (2023) 'Tidal barriers', Journal of Policy, 12(3), pp. 14\u201328. "
        "Available at: https://doi.org/10.1000/tidal"
    )
    if by_id["SMK_J1"].reference.text != expected_journal_ref:
        fail(f"unexpected journal reference: {by_id['SMK_J1'].reference.text!r}")
    checked = camp_cite.check(
        camp_cite.TextDraftInput(
            body="Coastlines need planning (Patel, 2024) and barriers (Smith, 2023).",
            references=f"{by_id['SMK_B1'].reference.text}\n{by_id['SMK_J1'].reference.text}",
        ),
        style_id="harvard_ctr",
    )
    if checked.verdict != "ready":
        fail(
            f"camp_cite.check(harvard_ctr) failed: verdict={checked.verdict!r} "
            f"issues={checked.issues}"
        )
    ok("camp_cite harvard_ctr Lean smoke (generate + check) ready")


def wheel_smoke_main(*, allow_editable_checkout: bool = False) -> int:
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    import essay_writer

    package, checked = _check_installed_package_data(
        allow_editable_checkout=allow_editable_checkout
    )
    _check_installed_camp_cite_lean_smoke()
    smoke_home = Path(tempfile.mkdtemp(prefix="ew-wheel-home-"))
    smoke_ws = Path(tempfile.mkdtemp(prefix="ew-wheel-ws-"))
    smoke_env = stripped_stdio_env(smoke_home, smoke_ws)

    async def _check_default_stdio() -> tuple[list[str], list[str]]:
        w_cmd, w_args = resolve_console_command(reviewer=False)
        r_cmd, r_args = resolve_console_command(reviewer=True)
        writer_params = StdioServerParameters(command=w_cmd, args=w_args, env=smoke_env)
        reviewer_params = StdioServerParameters(command=r_cmd, args=r_args, env=smoke_env)

        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(writer_params) as (w_read, w_write):
                async with ClientSession(w_read, w_write) as writer:
                    w_init = await writer.initialize()
                    if not w_init.instructions or len(w_init.instructions.encode("utf-8")) >= 6144:
                        fail("writer instructions missing or oversized")
                    w_tools = [t.name for t in (await writer.list_tools()).tools]
                    if w_tools != EXPECTED_WHEEL_WRITER_TOOLS:
                        fail(f"writer tools mismatch: {w_tools}")
                    w_resources = (await writer.list_resources()).resources
                    if [str(r.uri) for r in w_resources] != ["ui://essay-writer/sources.html"]:
                        fail(f"writer resources mismatch: {w_resources}")
                    ui_doc = await writer.read_resource("ui://essay-writer/sources.html")
                    if (
                        not ui_doc.contents
                        or ui_doc.contents[0].mime_type != "text/html;profile=mcp-app"
                    ):
                        fail(f"unexpected UI resource payload: {ui_doc}")
                    await _call_stdio_ok(writer, "essay_project", {"action": "list"})
                    created = await _call_stdio_ok(
                        writer,
                        "essay_project",
                        {"action": "create", "module": "SMK1001", "number": 1},
                    )
                    if created.get("essay_id") != "SMK1001-1":
                        fail(f"unexpected created essay_id: {created}")

        seq_dir = smoke_ws / "Essay-writer" / "SMK1001" / "versions" / "1"
        _assert_no_sequence_db_sidecars(seq_dir, "wheel smoke session 1")

        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(writer_params) as (w2_read, w2_write):
                async with ClientSession(w2_read, w2_write) as writer2:
                    await writer2.initialize()
                    listed2 = await _call_stdio_ok(writer2, "essay_project", {"action": "list"})
                    projects2 = listed2.get("projects") or []
                    if not any(p.get("essay_id") == "SMK1001-1" for p in projects2):
                        fail(f"SMK1001-1 missing after restart: {projects2}")
                    resumed = await _call_stdio_ok(
                        writer2, "essay_project", {"action": "resume", "essay_id": "SMK1001-1"}
                    )
                    if resumed.get("essay_id") != "SMK1001-1":
                        fail(f"unexpected resumed essay_id: {resumed}")

        _assert_no_sequence_db_sidecars(seq_dir, "wheel smoke session 2")

        with anyio.fail_after(STDIO_SESSION_TIMEOUT):
            async with stdio_client(reviewer_params) as (r_read, r_write):
                async with ClientSession(r_read, r_write) as reviewer:
                    await reviewer.initialize()
                    r_listed = (await reviewer.list_tools()).tools
                    r_tools = [t.name for t in r_listed]
                    if r_tools != ["essay_review"]:
                        fail(f"reviewer tools mismatch: {r_tools}")
                    r_schema = (
                        getattr(r_listed[0], "input_schema", None)
                        or getattr(r_listed[0], "inputSchema", None)
                        or {}
                    )
                    r_props = r_schema.get("properties", {}) if isinstance(r_schema, dict) else {}
                    if "ir_sha256" not in r_props or "ir_sha256" in r_schema.get("required", []):
                        fail(f"unexpected essay_review ir_sha256 schema: {r_schema}")
        return w_tools, r_tools

    try:
        check_stdio_eof_exit(smoke_env, timeout=20.0 if os.name == "nt" else STDIO_EOF_TIMEOUT)
        writer_tools, reviewer_tools = anyio.run(_check_default_stdio)
    finally:
        shutil.rmtree(smoke_home, ignore_errors=True)
        shutil.rmtree(smoke_ws, ignore_errors=True)

    print(
        "wheel smoke ok:",
        json.dumps(
            {
                "version": essay_writer.__version__,
                "package": str(package),
                "handbook": checked["endnote"],
                "writer_tools": writer_tools,
                "reviewer_tools": reviewer_tools,
            }
        ),
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--tag",
        default=None,
        help="published release tag; omit to use the v-prefixed version from pyproject.toml",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_REPO,
        help=f"GitHub owner/name (default {DEFAULT_REPO})",
    )
    parser.add_argument(
        "--workdir",
        type=Path,
        default=None,
        help="keep downloads and venvs here instead of a temp directory",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="keep the temp work directory after a pass",
    )
    parser.add_argument(
        "--assets-dir",
        type=Path,
        default=None,
        help="use a local folder of wheel+sdist+SHA256SUMS instead of downloading",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="run the in-venv probe (invoked by the outer harness)",
    )
    parser.add_argument(
        "--wheel-smoke",
        action="store_true",
        help="run the installed-wheel package and stripped-PATH live-stdio smoke suite",
    )
    parser.add_argument("--version", default=None, help="expected version for --probe")
    parser.add_argument("--fixtures", type=Path, default=None, help="0.9.19 fixture dir")
    parser.add_argument("--workspace", type=Path, default=None, help="probe workspace")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.wheel_smoke:
        return wheel_smoke_main()
    if args.probe:
        if args.version is None or args.fixtures is None or args.workspace is None:
            fail("--probe needs --version, --fixtures, and --workspace", code=2)
        return probe_main(args.version, args.fixtures, args.workspace)
    tag = args.tag if args.tag is not None else project_tag()
    return accept_main(tag, args.repo, args.workdir, args.keep, args.assets_dir)


if __name__ == "__main__":
    raise SystemExit(main())
