"""Upgrade compatibility checks against frozen compatibility essay fixtures."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from helpers import setup_workspace

from essay_writer.domain.ir import SCHEMA_VERSION
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
from essay_writer.workspace.paths import sequence_dir
from essay_writer.workspace.sequence_handoff import essay_handoff

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "compat" / "v0_20_5"
MODULE = "CMP7001"
ESSAY_ID = "CMP7001-1"


def _tree_sha256(root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            digests[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def _copy_fixture_essay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    ws_root = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    target = sequence_dir(MODULE, 1)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURE_DIR / "sequence.db", target / "sequence.db")
    sources_dst = target / "sources"
    sources_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURE_DIR / "sources" / "smith-2024.pdf", sources_dst / "smith-2024.pdf")
    return ws_root, target


def _structured_ok(result: Any) -> dict[str, Any]:
    assert result.is_error is False, result.content
    payload = result.structured_content
    assert isinstance(payload, dict)
    assert payload.get("ok") is True, payload
    return payload


@pytest.fixture(scope="module", autouse=True)
def _verify_frozen_fixtures_unchanged() -> Iterator[None]:
    before = _tree_sha256(FIXTURE_DIR)
    assert set(before) == {"handoff.zip", "sequence.db", "sources/smith-2024.pdf"}
    yield
    after = _tree_sha256(FIXTURE_DIR)
    assert after == before


def test_frozen_v0205_fixture_invariants() -> None:
    db_path = FIXTURE_DIR / "sequence.db"
    sidecars = [p.name for p in FIXTURE_DIR.glob("sequence.db*") if p.name != "sequence.db"]
    assert sidecars == []

    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    finally:
        conn.close()
    assert str(journal_mode).lower() == "delete"
    assert row is not None and int(row[0]) == SCHEMA_VERSION

    with zipfile.ZipFile(FIXTURE_DIR / "handoff.zip") as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "sequence/sequence.db", "sequence/sources/smith-2024.pdf"} <= names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["format"] == "essay-writer-sequence-handoff"
        assert manifest["package_version"] == FIXTURE_DIR.name.removeprefix("v").replace("_", ".")
        assert manifest["essay_id"] == ESSAY_ID
        assert manifest["module"] == MODULE
        for entry in manifest["files"]:
            blob = zf.read(entry["arcname"])
            assert len(blob) == entry["bytes"]
            assert hashlib.sha256(blob).hexdigest() == entry["sha256"]


def test_readonly_open_project_discovery_and_ui_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_fixture_essay(tmp_path, monkeypatch)

    ro_store = SequenceStore.open_readonly(ESSAY_ID)
    assert ro_store.get_meta("schema_version") == str(SCHEMA_VERSION)
    contract = ro_store.load_contract()
    evidence = ro_store.load_evidence()
    graph = ro_store.load_claim_graph()
    manuscript = ro_store.load_latest_manuscript()
    verdict = ro_store.load_latest_review_verdict()

    assert contract is not None
    assert contract.question.startswith("How do lease-based caches")
    assert evidence is not None
    assert [rec.source_id for rec in evidence.records] == ["S1"]
    assert evidence.records[0].authors == ("Smith, A.",)
    assert graph is not None
    assert len(graph.nodes) == 3
    assert manuscript is not None
    assert [sec.heading for sec in manuscript.sections] == [
        "Introduction",
        "Analysis",
        "Conclusion",
    ]
    assert verdict is not None
    assert verdict.passed is True
    assert verdict.ir_sha256 == manuscript.ir_sha256
    assert ro_store.is_draft_approved_for_compile() is False
    assert ro_store.is_compiled_for(manuscript.ir_sha256) is False

    listed = _structured_ok(dispatch_writer_tool("essay_project", {"action": "list"}))
    project_ids = [item["essay_id"] for item in listed["data"]["projects"]]
    assert ESSAY_ID in project_ids

    resumed = _structured_ok(
        dispatch_writer_tool("essay_project", {"action": "resume", "essay_id": ESSAY_ID})
    )
    assert resumed["essay_id"] == ESSAY_ID
    assert resumed["phase"] == "VERIFY_AND_REVISE"

    sources_state = _structured_ok(
        dispatch_writer_tool("essay_ui_sources_state", {"essay_id": ESSAY_ID})
    )
    assert sources_state["essay_id"] == ESSAY_ID

    draft_state = _structured_ok(
        dispatch_writer_tool("essay_ui_draft_state", {"essay_id": ESSAY_ID})
    )
    assert draft_state["essay_id"] == ESSAY_ID
    assert draft_state["data"]["draft_version"] == manuscript.ir_sha256


def test_handoff_import_into_fresh_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path / "import_target", monkeypatch, isolate_home=True)
    archive_copy = tmp_path / "handoff.zip"
    shutil.copy2(FIXTURE_DIR / "handoff.zip", archive_copy)

    refused_step = essay_handoff("import", step="apply", archive_path=str(archive_copy))
    assert refused_step["ok"] is False

    preview = essay_handoff("import", step="preview", archive_path=str(archive_copy))
    assert preview["ok"] is True, preview
    assert preview["source_essay_id"] == ESSAY_ID
    assert preview["target_essay_id"] == ESSAY_ID

    saved = essay_handoff("import", step="save", archive_path=str(archive_copy))
    assert saved["ok"] is True, saved
    assert saved["essay_id"] == ESSAY_ID

    ro_store = SequenceStore.open_readonly(ESSAY_ID)
    assert ro_store.load_contract() is not None
    evidence = ro_store.load_evidence()
    assert evidence is not None and [r.source_id for r in evidence.records] == ["S1"]
    assert ro_store.load_latest_manuscript() is not None
    # Import strips approval/plan/writing-sheet meta keys by design so imported DBs cannot forge state.
    assert ro_store.is_plan_approved() is False
    assert ro_store.is_draft_approved_for_compile() is False
    assert ro_store.get_writing_sheet_status() == "pending"
    assert (sequence_dir(MODULE, 1) / "sources" / "smith-2024.pdf").is_file()


def test_preview_approve_chat_fallback_and_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws_root, folder = _copy_fixture_essay(tmp_path, monkeypatch)

    preview = _structured_ok(
        dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": ESSAY_ID})
    )
    assert preview["data"]["review_passed"] is True
    assert preview["data"]["student_approved"] is False
    assert preview["data"]["compiled"] is False
    assert preview["data"]["ready"] is False
    assert preview["data"]["blockers"] == []

    staged = _structured_ok(
        dispatch_writer_tool(
            "essay_compile",
            {"action": "approve_draft", "essay_id": ESSAY_ID, "stage_preview": True},
        )
    )
    assert staged["data"]["staged"] is True
    assert staged["data"]["confirmation"]["mode"] == "chat_fallback"
    tx_id = staged["data"]["tx_id"]

    confirmed = _structured_ok(
        dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": ESSAY_ID, "tx_id": tx_id},
        )
    )
    assert confirmed["essay_id"] == ESSAY_ID
    assert SequenceStore.open_readonly(ESSAY_ID).is_draft_approved_for_compile() is True

    compiled = _structured_ok(
        dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": ESSAY_ID})
    )
    assert compiled["essay_id"] == ESSAY_ID

    final_docx = folder / f"{MODULE}-final.docx"
    findings_docx = folder / f"{MODULE}-findings.docx"
    provenance_json = folder / f"{MODULE}-provenance.json"
    evidence_map_html = folder / f"{MODULE}-evidence-map.html"

    for artifact in (final_docx, findings_docx, provenance_json, evidence_map_html):
        assert artifact.is_file(), f"Missing deliverable: {artifact}"
        assert artifact.stat().st_size > 0

    doc = open_docx_safe(final_docx)
    body = "\n".join(paragraph_text(p) for p in doc.paragraphs if paragraph_text(p).strip())
    assert "Distributed Cache Consistency in Practice" in body
    assert "lease-based invalidation" in body.lower()

    prov = json.loads(provenance_json.read_text(encoding="utf-8"))
    assert prov["sequence_id"] == ESSAY_ID
    assert prov["schema_version"] == SCHEMA_VERSION
    assert prov["ir_sha256"] == preview["data"]["ir_sha256"]

    html = evidence_map_html.read_text(encoding="utf-8")
    assert "<html" in html.lower()
    assert "S1" in html


def test_clone_rolls_forward_without_mutating_v1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws_root, v1_folder = _copy_fixture_essay(tmp_path, monkeypatch)
    v1_db = v1_folder / "sequence.db"
    v1_manuscript_before = SequenceStore.open_readonly(ESSAY_ID).load_latest_manuscript()
    v1_non_db_before = {
        p.relative_to(v1_folder).as_posix(): p.read_bytes()
        for p in sorted(v1_folder.rglob("*"))
        if p.is_file() and p.name != "sequence.db" and not p.name.endswith(".lock")
    }

    cloned = _structured_ok(
        dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": MODULE, "parent": ESSAY_ID},
        )
    )
    assert cloned["essay_id"] == f"{MODULE}-2"

    v2_store = SequenceStore.open_readonly(f"{MODULE}-2")
    assert v2_store.get_meta("schema_version") == str(SCHEMA_VERSION)
    assert v2_store.load_contract() is not None
    v2_evidence = v2_store.load_evidence()
    assert v2_evidence is not None and [r.source_id for r in v2_evidence.records] == ["S1"]

    v1_ro = SequenceStore.open_readonly(ESSAY_ID)
    assert v1_ro.is_version_archived() is True
    assert v1_ro.version_archived_info()["reason"] == "superseded"
    assert v1_ro.load_latest_manuscript() == v1_manuscript_before
    v1_non_db_after = {
        p.relative_to(v1_folder).as_posix(): p.read_bytes()
        for p in sorted(v1_folder.rglob("*"))
        if p.is_file() and p.name != "sequence.db" and not p.name.endswith(".lock")
    }
    assert v1_non_db_after == v1_non_db_before

    v1_bytes_frozen = v1_db.read_bytes()
    cloned_again = _structured_ok(
        dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": MODULE, "parent": ESSAY_ID},
        )
    )
    assert cloned_again["essay_id"] == f"{MODULE}-3"
    assert v1_db.read_bytes() == v1_bytes_frozen
