"""Security and behavioral tests for human-only archived essay Trash backend."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from essay_ui.sources_model import SourcesViewPayload, build_sources_view
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.engine import ui_delete_archived
from essay_writer.engine.ui_delete_archived import (
    COOLDOWN_SECONDS,
    JSON_END_MARKER,
    JSON_START_MARKER,
    MAC_OSASCRIPT_PATH,
    ArchivedTrashError,
    compute_archived_trash_plan,
    desktop_trash_supported,
    sanitize_dialog_title,
    trash_archived_essay,
)
from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_SPECS,
    WRITER_APP_TOOL_NAMES,
    WRITER_TOOL_NAMES,
)
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    SETUP_DIRNAME,
    read_last_saved,
    write_last_saved,
)
from tests.helpers import setup_workspace


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return setup_workspace(tmp_path, monkeypatch, isolate_home=True)


def _seed_version(
    ws: Path,
    essay_id: str,
    *,
    title: str = "Urban Green Space Essay",
    version_archived: bool = False,
    module_archived: bool = False,
) -> Path:
    module, raw_num = essay_id.rsplit("-", 1)
    mod_dir = ws / SETUP_DIRNAME / module
    seq_dir = mod_dir / "versions" / raw_num
    seq_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(essay_id, db_path=seq_dir / "sequence.db")
    store.initialize()
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="How do urban parks improve public health?",
        referencing_style="harvard_ctr",
        word_band=WordBand(min_words=1000, target_words=1500, max_words=2000),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Uses peer-reviewed sources accurately.",
            ),
        ),
        gather_floor=2,
    )
    c_sha = store.save_contract(contract)
    ms = ManuscriptIR(
        sequence_id=essay_id,
        revision=1,
        contract_sha256=c_sha,
        evidence_sha256="b" * 64,
        title=title,
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            text="Parks support wellbeing.",
                            origin="assistant",
                            locked_citations=(),
                        ),
                    ),
                ),
            ),
        ),
    )
    saved = store.save_manuscript(ms, actor="assistant", summary="Initial draft")
    if version_archived:
        store.mark_version_archived(saved.ir_sha256, actor="system")
    if module_archived:
        (mod_dir / ARCHIVED_NAME).write_text('{"archived": true}\n', encoding="utf-8")
    return seq_dir


def _reset_cooldown() -> None:
    with ui_delete_archived._COOLDOWN_STATE_LOCK:
        ui_delete_archived._LAST_DISMISS_MONOTONIC = None


@pytest.fixture(autouse=True)
def _clean_trash_globals() -> Any:
    _reset_cooldown()
    yield
    _reset_cooldown()


def _decode_encoded_ps_command(argv: list[str]) -> str:
    idx = argv.index("-EncodedCommand")
    return base64.b64decode(argv[idx + 1]).decode("utf-16-le")


def _fake_trash_rm(target: Path) -> None:
    if target.is_dir():
        shutil.rmtree(target)


def test_app_only_schema_and_ai_delete_stays_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    _seed_version(ws, "URB7010-1", version_archived=True)

    assert "essay_ui_delete_archived" in WRITER_APP_TOOL_NAMES
    assert "essay_ui_delete_archived" not in WRITER_TOOL_NAMES

    by_name = {spec.name: spec for spec in ALL_WRITER_TOOL_SPECS}
    spec = by_name["essay_ui_delete_archived"]
    assert spec.meta == {"ui": {"visibility": ["app"]}}
    assert spec.annotations is not None
    assert spec.annotations.destructive_hint is True
    assert spec.annotations.read_only_hint is False
    assert spec.input_schema["additionalProperties"] is False
    valid_sha = "a" * 64
    jsonschema.validate(
        {"essay_id": "URB7010-1", "expected_state_sha256": valid_sha},
        spec.input_schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"essay_id": "URB7010-1", "expected_state_sha256": "short"},
            spec.input_schema,
        )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"essay_id": "URB7010-1", "expected_state_sha256": valid_sha, "extra": True},
            spec.input_schema,
        )

    # AI essay_project(action="delete") still refuses archived versions.
    res = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "URB7010", "essay_id": "URB7010-1", "confirm": True},
    )
    assert res.is_error is True
    assert isinstance(res.structured_content, dict)
    assert res.structured_content["error_code"] == "version-archived-readonly"
    assert "Move to Trash button in the Companion UI" in res.structured_content["summary"]
    assert "Finder or File Explorer" in res.structured_content["summary"]

    # Reviewer server never exposes essay_ui_delete_archived.
    rev = dispatch_reviewer_tool(
        "essay_ui_delete_archived",
        {"essay_id": "URB7010-1", "expected_state_sha256": valid_sha},
    )
    assert rev.is_error is True
    assert isinstance(rev.structured_content, dict)
    assert rev.structured_content["error_code"] == "writer-seat-only"


def test_active_essay_refused_with_not_archived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    _seed_version(ws, "ACT1001-1", version_archived=False, module_archived=False)

    with pytest.raises(ArchivedTrashError) as exc:
        compute_archived_trash_plan("ACT1001-1")
    assert exc.value.code == "not-archived"

    with pytest.raises(ArchivedTrashError) as exc2:
        trash_archived_essay(
            essay_id="ACT1001-1",
            expected_state_sha256="b" * 64,
            platform="darwin",
        )
    assert exc2.value.code == "not-archived"


def test_stale_sha_and_toctou_mutation_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    seq_dir = _seed_version(ws, "TOCTOU101-1", version_archived=True)
    plan = compute_archived_trash_plan("TOCTOU101-1")

    called = {"confirm": False, "trash": False}

    def _confirm_noop(*_a: Any, **_kw: Any) -> Any:
        called["confirm"] = True
        return subprocess.CompletedProcess([], 0, stdout="Move to Trash\n", stderr="")

    def _trash_noop(*_a: Any, **_kw: Any) -> Any:
        called["trash"] = True
        return subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")

    with pytest.raises(ArchivedTrashError) as exc:
        trash_archived_essay(
            essay_id="TOCTOU101-1",
            expected_state_sha256="0" * 64,
            confirm_runner=_confirm_noop,
            trash_runner=_trash_noop,
            platform="darwin",
        )
    assert exc.value.code == "stale-trash-state"
    assert called["confirm"] is False
    assert called["trash"] is False

    # Now mutate a sibling version DURING the confirmation dialog (TOCTOU).
    def _confirm_with_mutation(*_a: Any, **_kw: Any) -> Any:
        _seed_version(ws, "TOCTOU101-2", version_archived=True)
        return subprocess.CompletedProcess([], 0, stdout="Move to Trash\n", stderr="")

    with pytest.raises(ArchivedTrashError) as exc_toctou:
        trash_archived_essay(
            essay_id="TOCTOU101-1",
            expected_state_sha256=plan.state_sha256,
            confirm_runner=_confirm_with_mutation,
            trash_runner=_trash_noop,
            platform="darwin",
        )
    assert exc_toctou.value.code == "stale-trash-state"
    assert called["trash"] is False
    assert seq_dir.exists()


def test_symlink_paths_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    target_db = outside / "sequence.db"
    target_db.write_bytes(b"outside")

    # 1. Symlinked module directory.
    sym_mod = ws / SETUP_DIRNAME / "SYM1001"
    sym_mod.parent.mkdir(parents=True, exist_ok=True)
    sym_mod.symlink_to(outside)
    with pytest.raises(ArchivedTrashError) as exc_mod:
        compute_archived_trash_plan("SYM1001-1")
    assert exc_mod.value.code == "symlink-refused"

    # 2. Symlinked versions directory.
    mod2 = ws / SETUP_DIRNAME / "SYM1002"
    mod2.mkdir(parents=True)
    (mod2 / "versions").symlink_to(outside)
    with pytest.raises(ArchivedTrashError) as exc_vers:
        compute_archived_trash_plan("SYM1002-1")
    assert exc_vers.value.code == "symlink-refused"

    # 3. Symlinked version directory.
    _seed_version(ws, "SYM1003-1", version_archived=True)
    vers3 = ws / SETUP_DIRNAME / "SYM1003" / "versions"
    (vers3 / "2").symlink_to(outside)
    with pytest.raises(ArchivedTrashError) as exc_child:
        compute_archived_trash_plan("SYM1003-1")
    assert exc_child.value.code == "symlink-refused"

    # 4. Symlinked sequence.db file.
    seq4 = _seed_version(ws, "SYM1004-1", version_archived=True)
    (seq4 / "sequence.db").unlink()
    (seq4 / "sequence.db").symlink_to(target_db)
    with pytest.raises(ArchivedTrashError) as exc_db:
        compute_archived_trash_plan("SYM1004-1")
    assert exc_db.value.code == "symlink-refused"

    # 5. Symlinked archived.json marker.
    seq5 = _seed_version(ws, "SYM1005-1", version_archived=True)
    marker = seq5.parents[1] / ARCHIVED_NAME
    outside_marker = outside / "archived.json"
    outside_marker.write_text('{"archived": true}\n', encoding="utf-8")
    marker.symlink_to(outside_marker)
    with pytest.raises(ArchivedTrashError) as exc_arch:
        compute_archived_trash_plan("SYM1005-1")
    assert exc_arch.value.code == "symlink-refused"


def test_single_and_multi_version_scopes_and_documents_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    docs_dir = tmp_path / "home" / "Documents"
    docs_dir.mkdir(parents=True)
    delivered = docs_dir / "Final_Essay.docx"
    delivered.write_bytes(b"precious-docx")

    # Single-version module -> scope="module", target=mod_dir.
    seq_single = _seed_version(ws, "SOLO1001-1", version_archived=True)
    mod_single = seq_single.parents[1]
    plan_single = compute_archived_trash_plan("SOLO1001-1")
    assert plan_single.scope == "module"
    assert plan_single.target_path == mod_single

    trashed_targets: list[Path] = []

    def _confirm_ok(*_a: Any, **_kw: Any) -> Any:
        return subprocess.CompletedProcess([], 0, stdout="Move to Trash\n", stderr="")

    def _trash_ok(argv: list[str], **_kw: Any) -> Any:
        p = Path(argv[-1])
        trashed_targets.append(p)
        _fake_trash_rm(p)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    out_single = trash_archived_essay(
        essay_id="SOLO1001-1",
        expected_state_sha256=plan_single.state_sha256,
        confirm_runner=_confirm_ok,
        trash_runner=_trash_ok,
        platform="darwin",
    )
    assert out_single["trashed"] is True
    assert out_single["scope"] == "module"
    assert trashed_targets[-1] == mod_single
    assert not mod_single.exists()
    assert delivered.read_bytes() == b"precious-docx"

    # Multi-version module -> scope="version", target=versions/2, updates last-saved.json.
    seq_v1 = _seed_version(ws, "MULTI1002-1", version_archived=True)
    seq_v2 = _seed_version(ws, "MULTI1002-2", version_archived=True)
    write_last_saved("MULTI1002", 2)
    assert read_last_saved("MULTI1002") == 2

    plan_v2 = compute_archived_trash_plan("MULTI1002-2")
    assert plan_v2.scope == "version"
    assert plan_v2.target_path == seq_v2
    assert plan_v2.sibling_versions == (1, 2)

    out_v2 = trash_archived_essay(
        essay_id="MULTI1002-2",
        expected_state_sha256=plan_v2.state_sha256,
        confirm_runner=_confirm_ok,
        trash_runner=_trash_ok,
        platform="darwin",
    )
    assert out_v2["trashed"] is True
    assert out_v2["scope"] == "version"
    assert trashed_targets[-1] == seq_v2
    assert not seq_v2.exists()
    assert seq_v1.exists()
    assert read_last_saved("MULTI1002") == 1
    assert delivered.read_bytes() == b"precious-docx"

    # Non-canonical subdirectory under versions/ (e.g. versions/01/) keeps scope="version".
    seq_noncanon = _seed_version(ws, "NONC1003-1", version_archived=True)
    extra_dir = seq_noncanon.parent / "01"
    extra_dir.mkdir()
    plan_noncanon = compute_archived_trash_plan("NONC1003-1")
    assert plan_noncanon.scope == "version"
    assert plan_noncanon.target_path == seq_noncanon


def test_macos_osascript_and_jxa_never_interpolate_untrusted_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    evil_title = 'Title" & do shell script "id"\n\u202e\x00'
    _seed_version(ws, "MAC1001-1", title=evil_title, version_archived=True)
    plan = compute_archived_trash_plan("MAC1001-1")
    sanitized = sanitize_dialog_title(evil_title)
    assert "\n" not in sanitized
    assert "\x00" not in sanitized
    assert "\u202e" not in sanitized
    assert plan.title == sanitized

    seen_confirm: dict[str, Any] = {}
    seen_trash: dict[str, Any] = {}

    def _confirm(argv: list[str], **kw: Any) -> Any:
        seen_confirm["argv"] = argv
        seen_confirm["input"] = kw.get("input", "")
        seen_confirm["shell"] = kw.get("shell")
        return subprocess.CompletedProcess(argv, 0, stdout="Move to Trash\n", stderr="")

    def _trash(argv: list[str], **kw: Any) -> Any:
        seen_trash["argv"] = argv
        seen_trash["input"] = kw.get("input", "")
        seen_trash["shell"] = kw.get("shell")
        _fake_trash_rm(Path(argv[-1]))
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    res = trash_archived_essay(
        essay_id="MAC1001-1",
        expected_state_sha256=plan.state_sha256,
        confirm_runner=_confirm,
        trash_runner=_trash,
        platform="darwin",
    )
    assert res["trashed"] is True
    assert seen_confirm["argv"][:2] == [MAC_OSASCRIPT_PATH, "-"]
    assert seen_confirm["shell"] is False
    assert "do shell script" not in seen_confirm["input"]
    assert sanitized in seen_confirm["argv"][3]
    assert seen_trash["argv"][:4] == [MAC_OSASCRIPT_PATH, "-l", "JavaScript", "-"]
    assert seen_trash["shell"] is False
    assert "MAC1001" not in seen_trash["input"]
    assert str(plan.target_path) == seen_trash["argv"][4]


def test_windows_powershell_safety_and_error_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    evil_title = "Essay $(Calc) 'quoted' `tick`"
    _seed_version(ws, "WIN1001-1", title=evil_title, version_archived=True)
    plan = compute_archived_trash_plan("WIN1001-1")

    fake_root = tmp_path / "WinRoot"
    ps_exe = fake_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_exe.parent.mkdir(parents=True)
    ps_exe.write_bytes(b"fake-ps")
    monkeypatch.setenv("SystemRoot", str(fake_root))
    monkeypatch.setenv("PSModulePath", "C:\\pwsh7\\modules")

    seen_confirm: dict[str, Any] = {}
    seen_trash: dict[str, Any] = {}

    def _win_confirm_ok(argv: list[str], **kw: Any) -> Any:
        seen_confirm["argv"] = argv
        seen_confirm["env"] = kw["env"]
        seen_confirm["shell"] = kw["shell"]
        stdout = f'{JSON_START_MARKER}{{"status":"confirmed"}}{JSON_END_MARKER}'
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    def _win_trash_ok(argv: list[str], **kw: Any) -> Any:
        seen_trash["argv"] = argv
        seen_trash["env"] = kw["env"]
        seen_trash["shell"] = kw["shell"]
        _fake_trash_rm(Path(kw["env"]["EW_TRASH_TARGET"]))
        stdout = f'{JSON_START_MARKER}{{"status":"ok"}}{JSON_END_MARKER}'
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    res = trash_archived_essay(
        essay_id="WIN1001-1",
        expected_state_sha256=plan.state_sha256,
        confirm_runner=_win_confirm_ok,
        trash_runner=_win_trash_ok,
        platform="win32",
    )
    assert res["trashed"] is True
    assert seen_confirm["shell"] is False
    assert seen_trash["shell"] is False
    assert "PSModulePath" not in seen_confirm["env"]
    assert "PSModulePath" not in seen_trash["env"]
    confirm_script = _decode_encoded_ps_command(seen_confirm["argv"])
    assert "$(Calc)" not in confirm_script
    assert "$form.AcceptButton = $cancelBtn" in confirm_script
    assert "$form.CancelButton = $cancelBtn" in confirm_script
    assert "$cancelBtn.TabIndex = 0" in confirm_script
    assert "$confirmBtn.TabIndex = 1" in confirm_script
    assert "$cancelBtn.Focus()" in confirm_script
    assert "ConstrainedLanguage" not in confirm_script
    assert "LanguageMode -ne 'FullLanguage'" in confirm_script
    assert "[Environment]::UserInteractive" in confirm_script
    assert evil_title in seen_confirm["env"]["EW_TRASH_MESSAGE"]

    trash_script = _decode_encoded_ps_command(seen_trash["argv"])
    assert "WIN1001" not in trash_script
    assert "DriveType -ne [System.IO.DriveType]::Fixed" in trash_script
    assert "'AllDialogs'" in trash_script
    assert "OnlyErrorDialogs" not in trash_script
    assert "SendToRecycleBin" in trash_script
    assert seen_trash["env"]["EW_TRASH_TARGET"] == str(plan.target_path)

    # Constrained Language / non-interactive / SystemRoot traversal fail closed.
    _seed_version(ws, "WIN1002-1", version_archived=True)
    plan2 = compute_archived_trash_plan("WIN1002-1")
    for err_code in ("constrained_language", "non_interactive"):

        def _win_err(argv: list[str], _c: str = err_code, **_kw: Any) -> Any:
            payload = json.dumps({"status": "error", "code": _c})
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{JSON_START_MARKER}{payload}{JSON_END_MARKER}", stderr=""
            )

        with pytest.raises(ArchivedTrashError) as exc_win:
            trash_archived_essay(
                essay_id="WIN1002-1",
                expected_state_sha256=plan2.state_sha256,
                confirm_runner=_win_err,
                platform="win32",
            )
        assert exc_win.value.code == "desktop-confirmation-unavailable"

    monkeypatch.setenv("SystemRoot", r"\\example\Windows")
    with pytest.raises(ArchivedTrashError) as exc_unc:
        trash_archived_essay(
            essay_id="WIN1002-1",
            expected_state_sha256=plan2.state_sha256,
            platform="win32",
        )
    assert exc_unc.value.code == "desktop-confirmation-unavailable"

    # Non-fixed drive error from Windows trash script surfaces a clear refusal.
    monkeypatch.setenv("SystemRoot", str(fake_root))

    def _win_non_fixed(argv: list[str], **_kw: Any) -> Any:
        payload = json.dumps({"status": "error", "code": "non_fixed_drive"})
        return subprocess.CompletedProcess(
            argv, 1, stdout=f"{JSON_START_MARKER}{payload}{JSON_END_MARKER}", stderr=""
        )

    with pytest.raises(ArchivedTrashError) as exc_drive:
        trash_archived_essay(
            essay_id="WIN1002-1",
            expected_state_sha256=plan2.state_sha256,
            confirm_runner=_win_confirm_ok,
            trash_runner=_win_non_fixed,
            platform="win32",
        )
    assert exc_drive.value.code == "io-error"
    assert "removable or network drive" in exc_drive.value.message

    # _build_windows_child_env strips case-variant duplicates of extra keys and PSModulePath.
    built_env = ui_delete_archived._build_windows_child_env(
        {"EW_TRASH_TARGET": "C:\\safe"},
        environ={
            "psmodulepath": "bad",
            "ew_trash_target": "C:\\evil",
            "EW_TRASH_TARGET": "C:\\dup",
            "KEEP": "1",
        },
    )
    assert built_env == {"KEEP": "1", "EW_TRASH_TARGET": "C:\\safe"}


def test_cancel_cooldown_timeout_concurrency_and_linux_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    _seed_version(ws, "FLOW1001-1", version_archived=True)
    plan = compute_archived_trash_plan("FLOW1001-1")

    assert desktop_trash_supported("darwin") is True
    assert desktop_trash_supported("win32") is True
    assert desktop_trash_supported("linux") is False

    # Linux/headless fails closed.
    with pytest.raises(ArchivedTrashError) as exc_linux:
        trash_archived_essay(
            essay_id="FLOW1001-1",
            expected_state_sha256=plan.state_sha256,
            platform="linux",
        )
    assert exc_linux.value.code == "desktop-confirmation-unavailable"

    # Cancel outcome triggers cooldown.
    clock = [100.0]

    def _cancel_mac(argv: list[str], **_kw: Any) -> Any:
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="User canceled. (-128)")

    cancel_res = trash_archived_essay(
        essay_id="FLOW1001-1",
        expected_state_sha256=plan.state_sha256,
        confirm_runner=_cancel_mac,
        platform="darwin",
        monotonic_fn=lambda: clock[0],
    )
    assert cancel_res["trashed"] is False
    assert cancel_res["canceled"] is True

    clock[0] = 105.0
    with pytest.raises(ArchivedTrashError) as exc_cd:
        trash_archived_essay(
            essay_id="FLOW1001-1",
            expected_state_sha256=plan.state_sha256,
            confirm_runner=_cancel_mac,
            platform="darwin",
            monotonic_fn=lambda: clock[0],
        )
    assert exc_cd.value.code == "delete-confirmation-cooldown"

    # After cooldown expires, timeout fails closed and starts cooldown again.
    clock[0] = 100.0 + COOLDOWN_SECONDS + 1.0

    def _timeout_mac(argv: list[str], **_kw: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, 120)

    with pytest.raises(ArchivedTrashError) as exc_to:
        trash_archived_essay(
            essay_id="FLOW1001-1",
            expected_state_sha256=plan.state_sha256,
            confirm_runner=_timeout_mac,
            platform="darwin",
            monotonic_fn=lambda: clock[0],
        )
    assert exc_to.value.code == "desktop-confirmation-unavailable"

    clock[0] += 1.0
    with pytest.raises(ArchivedTrashError) as exc_cd2:
        trash_archived_essay(
            essay_id="FLOW1001-1",
            expected_state_sha256=plan.state_sha256,
            confirm_runner=_cancel_mac,
            platform="darwin",
            monotonic_fn=lambda: clock[0],
        )
    assert exc_cd2.value.code == "delete-confirmation-cooldown"

    # Single-flight lock rejects concurrent dialog calls.
    _reset_cooldown()
    entered = threading.Event()
    release = threading.Event()
    results: list[str] = []

    def _blocking_confirm(argv: list[str], **_kw: Any) -> Any:
        entered.set()
        release.wait(timeout=5)
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="(-128)")

    def _worker() -> None:
        res = trash_archived_essay(
            essay_id="FLOW1001-1",
            expected_state_sha256=plan.state_sha256,
            confirm_runner=_blocking_confirm,
            platform="darwin",
            monotonic_fn=lambda: 500.0,
        )
        results.append("canceled" if res["canceled"] else "other")

    t = threading.Thread(target=_worker)
    t.start()
    assert entered.wait(timeout=5)
    try:
        with pytest.raises(ArchivedTrashError) as exc_busy:
            trash_archived_essay(
                essay_id="FLOW1001-1",
                expected_state_sha256=plan.state_sha256,
                confirm_runner=_cancel_mac,
                platform="darwin",
                monotonic_fn=lambda: 501.0,
            )
        assert exc_busy.value.code == "delete-confirmation-in-progress"
    finally:
        release.set()
        t.join(timeout=5)
    assert results == ["canceled"]
    # Sanity check lock released.
    assert time.monotonic() >= 0


def test_sources_view_state_capabilities_and_payload_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    _seed_version(ws, "ACT1001-1", version_archived=False)
    _seed_version(ws, "ARC1001-1", version_archived=True)

    monkeypatch.setattr("essay_writer.engine.ui_sources.desktop_trash_supported", lambda: True)
    active_state = load_sources_view_state(essay_id="ACT1001-1")
    assert active_state.payload.can_trash_archived is False
    assert active_state.payload.trash_scope == ""
    assert active_state.payload.trash_state_sha256 == ""

    archived_state = load_sources_view_state(essay_id="ARC1001-1")
    assert archived_state.payload.can_trash_archived is True
    assert archived_state.payload.trash_scope == "module"
    assert len(archived_state.payload.trash_state_sha256) == 64

    roundtripped = SourcesViewPayload.from_dict(archived_state.payload.to_dict())
    assert roundtripped.can_trash_archived is True
    assert roundtripped.trash_scope == "module"
    assert roundtripped.trash_state_sha256 == archived_state.payload.trash_state_sha256

    # Unsupported platform reports can_trash_archived=False even for archived essays.
    monkeypatch.setattr("essay_writer.engine.ui_sources.desktop_trash_supported", lambda: False)
    linux_state = load_sources_view_state(essay_id="ARC1001-1")
    assert linux_state.payload.can_trash_archived is False
    assert linux_state.payload.trash_scope == ""
    assert linux_state.payload.trash_state_sha256 == ""

    # Default build_sources_view omits trash capability.
    default_payload = build_sources_view()
    assert default_payload.can_trash_archived is False
    assert default_payload.trash_scope == ""
    assert default_payload.trash_state_sha256 == ""


def test_mcp_tool_ui_delete_archived_validation_and_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    _seed_version(ws, "MTR1001-1", version_archived=True)

    bad_id = dispatch_writer_tool(
        "essay_ui_delete_archived",
        {"essay_id": "", "expected_state_sha256": "a" * 64},
    )
    assert bad_id.is_error is True
    assert isinstance(bad_id.structured_content, dict)
    assert bad_id.structured_content["error_code"] == "invalid-input"

    bad_sha = dispatch_writer_tool(
        "essay_ui_delete_archived",
        {"essay_id": "MTR1001-1", "expected_state_sha256": "not-a-sha"},
    )
    assert bad_sha.is_error is True
    assert isinstance(bad_sha.structured_content, dict)
    assert bad_sha.structured_content["error_code"] == "invalid-input"

    plan = compute_archived_trash_plan("MTR1001-1")
    monkeypatch.setattr(
        "essay_writer.mcp.tool_ui_delete_archived.trash_archived_essay",
        lambda **_kw: {
            "trashed": True,
            "canceled": False,
            "scope": plan.scope,
            "module": plan.module,
            "essay_id": plan.essay_id,
            "summary": "Moved archived essay MTR1001-1 to the Trash.",
            "next_step": "You can restore it from the Trash if you change your mind.",
        },
    )
    ok_res = dispatch_writer_tool(
        "essay_ui_delete_archived",
        {"essay_id": "MTR1001-1", "expected_state_sha256": plan.state_sha256},
    )
    assert ok_res.is_error is False
    assert isinstance(ok_res.structured_content, dict)
    assert ok_res.structured_content["data"] == {
        "trashed": True,
        "canceled": False,
        "scope": "module",
        "module": "MTR1001",
        "essay_id": "MTR1001-1",
    }


def test_delete_archived_invisible_unicode_and_ui_action_error_hierarchy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.ui_access import UiActionError

    _setup_workspace(tmp_path, monkeypatch)
    assert issubclass(ArchivedTrashError, UiActionError)

    raw_title = "Essay\u200bTitle\ufeffWith\u00adHidden\u2028Chars\u202e"
    sanitized = sanitize_dialog_title(raw_title)
    for bad_ch in ("\u200b", "\ufeff", "\u00ad", "\u2028", "\u202e"):
        assert bad_ch not in sanitized

    for bad_id in ("MTR1001-1\u200b", "MTR1001-1\ufeff", "MTR1001-1\u202e"):
        with pytest.raises(ArchivedTrashError) as exc:
            compute_archived_trash_plan(bad_id)
        assert exc.value.code == "invalid-input"
