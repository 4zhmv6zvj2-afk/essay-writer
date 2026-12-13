"""Stage 10 recovery when saved_pack is null, plus operator debug lines for the MOD2004AA-3 FAIL.

AC1: Stage 10 cover keeps sequence id, assignment title, and counted words after pack_from_docx.
AC2: References stay non-empty when the on-disk Word already listed cites and uploads match.
AC3: Module-seq copy with saved_pack null still recovers cover and refs like a CLEAR final.
AC4: Operator debug.log names pack path, saved_pack null, cover audit, and ref count without Word.
: Grok Bot and Grok Build share write_stage10, word_manifest, write_docx,
log_word_manifest, log_word_docx_written, and log_word_step.
"""

import hashlib
import inspect
import json
from pathlib import Path

import pytest
from docx import Document
from helpers import (
    ESSAY,
    card_digest_for,
    open_sequence,
    pack,
    plant_review_word_hash,
    report_sections,
    write_upload,
)

from essay_writer.diagnostics.debug_log import log_word_step
from essay_writer.diagnostics.redaction import debug_log_path, ml_events_path
from essay_writer.research.research import essay_research_summary
from essay_writer.stages.late_chain import write_stage10
from essay_writer.word.validate import essay_pack_validate, inspect_pack
from essay_writer.word.word import word_manifest, write_docx
from essay_writer.word.word_log import log_word_docx_written, log_word_manifest
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new

MODULE = ESSAY
SEQ3 = f"{MODULE}-3"
TOPIC = "How should the firm manage corridor risk?"
ASSIGNMENT = "Individual supply chain report"
REPORT_BRIEF = f"Question: {TOPIC}\nAssignment title: {ASSIGNMENT}\n"
SCHEME = "High Distinction (80-100): the question is answered with evidence.\n"

FAIL_SAMPLE = Path(__file__).parent / "fixtures" / "stage10_fail_log_sample.txt"
FAIL_MARKERS = [
    line.strip()
    for line in FAIL_SAMPLE.read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.startswith("#")
]

FAIL_GREP = [
    "essay.product.write_stage10",
    "essay_id=MOD2004AA-3",
    "saved_pack=null",
    "cover_sequence_id=0",
    "cover_title_line=0",
    "cover_counted_words=0",
    "refs_n=0",
    "title=empty",
]


def _no_consecutive_duplicate_lines(text: str) -> None:
    lines = [line for line in text.splitlines() if line.strip()]
    for left, right in zip(lines, lines[1:], strict=False):
        assert left != right


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(REPORT_BRIEF, encoding="utf-8")
    (folder / "mark-scheme.md").write_text(SCHEME, encoding="utf-8")


def _cover(path: Path) -> list[str]:
    document = Document(str(path))
    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if paragraph.style is not None and paragraph.style.name.startswith("Heading"):
            break
        lines.append(text)
    return lines


def _references_body(path: Path) -> list[str]:
    texts = [
        paragraph.text.strip()
        for paragraph in Document(str(path)).paragraphs
        if paragraph.text.strip()
    ]
    if "References" not in texts:
        return []
    return texts[texts.index("References") + 1 :]


def _report_pack(seq: str) -> dict:
    cite_hasan = "(Hasan and Sarker, 2023)"
    cite_imma = "(Immadisetty, 2022)"
    body = pack(seq)
    body["assessment"] = ASSIGNMENT
    body["sections"] = report_sections(
        f"High Distinction. Corridor risk {cite_hasan}.",
        f"One named chain {cite_imma}.",
        f"Evidence {cite_hasan}.",
        f"Conclusion {cite_imma}.",
    )
    body["sources"] = [
        {
            "id": "src-hasan",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/hasan.md",
            "author": "Hasan and Sarker",
            "year": "2023",
            "title": "Corridor risk is material for the chain",
            "quote": "Corridor risk is material for the chain.",
        },
        {
            "id": "src-imma",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/immadisetty.md",
            "author": "Immadisetty",
            "year": "2022",
            "title": "One named chain is in scope for the report",
            "quote": "One named chain is in scope for the report.",
        },
    ]
    return body


def _write_good_word(seq: str, body: dict) -> Path:
    report = inspect_pack(seq, body)
    stage = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, body, report, stage)
    plant_review_word_hash(seq, stage)
    return stage


def _null_saved_pack(seq: str) -> None:
    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state["saved_pack"] = None
    state["research"] = {"summary": None, "full": None}
    save_state(seq, state)


@pytest.fixture
def operator_debug(monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")

    def _path(seq: str) -> Path:
        return debug_log_path(seq)

    return _path


def test_ac4_fail_sample_fixture_lists_debug_markers():
    """AC4. PR sample lines are greppable key=value facts for the MOD2004AA-3 FAIL."""
    joined = "\n".join(FAIL_MARKERS)
    for needle in FAIL_GREP:
        assert needle in joined
    assert "essay.product.word_manifest" not in joined
    assert "pack_path" not in joined


def test_ac4_operator_log_names_pack_from_docx_path_and_cover_audit(
    workspace, monkeypatch, tmp_path, operator_debug
):
    """AC4. Debug log records pack path and cover/refs counts for null saved_pack recovery."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    seq = open_sequence(MODULE)
    body = _report_pack(seq)
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "save")
    _write_good_word(seq, body)
    _null_saved_pack(seq)
    log_path = operator_debug(seq)
    log_path.unlink(missing_ok=True)

    final = write_stage10(seq)
    assert final["sequence_written"] is True, final
    assert final.get("pack_path") == "read_paragraphs"
    assert final.get("saved_pack_state") == "null"

    log_text = log_path.read_text(encoding="utf-8")
    _no_consecutive_duplicate_lines(log_text)
    assert "essay.product.word_manifest" not in log_text
    assert "essay.product.write_docx" not in log_text
    assert "pack_path" not in log_text
    matched = [
        line
        for line in log_text.splitlines()
        if "essay.product.write_stage10" in line and f"essay_id={seq}" in line
    ]
    assert any(
        "stage=10" in line
        and "saved_pack=null" in line
        and "cover_sequence_id=1" in line
        and "cover_title_line=1" in line
        and "cover_counted_words=1" in line
        and ("refs_n=2" in line or "refs_n=1" in line)
        and "sha256=" in line
        and f"title={ASSIGNMENT}" in line
        for line in matched
    )
    assert "title=Draft" not in log_text


def test_ac6_write_stage10_recovery_refreshes_ml_paths_sha(
    workspace, monkeypatch, tmp_path, operator_debug
):
    """AC6. pack_from_docx rewrite updates ml-events.jsonl sequence docx sha to match debug.log."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    seq = open_sequence(MODULE)
    body = _report_pack(seq)
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "save")
    stage_path = _write_good_word(seq, body)
    stale_sha = "a0763b9f" + ("0" * 56)
    ml_path = ml_events_path(seq)
    stale = {
        "kind": "paths",
        "t": "2026-01-01T00:00:00+00:00",
        "tool": "essay_stage",
        "essay_id": seq,
        "files": [
            {
                "display": f"Essay-writer/{MODULE}/versions/1/output/{seq}.docx",
                "exists": True,
                "sha256": stale_sha,
            }
        ],
    }
    ml_path.write_text(json.dumps(stale, sort_keys=True) + "\n", encoding="utf-8")
    _null_saved_pack(seq)
    log_path = operator_debug(seq)
    log_path.unlink(missing_ok=True)

    final = write_stage10(seq)
    assert final["sequence_written"] is True, final

    current_sha = hashlib.sha256(stage_path.read_bytes()).hexdigest()
    assert current_sha != stale_sha
    log_text = log_path.read_text(encoding="utf-8")
    assert f"sha256={current_sha}" in log_text

    rows = [
        json.loads(line)
        for line in ml_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    fresh = [
        row
        for row in rows
        if row.get("essay_id") == seq and row.get("sha256") == current_sha and "files" not in row
    ]
    assert fresh
    assert "display" not in fresh[-1]
    assert "pack_path" not in fresh[-1]


def test_null_saved_pack_keeps_house_cover(workspace, monkeypatch, tmp_path):
    """AC1. pack_from_docx recovery still prints sequence id, title, and counted words."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        "Hasan and Sarker (2023) Corridor risk is material for the chain.\n",
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        "Immadisetty (2022) One named chain is in scope for the report.\n",
    )
    seq = open_sequence(MODULE)
    body = _report_pack(seq)
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "save")
    stage = _write_good_word(seq, body)
    _null_saved_pack(seq)
    final = write_stage10(seq)
    assert final["sequence_written"] is True, final
    lines = _cover(stage)
    assert seq in lines
    assert ASSIGNMENT in lines
    assert any(item.startswith("Word count:") for item in lines)


def test_null_saved_pack_keeps_references_from_word_and_uploads(
    workspace, monkeypatch, tmp_path, operator_debug
):
    """AC2. Harvard entries return when research state was cleared but the Word file still cites."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        (
            "Hasan and Sarker (2023) How should the firm manage corridor risk? "
            "Corridor risk is material for the chain.\n"
        ),
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        (
            "Immadisetty (2022) How should the firm manage corridor risk? "
            "One named chain is in scope for the report.\n"
        ),
    )
    seq = open_sequence(MODULE)
    body = _report_pack(seq)
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "save")
    stage = _write_good_word(seq, body)
    _null_saved_pack(seq)
    final = write_stage10(seq)
    assert final["sequence_written"] is True, final
    refs = _references_body(stage)
    joined = "\n".join(refs)
    assert "Hasan" in joined
    assert "Immadisetty" in joined
    assert refs


def test_ac3_module_seq_null_saved_pack_matches_clear_cover_and_refs(
    workspace, monkeypatch, tmp_path
):
    """AC3. Third sequence after copy keeps cover and refs when saved_pack is null."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    write_upload(
        workspace,
        MODULE,
        "hasan.md",
        "Hasan and Sarker (2023) Corridor risk is material for the chain.\n",
    )
    write_upload(
        workspace,
        MODULE,
        "immadisetty.md",
        "Immadisetty (2022) One named chain is in scope for the report.\n",
    )
    open_sequence(MODULE)
    parent = f"{MODULE}-1"
    p2 = essay_sequence_new(MODULE, "preview", parent=parent)
    essay_sequence_new(MODULE, "save", parent=parent, previewFingerprint=p2["previewFingerprint"])
    p3 = essay_sequence_new(MODULE, "preview", parent=f"{MODULE}-2")
    seq3 = essay_sequence_new(
        MODULE, "save", parent=f"{MODULE}-2", previewFingerprint=p3["previewFingerprint"]
    )["version_id"]
    assert seq3.endswith("-3")
    body = _report_pack(seq3)
    essay_research_summary(seq3, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq3,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq3, "essay_research_summary"),
    )
    essay_pack_validate(seq3, body, "save")
    stage = _write_good_word(seq3, body)
    _null_saved_pack(seq3)
    final = write_stage10(seq3)
    assert final["sequence_written"] is True, final
    lines = _cover(stage)
    assert seq3 in lines
    assert ASSIGNMENT in lines
    assert any(item.startswith("Word count:") for item in lines)
    assert _references_body(stage)


def test_repeat_stage10_reuses_the_same_pack(tmp_path):
    """A second write of the same pack does not build the Word file again."""
    from essay_writer.stages.late_chain import _remember_stage10, _reuse_stage10

    source = tmp_path / "MOD1004AA-1.docx"
    final = tmp_path / "MOD1004AA-final.docx"
    source.write_bytes(b"sequence-docx")
    final.write_bytes(b"final-docx")
    pack = {"title": "Corridor"}
    _remember_stage10(
        source,
        pack,
        {
            "copied": True,
            "place": str(final),
            "comments_place": "",
            "findings_place": "",
            "sequence_written": True,
        },
    )
    reused = _reuse_stage10(source, pack, {"ok": True, "copied": False, "place": ""})
    assert reused is not None
    assert reused["reused"] is True
    assert reused["copied"] is True
    assert reused["place"] == str(final)
    assert final.read_bytes() == b"final-docx"
    changed = {"title": "Other corridor"}
    assert _reuse_stage10(source, changed, {"ok": True, "copied": False, "place": ""}) is None


def test_build_covered_shared_word_product_log_doors():
    """Launch assemblers do not redefine the shared Word product log doors."""
    from essay_writer.stages.stage_launch import stage_launch

    assert "log_word_manifest(" in inspect.getsource(word_manifest)
    assert "log_word_docx_written(" in inspect.getsource(write_docx)
    from essay_writer.stages.late_chain import (
        _deliver_stage10,
        _log_stage10_word,
        _remember_stage10_result,
    )

    assert "log_word_step(" in inspect.getsource(_log_stage10_word)
    assert "note_stage10_sha(" in (
        inspect.getsource(_deliver_stage10) + inspect.getsource(_remember_stage10_result)
    )
    assert log_word_manifest.__module__ == "essay_writer.word.word_log"
    assert log_word_docx_written.__module__ == "essay_writer.word.word_log"
    assert log_word_step.__module__ == "essay_writer.diagnostics.debug_log"
    launch = inspect.getsource(stage_launch)
    for name in ("log_word_manifest", "log_word_docx_written", "log_word_step"):
        assert f"def {name}" not in launch
