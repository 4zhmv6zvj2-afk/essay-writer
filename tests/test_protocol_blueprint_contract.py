"""Contract checks for the formal workflow protocol blueprint and drift guard."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]
TOOL_PATH = ROOT / "tools" / "check_protocol_model.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("_essay_writer_check_protocol_model", TOOL_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_protocol_model_cli_passes() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "protocol model ok (" in proc.stdout
    assert "7 invariants, drift checks ok" in proc.stdout


def test_protocol_model_explores_rich_state_space_and_passes_invariants() -> None:
    checker = _load_checker()
    result = checker.check_protocol_model()
    assert result.violation_invariant is None, result.counterexample_trace
    assert result.states_explored > 100
    assert len(result.invariants_checked) == 7
    assert checker.check_drift(repo_root=ROOT) == []


def _copy_drift_inputs(tmp_path: Path) -> Path:
    for rel in (
        "docs/specs/workflow_protocol.tla",
        "src/essay_writer/engine/fsm_models.py",
        "src/essay_writer/mcp/transactions.py",
        "src/essay_writer/mcp/confirm_mw.py",
        "src/essay_writer/mcp/tx_fallback.py",
    ):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    return tmp_path


@pytest.mark.parametrize(
    ("target_rel", "old", "new", "expected_hint"),
    [
        (
            "docs/specs/workflow_protocol.tla",
            '    "COMPLETE"\n',
            "",
            "workflow_protocol.tla",
        ),
        (
            "docs/specs/workflow_protocol.tla",
            '    "restore_backup"\n',
            "",
            "workflow_protocol.tla",
        ),
        (
            "docs/specs/workflow_protocol.tla",
            '    ".pending-chat-fallback"\n',
            "",
            "workflow_protocol.tla",
        ),
        (
            "src/essay_writer/mcp/transactions.py",
            '    if kind == "restore_backup":\n',
            '    if kind == "rogue_tx":\n        return {}\n    if kind == "restore_backup":\n',
            "transactions.py",
        ),
        (
            "src/essay_writer/engine/fsm_models.py",
            '    COMPLETE = "COMPLETE"\n',
            '    COMPLETE = "COMPLETE"\n    ROGUE_PHASE = "ROGUE_PHASE"\n',
            "fsm_models.py",
        ),
    ],
)
def test_drift_check_catches_synthetic_mutations(
    tmp_path: Path,
    target_rel: str,
    old: str,
    new: str,
    expected_hint: str,
) -> None:
    checker = _load_checker()
    fake_root = _copy_drift_inputs(tmp_path / "repo")
    target = fake_root / target_rel
    original = target.read_text(encoding="utf-8")
    assert old in original
    target.write_text(original.replace(old, new, 1), encoding="utf-8")

    errors = checker.check_drift(repo_root=fake_root)
    assert errors
    assert any(expected_hint in err for err in errors)


def test_model_checker_reports_counterexample_for_faulty_transition() -> None:
    checker = _load_checker()

    def _inject_writer_verdict(state):
        yield (
            "InjectWriterVerdict",
            state._replace(
                ir_sha="r1",
                verdict_status="PASS",
                verdict_ir_sha="r1",
                verdict_actor="writer",
            ),
        )

    result = checker.check_protocol_model(extra_transitions=(_inject_writer_verdict,))
    assert result.violation_invariant == "WriterNeverSealsVerdict"
    assert result.counterexample_trace
    assert result.counterexample_trace[-1][0] == "InjectWriterVerdict"
