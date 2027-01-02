"""Contract tests for the src/ file-size ratchet linter."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]


def _load_tool(name: str, filename: str) -> ModuleType:
    path = REPO / "tools" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _write_lines(path: Path, count: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"x_{i} = {i}\n" for i in range(count)), encoding="utf-8")


def test_live_repo_passes_strict_file_size_ratchet() -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    assert mod.MAX_LINES == 450
    assert mod.MAX_TOTAL_SRC_LINES == 162_000
    assert mod.LEGACY_FILE_CEILINGS
    assert list(mod.LEGACY_FILE_CEILINGS) == sorted(mod.LEGACY_FILE_CEILINGS)
    assert all(ceiling > mod.MAX_LINES for ceiling in mod.LEGACY_FILE_CEILINGS.values())
    assert mod.COHESIVE_SCHEMA_FILES == {
        "src/decision_model/types.py": 640,
        "src/essay_writer/domain/ir.py": 1367,
    }
    assert list(mod.COHESIVE_SCHEMA_FILES) == sorted(mod.COHESIVE_SCHEMA_FILES)
    assert all(ceiling > mod.MAX_LINES for ceiling in mod.COHESIVE_SCHEMA_FILES.values())
    assert set(mod.LEGACY_FILE_CEILINGS).isdisjoint(mod.COHESIVE_SCHEMA_FILES)
    assert mod.check_file_sizes(REPO, strict_no_stale=True) == []


def test_count_nonblank_lines_excludes_only_blanks_and_counts_comments() -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    sample = "\n   \n# full comment\n    # indented comment\nx = 1\ny = 2  # trailing comment\n"
    assert mod.count_nonblank_lines(sample) == 4


def test_total_src_loc_exact_exceeded_shrunk_and_non_strict(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    repo = tmp_path / "repo"
    _write_lines(repo / "src" / "pkg" / "a.py", 10)
    _write_lines(repo / "src" / "pkg" / "b.py", 15)

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={},
            max_total_lines=25,
            strict_no_stale=True,
        )
        == []
    )

    exceeded = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        max_total_lines=24,
        strict_no_stale=True,
    )
    assert len(exceeded) == 1
    assert exceeded[0].startswith(
        "TOTAL SRC LOC EXCEEDED: non-excluded src/ Python files total 25 lines "
        "(ceiling 24; grew by 1)."
    )
    assert "raising MAX_TOTAL_SRC_LINES requires explicit maintainer approval." in exceeded[0]

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={},
            max_total_lines=26,
            strict_no_stale=True,
        )
        == []
    )

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={},
            max_total_lines=26,
            strict_no_stale=False,
        )
        == []
    )


def test_new_file_at_and_above_limit(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    repo = tmp_path / "repo"
    _write_lines(repo / "src" / "pkg" / "exact.py", 450)
    _write_lines(repo / "src" / "pkg" / "too_big.py", 451)
    padded = repo / "src" / "pkg" / "padded_ok.py"
    padded.write_text(
        "\n" * 40 + "".join(f"x_{i} = {i}  # inline\n" for i in range(450)),
        encoding="utf-8",
    )
    comment_over = repo / "src" / "pkg" / "comment_over.py"
    comment_over.write_text(
        "# comment line\n" * 6 + "".join(f"x_{i} = {i}\n" for i in range(445)),
        encoding="utf-8",
    )

    violations = mod.check_file_sizes(repo, legacy_ceilings={}, strict_no_stale=True)
    assert len(violations) == 2
    assert any(
        line.startswith("FILE TOO LARGE: src/pkg/comment_over.py has 451 lines (max 450).")
        for line in violations
    )
    assert any(
        line.startswith("FILE TOO LARGE: src/pkg/too_big.py has 451 lines (max 450).")
        for line in violations
    )


def test_legacy_file_exact_growth_shrink_and_removal_ratchet(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    repo = tmp_path / "repo"
    legacy_path = repo / "src" / "pkg" / "legacy.py"
    _write_lines(legacy_path, 470)

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={"src/pkg/legacy.py": 470},
            strict_no_stale=True,
        )
        == []
    )

    _write_lines(legacy_path, 471)
    grew = mod.check_file_sizes(
        repo,
        legacy_ceilings={"src/pkg/legacy.py": 470},
        strict_no_stale=True,
    )
    assert len(grew) == 1
    assert grew[0].startswith(
        "OVERSIZED LEGACY FILE: src/pkg/legacy.py has 471 lines (ceiling 470; grew by 1)."
    )

    _write_lines(legacy_path, 469)
    shrunk = mod.check_file_sizes(
        repo,
        legacy_ceilings={"src/pkg/legacy.py": 470},
        strict_no_stale=True,
    )
    assert len(shrunk) == 1
    assert shrunk[0].startswith("STALE LEGACY CEILING: src/pkg/legacy.py now has 469 lines")
    assert "to 469" in shrunk[0]

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={"src/pkg/legacy.py": 470},
            strict_no_stale=False,
        )
        == []
    )

    _write_lines(legacy_path, 450)
    under_limit = mod.check_file_sizes(
        repo,
        legacy_ceilings={"src/pkg/legacy.py": 470},
        strict_no_stale=True,
    )
    assert len(under_limit) == 1
    assert under_limit[0].startswith(
        "STALE LEGACY CEILING: src/pkg/legacy.py now has 450 lines (<= 450)."
    )
    assert "Remove its entry" in under_limit[0]

    missing = mod.check_file_sizes(
        repo,
        legacy_ceilings={
            "src/pkg/legacy.py": 470,
            "src/pkg/deleted.py": 610,
        },
        strict_no_stale=True,
    )
    assert any(
        line.startswith(
            "STALE LEGACY CEILING: src/pkg/deleted.py does not match an active non-excluded src/ file."
        )
        for line in missing
    )

    _write_lines(legacy_path, 440)
    invalid = mod.check_file_sizes(
        repo,
        legacy_ceilings={"src/pkg/legacy.py": 450},
        strict_no_stale=True,
    )
    assert len(invalid) == 1
    assert invalid[0].startswith("INVALID LEGACY CEILING: src/pkg/legacy.py (ceiling 450 <= 450;")


def test_cohesive_schema_file_ratchet_and_overlap(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    repo = tmp_path / "repo"
    schema_path = repo / "src" / "pkg" / "schema.py"
    _write_lines(schema_path, 640)

    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={},
            cohesive_ceilings={"src/pkg/schema.py": 640},
            strict_no_stale=True,
        )
        == []
    )

    overlap = mod.check_file_sizes(
        repo,
        legacy_ceilings={"src/pkg/schema.py": 640},
        cohesive_ceilings={"src/pkg/schema.py": 640},
        strict_no_stale=True,
    )
    assert len(overlap) == 1
    assert overlap[0].startswith("CEILING TABLE OVERLAP: src/pkg/schema.py")
    assert "LEGACY_FILE_CEILINGS" in overlap[0]
    assert "COHESIVE_SCHEMA_FILES" in overlap[0]

    _write_lines(schema_path, 641)
    grew = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        cohesive_ceilings={"src/pkg/schema.py": 640},
        strict_no_stale=True,
    )
    assert len(grew) == 1
    assert grew[0].startswith(
        "OVERSIZED COHESIVE SCHEMA FILE: src/pkg/schema.py has 641 lines (ceiling 640; grew by 1)."
    )

    _write_lines(schema_path, 639)
    shrunk = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        cohesive_ceilings={"src/pkg/schema.py": 640},
        strict_no_stale=True,
    )
    assert len(shrunk) == 1
    assert shrunk[0].startswith(
        "STALE COHESIVE SCHEMA CEILING: src/pkg/schema.py now has 639 lines"
    )
    assert "COHESIVE_SCHEMA_FILES['src/pkg/schema.py']" in shrunk[0]
    assert "to 639" in shrunk[0]
    assert (
        mod.check_file_sizes(
            repo,
            legacy_ceilings={},
            cohesive_ceilings={"src/pkg/schema.py": 640},
            strict_no_stale=False,
        )
        == []
    )

    _write_lines(schema_path, 450)
    under_limit = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        cohesive_ceilings={"src/pkg/schema.py": 640},
        strict_no_stale=True,
    )
    assert len(under_limit) == 1
    assert under_limit[0].startswith(
        "STALE COHESIVE SCHEMA CEILING: src/pkg/schema.py now has 450 lines (<= 450)."
    )
    assert "COHESIVE_SCHEMA_FILES" in under_limit[0]

    missing = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        cohesive_ceilings={
            "src/pkg/schema.py": 640,
            "src/pkg/deleted_schema.py": 520,
        },
        strict_no_stale=True,
    )
    assert any(
        line.startswith(
            "STALE COHESIVE SCHEMA CEILING: src/pkg/deleted_schema.py does not match an active non-excluded src/ file."
        )
        for line in missing
    )

    _write_lines(schema_path, 440)
    invalid = mod.check_file_sizes(
        repo,
        legacy_ceilings={},
        cohesive_ceilings={"src/pkg/schema.py": 450},
        strict_no_stale=True,
    )
    assert len(invalid) == 1
    assert invalid[0].startswith(
        "INVALID COHESIVE SCHEMA CEILING: src/pkg/schema.py (ceiling 450 <= 450;"
    )


def test_vendor_excluded_symlinks_rejected_and_unreadable_handled(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")

    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    missing_src = mod.check_file_sizes(empty_root, legacy_ceilings={})
    assert len(missing_src) == 1
    assert missing_src[0].startswith("MISSING SRC DIRECTORY:")
    assert "pass --root pointing to a repository root that contains src/" in missing_src[0]

    outside = tmp_path / "outside"
    outside.mkdir()
    outside_py = outside / "big_outside.py"
    _write_lines(outside_py, 700)
    outside_dir = outside / "linked_pkg"
    _write_lines(outside_dir / "nested.py", 700)

    symlink_src_root = tmp_path / "symlink_src_root"
    symlink_src_root.mkdir()
    (symlink_src_root / "src").symlink_to(outside_dir, target_is_directory=True)
    assert mod.check_file_sizes(symlink_src_root, legacy_ceilings={}) == [
        "SYMLINK VIOLATION: src (symlinks under src/ are forbidden; replace with a real directory)"
    ]

    repo = tmp_path / "repo"
    _write_lines(repo / "src" / "essay_writer" / "_vendor" / "big.py", 600)

    normal_link = repo / "src" / "pkg" / "link.py"
    normal_link.parent.mkdir(parents=True, exist_ok=True)
    normal_link.symlink_to(outside_py)

    non_py_link = repo / "src" / "pkg" / "data.txt"
    non_py_link.symlink_to(outside_py)

    vendor_link = repo / "src" / "essay_writer" / "_vendor" / "vendor_link.py"
    vendor_link.symlink_to(outside_py)

    dir_link = repo / "src" / "pkg" / "linked_dir"
    dir_link.symlink_to(outside_dir, target_is_directory=True)

    pycache_link = repo / "src" / "pkg" / "__pycache__"
    pycache_link.symlink_to(outside_dir, target_is_directory=True)

    bad_utf8 = repo / "src" / "pkg" / "bad_utf8.py"
    bad_utf8.write_bytes(b"\xff\xfe\x00invalid\n")

    violations = mod.check_file_sizes(repo, legacy_ceilings={}, strict_no_stale=True)
    assert (
        "SYMLINK VIOLATION: src/essay_writer/_vendor/vendor_link.py "
        "(symlinks under src/ are forbidden)"
    ) in violations
    assert (
        "SYMLINK VIOLATION: src/pkg/__pycache__ (symlinks under src/ are forbidden)" in violations
    )
    assert "SYMLINK VIOLATION: src/pkg/data.txt (symlinks under src/ are forbidden)" in violations
    assert "SYMLINK VIOLATION: src/pkg/link.py (symlinks under src/ are forbidden)" in violations
    assert "SYMLINK VIOLATION: src/pkg/linked_dir (symlinks under src/ are forbidden)" in violations
    assert not any("nested.py" in line for line in violations)
    assert not any("_vendor/big.py" in line for line in violations)
    unreadable_hits = [
        line for line in violations if line.startswith("UNREADABLE FILE: src/pkg/bad_utf8.py:")
    ]
    assert len(unreadable_hits) == 1
    assert "ensure the file is readable UTF-8 Python source" in unreadable_hits[0]
    assert len(violations) == 6


def test_unreadable_directory_is_reported(tmp_path: Path) -> None:
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("POSIX non-root permissions required to test unreadable directory")
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    repo = tmp_path / "unreadable_repo"
    locked = repo / "src" / "pkg" / "locked"
    _write_lines(locked / "hidden.py", 10)
    os.chmod(locked, 0o000)
    try:
        violations = mod.check_file_sizes(repo, legacy_ceilings={}, strict_no_stale=True)
    finally:
        os.chmod(locked, 0o700)
    assert len(violations) == 1
    assert violations[0].startswith("UNREADABLE DIRECTORY: src/pkg/locked:")
    assert "ensure the directory is readable" in violations[0]


def test_cli_pass_and_fail_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_tool("_essay_writer_check_file_sizes", "check_file_sizes.py")
    assert mod.main(["--root", str(REPO)]) == 0
    captured_ok = capsys.readouterr()
    assert "file sizes ok" in captured_ok.out
    assert f"/{mod.MAX_TOTAL_SRC_LINES} total lines" in captured_ok.out
    assert "2 cohesive schema files" in captured_ok.out
    assert captured_ok.err == ""

    bad_root = tmp_path / "bad"
    _write_lines(bad_root / "src" / "pkg" / "oversized.py", 455)
    assert mod.main(["--root", str(bad_root)]) == 1
    captured_err = capsys.readouterr()
    assert captured_err.out == ""
    assert "FILE TOO LARGE: src/pkg/oversized.py has 455 lines (max 450)." in captured_err.err


def test_run_gates_and_ci_wire_file_size_ratchet() -> None:
    run_gates = _load_tool("_essay_writer_run_gates_fs", "run_gates.py")
    steps = list(run_gates.FAST_STEPS)
    assert "file_sizes" in steps
    assert steps.index("file_sizes") == steps.index("compartments") + 1

    ci_text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_text.count("python tools/check_file_sizes.py") == 1
    assert ci_text.index("python tools/check_compartments.py") < ci_text.index(
        "python tools/check_file_sizes.py"
    )
