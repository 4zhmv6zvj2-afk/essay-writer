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

REPO = Path(__file__).resolve().parents[3]
CAMP_CITE_DIR = REPO / "src" / "camp_cite"
STDLIB_MODULES = sys.stdlib_module_names


_ALLOWED_LAZY_DEPS: dict[str, frozenset[str]] = {
    "docx_io.py": frozenset({"docx", "lxml"}),
}


class _ImportScopeWalker(ast.NodeVisitor):
    def __init__(self) -> None:
        self._fn_depth = 0
        self.imports: list[tuple[int, str, bool]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._fn_depth += 1
        self.generic_visit(node)
        self._fn_depth -= 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._fn_depth += 1
        self.generic_visit(node)
        self._fn_depth -= 1

    def visit_Import(self, node: ast.Import) -> None:
        in_fn = self._fn_depth > 0
        for alias in node.names:
            self.imports.append((node.lineno, alias.name.split(".")[0], in_fn))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        in_fn = self._fn_depth > 0
        if node.level == 0 and node.module:
            self.imports.append((node.lineno, node.module.split(".")[0], in_fn))


def _imported_roots(path: Path) -> list[tuple[int, str, bool]]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    walker = _ImportScopeWalker()
    walker.visit(tree)
    return walker.imports


def test_camp_cite_ast_imports_only_stdlib_and_self() -> None:
    """Every module in src/camp_cite/ has zero essay_writer imports and zero module-top third-party imports.

    Function-body lazy ``docx``/``lxml`` imports are permitted exclusively in ``docx_io.py``.
    """
    py_files = sorted(CAMP_CITE_DIR.rglob("*.py"))
    assert py_files, "src/camp_cite/ must contain Python modules"

    essay_writer_leaks: list[str] = []
    third_party_leaks: list[str] = []
    for path in py_files:
        rel = path.relative_to(CAMP_CITE_DIR).as_posix()
        allowed_lazy = _ALLOWED_LAZY_DEPS.get(rel, frozenset())
        for lineno, root, in_fn in _imported_roots(path):
            if root == "essay_writer":
                essay_writer_leaks.append(f"{rel}:{lineno} -> {root}")
            elif root != "camp_cite" and root not in STDLIB_MODULES:
                if not (in_fn and root in allowed_lazy):
                    third_party_leaks.append(f"{rel}:{lineno} (in_fn={in_fn}) -> {root}")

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
        "apa = camp_cite.get_style('apa7')\n"
        "assert apa.metadata.style_id == 'apa7'\n"
        "assert camp_cite.get_style('apa 7th').metadata.style_id == 'apa7'\n"
        "apa_who = SourceCard(\n"
        "    source_id='W1',\n"
        "    source_type='report',\n"
        "    authors=(Contributor(literal='World Health Organization', is_organisation=True, organisation_abbreviation='WHO'),),\n"
        "    published_date=PartialDate(year=2020),\n"
        "    title='Global Health Report',\n"
        "    report_number='123',\n"
        "    publisher='World Health Organization',\n"
        "    url='https://who.int/report',\n"
        ")\n"
        "ac1 = CitationCluster('ao-1', 'parenthetical', (CitationItem('W1'),), 0)\n"
        "ac2 = CitationCluster('ao-2', 'parenthetical', (CitationItem('W1'),), 1)\n"
        "ac3 = CitationCluster('ao-3', 'parenthetical', (CitationItem('S1', Locator('page_range', '14', '16')),), 2)\n"
        "apa_plan = apa.plan_document((card_a, apa_who), (ac1, ac2, ac3))\n"
        "ar1 = apa.render_cluster(ac1, apa_plan)\n"
        "ar2 = apa.render_cluster(ac2, apa_plan)\n"
        "ar3 = apa.render_cluster(ac3, apa_plan)\n"
        "apa_bib = apa.render_bibliography(apa_plan)\n"
        "au = camp_cite.get_style('harvard_au')\n"
        "assert au.metadata.style_id == 'harvard_au'\n"
        "assert camp_cite.get_style('unsw_harvard').metadata.style_id == 'harvard_au'\n"
        "assert camp_cite.get_style('harvard').metadata.style_id == 'harvard_ctr'\n"
        "au_abs = SourceCard(\n"
        "    source_id='AU1',\n"
        "    source_type='report',\n"
        "    authors=(Contributor(literal='Australian Bureau of Statistics', is_organisation=True, organisation_abbreviation='ABS'),),\n"
        "    published_date=PartialDate(year=2005),\n"
        "    title='Year book Australia 2005',\n"
        "    report_number='Cat. no. 1301.0',\n"
        "    publisher='ABS',\n"
        "    publisher_place='Canberra',\n"
        ")\n"
        "auc1 = CitationCluster('auo-1', 'parenthetical', (CitationItem('AU1'),), 0)\n"
        "auc2 = CitationCluster('auo-2', 'parenthetical', (CitationItem('AU1'),), 1)\n"
        "au_plan = au.plan_document((card_a, au_abs), (auc1, auc2))\n"
        "aur1 = au.render_cluster(auc1, au_plan)\n"
        "aur2 = au.render_cluster(auc2, au_plan)\n"
        "au_bib = au.render_bibliography(au_plan)\n"
        "gen_h = camp_cite.generate((card_a, card_b), style_id='harvard_ctr')\n"
        "gen_a = camp_cite.generate((card_a, apa_who), style_id='apa7')\n"
        "gen_au = camp_cite.generate((card_a, au_abs), style_id='harvard_au')\n"
        "chk_h = camp_cite.check(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith, 2020a).',\n"
        "        references=gen_h.entries[0].text,\n"
        "    ),\n"
        "    style_id='harvard_ctr',\n"
        ")\n"
        "chk_a = camp_cite.check(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith, 2020).',\n"
        "        references=gen_a.entries[0].text,\n"
        "    ),\n"
        "    style_id='apa7',\n"
        ")\n"
        "chk_au = camp_cite.check(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith 2020).',\n"
        "        references=gen_au.entries[1].text,\n"
        "    ),\n"
        "    style_id='harvard_au',\n"
        ")\n"
        "conv_h2a = camp_cite.convert(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith and Jones, 2023).',\n"
        "        references=\"Smith, A. and Jones, B. (2023) 'Urban policy', Transport Policy, 12(3), pp. 14\\u201328. Available at: https://doi.org/10.1000/alpha\",\n"
        "    ),\n"
        "    target_style='apa7',\n"
        ")\n"
        "conv_a2h = camp_cite.convert(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith & Jones, 2023).',\n"
        "        references='Smith, A., & Jones, B. (2023). Urban policy. Transport Policy, 12(3), 14\\u201328. https://doi.org/10.1000/alpha',\n"
        "    ),\n"
        "    target_style='harvard_ctr',\n"
        ")\n"
        "conv_au2a = camp_cite.convert(\n"
        "    camp_cite.TextDraftInput(\n"
        "        body='Evidence shows progress (Smith & Jones 2023).',\n"
        "        references=\"Smith, JA & Jones, B 2023, 'Urban policy', Transport Policy, vol. 12, no. 3, pp. 14-28, DOI:10.1000/alpha.\",\n"
        "    ),\n"
        "    target_style='apa7',\n"
        ")\n"
        "all_17 = [\n"
        "    SourceCard(source_id=f'T{i}', source_type=st, authors=(Contributor(family='Lee', given='Sam'),),\n"
        "               published_date=PartialDate(year=2024, month=5, day=14), title=f'Sample {st.value} 2024',\n"
        "               legal_citation='c. 15' if st.value in ('legislation', 'case_law') else '',\n"
        "               container_title='X' if st.value == 'social_media' else ('Journal' if st.value == 'journal_article' else ''),\n"
        "               url='https://example.org/item')\n"
        "    for i, st in enumerate(camp_cite.SourceType, 1)\n"
        "]\n"
        "assert len(all_17) == 17\n"
        "gen17_apa = camp_cite.generate(all_17, style_id='apa7')\n"
        "gen17_ctr = camp_cite.generate(all_17, style_id='harvard_ctr')\n"
        "gen17_au = camp_cite.generate(all_17, style_id='harvard_au')\n"
        "assert len(gen17_apa.entries) == 17 and len(gen17_ctr.entries) == 17 and len(gen17_au.entries) == 17\n"
        "assert 'essay_writer' not in sys.modules\n"
        "assert 'docx' not in sys.modules\n"
        "assert 'lxml' not in sys.modules\n"
        "print(json.dumps({\n"
        "    'r1': r1.inline_text,\n"
        "    'r2': r2.inline_text,\n"
        "    'bib': [e.text for e in bib],\n"
        "    'italics': [[r.text for r in e.runs if r.italic] for e in bib],\n"
        "    'apa_r1': ar1.inline_text,\n"
        "    'apa_r2': ar2.inline_text,\n"
        "    'apa_r3': ar3.inline_text,\n"
        "    'apa_bib': [e.text for e in apa_bib],\n"
        "    'apa_italics': [[r.text for r in e.runs if r.italic] for e in apa_bib],\n"
        "    'au_r1': aur1.inline_text,\n"
        "    'au_r2': aur2.inline_text,\n"
        "    'au_bib': [e.text for e in au_bib],\n"
        "    'gen_h_name': gen_h.style_display_name,\n"
        "    'gen_a_name': gen_a.style_display_name,\n"
        "    'gen_au_name': gen_au.style_display_name,\n"
        "    'chk_h_verdict': chk_h.verdict,\n"
        "    'chk_a_verdict': chk_a.verdict,\n"
        "    'chk_au_verdict': chk_au.verdict,\n"
        "    'conv_h2a_verdict': conv_h2a.verdict,\n"
        "    'conv_h2a_text': conv_h2a.converted_text,\n"
        "    'conv_a2h_verdict': conv_a2h.verdict,\n"
        "    'conv_a2h_text': conv_a2h.converted_text,\n"
        "    'conv_au2a_verdict': conv_au2a.verdict,\n"
        "    'conv_au2a_text': conv_au2a.converted_text,\n"
        "}))\n"
    )

    from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        in {
            "PATH",
            "LANG",
            "LC_ALL",
            "TMPDIR",
            "TEMP",
            "TMP",
            "HOME",
            "SystemRoot",
            "SYSTEMROOT",
            "WINDIR",
        }
    }
    cli_path = os.environ.get("CAMP_CITE_CLI_PATH", "").strip() or str(locate_camp_cite_cli())
    clean_env["CAMP_CITE_CLI_PATH"] = cli_path
    if os.environ.get("CAMP_CITE_ALLOW_UNPINNED_CLI", "").strip():
        clean_env["CAMP_CITE_ALLOW_UNPINNED_CLI"] = os.environ["CAMP_CITE_ALLOW_UNPINNED_CLI"]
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
        encoding="utf-8",
        errors="replace",
        cwd=str(tmp_path),
        env=clean_env,
        check=False,
    )
    assert completed.returncode == 0, f"stderr:\n{completed.stderr}\nstdout:\n{completed.stdout}"
    payload = json.loads(completed.stdout)
    assert payload["r1"] == "(Smith, 2020a, p. 15)"
    assert payload["r2"] == "Smith (2020b)"
    assert payload["bib"] == [
        "Smith, A. (2020a) 'Alpha study', Journal of Policy, 12(3), pp. 14\u201328. Available at: https://doi.org/10.1000/alpha",
        "Smith, A. (2020b) Beta book. Penguin.",
    ]
    assert payload["italics"] == [["Journal of Policy"], ["Beta book"]]
    assert payload["apa_r1"] == "(World Health Organization [WHO], 2020)"
    assert payload["apa_r2"] == "(WHO, 2020)"
    assert payload["apa_r3"] == "(Smith, 2020, pp. 14\u201316)"
    assert payload["apa_bib"] == [
        "Smith, A. (2020). Alpha study. Journal of Policy, 12(3), 14\u201328. https://doi.org/10.1000/alpha",
        "World Health Organization. (2020). Global health report (Report No. 123). https://who.int/report",
    ]
    assert payload["apa_italics"] == [["Journal of Policy", "12"], ["Global health report"]]
    assert payload["gen_h_name"] == "Harvard (Cite Them Right, UK)"
    assert payload["gen_a_name"] == "APA 7th Edition"
    assert payload["gen_au_name"] == "Harvard (Australian / UNSW)"
    assert payload["au_r1"] == "(Australian Bureau of Statistics 2005)"
    assert payload["au_r2"] == "(ABS 2005)"
    assert payload["chk_h_verdict"] == "ready"
    assert payload["chk_a_verdict"] == "ready"
    assert payload["chk_au_verdict"] == "ready"
    assert payload["conv_h2a_verdict"] == "ready"
    assert "(Smith & Jones, 2023)" in payload["conv_h2a_text"]
    assert "https://doi.org/10.1000/alpha" in payload["conv_h2a_text"]
    assert payload["conv_a2h_verdict"] == "ready"
    assert "(Smith and Jones, 2023)" in payload["conv_a2h_text"]
    assert "Available at: https://doi.org/10.1000/alpha" in payload["conv_a2h_text"]
    assert payload["conv_au2a_verdict"] == "ready"
    assert "(Smith & Jones, 2023)" in payload["conv_au2a_text"]
    assert "Smith, J. A., & Jones, B." in payload["conv_au2a_text"]
