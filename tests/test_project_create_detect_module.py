"""Tests for brief-based module detection and minting in ``essay_project(action="create")``."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from docx import Document
from helpers import setup_workspace, write_standard_pdf

from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    ESSAY_ID,
    MAX_UPLOAD_FILE_BYTES,
    essay_dir,
    essay_id_error,
    sequence_numbers,
)


def _write_docx(
    path: Path, paragraphs: list[str], *, table_rows: list[list[str]] | None = None
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for line in paragraphs:
        doc.add_paragraph(line)
    if table_rows:
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, cell_text in enumerate(row):
                tbl.cell(r_idx, c_idx).text = cell_text
    doc.save(str(path))
    return path


def _archive_module_folder(module: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ARCHIVED_NAME).write_text('{"archived": true}\n', encoding="utf-8")


def test_explicit_module_create_backward_compatible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    first = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB7010"})
    assert first.is_error is False
    payload1 = first.structured_content
    assert payload1 is not None
    assert payload1["essay_id"] == "URB7010-1"
    assert payload1["data"]["essay_id"] == "URB7010-1"
    assert payload1["data"]["module"] == "URB7010"
    assert payload1["data"]["module_source"] == "explicit"

    second = dispatch_writer_tool(
        "essay_project", {"action": "create", "module": "URB7010", "number": 3}
    )
    assert second.is_error is False
    payload2 = second.structured_content
    assert payload2 is not None
    assert payload2["essay_id"] == "URB7010-3"
    assert payload2["data"]["module"] == "URB7010"
    assert payload2["data"]["module_source"] == "explicit"

    missing = dispatch_writer_tool("essay_project", {"action": "create"})
    assert missing.is_error is True
    assert missing.structured_content is not None
    assert missing.structured_content["error_code"] == "invalid-input"
    assert "module code" in missing.structured_content["summary"].lower()

    invalid = dispatch_writer_tool("essay_project", {"action": "create", "module": "bad-id"})
    assert invalid.is_error is True
    assert invalid.structured_content is not None
    assert invalid.structured_content["error_code"] == "invalid-input"

    _archive_module_folder("ARC7001")
    explicit_archived = dispatch_writer_tool(
        "essay_project", {"action": "create", "module": "ARC7001"}
    )
    assert explicit_archived.is_error is True
    assert explicit_archived.structured_content is not None
    assert explicit_archived.structured_content["error_code"] == "invalid-input"
    assert "archived" in explicit_archived.structured_content["summary"].lower()


def test_detects_printed_course_code_from_pdf_docx_text_and_ignores_filename_traps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    inbox = tmp_path / "downloads"
    inbox.mkdir(parents=True, exist_ok=True)

    pdf_trap = write_standard_pdf(
        inbox,
        "CS50 brief.pdf",
        [["Module code: URB7010", "Question: Evaluate urban flood resilience."]],
    )
    res_pdf = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(pdf_trap)}
    )
    assert res_pdf.is_error is False, res_pdf
    pdf_data = res_pdf.structured_content["data"]  # type: ignore[index]
    assert pdf_data["essay_id"] == "URB7010-1"
    assert pdf_data["module"] == "URB7010"
    assert pdf_data["module_source"] == "detected"

    docx_trap = _write_docx(
        inbox / "Week12 essay.docx",
        ["Assignment Brief"],
        table_rows=[["Course Code", "ENV204"], ["Word Count", "2,000 words"]],
    )
    res_docx = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(docx_trap)}
    )
    assert res_docx.is_error is False, res_docx
    docx_data = res_docx.structured_content["data"]  # type: ignore[index]
    assert docx_data["essay_id"] == "ENV204-1"
    assert docx_data["module"] == "ENV204"
    assert docx_data["module_source"] == "detected"

    md_brief = inbox / "assignment.md"
    md_brief.write_text(
        "Module Code: COMP-3012\nModule Title: Distributed Systems\nQuestion: Compare Raft and Paxos.\n",
        encoding="utf-8",
    )
    res_source = dispatch_writer_tool(
        "essay_project", {"action": "create", "source_path": str(md_brief)}
    )
    assert res_source.is_error is False, res_source
    src_data = res_source.structured_content["data"]  # type: ignore[index]
    assert src_data["essay_id"] == "COMP3012-1"
    assert src_data["module"] == "COMP3012"
    assert src_data["module_source"] == "detected"

    res_next = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "brief_text": "URB7010: Urban Sustainability\nWrite 2,500 words."},
    )
    assert res_next.is_error is False, res_next
    next_data = res_next.structured_content["data"]  # type: ignore[index]
    assert next_data["essay_id"] == "URB7010-2"
    assert next_data["module"] == "URB7010"
    assert next_data["module_source"] == "detected"


def test_detected_archived_course_code_refuses_with_module_archived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    _archive_module_folder("URB7010")
    brief = write_standard_pdf(
        tmp_path / "downloads",
        "assignment.pdf",
        [["Module code: URB7010", "Essay Question: Evaluate green corridors."]],
    )

    res = dispatch_writer_tool("essay_project", {"action": "create", "file_path": str(brief)})
    assert res.is_error is True
    payload = res.structured_content
    assert payload is not None
    assert payload["error_code"] == "module-archived"
    assert payload["essay_id"] == "URB7010"
    assert payload["data"]["module"] == "URB7010"
    assert payload["data"]["module_source"] == "detected"
    assert sequence_numbers("URB7010") == []


def test_codeless_briefs_mint_distinct_valid_modules_and_ignore_archived_essay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    _archive_module_folder("ESSAY")
    inbox = tmp_path / "downloads"

    scanned_a = write_standard_pdf(inbox, "assignment.pdf", [[]])
    res_a = dispatch_writer_tool("essay_project", {"action": "create", "file_path": str(scanned_a)})
    assert res_a.is_error is False, res_a
    data_a = res_a.structured_content["data"]  # type: ignore[index]
    assert data_a["module_source"] == "minted"
    assert data_a["module"] != "ESSAY"
    assert data_a["module"] == "ESSAYB"
    assert data_a["essay_id"] == "ESSAYB-1"
    assert essay_id_error(data_a["module"]) is None

    res_b = dispatch_writer_tool(
        "essay_project", {"action": "create", "brief_text": "請分析香港城市規劃與住屋政策。"}
    )
    assert res_b.is_error is False, res_b
    data_b = res_b.structured_content["data"]  # type: ignore[index]
    assert data_b["module_source"] == "minted"
    assert data_b["module"] == "ESSAYC"
    assert data_b["essay_id"] == "ESSAYC-1"
    assert data_b["module"] != data_a["module"]

    res_c = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "brief_text": "Discuss climate adaptation in coastal megacities."},
    )
    res_d = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "brief_text": "Discuss climate adaptation in mountain regions."},
    )
    assert res_c.is_error is False and res_d.is_error is False
    mod_c = res_c.structured_content["data"]["module"]  # type: ignore[index]
    mod_d = res_d.structured_content["data"]["module"]  # type: ignore[index]
    assert mod_c != mod_d
    assert res_c.structured_content["data"]["essay_id"] == f"{mod_c}-1"  # type: ignore[index]
    assert res_d.structured_content["data"]["essay_id"] == f"{mod_d}-1"  # type: ignore[index]
    assert res_c.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]
    assert res_d.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]
    assert ESSAY_ID.fullmatch(mod_c) and ESSAY_ID.fullmatch(mod_d)


def test_minted_collision_never_ends_in_hk_and_negative_prose_traps_do_not_detect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    essay_dir("TECH").mkdir(parents=True, exist_ok=True)
    for letter in "BCDEFGHIJ":
        essay_dir(f"TECH{letter}").mkdir(parents=True, exist_ok=True)

    res_hk = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "brief_text": "Module Title: Technology\nWrite essay."},
    )
    assert res_hk.is_error is False, res_hk
    mod_hk = res_hk.structured_content["data"]["module"]  # type: ignore[index]
    assert res_hk.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]
    assert not mod_hk.endswith("HK")
    assert mod_hk == "TECHL"
    assert essay_id_error(mod_hk) is None

    res_trap = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "brief_text": (
                "MAY 2026: Assessment Brief\n"
                "FALL 2026 - Research Methods\n"
                "# GDPR-2018: Data Governance Compliance\n"
            ),
        },
    )
    assert res_trap.is_error is False, res_trap
    trap_data = res_trap.structured_content["data"]  # type: ignore[index]
    assert trap_data["module_source"] == "minted"
    assert trap_data["module"] not in {"MAY2026", "FALL2026", "GDPR2018"}
    assert essay_id_error(trap_data["module"]) is None


def test_corrupt_binary_photo_and_scanned_with_brief_text_never_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    inbox = tmp_path / "downloads"
    inbox.mkdir(parents=True, exist_ok=True)

    corrupt_docx = inbox / "Week12 essay.docx"
    corrupt_docx.write_bytes(b"not a valid docx zip archive \x00\xff\xfe")
    res_docx = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(corrupt_docx)}
    )
    assert res_docx.is_error is False, res_docx
    assert res_docx.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]
    assert essay_id_error(res_docx.structured_content["data"]["module"]) is None  # type: ignore[index]

    corrupt_pdf = inbox / "broken-brief.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\n\x00\xff\x01corrupt-stream")
    res_pdf = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(corrupt_pdf)}
    )
    assert res_pdf.is_error is False, res_pdf
    assert res_pdf.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]

    photo = inbox / "campus-photo.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01")
    res_photo = dispatch_writer_tool("essay_project", {"action": "create", "file_path": str(photo)})
    assert res_photo.is_error is False, res_photo
    assert res_photo.structured_content["data"]["module_source"] == "minted"  # type: ignore[index]

    scanned_with_text = write_standard_pdf(inbox, "scan.pdf", [[]])
    res_combo = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "file_path": str(scanned_with_text),
            "brief_text": "Course: ENV204\nEvaluate coastal wetlands.",
        },
    )
    assert res_combo.is_error is False, res_combo
    assert res_combo.structured_content["data"]["module"] == "ENV204"  # type: ignore[index]
    assert res_combo.structured_content["data"]["module_source"] == "detected"  # type: ignore[index]


def test_create_rejects_traversal_backslash_symlink_system_and_oversized_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    inbox = tmp_path / "downloads"
    inbox.mkdir(parents=True, exist_ok=True)
    real_brief = inbox / "real-brief.txt"
    real_brief.write_text("Module code: URB7010\n", encoding="utf-8")

    for bad_path in (
        "../outside.txt",
        f"{inbox}/../real-brief.txt",
        r"\example\brief.txt",
        r"\\example\share\brief.txt",
        f"{real_brief}\x00.pdf",
        "/etc/hosts",
    ):
        res = dispatch_writer_tool("essay_project", {"action": "create", "file_path": bad_path})
        assert res.is_error is True, bad_path
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input", (bad_path, res)
        assert "unexpected parameter" not in res.structured_content["summary"].lower()

    res_mixed = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "file_path": "/etc/hosts",
            "brief_text": "Module code: URB7010\n",
        },
    )
    assert res_mixed.is_error is True
    assert res_mixed.structured_content is not None
    assert res_mixed.structured_content["error_code"] == "invalid-input"
    assert "unexpected parameter" not in res_mixed.structured_content["summary"].lower()

    sym_leaf = inbox / "brief-link.txt"
    sym_leaf.symlink_to(real_brief)
    res_leaf = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(sym_leaf)}
    )
    assert res_leaf.is_error is True
    assert res_leaf.structured_content is not None
    assert res_leaf.structured_content["error_code"] == "symlink-refused"

    sym_dir = tmp_path / "sym-downloads"
    sym_dir.symlink_to(inbox, target_is_directory=True)
    res_dir = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(sym_dir / "real-brief.txt")}
    )
    assert res_dir.is_error is True
    assert res_dir.structured_content is not None
    assert res_dir.structured_content["error_code"] == "symlink-refused"

    huge = inbox / "huge.txt"
    with huge.open("wb") as handle:
        handle.truncate(MAX_UPLOAD_FILE_BYTES + 1)
    assert os.path.getsize(huge) == MAX_UPLOAD_FILE_BYTES + 1
    res_huge = dispatch_writer_tool("essay_project", {"action": "create", "file_path": str(huge)})
    assert res_huge.is_error is True
    assert res_huge.structured_content is not None
    assert res_huge.structured_content["error_code"] == "invalid-input"
    assert "too large" in res_huge.structured_content["summary"].lower()

    secret = ws / "setup.secrets.json"
    secret.write_text('{"key": "secret"}\n', encoding="utf-8")
    res_secret = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(secret)}
    )
    assert res_secret.is_error is True
    assert res_secret.structured_content is not None
    assert res_secret.structured_content["error_code"] == "invalid-input"
    assert "unexpected parameter" not in res_secret.structured_content["summary"].lower()

    res_missing = dispatch_writer_tool(
        "essay_project", {"action": "create", "file_path": str(inbox / "missing.pdf")}
    )
    assert res_missing.is_error is True
    assert res_missing.structured_content is not None
    assert res_missing.structured_content["error_code"] == "not-found"

    other = inbox / "other.txt"
    other.write_text("Module code: ENV204\n", encoding="utf-8")
    res_conflict = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "file_path": str(real_brief), "source_path": str(other)},
    )
    assert res_conflict.is_error is True
    assert res_conflict.structured_content is not None
    assert res_conflict.structured_content["error_code"] == "invalid-input"


def test_minted_module_avoids_dangling_symlink_essay_dir_and_parses_numbered_assignment_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    dangling = essay_dir("TECH")
    dangling.parent.mkdir(parents=True, exist_ok=True)
    dangling.symlink_to(tmp_path / "nonexistent-target")
    assert dangling.is_symlink()
    assert not dangling.exists()

    res_tech = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "brief_text": "Module Title: Technology\nWrite essay."},
    )
    assert res_tech.is_error is False, res_tech
    tech_data = res_tech.structured_content["data"]  # type: ignore[index]
    assert tech_data["module"] == "TECHB"
    assert tech_data["essay_id"] == "TECHB-1"
    assert tech_data["module_source"] == "minted"
    assert dangling.is_symlink()

    res_num = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "brief_text": "Overview\nAssignment 2: Coastal Resilience\nWrite 2000 words.",
        },
    )
    assert res_num.is_error is False, res_num
    num_data = res_num.structured_content["data"]  # type: ignore[index]
    assert num_data["module"] == "COASRESI"
    assert num_data["essay_id"] == "COASRESI-1"
    assert num_data["module_source"] == "minted"


def test_create_rejects_traversal_symlink_and_oversized_via_source_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    inbox = tmp_path / "downloads"
    inbox.mkdir(parents=True, exist_ok=True)
    real_brief = inbox / "real-brief.txt"
    real_brief.write_text("Module code: URB7010\n", encoding="utf-8")

    for bad_path in (
        "../outside.txt",
        f"{inbox}/../real-brief.txt",
        r"\example\brief.txt",
        r"\\example\share\brief.txt",
        "/etc/hosts",
    ):
        res = dispatch_writer_tool("essay_project", {"action": "create", "source_path": bad_path})
        assert res.is_error is True, bad_path
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input", (bad_path, res)
        assert "unexpected parameter" not in res.structured_content["summary"].lower()

    sym_leaf = inbox / "brief-link.txt"
    sym_leaf.symlink_to(real_brief)
    res_leaf = dispatch_writer_tool(
        "essay_project", {"action": "create", "source_path": str(sym_leaf)}
    )
    assert res_leaf.is_error is True
    assert res_leaf.structured_content is not None
    assert res_leaf.structured_content["error_code"] == "symlink-refused"

    sym_dir = tmp_path / "sym-downloads"
    sym_dir.symlink_to(inbox, target_is_directory=True)
    res_dir = dispatch_writer_tool(
        "essay_project", {"action": "create", "source_path": str(sym_dir / "real-brief.txt")}
    )
    assert res_dir.is_error is True
    assert res_dir.structured_content is not None
    assert res_dir.structured_content["error_code"] == "symlink-refused"

    huge = inbox / "huge.txt"
    with huge.open("wb") as handle:
        handle.truncate(MAX_UPLOAD_FILE_BYTES + 1)
    res_huge = dispatch_writer_tool("essay_project", {"action": "create", "source_path": str(huge)})
    assert res_huge.is_error is True
    assert res_huge.structured_content is not None
    assert res_huge.structured_content["error_code"] == "invalid-input"
    assert "too large" in res_huge.structured_content["summary"].lower()
