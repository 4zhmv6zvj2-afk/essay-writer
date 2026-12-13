"""Tests for marker-draft rendering on the confirmed essay-pack Word save."""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    docx_citation_fields,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    plant_gathered_source,
    plant_review_word_hash,
    plant_stage6_pass,
    write_upload,
)
from helpers import (
    pack as legacy_pack,
)
from helpers import (
    source as legacy_source,
)

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.word import gates, validate
from essay_writer.word import word as word_mod
from essay_writer.word.draft_record import record_from_pack, resolve_saved_sources
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word, render_word
from essay_writer.workspace.paths import essay_dir, module_code, relative, work_dir
from essay_writer.workspace.state import load_state, save_state


def in_text(markers: list[dict], sources: list[dict], cited_ids: list[str] | None = None) -> str:
    return HarvardCatalog.from_sources(sources, cited_ids=cited_ids).cite(markers)


def reference_list(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [
        entry.text
        for entry in HarvardCatalog.from_sources(sources, cited_ids=cited_ids).reference_entries()
    ]


QUESTION = "How do chokepoints constrain the corridor?"
MODULE = "MOD1012AA"
SENTINEL_NAME = "Sentinel Student Name"


def _minimal_pdf(page_text: str) -> bytes:
    escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        4: b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    }
    chunks = [b"%PDF-1.4\n"]
    for number in sorted(objects):
        chunks.append(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _setup_brief(module: str, *, allow_name: bool = True) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [
        "Genre: essay",
        f"Question: {QUESTION}",
        f"Module code: {module}",
        "Module title: Corridor Practice",
    ]
    if allow_name:
        lines.append("Title page: module title, module code, word count, student name.")
    (folder / "brief.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plant_marker_sources(
    workspace: Path,
    seq: str,
    *,
    duplicate_canonical_id: bool = False,
) -> list[dict[str, Any]]:
    module = module_code(seq)
    pdf_path = workspace / "uploads" / module / "smith.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(_minimal_pdf("Smith, J. (2020) Chokepoints and crude.\n12\n"))
    write_upload(
        workspace,
        module,
        "jones.md",
        "Jones, A. (2021) Maritime delays.\nCorridor delays increase port queuing costs.\n",
    )
    write_upload(
        workspace,
        module,
        "lee.md",
        "Lee, K. (2019) Unused corridor note.\nCorridor coastal routes stay seasonal.\n",
    )

    research_sources = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "quote": "Chokepoints and crude.",
        },
        {
            "id": "src-2",
            "origin": "upload",
            "locator": f"uploads/{module}/jones.md",
            "author": "Jones, A.",
            "year": "2021",
            "title": "Maritime delays",
            "quote": "Corridor delays increase port queuing costs.",
        },
        {
            "id": "src-3",
            "origin": "upload",
            "locator": f"uploads/{module}/lee.md",
            "author": "Lee, K.",
            "year": "2019",
            "title": "Unused corridor note",
            "quote": "Corridor coastal routes stay seasonal.",
        },
    ]
    draft = essay_research_summary(seq, TOPIC, "preview", research_sources)
    assert draft["ok"] is True, draft
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        research_sources,
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["ok"] is True, confirmed

    entries = [
        {
            "source_id": "doi:10.1000/strait",
            "short_id": "S1",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "container": "Maritime Policy",
            "volume": "12",
            "issue": "3",
            "pages": "10-18",
            "doi": "10.1000/strait",
            "in_text": "(Smith, 2020)",
            "reference": (
                "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 10-18. "
                "Available at: doi:10.1000/strait."
            ),
            "authors": [{"family": "Smith", "given": "J."}],
        },
        {
            "source_id": "doi:10.1000/delays",
            "short_id": "S2",
            "locator": f"uploads/{module}/jones.md",
            "author": "Jones, A.",
            "year": "2021",
            "title": "Maritime delays",
            "container": "Port Economics",
            "volume": "4",
            "issue": "1",
            "pages": "22-30",
            "doi": "10.1000/delays",
            "in_text": "(Jones, 2021)",
            "reference": (
                "Jones, A. (2021) 'Maritime delays', Port Economics, 4(1), pp. 22-30. "
                "Available at: doi:10.1000/delays."
            ),
            "authors": [{"family": "Jones", "given": "A."}],
        },
        {
            "source_id": "doi:10.1000/strait" if duplicate_canonical_id else "doi:10.1000/lee",
            "short_id": "S3",
            "locator": f"uploads/{module}/lee.md",
            "author": "Lee, K.",
            "year": "2019",
            "title": "Unused corridor note",
            "container": "Coastal Studies",
            "volume": "2",
            "issue": "2",
            "pages": "5-9",
            "doi": "10.1000/strait" if duplicate_canonical_id else "10.1000/lee",
            "in_text": "(Lee, 2019)",
            "reference": (
                "Lee, K. (2019) 'Unused corridor note', Coastal Studies, 2(2), pp. 5-9. "
                "Available at: doi:10.1000/lee."
            ),
            "authors": [{"family": "Lee", "given": "K."}],
        },
    ]
    sources_path = work_dir(seq) / "sources.json"
    sources_path.parent.mkdir(parents=True, exist_ok=True)
    sources_path.write_text(json.dumps({"written": True, "entries": entries}, indent=2), "utf-8")
    return research_sources


def _marker_pack(seq: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "essay_id": seq,
        "title": "Corridor Constraints Analysis",
        "module_title": "Corridor Practice",
        "referencing": "harvard",
        "assessment": "Individual essay",
        "conclusion": "open",
        "student_name": SENTINEL_NAME,
        "sections": [
            {
                "heading": "Introduction",
                "body": (
                    "This essay examines how chokepoints constrain the corridor.\n"
                    "First line stays separate.\n"
                    "Second line cites [@S1, p. 12] and @S2 shows port delays."
                ),
            },
            {
                "heading": "Conclusion",
                "body": "Corridor throughput remains exposed to narrow straits [@S1].",
            },
        ],
        "sources": sources,
    }


def _validate_pack(seq: str, body: dict[str, Any]) -> None:
    draft_val = essay_pack_validate(seq, body, "preview")
    assert draft_val["ok"] is True, draft_val
    assert draft_val["passed"] is True, draft_val
    confirm_val = essay_pack_validate(seq, body, "save")
    assert confirm_val["ok"] is True, confirm_val
    assert confirm_val["passed"] is True, confirm_val


def test_confirmed_marker_pack_publishes_rendered_pair(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirmed marker pack writes draft.json and render_word .docx together."""
    _setup_brief(MODULE)
    seq = open_sequence(MODULE)
    sources = _plant_marker_sources(workspace, seq)
    pack = _marker_pack(seq, sources[:2])
    _validate_pack(seq, pack)

    draft_path = work_dir(seq) / "draft.json"
    word_path = work_dir(seq) / "output" / f"{seq}.docx"

    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert preview["ok"] is True, preview
    assert preview["wrote"] is False
    assert not draft_path.exists()
    assert not word_path.exists()

    monkeypatch.setattr(
        zipfile,
        "time",
        SimpleNamespace(
            time=lambda: 1_700_000_000.0,
            localtime=time.localtime,
            gmtime=time.gmtime,
        ),
    )
    confirmed = essay_pack_render_word(seq, pack, "save", stage="7")
    assert confirmed["ok"] is True, confirmed
    assert confirmed["wrote"] is True
    assert confirmed["stored"] is True
    assert confirmed["path"] == relative(word_path)
    assert draft_path.is_file()
    assert word_path.is_file()

    saved_pack = load_state(seq)["saved_pack"]
    expected_record = record_from_pack(saved_pack)
    expected_sources = resolve_saved_sources(seq, None)
    requirements = assignment_requirements(seq)

    assert expected_record["sections"][0]["paragraphs"] == [
        "This essay examines how chokepoints constrain the corridor.",
        "First line stays separate.",
        "Second line cites [@S1, p. 12] and @S2 shows port delays.",
    ]
    assert json.loads(draft_path.read_text(encoding="utf-8")) == expected_record
    assert word_path.read_bytes() == render_word(expected_record, expected_sources, requirements)

    with zipfile.ZipFile(io.BytesIO(word_path.read_bytes())) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    assert "<w:sdt" not in doc_xml
    assert SENTINEL_NAME not in doc_xml
    assert SENTINEL_NAME not in draft_path.read_text(encoding="utf-8")

    doc = Document(str(word_path))
    assert doc.core_properties.author == ""
    assert doc.core_properties.last_modified_by == ""
    assert SENTINEL_NAME not in (doc.core_properties.title or "")

    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert any(line.startswith("Word count:") for line in paragraphs)
    assert "First line stays separate." in paragraphs
    second_idx = next(i for i, line in enumerate(paragraphs) if "Second line cites" in line)
    assert paragraphs[second_idx - 1] == "First line stays separate."
    assert "[@S1" not in "\n".join(paragraphs)
    assert "@S2" not in "\n".join(paragraphs)

    fields = docx_citation_fields(word_path)
    assert [field["items"] for field in fields] == [
        [("doi:10.1000/strait", "12")],
        [("doi:10.1000/delays", "")],
        [("doi:10.1000/strait", "")],
    ]
    cited = ["doi:10.1000/strait", "doi:10.1000/delays"]
    assert [field["visible"] for field in fields] == [
        in_text(
            [{"source_id": cited[0], "form": "parenthetical", "page": "12"}],
            expected_sources,
            cited,
        ),
        in_text(
            [{"source_id": cited[1], "form": "narrative", "page": ""}], expected_sources, cited
        ),
        in_text(
            [{"source_id": cited[0], "form": "parenthetical", "page": ""}], expected_sources, cited
        ),
    ]

    ref_idx = paragraphs.index("References")
    assert paragraphs[ref_idx + 1 :] == reference_list(cited, expected_sources)
    assert "Unused corridor note" not in "\n".join(paragraphs)


def test_model_supplied_reference_lines_not_copied_into_marker_file(workspace: Path) -> None:
    """Model-supplied reference lines are refused and never copied into the rendered output."""
    _setup_brief(MODULE)
    seq = open_sequence(MODULE)
    sources = _plant_marker_sources(workspace, seq)
    base = _marker_pack(seq, sources[:2])
    _validate_pack(seq, base)

    injected = "Nobody, X. (1999) 'Injected reference', Fake Journal, 1(1), pp. 1-2."
    draft_path = work_dir(seq) / "draft.json"
    word_path = work_dir(seq) / "output" / f"{seq}.docx"

    for mutated in (
        {**base, "references_markdown": injected},
        {
            **base,
            "sections": [
                *base["sections"],
                {"heading": "References", "body": injected},
            ],
        },
    ):
        refused = essay_pack_render_word(seq, mutated, "save", stage="7")
        assert refused["ok"] is False
        assert refused["wrote"] is False
        assert refused["refused"] == "references-from-model"
        assert not draft_path.exists()
        assert not word_path.exists()

    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, base, "preview", stage="7")
    assert preview["ok"] is True, preview
    written = essay_pack_render_word(seq, base, "save", stage="7")
    assert written["wrote"] is True, written
    text = "\n".join(p.text for p in Document(str(word_path)).paragraphs)
    assert injected not in text


def test_non_marker_pack_renders_through_render_word_and_saves_draft_json(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A confirmed pack with no source markers still renders through render_word and saves draft.json."""
    _setup_brief(MODULE, allow_name=False)
    write_upload(workspace, MODULE)
    seq = open_sequence(MODULE)
    src = legacy_source(MODULE)
    draft_res = essay_research_summary(seq, TOPIC, "preview", [src])
    assert draft_res["ok"] is True, draft_res
    confirm_res = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirm_res["ok"] is True, confirm_res

    pack = legacy_pack(
        seq,
        assessment="Individual essay",
        conclusion="open",
        sources=[src],
        sections=[
            {
                "heading": "Introduction",
                "body": "This essay asks how chokepoints constrain the corridor.",
            },
            {
                "heading": "Conclusion",
                "body": "Corridor exposure persists across maritime chokepoints.",
            },
        ],
    )
    _validate_pack(seq, pack)
    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert preview["ok"] is True, preview

    write_docx_calls: list[str] = []
    pair_calls: list[str] = []
    render_calls: list[dict[str, Any]] = []
    real_write_docx = word_mod.write_docx
    real_save_pair = word_mod.save_draft_word_pair
    real_render_word = word_mod.render_word

    def spy_write_docx(essay_id: str, *args: Any, **kwargs: Any) -> None:
        write_docx_calls.append(essay_id)
        real_write_docx(essay_id, *args, **kwargs)

    def spy_save_pair(essay_id: str, *args: Any, **kwargs: Any) -> bytes:
        pair_calls.append(essay_id)
        return real_save_pair(essay_id, *args, **kwargs)

    def spy_render_word(draft_arg: Any, sources_arg: Any, req_arg: Any) -> bytes:
        render_calls.append(dict(draft_arg))
        return real_render_word(draft_arg, sources_arg, req_arg)

    monkeypatch.setattr(word_mod, "write_docx", spy_write_docx)
    monkeypatch.setattr(word_mod, "save_draft_word_pair", spy_save_pair)
    monkeypatch.setattr(word_mod, "render_word", spy_render_word)

    confirmed = essay_pack_render_word(seq, pack, "save", stage="7")
    assert confirmed["ok"] is True, confirmed
    assert confirmed["wrote"] is True
    assert write_docx_calls == []
    assert pair_calls == [seq]
    assert len(render_calls) == 1
    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    draft_path = work_dir(seq) / "draft.json"
    assert word_path.is_file()
    assert draft_path.is_file()
    assert json.loads(draft_path.read_text(encoding="utf-8")) == record_from_pack(pack)
    paragraphs = [p.text.strip() for p in Document(str(word_path)).paragraphs if p.text.strip()]
    assert "This essay asks how chokepoints constrain the corridor." in paragraphs
    assert preview["references"]
    assert "References" in paragraphs
    ref_idx = paragraphs.index("References")
    assert paragraphs[ref_idx + 1 :] == preview["references"]


def test_marker_render_value_error_and_empty_footer_write_neither_file(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ValueError from render_word and EmptyFooter write neither new file and keep prior pairs."""
    _setup_brief(MODULE)
    dup_seq = open_sequence(MODULE)
    dup_sources = _plant_marker_sources(workspace, dup_seq, duplicate_canonical_id=True)
    dup_pack = _marker_pack(dup_seq, dup_sources[:2])
    _validate_pack(dup_seq, dup_pack)
    mark_stage7_edited(dup_seq)
    dup_preview = essay_pack_render_word(dup_seq, dup_pack, "preview", stage="7")
    assert dup_preview["ok"] is True, dup_preview

    dup_draft_path = work_dir(dup_seq) / "draft.json"
    dup_word_path = work_dir(dup_seq) / "output" / f"{dup_seq}.docx"

    refused_val = essay_pack_render_word(dup_seq, dup_pack, "save", stage="7")
    assert refused_val["ok"] is False
    assert refused_val["wrote"] is False
    assert refused_val["stored"] is False
    assert refused_val["refused"] == "render-word"
    assert isinstance(refused_val.get("reason"), str) and refused_val["reason"]
    assert not dup_draft_path.exists()
    assert not dup_word_path.exists()

    dup_draft_path.write_bytes(b'{"prior": true}')
    dup_word_path.parent.mkdir(parents=True, exist_ok=True)
    dup_word_path.write_bytes(b"prior-docx")
    dup_preview2 = essay_pack_render_word(dup_seq, dup_pack, "preview", stage="7")
    assert dup_preview2["ok"] is True, dup_preview2
    refused_val2 = essay_pack_render_word(dup_seq, dup_pack, "save", stage="7")
    assert refused_val2["ok"] is False
    assert refused_val2["wrote"] is False
    assert refused_val2["stored"] is False
    assert dup_draft_path.read_bytes() == b'{"prior": true}'
    assert dup_word_path.read_bytes() == b"prior-docx"

    _setup_brief("MOD1011AA")
    footer_seq = open_sequence("MOD1011AA")
    footer_sources = _plant_marker_sources(workspace, footer_seq)
    footer_pack = _marker_pack(footer_seq, footer_sources[:2])
    _validate_pack(footer_seq, footer_pack)
    mark_stage7_edited(footer_seq)
    footer_preview = essay_pack_render_word(footer_seq, footer_pack, "preview", stage="7")
    assert footer_preview["ok"] is True, footer_preview

    footer_draft_path = work_dir(footer_seq) / "draft.json"
    footer_word_path = work_dir(footer_seq) / "output" / f"{footer_seq}.docx"
    monkeypatch.setattr(word_mod, "_footer_has_page", lambda _doc: False)

    refused_footer = essay_pack_render_word(footer_seq, footer_pack, "save", stage="7")
    assert refused_footer["ok"] is False
    assert refused_footer["wrote"] is False
    assert refused_footer["stored"] is False
    assert refused_footer["refused"] == "footer"
    assert not footer_draft_path.exists()
    assert not footer_word_path.exists()

    footer_draft_path.write_bytes(b'{"prior": "footer"}')
    footer_word_path.parent.mkdir(parents=True, exist_ok=True)
    footer_word_path.write_bytes(b"prior-footer-docx")
    footer_preview2 = essay_pack_render_word(footer_seq, footer_pack, "preview", stage="7")
    assert footer_preview2["ok"] is True, footer_preview2
    refused_footer2 = essay_pack_render_word(footer_seq, footer_pack, "save", stage="7")
    assert refused_footer2["ok"] is False
    assert refused_footer2["wrote"] is False
    assert refused_footer2["stored"] is False
    assert refused_footer2["refused"] == "footer"
    assert footer_draft_path.read_bytes() == b'{"prior": "footer"}'
    assert footer_word_path.read_bytes() == b"prior-footer-docx"


def test_confirmed_marker_pack_includes_validated_figures_and_tables(workspace: Path) -> None:
    """Validated figures and tables appear in draft.json and the rendered .docx."""
    _setup_brief(MODULE)
    seq = open_sequence(MODULE)
    sources = _plant_marker_sources(workspace, seq)
    pack = _marker_pack(seq, sources[:2])
    pack["figures"] = [{"title": "Corridor share", "source_id": "doi:10.1000/strait"}]
    pack["tables"] = [{"title": "Delay summary", "source_id": "doi:10.1000/delays"}]
    _validate_pack(seq, pack)

    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert preview["ok"] is True, preview
    confirmed = essay_pack_render_word(seq, pack, "save", stage="7")
    assert confirmed["ok"] is True, confirmed
    assert confirmed["wrote"] is True

    draft_data = json.loads((work_dir(seq) / "draft.json").read_text(encoding="utf-8"))
    expected_figures = [
        {"label": "Figure 1. Corridor share", "source_line": "Source: Smith (2020)"}
    ]
    expected_tables = [{"label": "Table 1. Delay summary", "source_line": "Source: Jones (2021)"}]
    assert draft_data["figures"] == expected_figures
    assert draft_data["tables"] == expected_tables

    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    paragraphs = [p.text.strip() for p in Document(str(word_path)).paragraphs if p.text.strip()]
    for expected in (
        "Figure 1. Corridor share",
        "Source: Smith (2020)",
        "Table 1. Delay summary",
        "Source: Jones (2021)",
    ):
        assert expected in paragraphs


def test_withheld_or_rejected_source_keeps_citation_field_and_omits_reference(
    workspace: Path,
) -> None:
    """Withheld or rejected sources keep their in-text CITATION fields and leave References."""
    _setup_brief(MODULE)
    seq = open_sequence(MODULE)
    sources = _plant_marker_sources(workspace, seq)
    sources_path = work_dir(seq) / "sources.json"
    sources_before = sources_path.read_bytes()
    (work_dir(seq) / "cite-fit.json").write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": ["smith, 2020"]}) + "\n",
        encoding="utf-8",
    )
    prose_pack = _marker_pack(seq, sources[:2])
    _validate_pack(seq, prose_pack)
    mark_stage7_edited(seq)
    assert essay_pack_render_word(seq, prose_pack, "preview", stage="7")["ok"] is True
    assert essay_pack_render_word(seq, prose_pack, "save", stage="7")["ok"] is True
    prose_word = [
        p.text.strip()
        for p in Document(str(work_dir(seq) / "output" / f"{seq}.docx")).paragraphs
        if p.text.strip()
    ]
    prose_refs = prose_word[prose_word.index("References") + 1 :]
    assert any("Smith" in line for line in prose_refs)

    (work_dir(seq) / "cite-fit.json").write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": ["s1"]}) + "\n",
        encoding="utf-8",
    )

    pack = _marker_pack(seq, sources[:2])
    _validate_pack(seq, pack)
    preview = essay_pack_render_word(seq, pack, "preview", stage="7")
    assert preview["ok"] is True, preview
    confirmed = essay_pack_render_word(seq, pack, "save", stage="7")
    assert confirmed["ok"] is True, confirmed
    assert confirmed["wrote"] is True
    assert sources_path.read_bytes() == sources_before

    draft_data = json.loads((work_dir(seq) / "draft.json").read_text(encoding="utf-8"))
    assert draft_data["sections"][0]["paragraphs"] == [
        "This essay examines how chokepoints constrain the corridor.",
        "First line stays separate.",
        "Second line cites [@S1, p. 12] and @S2 shows port delays.",
    ]

    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    paragraphs = [p.text.strip() for p in Document(str(word_path)).paragraphs if p.text.strip()]
    assert any(
        "Second line cites (Smith, 2020, p. 12) and Jones (2021) shows port delays." == p
        for p in paragraphs
    )
    assert any(
        "Corridor throughput remains exposed to narrow straits (Smith, 2020)." == p
        for p in paragraphs
    )

    fields = docx_citation_fields(word_path)
    assert [field["items"] for field in fields] == [
        [("doi:10.1000/strait", "12")],
        [("doi:10.1000/delays", "")],
        [("doi:10.1000/strait", "")],
    ]
    assert [field["visible"] for field in fields] == [
        "(Smith, 2020, p. 12)",
        "Jones (2021)",
        "(Smith, 2020)",
    ]

    ref_idx = paragraphs.index("References")
    refs = paragraphs[ref_idx + 1 :]
    assert any("Jones, A. (2021)" in line and "Maritime delays" in line for line in refs)
    assert all("Smith" not in line for line in refs)
    assert all("Chokepoints and crude" not in line for line in refs)

    _setup_brief("MOD1011AA")
    rej_seq = open_sequence("MOD1011AA")
    rej_sources = _plant_marker_sources(workspace, rej_seq)
    (work_dir(rej_seq) / "cite-fit.json").write_text(
        json.dumps({"ok": [], "rejected": ["jones"], "withheld": []}) + "\n",
        encoding="utf-8",
    )
    rej_pack = _marker_pack(rej_seq, rej_sources[:2])
    _validate_pack(rej_seq, rej_pack)
    mark_stage7_edited(rej_seq)
    assert essay_pack_render_word(rej_seq, rej_pack, "preview", stage="7")["ok"] is True
    rej_confirmed = essay_pack_render_word(rej_seq, rej_pack, "save", stage="7")
    assert rej_confirmed["wrote"] is True, rej_confirmed

    rej_word = work_dir(rej_seq) / "output" / f"{rej_seq}.docx"
    rej_paras = [p.text.strip() for p in Document(str(rej_word)).paragraphs if p.text.strip()]
    rej_refs = rej_paras[rej_paras.index("References") + 1 :]
    assert any("Smith, J. (2020)" in line and "Chokepoints and crude" in line for line in rej_refs)
    assert all("Jones" not in line for line in rej_refs)
    assert [field["items"] for field in docx_citation_fields(rej_word)] == [
        [("doi:10.1000/strait", "12")],
        [("doi:10.1000/delays", "")],
        [("doi:10.1000/strait", "")],
    ]


def test_m18_validate_loads_stored_critical_reviews_from_disk(workspace) -> None:
    write_upload(workspace)
    seq = open_sequence()
    plant_gathered_source(seq)

    source_row = {
        "locator": "uploads/MOD1004AA/paper.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "quote": "The Strait handles a large share of flows.",
    }
    essay_research_summary(seq, TOPIC, "preview", [source_row])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source_row],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    review_md = (
        "# Critical review\n\n"
        "The corridor bottleneck concentrates nearly half of seaborne crude flows across "
        "a very shallow maritime transit channel during peak winter storms.\n"
    )
    (reviews_dir / "S1.md").write_text(review_md, encoding="utf-8")

    # Caller omits critical_reviews and sends a spoofed override, yet retelling the disk review blocks!
    pack = {
        "title": "Title",
        "sections": [
            {
                "heading": "Body",
                "body": (
                    "The corridor bottleneck concentrates nearly half of seaborne crude flows "
                    "across a very shallow maritime transit channel during peak winter storms."
                ),
            }
        ],
        "sources": [source_row],
        "critical_reviews": [{"paper_id": "SPOOF", "markdown": "unrelated fake review note text"}],
    }
    report = validate.inspect_pack(seq, pack)
    assert any(b["code"] in {"critical-review", "argument"} for b in report["blockers"])


def test_m21_m22_render_word_uses_validated_sections_and_sources(workspace, monkeypatch) -> None:
    write_upload(workspace, name="smith.md")
    seq = open_sequence()

    captured: dict[str, object] = {}

    def fake_evaluate(essay_id: str, passed_pack: dict) -> dict:
        captured["pack"] = passed_pack
        return {
            "passed": True,
            "gates": [],
            "plagiarism": {"passed": True, "reason": ""},
        }

    monkeypatch.setattr(gates, "evaluate_gates", fake_evaluate)
    monkeypatch.setattr(word_mod, "assignment_requirements", lambda _eid: {})

    src = marker_source()
    essay_research_summary(seq, TOPIC, "preview", [src])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert essay_research_full  # reference kept intentionally

    raw_pack = marker_pack()
    raw_pack["essay_id"] = seq
    raw_pack["sections"] = [
        {"heading": section["heading"], "paragraphs": [section["body"]]}
        for section in raw_pack["sections"]
    ]
    res = word_mod.essay_pack_render_word(seq, raw_pack, "preview", stage="6")
    assert "pack" in captured, res
    assert "body" in captured["pack"]["sections"][0]
    assert "paragraphs" not in captured["pack"]["sections"][0]


def test_m20_stage6_render_rejects_mismatched_draft_or_reviewed_word(workspace) -> None:
    write_upload(workspace, name="smith.md")
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    body = marker_pack(conclusion="open")
    body["sources"] = [marker_source()]
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "preview")
    essay_pack_validate(seq, body, "save")

    # Case 1: word_opened is False and draft_text has unrelated content -> refused on save
    plant_stage6_pass(seq)
    state = load_state(seq)
    state["eqr"]["6"]["draft_text"] = "Unrelated quantum thermodynamics plasma experiment"
    save_state(seq, state)
    word_mod.essay_pack_render_word(seq, body, "preview", stage="6")
    mismatched = word_mod.essay_pack_render_word(seq, body, "save", stage="6")
    assert mismatched["ok"] is False
    assert mismatched["refused"] == "eqr"

    # Case 2: word_opened is True with existing output docx -> cannot overwrite via stage 6
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    out_docx.write_bytes(b"reviewed-word-stub")
    digest = plant_review_word_hash(seq, out_docx)
    state = load_state(seq)
    state["eqr"]["6"]["draft_text"] = "This is a report. How do chokepoints constrain the corridor?"
    state["eqr"]["6"]["word_opened"] = True
    state["eqr"]["6"]["submit_sha256"] = digest
    save_state(seq, state)
    word_mod.essay_pack_render_word(seq, body, "preview", stage="6")
    overwrite_blocked = word_mod.essay_pack_render_word(seq, body, "save", stage="6")
    assert overwrite_blocked["ok"] is False
    assert overwrite_blocked["refused"] == "eqr"
