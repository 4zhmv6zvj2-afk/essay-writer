"""Contract tests for ``tools/generate_desktop_compat.py`` and workflow wiring."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]
TOOL_PATH = ROOT / "tools" / "generate_desktop_compat.py"
GOLDEN_PATH = ROOT / "tests" / "fixtures" / "desktop_compat_golden.json"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
REPRODUCE_WORKFLOW = ROOT / ".github" / "workflows" / "reproduce.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_INPUT_KEYS = (
    "mcp_schemas_sha256",
    "ui_tokens_sha256",
    "openrouter_policy_sha256",
    "i18n_shared_sha256",
    "security_vectors_sha256",
    "runtime_launcher_sha256",
    "runtime_requirements_sha256",
    "camp_cite_lean_manifest_sha256",
)


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_desktop_compat_mod", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_fake_repo(root: Path, *, version: str = "1.2.3") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "essay-writer"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    sheet = golden["stylesheet_extraction_golden"]
    files = {
        "tests/snapshots/mcp_schemas.json": '{"tools":[]}\n',
        "contracts/openrouter-policy.json": '{"schemaVersion":1}\n',
        "contracts/i18n-shared.json": '{"defaultLang":"en"}\n',
        "contracts/security-vectors.json": '{"urlGuardVectors":{}}\n',
        "src/essay_writer/install/dsh_plugin/assets/launcher.mjs": "export const ok = true;\n",
        "requirements-runtime.txt": "mcp==2.3.0\n",
        "src/camp_cite/styles/harvard_ctr/lean_manifest.json": '{"version":"0.4.0"}\n',
        "docs/ui-style.md": sheet["style_guide"],
        "ui/sources/src/styles.css": sheet["stylesheet"],
    }
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL_PATH), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _job(workflow: str, name: str) -> str:
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"missing job {name}"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    return workflow[match.start() : following.start() if following else len(workflow)]


def _step_index(job: str, name: str) -> int:
    names = [m.group(1).strip() for m in re.finditer(r"(?m)^      - name: (.+)$", job)]
    assert name in names, f"missing step {name!r} in {names}"
    return names.index(name)


def _step(job: str, name: str) -> str:
    starts = list(re.finditer(r"(?m)^      - name: (.+)$", job))
    for i, match in enumerate(starts):
        if match.group(1).strip() == name:
            end = starts[i + 1].start() if i + 1 < len(starts) else len(job)
            return job[match.start() : end]
    raise AssertionError(f"missing step {name!r}")


def test_golden_jcs_vectors_and_stylesheet_extraction() -> None:
    tool = _load_tool()
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert golden["schema_version"] == 1

    for vec in golden["jcs_edge_cases"]:
        canonical = tool.canonical_ui_tokens_json(vec["input"])
        assert canonical == vec["canonical_json"].encode("utf-8"), vec["name"]
        assert hashlib.sha256(canonical).hexdigest() == vec["sha256"], vec["name"]
        assert not canonical.endswith(b"\n")

    sheet = golden["stylesheet_extraction_golden"]
    extracted = tool.extract_ui_tokens(sheet["style_guide"], sheet["stylesheet"])
    assert extracted == sheet["expected_tokens"]
    canonical_sheet = tool.canonical_ui_tokens_json(extracted)
    assert canonical_sheet == sheet["canonical_json"].encode("utf-8")
    assert hashlib.sha256(canonical_sheet).hexdigest() == sheet["sha256"]
    assert (
        tool.compute_ui_tokens_sha256(sheet["style_guide"], sheet["stylesheet"]) == sheet["sha256"]
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_rfc8785_jcs_parity_on_golden_and_live_stylesheet() -> None:
    tool = _load_tool()
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    live_style_guide = (ROOT / "docs" / "ui-style.md").read_text(encoding="utf-8")
    live_stylesheet = (ROOT / "ui" / "sources" / "src" / "styles.css").read_text(encoding="utf-8")
    live_tokens = tool.extract_ui_tokens(live_style_guide, live_stylesheet)
    live_canonical = tool.canonical_ui_tokens_json(live_tokens).decode("utf-8")
    live_sha256 = hashlib.sha256(live_canonical.encode("utf-8")).hexdigest()

    node_script = (
        'const crypto = require("node:crypto");\n'
        'const fs = require("node:fs");\n'
        "function jcs(v) {\n"
        '  if (typeof v === "string") return JSON.stringify(v);\n'
        "  const keys = Object.keys(v).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));\n"
        '  return "{" + keys.map((k) => JSON.stringify(k) + ":" + jcs(v[k])).join(",") + "}";\n'
        "}\n"
        "const payload = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        "for (const vec of payload.cases) {\n"
        "  const c = jcs(vec.input);\n"
        '  const h = crypto.createHash("sha256").update(Buffer.from(c, "utf8")).digest("hex");\n'
        "  if (c !== vec.canonical || h !== vec.sha256) {\n"
        "    process.stderr.write(`mismatch ${vec.name}\\n`);\n"
        "    process.exit(1);\n"
        "  }\n"
        "}\n"
    )
    payload = {
        "cases": [
            {
                "name": vec["name"],
                "input": vec["input"],
                "canonical": vec["canonical_json"],
                "sha256": vec["sha256"],
            }
            for vec in golden["jcs_edge_cases"]
        ]
        + [
            {
                "name": "live_styles_css",
                "input": live_tokens,
                "canonical": live_canonical,
                "sha256": live_sha256,
            }
        ]
    }
    proc = subprocess.run(
        ["node", "-e", node_script],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_ui_tokens_sha256_is_version_free_and_ignores_non_token_css(tmp_path: Path) -> None:
    tool = _load_tool()
    repo_a = _make_fake_repo(tmp_path / "a", version="1.2.3")
    repo_b = _make_fake_repo(tmp_path / "b", version="1.2.4")
    wheel_a = tmp_path / "essay_writer-1.2.3-py3-none-any.whl"
    wheel_b = tmp_path / "essay_writer-1.2.4-py3-none-any.whl"
    wheel_a.write_bytes(b"wheel-bytes")
    wheel_b.write_bytes(b"wheel-bytes")

    css_path = repo_b / "ui" / "sources" / "src" / "styles.css"
    css_b = (
        "/* extra comment --ui-bg-primary: #123456; */\n"
        + css_path.read_text(encoding="utf-8").replace(
            "padding: 12px;", "padding: 99px;\n  margin: 4px;"
        )
        + "\n.unrelated { color: red; }\n"
    )
    css_path.write_text(css_b, encoding="utf-8")

    manifest_a = tool.build_manifest(root=repo_a, wheel_path=wheel_a, tag="v1.2.3")
    manifest_b = tool.build_manifest(root=repo_b, wheel_path=wheel_b, tag="v1.2.4")
    assert manifest_a["inputs"]["ui_tokens_sha256"] == manifest_b["inputs"]["ui_tokens_sha256"]

    css_changed = css_b.replace("#000000", "#010203", 1)
    assert css_changed != css_b
    css_path.write_text(css_changed, encoding="utf-8")
    manifest_changed = tool.build_manifest(root=repo_b, wheel_path=wheel_b, tag="v1.2.4")
    assert (
        manifest_changed["inputs"]["ui_tokens_sha256"] != manifest_a["inputs"]["ui_tokens_sha256"]
    )

    canonical_with_meta = tool.canonical_ui_tokens_json(
        {
            "coreVersion": "9.9.9",
            "coreSha": "deadbeef",
            "sourceStyleGuide": "docs/ui-style.md",
            "sourceStylesheet": "ui/sources/src/styles.css",
            "light": {"--ui-bg-primary": "#fff"},
            "dark": {"--ui-bg-primary": "#000"},
        }
    )
    assert (
        canonical_with_meta
        == b'{"dark":{"--ui-bg-primary":"#000"},"light":{"--ui-bg-primary":"#fff"}}'
    )


def test_extract_ui_tokens_fails_closed_on_missing_mentions_or_tokens() -> None:
    tool = _load_tool()
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    sheet = golden["stylesheet_extraction_golden"]

    with pytest.raises(ValueError, match="missing required reference"):
        tool.extract_ui_tokens("incomplete guide", sheet["stylesheet"])

    with pytest.raises(ValueError, match="Missing required light semantic token"):
        tool.extract_ui_tokens(
            sheet["style_guide"],
            ':root { --ui-bg-primary: #fff; } [data-theme="dark"] { --ui-bg-primary: #000; }',
        )

    no_dark = sheet["stylesheet"].split('[data-theme="dark"]', 1)[0]
    with pytest.raises(ValueError, match="Could not find CSS block"):
        tool.extract_ui_tokens(sheet["style_guide"], no_dark)


def test_css_parser_rejects_duplicates_outside_tokens_and_preserves_quoted_braces() -> None:
    tool = _load_tool()
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    sheet = golden["stylesheet_extraction_golden"]
    guide = sheet["style_guide"]
    base_css = sheet["stylesheet"]

    with pytest.raises(ValueError, match="Duplicate :root"):
        tool.extract_ui_tokens(guide, base_css + "\n:root { --ui-bg-primary: #123456; }\n")

    with pytest.raises(ValueError, match=r'Duplicate \[data-theme="dark"\]'):
        tool.extract_ui_tokens(
            guide, base_css + '\n[data-theme="dark"] { --ui-bg-primary: #123456; }\n'
        )

    with pytest.raises(ValueError, match="Unexpected --ui-\\* declaration"):
        tool.extract_ui_tokens(guide, base_css + "\nbody { --ui-bg-primary: #000; }\n")

    with pytest.raises(ValueError, match="Unexpected --ui-\\* declaration"):
        tool.extract_ui_tokens(
            guide, base_css + "\n@media (min-width: 1px) { :root { --ui-bg-primary: #000; } }\n"
        )

    with pytest.raises(ValueError, match="Unexpected --ui-\\* declaration"):
        tool.extract_ui_tokens(guide, base_css + "\n.x:root { --ui-bg-primary: #000; }\n")

    tricky_font = '"Font } /* not a comment */", sans-serif'
    tricky_css = base_css.replace(
        '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
        tricky_font,
    )
    assert tricky_css != base_css
    extracted = tool.extract_ui_tokens(guide, tricky_css)
    assert extracted["light"]["--ui-font-sans"] == tricky_font


def test_live_repo_manifest_shape_digests_and_determinism(tmp_path: Path) -> None:
    tool = _load_tool()
    from essay_writer import __version__

    wheel = tmp_path / f"essay_writer-{__version__}-py3-none-any.whl"
    wheel.write_bytes(b"deterministic-sample-wheel")
    out1 = tmp_path / "m1.json"
    out2 = tmp_path / "m2.json"

    r1 = _run_cli("--tag", f"v{__version__}", "--wheel", str(wheel), "--output", str(out1))
    r2 = _run_cli("--tag", f"v{__version__}", "--wheel", str(wheel), "--output", str(out2))
    assert r1.returncode == 0, r1.stderr
    assert r2.returncode == 0, r2.stderr
    bytes1 = out1.read_bytes()
    assert bytes1 == out2.read_bytes()

    manifest = json.loads(bytes1.decode("utf-8"))
    assert list(manifest.keys()) == [
        "schema_version",
        "core_version",
        "wheel_filename",
        "wheel_sha256",
        "inputs",
    ]
    assert manifest["schema_version"] == 1
    assert manifest["core_version"] == __version__
    assert manifest["wheel_filename"] == wheel.name
    assert manifest["wheel_sha256"] == hashlib.sha256(b"deterministic-sample-wheel").hexdigest()
    assert tuple(manifest["inputs"].keys()) == EXPECTED_INPUT_KEYS
    for key, digest in manifest["inputs"].items():
        assert isinstance(digest, str) and SHA256_RE.fullmatch(digest), key

    for key, rel_path in tool.RAW_INPUT_SPECS:
        expected = hashlib.sha256((ROOT / rel_path).read_bytes()).hexdigest()
        assert manifest["inputs"][key] == expected, rel_path


def test_cli_rejects_bad_tag_wheel_prerelease_and_symlinks(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path / "repo", version="1.2.3")
    good_wheel = tmp_path / "essay_writer-1.2.3-py3-none-any.whl"
    good_wheel.write_bytes(b"ok")
    bad_wheel = tmp_path / "essay_writer-1.2.2-py3-none-any.whl"
    bad_wheel.write_bytes(b"old")

    mismatch = _run_cli("--root", str(repo), "--wheel", str(good_wheel), "--tag", "v1.2.2")
    assert mismatch.returncode == 1
    assert "does not match" in mismatch.stderr

    pre_mismatch = _run_cli("--root", str(repo), "--wheel", str(good_wheel), "--tag", "v1.2.3-rc1")
    assert pre_mismatch.returncode == 1
    assert "Invalid non-prerelease release tag" in pre_mismatch.stderr

    pre_repo = _make_fake_repo(tmp_path / "pre-repo", version="1.2.3-rc1")
    pre_wheel = tmp_path / "essay_writer-1.2.3-rc1-py3-none-any.whl"
    pre_wheel.write_bytes(b"pre")
    pre_match = _run_cli("--root", str(pre_repo), "--wheel", str(pre_wheel), "--tag", "v1.2.3-rc1")
    assert pre_match.returncode == 1
    assert "Invalid pyproject.toml [project].version" in pre_match.stderr

    bad_name = _run_cli("--root", str(repo), "--wheel", str(bad_wheel), "--tag", "v1.2.3")
    assert bad_name.returncode == 1
    assert "Wheel filename" in bad_name.stderr

    symlink_wheel = tmp_path / "symlink" / "essay_writer-1.2.3-py3-none-any.whl"
    symlink_wheel.parent.mkdir()
    symlink_wheel.symlink_to(good_wheel)
    assert _run_cli("--root", str(repo), "--wheel", str(symlink_wheel)).returncode == 1

    real_wheel_dir = tmp_path / "real-wheels"
    real_wheel_dir.mkdir()
    nested_wheel = real_wheel_dir / good_wheel.name
    nested_wheel.write_bytes(b"ok")
    wheel_dir_link = tmp_path / "wheel-dir-link"
    wheel_dir_link.symlink_to(real_wheel_dir)
    assert (
        _run_cli("--root", str(repo), "--wheel", str(wheel_dir_link / good_wheel.name)).returncode
        == 1
    )

    repo_link = tmp_path / "repo-link"
    repo_link.symlink_to(repo)
    assert _run_cli("--root", str(repo_link), "--wheel", str(good_wheel)).returncode == 1

    repo_ancestor_target = tmp_path / "repo-parent-real"
    nested_repo = _make_fake_repo(repo_ancestor_target / "inner", version="1.2.3")
    repo_ancestor_link = tmp_path / "repo-parent-link"
    repo_ancestor_link.symlink_to(repo_ancestor_target)
    assert (
        _run_cli(
            "--root", str(repo_ancestor_link / nested_repo.name), "--wheel", str(good_wheel)
        ).returncode
        == 1
    )

    output_target = tmp_path / "untouched.json"
    output_target.write_text("KEEP", encoding="utf-8")
    output_symlink = tmp_path / "desktop-compat.json"
    output_symlink.symlink_to(output_target)
    out_link_res = _run_cli(
        "--root", str(repo), "--wheel", str(good_wheel), "--output", str(output_symlink)
    )
    assert out_link_res.returncode == 1
    assert "Refused symlink" in out_link_res.stderr
    assert output_target.read_text(encoding="utf-8") == "KEEP"

    out_dir_real = tmp_path / "out-real"
    out_dir_real.mkdir()
    out_dir_link = tmp_path / "out-link"
    out_dir_link.symlink_to(out_dir_real)
    out_anc_res = _run_cli(
        "--root",
        str(repo),
        "--wheel",
        str(good_wheel),
        "--output",
        str(out_dir_link / "desktop-compat.json"),
    )
    assert out_anc_res.returncode == 1
    assert "Refused symlink" in out_anc_res.stderr
    assert not (out_dir_real / "desktop-compat.json").exists()

    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    for rel_target in (
        "contracts/openrouter-policy.json",
        "src/camp_cite/styles/harvard_ctr/lean_manifest.json",
    ):
        target = repo / rel_target
        saved_bytes = target.read_bytes()
        target.unlink()
        target.symlink_to(outside)
        symlink_res = _run_cli("--root", str(repo), "--wheel", str(good_wheel))
        assert symlink_res.returncode == 1, rel_target
        assert "Refused symlink" in symlink_res.stderr, rel_target
        assert rel_target in symlink_res.stderr, rel_target
        target.unlink()
        target.write_bytes(saved_bytes)


def test_release_acceptance_downloads_and_verifies_desktop_compat_strictly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance_path = ROOT / "tools" / "release_acceptance.py"
    spec = importlib.util.spec_from_file_location("release_acceptance_compat_mod", acceptance_path)
    assert spec is not None and spec.loader is not None
    acceptance = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = acceptance
    spec.loader.exec_module(acceptance)

    wheel_name = "essay_writer-1.2.3-py3-none-any.whl"
    sdist_name = "essay_writer-1.2.3.tar.gz"
    compat_name = "desktop-compat.json"
    wheel_bytes = b"wheel-data"
    sdist_bytes = b"sdist-data"
    compat_bytes = b'{"schema_version":1}\n'
    wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
    sdist_sha = hashlib.sha256(sdist_bytes).hexdigest()
    compat_sha = hashlib.sha256(compat_bytes).hexdigest()

    sums_with_compat = (
        f"{wheel_sha}  {wheel_name}\n{sdist_sha}  {sdist_name}\n{compat_sha}  {compat_name}\n"
    )
    sums_pre_manifest_with_comment = (
        f"# {compat_sha}  {compat_name}\n"
        f"# {compat_name}\n"
        f"{wheel_sha}  {wheel_name}\n"
        f"{sdist_sha}  {sdist_name}\n"
    )

    def _run_case(name: str, sums_text: str) -> tuple[list[list[str]], dict[str, str]]:
        calls: list[list[str]] = []
        folder = tmp_path / name
        payloads = {
            wheel_name: wheel_bytes,
            sdist_name: sdist_bytes,
            compat_name: compat_bytes,
            "SHA256SUMS": sums_text.encode("utf-8"),
        }

        def fake_run(argv: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            assert "--clobber" in argv
            dir_idx = argv.index("--dir")
            out_dir = Path(argv[dir_idx + 1])
            for idx, arg in enumerate(argv):
                if arg == "--pattern":
                    asset = argv[idx + 1]
                    (out_dir / asset).write_bytes(payloads[asset])
            return subprocess.CompletedProcess(argv, 0)

        monkeypatch.setattr(acceptance.shutil, "which", lambda _name: "/usr/bin/gh")
        monkeypatch.setattr(acceptance.subprocess, "run", fake_run)
        wheel, sdist, sums = acceptance.download_assets("v1.2.3", "example/repo", folder)
        verified = acceptance.verify_sha256sums(
            folder, sums, expected_names=(wheel.name, sdist.name)
        )
        return calls, verified

    compat_calls, compat_verified = _run_case("with-compat", sums_with_compat)
    assert len(compat_calls) == 2
    assert compat_name in compat_calls[1]
    assert "--clobber" in compat_calls[1]
    assert set(compat_verified.keys()) == {wheel_name, sdist_name, compat_name}

    legacy_calls, legacy_verified = _run_case("pre-manifest", sums_pre_manifest_with_comment)
    assert len(legacy_calls) == 1
    assert set(legacy_verified.keys()) == {wheel_name, sdist_name}


def test_release_reproduce_and_ci_workflows_wire_desktop_compat() -> None:
    release_text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    build_job = _job(release_text, "build")
    release_job = _job(release_text, "release")

    build_pub_step = _step(build_job, "Verify the release is not already published")
    assert 'gh api "repos/${GITHUB_REPOSITORY}/releases/tags/${TAG}"' in build_pub_step
    assert "gh release view" not in build_pub_step
    assert r"\(HTTP 404\)" in build_pub_step
    assert 'if [[ "${TAG}" == *-* ]]; then' in build_pub_step
    assert "is_prerelease=true" in build_pub_step
    assert "is_prerelease=false" in build_pub_step
    assert "IS_PRERELEASE=${is_prerelease}" in build_pub_step

    draft_step = _step(release_job, "Verify the release is a draft")
    assert 'is_draft="$(gh release view "${TAG}" --json isDraft --jq \'.isDraft\')"' in draft_step
    assert 'if [ "${is_draft}" != "true" ]; then' in draft_step
    assert (
        'if [ "${is_prerelease}" != "true" ] && [ "${is_prerelease}" != "false" ]; then'
        in draft_step
    )
    assert 'if [[ "${TAG}" == *-* ]]; then' in draft_step
    assert 'if [ "${is_prerelease}" != "${expected_prerelease}" ]; then' in draft_step
    assert "IS_PRERELEASE=${is_prerelease}" in draft_step

    for job in (build_job, release_job):
        prep_step = _step(job, "Prepare packaging files for tags cut before this workflow")
        assert "fetch_from_default tools/generate_desktop_compat.py" not in prep_step
        assert _step_index(job, "Build twice and require identical hashes") < _step_index(
            job, "Generate desktop-compat.json"
        )
        assert _step_index(job, "Generate desktop-compat.json") < _step_index(
            job, "Generate SHA256SUMS"
        )
        gen_step = _step(job, "Generate desktop-compat.json")
        assert "if: env.IS_PRERELEASE != 'true'" in gen_step
        assert "python tools/generate_desktop_compat.py" in gen_step
        assert "--output dist/desktop-compat.json" in gen_step
        sums_step = _step(job, "Generate SHA256SUMS")
        assert "sha256sum *.whl *.tar.gz desktop-compat.json > SHA256SUMS" in sums_step

    assert _step_index(release_job, "Generate SHA256SUMS") < _step_index(
        release_job, "Sign the build artifacts with Sigstore"
    )

    verify_step = _step(release_job, "Verify the Sigstore signatures with cosign")
    assert '"dist/desktop-compat.json"' in verify_step
    assert (
        '--certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main"'
        in verify_step
    )
    assert '--certificate-oidc-issuer "https://token.actions.githubusercontent.com"' in verify_step

    provenance_step = _step(release_job, "Verify the build provenance with gh attestation verify")
    assert 'verify_attestation "dist/desktop-compat.json"' in provenance_step

    repro_job = _job(REPRODUCE_WORKFLOW.read_text(encoding="utf-8"), "reproduce")
    resolve_step = _step(repro_job, "Resolve the release tag")
    assert "--jq '.prerelease'" in resolve_step
    assert (
        'if [ "${is_prerelease}" != "true" ] && [ "${is_prerelease}" != "false" ]; then'
        in resolve_step
    )
    assert "IS_PRERELEASE=${is_prerelease}" in resolve_step
    repro_compat = _step(repro_job, "Rebuild desktop-compat.json when present in the tag")
    assert (
        '[ -f tools/generate_desktop_compat.py ] && [ "${IS_PRERELEASE:-false}" != "true" ]'
        in repro_compat
    )
    assert "rebuilt/desktop-compat.json" in repro_compat
    repro_compare = _step(repro_job, "Compare the rebuilt hashes with the published SHA256SUMS")
    assert 'path.name == "desktop-compat.json"' in repro_compare

    ci_text = CI_WORKFLOW.read_text(encoding="utf-8")
    changes_job = _job(ci_text, "changes")
    assert "tools/generate_desktop_compat.py" in changes_job
    assert "ui/sources/src/styles.css" in changes_job
    assert "tests/snapshots/mcp_schemas.json" in changes_job
    assert "requirements-runtime.txt" in changes_job
    assert "src/camp_cite/styles/*/*.json" in changes_job
    artifacts_job = _job(ci_text, "artifacts")
    assert "python tools/generate_desktop_compat.py" in artifacts_job
    assert "sha256sum *.whl *.tar.gz desktop-compat.json | tee SHA256SUMS" in artifacts_job
