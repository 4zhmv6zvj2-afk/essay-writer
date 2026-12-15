"""Isolation and standalone copy-out guarantees for src/camp_cite/."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[2]
CAMP_CITE_DIR = REPO / "src" / "camp_cite"
STDLIB_MODULES = sys.stdlib_module_names


def _imported_roots(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    roots: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.append((node.lineno, alias.name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                roots.append((node.lineno, node.module.split(".")[0]))
    return roots


def test_camp_cite_ast_imports_only_stdlib_and_self() -> None:
    """Every module in src/camp_cite/ imports only Python stdlib and camp_cite (zero essay_writer)."""
    py_files = sorted(CAMP_CITE_DIR.rglob("*.py"))
    assert py_files, "src/camp_cite/ must contain Python modules"

    essay_writer_leaks: list[str] = []
    third_party_leaks: list[str] = []
    for path in py_files:
        rel = path.relative_to(CAMP_CITE_DIR).as_posix()
        for lineno, root in _imported_roots(path):
            if root == "essay_writer":
                essay_writer_leaks.append(f"{rel}:{lineno} -> {root}")
            elif root != "camp_cite" and root not in STDLIB_MODULES:
                third_party_leaks.append(f"{rel}:{lineno} -> {root}")

    assert essay_writer_leaks == [], f"camp_cite imports essay_writer: {essay_writer_leaks}"
    assert third_party_leaks == [], f"camp_cite imports non-stdlib: {third_party_leaks}"


def test_camp_cite_style_json_matches_essay_writer_runtime() -> None:
    """Bundled styles/harvard_ctr/style.json stays byte-consistent with cite-them-right.json."""
    bundled = CAMP_CITE_DIR / "styles" / "harvard_ctr" / "style.json"
    runtime = REPO / "src" / "essay_writer" / "runtime" / "cite-them-right.json"
    assert bundled.is_file()
    assert json.loads(bundled.read_text(encoding="utf-8")) == json.loads(
        runtime.read_text(encoding="utf-8")
    )


def test_copy_out_solo_isolation_subprocess(tmp_path: Path) -> None:
    """Copying src/camp_cite/ to an isolated directory works with essay_writer blocked."""
    solo_root = tmp_path / "solo_pkg_root"
    solo_root.mkdir()
    shutil.copytree(CAMP_CITE_DIR, solo_root / "camp_cite")

    script = (
        "import importlib.abc, json, pathlib, sys\n"
        "class _BlockEssayWriter(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'essay_writer' or fullname.startswith('essay_writer.'):\n"
        "            raise ImportError(f'blocked: {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _BlockEssayWriter())\n"
        "import camp_cite\n"
        f"solo_root_path = pathlib.Path({str(solo_root.resolve())!r})\n"
        "assert pathlib.Path(camp_cite.__file__).resolve().is_relative_to(solo_root_path), camp_cite.__file__\n"
        "from camp_cite.model import (\n"
        "    CitationCluster, CitationItem, Contributor, Locator, PartialDate, SourceCard,\n"
        ")\n"
        "style = camp_cite.get_style('harvard_ctr')\n"
        "assert style.metadata.style_id == 'harvard_ctr'\n"
        "assert camp_cite.get_style('harvard').metadata.style_id == 'harvard_ctr'\n"
        "assert camp_cite.get_style('cite_them_right').metadata.style_id == 'harvard_ctr'\n"
        "card_a = SourceCard(\n"
        "    source_id='S1',\n"
        "    source_type='journal_article',\n"
        "    authors=(Contributor(family='Smith', given='Ada'),),\n"
        "    published_date=PartialDate(year=2020),\n"
        "    title='Alpha study',\n"
        "    container_title='Journal of Policy',\n"
        "    volume='12',\n"
        "    issue='3',\n"
        "    pages='14-28',\n"
        "    doi='10.1000/alpha',\n"
        ")\n"
        "card_b = SourceCard(\n"
        "    source_id='S2',\n"
        "    source_type='book',\n"
        "    authors=(Contributor(family='Smith', given='Ada'),),\n"
        "    published_date=PartialDate(year=2020),\n"
        "    title='Beta book',\n"
        "    publisher_place='London',\n"
        "    publisher='Penguin',\n"
        ")\n"
        "c1 = CitationCluster('occ-1', 'parenthetical', (CitationItem('S1', Locator('page', '15')),), 0)\n"
        "c2 = CitationCluster('occ-2', 'narrative', (CitationItem('S2'),), 1)\n"
        "plan = style.plan_document((card_a, card_b), (c1, c2))\n"
        "r1 = style.render_cluster(c1, plan)\n"
        "r2 = style.render_cluster(c2, plan)\n"
        "bib = style.render_bibliography(plan)\n"
        "assert 'essay_writer' not in sys.modules\n"
        "print(json.dumps({\n"
        "    'r1': r1.inline_text,\n"
        "    'r2': r2.inline_text,\n"
        "    'bib': [e.text for e in bib],\n"
        "    'italics': [[r.text for r in e.runs if r.italic] for e in bib],\n"
        "}))\n"
    )

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "HOME"}
    }
    clean_env["PYTHONPATH"] = str(solo_root)
    clean_env["PYTHONUTF8"] = "1"

    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            f"import sys; sys.path.insert(0, {str(solo_root)!r})\n{script}",
        ],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
        check=False,
    )
    assert completed.returncode == 0, f"stderr:\n{completed.stderr}\nstdout:\n{completed.stdout}"
    payload = json.loads(completed.stdout)
    assert payload["r1"] == "(Smith, 2020a, p. 15)"
    assert payload["r2"] == "Smith (2020b)"
    assert payload["bib"] == [
        "Smith, A. (2020a) 'Alpha study', Journal of Policy, 12(3), pp. 14-28. Available at: doi:10.1000/alpha.",
        "Smith, A. (2020b) Beta book. London: Penguin.",
    ]
    assert payload["italics"] == [["Journal of Policy"], ["Beta book"]]
