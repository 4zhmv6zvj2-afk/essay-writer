"""The pin audit reports brittle tests and does not write the tree."""

from __future__ import annotations

import functools
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "pin_audit.py"
KINDS = ("getsource", "docstring", "source-string", "test-of-test", "filename-pin")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_a_missing_tree_still_exits_zero(tmp_path: Path) -> None:
    """A path that is not a test tree prints an empty count and writes nothing."""
    missing = tmp_path / "absent"
    before = sorted(tmp_path.rglob("*"))
    result = _run(str(missing))
    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.startswith("pins: 0 (")
    for kind in KINDS:
        assert f"{kind} 0" in result.stdout
    assert sorted(tmp_path.rglob("*")) == before


def test_each_kind_is_one_line_and_the_tree_stays_put(tmp_path: Path) -> None:
    """Synthetic tests are classified, then the directory bytes are unchanged."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_pins.py").write_text(
        "\n".join(
            (
                "import inspect",
                "import test_other",
                "from pathlib import Path",
                "",
                "def test_source():",
                "    assert 'return' in inspect.getsource(len)",
                "",
                "def test_doc():",
                "    assert 'doc' in (test_doc.__doc__ or '')",
                "",
                "def test_text():",
                "    source = Path('src/essay_writer/word.py').read_text(encoding='utf-8')",
                "    assert 'def write_docx' in source",
                "",
                "def test_other_file():",
                "    other = Path('tests/test_other.py').read_text(encoding='utf-8')",
                "    assert 'def test_kept' in other",
                "",
                "def test_name():",
                "    note = 'see tests/test_pin_audit.py'",
                "    assert 'tests/test_pin_audit.py' in note",
                "",
            )
        ),
        encoding="utf-8",
    )
    (tests / "broken.py").write_text("def (\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in tests.rglob("*") if path.is_file()}
    result = _run(str(tests))
    assert result.returncode == 0
    assert result.stderr == ""
    after = {path: path.read_bytes() for path in tests.rglob("*") if path.is_file()}
    assert after == before
    rows = [line for line in result.stdout.splitlines() if not line.startswith("pins:")]
    assert rows
    seen: set[str] = set()
    for line in rows:
        path, kind, target = (part.strip() for part in line.split("|", 2))
        assert path.startswith("tests/test_pins.py:")
        assert kind in KINDS
        assert target
        seen.add(kind)
    assert seen == set(KINDS)
    summary = result.stdout.splitlines()[-1]
    assert summary.startswith("pins: ")
    for kind in KINDS:
        assert kind in summary


@functools.lru_cache(maxsize=1)
def _checkout_audit_report() -> subprocess.CompletedProcess[str]:
    return _run()


def test_the_checkout_report_is_well_formed() -> None:
    """The real suite prints one row per pin and a matching count."""
    result = _checkout_audit_report()
    assert result.returncode == 0
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    assert lines[-1].startswith("pins: ")
    assert int(lines[-1].split()[1]) == len(lines) - 1
    for line in lines[:-1]:
        _path, kind, _target = (part.strip() for part in line.split("|", 2))
        assert kind in KINDS
    assert int(lines[-1].split()[1]) > 0


def test_max_pins_exits_zero_at_or_below_limit(tmp_path: Path) -> None:
    """--max-pins exits 0 when the total pin count is within the limit."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_one.py").write_text(
        "import inspect\n\ndef test_a():\n    return inspect.getsource(len)\n",
        encoding="utf-8",
    )
    at_limit = _run(str(tests), "--max-pins", "1")
    assert at_limit.returncode == 0
    assert at_limit.stderr == ""
    assert "pins: 1 (" in at_limit.stdout


def test_max_pins_exits_one_above_limit(tmp_path: Path) -> None:
    """--max-pins exits 1 with an error on stderr when the pin count exceeds the limit."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_one.py").write_text(
        "import inspect\n\ndef test_a():\n    return inspect.getsource(len)\n",
        encoding="utf-8",
    )
    over_limit = _run(str(tests), "--max-pins", "0")
    assert over_limit.returncode == 1
    assert "exceeds --max-pins 0" in over_limit.stderr
    assert "pins: 1 (" in over_limit.stdout


def test_gate_and_ci_pin_ceiling_ratchet_match_checkout() -> None:
    """run_gates.MAX_PINS and CI --max-pins stay ratcheted at <= 18 and pass on the checkout."""
    spec = importlib.util.spec_from_file_location(
        "_pin_audit_test_run_gates", ROOT / "tools" / "run_gates.py"
    )
    assert spec is not None and spec.loader is not None
    run_gates = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = run_gates
    spec.loader.exec_module(run_gates)

    max_pins = run_gates.MAX_PINS
    assert isinstance(max_pins, int)
    assert max_pins <= 18

    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matches = re.findall(r"tools/pin_audit\.py\s+--max-pins\s+(\d+)", ci_text)
    assert len(matches) == 1
    assert int(matches[0]) == max_pins

    result = _checkout_audit_report()
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    summary = result.stdout.splitlines()[-1]
    assert summary.startswith("pins: ")
    assert int(summary.split()[1]) <= max_pins


def test_frontend_source_reads_are_reported_and_fail_max_pins(tmp_path: Path) -> None:
    """Raw .ts/.tsx/.js/.mjs/.css reads with literal checks count as source-string pins."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "sample_frontend.py").write_text(
        "\n".join(
            (
                "from pathlib import Path",
                "",
                "def test_frontend_pins():",
                "    main_ts = Path('ui/sources/src/main.ts').read_text(encoding='utf-8')",
                "    assert 'manualSwitchSeq' in main_ts",
                "    view_tsx = Path('ui/sources/src/View.tsx').read_text(encoding='utf-8')",
                "    assert 'LegacyBanner' not in view_tsx",
                "    helper_js = Path('ui/sources/src/helper.js').read_text(encoding='utf-8')",
                "    assert helper_js.find('eval(') == -1",
                "    build_mjs = Path('ui/sources/build.mjs').read_text(encoding='utf-8')",
                "    assert 'sourcemap' in build_mjs",
                "    styles_css = Path('ui/sources/src/styles.css').read_text(encoding='utf-8')",
                "    assert '.ref-box' not in styles_css",
                "",
            )
        ),
        encoding="utf-8",
    )
    result = _run(str(tests), "--max-pins", "0")
    assert result.returncode == 1
    assert "exceeds --max-pins 0" in result.stderr
    assert "observable outputs or compiled artifacts" in result.stderr
    lines = result.stdout.splitlines()
    rows = lines[:-1]
    assert len(rows) == 5
    targets: set[str] = set()
    for line in rows:
        path, kind, target = (part.strip() for part in line.split("|", 2))
        assert path.startswith("tests/sample_frontend.py:")
        assert kind == "source-string"
        targets.add(target)
    assert targets == {"manualSwitchSeq", "LegacyBanner", "eval(", "sourcemap", ".ref-box"}
    assert lines[-1].startswith("pins: 5 (")
    assert "source-string 5" in lines[-1]


def test_non_source_reads_and_compiled_html_are_ignored(tmp_path: Path) -> None:
    """Reads of .json, .pyc, and compiled HTML artifacts are not flagged as source-string pins."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "sample_non_source.py").write_text(
        "\n".join(
            (
                "from pathlib import Path",
                "",
                "def load_sources_html(env=None):",
                "    return '<div>Decision Model</div>'",
                "",
                "def test_allowed_reads():",
                "    fixture_json = Path('fixtures/sample.json').read_text(encoding='utf-8')",
                "    assert 'entries' in fixture_json",
                "    bytecode_pyc = Path('__pycache__/sample.pyc').read_text(encoding='latin-1')",
                "    assert 'code' not in bytecode_pyc",
                "    test_pyc = Path('tests/test_other.pyc').read_text(encoding='latin-1')",
                "    assert 'test' not in test_pyc",
                "    html = load_sources_html(env={})",
                "    assert 'Decision Model' in html",
                "    assert html.find('ref-box') == -1",
                "    built = Path('src/essay_ui/assets/sources.html').read_text(encoding='utf-8')",
                "    assert 'tab-sources' in built",
                "",
            )
        ),
        encoding="utf-8",
    )
    result = _run(str(tests), "--max-pins", "0")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert (
        result.stdout
        == "pins: 0 (getsource 0, docstring 0, source-string 0, test-of-test 0, filename-pin 0)\n"
    )
