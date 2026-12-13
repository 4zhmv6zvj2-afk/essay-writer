"""End-to-end MCP tests for additional high-risk student journeys.

Covers three journeys beyond the Essay + Writing Sheet happy path in
``tests/test_e2e_stage1_to_10.py``:

- Journey B: Report with named sections, Stage 6 FAIL -> essay_revise -> PASS loop.
- Journey C: Reflective diary with named/dated entries from Stage 1 to Stage 10.
- Journey D: Real .pdf source uploads, Stage 5 Option B (no writing sheet),
  word-band acknowledgment, and local Word edit roll-forward via essay_intake.

All tests run in-process against the real mounted writer and reviewer MCP servers
with zero external network calls and isolated HOME under ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from mcp.server.mcpserver import MCPServer
from openxml_audit import OpenXmlValidator

from essay_writer.diagnostics.build_status import reset_status
from essay_writer.server import build_review_server, build_server
from essay_writer.workspace.paths import essay_dir, work_dir

_CLARIFY_OPEN: dict[str, dict[str, bool]] = {
    "objective": {"leave_open": True},
    "background": {"leave_open": True},
    "issues": {"leave_open": True},
    "guidance": {"leave_open": True},
}


def _call_json(
    server: MCPServer,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    async def _run() -> Any:
        return await server.call_tool(name, arguments)

    result = asyncio.run(_run())
    for block in getattr(result, "content", ()):
        text = getattr(block, "text", None)
        if isinstance(text, str):
            data = json.loads(text)
            assert isinstance(data, dict), f"tool {name} returned non-object JSON: {data!r}"
            return data
    raise AssertionError(f"tool {name} returned no text content: {result!r}")


@contextmanager
def _mcp_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[MCPServer, MCPServer, Path]]:
    """Bootstrap isolated HOME, env vars, and real mounted writer + reviewer MCP servers."""
    home = tmp_path / "home"
    home.mkdir()
    app_dir = home / "Documents" / "Essay-writer" / "app"
    kb1_dir = home / "Documents" / "Essay-writer" / "KB1"

    real_which = shutil.which
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    for var in (
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "XAI_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        "ESSAY_WRITER_MAC_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")
    monkeypatch.setattr(
        "essay_writer.install.setup.shutil.which",
        lambda name, *args, **kwargs: (
            None if name in {"agent", "grok"} else real_which(name, *args, **kwargs)
        ),
    )
    reset_status()

    writer = build_server()
    reviewer = build_review_server()
    try:
        setup_args = {
            "app_path": str(app_dir),
            "kb1_path": str(kb1_dir),
            "acknowledge_skipped_searches": True,
        }
        setup_prev = _call_json(writer, "essay_setup", {**setup_args, "step": "preview"})
        assert setup_prev["ok"] is True and setup_prev["wrote"] is False, setup_prev
        setup_save = _call_json(writer, "essay_setup", {**setup_args, "step": "save"})
        assert setup_save["ok"] is True and setup_save["wrote"] is True, setup_save
        yield writer, reviewer, app_dir
    finally:
        reset_status()


def _new_version(writer: MCPServer, module: str) -> str:
    prev = _call_json(writer, "essay_version_new", {"module": module, "step": "preview"})
    assert prev["ok"] is True, prev
    saved = _call_json(
        writer,
        "essay_version_new",
        {"module": module, "step": "save", "previewFingerprint": prev["previewFingerprint"]},
    )
    assert saved["ok"] is True, saved
    return str(saved["version_id"])


def _stage_preview_and_save(
    server: MCPServer,
    seq: str,
    stage: str,
    look: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = _call_json(
        server,
        "essay_stage",
        {"essay_id": seq, "stage": stage, "step": "preview", "look": look},
    )
    assert preview["ok"] is True, (stage, preview)
    assert preview["stored"] is False, (stage, preview)
    saved = _call_json(
        server,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": stage,
            "step": "save",
            "look": look,
            "cardAction": preview["cardAction"],
            "previewFingerprint": preview["previewFingerprint"],
        },
    )
    assert saved["ok"] is True, (stage, saved)
    assert saved["stored"] is True, (stage, saved)
    return preview, saved


def _complete_research_4a_4b(
    writer: MCPServer,
    seq: str,
    topic: str,
    sources: list[dict[str, Any]],
    *,
    bib_look: str,
    crit_look: str,
) -> None:
    sum_prev = _call_json(
        writer,
        "essay_research_summary",
        {"essay_id": seq, "topic": topic, "step": "preview", "sources": sources},
    )
    assert sum_prev["ok"] is True, sum_prev
    sum_save = _call_json(
        writer,
        "essay_research_summary",
        {
            "essay_id": seq,
            "topic": topic,
            "step": "save",
            "sources": sources,
            "previewFingerprint": sum_prev["previewFingerprint"],
        },
    )
    assert sum_save["ok"] is True and sum_save["stored"] is True, sum_save

    _stage_preview_and_save(writer, seq, "annotated-bibliography", bib_look)

    full_prev = _call_json(
        writer,
        "essay_research_full",
        {
            "essay_id": seq,
            "topic": topic,
            "step": "preview",
            "sources": sources,
            "clarify_context": _CLARIFY_OPEN,
        },
    )
    assert full_prev["ok"] is True, full_prev
    full_save = _call_json(
        writer,
        "essay_research_full",
        {
            "essay_id": seq,
            "topic": topic,
            "step": "save",
            "sources": sources,
            "clarify_context": _CLARIFY_OPEN,
            "previewFingerprint": full_prev["previewFingerprint"],
        },
    )
    assert full_save["ok"] is True and full_save["stored"] is True, full_save

    _stage_preview_and_save(writer, seq, "critical-review", crit_look)


def _validate_and_save(
    writer: MCPServer,
    seq: str,
    draft: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    assert "sources" not in draft
    prev = _call_json(
        writer,
        "essay_draft_validate",
        {"essay_id": seq, "draft": draft, "step": "preview"},
    )
    assert prev["ok"] is True and prev["passed"] is True, prev
    assert prev["blockers"] == [], prev
    assert len(prev["sources"]) == 5, prev
    saved = _call_json(
        writer,
        "essay_draft_validate",
        {
            "essay_id": seq,
            "step": "save",
            "use_saved_draft": True,
            "previewFingerprint": prev["previewFingerprint"],
        },
    )
    assert saved["ok"] is True and saved["stored"] is True and saved["recorded_pass"] is True, saved
    return prev, saved


def _review_preview_and_save(
    reviewer: MCPServer,
    seq: str,
    stage: str,
    verdict: str,
    constitution: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    prev = _call_json(
        reviewer,
        "essay_review",
        {
            "essay_id": seq,
            "stage": stage,
            "verdict": verdict,
            "step": "preview",
            "constitution": constitution,
        },
    )
    assert prev["ok"] is True, (stage, verdict, prev)
    assert prev.get("refused") is None, (stage, verdict, prev)
    saved = _call_json(
        reviewer,
        "essay_review",
        {
            "essay_id": seq,
            "stage": stage,
            "verdict": verdict,
            "step": "save",
            "constitution": constitution,
        },
    )
    assert saved["ok"] is True and saved["stored"] is True, (stage, verdict, saved)
    return prev, saved


def _render_word_preview_and_save(
    writer: MCPServer,
    seq: str,
    stage: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    prev = _call_json(
        writer,
        "essay_draft_render_word",
        {"essay_id": seq, "stage": stage, "use_saved_draft": True, "step": "preview"},
    )
    assert prev["ok"] is True, (stage, prev)
    saved = _call_json(
        writer,
        "essay_draft_render_word",
        {
            "essay_id": seq,
            "stage": stage,
            "use_saved_draft": True,
            "step": "save",
            "previewFingerprint": prev["previewFingerprint"],
        },
    )
    assert saved["ok"] is True and saved["wrote"] is True, (stage, saved)
    return prev, saved


def _stage7_edit_and_save(
    writer: MCPServer,
    seq: str,
    *,
    answers: str,
    edited: str,
    look: str,
) -> dict[str, Any]:
    ask = _call_json(
        writer,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "7",
            "step": "preview",
            "look": "Ready for student feedback questions on the first draft.",
        },
    )
    assert ask["ok"] is True and ask["questions"], ask
    edit_prev = _call_json(
        writer,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "7",
            "step": "preview",
            "look": look,
            "answers": answers,
            "edited": edited,
            "webCheck": {"currency": True, "tone": True, "clarity": True},
        },
    )
    assert edit_prev["ok"] is True and edit_prev["stored"] is False, edit_prev
    edit_save = _call_json(
        writer,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "7",
            "step": "save",
            "cardAction": edit_prev["cardAction"],
            "previewFingerprint": edit_prev["previewFingerprint"],
        },
    )
    assert edit_save["ok"] is True and edit_save["stored"] is True, edit_save
    assert edit_save["current"] == "8", edit_save
    return edit_save


def _assert_valid_final_docx(
    final_docx: Path,
    *,
    expected_snippets: list[str],
    expected_surnames: tuple[str, ...],
    min_citations: int = 5,
) -> tuple[str, list[str]]:
    assert final_docx.is_file(), final_docx
    with zipfile.ZipFile(final_docx) as zf:
        names = zf.namelist()
        assert not any("stylesWithEffects" in name for name in names)
        doc_xml = zf.read("word/document.xml").decode("utf-8")

    ooxml_result = OpenXmlValidator().validate(str(final_docx))
    assert ooxml_result.is_valid, [str(err) for err in ooxml_result.errors]

    final_doc = Document(str(final_docx))
    paragraphs = [p.text.strip() for p in final_doc.paragraphs if p.text.strip()]
    full_text = "\n".join(paragraphs)
    for snippet in expected_snippets:
        assert snippet in full_text, (snippet, full_text)
    assert "[@S" not in full_text
    assert "[@S" not in doc_xml

    citation_fields = [
        el.text
        for el in final_doc.element.body.iter(qn("w:instrText"))
        if el.text and "CITATION" in el.text.upper()
    ]
    assert len(citation_fields) >= min_citations, citation_fields

    ref_heading_idx = next(
        idx for idx, text in enumerate(paragraphs) if text.casefold() == "references"
    )
    ref_entries = paragraphs[ref_heading_idx + 1 :]
    assert len(ref_entries) >= len(expected_surnames), ref_entries
    for surname in expected_surnames:
        assert any(surname in entry for entry in ref_entries), (surname, ref_entries)
    return full_text, ref_entries


def _seed_markdown_sources(
    app_dir: Path,
    module: str,
    rows: list[tuple[str, str, str, str, str, str, str, str, str, str, str]],
    *,
    annotation_context: list[str] | None = None,
) -> list[dict[str, Any]]:
    upload_folder = app_dir / "uploads" / module
    upload_folder.mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, Any]] = []
    for idx, (
        source_id,
        filename,
        author,
        year,
        title,
        container,
        volume,
        issue,
        pages,
        doi,
        quote,
    ) in enumerate(rows):
        url = f"https://example.org/papers/{module.lower()}-{source_id}"
        (upload_folder / filename).write_text(
            f"{author} ({year}) '{title}', {container}, {volume}({issue}), pp. {pages}. "
            f"doi:{doi} Available at: {url}\n\n{quote}\n",
            encoding="utf-8",
        )
        ctx = (
            f" for {annotation_context[idx]}"
            if annotation_context is not None and idx < len(annotation_context)
            else ""
        )
        sources.append(
            {
                "id": source_id,
                "origin": "upload",
                "locator": f"uploads/{module}/{filename}",
                "author": author,
                "year": year,
                "title": title,
                "container": container,
                "volume": volume,
                "issue": issue,
                "pages": pages,
                "doi": doi,
                "url": url,
                "quote": quote,
                "annotation": (
                    f"{author} ({year}) examines {title.casefold()}{ctx}. "
                    f'The study notes: "{quote}"'
                ),
            }
        )
    return sources


def _assemble_pdf(objects: dict[int, bytes], *, root_id: int = 1) -> bytes:
    """Assemble a valid PDF 1.6 document with an accurate byte-offset xref table."""
    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _standard_pages_pdf(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page PDF with Helvetica text streams readable by pypdfium2."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        if page_lines:
            ops = ["BT", "/F1 11 Tf", "48 740 Td"]
            for idx, line in enumerate(page_lines):
                if idx > 0:
                    ops.append("0 -16 Td")
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        else:
            stream = b""
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    return _assemble_pdf(objects)


def _seed_pdf_sources(
    app_dir: Path,
    module: str,
    rows: list[tuple[str, str, str, str, str, str, str, str, str, str, str]],
    *,
    topic_context: str = "",
) -> list[dict[str, Any]]:
    """Write five real valid selectable-text .pdf files under uploads/<module>/."""
    upload_folder = app_dir / "uploads" / module
    upload_folder.mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, Any]] = []
    ctx = f" for {topic_context}" if topic_context else ""
    for (
        source_id,
        filename,
        author,
        year,
        title,
        container,
        volume,
        issue,
        pages,
        doi,
        quote,
    ) in rows:
        url = f"https://example.org/papers/{module.lower()}-{source_id}"
        page_num = pages.split("-", 1)[0]
        pdf_bytes = _standard_pages_pdf(
            [
                [
                    f"{author} ({year}) {title}",
                    f"{container}, {volume}({issue}), pp. {pages}.",
                    f"doi:{doi} Available at: {url}",
                    quote,
                    page_num,
                ]
            ]
        )
        (upload_folder / filename).write_bytes(pdf_bytes)
        sources.append(
            {
                "id": source_id,
                "origin": "upload",
                "locator": f"uploads/{module}/{filename}",
                "author": author,
                "year": year,
                "title": title,
                "container": container,
                "volume": volume,
                "issue": issue,
                "pages": pages,
                "doi": doi,
                "url": url,
                "quote": quote,
                "annotation": (
                    f"{author} ({year}) evaluates {title.casefold()}{ctx}. "
                    f'The paper states: "{quote}"'
                ),
            }
        )
    return sources


# ---------------------------------------------------------------------------
# Journey B: Report with named sections, Stage 6 FAIL -> essay_revise -> PASS
# ---------------------------------------------------------------------------


def test_e2e_report_with_stage6_fail_and_revise_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Report brief with named sections exercises Stage 6 FAIL block, essay_revise, and recovery."""
    module = "MOD1004AA"
    module_title = "Supply Chain Risk Management"
    assignment_title = "Regional Port Disruption Report"
    topic = "How can regional ports reduce disruption risk across maritime supply chains?"

    report_rows = [
        (
            "src-1",
            "alvarez-2020.md",
            "Alvarez, M.",
            "2020",
            "Buffer yard capacity and container dwell times",
            "Maritime Logistics Quarterly",
            "14",
            "2",
            "33-49",
            "10.5555/ports-01",
            "Expanded inland buffer yards cut container dwell spikes during seasonal berth closures.",
        ),
        (
            "src-2",
            "brooks-2021.md",
            "Brooks, T.",
            "2021",
            "Automated berth scheduling under weather volatility",
            "Port Operations Review",
            "19",
            "1",
            "12-28",
            "10.5555/ports-02",
            "Dynamic berth scheduling reduced vessel queue hours after sudden storm delays.",
        ),
        (
            "src-3",
            "chou-2022.md",
            "Chou, K.",
            "2022",
            "Rail intermodal links for coastal freight corridors",
            "Transport Corridor Studies",
            "11",
            "4",
            "101-118",
            "10.5555/ports-03",
            "Dedicated rail shuttles cleared quay backlogs faster than single-highway drayage.",
        ),
        (
            "src-4",
            "diaz-2023.md",
            "Diaz, P.",
            "2023",
            "Shared port community data platforms",
            "Supply Chain Governance",
            "8",
            "3",
            "70-86",
            "10.5555/ports-04",
            "Real-time arrival sharing lowered idle truck turns across regional feeder terminals.",
        ),
        (
            "src-5",
            "evans-2024.md",
            "Evans, H.",
            "2024",
            "Regional contingency compacts among secondary ports",
            "International Freight Policy",
            "22",
            "1",
            "55-73",
            "10.5555/ports-05",
            "Pre-agreed diversion compacts shifted critical cargo within forty-eight hours of disruption.",
        ),
    ]

    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir):
        seq = _new_version(writer, module)
        assert seq == f"{module}-1"

        module_folder = essay_dir(module)
        module_folder.mkdir(parents=True, exist_ok=True)
        (module_folder / "brief.md").write_text(
            f"Module code: {module}\n"
            f"Module title: {module_title}\n"
            f"Assignment title: {assignment_title}\n"
            f"Question: {topic}\n"
            "Title page: Include module title, module code, assignment title, and word count. "
            "Do not include student name.\n"
            "Genre: report\n"
            "Word count: 250 to 450 words\n"
            "Referencing: Harvard\n"
            "Sources: Use at least 5 academic sources.\n\n"
            "Required sections:\n"
            "- Introduction\n"
            "- Supply chain context\n"
            "- Analysis and findings\n"
            "- Conclusion\n",
            encoding="utf-8",
        )
        sources = _seed_markdown_sources(app_dir, module, report_rows)

        # Stages 1 -> 3.
        _stage_preview_and_save(
            writer,
            seq,
            "1",
            f"Question: {topic}\n"
            f"Module: {module} ({module_title})\n"
            "Genre: report.\n"
            "Word count: 250 to 450 words.\n"
            "Referencing: Harvard.\n"
            "Required sections: Introduction; Supply chain context; Analysis and findings; Conclusion.\n"
            "Title page: Include module title, module code, assignment title, and word count; "
            "do not include student name.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "2",
            "Purpose and scope: This report evaluates how regional ports reduce maritime supply "
            "chain disruption risk by combining yard buffers, dynamic berth scheduling, rail links, "
            "shared arrival data, and diversion compacts.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "3",
            "Report plan follows the four brief sections: Introduction, Supply chain context, "
            "Analysis and findings, and Conclusion.",
        )

        # Stages 4A -> 4B.
        _complete_research_4a_4b(
            writer,
            seq,
            topic,
            sources,
            bib_look=(
                "Five local maritime logistics sources annotated covering buffer yards, "
                "berth scheduling, rail shuttles, arrival data platforms, and diversion compacts."
            ),
            crit_look=(
                "Critical review confirms regional ports cut disruption risk most reliably when "
                "physical buffer capacity pairs with shared data and contingency diversion agreements."
            ),
        )

        # Stage 5 initial draft (Option B directly, omitting draft["sources"] on validate).
        sections_v1 = [
            {
                "heading": "Introduction",
                "body": (
                    "Regional ports handle critical feeder cargo for coastal economies yet remain "
                    "exposed to winter storm closures, crane equipment faults, and inland road "
                    "congestion. When a single feeder terminal slows down, importers face delayed "
                    "component deliveries and rising storage fees across downstream factories. "
                    "This report examines how regional port authorities can reduce disruption "
                    "risk across maritime supply chains through physical buffers, scheduling "
                    "tools, and inter-port operational planning [@S1; @S2]."
                ),
            },
            {
                "heading": "Supply chain context",
                "body": (
                    "Secondary coastal terminals depend on narrow berth windows and congested "
                    "single-highway road gates, so even brief vessel delays cascade inland "
                    "within hours. When quay yards reach full stacking capacity, hauliers face "
                    "unpredictable turn times and regional manufacturers miss scheduled production "
                    "slots. Transport studies show that dedicated rail shuttles cleared quay "
                    "backlogs faster than single-highway drayage across coastal corridors [@S3]. "
                    "At the same time, real-time arrival sharing lowered idle truck turns across "
                    "regional feeder terminals by aligning drayage dispatch with berth unloading "
                    "schedules [@S4]."
                ),
            },
            {
                "heading": "Analysis and findings",
                "body": (
                    "Evidence across five maritime logistics studies highlights complementary "
                    "operational levers for disruption management. Expanded inland buffer yards "
                    "cut container dwell spikes during seasonal berth closures by holding import "
                    "boxes away from saturated quays [@S1]. Dynamic berth scheduling reduced "
                    "vessel queue hours after sudden storm delays by reallocating crane gangs "
                    "and tidal windows [@S2]. Beyond single-port upgrades, pre-agreed diversion "
                    "compacts shifted critical cargo within forty-eight hours of disruption, "
                    "giving regional shippers a reliable fallback whenever one terminal closed "
                    "unexpectedly [@S5]."
                ),
            },
            {
                "heading": "Conclusion",
                "body": (
                    "Regional ports reduce maritime supply chain disruption risk most effectively "
                    "when physical capacity buffers, digital coordination, and inter-port "
                    "diversion rules operate as one system [@S1; @S2; @S3]. Combining inland "
                    "buffer yards, rail shuttles, shared arrival platforms, and diversion "
                    "compacts protects regional freight continuity under severe weather or "
                    "equipment disruption [@S4; @S5]."
                ),
            },
        ]
        stage5_look = "\n\n".join(f"## {s['heading']}\n\n{s['body']}" for s in sections_v1)
        stage5_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert stage5_res["ok"] is True and stage5_res["stored"] is True, stage5_res
        assert stage5_res["current"] == "6", stage5_res

        draft_v1: dict[str, Any] = {
            "essay_id": seq,
            "title": assignment_title,
            "referencing": "harvard",
            "assessment": "Individual report",
            "genre": "report",
            "sections": sections_v1,
        }
        _validate_and_save(writer, seq, draft_v1)

        # Stage 6 reviewer returns FAIL with concrete feedback notes.
        fail_notes = (
            "FAIL feedback: Analysis and findings lists yard buffers and berth scheduling "
            "separately without comparing how yard space and scheduling interact during a "
            "sustained weather closure. Add a direct comparative sentence in Analysis and "
            "findings before generating the first-draft Word file."
        )
        _review_preview_and_save(reviewer, seq, "6", "FAIL", fail_notes)

        # Verify essay_draft_render_word(stage="6") is blocked while FAIL stands.
        blocked_prev = _call_json(
            writer,
            "essay_draft_render_word",
            {"essay_id": seq, "stage": "6", "use_saved_draft": True, "step": "preview"},
        )
        assert blocked_prev["ok"] is True, blocked_prev
        assert blocked_prev.get("eqr") == "FAIL", blocked_prev
        assert blocked_prev["wrote"] is False, blocked_prev

        blocked_save = _call_json(
            writer,
            "essay_draft_render_word",
            {
                "essay_id": seq,
                "stage": "6",
                "use_saved_draft": True,
                "step": "save",
                "previewFingerprint": blocked_prev["previewFingerprint"],
            },
        )
        assert blocked_save["ok"] is False, blocked_save
        assert blocked_save.get("refused") == "eqr", blocked_save
        assert blocked_save.get("eqr") == "FAIL", blocked_save
        assert not (work_dir(seq) / "output" / f"{seq}.docx").exists()

        # Record revision via essay_revise (preview -> save).
        revise_msg = (
            "Add a direct comparison in Analysis and findings showing how inland yard buffers "
            "absorb cargo surges while dynamic berth scheduling compresses recovery queues "
            "[@S1; @S2]."
        )
        rev_prev = _call_json(
            writer,
            "essay_revise",
            {"essay_id": seq, "message": revise_msg, "step": "preview"},
        )
        assert rev_prev["ok"] is True and rev_prev["stored"] is False, rev_prev
        rev_save = _call_json(
            writer,
            "essay_revise",
            {"essay_id": seq, "message": revise_msg, "step": "save"},
        )
        assert rev_save["ok"] is True and rev_save["stored"] is True, rev_save

        # Update draft addressing the Stage 6 FAIL feedback, re-validate omitting sources.
        revised_sentence = (
            "Comparing both measures shows that inland yard buffers absorb immediate container "
            "surges whereas dynamic berth scheduling accelerates queue clearance once weather "
            "windows reopen [@S1; @S2]."
        )
        sections_v2 = [dict(s) for s in sections_v1]
        sections_v2[2]["body"] = f"{sections_v2[2]['body']} {revised_sentence}"
        draft_v2 = {**draft_v1, "sections": sections_v2}
        _validate_and_save(writer, seq, draft_v2)

        # Stage 6 reviewer returns PASS -> render Stage 6 Word (use_saved_draft=True).
        pass_constitution = (
            "The report answers how regional ports reduce maritime supply chain disruption risk "
            "across all four required brief sections, directly compares yard buffers with "
            "dynamic berth scheduling, and supports every claim with five Harvard sources."
        )
        _review_preview_and_save(reviewer, seq, "6", "PASS", pass_constitution)
        _render_word_preview_and_save(writer, seq, "6")
        _stage_preview_and_save(
            writer,
            seq,
            "6",
            "Stage 6 FAIL feedback addressed, independent review passed, and first-draft Word saved.",
        )

        # Stages 7 (webCheck) -> 8 -> re-validate -> Stage 7 Word render.
        stage7_edit_sentence = (
            "Joint quarterly tabletop drills ensure port operators activate diversion compacts "
            "before quay congestion reaches critical thresholds [@S4; @S5]."
        )
        _stage7_edit_and_save(
            writer,
            seq,
            answers="Add one operational sentence on joint quarterly drills for diversion compacts.",
            edited=stage7_edit_sentence,
            look="Added one operational sentence on joint quarterly drills in Conclusion.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "8",
            "Completed targeted redraft polish keeping all four brief report headings intact.",
        )

        sections_v3 = [dict(s) for s in sections_v2]
        sections_v3[3]["body"] = f"{sections_v3[3]['body']} {stage7_edit_sentence}"
        draft_v3 = {**draft_v2, "sections": sections_v3}
        _validate_and_save(writer, seq, draft_v3)
        _render_word_preview_and_save(writer, seq, "7")

        # Stage 9 reviewer PASS -> Stage 9 save -> Stage 10 close.
        _review_preview_and_save(reviewer, seq, "9", "PASS", pass_constitution)
        _stage_preview_and_save(
            writer,
            seq,
            "9",
            "Final independent review passed with revised comparative analysis and Harvard refs.",
        )
        _s10_prev, s10_save = _stage_preview_and_save(
            writer,
            seq,
            "10",
            "Final report Word document verified and closed for submission.",
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq) / "output" / f"{seq}.docx",
            expected_snippets=[
                module_title,
                "Introduction",
                "Supply chain context",
                "Analysis and findings",
                "Conclusion",
                "inland yard buffers absorb immediate container surges",
                "Joint quarterly tabletop drills ensure port operators",
            ],
            expected_surnames=("Alvarez", "Brooks", "Chou", "Diaz", "Evans"),
        )


# ---------------------------------------------------------------------------
# Journey C: Reflective diary with named/dated entries (Stage 1 to Stage 10)
# ---------------------------------------------------------------------------


def test_e2e_reflective_diary_stage1_to_10(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reflective diary brief with named/dated entries completes Stage 1 to Stage 10 cleanly."""
    module = "DIA2001AA"
    module_title = "Clinical Practice Reflection"
    assignment_title = "Individual reflective diary"
    topic = (
        "Examine clinical placement practice by reflecting on your own decisions. "
        "Write four entries. Each entry names one decision and critically analyses it "
        "with theory and evidence."
    )
    entry_names = [
        "14 October: Initial clinic triage decision",
        "28 October: Ward handover communication",
        "11 November: Escalation under staffing pressure",
        "25 November: Follow-up debrief with team",
    ]

    diary_rows = [
        (
            "src-1",
            "foster-2020.md",
            "Foster, R.",
            "2020",
            "Structured reflection cycles in clinical placements",
            "Journal of Health Practice",
            "16",
            "2",
            "20-34",
            "10.5555/diary-01",
            "Structured reflective cycles helped trainees separate emotional reactions from clinical priorities.",
        ),
        (
            "src-2",
            "grant-2021.md",
            "Grant, L.",
            "2021",
            "Standardised handover protocols on acute wards",
            "Clinical Communication Review",
            "10",
            "1",
            "45-59",
            "10.5555/diary-02",
            "Brief structured handover checklists reduced omitted patient risk details between shifts.",
        ),
        (
            "src-3",
            "harris-2022.md",
            "Harris, N.",
            "2022",
            "Early escalation habits among junior clinicians",
            "Patient Safety Quarterly",
            "13",
            "3",
            "81-96",
            "10.5555/diary-03",
            "Timely senior escalation during high workload prevented delayed triage interventions.",
        ),
        (
            "src-4",
            "ibrahim-2023.md",
            "Ibrahim, S.",
            "2023",
            "Team debriefing and psychological safety in clinics",
            "Interprofessional Care Studies",
            "7",
            "4",
            "112-127",
            "10.5555/diary-04",
            "Short post-shift team debriefs improved shared learning without assigning personal blame.",
        ),
        (
            "src-5",
            "keller-2024.md",
            "Keller, D.",
            "2024",
            "Triage prioritisation under uncertain patient symptoms",
            "Primary Care Decision Making",
            "18",
            "2",
            "64-79",
            "10.5555/diary-05",
            "Explicit reassessment windows improved triage accuracy when initial patient signs were ambiguous.",
        ),
    ]

    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir):
        seq = _new_version(writer, module)
        assert seq == f"{module}-1"

        module_folder = essay_dir(module)
        module_folder.mkdir(parents=True, exist_ok=True)
        (module_folder / "brief.md").write_text(
            f"Assignment title: {assignment_title}\n\n"
            f"Module title: {module_title}\n"
            f"Module code: {module}\n"
            "Genre: reflective diary\n\n"
            "Aim: Examine clinical placement practice by reflecting on your own decisions.\n\n"
            "Assignment task: Write four entries. Each entry names one decision and critically "
            "analyses it with theory and evidence.\n\n"
            "The main body is a reflective diary. First person is allowed.\n\n"
            "Entries:\n" + "".join(f"- {name}\n" for name in entry_names) + "\n"
            "The whole diary is 340 words, plus or minus 10%.\n\n"
            "Title page: Include module title, module code, assignment title, and word count. "
            "Do not include student name.\n"
            "Referencing: Harvard\n"
            "Sources: Use at least 5 academic sources.\n",
            encoding="utf-8",
        )
        sources = _seed_markdown_sources(
            app_dir,
            module,
            diary_rows,
            annotation_context=[
                entry_names[0],
                entry_names[1],
                entry_names[2],
                entry_names[3],
                entry_names[0],
            ],
        )

        # Stages 1 -> 3 (carrying all exact brief entry names, never generic "Entry N").
        names_joined = "; ".join(entry_names)
        _stage_preview_and_save(
            writer,
            seq,
            "1",
            f"Format: reflective diary.\n"
            f"Question: {topic}\n"
            f"Module: {module} ({module_title})\n"
            f"Named entries: {names_joined}.\n"
            "Word count: 340 words, plus or minus 10%.\n"
            "Referencing: Harvard.\n"
            "Title page: Include module title, module code, assignment title, and word count; "
            "do not include student name.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "2",
            f"Diary entries locked to four placement decisions: {names_joined}. "
            "Each entry analyses one personal decision using clinical practice theory and evidence.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "3",
            f"Diary plan allocates roughly 85 words to each named entry: {names_joined}.",
        )

        # Stages 4A -> 4B.
        _complete_research_4a_4b(
            writer,
            seq,
            topic,
            sources,
            bib_look=(
                "Five clinical reflection sources annotated covering reflective cycles, "
                "handover checklists, senior escalation, team debriefs, and triage reassessment."
            ),
            crit_look=(
                "Critical review links structured reflection, concise handover protocols, early "
                "escalation, and blame-free debriefs to safer trainee decision making."
            ),
        )

        # Stage 5 reflective diary draft (~330 words across the 4 exact named entries).
        diary_sections = [
            {
                "heading": entry_names[0],
                "body": (
                    "During my morning clinic I decided to schedule a fifteen-minute reassessment "
                    "for an anxious patient whose chest discomfort appeared mild on arrival. "
                    "At first I felt hesitant to delay routine appointments, yet reflecting "
                    "afterward showed that structured reflective cycles help separate initial "
                    "discomfort from clinical priority [@S1]. Research confirms that explicit "
                    "reassessment windows improve triage accuracy when early symptoms remain "
                    "ambiguous [@S5]. In future clinic shifts I will always document clear "
                    "reassessment review triggers immediately rather than relying on hurried memory."
                ),
            },
            {
                "heading": entry_names[1],
                "body": (
                    "At shift change I decided to condense my verbal handover into three ordered "
                    "risk points instead of reading every routine observation aloud. Initially I "
                    "worried that a shorter summary might sound abrupt to senior nurses. "
                    "Critically evaluating the exchange against handover evidence showed that "
                    "brief structured handover checklists reduce omitted risk details between "
                    "shifts [@S2]. Applying reflective theory also clarified why concise "
                    "signposting protected patient continuity while respecting busy colleagues' "
                    "time [@S1]."
                ),
            },
            {
                "heading": entry_names[2],
                "body": (
                    "When two admissions arrived together during an understaffed evening, I "
                    "decided to call the duty registrar early rather than attempting to clear "
                    "both assessments alone. I felt uncomfortable admitting my workload limit, "
                    "because I wanted to appear self-sufficient. However, safety evidence shows "
                    "that timely senior escalation during heavy workload prevents delayed triage "
                    "interventions [@S3]. Pairing early escalation with clear reassessment timing "
                    "kept both patients monitored safely until senior cover arrived [@S5]."
                ),
            },
            {
                "heading": entry_names[3],
                "body": (
                    "After the busy rotation ended I decided to raise the staffing bottleneck "
                    "during our short Friday team debrief. I feared the discussion might sound "
                    "like a personal complaint, so I framed my points around shared workflow "
                    "steps. Evidence indicates that short post-shift debriefs build shared "
                    "learning without assigning personal blame [@S4]. Listening to my mentor's "
                    "perspective confirmed that structured handover habits and early escalation "
                    "work best when the whole clinic reviews pressures openly [@S2; @S4]."
                ),
            },
        ]
        stage5_look = "\n\n".join(f"## {s['heading']}\n\n{s['body']}" for s in diary_sections)
        stage5_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert stage5_res["ok"] is True and stage5_res["stored"] is True, stage5_res
        assert stage5_res["current"] == "6", stage5_res

        draft_v1: dict[str, Any] = {
            "essay_id": seq,
            "title": assignment_title,
            "referencing": "harvard",
            "assessment": assignment_title,
            "genre": "diary",
            "sections": diary_sections,
        }
        _validate_and_save(writer, seq, draft_v1)

        # Stage 6 reviewer PASS + Word render + Stage 6 save.
        diary_constitution = (
            "The reflective diary covers all four named placement decisions in first person, "
            "critically evaluates each decision with clinical theory and five Harvard sources, "
            "and stays within the 340-word band."
        )
        _review_preview_and_save(reviewer, seq, "6", "PASS", diary_constitution)
        _render_word_preview_and_save(writer, seq, "6")
        _stage_preview_and_save(
            writer,
            seq,
            "6",
            "Independent review passed and first-draft reflective diary Word file saved.",
        )

        # Stage 7 (webCheck) -> Stage 8 -> re-validate -> Stage 7 Word render.
        stage7_edit_sentence = (
            "Keeping a brief pocket log after each debrief now turns team feedback into "
            "concrete habits for the next placement week [@S4]."
        )
        _stage7_edit_and_save(
            writer,
            seq,
            answers="Add one concrete reflection sentence in the final entry on turning debrief feedback into habits.",
            edited=stage7_edit_sentence,
            look="Added one concrete follow-up habit sentence to the final diary entry.",
        )
        _stage_preview_and_save(
            writer,
            seq,
            "8",
            "Polished reflective transitions while preserving all four dated entry headings.",
        )

        diary_sections_v2 = [dict(s) for s in diary_sections]
        diary_sections_v2[3]["body"] = f"{diary_sections_v2[3]['body']} {stage7_edit_sentence}"
        draft_v2 = {**draft_v1, "sections": diary_sections_v2}
        _validate_and_save(writer, seq, draft_v2)
        _render_word_preview_and_save(writer, seq, "7")

        # Stage 9 reviewer PASS -> Stage 9 save -> Stage 10 close.
        _review_preview_and_save(reviewer, seq, "9", "PASS", diary_constitution)
        _stage_preview_and_save(
            writer,
            seq,
            "9",
            "Final independent review passed on reflective diary with all named entries.",
        )
        _s10_prev, s10_save = _stage_preview_and_save(
            writer,
            seq,
            "10",
            "Final reflective diary Word document verified and closed for submission.",
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq) / "output" / f"{seq}.docx",
            expected_snippets=[
                module_title,
                *entry_names,
                "Keeping a brief pocket log after each debrief",
            ],
            expected_surnames=("Foster", "Grant", "Harris", "Ibrahim", "Keller"),
        )


# ---------------------------------------------------------------------------
# Journey D: Real .pdf uploads, Option B, word-band ack, and local Word edit
# ---------------------------------------------------------------------------


def test_e2e_pdf_uploads_option_b_word_band_ack_and_local_word_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real .pdf uploads, Option B out-of-band ack, and local Word edit roll-forward."""
    module = "PDF3001AA"
    module_title = "Coastal Infrastructure Policy"
    assignment_title = "Coastal Flood Defence Essay"
    topic = "How can coastal towns balance seawall upgrades with managed retreat?"

    pdf_rows = [
        (
            "src-1",
            "lambert-2020.pdf",
            "Lambert, C.",
            "2020",
            "Seawall maintenance costs along eroding coastlines",
            "Coastal Engineering Policy",
            "15",
            "1",
            "18-34",
            "10.5555/coast-01",
            "Rising tidal surges doubled annual seawall maintenance bills along low-lying estuaries.",
        ),
        (
            "src-2",
            "morris-2021.pdf",
            "Morris, E.",
            "2021",
            "Saltmarsh restoration for coastal wave attenuation",
            "Estuarine Adaptation Journal",
            "9",
            "2",
            "41-57",
            "10.5555/coast-02",
            "Restored coastal saltmarsh buffers reduced onshore wave energy during winter spring tides.",
        ),
        (
            "src-3",
            "nelson-2022.pdf",
            "Nelson, G.",
            "2022",
            "Voluntary buyout timing in managed coastal retreat",
            "Planning and Resilience",
            "20",
            "3",
            "90-108",
            "10.5555/coast-03",
            "Early voluntary buyout funds lowered relocation conflict in flood-prone coastal wards.",
        ),
        (
            "src-4",
            "ortega-2023.pdf",
            "Ortega, V.",
            "2023",
            "Hybrid flood barriers for historic harbour districts",
            "Urban Waterfront Studies",
            "11",
            "4",
            "130-146",
            "10.5555/coast-04",
            "Targeted harbour seawalls protected dense civic centres while outer marshes absorbed surge.",
        ),
        (
            "src-5",
            "parker-2024.pdf",
            "Parker, B.",
            "2024",
            "Long-term municipal budgets for shoreline adaptation",
            "Regional Climate Finance",
            "6",
            "1",
            "7-23",
            "10.5555/coast-05",
            "Multi-decade adaptation budgets prevented emergency repair spending from crowding out retreat.",
        ),
    ]

    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir):
        seq1 = _new_version(writer, module)
        assert seq1 == f"{module}-1"

        module_folder = essay_dir(module)
        module_folder.mkdir(parents=True, exist_ok=True)
        (module_folder / "brief.md").write_text(
            f"Module code: {module}\n"
            f"Module title: {module_title}\n"
            f"Assignment title: {assignment_title}\n"
            f"Question: {topic}\n"
            "Title page: Include module title, module code, assignment title, and word count. "
            "Do not include student name.\n"
            "Genre: essay\n"
            "Word count: 180 to 230 words\n"
            "Referencing: Harvard\n"
            "Sources: Use at least 5 academic sources.\n",
            encoding="utf-8",
        )
        # Generate 5 real valid selectable-text .pdf files under uploads/PDF3001AA/.
        sources = _seed_pdf_sources(
            app_dir,
            module,
            pdf_rows,
            topic_context="coastal towns balancing seawall upgrades with managed retreat",
        )
        for src in sources:
            pdf_file = app_dir / src["locator"]
            assert pdf_file.is_file() and pdf_file.read_bytes().startswith(b"%PDF-1.6")

        # Stages 1 -> 3.
        stage1_look = (
            f"Question: {topic}\n"
            f"Module: {module} ({module_title})\n"
            "Genre: essay.\n"
            "Word count: 180 to 230 words.\n"
            "Referencing: Harvard.\n"
            "Sources: At least 5 academic sources.\n"
            "Title page: Include module title, module code, assignment title, and word count; "
            "do not include student name."
        )
        stage2_look = (
            "Thesis: Coastal towns balance seawall upgrades with managed retreat most effectively "
            "by hardening dense harbour cores while funding early retreat and saltmarsh buffers "
            "along outer shorelines."
        )
        stage3_look = (
            "Plan covers four sections: Introduction, Hard Defences and Rising Costs, "
            "Managed Retreat and Natural Buffers, and Conclusion."
        )
        _stage_preview_and_save(writer, seq1, "1", stage1_look)
        _stage_preview_and_save(writer, seq1, "2", stage2_look)
        _stage_preview_and_save(writer, seq1, "3", stage3_look)

        # Stages 4A -> 4B reading the real .pdf uploads.
        bib_look = (
            "Five local PDF studies annotated covering seawall upkeep, saltmarsh attenuation, "
            "voluntary buyouts, hybrid harbour barriers, and multi-decade climate budgets."
        )
        crit_look = (
            "Critical review shows seawalls remain viable only for compact civic cores when "
            "paired with multi-decade budgets, early buyouts, and natural marsh attenuation."
        )
        _complete_research_4a_4b(
            writer,
            seq1,
            topic,
            sources,
            bib_look=bib_look,
            crit_look=crit_look,
        )

        # Stage 5 Option B (full draft directly, NO essay_writing_sheet).
        # Intentionally ~247 words (slightly above the brief's 180-230 word band).
        sections_v1 = [
            {
                "heading": "Introduction",
                "body": (
                    "Coastal towns face rising tidal surges that strain older flood walls and "
                    "local budgets. Councils must decide where concrete upgrades remain sensible "
                    "and where shoreline retreat offers safer long-term protection. This essay "
                    "argues that coastal towns balance seawall upgrades with managed retreat by "
                    "defending compact harbour centres while funding early retreat and natural "
                    "buffers along exposed outer edges [@S1; @S4]."
                ),
            },
            {
                "heading": "Hard Defences and Rising Costs",
                "body": (
                    "Upgrading seawalls across every kilometre of shoreline has become financially "
                    "unsustainable for smaller municipalities. Rising tidal surges doubled annual "
                    "seawall maintenance bills along low-lying estuaries, leaving councils vulnerable "
                    "to recurring repair deficits [@S1]. However, selective engineering still plays "
                    "a vital role in high-density districts. Targeted harbour seawalls protected "
                    "dense civic centres while outer marshes absorbed surge during storm events "
                    "[@S4]. Focusing hard engineering on historic cores avoids locking entire "
                    "towns into unaffordable wall replacements."
                ),
            },
            {
                "heading": "Managed Retreat and Natural Buffers",
                "body": (
                    "Where residential density is lower, managed retreat and ecological buffers "
                    "lower long-term exposure. Restored saltmarsh buffers reduced onshore wave "
                    "energy during winter spring tides, lowering pressure on adjacent dykes [@S2]. "
                    "Social acceptance depends heavily on transparent funding timetables. Early "
                    "voluntary buyout funds lowered relocation conflict in flood-prone coastal "
                    "wards [@S3]. Steady fiscal planning also matters because multi-decade "
                    "adaptation budgets prevented emergency repair spending from crowding out "
                    "retreat commitments [@S5]."
                ),
            },
            {
                "heading": "Conclusion",
                "body": (
                    "Balancing seawall upgrades with managed retreat requires spatial discipline "
                    "and predictable funding rather than uniform engineering [@S1; @S5]. Coastal "
                    "towns protect civic cores with targeted harbour barriers while using "
                    "restored saltmarshes and early buyout funds to transition vulnerable outer "
                    "edges safely [@S2; @S3; @S4]."
                ),
            },
        ]
        word_total = sum(len(s["body"].split()) for s in sections_v1)
        assert 235 <= word_total <= 290, word_total

        stage5_look = "\n\n".join(f"## {s['heading']}\n\n{s['body']}" for s in sections_v1)
        stage5_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq1, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert stage5_res["ok"] is True and stage5_res["stored"] is True, stage5_res
        assert stage5_res["current"] == "6", stage5_res
        assert not (work_dir(seq1) / "writing-sheet.docx").exists()

        # Validate WITHOUT word_count_acknowledged -> must flag/block out-of-band word count.
        draft_unacked: dict[str, Any] = {
            "essay_id": seq1,
            "title": assignment_title,
            "referencing": "harvard",
            "assessment": "Individual essay",
            "sections": sections_v1,
        }
        assert "sources" not in draft_unacked
        unacked_val = _call_json(
            writer,
            "essay_draft_validate",
            {"essay_id": seq1, "draft": draft_unacked, "step": "preview"},
        )
        assert unacked_val["passed"] is False, unacked_val
        blocker_codes = {item["code"] for item in unacked_val.get("blockers") or []}
        assert "word-count" in blocker_codes, unacked_val

        # Validate WITH word_count_acknowledged=True (still omitting draft["sources"]).
        draft_acked = {**draft_unacked, "word_count_acknowledged": True}
        val_prev, _val_save = _validate_and_save(writer, seq1, draft_acked)
        note_codes = {item["code"] for item in val_prev.get("notes") or []}
        assert "word-count" in note_codes, val_prev

        # Stage 6 reviewer PASS + Stage 6 Word render.
        coast_constitution = (
            "The essay answers how coastal towns balance seawall upgrades with managed retreat "
            "using five local PDF sources in Harvard style with acknowledged shorter length."
        )
        _review_preview_and_save(reviewer, seq1, "6", "PASS", coast_constitution)
        _render_word_preview_and_save(writer, seq1, "6")
        _stage_preview_and_save(
            writer,
            seq1,
            "6",
            "Independent review passed and first-draft Word file saved for PDF3001AA-1.",
        )

        # Student edits the saved .docx locally and drops it into loose/ for essay_intake roll-forward.
        parent_docx = work_dir(seq1) / "output" / f"{seq1}.docx"
        parent_bytes_before = parent_docx.read_bytes()
        local_edit_sentence = (
            "Parish consultations showed that transparent buyout timelines reassured coastal "
            "residents."
        )
        edited_loose = app_dir / "loose" / "coastal-local-edit.docx"
        edited_loose.parent.mkdir(parents=True, exist_ok=True)
        local_doc = Document(str(parent_docx))
        target_para = next(
            p for p in local_doc.paragraphs if "Early voluntary buyout funds" in p.text
        )
        target_para.add_run(f" {local_edit_sentence}")
        local_doc.save(str(edited_loose))

        intake_prev = _call_json(
            writer,
            "essay_intake",
            {"name": edited_loose.name, "step": "preview"},
        )
        assert intake_prev["ok"] is True, intake_prev
        assert intake_prev["identified"] is True, intake_prev
        assert intake_prev["kind"] == "output", intake_prev
        assert intake_prev["essay_id"] == f"{module}-2", intake_prev
        assert intake_prev["wrote"] is False, intake_prev

        intake_save = _call_json(
            writer,
            "essay_intake",
            {"name": edited_loose.name, "step": "save"},
        )
        assert intake_save["ok"] is True and intake_save["wrote"] is True, intake_save
        seq2 = str(intake_save["essay_id"])
        assert seq2 == f"{module}-2", intake_save
        assert parent_docx.read_bytes() == parent_bytes_before

        child_uploaded_docx = work_dir(seq2) / "output" / f"{seq2}.docx"
        assert child_uploaded_docx.is_file()
        child_uploaded_text = "\n".join(
            p.text for p in Document(str(child_uploaded_docx)).paragraphs
        )
        assert local_edit_sentence in child_uploaded_text

        # Walk the rolled-forward sequence PDF3001AA-2 cleanly through Stage 10.
        # Stage 1 runs fresh; Stages 2 and 3 present inherited parent locks (lockChoice="keep").
        _stage_preview_and_save(writer, seq2, "1", stage1_look)
        for lock_stage in ("2", "3"):
            ask = _call_json(
                writer,
                "essay_stage",
                {"essay_id": seq2, "stage": lock_stage, "step": "preview"},
            )
            assert ask["ok"] is True and ask.get("prior_saved_lock"), (lock_stage, ask)
            assert set(ask.get("lock_choices") or ()) == {"revise", "keep", "relock"}, ask
            kept = _call_json(
                writer,
                "essay_stage",
                {"essay_id": seq2, "stage": lock_stage, "step": "preview", "lockChoice": "keep"},
            )
            assert kept["ok"] is True and kept["stored"] is True, (lock_stage, kept)
        _stage_preview_and_save(writer, seq2, "annotated-bibliography", bib_look)
        _stage_preview_and_save(writer, seq2, "critical-review", crit_look)

        sections_v2 = [dict(s) for s in sections_v1]
        sections_v2[2]["body"] = f"{sections_v2[2]['body']} {local_edit_sentence}"
        stage5_v2_look = "\n\n".join(f"## {s['heading']}\n\n{s['body']}" for s in sections_v2)
        stage5_v2_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq2, "stage": "5", "step": "preview", "look": stage5_v2_look},
        )
        assert stage5_v2_res["ok"] is True and stage5_v2_res["stored"] is True, stage5_v2_res
        assert stage5_v2_res["current"] == "6", stage5_v2_res

        draft_v2: dict[str, Any] = {
            "essay_id": seq2,
            "title": assignment_title,
            "referencing": "harvard",
            "assessment": "Individual essay",
            "word_count_acknowledged": True,
            "sections": sections_v2,
        }
        _validate_and_save(writer, seq2, draft_v2)

        _review_preview_and_save(reviewer, seq2, "6", "PASS", coast_constitution)
        _stage_preview_and_save(
            writer,
            seq2,
            "6",
            "Independent review passed on the locally edited rolled-forward Word file.",
        )

        stage7_edit_sentence = (
            "Publishing five-year coastal reserve accounts lets residents verify that retreat "
            "grants remain ring-fenced [@S5]."
        )
        _stage7_edit_and_save(
            writer,
            seq2,
            answers="Add one sentence on publishing five-year coastal reserve accounts.",
            edited=stage7_edit_sentence,
            look="Added one sentence on publishing five-year coastal reserve accounts.",
        )
        _stage_preview_and_save(
            writer,
            seq2,
            "8",
            "Completed minimal polish preserving local Word edit and acknowledged length.",
        )

        sections_v3 = [dict(s) for s in sections_v2]
        sections_v3[3]["body"] = f"{sections_v3[3]['body']} {stage7_edit_sentence}"
        draft_v3 = {**draft_v2, "sections": sections_v3}
        _validate_and_save(writer, seq2, draft_v3)
        _render_word_preview_and_save(writer, seq2, "7")

        _review_preview_and_save(reviewer, seq2, "9", "PASS", coast_constitution)
        _stage_preview_and_save(
            writer,
            seq2,
            "9",
            "Final independent review passed on PDF3001AA-2 with local edit preserved.",
        )
        _s10_prev, s10_save = _stage_preview_and_save(
            writer,
            seq2,
            "10",
            "Final Word document for PDF3001AA-2 verified and closed for submission.",
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq2) / "output" / f"{seq2}.docx",
            expected_snippets=[
                module,
                module_title,
                local_edit_sentence,
                "Publishing five-year coastal reserve accounts",
            ],
            expected_surnames=("Lambert", "Morris", "Nelson", "Ortega", "Parker"),
        )
