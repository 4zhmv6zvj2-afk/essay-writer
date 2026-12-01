"""Load the recordings tools/record_run.py writes under tests/fixtures/runs.

There are no recordings until that script has been run on the grok host.
These checks fail while the folders are missing. They do not skip.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from docx import Document

from essay_writer.diary import blocked_identity_keys
from essay_writer.programme import STUDENT_KEYS

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")
_SOURCE_KEYS = ("doi", "author", "authors", "year")


def recording(brief: str) -> Path:
    folder = RUNS / brief
    files = [path for path in folder.rglob("*") if path.is_file()] if folder.is_dir() else []
    if not files:
        pytest.fail(
            f"No recorded run at tests/fixtures/runs/{brief}. "
            "tools/record_run.py writes it when it is run on the grok host. "
            "This check fails until those files are added.",
            pytrace=False,
        )
    return folder


def _collect(node: object, found: list[dict]) -> None:
    if isinstance(node, dict):
        if _is_source(node):
            found.append(node)
        for value in node.values():
            _collect(value, found)
        return
    if isinstance(node, list):
        for item in node:
            _collect(item, found)


def _is_source(node: dict) -> bool:
    if "printed_pages" in node and "sha256" in node:
        return True
    title = node.get("title")
    if not isinstance(title, str) or not title.strip():
        return False
    return any(key in node for key in _SOURCE_KEYS)


def _sources(folder: Path) -> list[dict]:
    found: list[dict] = []
    for path in folder.rglob("*.json"):
        _collect(json.loads(path.read_text(encoding="utf-8")), found)
    return found


def _identity_values(node: object, found: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in STUDENT_KEYS or key == "registration_number":
                if value not in (None, "", False):
                    found.append(key)
            else:
                _identity_values(value, found)
        return
    if isinstance(node, list):
        for item in node:
            _identity_values(item, found)


@pytest.mark.parametrize("brief", BRIEFS)
def test_word_files_open(brief):
    folder = recording(brief)
    documents = [path for path in folder.rglob("*.docx") if path.is_file()]
    if not documents and not (folder / "refusal.txt").is_file():
        pytest.fail(f"{brief} has no Word file and no saved refusal.", pytrace=False)
    for path in documents:
        Document(str(path))


@pytest.mark.parametrize("brief", BRIEFS)
def test_each_source_has_a_doi_or_a_fingerprint(brief):
    folder = recording(brief)
    sources = _sources(folder)
    if not sources and not (folder / "refusal.txt").is_file():
        pytest.fail(f"{brief} has no saved source and no saved refusal.", pytrace=False)
    for source in sources:
        doi = source.get("doi")
        fingerprint = source.get("sha256") or source.get("fingerprint")
        has_doi = isinstance(doi, str) and bool(doi.strip())
        has_fingerprint = isinstance(fingerprint, str) and bool(fingerprint.strip())
        assert has_doi or has_fingerprint


@pytest.mark.parametrize("brief", BRIEFS)
def test_identity_check_passes(brief):
    folder = recording(brief)
    for path in folder.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        found: list[str] = []
        _identity_values(data, found)
        assert found == []
        if path.name == "pack.json" and isinstance(data, dict):
            essay_id = data.get("essay_id")
            if isinstance(essay_id, str) and essay_id.strip():
                assert blocked_identity_keys(essay_id, data) == []


@pytest.mark.parametrize("brief", BRIEFS)
def test_run_log_is_present(brief):
    folder = recording(brief)
    log = folder / "run-log.txt"
    if not log.is_file():
        pytest.fail(f"{brief} has no run log.", pytrace=False)
    text = log.read_text(encoding="utf-8")
    assert "grok --version:" in text
    assert "cross-session memory:" in text
