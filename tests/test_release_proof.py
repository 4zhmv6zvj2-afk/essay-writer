"""Guards for the release-proof chain: pins, verify-after-sign, and reproduce.

The review of v0.6.3 found the "reproducible build" claim proved only inside one
floating CI run: ``runs-on: ubuntu-latest``, cosign installed at whatever the
installer defaulted to, and signing never followed by verification. These
checks pin the workflow strings that close those gaps, so weakening the proof
is a visible test failure rather than a silent regression. The values are
deliberately literal: a runner image, cosign pin, or identity change must be
reviewed and re-pinned here.
"""

from __future__ import annotations

import re
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
RELEASE = WORKFLOWS / "release.yml"
REPRODUCE = WORKFLOWS / "reproduce.yml"
PUBLISH_DSH_NPM = WORKFLOWS / "publish-dsh-npm.yml"
MANIFEST = ROOT / "MANIFEST.in"

PINNED_RUNNER = "ubuntu-24.04"
COSIGN_RELEASE = "v3.1.5"
COSIGN_INSTALLER_ACTION = "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab"
CERTIFICATE_IDENTITY = (
    "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main"
)
CERTIFICATE_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REPOSITORY = "4zhmv6zvj2-afk/essay-writer"
CHECKOUT_ACTION = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
SETUP_PYTHON_ACTION = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"
SETUP_NODE_ACTION = "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _job(workflow: str, name: str) -> str:
    """Text of one top-level job block in a GitHub workflow file."""
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"no {name} job"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    end = following.start() if following else len(workflow)
    return workflow[match.start() : end]


def _steps(job: str) -> list[tuple[str, str]]:
    """(name, text) for every named step in a job block, in file order."""
    starts = list(re.finditer(r"(?m)^      - name: (.+)$", job))
    steps = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(job)
        steps.append((match.group(1).strip(), job[match.start() : end]))
    return steps


def _step(job: str, name: str) -> str:
    for step_name, text in _steps(job):
        if step_name == name:
            return text
    raise AssertionError(f"no {name!r} step in the job")


def _step_index(job: str, name: str) -> int:
    names = [step_name for step_name, _ in _steps(job)]
    assert name in names, f"no {name!r} step in the job"
    return names.index(name)


def _pinned_runner_lines(workflow: str) -> list[str]:
    """Every ``runs-on:`` value in a workflow, comments excluded."""
    return re.findall(r"(?m)^\s*runs-on:\s*(\S+)\s*$", workflow)


def test_release_job_runs_on_the_pinned_runner_image() -> None:
    release = _read(RELEASE)
    for name in ("build", "test-sdist", "release-acceptance", "ui-browser", "release"):
        assert f"runs-on: {PINNED_RUNNER}" in _job(release, name), name
    # ubuntu-latest floats to a new image without a review.
    assert "ubuntu-latest" not in _pinned_runner_lines(release)


def test_ci_ubuntu_jobs_use_the_same_pinned_image() -> None:
    ci = _read(CI)
    for name in ("test", "artifacts"):
        assert f"runs-on: {PINNED_RUNNER}" in _job(ci, name), name
    # macOS may stay on the floating label; Ubuntu may not.
    assert "ubuntu-latest" not in _pinned_runner_lines(ci)


def test_cosign_is_pinned_by_action_sha_and_explicit_release() -> None:
    job = _job(_read(RELEASE), "release")
    install = _step(job, "Install cosign")
    assert COSIGN_INSTALLER_ACTION in install
    assert re.search(r"@[0-9a-f]{40}\b", install), "cosign-installer is not commit-pinned"
    assert f'cosign-release: "{COSIGN_RELEASE}"' in install
    assert re.fullmatch(r"v\d+\.\d+\.\d+", COSIGN_RELEASE), "pin a concrete cosign tag"
    assert not re.search(r"cosign-release:\s*[\"']?(latest|main)\b", install)


def test_signing_is_followed_by_cosign_verification() -> None:
    job = _job(_read(RELEASE), "release")
    verify = _step(job, "Verify the Sigstore signatures with cosign")
    # Fail on any mismatch: set -e and an explicit non-zero exit.
    assert "set -euo pipefail" in verify
    assert "exit 1" in verify
    assert "cosign verify-blob" in verify
    assert "--bundle" in verify
    assert f'--certificate-identity "{CERTIFICATE_IDENTITY}"' in verify
    assert f'--certificate-oidc-issuer "{CERTIFICATE_OIDC_ISSUER}"' in verify
    for artifact in (
        '"dist/*.whl"',
        '"dist/*.tar.gz"',
        '"dist/desktop-compat.json"',
        '"dist/SHA256SUMS"',
    ):
        assert artifact in verify
    assert _step_index(job, "Generate desktop-compat.json") < _step_index(
        job, "Generate SHA256SUMS"
    )
    assert _step_index(job, "Generate SHA256SUMS") < _step_index(
        job, "Sign the build artifacts with Sigstore"
    )
    # The verification runs before the bundles are uploaded, so nothing that
    # does not verify can ship.
    assert _step_index(job, "Sign the build artifacts with Sigstore") < _step_index(
        job, "Verify the Sigstore signatures with cosign"
    )
    assert _step_index(job, "Verify the Sigstore signatures with cosign") < _step_index(
        job, "Upload the signature bundles to the release"
    )


def test_build_provenance_is_verified_with_gh_attestation_verify() -> None:
    job = _job(_read(RELEASE), "release")
    verify = _step(job, "Verify the build provenance with gh attestation verify")
    assert "gh attestation verify" in verify
    assert f"--repo {REPOSITORY}" in verify
    assert "dist/*.whl" in verify
    assert "dist/*.tar.gz" in verify
    # The provenance must exist before it can be verified; run after attestation.
    assert _step_index(job, "Attest build provenance") < _step_index(
        job, "Verify the build provenance with gh attestation verify"
    )


def test_reproduce_workflow_has_dispatch_and_weekly_schedule() -> None:
    reproduce = _read(REPRODUCE)
    assert re.search(r"(?m)^on:\s*$", reproduce)
    assert "workflow_dispatch:" in reproduce
    assert "tag:" in reproduce
    assert re.search(r"(?m)^  schedule:\s*$", reproduce)
    assert re.search(r'(?m)^\s*- cron: "0 6 \* \* 1"$', reproduce), "not the weekly cron"
    # The input may be empty; the workflow resolves the latest release itself.
    assert "REQUESTED_TAG: ${{ inputs.tag }}" in reproduce
    assert "releases/latest" in reproduce
    assert "--jq '.tag_name'" in reproduce


def test_reproduce_workflow_is_read_only_and_pinned() -> None:
    reproduce = _read(REPRODUCE)
    job = _job(reproduce, "reproduce")
    assert re.search(r"(?m)^permissions:\n  contents: read$", reproduce)
    assert "contents: write" not in reproduce
    assert "id-token: write" not in reproduce
    assert f"runs-on: {PINNED_RUNNER}" in job
    assert "ubuntu-latest" not in _pinned_runner_lines(reproduce)
    assert CHECKOUT_ACTION in job
    assert SETUP_PYTHON_ACTION in job
    assert 'python-version: "3.12.13"' in job


def test_reproduce_workflow_downloads_the_published_assets() -> None:
    job = _job(_read(REPRODUCE), "reproduce")
    download = _step(job, "Download the published release assets")
    assert "gh release download" in download
    assert "sha256sum -c SHA256SUMS" in download
    checkout = _step(job, "Check out the tagged tree")
    assert "ref: ${{ steps.release.outputs.tag }}" in checkout


def test_reproduce_workflow_rebuilds_and_compares_against_sha256sums() -> None:
    job = _job(_read(REPRODUCE), "reproduce")
    assert "--require-hashes -r requirements-build.txt" in job
    assert "SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)" in job
    rebuild = _step(job, "Rebuild the artifacts from the tag")
    assert "python tools/reproducible_build.py --outdir rebuilt" in rebuild
    compare = _step(job, "Compare the rebuilt hashes with the published SHA256SUMS")
    assert "SHA256SUMS" in compare
    assert "published" in compare
    assert "rebuilt" in compare
    # A hash mismatch must fail the run, not just print a table.
    assert "MISMATCH" in compare
    assert "sys.exit(1)" in compare


def test_pyproject_pins_exact_setuptools_and_docs_use_no_project() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["build-system"]["requires"] == ["setuptools==84.2.1"]
    doc = (ROOT / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    assert (
        "uv run --no-project --python 3.15 first_run.py --install-python --attach-antigravity"
        in doc
    )


def test_release_workflow_and_readme_enforce_ancestor_and_signer_constraints() -> None:
    workflow = RELEASE.read_text(encoding="utf-8")
    assert "git merge-base --is-ancestor" in workflow
    assert workflow.index("Verify the tag exists and was checked out") < workflow.index(
        "Build twice and require identical hashes"
    )
    assert "--signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml" in workflow
    assert "--source-ref refs/heads/main" in workflow

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "--signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml" in readme
    assert "--source-ref refs/heads/main" in readme


def test_ci_and_reproduce_workflows_harden_grep_wheel_and_ref_checks() -> None:
    ci = CI.read_text(encoding="utf-8")
    assert "git ls-files -z" in ci
    assert "xargs -0 -r grep -noE --" in ci
    assert "xargs -0 -r grep -nE --" in ci
    assert "pip install --require-hashes -r requirements-runtime.txt" in ci
    assert "pip install --no-deps dist/*.whl" in ci

    reproduce = REPRODUCE.read_text(encoding="utf-8")
    assert "\nenv:\n  GH_TOKEN:" not in reproduce
    assert "Verify the checked-out tag sits on main" in reproduce
    assert "git merge-base --is-ancestor" in reproduce
    assert "'--jq' '.draft'" not in reproduce  # uses --jq '.draft'
    assert "--jq '.draft'" in reproduce


def test_release_wheel_smoke_checks_dsh_launcher() -> None:
    job = _job(_read(RELEASE), "build")
    smoke = _step(
        job,
        "Verify wheel contents, sdist tracked files, and sdist->wheel reproducibility",
    )
    assert '"install/dsh_plugin/assets/launcher.mjs"' in smoke


def test_release_sdist_pytest_runs_in_parallel_without_weakening_proof() -> None:
    release = _read(RELEASE)
    build_job = _job(release, "build")
    sdist_job = _job(release, "test-sdist")
    release_job = _job(release, "release")
    sdist_step = _step(sdist_job, "Run pytest shard from extracted sdist")
    assert "python -m pytest -q -n 4 --dist=worksteal" in sdist_step
    assert "ESSAY_WRITER_SKIP_SUBPROCESS_LINT_TESTS" not in release
    assert 'python-version: "3.12.13"' in build_job
    assert 'python-version: "3.12.13"' in sdist_job
    assert 'python-version: "3.12.13"' in release_job
    assert "python tools/reproducible_build.py --outdir dist" in build_job
    assert "python tools/reproducible_build.py --outdir dist" in release_job


def _needs_list(job: str) -> list[str]:
    match = re.search(r"(?m)^    needs:\s*(\[[^\]]+\]|\S+)\s*$", job)
    assert match, "missing needs:"
    raw = match.group(1).strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [item.strip() for item in raw[1:-1].split(",") if item.strip()]
    return [raw]


def _job_permissions(job: str) -> dict[str, str]:
    header = job.split("    steps:", 1)[0]
    assert len(re.findall(r"(?m)^    permissions:", header)) == 1, "expected one permissions block"
    match = re.search(
        r"(?m)^    permissions:[ \t]*\n((?:      [A-Za-z0-9_-]+:[ \t]*[^\s#]+(?:[ \t]*#[^\n]*)?\n)+)",
        header + "\n",
    )
    assert match, "missing job permissions block"
    perms: dict[str, str] = {}
    for line in match.group(1).splitlines():
        clean = line.split("#", 1)[0].strip()
        key, value = clean.split(":", 1)
        assert key not in perms, f"duplicate permission key {key!r}"
        perms[key.strip()] = value.strip()
    return perms


def _assert_digest_mismatch_exits(step: str) -> None:
    assert "EXPECTED_SHA256SUMS_SHA256: ${{ needs.build.outputs.sha256sums_sha256 }}" in step
    assert "^[0-9a-f]{64}$" in step
    assert "actual_digest=\"$(sha256sum dist/SHA256SUMS | cut -d' ' -f1)\"" in step
    marker = 'if [ "${actual_digest}" != "${EXPECTED_SHA256SUMS_SHA256}" ]; then'
    assert marker in step
    after = step.split(marker, 1)[1]
    end = re.search(r"(?m)^[ \t]*fi[ \t]*$", after)
    assert end is not None, "unterminated digest mismatch branch"
    branch = after[: end.start()]
    assert re.search(r"(?m)^[ \t]*exit 1[ \t]*$", branch), "digest mismatch branch does not exit 1"


def _assert_sha256sums_digest_check(step: str) -> None:
    _assert_digest_mismatch_exits(step)
    assert "(cd dist && sha256sum -c SHA256SUMS)" in step


def test_release_workflow_parallel_architecture_and_least_privilege() -> None:
    release = _read(RELEASE)
    assert re.search(r"(?m)^permissions:\n  contents: read$", release)
    assert "continue-on-error:" not in release

    all_jobs = ("build", "test-sdist", "release-acceptance", "ui-browser", "release")
    for name in all_jobs:
        header = _job(release, name).split("    steps:", 1)[0]
        assert f"runs-on: {PINNED_RUNNER}" in header, name
        assert not re.search(r"(?m)^    if:", header), f"unexpected job-level if: on {name}"

    readonly_jobs = ("build", "test-sdist", "release-acceptance", "ui-browser")
    for name in readonly_jobs:
        assert _job_permissions(_job(release, name)) == {"contents": "read"}, name

    build_job = _job(release, "build")
    build_header = build_job.split("    steps:", 1)[0]
    for output_key in ("tag_commit", "sha256sums_sha256"):
        assert f"      {output_key}:" in build_header, output_key
    assert "is_prerelease" not in build_header
    assert "cache: pip" not in build_job
    verify_tag = _step(build_job, "Verify the tag exists and was checked out")
    assert "^[0-9a-f]{40}$" in verify_tag
    assert "tag_commit=${head_commit}" in verify_tag
    checksum_step = _step(build_job, "Emit SHA256SUMS digest")
    assert "^[0-9a-f]{64}$" in checksum_step
    assert "sha256sums_sha256=${digest}" in checksum_step
    upload_step = _step(build_job, "Upload release artifacts")
    assert "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9" in upload_step
    assert "if-no-files-found: error" in upload_step

    release_job = _job(release, "release")
    assert _job_permissions(release_job) == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert _needs_list(release_job) == ["build", "test-sdist", "release-acceptance", "ui-browser"]
    assert "actions/download-artifact" not in release_job
    assert "cache: pip" not in release_job
    release_verify_tag = _step(release_job, "Verify the tag exists and was checked out")
    assert "BUILD_TAG_COMMIT: ${{ needs.build.outputs.tag_commit }}" in release_verify_tag
    assert "^[0-9a-f]{40}$" in release_verify_tag
    assert 'if [ "${head_commit}" != "${BUILD_TAG_COMMIT}" ]; then' in release_verify_tag
    compare_step = _step(release_job, "Verify rebuilt SHA256SUMS matches build job")
    _assert_digest_mismatch_exits(compare_step)
    compare_idx = _step_index(release_job, "Verify rebuilt SHA256SUMS matches build job")
    assert _step_index(release_job, "Build twice and require identical hashes") < compare_idx
    for guarded_step in (
        "Upload the build artifacts to the release",
        "Sign the build artifacts with Sigstore",
        "Attest build provenance",
    ):
        assert compare_idx < _step_index(release_job, guarded_step), guarded_step


def test_release_verification_jobs_pin_commits_verify_digests_and_shard() -> None:
    release = _read(RELEASE)
    for name in ("test-sdist", "release-acceptance", "ui-browser"):
        job = _job(release, name)
        assert _needs_list(job) == ["build"], name
        checkout = _step(job, "Check out the tagged commit")
        assert CHECKOUT_ACTION in checkout
        assert "ref: ${{ inputs.tag || github.event.release.tag_name }}" in checkout
        assert "persist-credentials: false" in checkout
        commit_check = _step(job, "Verify checked-out commit matches build")
        assert "TAG_COMMIT: ${{ needs.build.outputs.tag_commit }}" in commit_check
        assert "^[0-9a-f]{40}$" in commit_check
        assert 'if [ "${head_commit}" != "${TAG_COMMIT}" ]; then' in commit_check

    sdist_job = _job(release, "test-sdist")
    assert "name: Test sdist (shard ${{ matrix.shard }}/8)" in sdist_job
    assert re.search(r"(?m)^\s*shard:\s*\[1,\s*2,\s*3,\s*4,\s*5,\s*6,\s*7,\s*8\]\s*$", sdist_job)
    assert "fail-fast: false" in sdist_job
    sdist_setup_py = _step(sdist_job, "Set up Python 3.12.13")
    assert "cache: pip" in sdist_setup_py
    for req_file in ("requirements-build.txt", "requirements-ci.txt", "requirements-runtime.txt"):
        assert req_file in sdist_setup_py
    dl_step = _step(sdist_job, "Download release artifacts")
    assert "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333" in dl_step
    verify_step = _step(sdist_job, "Verify downloaded artifacts against build SHA256SUMS digest")
    _assert_sha256sums_digest_check(verify_step)
    assert _step_index(sdist_job, "Download release artifacts") < _step_index(
        sdist_job, "Verify downloaded artifacts against build SHA256SUMS digest"
    )
    assert _step_index(
        sdist_job, "Verify downloaded artifacts against build SHA256SUMS digest"
    ) < _step_index(sdist_job, "Install test tooling and wheel")
    sdist_cache = _step(sdist_job, "Cache camp-cite-cli binary")
    assert "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in sdist_cache
    assert "path: ~/.essay-writer/bin/camp-cite-cli" in sdist_cache
    sdist_cli = _step(sdist_job, "Ensure verified camp-cite-cli binary")
    assert "ensure_camp_cite_cli()" in sdist_cli
    assert "CAMP_CITE_CLI_PATH=" in sdist_cli
    assert (
        _step_index(sdist_job, "Install test tooling and wheel")
        < _step_index(sdist_job, "Cache camp-cite-cli binary")
        < _step_index(sdist_job, "Ensure verified camp-cite-cli binary")
        < _step_index(sdist_job, "Run pytest shard from extracted sdist")
    )
    sdist_run = _step(sdist_job, "Run pytest shard from extracted sdist")
    assert 'GH_TOKEN: ""' in sdist_run
    assert 'SHARD_TOTAL: "8"' in sdist_run
    assert "selected 0 test files" in sdist_run
    assert 'if [ "${#selected[@]}" -eq 0 ]; then' in sdist_run
    assert 'python -m pytest -q -n 4 --dist=worksteal "${selected[@]}"' in sdist_run

    accept_job = _job(release, "release-acceptance")
    accept_setup_py = _step(accept_job, "Set up Python 3.12.13")
    assert "cache: pip" in accept_setup_py
    for req_file in ("requirements-build.txt", "requirements-ci.txt", "requirements-runtime.txt"):
        assert req_file in accept_setup_py
    accept_dl = _step(accept_job, "Download release artifacts")
    assert "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333" in accept_dl
    accept_verify = _step(accept_job, "Verify downloaded artifacts against build SHA256SUMS digest")
    _assert_sha256sums_digest_check(accept_verify)
    accept_verify_idx = _step_index(
        accept_job, "Verify downloaded artifacts against build SHA256SUMS digest"
    )
    accept_cache = _step(accept_job, "Cache camp-cite-cli binary")
    assert "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in accept_cache
    assert "path: ~/.essay-writer/bin/camp-cite-cli" in accept_cache
    accept_cli = _step(accept_job, "Ensure verified camp-cite-cli binary")
    assert "PYTHONPATH: ${{ github.workspace }}/src" in accept_cli
    assert "ensure_camp_cite_cli()" in accept_cli
    assert "CAMP_CITE_CLI_PATH=" in accept_cli
    assert _step_index(accept_job, "Download release artifacts") < accept_verify_idx
    assert (
        accept_verify_idx
        < _step_index(accept_job, "Install build and test tooling")
        < _step_index(accept_job, "Cache camp-cite-cli binary")
        < _step_index(accept_job, "Ensure verified camp-cite-cli binary")
        < _step_index(
            accept_job, "Run release acceptance on built wheel, sdist, and desktop-compat.json"
        )
    )


def test_release_sdist_sharding_script_covers_nested_tests_exclusively_and_fails_empty(
    tmp_path: Path,
) -> None:
    sdist_job = _job(_read(RELEASE), "test-sdist")
    sdist_run = _step(sdist_job, "Run pytest shard from extracted sdist")
    match = re.search(
        r"python - <<'PY'\n(?P<code>.*?)\n          PY\b",
        sdist_run,
        re.DOTALL,
    )
    assert match is not None, "could not extract inline sharding script from test-sdist"
    script = textwrap.dedent(match.group("code"))

    fake_repo = tmp_path / "repo"
    prefix = "test_"
    fixture_specs = (
        ("", "a", 100),
        ("", "b", 250),
        ("", "c", 400),
        ("", "d", 150),
        ("", "e", 200),
        ("", "big", 1200),
        ("sub", "nested", 300),
        ("sub", "nested_b", 120),
        ("sub/deep", "deep", 500),
    )
    expected_files = {
        (Path("tests") / rel / f"{prefix}{stem}.py").as_posix(): size
        for rel, stem, size in fixture_specs
    }
    for rel, size in expected_files.items():
        path = fake_repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#" * size, encoding="utf-8")
    (fake_repo / "tests" / "helpers.py").write_text("# helper\n", encoding="utf-8")

    runner_temp = tmp_path / "runner_temp"
    runner_temp.mkdir()
    seen: list[str] = []
    for shard in range(1, 9):
        out_path = runner_temp / "shard-files.nul"
        if out_path.exists():
            out_path.unlink()
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=fake_repo,
            env={
                "SHARD_INDEX": str(shard),
                "SHARD_TOTAL": "8",
                "RUNNER_TEMP": str(runner_temp),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"shard {shard} failed: {proc.stderr}"
        raw = out_path.read_bytes()
        selected = [item.decode("utf-8") for item in raw.split(b"\0") if item]
        assert selected, f"shard {shard} selected no test files"
        seen.extend(selected)

    assert len(seen) == len(set(seen)), f"duplicate test assignments across shards: {seen}"
    assert set(seen) == set(expected_files), (
        f"missing={set(expected_files) - set(seen)} extra={set(seen) - set(expected_files)}"
    )

    empty_repo = tmp_path / "empty"
    (empty_repo / "tests").mkdir(parents=True)
    empty_proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=empty_repo,
        env={
            "SHARD_INDEX": "1",
            "SHARD_TOTAL": "8",
            "RUNNER_TEMP": str(runner_temp),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert empty_proc.returncode != 0
    assert "selected 0 test files" in (empty_proc.stdout + empty_proc.stderr)


def test_release_workflow_pins_all_actions_and_blocks_run_interpolation() -> None:
    release = _read(RELEASE)
    uses_lines = re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*(\S+)", release)
    assert uses_lines
    for action_ref in uses_lines:
        assert re.search(r"@[0-9a-f]{40}$", action_ref), f"unpinned action: {action_ref}"

    for job_name in ("build", "test-sdist", "release-acceptance", "ui-browser", "release"):
        job = _job(release, job_name)
        for step_name, step_text in _steps(job):
            if "actions/checkout@" in step_text:
                assert "persist-credentials: false" in step_text, f"{job_name}/{step_name}"
            if "run:" in step_text:
                run_block = step_text.split("run:", 1)[1]
                assert "${{" not in run_block, f"unsafe interpolation in {job_name}/{step_name}"


def test_publish_dsh_npm_workflow_is_shipped_in_manifest() -> None:
    assert PUBLISH_DSH_NPM.is_file(), "publish-dsh-npm.yml workflow is missing"
    manifest_lines = [line.strip() for line in _read(MANIFEST).splitlines()]
    assert "include .github/workflows/publish-dsh-npm.yml" in manifest_lines


def test_publish_dsh_npm_workflow_permissions_gate_and_pins() -> None:
    workflow = _read(PUBLISH_DSH_NPM)
    assert re.search(r"(?m)^on:\s*$", workflow)
    assert re.search(r"(?m)^  release:\s*\n    types: \[published\]\s*$", workflow)
    assert "workflow_dispatch:" in workflow
    assert re.search(r"(?m)^permissions:\n  contents: read$", workflow)
    assert re.search(
        r"(?m)^concurrency:\n  group: publish-dsh-npm\n  cancel-in-progress: false$",
        workflow,
    )

    job = _job(workflow, "publish-dsh-npm")
    assert "if: ${{ vars.ENABLE_DSH_NPM_PUBLISH == 'true' }}" in job
    assert f"runs-on: {PINNED_RUNNER}" in job
    assert "ubuntu-latest" not in _pinned_runner_lines(workflow)
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      contents: write(?:\s+#.*)?$", job
    )
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      id-token: write(?:\s+#.*)?$", job
    )
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      attestations: read(?:\s+#.*)?$", job
    )
    # GH_TOKEN must be step-scoped, never workflow- or job-level.
    job_header = job.split("    steps:", 1)[0]
    assert "GH_TOKEN:" not in workflow.split("jobs:", 1)[0]
    assert "GH_TOKEN:" not in job_header
    token_steps = {
        "Verify the tag and published immutable release",
        "Download published release assets",
        "Verify release asset signatures, provenance, and checksum",
        "Fetch existing DSH Discover index",
        "Publish DSH Discover index to dsh-discover branch",
    }
    for step_name, step_text in _steps(job):
        if step_name in token_steps:
            assert "GH_TOKEN: ${{ github.token }}" in step_text, step_name
        else:
            assert "GH_TOKEN" not in step_text, f"unexpected GH_TOKEN in {step_name}"

    uses_lines = re.findall(r"(?m)^\s*uses:\s*(\S+)", workflow)
    assert uses_lines, "expected pinned actions in publish-dsh-npm.yml"
    for action_ref in uses_lines:
        assert re.search(r"@[0-9a-f]{40}\b", action_ref), f"unpinned action: {action_ref}"

    checkout = _step(job, "Check out the tagged tree")
    assert CHECKOUT_ACTION in checkout
    assert "persist-credentials: false" in checkout

    setup_python = _step(job, "Set up Python 3.12.13")
    assert SETUP_PYTHON_ACTION in setup_python
    assert 'python-version: "3.12.13"' in setup_python

    setup_node = _step(job, "Set up Node 24")
    assert SETUP_NODE_ACTION in setup_node
    assert 'node-version: "24"' in setup_node
    assert "package-manager-cache: false" in setup_node
    # npm OIDC Trusted Publishing must not configure a dummy registry-url token.
    assert "registry-url:" not in setup_node

    cosign_step = _step(job, "Install cosign")
    assert COSIGN_INSTALLER_ACTION in cosign_step
    assert f'cosign-release: "{COSIGN_RELEASE}"' in cosign_step


def test_publish_dsh_npm_workflow_verifies_release_before_publish_and_updates_discover_last() -> (
    None
):
    job = _job(_read(PUBLISH_DSH_NPM), "publish-dsh-npm")

    verify_tag = _step(job, "Verify the tag and published immutable release")
    assert "git merge-base --is-ancestor" in verify_tag
    assert "isDraft" in verify_tag
    assert "isPrerelease" in verify_tag
    assert "publishedAt" in verify_tag
    assert "PUBLISH_TIMESTAMP" in verify_tag

    verify_version = _step(job, "Verify release version against pyproject.toml")
    assert 'tools/check_release_version.py --tag "${TAG}"' in verify_version
    assert "RELEASE_VERSION" in verify_version

    npm_check = _step(job, "Verify npm CLI version and OIDC environment")
    assert "11.5.1" in npm_check
    assert "NODE_AUTH_TOKEN" in npm_check

    verify_assets = _step(job, "Verify release asset signatures, provenance, and checksum")
    assert "cosign verify-blob" in verify_assets
    assert f'--certificate-identity "{CERTIFICATE_IDENTITY}"' in verify_assets
    assert f'--certificate-oidc-issuer "{CERTIFICATE_OIDC_ISSUER}"' in verify_assets
    assert "gh attestation verify" in verify_assets
    assert f"--repo {REPOSITORY}" in verify_assets
    assert f"--signer-workflow {REPOSITORY}/.github/workflows/release.yml" in verify_assets
    assert "--source-ref refs/heads/main" in verify_assets
    assert "sha256sum -c" in verify_assets

    fetch_discover = _step(job, "Fetch existing DSH Discover index")
    assert "DISCOVER_BASE_SHA" in fetch_discover
    assert "git ls-remote --exit-code origin refs/heads/dsh-discover" in fetch_discover
    assert '"${discover_base_sha}:dsh-market-index.json"' in fetch_discover
    assert '"dsh-essay-writer"' in fetch_discover
    assert '"gh"' in fetch_discover and '"release"' in fetch_discover and '"view"' in fetch_discover

    stage_step = _step(job, "Stage npm package and DSH Discover index")
    assert "tools/build_dsh_npm_package.py" in stage_step
    assert "$RUNNER_TEMP/dsh-npm" in stage_step
    assert "$RUNNER_TEMP/dsh-market-index.json" in stage_step

    pack_check = _step(job, "Run DSH Node tests and verify npm pack contents")
    assert "node --test tests/dsh_bridge.test.mjs tests/dsh_launcher.test.mjs" in pack_check
    assert "npm pack --dry-run --json" in pack_check

    publish_npm = _step(job, "Publish dsh-essay-writer to npm via OIDC")
    assert "npm publish --provenance --access public" in publish_npm
    assert "unset NODE_AUTH_TOKEN" in publish_npm
    # Fail closed if the target version is already published on npm instead of promoting it.
    assert 'existing_ver="$(npm view "${pkg_spec}" version 2>/dev/null || true)"' in publish_npm
    assert 'if [ "${existing_ver}" = "${RELEASE_VERSION}" ]; then' in publish_npm
    assert "exit 1" in publish_npm
    assert 'live_ver="$(npm view "${pkg_spec}" version 2>/dev/null)"' in publish_npm
    assert publish_npm.index("npm publish --provenance --access public") < publish_npm.index(
        'live_ver="$(npm view "${pkg_spec}" version 2>/dev/null)"'
    )
    assert "--package-lock-only" not in publish_npm
    assert "urlopen" not in _read(PUBLISH_DSH_NPM)

    publish_discover = _step(job, "Publish DSH Discover index to dsh-discover branch")
    assert "dsh-discover" in publish_discover
    assert "dsh-market-index.json" in publish_discover
    assert "refs/heads/dsh-discover" in publish_discover
    assert "ls-remote --exit-code origin refs/heads/dsh-discover" in publish_discover
    assert "DISCOVER_BASE_SHA" in publish_discover
    assert "FETCH_HEAD" in publish_discover
    assert "rm -f dsh-market-index.json" in publish_discover

    ordered_steps = [
        "Verify the tag and published immutable release",
        "Verify release version against pyproject.toml",
        "Verify npm CLI version and OIDC environment",
        "Download published release assets",
        "Verify release asset signatures, provenance, and checksum",
        "Fetch existing DSH Discover index",
        "Stage npm package and DSH Discover index",
        "Run DSH Node tests and verify npm pack contents",
        "Publish dsh-essay-writer to npm via OIDC",
        "Publish DSH Discover index to dsh-discover branch",
    ]
    indices = [_step_index(job, name) for name in ordered_steps]
    assert indices == sorted(indices), (
        f"unexpected step order: {list(zip(ordered_steps, indices, strict=True))}"
    )

    # Prevent template injection: no raw inputs/event expressions in shell run blocks.
    for step_name, step_text in _steps(job):
        if "run:" not in step_text:
            continue
        run_block = step_text.split("run:", 1)[1]
        assert "${{ inputs." not in run_block, f"unsafe inputs interpolation in {step_name}"
        assert "${{ github.event." not in run_block, f"unsafe event interpolation in {step_name}"
