"""Load the two recorded practice runs under tests/fixtures/runs.

A run that stopped at a gate, or that is waiting for student feedback, is a
recorded run. refusal.txt and error.txt stay as the saved stop evidence.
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
_WORD_NAMES = {"annotation.docx", "download-list.docx"}
_URL_KEYS = ("url", "pdf_url", "oa_url")


def recording(name: str) -> Path:
    folder = RUNS / name
    saved = [path for path in folder.rglob("*") if path.is_file()] if folder.is_dir() else []
    if not saved:
        pytest.fail(
            f"No recorded run at {folder}. "
            "These files are written when the recorder is run. "
            "This check fails until those files are added."
        )
    return folder


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _dig_card(folder: Path) -> dict:
    matches = list(folder.rglob("dig-card.json"))
    assert len(matches) == 1
    return _read_json(matches[0])


def _lookup_hits(card: dict) -> list[dict]:
    hits: list[dict] = []
    for group in ("openalex", "consensus"):
        rows = card[group]["hits"]
        assert isinstance(rows, list) and rows
        hits.extend(rows)
    return hits


def _kept_paper(hit: dict, names: list[str]) -> str | None:
    """The fingerprint file for this look-up hit, when one was saved."""
    doi = hit.get("doi")
    if isinstance(doi, str) and doi.strip():
        token = doi.strip().lower().replace("/", "_")
        for name in names:
            if token in name.lower():
                return name
    folded = " ".join(str(hit.get(key) or "") for key in _URL_KEYS).lower().replace("/", "_")
    for name in names:
        stem = name.lower().removesuffix(".json")
        while stem.endswith(".pdf"):
            stem = stem.removesuffix(".pdf")
        if stem and stem in folded:
            return name
    return None


@pytest.mark.parametrize("brief", BRIEFS)
def test_word_files_open(brief: str) -> None:
    folder = recording(brief)
    found = sorted(folder.rglob("*.docx"))
    assert found
    for path in found:
        Document(path)
        relative = path.relative_to(folder).as_posix()
        assert path.name in _WORD_NAMES or "/output/reviews/" in relative


def test_okavango_stopped_at_the_internal_label_gate() -> None:
    folder = recording("okavango-brief-v1")
    refusal = _read_json(folder / "refusal.txt")
    assert refusal["ok"] is False
    assert refusal["refused"] == "house-jargon"
    assert refusal["reason"] == "That note uses an internal label. Say it in plain words."
    assert refusal["words"] == ["dig"]
    assert not (folder / "error.txt").exists()
    pointer = _read_json(folder / "Essay-writer/PHIL5001HK/sequences/1/tracking/stage.json")
    assert pointer["current"] == "4b"
    assert "4b" not in pointer["saved"]
    stage = _read_json(folder / "stages" / "4b.json")
    assert stage["exit_code"] == 0
    assert refusal["reason"] in stage["message"]
    assert not (folder / "stages" / "6.json").exists()


def test_synth_mark_is_waiting_for_student_feedback() -> None:
    folder = recording("synth-mark-brief-v1")
    assert (folder / "error.txt").read_text(encoding="utf-8") == "The stage did not advance.\n"
    assert not (folder / "refusal.txt").exists()
    pointer = _read_json(folder / "Essay-writer/SYN6004AA/sequences/1/tracking/stage.json")
    assert pointer["current"] == "7"
    assert pointer["waiting_stage"] == "7"
    assert "5" in pointer["saved"]
    note = (folder / "Essay-writer/SYN6004AA/sequences/1/tracking/5.md").read_text(encoding="utf-8")
    assert "\nStatus: final\n" in note
    assert not (folder / "stages" / "5.json").exists()
    stage = _read_json(folder / "stages" / "7.json")
    assert stage["exit_code"] == 0
    assert stage["stop_reason"] == "end_turn"


@pytest.mark.parametrize("brief", BRIEFS)
def test_kept_papers_have_a_fingerprint(brief: str) -> None:
    folder = recording(brief)
    sidecars = sorted((folder / "papers").glob("*.json"))
    assert sidecars
    for path in sidecars:
        card = _read_json(path)
        fingerprint = card.get("sha256")
        assert isinstance(fingerprint, str) and fingerprint.strip()
        assert isinstance(card.get("printed_pages"), list)


def test_the_lund_paper_uses_its_sidecar() -> None:
    folder = recording("okavango-brief-v1")
    sidecar = _read_json(
        folder / "papers" / "lup.lub.lu.se_student-papers_record_5470213_file_5474189.pdf.pdf.json"
    )
    assert sidecar["sha256"].startswith("55c9518b")
    assert sidecar["printed_pages"]
    row = next(
        item
        for item in _dig_card(folder)["pdf_files"]
        if str(item.get("locator", "")).endswith("5474189.pdf.pdf")
    )
    assert not row.get("doi")
    assert "sha256" not in row
    assert "fingerprint" not in row


def test_okavango_abstract_hits_are_loaded() -> None:
    folder = recording("okavango-brief-v1")
    rows = [
        item
        for item in _dig_card(folder)["abstract_files"]
        if "abstract-hit-" in str(item.get("locator", ""))
    ]
    assert len(rows) == 11
    for row in rows:
        text = (folder / str(row["locator"])).read_text(encoding="utf-8")
        assert text.strip()
        assert row["title"].strip()
        assert row["author"].strip()
        assert str(row["year"]).strip()
        assert not row.get("doi")


@pytest.mark.parametrize("brief", BRIEFS)
def test_lookup_hits_without_a_file_need_no_doi(brief: str) -> None:
    folder = recording(brief)
    hits = _lookup_hits(_dig_card(folder))
    names = [path.name for path in (folder / "papers").glob("*.json")]
    fileless = [hit for hit in hits if _kept_paper(hit, names) is None]
    assert fileless
    without_doi = [hit for hit in fileless if hit.get("doi") is None]
    assert without_doi
    for hit in without_doi:
        assert isinstance(hit["title"], str) and hit["title"].strip()
        authors = hit["authors"]
        assert isinstance(authors, list) and authors
        assert all(isinstance(name, str) and name.strip() for name in authors)
        assert isinstance(hit["year"], str) and hit["year"].strip()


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
def test_identity_check_passes(brief: str) -> None:
    folder = recording(brief)
    for path in folder.rglob("*.json"):
        data = _read_json(path)
        found: list[str] = []
        _identity_values(data, found)
        assert found == []
        if path.name == "pack.json":
            essay_id = data.get("essay_id")
            if isinstance(essay_id, str) and essay_id.strip():
                assert blocked_identity_keys(essay_id, data) == []


@pytest.mark.parametrize("brief", BRIEFS)
def test_run_log_is_present(brief: str) -> None:
    text = (recording(brief) / "run-log.txt").read_text(encoding="utf-8")
    assert "grok --version:" in text
    assert "cross-session memory:" in text
