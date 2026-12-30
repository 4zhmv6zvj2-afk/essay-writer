"""Auto-discovered security and sanitizer parity matrix across MCP tools, sanitizers, and path guards."""

from __future__ import annotations

import functools
import hashlib
import os
import re
import tempfile
import time
import unicodedata
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mcp.shared.exceptions import MCPError

from essay_writer.citations.pdf_io import read_confined_pdf_bytes
from essay_writer.diagnostics.pack_backup import backups_dir, verify_sequence_backup
from essay_writer.diagnostics.redaction import redact_text, scrub
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.engine.ui_access import (
    BIDI_CONTROL_CHARS,
    strip_invisible_format_chars,
)
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_NAMES,
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_NAMES,
    REVIEWER_TOOL_SPECS,
)
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    sanitize_student_text,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet_sanitize import (
    WRITING_SHEET_MARKER_PATTERNS,
    ZERO_WIDTH_RE,
    clean_writing_sheet_text,
    strip_writing_sheet_markers,
)
from essay_writer.workspace.paths import SETUP_DIRNAME, confine
from essay_writer.workspace.zip_guard import (
    ZipGuardError,
    ZipPolicy,
    open_zip_file_bounded,
    validate_zip_members,
)
from tests.helpers import setup_workspace

ToolActionKey = tuple[str, str | None]

MUTATING_ESSAY_ID_ACTIONS: Final[frozenset[ToolActionKey]] = frozenset(
    {
        ("essay_project", "delete"),
        ("essay_project", "export"),
        ("essay_intake", "save_contract"),
        ("essay_intake", "voice_profile_save"),
        ("essay_intake", "voice_profile_clear"),
        ("essay_intake", "upload_file"),
        ("essay_research", "search"),
        ("essay_research", "download_remaining"),
        ("essay_research", "summarize"),
        ("essay_research", "critical_review"),
        ("essay_research", "save_evidence"),
        ("essay_research", "add_pdf"),
        ("essay_research", "prune_evidence"),
        ("essay_research", "save_claim_graph"),
        ("essay_research", "approve_plan"),
        ("essay_draft", "writing_sheet_create"),
        ("essay_draft", "writing_sheet_import"),
        ("essay_draft", "writing_sheet_skip"),
        ("essay_draft", "next_section"),
        ("essay_draft", "commit_section"),
        ("essay_draft", "confirm_action"),
        ("essay_draft", "discard_action"),
        ("essay_draft", "acknowledge_word_count"),
        ("essay_compile", "approve_draft"),
        ("essay_compile", "compile"),
        ("essay_system", "backups"),
        ("essay_ui_writing_sheet", "save"),
        ("essay_ui_writing_sheet", "autosave"),
        ("essay_ui_writing_sheet", "skip"),
        ("essay_ui_draft_edit_sentence", None),
        ("essay_ui_draft_save_section", None),
        ("essay_ui_source_set_title_casing", None),
        ("essay_ui_source_set_manual_citation", None),
        ("essay_review", "record_verdict"),
    }
)

READONLY_OR_ARCHIVE_EXEMPT_ACTIONS: Final[frozenset[ToolActionKey]] = frozenset(
    {
        ("essay_project", "list"),
        ("essay_project", "create"),
        ("essay_project", "resume"),
        ("essay_project", "clone"),
        ("essay_project", "archive"),
        ("essay_project", "unarchive"),
        ("essay_project", "import"),
        ("essay_intake", "read_brief"),
        ("essay_intake", "voice_profile_read"),
        ("essay_research", "check_pdfs"),
        ("essay_research", "open_source"),
        ("essay_research", "snowball"),
        ("essay_research", "lint_claim_graph"),
        ("essay_draft", "gates"),
        ("essay_draft", "trim_check"),
        ("essay_compile", "preview"),
        ("essay_compile", "track_changes"),
        ("essay_system", "health"),
        ("essay_system", "setup"),
        ("essay_system", "update"),
        ("essay_system", "support_bundle"),
        ("essay_system", "copy_to_documents"),
        ("essay_system", "set_language"),
        ("camp_cite", "styles"),
        ("camp_cite", "generate"),
        ("camp_cite", "check"),
        ("camp_cite", "convert"),
        ("camp_cite", "extract_pdf"),
        ("essay_ui_sources_state", None),
        ("essay_ui_writing_sheet", "load"),
        ("essay_ui_draft_state", None),
        ("essay_ui_delete_archived", None),
        ("essay_review", "inspect"),
    }
)

_UI_SEQUENCE_ONLY_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "essay_ui_writing_sheet",
        "essay_ui_draft_edit_sentence",
        "essay_ui_draft_save_section",
        "essay_ui_source_set_title_casing",
        "essay_ui_source_set_manual_citation",
    }
)

_ANSI_OR_CONTROL_RE: Final[re.Pattern[str]] = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x9b[0-9;?]*[ -/]*[@-~]"
    r"|\x9d[^\x07\x9c\x1b]*(?:\x07|\x9c|\x1b\\)"
    r"|[\x07\x08\r\x1b\x9b\x9d\u2028\u2029]"
)

_HYP_SETTINGS = settings(max_examples=60, deadline=None, database=None)

_ZW_AND_BIDI_CHARS: Final[tuple[str, ...]] = (
    "\u200b",
    "\u200c",
    "\u200d",
    "\u2060",
    "\ufeff",
    "\u00ad",
    "\u180e",
    "\u061c",
    "\u200e",
    "\u200f",
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
)

_WRITING_SHEET_MARKERS: Final[tuple[str, ...]] = (
    "[instructions]",
    "[end instructions]",
    "[section guide]",
    "[end section guide]",
    "your draft:",
    "[type or click dictate here to write this section.]",
    "gptzero",
    "turnitin",
)


def _all_specs() -> tuple[Any, ...]:
    return (*ALL_WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)


def _discover_tool_actions() -> set[ToolActionKey]:
    discovered: set[ToolActionKey] = set()
    for spec in _all_specs():
        props = spec.input_schema.get("properties", {})
        action_prop = props.get("action")
        enum_vals = action_prop.get("enum") if isinstance(action_prop, Mapping) else None
        if isinstance(enum_vals, list) and enum_vals:
            for action in enum_vals:
                discovered.add((spec.name, str(action)))
        else:
            discovered.add((spec.name, None))
    return discovered


def _create_archived_essay_db(seq_dir: Path, seq_id: str) -> tuple[Path, str]:
    db_file = seq_dir / "sequence.db"
    store = SequenceStore(seq_id, db_path=db_file)
    store.initialize()
    contract_sha = store.save_contract(
        AssignmentContract(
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
    )
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256="b" * 64,
        title="Urban Green Space Study",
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
    store.mark_version_archived(saved.ir_sha256, actor="system")
    return db_file, saved.ir_sha256


@functools.lru_cache(maxsize=1)
def _archived_essay_template_db() -> tuple[bytes, str]:
    with tempfile.TemporaryDirectory() as tmp:
        db_file, ir_sha256 = _create_archived_essay_db(Path(tmp), "MOD7701-1")
        return db_file.read_bytes(), ir_sha256


def _seed_archived_essay(
    ws: Path,
    seq_id: str = "MOD7701-1",
) -> tuple[Path, Path, str]:
    module, raw_num = seq_id.rsplit("-", 1)
    mod_dir = ws / SETUP_DIRNAME / module
    seq_dir = mod_dir / "versions" / raw_num
    seq_dir.mkdir(parents=True, exist_ok=True)
    if seq_id == "MOD7701-1":
        db_bytes, ir_sha256 = _archived_essay_template_db()
        db_file = seq_dir / "sequence.db"
        db_file.write_bytes(db_bytes)
        return mod_dir, db_file, ir_sha256
    db_file, ir_sha256 = _create_archived_essay_db(seq_dir, seq_id)
    return mod_dir, db_file, ir_sha256


def _dummy_args_for(
    tool: str,
    action: str | None,
    essay_id: str,
    ir_sha256: str,
    *,
    backup_mode: str = "create",
) -> dict[str, Any]:
    args: dict[str, Any] = {"essay_id": essay_id}
    if action is not None:
        args["action"] = action
    extras: dict[ToolActionKey, dict[str, Any]] = {
        ("essay_project", "delete"): {"module": "MOD7701"},
        ("essay_intake", "save_contract"): {"question": "Overwrite?"},
        ("essay_intake", "voice_profile_save"): {"sample_text": "sample prose " * 20},
        ("essay_intake", "upload_file"): {"name": "notes.pdf"},
        ("essay_research", "search"): {"query": "parks health"},
        ("essay_research", "save_evidence"): {
            "records": [{"source_id": "S2", "title": "Title", "authors": ["Smith"], "year": "2020"}]
        },
        ("essay_research", "add_pdf"): {"source_path": "paper.pdf"},
        ("essay_research", "prune_evidence"): {"drop_source_ids": ["S1"]},
        ("essay_research", "save_claim_graph"): {
            "thesis_or_purpose": "Parks help.",
            "nodes": [
                {
                    "claim_id": "c1",
                    "section_id": "sec-1",
                    "claim_text": "Parks help.",
                    "rhetorical_move": "argument",
                }
            ],
        },
        ("essay_draft", "writing_sheet_import"): {"markdown": "# Intro\n- point"},
        ("essay_draft", "commit_section"): {
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Updated text.",
        },
        ("essay_draft", "confirm_action"): {"tx_id": "tx_dummy"},
        ("essay_draft", "discard_action"): {"tx_id": "tx_dummy"},
        ("essay_system", "backups"): (
            {"mode": "create"}
            if backup_mode == "create"
            else {"mode": "restore", "snapshot": "snap-1"}
        ),
        ("essay_ui_writing_sheet", "save"): {"notes": []},
        ("essay_ui_writing_sheet", "autosave"): {"notes": []},
        ("essay_ui_draft_edit_sentence", None): {
            "section_id": "sec-1",
            "sentence_id": "s1",
            "expected_ir_sha256": ir_sha256,
            "text": "Edited.",
        },
        ("essay_ui_draft_save_section", None): {
            "section_id": "sec-1",
            "expected_ir_sha256": ir_sha256,
            "markdown": "Edited section.",
        },
        ("essay_ui_source_set_title_casing", None): {
            "source_id": "S1",
            "title_casing": "sentence",
        },
        ("essay_ui_source_set_manual_citation", None): {
            "source_id": "S1",
            "in_text": "(Smith, 2020)",
            "reference_text": "Smith, A. (2020) Example reference.",
        },
        ("essay_review", "record_verdict"): {"passed": True, "ir_sha256": ir_sha256},
    }
    args.update(extras.get((tool, action), {}))
    return args


def _dispatch(tool: str, args: Mapping[str, Any]) -> Any:
    if tool in REVIEWER_TOOL_NAMES:
        return dispatch_reviewer_tool(tool, args)
    return dispatch_writer_tool(tool, args)


def _create_symlink_or_skip(link_path: Path, target_path: Path) -> None:
    try:
        link_path.symlink_to(target_path)
    except OSError as exc:
        pytest.skip(f"OS refused symlink creation: {exc}")


def _synthetic_secrets() -> list[tuple[str, str]]:
    return [
        ("sk" + "-or-v1-" + "a" * 20, "a" * 20),
        ("x" + "ai-" + "b" * 20, "b" * 20),
        ("AI" + "za" + "c" * 20, "c" * 20),
        ("gh" + "p_" + "d" * 20, "d" * 20),
        ("Bearer " + "syn" + "tok" + "9876543210", "syntok9876543210"),
        ("/Users/" + "privtestacct" + "/secret.pdf", "privtestacct"),
        ("C:\\Users\\" + "privtestacct" + "\\secret.pdf", "privtestacct"),
    ]


@pytest.mark.contract
def test_every_mcp_tool_action_is_classified() -> None:
    discovered = _discover_tool_actions()
    overlap = MUTATING_ESSAY_ID_ACTIONS & READONLY_OR_ARCHIVE_EXEMPT_ACTIONS
    assert not overlap, f"Actions listed in both classification sets: {sorted(overlap)}"
    classified = MUTATING_ESSAY_ID_ACTIONS | READONLY_OR_ARCHIVE_EXEMPT_ACTIONS
    unclassified = discovered - classified
    stale = classified - discovered
    assert not unclassified, (
        "Classify every new MCP (tool, action) in MUTATING_ESSAY_ID_ACTIONS or "
        f"READONLY_OR_ARCHIVE_EXEMPT_ACTIONS: {sorted(unclassified)}"
    )
    assert not stale, (
        f"Remove deleted MCP (tool, action) entries from classification sets: {sorted(stale)}"
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    ("tool", "action", "backup_mode"),
    [
        *(
            (tool, action, "create")
            for tool, action in sorted(MUTATING_ESSAY_ID_ACTIONS, key=lambda k: (k[0], k[1] or ""))
        ),
        ("essay_system", "backups", "restore"),
    ],
)
@pytest.mark.parametrize("target_id", ["MOD7701-1", "MOD7701", "mod7701"])
def test_mutating_actions_fail_closed_on_archived_essay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    action: str | None,
    backup_mode: str,
    target_id: str,
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    mod_dir, db_file, ir_sha = _seed_archived_essay(ws, "MOD7701-1")
    digest_before = hashlib.sha256(db_file.read_bytes()).hexdigest()
    entries_before = {p.relative_to(mod_dir).as_posix() for p in mod_dir.iterdir()}

    args = _dummy_args_for(tool, action, target_id, ir_sha, backup_mode=backup_mode)
    result = _dispatch(tool, args)
    sc = result.structured_content or {}

    assert sc.get("ok") is False, f"{tool}.{action}({target_id}) unexpectedly succeeded: {sc}"
    if tool in _UI_SEQUENCE_ONLY_TOOLS and target_id != "MOD7701-1":
        expected_code = "invalid-input"
    elif (tool, action) == ("essay_project", "delete") and target_id != "MOD7701-1":
        expected_code = "invalid-input"
    elif (
        tool == "essay_draft"
        and action in {"confirm_action", "discard_action"}
        and target_id != "MOD7701-1"
    ):
        expected_code = "tx-missing"
    else:
        expected_code = "version-archived-readonly"
    assert sc.get("error_code") == expected_code, (
        f"{tool}.{action}({target_id}) returned {sc.get('error_code')!r}, expected {expected_code!r}"
    )
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == digest_before
    entries_after = {p.relative_to(mod_dir).as_posix() for p in mod_dir.iterdir()}
    assert entries_after == entries_before, (
        f"{tool}.{action}({target_id}) wrote stray entries beside versions/: "
        f"{sorted(entries_after - entries_before)}"
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    ("tool", "args", "expected_code"),
    [
        ("essay_project", {"action": "delete", "module": "MOD7701"}, "version-archived-readonly"),
        ("essay_project", {"action": "delete", "module": "mod7701"}, "delete-preview-failed"),
        (
            "essay_draft",
            {"action": "confirm_action", "essay_id": "MOD7701"},
            "version-archived-readonly",
        ),
        (
            "essay_draft",
            {"action": "confirm_action", "essay_id": "mod7701"},
            "version-archived-readonly",
        ),
        (
            "essay_draft",
            {"action": "discard_action", "essay_id": "MOD7701"},
            "version-archived-readonly",
        ),
        (
            "essay_draft",
            {"action": "discard_action", "essay_id": "mod7701"},
            "version-archived-readonly",
        ),
    ],
)
def test_bare_module_archive_guard_without_dummy_targets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    args: Mapping[str, Any],
    expected_code: str,
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    mod_dir, db_file, _ir_sha = _seed_archived_essay(ws, "MOD7701-1")
    digest_before = hashlib.sha256(db_file.read_bytes()).hexdigest()
    entries_before = {p.relative_to(mod_dir).as_posix() for p in mod_dir.iterdir()}

    result = _dispatch(tool, args)
    sc = result.structured_content or {}
    assert sc.get("ok") is False
    assert sc.get("error_code") == expected_code, sc
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == digest_before
    assert {p.relative_to(mod_dir).as_posix() for p in mod_dir.iterdir()} == entries_before


@pytest.mark.contract
@pytest.mark.parametrize("bad_action", [123, None, ["list"], {"k": "v"}])
def test_non_string_action_returns_structured_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_action: Any,
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    checked = 0
    for spec in _all_specs():
        if "action" not in spec.input_schema.get("properties", {}):
            continue
        checked += 1
        try:
            result = _dispatch(spec.name, {"action": bad_action, "essay_id": "MOD7701-1"})
        except MCPError:
            continue
        sc = result.structured_content or {}
        assert sc.get("ok") is False, f"{spec.name} accepted non-string action={bad_action!r}: {sc}"
    assert checked > 0


@pytest.mark.contract
def test_strict_seat_isolation() -> None:
    assert ALL_WRITER_TOOL_NAMES
    assert REVIEWER_TOOL_NAMES
    for tool_name in ALL_WRITER_TOOL_NAMES:
        res = dispatch_reviewer_tool(tool_name, {"action": "list", "essay_id": "MOD7701-1"})
        sc = res.structured_content or {}
        assert sc.get("ok") is False, f"Reviewer seat allowed writer tool {tool_name}: {sc}"
        assert sc.get("error_code") == "writer-seat-only"
    for tool_name in REVIEWER_TOOL_NAMES:
        res = dispatch_writer_tool(tool_name, {"action": "inspect", "essay_id": "MOD7701-1"})
        sc = res.structured_content or {}
        assert sc.get("ok") is False, f"Writer seat allowed reviewer tool {tool_name}: {sc}"
        assert sc.get("error_code") == "reviewer-seat-required"


_WS_STRATEGY = st.lists(
    st.one_of(
        st.sampled_from(_WRITING_SHEET_MARKERS),
        st.sampled_from(_ZW_AND_BIDI_CHARS),
        st.text(alphabet="[]instructions end section guide your draft:.,; ", max_size=12),
    ),
    max_size=10,
).map("".join)


@_HYP_SETTINGS
@given(text=_WS_STRATEGY)
def test_writing_sheet_strip_markers_fixed_point(text: str) -> None:
    once = strip_writing_sheet_markers(text)
    twice = strip_writing_sheet_markers(once)
    assert once == twice
    assert ZERO_WIDTH_RE.search(once) is None
    assert not any(unicodedata.category(ch) == "Cf" or ch == "\u180e" for ch in once)
    assert not any(p.search(once) for p in WRITING_SHEET_MARKER_PATTERNS)


@_HYP_SETTINGS
@given(text=_WS_STRATEGY)
def test_writing_sheet_clean_text_fixed_point(text: str) -> None:
    try:
        once = clean_writing_sheet_text(text)
    except ValueError:
        return
    twice = clean_writing_sheet_text(once)
    assert once == twice
    assert ZERO_WIDTH_RE.search(once) is None
    assert not any(
        unicodedata.category(ch) == "Cf" or ch == "\u180e" or ch in BIDI_CONTROL_CHARS
        for ch in once
    )
    assert not any(p.search(once) for p in WRITING_SHEET_MARKER_PATTERNS)


@pytest.mark.contract
def test_writing_sheet_sanitize_strips_cf_bypasses_and_runs_linear_time() -> None:
    for sample, forbidden in (
        ("[ins\u2060tructions] Keep prose", "instructions"),
        ("[end\u00ad instructions] Keep prose", "instructions"),
        ("[section\u180eguide] Keep prose", "guide"),
    ):
        stripped = strip_writing_sheet_markers(sample)
        assert forbidden not in stripped.casefold()
        assert "Keep prose" in stripped
        assert not any(unicodedata.category(ch) == "Cf" or ch == "\u180e" for ch in stripped)

    for sample in ("Avoid gpt\u2060zero scores.", "Check turn\u00aditin or detector\u180e%."):
        cleaned = clean_writing_sheet_text(sample)
        assert "gptzero" not in cleaned.casefold()
        assert "turnitin" not in cleaned.casefold()
        assert "detector%" not in cleaned.casefold()
        assert not any(unicodedata.category(ch) == "Cf" or ch == "\u180e" for ch in cleaned)

    nested_markers = ("[end" * 3000) + "[instructions]" + ("instructions]" * 3000)
    nested_detector = ("detector " * 3000) + ("%" * 3000)
    nested_orig = ("originality " * 3000) + (".ai " * 3000)
    t0 = time.process_time()
    out_markers = strip_writing_sheet_markers(nested_markers)
    out_detector = clean_writing_sheet_text(nested_detector)
    out_orig = clean_writing_sheet_text(nested_orig)
    elapsed = time.process_time() - t0
    assert elapsed < 1.0, f"writing_sheet_sanitize exceeded linear-time budget: {elapsed:.3f}s"
    assert strip_writing_sheet_markers(out_markers) == out_markers
    assert not any(p.search(out_markers) for p in WRITING_SHEET_MARKER_PATTERNS)
    assert clean_writing_sheet_text(out_detector) == out_detector
    assert "detector" not in out_detector.casefold()
    assert clean_writing_sheet_text(out_orig) == out_orig
    assert "originality.ai" not in out_orig.casefold()

    # Five-deep nested placeholder markers around banned terms cannot bypass _BANNED_TERMS.
    deep_placeholder = (
        "detector "
        + ("[instructions]" * 0)
        + ("[end" * 6)
        + "[instructions]"
        + ("instructions]" * 6)
        + " %"
    )
    nested_placeholder_pair = (
        "originality " + ("[type or click dictate here to write this section.]" * 6) + " .ai"
    )
    interleaved_deep = "originality " + ("detector " * 6) + ("%" * 6) + " .ai"
    for payload in (deep_placeholder, nested_placeholder_pair, interleaved_deep):
        try:
            res = clean_writing_sheet_text(payload)
        except ValueError:
            continue
        assert clean_writing_sheet_text(res) == res
        assert "detector%" not in res.casefold().replace(" ", "")
        assert "originality.ai" not in res.casefold()
        assert not any(p.search(res) for p in WRITING_SHEET_MARKER_PATTERNS)


_REDACT_STRATEGY = st.lists(
    st.one_of(
        st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=16),
        st.sampled_from([pair[0] for pair in _synthetic_secrets()]),
    ),
    max_size=6,
).map(" ".join)


@_HYP_SETTINGS
@given(text=_REDACT_STRATEGY)
def test_redaction_idempotent_and_no_leak(text: str) -> None:
    secrets = _synthetic_secrets()
    scrubbed = scrub(text)
    redacted = redact_text(text)
    assert scrub(scrubbed) == scrubbed
    assert redact_text(redacted) == redacted
    for raw_token, needle in secrets:
        if raw_token in text:
            assert needle not in scrubbed
            assert needle not in redacted


@_HYP_SETTINGS
@given(text=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=80))
def test_strip_invisible_format_chars_idempotent(text: str) -> None:
    once = strip_invisible_format_chars(text)
    twice = strip_invisible_format_chars(once)
    assert once == twice
    assert not any(unicodedata.category(ch) == "Cf" or ch == "\u180e" for ch in once)


_STUDENT_TEXT_STRATEGY = st.lists(
    st.one_of(
        st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=16),
        st.sampled_from(
            [
                "\x1b[31mred\x1b[0m",
                "\x1b]0;title\x07ok",
                "\x9b31mred\x9b0m",
                "\x9d0;title\x9cok",
                "\x1b[\u200b31mred\x1b[0m",
                "\x1b\x1b[31m[0m",
                "\x1b",
                "\r",
                "\x08",
                "\x07",
                "\u2028",
                "\u2029",
                *_ZW_AND_BIDI_CHARS,
            ]
        ),
    ),
    max_size=8,
).map("".join)


@_HYP_SETTINGS
@given(text=_STUDENT_TEXT_STRATEGY)
def test_sanitize_student_text_idempotent_and_strips_controls(text: str) -> None:
    once = sanitize_student_text(text)
    twice = sanitize_student_text(once)
    assert once == twice
    assert _ANSI_OR_CONTROL_RE.search(once) is None
    assert not any(unicodedata.category(ch) == "Cf" or ch in BIDI_CONTROL_CHARS for ch in once)


@pytest.mark.contract
def test_sanitize_student_text_nested_and_8bit_ansi_cases() -> None:
    cases = (
        "\x1b[31mred\x1b[0m",
        "\x1b]0;title\x07hello",
        "\x9b31mred\x9b0m",
        "\x9d0;title\x9chello",
        "\x1b[\u200b31mred\x1b[0m",
        "\x1b[\x1b[31m0mhello",
        "abc\u202edef\u202c",
        "abc\u2066def\u2069",
        "abc\u200fdef\u200e",
        "abc\u061cdef",
        "line1\r\x08\x07\u2028\u2029line2",
    )
    for sample in cases:
        cleaned = sanitize_student_text(sample)
        assert sanitize_student_text(cleaned) == cleaned
        assert _ANSI_OR_CONTROL_RE.search(cleaned) is None
        assert not any(
            unicodedata.category(ch) == "Cf" or ch in BIDI_CONTROL_CHARS for ch in cleaned
        )


@pytest.mark.contract
@pytest.mark.parametrize("case", ["traversal", "nul", "symlink_outside", "dangling_symlink"])
def test_pdf_io_adversary_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4\noutside")
    if case == "traversal":
        assert read_confined_pdf_bytes(base / ".." / "outside.pdf", essay_id="MOD7701-1") is None
    elif case == "nul":
        with pytest.raises(ValueError):
            read_confined_pdf_bytes(str(base / "bad\x00.pdf"))
    elif case == "symlink_outside":
        link = base / "ext.pdf"
        _create_symlink_or_skip(link, outside)
        assert read_confined_pdf_bytes(link) is None
    else:
        link = base / "dangling.pdf"
        _create_symlink_or_skip(link, base / "missing.pdf")
        assert read_confined_pdf_bytes(link) is None


@pytest.mark.contract
@pytest.mark.parametrize("case", ["member_traversal", "nul", "symlink_outside", "dangling_symlink"])
def test_zip_guard_adversary_matrix(tmp_path: Path, case: str) -> None:
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside.zip"
    with zipfile.ZipFile(outside, "w") as zf:
        zf.writestr("safe.txt", b"ok")
    policy = ZipPolicy(
        max_archive_bytes=1024 * 1024,
        max_entries=10,
        max_total_uncompressed=1024 * 1024,
    )
    if case == "member_traversal":
        evil_zip = base / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.txt", b"nope")
        with open_zip_file_bounded(evil_zip, policy=policy) as opened:
            with pytest.raises(ZipGuardError):
                validate_zip_members(opened.archive, policy=policy, archive_len=opened.archive_len)
    elif case == "nul":
        with pytest.raises(ValueError):
            with open_zip_file_bounded(Path(os.path.join(str(base), "bad\x00.zip")), policy=policy):
                pass
    elif case == "symlink_outside":
        link = base / "ext.zip"
        _create_symlink_or_skip(link, outside)
        with pytest.raises(ZipGuardError):
            with open_zip_file_bounded(link, policy=policy):
                pass
    else:
        link = base / "dangling.zip"
        _create_symlink_or_skip(link, base / "missing.zip")
        with pytest.raises(ZipGuardError):
            with open_zip_file_bounded(link, policy=policy):
                pass


@pytest.mark.contract
@pytest.mark.parametrize(
    "case", ["traversal", "nul", "symlink_outside", "dangling_symlink_outside"]
)
def test_confine_adversary_matrix(tmp_path: Path, case: str) -> None:
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    if case == "traversal":
        with pytest.raises(ValueError):
            confine(base, "../escape")
    elif case == "nul":
        with pytest.raises(ValueError):
            confine(base, "bad\x00name.txt")
    elif case == "symlink_outside":
        link = base / "ext.txt"
        _create_symlink_or_skip(link, outside)
        with pytest.raises(ValueError):
            confine(base, "ext.txt")
    else:
        link = base / "dangling_ext.txt"
        _create_symlink_or_skip(link, tmp_path / "missing_outside.txt")
        with pytest.raises(ValueError):
            confine(base, "dangling_ext.txt")


@pytest.mark.contract
@pytest.mark.parametrize(
    "case", ["traversal", "nul", "absolute", "dotdot", "symlink_dir", "dangling_symlink_dir"]
)
def test_verify_sequence_backup_adversary_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    bdir = backups_dir("MOD7701-1")
    bdir.mkdir(parents=True, exist_ok=True)
    if case == "traversal":
        snap = "../escape"
    elif case == "nul":
        snap = "snap\x00evil"
    elif case == "absolute":
        snap = str(tmp_path / "outside")
    elif case == "dotdot":
        snap = ".."
    elif case == "symlink_dir":
        ext_dir = tmp_path / "ext_snap"
        ext_dir.mkdir()
        _create_symlink_or_skip(bdir / "sym-snap", ext_dir)
        snap = "sym-snap"
    else:
        _create_symlink_or_skip(bdir / "dangling-snap", bdir / "missing-target")
        snap = "dangling-snap"
    with pytest.raises(FileNotFoundError):
        verify_sequence_backup("MOD7701-1", snap)
