from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "release_acceptance.py"


def _load_release_acceptance():
    spec = importlib.util.spec_from_file_location("release_acceptance_probe_mod", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_open_sequence_uses_essay_id_and_probe_main_passes(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = str(ROOT / "src")
    existing = os.environ.get("PYTHONPATH", "")
    pythonpath = f"{src}{os.pathsep}{existing}" if existing else src
    monkeypatch.setenv("PYTHONPATH", pythonpath)

    acceptance = _load_release_acceptance()
    seq = acceptance.open_sequence()
    assert seq == "MOD1004AA-1"

    fixtures = ROOT / "tests" / "fixtures" / "state" / "0.9.19"
    rc = acceptance.probe_main("1.2.3", fixtures, workspace / "probe")
    assert rc == 0
