"""Known paths — ResearchDrive research stays on the allowlist."""

import json
import os
from pathlib import Path

import pytest
from helpers import ESSAY, OTHER, open_sequence, write_upload

from essay_writer.brief import assignment_gate
from essay_writer.research.saved_sources import _file_digest, _resolve_note, note_file
from essay_writer.word import essay_draft
from essay_writer.word.essay_draft import gathered_pdfs, ship_4b
from essay_writer.workspace import durable, known_paths, paths, setup_adoption
from essay_writer.workspace.confirm import guard_write_door
from essay_writer.workspace.durable import repo_root
from essay_writer.workspace.known_paths import (
    KNOWN_PATHS_LINE,
    allow_research_path,
    is_roam_root,
    known_recorded_paths,
)

REPO = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def test_research_overlays_carry_the_allowlist():
    assert "code checkout" in KNOWN_PATHS_LINE
    assert "Essay-writer/<module>/" in KNOWN_PATHS_LINE
    assert "uploads/<module>/" in KNOWN_PATHS_LINE
    assert "download list" in KNOWN_PATHS_LINE
    assert "known project file" in KNOWN_PATHS_LINE
    assert "local subject notes" in KNOWN_PATHS_LINE
    assert "Do not search the home folder, whole Documents, or whole Volumes" in KNOWN_PATHS_LINE
    assert "Do not invent a student folder path." in KNOWN_PATHS_LINE
    assert "not a student save" in KNOWN_PATHS_LINE

    blocked = guard_write_door(
        repo_root() / "src" / "essay_writer" / "workspace" / "known_paths.py"
    )
    assert blocked is not None
    assert blocked["refused"] == "repo-not-save"


def test_allowlist_accepts_known_paths_and_refuses_the_rest(workspace, tmp_path):
    seq = open_sequence()
    code = repo_root() / "src" / "essay_writer" / "workspace" / "known_paths.py"
    reading = allow_research_path(seq, str(code))
    assert reading["allowed"] is True
    assert reading["kind"] == "repo"
    saving = allow_research_path(seq, str(code), save=True)
    assert saving["allowed"] is False
    assert saving["kind"] == "repo-not-save"

    workflow = workspace / "Essay-writer" / ESSAY / "brief.md"
    workflow.parent.mkdir(parents=True, exist_ok=True)
    workflow.write_text("brief", encoding="utf-8")
    assert allow_research_path(seq, str(workflow))["kind"] == "workflow"

    upload = workspace / "uploads" / ESSAY / "paper.pdf"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(PDF)
    assert allow_research_path(seq, f"uploads/{ESSAY}/paper.pdf")["kind"] == "uploads"
    assert gathered_pdfs(seq, [{"locator": f"uploads/{ESSAY}/paper.pdf"}]) == [upload.resolve()]

    kb1 = workspace / "KB1" / ESSAY / "note.md"
    kb1.parent.mkdir(parents=True)
    kb1.write_text("note", encoding="utf-8")
    assert allow_research_path(seq, str(kb1))["kind"] == "kb1"
    kb1_essay = workspace / "KB1" / "Essay-writer" / ESSAY / "note.md"
    kb1_essay.parent.mkdir(parents=True)
    kb1_essay.write_text("note", encoding="utf-8")
    assert allow_research_path(seq, str(kb1_essay))["kind"] == "kb1"
    other_kb1 = workspace / "KB1" / OTHER / "note.md"
    other_kb1.parent.mkdir(parents=True)
    other_kb1.write_text("note", encoding="utf-8")
    assert allow_research_path(seq, str(other_kb1))["allowed"] is False

    named = tmp_path / "Documents" / "behind-the-runway.pdf"
    named.parent.mkdir()
    named.write_bytes(PDF)
    stray = named.parent / "other-runway-paper.pdf"
    stray.write_bytes(PDF)
    state = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "download-run.json"
    state.write_text(
        json.dumps(
            {
                "attempts": {},
                "seen_urls": [],
                "failures": [
                    {
                        "url": "https://example.test/runway",
                        "title": "Behind the runway",
                        "path": str(named),
                    }
                ],
                "papers": [],
            }
        ),
        encoding="utf-8",
    )
    listed = allow_research_path(seq, str(named))
    assert listed["allowed"] is False
    assert listed["kind"] == "invented"
    assert allow_research_path(seq, str(stray))["kind"] == "invented"
    assert gathered_pdfs(seq, [{"locator": str(named)}, {"locator": str(stray)}]) == []

    invented = tmp_path / "StudentEssays" / "paper.pdf"
    invented.parent.mkdir()
    invented.write_bytes(PDF)
    assert allow_research_path(seq, str(invented))["kind"] == "invented"

    roam_cases = [Path.home(), Path.home() / "Documents"]
    if os.name != "nt":
        roam_cases.extend([Path("/Volumes"), Path("/Volumes/ResearchDrive")])
    else:
        anchor = Path(Path.home().anchor)
        assert is_roam_root(anchor) is True
        refused_anchor = allow_research_path(seq, str(anchor))
        assert refused_anchor["allowed"] is False
        assert refused_anchor["kind"] == "invented"
        refused_vol = allow_research_path(seq, str(Path("/Volumes")))
        assert refused_vol["allowed"] is False
        assert refused_vol["kind"] == "invented"
    for raw in roam_cases:
        assert is_roam_root(raw) is True
        refused = allow_research_path(seq, str(raw))
        assert refused["allowed"] is False
        assert refused["kind"] == "roam"


def test_saved_sources_and_ship_4b_confine_notes_to_reviews(workspace, tmp_path):
    seq = open_sequence()
    outside = tmp_path / "secret.md"
    outside.write_text("TOP SECRET\n", encoding="utf-8")

    assert _resolve_note(str(outside), seq) is None
    assert _resolve_note("../../secret.md", seq) is None
    assert _resolve_note(f"Essay-writer/{ESSAY}/versions/1/setup.secrets.json", seq) is None
    assert note_file({"note": str(outside)}, seq) is None
    assert _file_digest(str(outside), seq) == ""

    # Poisoned sources.json cannot escape output/reviews during ship_4b
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    sources_file = seq_dir / "sources.json"
    sources_file.write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "source_id": "S1",
                        "title": "Paper",
                        "author": "Smith, J.",
                        "year": "2020",
                        "note": str(outside),
                    }
                ],
                "gap": "",
            }
        ),
        encoding="utf-8",
    )
    # ship_4b ignores out-of-reviews reuse path and creates its own confined review instead
    upload = workspace / "uploads" / ESSAY / "paper.pdf"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(PDF)
    shipped = ship_4b(
        seq,
        [
            {
                "id": "S1",
                "title": "Paper",
                "author": "Smith, J.",
                "year": "2020",
                "locator": f"uploads/{ESSAY}/paper.pdf",
            }
        ],
        None,
    )
    assert shipped.get("blocked") is not True
    assert outside.read_text(encoding="utf-8") == "TOP SECRET\n"
    assert not (tmp_path / "secret.docx").exists()


def test_known_paths_blocks_poisoned_fields_and_save_bypass(workspace, tmp_path):
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    other_pdf = workspace / "uploads" / OTHER / "other.pdf"
    other_pdf.parent.mkdir(parents=True, exist_ok=True)
    other_pdf.write_bytes(PDF)
    outside_doc = tmp_path / "outside.pdf"
    outside_doc.write_bytes(PDF)
    secret_file = workspace / "Essay-writer" / "setup.secrets.json"
    secret_file.write_text('{"CONSENSUS_API_KEY":"x"}\n', encoding="utf-8")

    (seq_dir / "state.json").write_text(
        json.dumps(
            {
                "industry": [{"locator": str(outside_doc)}],
                "host_voice": {"path": str(other_pdf)},
                "saved_pack": {"file": str(secret_file)},
                "research": {
                    "summary": {
                        "sources": [
                            {"locator": str(other_pdf)},
                            {"locator": str(secret_file)},
                            {"locator": str(outside_doc)},
                        ]
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    recorded = known_recorded_paths(seq)
    assert other_pdf.resolve() not in recorded
    assert secret_file.resolve() not in recorded
    assert outside_doc.resolve() not in recorded
    # External recorded paths and secret files cannot be read or saved.
    assert allow_research_path(seq, str(outside_doc), save=False)["allowed"] is False
    assert allow_research_path(seq, str(outside_doc), save=True)["allowed"] is False
    assert allow_research_path(seq, str(secret_file), save=False)["allowed"] is False


def test_paths_rejects_traversal_and_untrusted_legacy_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for bad in (
        "../MOD1004AA",
        "MOD1004AA/1",
        "MOD1004AA\\1",
        "MOD1004AA\x00x",
        ".hidden",
        "C:MOD",
    ):
        with pytest.raises(ValueError):
            paths.module_code(bad)
        with pytest.raises(ValueError):
            paths.essay_dir(bad)
        with pytest.raises(ValueError):
            paths.work_dir(bad)
    assert paths.module_code("MOD1004AA-1") == "MOD1004AA"
    assert paths.module_code("setup") == "setup"
    assert paths.module_code("handoff-import-MOD1004AA") == "handoff-import-MOD1004AA"

    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    trap_dl = fake_home / "Downloads" / "app"
    trap_dl.mkdir(parents=True)
    (fake_home / "Downloads" / "setup.json").write_text(
        json.dumps({"app_path": str(trap_dl)}), encoding="utf-8"
    )
    trap_sub = fake_home / "not-essay-writer-trap"
    trap_sub.mkdir(parents=True)
    (fake_home / "setup.json").write_text(json.dumps({"app_path": str(trap_sub)}), encoding="utf-8")
    assert setup_adoption.legacy_beside_setup() is None


def test_assignment_gate_and_known_paths_confinement(workspace: Path, tmp_path: Path) -> None:
    seq1 = open_sequence()
    open_sequence()

    # 1. assignment_gate._scheme_file ignores symlinks and passes essay_id confinement
    scheme_real = tmp_path / "outside-scheme.txt"
    scheme_real.write_text("secret rubric", encoding="utf-8")
    mod_folder = workspace / "Essay-writer" / ESSAY
    (mod_folder / "mark-scheme.txt").symlink_to(scheme_real)
    assert assignment_gate._scheme_file(seq1) == ""

    # 2. known_paths excludes sibling sequence versions/<other> and _gathered_texts skips external files
    seq2_note = workspace / "Essay-writer" / ESSAY / "versions" / "2" / "tracking" / "notes.md"
    seq2_note.parent.mkdir(parents=True, exist_ok=True)
    seq2_note.write_text("sibling secret note", encoding="utf-8")
    assert known_paths.allow_research_path(seq1, str(seq2_note), save=False)["allowed"] is False

    external_doc = tmp_path / "outside.txt"
    external_doc.write_text("outside body", encoding="utf-8")
    assert essay_draft._gathered_texts(seq1, [{"locator": str(external_doc)}]) == {}


def test_m07_m08_known_paths_repo_fallback_and_case_insensitive_versions(
    workspace, tmp_path, monkeypatch
) -> None:
    write_upload(workspace)
    seq1 = open_sequence()
    seq2 = open_sequence()
    assert seq1 != seq2

    # Mixed-case "VeRsIoNs" sibling sequence path must be blocked
    sibling_upper = (
        workspace / "Essay-writer" / ESSAY / "VeRsIoNs" / "2" / "tracking" / "stage.json"
    )
    sibling_upper.parent.mkdir(parents=True, exist_ok=True)
    sibling_upper.write_text("{}\n", encoding="utf-8")
    assert known_paths._is_cross_essay_product_path(seq1, sibling_upper) is True

    # Simulate workspace == repo_root() fallback
    fake_repo = workspace
    (fake_repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (fake_repo / "src" / "essay_writer").mkdir(parents=True, exist_ok=True)
    (fake_repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    monkeypatch.setattr(durable, "repo_root", lambda: fake_repo)

    assert known_paths.allow_research_path(seq1, str(fake_repo / ".env"))["allowed"] is False
    assert (
        known_paths.allow_research_path(seq1, str(fake_repo / "Essay-writer" / "incident.jsonl"))[
            "allowed"
        ]
        is False
    )
    assert known_paths.allow_research_path(seq1, str(sibling_upper))["allowed"] is False


def test_known_paths_isolates_kb1_versions_and_rejects_dot_segments(workspace: Path) -> None:
    seq1 = open_sequence()
    seq2 = open_sequence()
    assert seq1 != seq2

    # 1. KB1/<module>/versions/<other> (and mixed case, and KB1/Essay-writer/<module>/versions/<other>)
    kb1_seq1 = workspace / "KB1" / ESSAY / "versions" / "1" / "note.md"
    kb1_seq2 = workspace / "KB1" / ESSAY / "versions" / "2" / "note.md"
    kb1_seq2_mixed = workspace / "KB1" / ESSAY / "VeRsIoNs" / "2" / "note.md"
    kb1_ew_seq2 = workspace / "KB1" / "Essay-writer" / ESSAY / "versions" / "2" / "note.md"
    kb1_shared = workspace / "KB1" / ESSAY / "shared.md"
    for target in (kb1_seq1, kb1_seq2, kb1_seq2_mixed, kb1_ew_seq2, kb1_shared):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("note\n", encoding="utf-8")

    assert known_paths._is_cross_essay_product_path(seq1, kb1_seq2) is True
    assert known_paths._is_cross_essay_product_path(seq1, kb1_seq2_mixed) is True
    assert known_paths._is_cross_essay_product_path(seq1, kb1_ew_seq2) is True
    assert known_paths.allow_research_path(seq1, str(kb1_seq2))["allowed"] is False
    assert known_paths.allow_research_path(seq1, str(kb1_seq2_mixed))["allowed"] is False
    assert known_paths.allow_research_path(seq1, str(kb1_ew_seq2))["allowed"] is False
    assert known_paths.allow_research_path(seq1, str(kb1_seq1))["allowed"] is True
    assert known_paths.allow_research_path(seq1, str(kb1_shared))["allowed"] is True

    # 2. Dot-prefixed segments inside product roots (.drafts/, .hidden, .obsidian) are rejected
    dot_targets = (
        workspace / "Essay-writer" / ESSAY / "versions" / "1" / ".drafts" / "card.json",
        workspace / "Essay-writer" / ESSAY / ".delete-drafts" / "draft.json",
        workspace / "uploads" / ESSAY / ".hidden.pdf",
        workspace / "KB1" / ESSAY / ".obsidian" / "workspace.json",
    )
    for target in dot_targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("hidden\n", encoding="utf-8")
        assert known_paths.allow_research_path(seq1, str(target), save=False)["allowed"] is False
        assert known_paths.allow_research_path(seq1, str(target), save=True)["allowed"] is False


def test_known_paths_reads_live_roots_once_per_call(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    ws1 = workspace
    ws2 = tmp_path / "ws2"
    kb1_2 = tmp_path / "kb1_2"
    f1 = ws1 / "Essay-writer" / ESSAY / "brief.md"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text("brief 1\n", encoding="utf-8")
    f2 = ws2 / "Essay-writer" / ESSAY / "brief.md"
    f2.parent.mkdir(parents=True, exist_ok=True)
    f2.write_text("brief 2\n", encoding="utf-8")

    active_ws = ws1
    active_kb1 = ws1 / "KB1"
    calls = {"ws": 0, "kb1": 0}

    def fake_ws() -> Path:
        calls["ws"] += 1
        return active_ws

    def fake_kb1() -> Path:
        calls["kb1"] += 1
        return active_kb1

    monkeypatch.setattr(known_paths, "workspace_root", fake_ws)
    monkeypatch.setattr(known_paths, "kb1_root", fake_kb1)

    res1 = known_paths.allow_research_path(seq, str(f1))
    assert res1["allowed"] is True and res1["kind"] == "workflow"
    assert calls == {"ws": 1, "kb1": 1}

    # Changing live roots takes effect immediately (zero cross-call caching)
    active_ws = ws2
    active_kb1 = kb1_2
    calls["ws"] = 0
    calls["kb1"] = 0
    res_old = known_paths.allow_research_path(seq, str(f1))
    assert res_old["allowed"] is False
    assert calls == {"ws": 1, "kb1": 1}

    calls["ws"] = 0
    calls["kb1"] = 0
    res2 = known_paths.allow_research_path(seq, f"Essay-writer/{ESSAY}/brief.md")
    assert res2["allowed"] is True and res2["kind"] == "workflow"
    assert calls == {"ws": 1, "kb1": 1}

    # Direct helper call without optional kwargs remains supported
    assert known_paths._product_kind(seq, f2) == "workflow"


def test_known_paths_normalizes_separators_and_rejects_windows_unsafe_paths(
    workspace: Path,
) -> None:
    seq = open_sequence()
    upload = workspace / "uploads" / ESSAY / "paper.pdf"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(PDF)

    # Backslash relative path normalizes once and resolves cleanly.
    ok_res = known_paths.allow_research_path(seq, f"uploads\\{ESSAY}\\paper.pdf")
    assert ok_res["allowed"] is True
    assert ok_res["kind"] == "uploads"

    unsafe_raws = (
        "\\example\\passwd",
        "\\\\example\\share\\paper.pdf",
        "//example/share/paper.pdf",
        f"C:uploads/{ESSAY}/paper.pdf",
        "C:",
        f"uploads/{ESSAY}/paper.pdf:zone",
        "C:\\Users\\alice\\paper.pdf:ads",
        f"uploads/{ESSAY}/CON.pdf",
        f"uploads/{ESSAY}/nul",
        f"uploads/{ESSAY}/LPT1.txt",
        f"uploads/{ESSAY}/../{OTHER}/paper.pdf",
    )
    for raw in unsafe_raws:
        res = known_paths.allow_research_path(seq, raw)
        assert res["allowed"] is False, (raw, res)

    roots = known_paths._EssayRoots(seq)
    found: set[Path] = set()
    known_paths._collect_paths([{"locator": raw} for raw in unsafe_raws], found, seq, roots)
    assert found == set()

    # Valid backslash relative path is still collected by _collect_paths.
    known_paths._collect_paths([{"locator": f"uploads\\{ESSAY}\\paper.pdf"}], found, seq, roots)
    assert upload.resolve() in found


def test_known_paths_rejects_windows_drive_paths_on_posix(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if Path("C:/").is_absolute():
        pytest.skip("Windows drive paths are absolute on win32")
    seq = open_sequence()
    monkeypatch.chdir(durable.repo_root())
    win_abs_cases = (
        "C:\\Users\\alice\\paper.pdf",
        "C:\\Data\\paper.pdf",
        "C:/Users/alice/paper.pdf",
    )
    for raw in win_abs_cases:
        res = known_paths.allow_research_path(seq, raw)
        assert res["allowed"] is False, (raw, res)
    roots = known_paths._EssayRoots(seq)
    found: set[Path] = set()
    known_paths._collect_paths([{"locator": raw} for raw in win_abs_cases], found, seq, roots)
    assert found == set()
