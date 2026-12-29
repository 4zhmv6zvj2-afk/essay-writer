"""Regression tests for PR A: confinement, SQLite integrity, and confirm-gate fixes."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import anyio
import pytest
from helpers import make_standard_pdf
from mcp import types

from essay_writer.diagnostics.incident import write_private_zip
from essay_writer.diagnostics.pack_backup import (
    create_sequence_backup,
    list_sequence_backups,
    restore_sequence_backup,
    verify_sequence_backup,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    PendingAction,
    RubricRow,
    WordBand,
)
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    verify_ready_for_compile,
)
from essay_writer.engine.evidence_verify import (
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import resolve_roll_forward_source_docx
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.mcp.schemas import ALL_WRITER_TOOL_SPECS, REVIEWER_TOOL_SPECS
from essay_writer.mcp.server_vnext import (
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.durable import repo_root, repo_save_refused
from essay_writer.workspace.paths import (
    sequence_dir,
    unassigned_dir,
    uploads_dir,
    work_dir,
)
from essay_writer.workspace.sequence_handoff import HANDOFF_FORMAT, HANDOFF_VERSION, essay_handoff
from essay_writer.workspace.vnext_projects import vnext_project_delete


def _setup_ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    mac_dir = tmp_path / "Documents" / "Essay Bot"
    mac_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac_dir))
    return ws, home, mac_dir


def _seed_reviewable_essay(
    module: str = "SEC1001",
    number: int = 1,
    *,
    min_words: int = 5,
    max_words: int = 2000,
    target_words: int = 1000,
    approve_draft: bool = False,
) -> tuple[str, Path, SequenceStore]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "sources" / "smith-2023.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing",
                    "Peak traffic fell 18 percent in the inner charging zone.",
                ],
                ["13", "Bus lane travel times improved across central corridors."],
            ]
        )
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does congestion pricing cut peak urban traffic fairly?",
        word_band=WordBand(
            min_words=min_words,
            max_words=max_words,
            target_words=target_words,
        ),
        cover_spec=CoverSpec(
            required_fields=("Module",),
            field_values=(("Module", module),),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Uses verified sources accurately.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    pages="12-13",
                    printed_pages=("12", "13"),
                    key_findings=("Peak traffic fell 18 percent in the inner charging zone.",),
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing reduces peak traffic when paired with transit.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-intro",
                claim_text="Inner-zone peak traffic fell after pricing took effect.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Peak urban traffic fell substantially after charging started [@S1, p. 12].",
        title="Urban Congestion Pricing Analysis",
    )
    ctx = inspect_for_review(seq_id)
    if ctx.gate_report.passed:
        verdict = build_review_verdict(ctx, passed=True)
        record_review_verdict(seq_id, verdict)
        if approve_draft:
            store.approve_draft_for_compile(ctx.manuscript.ir_sha256, actor="student")
    return seq_id, folder, store


def _make_handoff_zip(
    dest: Path,
    *,
    module: str,
    seq_num: int,
    members: dict[str, bytes],
) -> Path:
    manifest_files = []
    for arcname, data in sorted(members.items()):
        manifest_files.append(
            {
                "arcname": arcname,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
    manifest = {
        "format": HANDOFF_FORMAT,
        "format_version": HANDOFF_VERSION,
        "module": module,
        "essay_id": f"{module}-{seq_num}",
        "sequence": seq_num,
        "stage": "open",
        "files": manifest_files,
    }
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        for arcname, data in sorted(members.items()):
            zf.writestr(arcname, data)
    return dest


# ---------------------------------------------------------------------------
# 1. db_path MCP override bypasses & SequenceStore confinement
# ---------------------------------------------------------------------------


def test_wire_schemas_omit_db_path_and_mcp_servers_reject_db_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    for spec in (*ALL_WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS):
        props = spec.input_schema.get("properties", {})
        assert "db_path" not in props, f"{spec.name} still advertises db_path!"

    writer = build_vnext_writer_server()
    reviewer = build_vnext_reviewer_server()
    w_call = writer.get_request_handler("tools/call")
    r_call = reviewer.get_request_handler("tools/call")
    assert w_call is not None and r_call is not None

    async def _call_both() -> tuple[
        types.CallToolResult,
        types.CallToolResult,
        types.CallToolResult,
        types.CallToolResult,
    ]:
        w_res = await w_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_project",
                arguments={
                    "action": "resume",
                    "essay_id": "SEC1001-1",
                    "db_path": str(tmp_path / "evil.db"),
                },
            ),
        )
        ui_res = await w_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_ui_sources_state",
                arguments={
                    "essay_id": "SEC1001-1",
                    "db_path": str(tmp_path / "evil.db"),
                },
            ),
        )
        ws_res = await w_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_ui_writing_sheet",
                arguments={
                    "action": "load",
                    "essay_id": "SEC1001-1",
                    "db_path": str(tmp_path / "evil.db"),
                },
            ),
        )
        r_res = await r_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_review",
                arguments={
                    "action": "inspect",
                    "essay_id": "SEC1001-1",
                    "db_path": str(tmp_path / "evil.db"),
                },
            ),
        )
        return w_res, ui_res, ws_res, r_res  # type: ignore[return-value]

    w_res, ui_res, ws_res, r_res = anyio.run(_call_both)
    for res in (w_res, ui_res, ws_res, r_res):
        assert res.is_error is True
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"
        assert "Custom database paths are not allowed" in res.structured_content["summary"]


def test_upload_file_and_read_brief_block_external_db_path_and_sqlite_sidecars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws, _home, _mac = _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC1002-1"
    folder = sequence_dir("SEC1002", 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()
    db_before = (folder / SEQUENCE_DB_NAME).read_bytes()

    loose = unassigned_dir()
    loose.mkdir(parents=True, exist_ok=True)
    payload = loose / "payload.txt"
    payload.write_text("legit brief content", encoding="utf-8")

    # External db_path cannot redirect upload_file outside work_dir
    outside_dir = tmp_path / "outside-target"
    outside_dir.mkdir()
    res_ext = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "db_path": str(outside_dir / "x.db"),
            "source_path": "payload.txt",
            "name": "pwn.txt",
        },
    )
    assert res_ext.is_error is True
    assert not (outside_dir / "pwn.txt").exists()

    # Case/whitespace/sidecar variants of sequence.db must all be rejected
    for bad_name in (
        "sequence.db",
        "Sequence.db",
        "SEQUENCE.DB",
        " sequence.db ",
        "sequence.db-journal",
        "Sequence.db-wal",
        "sequence.db-shm",
        ".sequence.db.lock",
        "setup.secrets.json",
    ):
        res_bad = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": seq_id,
                "source_path": "payload.txt",
                "name": bad_name,
            },
        )
        assert res_bad.is_error is True, f"Expected refusal for target name {bad_name!r}"
    assert (folder / SEQUENCE_DB_NAME).read_bytes() == db_before

    # External db_path cannot list arbitrary host directory via read_brief
    (outside_dir / "secret-host-file.txt").write_text("nope", encoding="utf-8")
    res_brief = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "read_brief",
            "essay_id": seq_id,
            "db_path": str(outside_dir / "x.db"),
        },
    )
    assert res_brief.is_error is True
    assert "secret-host-file.txt" not in res_brief.content[0].text

    # Happy path: normal upload into work_dir(seq_id) works cleanly
    res_ok = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "source_path": "payload.txt",
            "name": "brief.txt",
        },
    )
    assert res_ok.is_error is False
    assert (folder / "brief.txt").read_text(encoding="utf-8") == "legit brief content"


def test_research_draft_and_backups_refuse_external_db_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC1003-1"
    sequence_dir("SEC1003", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    outside = tmp_path / "outside-scan"
    outside.mkdir()
    (outside / "private.pdf").write_bytes(make_standard_pdf([["1", "Secret PDF content"]]))
    outside_db = outside / SEQUENCE_DB_NAME

    res_pdfs = dispatch_writer_tool(
        "essay_research",
        {"action": "check_pdfs", "essay_id": seq_id, "db_path": str(outside_db)},
    )
    assert res_pdfs.is_error is True

    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "db_path": str(outside_db),
            "records": [
                {
                    "source_id": "S1",
                    "title": "Secret",
                    "authors": ["A"],
                    "year": "2024",
                    "locator": "private.pdf",
                }
            ],
        },
    )
    assert res_ev.is_error is True

    res_ws_create = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "db_path": str(outside_db),
            "copy_to_documents": False,
        },
    )
    assert res_ws_create.is_error is True
    assert not (outside / "writing-sheet.docx").exists()

    # Backup helpers refuse outside-workspace / cross-essay db_path
    SequenceStore(seq_id, db_path=outside_db).initialize()
    with pytest.raises(ValueError):
        create_sequence_backup(seq_id, db_path=outside_db)
    with pytest.raises(ValueError):
        list_sequence_backups(seq_id, db_path=outside_db)
    with pytest.raises(ValueError):
        verify_sequence_backup(seq_id, "snap-1", db_path=outside_db)
    with pytest.raises(ValueError):
        restore_sequence_backup(seq_id, "snap-1", db_path=outside_db)


def test_sequence_store_write_tx_blocks_archived_versions_and_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)

    # Archived version DB refuses further writes in _write_tx
    seq_id, folder, store = _seed_reviewable_essay("SEC1005", 1, approve_draft=True)
    compile_deliverables(seq_id, store=store)
    db_before = (folder / SEQUENCE_DB_NAME).read_bytes()
    with pytest.raises(PermissionError):
        store.set_meta("tampered", "1")
    with pytest.raises(PermissionError):
        store.restore_db_bytes(db_before)
    assert (folder / SEQUENCE_DB_NAME).read_bytes() == db_before

    # '..' and '~' relative traversal rejected in SequenceStore._validate_db_path
    with pytest.raises(ValueError):
        SequenceStore("SEC1006-1", db_path=Path("~/../src/essay_writer/sequence.db")).initialize()
    with pytest.raises(ValueError):
        SequenceStore(
            "SEC1006-1", db_path=folder / "nonexistent" / ".." / "sequence.db"
        ).initialize()


# ---------------------------------------------------------------------------
# 2. Filesystem confinement & secret exposure
# ---------------------------------------------------------------------------


def test_upload_file_blocks_secrets_dotfiles_symlinks_volumes_cross_essay_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws, home, _mac = _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC2001-1"
    sequence_dir("SEC2001", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    other_seq = "SEC2002-1"
    other_folder = sequence_dir("SEC2002", 1)
    other_folder.mkdir(parents=True, exist_ok=True)
    SequenceStore(other_seq).initialize()
    (other_folder / "other-secret.txt").write_text("other essay", encoding="utf-8")

    # Sensitive setup / dot-directory files
    ew_dir = home / ".essay-writer"
    ew_dir.mkdir(parents=True, exist_ok=True)
    secrets_file = ew_dir / "setup.secrets.json"
    secrets_file.write_text('{"OPENAI_API_KEY": "secret"}', encoding="utf-8")
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(parents=True, exist_ok=True)
    ssh_key = ssh_dir / "id_rsa"
    ssh_key.write_text("PRIVATE KEY", encoding="utf-8")

    # Parent symlink chain
    real_dir = tmp_path / "real-src"
    real_dir.mkdir()
    (real_dir / "note.txt").write_text("behind symlink", encoding="utf-8")
    link_dir = tmp_path / "linked-parent"
    link_dir.symlink_to(real_dir)

    for bad_src in (
        str(secrets_file),
        str(ssh_key),
        str(link_dir / "note.txt"),
        "Essay-writer/SEC2002/versions/1/sequence.db",
        "Essay-writer/SEC2002/versions/1/other-secret.txt",
        "/Volumes/ResearchDrive/private.txt",
    ):
        res = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": seq_id,
                "source_path": bad_src,
                "name": "stolen.txt",
            },
        )
        assert res.is_error is True, f"Expected upload_file refusal for {bad_src!r}"
        assert not (work_dir(seq_id) / "stolen.txt").exists()

    # Oversized file (>50 MiB) refused without reading into memory
    big_file = unassigned_dir() / "huge.bin"
    big_file.parent.mkdir(parents=True, exist_ok=True)
    with big_file.open("wb") as handle:
        handle.truncate(51 * 1024 * 1024)
    res_big = dispatch_writer_tool(
        "essay_intake",
        {"action": "upload_file", "essay_id": seq_id, "source_path": "huge.bin", "name": "big.bin"},
    )
    assert res_big.is_error is True

    # Module-only upload_file refuses archived-version modules
    (unassigned_dir() / "loose.txt").write_text("hello", encoding="utf-8")
    arch_id, _arch_folder, arch_store = _seed_reviewable_essay("SEC2004", 1, approve_draft=True)
    compile_deliverables(arch_id, store=arch_store)
    res_arch = dispatch_writer_tool(
        "essay_intake",
        {"action": "upload_file", "module": "SEC2004", "name": "loose.txt"},
    )
    assert res_arch.is_error is True
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["error_code"] == "version-archived-readonly"


def test_roll_forward_source_blocks_dotfiles_secrets_volumes_and_cross_essay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws, home, _mac = _setup_ws(tmp_path, monkeypatch)
    other_folder = sequence_dir("SEC2010", 1)
    other_folder.mkdir(parents=True, exist_ok=True)
    other_docx = other_folder / "SEC2010-final.docx"
    other_docx.write_bytes(b"PK\x03\x04other")

    ssh_docx = home / ".ssh" / "secret.docx"
    ssh_docx.parent.mkdir(parents=True, exist_ok=True)
    ssh_docx.write_bytes(b"PK\x03\x04ssh")

    ew_docx = home / ".essay-writer" / "secret.docx"
    ew_docx.parent.mkdir(parents=True, exist_ok=True)
    ew_docx.write_bytes(b"PK\x03\x04ew")

    for bad_path in (
        str(ssh_docx),
        str(ew_docx),
        "Essay-writer/SEC2010/versions/1/SEC2010-final.docx",
        "/Volumes/ResearchDrive/secret.docx",
    ):
        with pytest.raises((ValueError, OSError)):
            resolve_roll_forward_source_docx(
                {"source_path": bad_path},
                require_file=True,
                active_module="SEC2011",
            )


def test_support_bundle_confines_output_path_and_rejects_symlink_ancestors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, home, _mac = _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC2020-1"
    sequence_dir("SEC2020", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    # Outside workspace rejected
    outside_zip = tmp_path / "outside.zip"
    res_out = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": seq_id, "output_path": str(outside_zip)},
    )
    assert res_out.is_error is True
    assert not outside_zip.exists()

    # Dotfile overwrite rejected
    zshrc = home / ".zshrc"
    zshrc.write_text("# original\n", encoding="utf-8")
    res_dot = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": seq_id, "output_path": str(zshrc)},
    )
    assert res_dot.is_error is True
    assert zshrc.read_text(encoding="utf-8") == "# original\n"

    # Overwriting sequence.db rejected
    res_db = dispatch_writer_tool(
        "essay_system",
        {
            "action": "support_bundle",
            "essay_id": seq_id,
            "output_path": str(work_dir(seq_id) / SEQUENCE_DB_NAME),
        },
    )
    assert res_db.is_error is True

    # Symlinked ancestor in write_private_zip rejected
    real_dir = tmp_path / "real-zip-dir"
    real_dir.mkdir()
    sym_parent = ws / "sym-parent"
    sym_parent.symlink_to(real_dir)
    with pytest.raises(OSError):
        write_private_zip(sym_parent / "bundle.zip", [("a.txt", b"hi")])
    assert not (real_dir / "bundle.zip").exists()

    # Happy path: default omitted output_path writes inside workspace with 0600
    res_ok = dispatch_writer_tool("essay_system", {"action": "support_bundle", "essay_id": seq_id})
    assert res_ok.is_error is False
    assert res_ok.structured_content is not None
    bundle_path = Path(res_ok.structured_content["data"]["bundle_path"])
    assert bundle_path.resolve().is_relative_to(ws.resolve())
    assert bundle_path.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(bundle_path.stat().st_mode) == 0o600


def test_compile_confines_output_dir_to_work_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws, _home, _mac = _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_reviewable_essay("SEC2030", 1, approve_draft=True)
    outside_dir = tmp_path / "outside-compile"
    outside_dir.mkdir()

    with pytest.raises(CompileError):
        compile_deliverables(seq_id, store=store, output_dir=outside_dir)
    assert not (outside_dir / "SEC2030-final.docx").exists()

    res_mcp = dispatch_writer_tool(
        "essay_compile",
        {"action": "compile", "essay_id": seq_id, "output_dir": str(outside_dir)},
    )
    assert res_mcp.is_error is True
    assert not (outside_dir / "SEC2030-final.docx").exists()

    # Happy path: default compile succeeds inside work_dir
    res_ok = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert res_ok.is_error is False
    assert (work_dir(seq_id) / "SEC2030-final.docx").is_file()


def test_copy_to_documents_confinement_and_quarantine_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, home, mac_dir = _setup_ws(tmp_path, monkeypatch)
    seq_id, folder, store = _seed_reviewable_essay("SEC2040", 1, approve_draft=True)

    # External source_path refused over MCP
    ext_doc = tmp_path / "external.docx"
    ext_doc.write_bytes(b"PK\x03\x04ext")
    res_ext_src = dispatch_writer_tool(
        "essay_system",
        {"action": "copy_to_documents", "source_path": str(ext_doc)},
    )
    assert res_ext_src.is_error is True

    # Arbitrary documents_dir outside configured Mac handoff dir refused over MCP
    compiled = compile_deliverables(seq_id, store=store)
    rogue_dest = home / "Desktop" / "drop"
    res_rogue_dest = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": seq_id,
            "documents_dir": str(rogue_dest),
        },
    )
    assert res_rogue_dest.is_error is True
    assert not rogue_dest.exists()

    # Uploaded untrusted .docx inside versions/1/ MUST NOT strip macOS quarantine!
    untrusted_docx = folder / "evil-upload.docx"
    untrusted_docx.write_bytes(b"PK\x03\x04untrusted")
    from essay_writer.install import quarantine

    cleared_calls: list[Path] = []
    monkeypatch.setattr(
        quarantine,
        "clear_mac_quarantine",
        lambda p: (
            cleared_calls.append(Path(p))
            or {"ok": True, "cleared": ["com.apple.quarantine"], "absent": [], "noop": False}
        ),
    )
    untrusted_res = copy_deliverable_to_mac(untrusted_docx, mac_dir=mac_dir / "SEC2040-1")
    assert untrusted_res["ok"] is True
    assert untrusted_res["quarantine"]["skipped"] is True
    assert cleared_calls == []

    # Freshly compiled deliverable recorded in sequence.db DOES clear quarantine!
    compiled_res = copy_deliverable_to_mac(compiled.docx_path, mac_dir=mac_dir / "SEC2040-1")
    assert compiled_res["ok"] is True
    assert compiled_res["quarantine"]["skipped"] is False
    assert len(cleared_calls) == 1

    # Support bundle .zip (0600) in workspace root cannot be copied via copy_to_documents
    support_zip = ws / "support-bundle.zip"
    support_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    res_bundle_copy = dispatch_writer_tool(
        "essay_system",
        {"action": "copy_to_documents", "source_path": str(support_zip)},
    )
    assert res_bundle_copy.is_error is True


def test_vnext_project_delete_confines_local_paths_and_verifies_preview_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ws, home, mac_dir = _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC2050-1"
    sequence_dir("SEC2050", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    # Unrelated host .docx outside workspace & Mac handoff dir must be refused
    host_docx = home / "thesis.docx"
    host_docx.write_bytes(b"precious-thesis")
    refused_ext = vnext_project_delete(
        "SEC2050",
        step="preview",
        where="local",
        localPaths=[str(host_docx)],
    )
    assert refused_ext["ok"] is False
    assert host_docx.is_file()

    # Forged previewFingerprint or save without prior preview must be refused
    refused_forged = vnext_project_delete(
        "SEC2050",
        step="save",
        version=seq_id,
        previewFingerprint="forged-fingerprint",
    )
    assert refused_forged["ok"] is False
    assert sequence_dir("SEC2050", 1).is_dir()

    refused_no_preview = vnext_project_delete("SEC2050", step="save", version=seq_id)
    assert refused_no_preview["ok"] is False
    assert sequence_dir("SEC2050", 1).is_dir()

    # Happy path: preview -> save with matching previewFingerprint deletes cleanly
    allowed_mac_file = mac_dir / "SEC2050" / seq_id / "SEC2050-final.docx"
    allowed_mac_file.parent.mkdir(parents=True, exist_ok=True)
    allowed_mac_file.write_bytes(b"mac-copy")
    preview = vnext_project_delete(
        "SEC2050",
        step="preview",
        where="both",
        version=seq_id,
        localPaths=[str(allowed_mac_file)],
    )
    assert preview["ok"] is True
    fp = preview["previewFingerprint"]
    assert isinstance(fp, str) and fp
    saved = vnext_project_delete(
        "SEC2050",
        step="save",
        where="both",
        version=seq_id,
        localPaths=[str(allowed_mac_file)],
        previewFingerprint=fp,
    )
    assert saved["ok"] is True
    assert not sequence_dir("SEC2050", 1).exists()
    assert not allowed_mac_file.exists()


def test_repo_save_refused_blocks_tilde_relative_checkout_bypass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(repo_root())
    assert repo_save_refused(Path("~/../src/essay_writer/evil.py")) is True


# ---------------------------------------------------------------------------
# 3. SQLite integrity, handoff sanitization, approval bindings, confirm gates
# ---------------------------------------------------------------------------


def test_sqlite_triggers_blocked_on_open_and_forged_handoff_sanitized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    _seq_id, folder, store = _seed_reviewable_essay("SEC3001", 1, approve_draft=True)
    db_path = folder / SEQUENCE_DB_NAME

    # Plant a malicious trigger directly in SQLite
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute(
            """
            CREATE TRIGGER forge_pass AFTER INSERT ON manuscript_revisions
            BEGIN
                INSERT OR REPLACE INTO meta (key, value)
                VALUES ('draft_approved_ir_sha256', NEW.ir_sha256);
            END
            """
        )
        conn.commit()

    # SequenceStore refuses to open a DB containing triggers!
    with pytest.raises(sqlite3.DatabaseError):
        store.load_latest_manuscript()
    with pytest.raises(sqlite3.DatabaseError):
        store.set_meta("x", "y")

    # Package that tainted DB (with forged verdict, approvals, pending_tx, trigger) into a handoff zip
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('word_count_acknowledged_ir_sha256', ?)",
            ("a" * 64,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO pending_tx (tx_id, action, base_ir_sha256, payload_json, created_at) "
            "VALUES ('tx-forged', 'restore_backup', '', '{}', '2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    tainted_db_bytes = db_path.read_bytes()

    handoff_zip = _make_handoff_zip(
        tmp_path / "forged-handoff.zip",
        module="SEC3002",
        seq_num=1,
        members={"sequence/sequence.db": tainted_db_bytes},
    )
    prev = essay_handoff("import", step="preview", archive_path=str(handoff_zip))
    assert prev["ok"] is True
    saved = essay_handoff("import", step="save", archive_path=str(handoff_zip))
    assert saved["ok"] is True

    imported_store = SequenceStore("SEC3002-1")
    # Trigger must be gone, store opens cleanly, forged verdicts/approvals/pending_tx cleared!
    ms = imported_store.load_latest_manuscript()
    assert ms is not None
    assert imported_store.load_passing_verdict_for(ms.ir_sha256) is None
    assert imported_store.load_latest_review_verdict() is None
    assert imported_store.is_draft_approved_for_compile(ms.ir_sha256) is False
    assert imported_store.is_plan_approved() is False
    assert imported_store.is_word_count_acknowledged(ms.ir_sha256) is False
    assert imported_store.list_pending_tx() == []


def test_load_passing_verdict_superseded_by_newer_fail_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_reviewable_essay("SEC3010", 1, approve_draft=True)
    ms = store.load_latest_manuscript()
    assert ms is not None
    assert store.load_passing_verdict_for(ms.ir_sha256) is not None

    # Record a newer FAIL verdict for the SAME ir_sha256
    ctx = inspect_for_review(seq_id)
    fail_verdict = build_review_verdict(ctx, passed=False)
    record_review_verdict(seq_id, fail_verdict)

    assert store.load_passing_verdict_for(ms.ir_sha256) is None
    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id, store=store)
    assert exc_info.value.code == "unreviewed-manuscript"


def test_post_approval_contract_and_evidence_mutations_invalidate_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_reviewable_essay("SEC3020", 1, approve_draft=True)
    ms = store.load_latest_manuscript()
    assert ms is not None
    assert store.is_draft_approved_for_compile(ms.ir_sha256) is True

    # Mutate contract after Stop 4 approval -> approval & plan approval invalidated, compile refused
    old_contract = store.load_contract()
    assert old_contract is not None
    mutated_contract = AssignmentContract(
        brief_sha256=old_contract.brief_sha256,
        rubric_sha256=old_contract.rubric_sha256,
        genre=old_contract.genre,
        question="Mutated question after approval!",
        word_band=old_contract.word_band,
        cover_spec=old_contract.cover_spec,
        required_headings=old_contract.required_headings,
        rubric_criteria=old_contract.rubric_criteria,
        gather_floor=old_contract.gather_floor,
    )
    store.save_contract(mutated_contract, actor="assistant")
    assert store.is_draft_approved_for_compile(ms.ir_sha256) is False
    assert store.is_plan_approved() is False
    with pytest.raises(CompileError):
        verify_ready_for_compile(store, require_student_approval=False)
    with pytest.raises(CompileError):
        compile_deliverables(seq_id, store=store)

    # Same for evidence mutation after Stop 4 approval
    seq_id2, _folder2, store2 = _seed_reviewable_essay("SEC3021", 1, approve_draft=True)
    ms2 = store2.load_latest_manuscript()
    assert ms2 is not None
    ev2 = store2.load_evidence()
    assert ev2 is not None
    rec = ev2.records[0]
    mutated_ev = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id=rec.source_id,
                title="Tampered Bibliography Title",
                authors=rec.authors,
                year=rec.year,
                locator=rec.locator,
                file_sha256=rec.file_sha256,
                journal=rec.journal,
                volume=rec.volume,
                pages=rec.pages,
                printed_pages=rec.printed_pages,
                key_findings=rec.key_findings,
            ),
        )
    )
    store2.save_evidence(mutated_ev, actor="assistant")
    assert store2.is_draft_approved_for_compile(ms2.ir_sha256) is False
    with pytest.raises(CompileError):
        verify_ready_for_compile(store2, require_student_approval=False)
    with pytest.raises(CompileError):
        compile_deliverables(seq_id2, store=store2)


def test_handoff_import_rejects_whitespace_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    for bad_arcname in (
        "module/ versions/1/sequence.db",
        "module/ setup.secrets.json",
        "module/ archived.json",
        "sequence/state.json ",
    ):
        zpath = _make_handoff_zip(
            tmp_path / f"ws-{abs(hash(bad_arcname))}.zip",
            module="SEC3030",
            seq_num=1,
            members={bad_arcname: b"{}"},
        )
        res = essay_handoff("import", step="preview", archive_path=str(zpath))
        assert res["ok"] is False, f"Expected whitespace rejection for {bad_arcname!r}"


def test_project_export_archived_and_delete_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)

    # export on archived version must refuse and leave archived folder untouched
    arch_id, arch_folder, arch_store = _seed_reviewable_essay("SEC3041", 1, approve_draft=True)
    compile_deliverables(arch_id, store=arch_store)
    res_exp = dispatch_writer_tool("essay_project", {"action": "export", "essay_id": arch_id})
    assert res_exp.is_error is True
    assert res_exp.structured_content is not None
    assert res_exp.structured_content["error_code"] == "version-archived-readonly"
    assert not (arch_folder / ".drafts").exists()

    # delete with confirm=True or step='save' on un-staged sequence MUST stage pending_tx, not delete!
    del_id = "SEC3042-1"
    sequence_dir("SEC3042", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(del_id).initialize()
    res_del = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "SEC3042", "version": "1"},
    )
    assert res_del.is_error is False
    assert res_del.structured_content is not None
    assert res_del.structured_content["data"]["staged"] is True
    assert sequence_dir("SEC3042", 1).is_dir()

    # Staged confirm_action then deletes cleanly!
    tx_id = res_del.structured_content["data"]["tx_id"]
    res_conf = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": del_id, "tx_id": tx_id},
    )
    assert res_conf.is_error is False
    assert not sequence_dir("SEC3042", 1).exists()


def test_restore_backup_payload_db_path_cannot_overwrite_archived_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    arch_id, arch_folder, arch_store = _seed_reviewable_essay("SEC3050", 1, approve_draft=True)
    compile_deliverables(arch_id, store=arch_store)
    arch_db = arch_folder / SEQUENCE_DB_NAME
    arch_bytes_before = arch_db.read_bytes()

    active_id = "SEC3051-1"
    sequence_dir("SEC3051", 1).mkdir(parents=True, exist_ok=True)
    active_store = SequenceStore(active_id)
    active_store.initialize()
    snap = create_sequence_backup(active_id)

    # Plant a pending_tx on active_id whose payload tries to redirect db_path to archived B-1
    tampered_tx = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="restore_backup",
        summary="Tampered restore",
        diff_preview="Restore",
        base_ir_sha256="",
        payload={
            "kind": "restore_backup",
            "snapshot": snap["snapshot_id"],
            "sequence_db_sha256": snap["sequence_db_sha256"],
            "db_path": str(arch_db),
        },
        created_at="2026-01-01T00:00:00+00:00",
    )
    active_store.save_pending_tx(tampered_tx)

    # Confirming ignores payload db_path and restores only active_store, leaving archived B-1 untouched
    dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": active_id, "tx_id": tampered_tx.tx_id},
    )
    assert arch_db.read_bytes() == arch_bytes_before


def test_word_count_acknowledged_wire_arg_ignored_by_review_and_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_reviewable_essay(
        "SEC3060", 1, min_words=500, max_words=2000, target_words=1000
    )

    ms_rev = store.load_latest_manuscript()
    assert ms_rev is not None
    res_rev = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_rev.ir_sha256,
            "passed": True,
            "word_count_acknowledged": True,
            "examiner_summary": "Word count acknowledgement must come from persisted state.",
            "rubric_rows": [{"criterion": "Evidence", "feedback": "Uses verified sources."}],
        },
    )
    assert res_rev.is_error is True
    assert res_rev.structured_content is not None
    assert res_rev.structured_content["error_code"] == "invalid-input"
    assert store.load_latest_review_verdict() is None

    res_rev_unacked = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_rev.ir_sha256,
            "passed": True,
            "examiner_summary": "Word count acknowledgement must come from persisted state.",
            "rubric_rows": [{"criterion": "Evidence", "feedback": "Uses verified sources."}],
        },
    )
    assert res_rev_unacked.is_error is False
    assert res_rev_unacked.structured_content is not None
    assert res_rev_unacked.structured_content["data"]["verdict"]["passed"] is False

    # Persisted student acknowledgement unlocks review + approve_draft + compile
    res_ack = dispatch_writer_tool(
        "essay_draft", {"action": "acknowledge_word_count", "essay_id": seq_id}
    )
    assert res_ack.is_error is False
    res_rev2 = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_rev.ir_sha256,
            "passed": True,
            "examiner_summary": "Draft meets the evidence criterion after acknowledgement.",
            "rubric_rows": [{"criterion": "Evidence", "feedback": "Uses verified sources."}],
        },
    )
    assert res_rev2.structured_content is not None
    assert res_rev2.structured_content["data"]["verdict"]["passed"] is True

    # Clear persisted ack and verify essay_compile(approve_draft/compile) ignores wire word_count_acknowledged=True
    with closing(sqlite3.connect(str(store.db_path))) as conn:
        conn.execute("DELETE FROM meta WHERE key = 'word_count_acknowledged_ir_sha256'")
        conn.commit()
    res_app_alias = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "word_count_acknowledged": True},
    )
    assert res_app_alias.is_error is True
    assert res_app_alias.structured_content is not None
    assert res_app_alias.structured_content["error_code"] == "invalid-input"
    res_app = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id},
    )
    assert res_app.is_error is True


def test_load_verified_source_texts_and_reviewer_inspect_write_no_cache_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id, folder, store = _seed_reviewable_essay("SEC3070", 1)
    # Remove any extracted-text cache created during save_evidence
    for cache_dir in list(folder.rglob("extracted-text")) + list(
        uploads_dir("SEC3070").rglob("extracted-text")
    ):
        if cache_dir.is_dir():
            for child in cache_dir.rglob("*"):
                if child.is_file():
                    child.unlink()
            cache_dir.rmdir()

    def _snapshot(root: Path) -> set[str]:
        if not root.exists():
            return set()
        return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}

    before_seq = _snapshot(folder)
    before_up = _snapshot(uploads_dir("SEC3070"))

    evidence = store.load_evidence()
    assert evidence is not None
    loaded = load_verified_source_texts(seq_id, evidence, base_dir=folder)
    assert "S1" in loaded.texts_by_source_id
    res_insp = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert res_insp.is_error is False

    assert _snapshot(folder) == before_seq
    assert _snapshot(uploads_dir("SEC3070")) == before_up


def test_run_two_step_action_blocks_single_call_auto_save_on_setup_and_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, home, _mac = _setup_ws(tmp_path, monkeypatch)

    # essay_system(action="setup") without step previews only — does NOT write setup.json!
    res_setup = dispatch_writer_tool(
        "essay_system",
        {
            "action": "setup",
            "app_path": str(ws),
            "kb1_path": str(ws / "KB1"),
            "acknowledge_skipped_searches": True,
        },
    )
    assert res_setup.is_error is False
    assert not (home / ".essay-writer" / "setup.json").exists()

    # essay_project(action="export") without step previews only — does NOT write zip!
    seq_id = "SEC3080-1"
    sequence_dir("SEC3080", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()
    res_exp_prev = dispatch_writer_tool("essay_project", {"action": "export", "essay_id": seq_id})
    assert res_exp_prev.is_error is False
    assert res_exp_prev.structured_content is not None
    assert res_exp_prev.structured_content["data"]["result"]["wrote"] is False
    # Second explicit step='save' after preview succeeds!
    res_exp_save = dispatch_writer_tool(
        "essay_project", {"action": "export", "essay_id": seq_id, "step": "save"}
    )
    assert res_exp_save.is_error is False
    assert res_exp_save.structured_content is not None
    assert res_exp_save.structured_content["data"]["result"]["wrote"] is True

    # essay_project(action="import") with step='save' directly (no prior preview) MUST refuse!
    handoff_zip = _make_handoff_zip(
        tmp_path / "no-preview.zip",
        module="SEC3081",
        seq_num=1,
        members={"sequence/notes.txt": b"hi"},
    )
    res_imp_direct = dispatch_writer_tool(
        "essay_project",
        {"action": "import", "archive_path": str(handoff_zip), "step": "save"},
    )
    assert res_imp_direct.is_error is True
    assert not sequence_dir("SEC3081", 1).exists()


def test_antigravity_1click_stops_preserved_on_chat_only_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_ws(tmp_path, monkeypatch)
    seq_id = "SEC3090-1"
    folder = sequence_dir("SEC3090", 1)
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "sources" / "smith-2023.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(make_standard_pdf([["12", "Peak traffic fell 18 percent."]]))

    # Seed contract + evidence + claim graph
    assert (
        dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Does congestion pricing work?",
                "min_words": 5,
                "max_words": 2000,
                "target_words": 1000,
                "required_headings": ["Introduction"],
                "gather_floor": 1,
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Pricing",
                        "authors": ["Smith, J."],
                        "year": "2023",
                        "locator": "sources/smith-2023.pdf",
                        "printed_pages": ["12"],
                    }
                ],
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_claim_graph",
                "essay_id": seq_id,
                "thesis_or_purpose": "Pricing cuts peak traffic.",
                "nodes": [
                    {
                        "claim_id": "c1",
                        "section_id": "sec-intro",
                        "claim_text": "Peak traffic fell.",
                        "rhetorical_move": "argument",
                        "evidence_refs": [{"source_id": "S1", "printed_page": "12"}],
                    }
                ],
            },
        ).is_error
        is False
    )

    # Stop 1: 1-click approve_plan on chat-only host
    res_s1 = dispatch_writer_tool("essay_research", {"action": "approve_plan", "essay_id": seq_id})
    assert res_s1.is_error is False
    assert res_s1.structured_content is not None
    assert res_s1.structured_content["data"]["plan_approved"] is True

    # Stop 3: 1-click writing_sheet_skip on chat-only host
    res_s3 = dispatch_writer_tool(
        "essay_draft", {"action": "writing_sheet_skip", "essay_id": seq_id}
    )
    assert res_s3.is_error is False
    assert res_s3.structured_content is not None
    assert res_s3.structured_content["data"]["writing_sheet_status"] == "skipped"

    # Draft + Review PASS + Stop 4: 1-click approve_draft on chat-only host
    assert (
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Peak urban traffic fell after charging started [@S1, p. 12].",
            },
        ).is_error
        is False
    )
    res_insp_s4 = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert res_insp_s4.is_error is False
    assert res_insp_s4.structured_content is not None
    res_rev = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": res_insp_s4.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Draft satisfies the saved evidence criterion.",
            "rubric_rows": [{"criterion": "Evidence", "feedback": "Uses verified sources."}],
        },
    )
    assert res_rev.is_error is False
    res_s4 = dispatch_writer_tool("essay_compile", {"action": "approve_draft", "essay_id": seq_id})
    assert res_s4.is_error is False
    assert res_s4.structured_content is not None
    assert res_s4.structured_content["data"]["draft_approved_for_compile"] is True


def test_review_followups_quarantine_and_nested_archived_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression coverage for Check 2 review catches: output/ quarantine, tampered deliverables,
    nested support_bundle ancestors, and unconditional legacy refusal on direct essay_handoff."""
    _ws, _home, mac_dir = _setup_ws(tmp_path, monkeypatch)
    from essay_writer.install import quarantine
    from essay_writer.store.sequence_db import is_recorded_compiled_deliverable

    cleared_calls: list[Path] = []
    monkeypatch.setattr(
        quarantine,
        "clear_mac_quarantine",
        lambda p: (
            cleared_calls.append(Path(p))
            or {"ok": True, "cleared": ["com.apple.quarantine"], "absent": [], "noop": False}
        ),
    )

    # 1a. upload_file refuses targeting reserved output/ folder
    up_id = "SEC4001-1"
    sequence_dir("SEC4001", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(up_id).initialize()
    loose_doc = unassigned_dir() / "untrusted.docx"
    loose_doc.parent.mkdir(parents=True, exist_ok=True)
    loose_doc.write_bytes(b"PK\x03\x04untrusted")
    res_up_out = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": up_id,
            "source_path": "untrusted.docx",
            "name": "output/annotation.docx",
        },
    )
    assert res_up_out.is_error is True

    # 1b. Even if placed directly or imported via handoff zip into versions/1/output/annotation.docx,
    # copy_deliverable_to_mac and essay_system(copy_to_documents) MUST NOT clear quarantine!
    handoff_out_zip = _make_handoff_zip(
        tmp_path / "output-annotation.zip",
        module="SEC4002",
        seq_num=1,
        members={"sequence/output/annotation.docx": b"PK\x03\x04imported-evil"},
    )
    assert essay_handoff("import", step="preview", archive_path=str(handoff_out_zip))["ok"] is True
    assert essay_handoff("import", step="save", archive_path=str(handoff_out_zip))["ok"] is True
    imported_out = sequence_dir("SEC4002", 1) / "output" / "annotation.docx"
    assert imported_out.is_file()

    direct_copy = copy_deliverable_to_mac(imported_out, mac_dir=mac_dir / "SEC4002-1")
    assert direct_copy["ok"] is True
    assert direct_copy["quarantine"]["skipped"] is True
    assert cleared_calls == []

    mcp_copy = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": "SEC4002-1",
            "source_path": str(imported_out),
            "documents_dir": str(mac_dir / "SEC4002-1"),
        },
    )
    assert mcp_copy.is_error is False
    assert mcp_copy.structured_content is not None
    assert mcp_copy.structured_content["data"]["copies"][0]["quarantine"]["skipped"] is True
    assert cleared_calls == []

    # 1c. Compiled deliverables clear quarantine ONLY while their SHA-256 matches sequence.db;
    # tampering with *-findings.docx or *-comments.docx after compile disqualifies them!
    comp_id, comp_folder, comp_store = _seed_reviewable_essay("SEC4003", 1, approve_draft=True)
    compiled = compile_deliverables(comp_id, store=comp_store)
    assert (
        is_recorded_compiled_deliverable(
            comp_folder, compiled.findings_path.name, compiled.findings_path
        )
        is True
    )
    assert (
        is_recorded_compiled_deliverable(
            comp_folder, compiled.comments_path.name, compiled.comments_path
        )
        is True
    )

    # Untampered findings.docx clears quarantine
    ok_findings = copy_deliverable_to_mac(compiled.findings_path, mac_dir=mac_dir / "SEC4003-1")
    assert ok_findings["ok"] is True
    assert ok_findings["quarantine"]["skipped"] is False
    assert len(cleared_calls) == 1

    # Tamper findings.docx and comments.docx -> both fail hash verification & keep quarantine
    cleared_calls.clear()
    compiled.findings_path.write_bytes(b"PK\x03\x04tampered-findings")
    compiled.comments_path.write_bytes(b"PK\x03\x04tampered-comments")
    assert (
        is_recorded_compiled_deliverable(
            comp_folder, compiled.findings_path.name, compiled.findings_path
        )
        is False
    )
    assert (
        is_recorded_compiled_deliverable(
            comp_folder, compiled.comments_path.name, compiled.comments_path
        )
        is False
    )
    tampered_f = copy_deliverable_to_mac(compiled.findings_path, mac_dir=mac_dir / "SEC4003-1")
    tampered_c = copy_deliverable_to_mac(compiled.comments_path, mac_dir=mac_dir / "SEC4003-1")
    assert tampered_f["quarantine"]["skipped"] is True
    assert tampered_c["quarantine"]["skipped"] is True
    assert cleared_calls == []

    # 2. support_bundle refuses nested output_path inside archived version folders
    nested_arch = comp_folder / "nested" / "deep" / "support.zip"
    res_nested_arch = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": comp_id, "output_path": str(nested_arch)},
    )
    assert res_nested_arch.is_error is True
    assert not nested_arch.exists()


def test_evidence_verify_pdf_paths_refuse_toctou_fifo_non_regular_and_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import sys

    from essay_writer.engine import evidence_verify

    _setup_ws(tmp_path, monkeypatch)
    seq_id, folder, store = _seed_reviewable_essay("SEC4010", 1)
    evidence = store.load_evidence()
    assert evidence is not None
    rec = evidence.records[0]
    pdf_path = folder / rec.locator
    assert pdf_path.is_file()

    # Baseline sanity: clean PDF passes every evidence_verify PDF path.
    uri_ok, missing_ok = evidence_verify.resolve_verified_pdf_uri(
        seq_id, rec.locator, source_id=rec.source_id, base_dir=folder
    )
    assert uri_ok is not None and missing_ok is False
    assert (
        evidence_verify.check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)[
            "downloaded_count"
        ]
        >= 1
    )
    assert rec.source_id in evidence_verify.load_verified_source_page_maps(
        seq_id, evidence, base_dir=folder
    )
    assert (
        rec.source_id
        in evidence_verify.load_verified_pdf_page_index_maps(seq_id, evidence, base_dir=folder)[1]
    )
    assert (
        rec.source_id
        in evidence_verify.load_verified_pdf_page_visual_metrics(seq_id, evidence, base_dir=folder)[
            1
        ]
    )

    # 1) TOCTOU lstat/fstat samestat mismatch refused across ALL evidence_verify PDF seams
    with monkeypatch.context() as mp:
        mp.setattr(os.path, "samestat", lambda _a, _b: False)
        assert evidence_verify.resolve_verified_pdf_uri(
            seq_id, rec.locator, source_id=rec.source_id, base_dir=folder
        ) == (None, True)
        chk = evidence_verify.check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)
        assert chk["downloaded_count"] == 0
        assert (
            evidence_verify.load_verified_source_page_maps(seq_id, evidence, base_dir=folder) == {}
        )
        assert evidence_verify.load_verified_pdf_page_index_maps(
            seq_id, evidence, base_dir=folder
        ) == ({}, {})
        assert evidence_verify.load_verified_pdf_page_visual_metrics(
            seq_id, evidence, base_dir=folder
        ) == ({}, {})
        loaded_texts = evidence_verify.load_verified_source_texts(seq_id, evidence, base_dir=folder)
        assert loaded_texts.texts_by_source_id == {}
        assert any(b.code == "citation-unopened-source" for b in loaded_texts.disk_blockers)

    # 2) Mocked Windows NTFS junction on leaf PDF and parent directory refused
    real_is_junction = getattr(Path, "is_junction", None)
    for bad_junction_target in (pdf_path, pdf_path.parent):
        j_norm = os.path.normcase(os.path.normpath(str(bad_junction_target)))

        def _fake_is_junction(self: Path, target_norm: str = j_norm) -> bool:
            if os.path.normcase(os.path.normpath(str(self))) == target_norm:
                return True
            return bool(real_is_junction(self)) if callable(real_is_junction) else False

        with monkeypatch.context() as mp:
            mp.setattr(Path, "is_junction", _fake_is_junction, raising=False)
            assert evidence_verify.resolve_verified_pdf_uri(
                seq_id, rec.locator, source_id=rec.source_id, base_dir=folder
            ) == (None, True)
            assert (
                evidence_verify.check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)[
                    "downloaded_count"
                ]
                == 0
            )
            assert (
                evidence_verify.load_verified_source_page_maps(seq_id, evidence, base_dir=folder)
                == {}
            )
            assert evidence_verify.load_verified_pdf_page_index_maps(
                seq_id, evidence, base_dir=folder
            ) == ({}, {})
            assert evidence_verify.load_verified_pdf_page_visual_metrics(
                seq_id, evidence, base_dir=folder
            ) == ({}, {})

    # 3) Size cap enforced in load_verified_source_page_maps & load_verified_pdf_page_visual_metrics
    with monkeypatch.context() as mp:
        mp.setattr(evidence_verify, "MAX_PAGE_IMAGE_PDF_BYTES", 32)
        assert (
            evidence_verify.load_verified_source_page_maps(seq_id, evidence, base_dir=folder) == {}
        )
        assert evidence_verify.load_verified_pdf_page_visual_metrics(
            seq_id, evidence, base_dir=folder
        ) == ({}, {})
        assert (
            evidence_verify.check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)[
                "downloaded_count"
            ]
            == 0
        )

    # 4) POSIX FIFO named .pdf is refused without hanging in check_downloaded_pdfs and page maps
    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo_pdf = folder / "sources" / "fifo-source.pdf"
        os.mkfifo(fifo_pdf)
        try:
            fifo_ev = EvidenceCatalog(
                records=(
                    EvidenceRecord(
                        source_id="S9",
                        title="FIFO Source",
                        authors=("Doe, J.",),
                        year="2024",
                        locator="sources/fifo-source.pdf",
                    ),
                )
            )
            assert evidence_verify.resolve_verified_pdf_uri(
                seq_id, "sources/fifo-source.pdf", source_id="S9", base_dir=folder
            ) == (None, True)
            assert (
                evidence_verify.load_verified_source_page_maps(seq_id, fifo_ev, base_dir=folder)
                == {}
            )
            assert evidence_verify.load_verified_pdf_page_visual_metrics(
                seq_id, fifo_ev, base_dir=folder
            ) == ({}, {})
            chk_fifo = evidence_verify.check_downloaded_pdfs(seq_id, contract=None, base_dir=folder)
            assert "sources/fifo-source.pdf" not in chk_fifo["downloaded_files"]
        finally:
            fifo_pdf.unlink(missing_ok=True)
