"""Tests for atomic draft.json + .docx saving in `essay_writer.word.word`."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from helpers import recorded_marker_draft

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.word import word
from essay_writer.word.docx_primitives import EmptyFooter
from essay_writer.word.word import (
    commit_draft_word_pair,
    render_word,
    save_draft_word_pair,
)
from essay_writer.workspace.known_paths import RepoSaveRefused, repo_root

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"

_SPEC = importlib.util.spec_from_file_location("pair_report", ROOT / "tools" / "citation_report.py")
assert _SPEC is not None and _SPEC.loader is not None
citation_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(citation_report)

_OK_REF = re.compile(r"^(.+) \((\d{4})\) '([^']+)'(.*)$")


def _module_name(brief: str) -> str:
    base = RUNS / brief / "Essay-writer"
    names = sorted(p.name for p in base.iterdir() if (p / "brief.md").is_file())
    assert len(names) == 1
    return names[0]


def _parse_ok_sources() -> list[dict[str, Any]]:
    path = RUNS / "okavango-brief-v1/Essay-writer/PHIL5001HK/versions/1/tracking/9.md"
    ref_text = (
        path.read_text("utf-8").rsplit("## Final look\n\n", 1)[1].split("\nReferences\n", 1)[1]
    )
    sources: list[dict[str, Any]] = []
    for idx, raw in enumerate(ln.strip() for ln in ref_text.splitlines() if ln.strip()):
        m = _OK_REF.match(raw)
        assert m is not None, raw
        author, year, title, tail = m.groups()
        row: Any = {
            "short_id": f"S{idx + 1}",
            "author": author.strip(),
            "year": year,
            "title": title,
        }
        if doi := re.search(r"Available at:\s*doi:(\S+?)\.?\s*$", tail):
            row["doi"] = doi.group(1).rstrip(".")
        row["source_id"] = f"doi:{row['doi']}" if row.get("doi") else title
        pre = tail.split("Available at:", 1)[0].strip().strip(",. ")
        if italic := re.search(r"\*([^*]+)\*", pre):
            row["container"] = italic.group(1).strip()
            tail_str = pre[italic.end() :].strip(",. ")
            if vol := re.match(r"^(\d+)(?:\(([^)]+)\))?(?:,\s*(.*))?$", tail_str):
                row["volume"] = vol.group(1)
                if vol.group(2):
                    row["issue"] = vol.group(2)
                rest = (vol.group(3) or "").strip()
                if rest.startswith(("pp.", "p.")):
                    row["pages"] = re.sub(r"^pp?\.\s*", "", rest)
                elif rest:
                    row["article_number"] = rest
        sources.append(row)
    return sources


def _synth_sources() -> list[dict[str, Any]]:
    path = RUNS / "synth-mark-brief-v1/Essay-writer/SYN6004AA/versions/1/citation-list.json"
    return [dict(e) for e in json.loads(path.read_text("utf-8"))["entries"]]


def _recorded_inputs(
    workspace: Path, brief: str
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    for name in ("Essay-writer", "uploads"):
        shutil.copytree(RUNS / brief / name, workspace / name, dirs_exist_ok=True)
    mod = _module_name(brief)
    req = dict(assignment_requirements(f"{mod}-1"))
    lines = (RUNS / brief / "Essay-writer" / mod / "brief.md").read_text("utf-8").splitlines()
    mod_line = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("Module:")), mod)
    req["module"] = mod_line
    draft = dict(recorded_marker_draft(brief))
    if brief == "okavango-brief-v1":
        return draft, _parse_ok_sources(), req
    draft["title"] = str(req.get("question") or mod)
    return draft, _synth_sources(), req


@pytest.fixture
def frozen_zip_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        zipfile,
        "time",
        SimpleNamespace(
            time=lambda: 1_700_000_000.0,
            localtime=time.localtime,
            gmtime=time.gmtime,
        ),
    )


def _small() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    draft = {"title": "T", "sections": [{"heading": "B", "paragraphs": ["See [@S1]."]}]}
    return draft, _synth_sources(), {"module": "SYN6004AA"}


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("brief", ("okavango-brief-v1", "synth-mark-brief-v1"))
def test_save_writes_both_files_for_recorded_brief(
    workspace: Path, frozen_zip_clock: None, brief: str
) -> None:
    draft, sources, req = _recorded_inputs(workspace, brief)
    mod = _module_name(brief)
    essay_id = f"{mod}-1"
    sentinel = "Sentinel Student Name"
    req = {
        **req,
        "student_name": sentinel,
        "title_page": {**(req.get("title_page") or {}), "name": "required"},
    }
    before = _tree(workspace)

    data = save_draft_word_pair(essay_id, draft, sources, req)

    folder = workspace / "Essay-writer" / mod / "versions" / "1"
    docx = folder / "output" / f"{essay_id}.docx"
    draft_file = folder / "draft.json"
    assert data == docx.read_bytes() == render_word(draft, sources, req)
    assert json.loads(draft_file.read_text("utf-8")) == draft

    after = _tree(workspace)
    expected_new = {
        draft_file.relative_to(workspace).as_posix(),
        docx.relative_to(workspace).as_posix(),
    }
    assert set(after) - set(before) == expected_new
    for rel, content in before.items():
        assert after[rel] == content

    report = citation_report.render(docx)
    assert "opened\tyes" in report
    assert not any(ln.startswith("misses\t") for ln in report.splitlines())
    assert "citation-without-entry\tnone" in report
    assert "entry-without-citation\tnone" in report

    m = re.search(r"Word count:\s*(\d+)", "\n".join(p.text for p in Document(docx).paragraphs))
    assert m is not None
    counted = int(m.group(1))
    assert req["word_band"]["min"] <= counted <= req["word_band"]["max"]

    with zipfile.ZipFile(docx) as zf:
        for name in zf.namelist():
            assert sentinel.encode("utf-8") not in zf.read(name)
    assert sentinel not in draft_file.read_text("utf-8")


def test_commit_writes_pair_and_overwrites_existing(tmp_path: Path, frozen_zip_clock: None) -> None:
    draft, sources, req = _small()
    draft_path = tmp_path / "draft.json"
    word_path = tmp_path / "out.docx"
    draft_path.write_bytes(b'{"old": true}')
    word_path.write_bytes(b"stale-docx")

    data = commit_draft_word_pair(draft_path, word_path, draft, sources, req)

    assert data == word_path.read_bytes() == render_word(draft, sources, req)
    assert json.loads(draft_path.read_text("utf-8")) == draft


@pytest.mark.parametrize("existing", (True, False))
def test_second_replace_failure_restores_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    draft, sources, req = _small()
    draft_path = tmp_path / "draft.json"
    word_path = tmp_path / "out.docx"
    if existing:
        draft_path.write_bytes(b'{"old": 1}')
        word_path.write_bytes(b"old-docx")
    before = _tree(tmp_path)

    real_replace = word.replace_bytes
    calls = 0

    def fake_replace(path: Path, data: bytes, *, host_config: bool = False) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk full")
        real_replace(path, data, host_config=host_config)

    monkeypatch.setattr(word, "replace_bytes", fake_replace)
    with pytest.raises(OSError, match="disk full"):
        commit_draft_word_pair(draft_path, word_path, draft, sources, req)

    assert _tree(tmp_path) == before


@pytest.mark.parametrize("existing", (True, False))
def test_render_value_error_leaves_pair_unchanged(tmp_path: Path, existing: bool) -> None:
    draft, sources, req = _small()
    draft_path = tmp_path / "draft.json"
    word_path = tmp_path / "out.docx"
    if existing:
        draft_path.write_bytes(b'{"old": 1}')
        word_path.write_bytes(b"old-docx")
    before = _tree(tmp_path)

    bad_draft = {"title": "T", "sections": [{"heading": "B", "paragraphs": ["See [@S99]."]}]}
    with pytest.raises(ValueError):
        commit_draft_word_pair(draft_path, word_path, bad_draft, sources, req)
    assert _tree(tmp_path) == before

    shared = [sources[0], {**sources[1], "source_id": sources[0]["source_id"]}]
    with pytest.raises(ValueError):
        commit_draft_word_pair(draft_path, word_path, draft, shared, req)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("existing", (True, False))
def test_empty_footer_leaves_pair_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    draft, sources, req = _small()
    draft_path = tmp_path / "draft.json"
    word_path = tmp_path / "out.docx"
    if existing:
        draft_path.write_bytes(b'{"old": 1}')
        word_path.write_bytes(b"old-docx")
    before = _tree(tmp_path)

    monkeypatch.setattr(word, "_footer_has_page", lambda document: False)
    with pytest.raises(EmptyFooter):
        commit_draft_word_pair(draft_path, word_path, draft, sources, req)

    assert _tree(tmp_path) == before


def test_missing_parent_writes_nothing(tmp_path: Path) -> None:
    draft, sources, req = _small()
    draft_path = tmp_path / "draft.json"
    word_path = tmp_path / "missing" / "out.docx"

    with pytest.raises(FileNotFoundError):
        commit_draft_word_pair(draft_path, word_path, draft, sources, req)

    assert not draft_path.exists()
    assert not (tmp_path / "missing").exists()


def test_checkout_destination_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    draft, sources, req = _small()
    inside = repo_root() / "tests" / "_pair_refused"
    assert not inside.exists()

    draft_out = tmp_path / "draft.json"
    word_out = tmp_path / "out.docx"

    with pytest.raises(RepoSaveRefused):
        commit_draft_word_pair(inside / "draft.json", word_out, draft, sources, req)
    assert not inside.exists()
    assert not word_out.exists()

    with pytest.raises(RepoSaveRefused):
        commit_draft_word_pair(draft_out, inside / "out.docx", draft, sources, req)
    assert not inside.exists()
    assert not draft_out.exists()

    monkeypatch.setattr(word, "work_dir", lambda essay_id: inside)
    with pytest.raises(RepoSaveRefused):
        save_draft_word_pair("SYN6004AA-1", draft, sources, req)
    assert not inside.exists()


def test_save_needs_work_dir_but_creates_output(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, frozen_zip_clock: None
) -> None:
    draft, sources, req = _small()
    work = workspace / "w"
    monkeypatch.setattr(word, "work_dir", lambda essay_id: work)

    with pytest.raises(FileNotFoundError):
        save_draft_word_pair("SYN6004AA-1", draft, sources, req)
    assert not work.exists()

    work.mkdir()
    data = save_draft_word_pair("SYN6004AA-1", draft, sources, req)

    tree = _tree(work)
    assert set(tree) == {"draft.json", "output/SYN6004AA-1.docx"}
    assert tree["output/SYN6004AA-1.docx"] == data
    assert json.loads(tree["draft.json"].decode("utf-8")) == draft
