"""End-to-end MCP angry-path tests for high-risk student failure and recovery journeys.

Covers four real-student failure & recovery journeys against the real mounted
writer and reviewer MCP servers with zero external network calls, zero API keys,
and isolated HOME under ``tmp_path``:

1. Messy Word writing sheet edited only in the Mac deliverable copy (missing
   ``[End section guide]`` and ``Your draft:``, blank section, accidental bare
   author-year citation), followed by clean recovery through Stage 10.
2. Stage 9 reviewer ``FAIL`` blocking Stage 9 confirmation/advance, followed by
   ``essay_revise``, re-validation, Word re-render, Stage 9 ``PASS``, and Stage 10.
3. Version 2 clone (``essay_version_new``), ``lockChoice="keep"``, ``paperChoice``
   (``keep``/``drop``/``replace``), stale ``previewFingerprint`` refusal without
   disk mutation, Stage 7 ``"all fine"`` no-change shortcut (omitting ``edited``
   and ``webCheck``), and parent immutability verification.
4. Corrupt/unreadable ``.pdf`` and retracted source refusal at Stage 4A/4B with
   zero phantom entries in ``sources.json``, followed by clean 5-source recovery
   through Stage 10.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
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
from essay_writer.install.first_run_mac import (
    MAC_HANDOFF_SECRET,
    sequence_mac_deliverables_dir,
)
from essay_writer.server import build_review_server, build_server
from essay_writer.word.writing_sheet import (
    DRAFT_LABEL,
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    WRITING_SHEET_NAME,
)
from essay_writer.workspace.paths import essay_dir, work_dir

_CLARIFY_OPEN: dict[str, dict[str, bool]] = {
    "objective": {"leave_open": True},
    "background": {"leave_open": True},
    "issues": {"leave_open": True},
    "guidance": {"leave_open": True},
}

_HEAT_ROWS: list[tuple[str, str, str, str, str, str, str, str, str, str, str]] = [
    (
        "src-1",
        "smith-2020.md",
        "Smith, J.",
        "2020",
        "Urban tree canopy cooling in dense neighbourhoods",
        "Journal of Urban Climate",
        "12",
        "1",
        "14-29",
        "10.5555/urban-climate-01",
        "Street canopy expansion lowered peak afternoon air temperatures by two degrees across dense blocks.",
    ),
    (
        "src-2",
        "jones-2021.md",
        "Jones, A.",
        "2021",
        "Reflective roof standards for residential retrofits",
        "Building Policy Review",
        "9",
        "3",
        "44-61",
        "10.5555/urban-climate-02",
        "Reflective roof coatings reduced summer indoor peak heat loads across low-rise apartment stock.",
    ),
    (
        "src-3",
        "patel-2022.md",
        "Patel, R.",
        "2022",
        "Permeable transit corridors and surface heat retention",
        "Cities and Environment",
        "15",
        "2",
        "88-104",
        "10.5555/urban-climate-03",
        "Permeable paving moderated daytime heat retention along bus corridors and pedestrian crossings.",
    ),
    (
        "src-4",
        "chen-2023.md",
        "Chen, L.",
        "2023",
        "Municipal heat action plans and community clinics",
        "Public Health Governance",
        "21",
        "4",
        "210-226",
        "10.5555/urban-climate-04",
        "Coordinated municipal heat plans linked shaded transit stops with neighbourhood cooling centres.",
    ),
    (
        "src-5",
        "garcia-2024.md",
        "Garcia, M.",
        "2024",
        "Equitable funding for urban blue-green infrastructure",
        "Environmental Equity Quarterly",
        "7",
        "1",
        "5-22",
        "10.5555/urban-climate-05",
        "Targeted maintenance grants narrowed cooling access gaps between lower-income and affluent wards.",
    ),
]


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
    *,
    with_mac_dir: bool = False,
) -> Iterator[tuple[MCPServer, MCPServer, Path, Path]]:
    """Bootstrap isolated HOME, env vars, and real mounted writer + reviewer MCP servers."""
    home = tmp_path / "home"
    home.mkdir()
    app_dir = home / "Documents" / "Essay-writer" / "app"
    kb1_dir = home / "Documents" / "Essay-writer" / "KB1"
    mac_dir = home / "Documents" / "Essay Bot"

    real_which = shutil.which
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    for var in (
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "XAI_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        MAC_HANDOFF_SECRET,
        "ESSAY_WRITER_MAC_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    if with_mac_dir:
        mac_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_HOME", "open")
        monkeypatch.setenv(MAC_HANDOFF_SECRET, str(mac_dir))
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
        yield writer, reviewer, app_dir, mac_dir
    finally:
        reset_status()


def _new_version(writer: MCPServer, module: str, *, parent: str | None = None) -> str:
    args: dict[str, Any] = {"module": module, "step": "preview"}
    if parent is not None:
        args["parent"] = parent
    prev = _call_json(writer, "essay_version_new", args)
    assert prev["ok"] is True, prev
    save_args: dict[str, Any] = {
        "module": module,
        "step": "save",
        "previewFingerprint": prev["previewFingerprint"],
    }
    if parent is not None:
        save_args["parent"] = parent
    saved = _call_json(writer, "essay_version_new", save_args)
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
    *,
    expected_source_count: int = 5,
) -> tuple[dict[str, Any], dict[str, Any]]:
    assert "sources" not in draft
    prev = _call_json(
        writer,
        "essay_draft_validate",
        {"essay_id": seq, "draft": draft, "step": "preview"},
    )
    assert prev["ok"] is True and prev["passed"] is True, prev
    assert prev["blockers"] == [], prev
    assert len(prev["sources"]) == expected_source_count, prev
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


def _assert_valid_final_docx(
    final_docx: Path,
    *,
    expected_snippets: list[str],
    expected_surnames: tuple[str, ...],
    forbidden_snippets: tuple[str, ...] = (),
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
    for forbidden in forbidden_snippets:
        assert forbidden not in full_text, (forbidden, full_text)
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
    assert len(ref_entries) == len(expected_surnames), ref_entries
    for surname in expected_surnames:
        assert any(surname in entry for entry in ref_entries), (surname, ref_entries)
    return full_text, ref_entries


def _seed_markdown_sources(
    app_dir: Path,
    module: str,
    rows: list[tuple[str, str, str, str, str, str, str, str, str, str, str]],
) -> list[dict[str, Any]]:
    upload_folder = app_dir / "uploads" / module
    upload_folder.mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, Any]] = []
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
        (upload_folder / filename).write_text(
            f"{author} ({year}) '{title}', {container}, {volume}({issue}), pp. {pages}. "
            f"doi:{doi} Available at: {url}\n\n{quote}\n",
            encoding="utf-8",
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
                    f"{author} ({year}) examines {title.casefold()} for municipal heat policy. "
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
) -> list[dict[str, Any]]:
    """Write real valid selectable-text .pdf files under uploads/<module>/."""
    upload_folder = app_dir / "uploads" / module
    upload_folder.mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, Any]] = []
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
        pdf_name = Path(filename).with_suffix(".pdf").name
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
        (upload_folder / pdf_name).write_bytes(pdf_bytes)
        sources.append(
            {
                "id": source_id,
                "origin": "upload",
                "locator": f"uploads/{module}/{pdf_name}",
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
                    f"{author} ({year}) examines {title.casefold()} for municipal heat policy. "
                    f'The study notes: "{quote}"'
                ),
            }
        )
    return sources


def _write_heat_brief(module: str) -> tuple[str, str, str]:
    module_title = "Urban Climate Policy"
    title = "Equitable Municipal Heat Adaptation Policies"
    topic = "How can municipal heat adaptation policies reduce urban climate risk equitably?"
    module_folder = essay_dir(module)
    module_folder.mkdir(parents=True, exist_ok=True)
    (module_folder / "brief.md").write_text(
        f"Module code: {module}\n"
        f"Module title: {module_title}\n"
        f"Question: {topic}\n"
        "Title page: Include module title, module code, assignment title, and word count. "
        "Do not include student name.\n"
        "Genre: essay\n"
        "Word count: 250 to 450 words\n"
        "Referencing: Harvard\n"
        "Sources: Use at least 5 academic sources.\n",
        encoding="utf-8",
    )
    return module_title, title, topic


def _heat_stage1_to_3(
    writer: MCPServer, seq: str, module: str, module_title: str, topic: str
) -> tuple[str, str, str]:
    stage1_look = (
        f"Question: {topic}\n"
        f"Module: {module} ({module_title})\n"
        "Genre: essay.\n"
        "Word count: 250 to 450 words.\n"
        "Referencing: Harvard.\n"
        "Sources: At least 5 academic sources.\n"
        "Title page: Include module title, module code, assignment title, and word count; "
        "do not include student name."
    )
    stage2_look = (
        "Position: Municipal heat adaptation reduces climate risk fairly only when councils "
        "pair canopy, cool roofs, and permeable streets with targeted ward funding."
    )
    stage3_look = (
        "Plan covers five sections: Introduction, Canopy and Reflective Retrofits, "
        "Transit Corridors and Surface Heat, Governance and Equitable Funding, and Conclusion."
    )
    _stage_preview_and_save(writer, seq, "1", stage1_look)
    _stage_preview_and_save(writer, seq, "2", stage2_look)
    _stage_preview_and_save(writer, seq, "3", stage3_look)
    return stage1_look, stage2_look, stage3_look


def _heat_writing_sheet_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Introduction",
            "word_target": 65,
            "bullets": [
                "Define urban heat risk and why municipal policy matters.",
                "State thesis: combined physical cooling and targeted funding work equitably.",
            ],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "Canopy and Reflective Retrofits",
            "word_target": 75,
            "bullets": ["Compare street tree canopy cooling with reflective roof standards."],
            "facts": ["Street canopy lowered afternoon air temperatures by two degrees (@S1)."],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "Transit Corridors and Surface Heat",
            "word_target": 70,
            "bullets": ["Show how permeable paving cools pedestrian and bus corridors."],
            "sources": ["@S3"],
        },
        {
            "heading": "Governance and Equitable Funding",
            "word_target": 75,
            "bullets": [
                "Link heat action plans with neighbourhood cooling centres and maintenance grants."
            ],
            "sources": ["@S4", "@S5"],
        },
        {
            "heading": "Conclusion",
            "word_target": 55,
            "bullets": ["Summarise the combined policy judgement without adding new evidence."],
            "sources": ["@S1", "@S5"],
        },
    ]


def _heat_student_sections(
    *,
    cites: tuple[str, str, str, str, str] = ("@S1", "@S2", "@S3", "@S4", "@S5"),
) -> dict[str, list[str]]:
    s1, s2, s3, s4, s5 = cites
    return {
        "Introduction": [
            (
                "Dense cities face growing summer heat waves because dark roofs and paved roads "
                "trap daytime warmth overnight. Municipal governments shape this risk through "
                "building standards, street design, and public health planning. This essay argues "
                "that local heat adaptation reduces climate risk fairly only when councils combine "
                f"physical cooling measures with targeted funding for vulnerable districts [{s1}; {s2}]."
            )
        ],
        "Canopy and Reflective Retrofits": [
            (
                "Physical cooling works best when outdoor shade and building retrofits reinforce "
                "each other. Expanding street tree canopy lowered peak afternoon air temperatures "
                "by two degrees across dense blocks, offering immediate relief along residential "
                f"walkways [{s1}]. At the same time, reflective roof coatings reduced summer indoor "
                "heat loads in low-rise apartments where older households often lack mechanical "
                f"air conditioning [{s2}]. Pairing both tools protects residents indoors and outdoors."
            )
        ],
        "Transit Corridors and Surface Heat": [
            (
                "Daily travel exposes commuters and older residents to extreme pavement heat even "
                "when nearby buildings stay cool. Evidence from urban street trials shows that "
                "permeable paving moderated daytime heat retention along busy bus corridors and "
                f"pedestrian crossings [{s3}]. Upgrading transit corridors alongside residential "
                "blocks ensures that people who walk or rely on public buses experience lower "
                f"thermal stress throughout working days [{s3}]."
            )
        ],
        "Governance and Equitable Funding": [
            (
                "Technical upgrades alone cannot guarantee fair outcomes unless councils match "
                "infrastructure with social support and steady budgets. Municipal heat action "
                "plans that linked shaded transit stops with neighbourhood cooling centres "
                f"improved protection during severe heat alerts [{s4}]. However, poorer districts "
                "frequently fall behind when cities rely on short grants. Targeted maintenance "
                "funding narrowed cooling access gaps between lower-income and affluent wards "
                f"over time [{s5}]."
            )
        ],
        "Conclusion": [
            (
                "Municipal heat adaptation succeeds when physical interventions and fair budgets "
                "move together. Tree canopy, reflective roofs, and permeable transit streets "
                f"cut physical heat exposure across daily life [{s1}; {s2}; {s3}]. Linking those "
                "upgrades to community cooling plans and long-term ward funding ensures every "
                f"neighbourhood shares the protection [{s4}; {s5}]."
            )
        ],
    }


def _build_draft_payload(
    seq: str,
    title: str,
    sections_map: dict[str, list[str]],
) -> dict[str, Any]:
    """Structured draft payload intentionally omitting draft['sources']."""
    return {
        "essay_id": seq,
        "title": title,
        "referencing": "harvard",
        "assessment": "Individual essay",
        "sections": [
            {"heading": heading, "body": "\n\n".join(paragraphs)}
            for heading, paragraphs in sections_map.items()
        ],
    }


def _remove_paragraph(para: Any) -> None:
    parent = para._element.getparent()
    if parent is not None:
        parent.remove(para._element)


def _edit_writing_sheet_messy(
    path: Path,
    drafts: dict[str, list[str]],
    *,
    delete_end_and_label_for: set[str] = frozenset(),
) -> None:
    """Apply realistic messy student edits to writing-sheet.docx in place."""
    doc = Document(str(path))
    current_heading = ""
    for para in list(doc.paragraphs):
        style_name = para.style.name if para.style is not None else ""
        text = para.text.strip()
        if style_name == "Heading 1":
            current_heading = text
            continue
        if current_heading in delete_end_and_label_for and text in {GUIDE_END_MARKER, DRAFT_LABEL}:
            _remove_paragraph(para)
            continue
        if text == DRAFT_PLACEHOLDER and current_heading in drafts:
            student_paras = drafts[current_heading]
            para.text = student_paras[0]
            anchor = para._element
            for extra in student_paras[1:]:
                new_p = doc.add_paragraph(extra)
                anchor.addnext(new_p._element)
                anchor = new_p._element
    doc.save(str(path))


def _bump_mtime(path: Path, *, offset_seconds: float = 5.0) -> None:
    newer = time.time() + offset_seconds
    os.utime(path, (newer, newer))


# ---------------------------------------------------------------------------
# Angry Path 1: Messy writing sheet in Mac copy + bare author-year recovery
# ---------------------------------------------------------------------------


def test_e2e_angry_messy_writing_sheet_mac_copy_and_bare_citation_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Messy Mac-copy writing sheet edits + bare author-year citation recover cleanly to Stage 10."""
    module = "MOD1011AA"
    with _mcp_env(tmp_path, monkeypatch, with_mac_dir=True) as (
        writer,
        reviewer,
        app_dir,
        _mac_dir,
    ):
        seq = _new_version(writer, module)
        assert seq == f"{module}-1"
        module_title, title, topic = _write_heat_brief(module)
        sources = _seed_markdown_sources(app_dir, module, _HEAT_ROWS)

        _heat_stage1_to_3(writer, seq, module, module_title, topic)
        _complete_research_4a_4b(
            writer,
            seq,
            topic,
            sources,
            bib_look=(
                "Five academic sources annotated covering canopy, reflective roofs, "
                "permeable paving, clinics, and equitable maintenance grants."
            ),
            crit_look=(
                "Critical review confirms physical cooling requires sustained ward-level "
                "funding and linked community clinics to reduce urban heat risk equitably."
            ),
        )

        # Create writing sheet and confirm Mac deliverable copy exists.
        sheet_sections = _heat_writing_sheet_sections()
        ws_prev = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "create",
                "step": "preview",
                "title": title,
                "sections": sheet_sections,
                "word_target": "340 words",
            },
        )
        assert ws_prev["ok"] is True and ws_prev["wrote"] is False, ws_prev
        ws_save = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "create",
                "step": "save",
                "title": title,
                "sections": sheet_sections,
                "word_target": "340 words",
                "previewFingerprint": ws_prev["previewFingerprint"],
            },
        )
        assert ws_save["ok"] is True and ws_save["wrote"] is True, ws_save
        assert ws_save["mac_copy"]["copied"] is True, ws_save

        work_sheet = work_dir(seq) / WRITING_SHEET_NAME
        seq_mac = sequence_mac_deliverables_dir(seq)
        assert seq_mac is not None
        mac_sheet = seq_mac / WRITING_SHEET_NAME
        assert work_sheet.is_file() and mac_sheet.is_file()
        work_sheet_bytes_before = work_sheet.read_bytes()

        # Student edits ONLY the Mac deliverable copy (with newer mtime):
        # 1. Deletes BOTH [End section guide] and Your draft: in Canopy and Reflective Retrofits
        # 2. Leaves Transit Corridors and Surface Heat blank (untouched placeholder)
        # 3. Types a bare author-year citation (Patel, 2021) in Introduction
        clean_sections = _heat_student_sections()
        messy_sections = {
            "Introduction": [
                clean_sections["Introduction"][0].replace("[@S1; @S2]", "(Patel, 2021)")
            ],
            "Canopy and Reflective Retrofits": clean_sections["Canopy and Reflective Retrofits"],
            # "Transit Corridors and Surface Heat" intentionally omitted -> left untouched placeholder
            "Governance and Equitable Funding": clean_sections["Governance and Equitable Funding"],
            "Conclusion": clean_sections["Conclusion"],
        }
        _edit_writing_sheet_messy(
            mac_sheet,
            messy_sections,
            delete_end_and_label_for={"Canopy and Reflective Retrofits"},
        )
        _bump_mtime(mac_sheet, offset_seconds=5.0)
        assert work_sheet.read_bytes() == work_sheet_bytes_before

        # First import: prefers newer Mac copy, reports blank section, keeps messy section prose.
        imp1_prev = _call_json(
            writer,
            "essay_writing_sheet",
            {"essay_id": seq, "action": "import", "step": "preview"},
        )
        assert imp1_prev["ok"] is True and imp1_prev["wrote"] is False, imp1_prev
        assert imp1_prev["empty_sections"] == ["Transit Corridors and Surface Heat"], imp1_prev
        imp1_save = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "import",
                "step": "save",
                "previewFingerprint": imp1_prev["previewFingerprint"],
            },
        )
        assert imp1_save["ok"] is True and imp1_save["wrote"] is True, imp1_save
        assert imp1_save["empty_sections"] == ["Transit Corridors and Surface Heat"], imp1_save

        outline_md = (work_dir(seq) / "student-outline" / "writing-sheet-draft.md").read_text(
            encoding="utf-8"
        )
        assert "Dense cities face growing summer heat waves" in outline_md
        assert "Expanding street tree canopy lowered peak afternoon air temperatures" in outline_md
        for scaffold in (GUIDE_START_MARKER, GUIDE_END_MARKER, DRAFT_LABEL, DRAFT_PLACEHOLDER):
            assert scaffold not in outline_md, scaffold

        # Bare author-year citation (Patel, 2021) is refused cleanly at Stage 5 AND validate.
        stage_before = (work_dir(seq) / "tracking" / "stage.json").read_bytes()
        bad_stage5 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": outline_md},
        )
        assert bad_stage5["ok"] is False, bad_stage5
        assert bad_stage5.get("refused") in {"author-year", "source-marker"}, bad_stage5
        assert "(Patel, 2021)" in str(bad_stage5.get("found") or bad_stage5), bad_stage5
        assert (work_dir(seq) / "tracking" / "stage.json").read_bytes() == stage_before

        bad_draft = _build_draft_payload(seq, title, messy_sections)
        assert "sources" not in bad_draft
        bad_val = _call_json(
            writer,
            "essay_draft_validate",
            {"essay_id": seq, "draft": bad_draft, "step": "preview"},
        )
        assert bad_val["ok"] is False, bad_val
        assert bad_val.get("refused") in {"author-year", "source-marker"}, bad_val

        # Student fixes the Mac copy: fills the blank section and replaces (Patel, 2021) with [@S1; @S2].
        mac_doc = Document(str(mac_sheet))
        current_heading = ""
        for para in list(mac_doc.paragraphs):
            style_name = para.style.name if para.style is not None else ""
            text = para.text.strip()
            if style_name == "Heading 1":
                current_heading = text
                continue
            if "(Patel, 2021)" in para.text:
                para.text = para.text.replace("(Patel, 2021)", "[@S1; @S2]")
            elif (
                current_heading == "Transit Corridors and Surface Heat"
                and text == DRAFT_PLACEHOLDER
            ):
                para.text = clean_sections["Transit Corridors and Surface Heat"][0]
        mac_doc.save(str(mac_sheet))
        _bump_mtime(mac_sheet, offset_seconds=10.0)

        imp2_prev = _call_json(
            writer,
            "essay_writing_sheet",
            {"essay_id": seq, "action": "import", "step": "preview"},
        )
        assert imp2_prev["ok"] is True and imp2_prev["empty_sections"] == [], imp2_prev
        imp2_save = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "import",
                "step": "save",
                "previewFingerprint": imp2_prev["previewFingerprint"],
            },
        )
        assert imp2_save["ok"] is True and imp2_save["wrote"] is True, imp2_save
        assert imp2_save["empty_sections"] == [], imp2_save

        clean_outline_md = (work_dir(seq) / "student-outline" / "writing-sheet-draft.md").read_text(
            encoding="utf-8"
        )
        assert "(Patel, 2021)" not in clean_outline_md
        assert "permeable paving moderated daytime heat retention" in clean_outline_md

        # Stage 5 -> validate -> Stage 6 -> Stage 7 -> Stage 8 -> Stage 9 -> Stage 10.
        stage5_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": clean_outline_md},
        )
        assert stage5_res["ok"] is True and stage5_res["stored"] is True, stage5_res
        assert stage5_res["current"] == "6", stage5_res

        draft_v1 = _build_draft_payload(seq, title, clean_sections)
        _validate_and_save(writer, seq, draft_v1)

        constitution = (
            "The essay argues that equitable municipal heat adaptation combines tree canopy, "
            "reflective roofs, and permeable transit corridors with neighbourhood cooling "
            "centres and targeted ward funding across five Harvard sources."
        )
        _review_preview_and_save(reviewer, seq, "6", "PASS", constitution)
        _render_word_preview_and_save(writer, seq, "6")
        _stage_preview_and_save(
            writer,
            seq,
            "6",
            "Independent review passed and first-draft Word file saved.",
        )

        # Stage 7 ask -> no-change shortcut -> Stage 8 -> Stage 9 -> Stage 10.
        ask7 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "7", "step": "preview", "look": "Ready for Stage 7 check."},
        )
        assert ask7["ok"] is True and ask7["questions"], ask7
        s7_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "preview",
                "look": "No changes requested after Stage 7 review.",
                "answers": "all fine",
            },
        )
        assert s7_prev["ok"] is True and s7_prev["stored"] is False, s7_prev
        s7_save = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "save",
                "cardAction": s7_prev["cardAction"],
                "previewFingerprint": s7_prev["previewFingerprint"],
            },
        )
        assert s7_save["ok"] is True and s7_save["current"] == "8", s7_save

        _stage_preview_and_save(
            writer, seq, "8", "Minimal polish keeping student writing-sheet prose intact."
        )
        _validate_and_save(writer, seq, draft_v1)
        _render_word_preview_and_save(writer, seq, "7")

        _review_preview_and_save(reviewer, seq, "9", "PASS", constitution)
        _stage_preview_and_save(writer, seq, "9", "Final independent review passed.")
        _s10_prev, s10_save = _stage_preview_and_save(
            writer, seq, "10", "Final essay Word document verified and closed."
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq) / "output" / f"{seq}.docx",
            expected_snippets=[
                module_title,
                "Dense cities face growing summer heat waves",
                "Expanding street tree canopy lowered peak afternoon air temperatures",
                "permeable paving moderated daytime heat retention",
            ],
            expected_surnames=("Smith", "Jones", "Patel", "Chen", "Garcia"),
            forbidden_snippets=("(Patel, 2021)", GUIDE_START_MARKER, DRAFT_PLACEHOLDER),
        )


# ---------------------------------------------------------------------------
# Angry Path 2: Stage 9 reviewer FAIL -> essay_revise -> re-render -> PASS
# ---------------------------------------------------------------------------


def test_e2e_angry_stage9_reviewer_fail_revise_rerender_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stage 9 reviewer FAIL blocks Stage 9 advance until revised, re-rendered, and PASSED."""
    module = "MOD1011AA"
    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir, _mac_dir):
        seq = _new_version(writer, module)
        module_title, title, topic = _write_heat_brief(module)
        sources = _seed_markdown_sources(app_dir, module, _HEAT_ROWS)

        _heat_stage1_to_3(writer, seq, module, module_title, topic)
        _complete_research_4a_4b(
            writer,
            seq,
            topic,
            sources,
            bib_look=(
                "Five academic sources annotated covering canopy, cool roofs, "
                "permeable streets, clinics, and equitable maintenance funding."
            ),
            crit_look=(
                "Critical review confirms urban heat adaptation requires combined physical "
                "cooling and long-term maintenance grants for vulnerable wards."
            ),
        )

        sections_v1 = _heat_student_sections()
        stage5_look = "\n\n".join(f"## {h}\n\n" + "\n\n".join(ps) for h, ps in sections_v1.items())
        s5 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert s5["ok"] is True and s5["stored"] is True and s5["current"] == "6", s5

        draft_v1 = _build_draft_payload(seq, title, sections_v1)
        _validate_and_save(writer, seq, draft_v1)

        constitution = (
            "The essay argues that municipal heat adaptation reduces climate risk equitably "
            "when councils combine canopy, cool roofs, and permeable transit streets with "
            "linked community clinics and targeted ward funding across five Harvard sources."
        )
        _review_preview_and_save(reviewer, seq, "6", "PASS", constitution)
        _render_word_preview_and_save(writer, seq, "6")
        _stage_preview_and_save(writer, seq, "6", "First-draft review passed and Word saved.")

        # Stage 7 (with webCheck) -> Stage 8 -> re-validate -> Stage 7 Word render.
        ask7 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "7", "step": "preview", "look": "Ready for Stage 7."},
        )
        assert ask7["ok"] is True and ask7["questions"], ask7
        stage7_sentence = (
            "Publishing annual ward heat budgets helps residents verify that cooling upgrades "
            "reach high-risk streets first [@S5]."
        )
        s7_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "preview",
                "look": "Added one accountability sentence on annual ward heat budgets.",
                "answers": "Add a clear sentence on how residents track ward cooling budgets.",
                "edited": stage7_sentence,
                "webCheck": {"currency": True, "tone": True, "clarity": True},
            },
        )
        assert s7_prev["ok"] is True and s7_prev["stored"] is False, s7_prev
        s7_save = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "save",
                "cardAction": s7_prev["cardAction"],
                "previewFingerprint": s7_prev["previewFingerprint"],
            },
        )
        assert s7_save["ok"] is True and s7_save["current"] == "8", s7_save
        _stage_preview_and_save(writer, seq, "8", "Targeted redraft polish complete.")

        sections_v2 = {k: list(v) for k, v in sections_v1.items()}
        sections_v2["Governance and Equitable Funding"][0] += f" {stage7_sentence}"
        draft_v2 = _build_draft_payload(seq, title, sections_v2)
        _validate_and_save(writer, seq, draft_v2)
        _render_word_preview_and_save(writer, seq, "7")

        # Stage 9 reviewer returns FAIL.
        stage9_fail_notes = (
            "FAIL feedback: Governance and Equitable Funding does not explicitly explain how "
            "clinic staff coordinate heat alerts with transit shelter shade upgrades. Add one "
            "concrete sentence linking municipal clinics and shaded transit corridors before final sign-off."
        )
        _review_preview_and_save(reviewer, seq, "9", "FAIL", stage9_fail_notes)

        # Verify essay_stage(stage="9") CANNOT advance/save while Stage 9 FAIL stands.
        stage9_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "9",
                "step": "preview",
                "look": "Attempting to save stage 9 while independent review failed.",
            },
        )
        assert stage9_prev["ok"] is True, stage9_prev
        stage9_blocked = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "9",
                "step": "save",
                "look": "Attempting to save stage 9 while independent review failed.",
                "cardAction": stage9_prev["cardAction"],
                "previewFingerprint": stage9_prev["previewFingerprint"],
            },
        )
        assert stage9_blocked["ok"] is False, stage9_blocked
        assert stage9_blocked.get("refused") == "eqr", stage9_blocked
        assert stage9_blocked.get("eqr") == "FAIL", stage9_blocked
        assert stage9_blocked.get("stored") is not True, stage9_blocked
        pointer_after_fail = json.loads(
            (work_dir(seq) / "tracking" / "stage.json").read_text(encoding="utf-8")
        )
        assert pointer_after_fail["current"] == "9", pointer_after_fail
        assert "9" not in pointer_after_fail["saved"], pointer_after_fail

        # Student runs essay_revise (preview -> save) addressing Stage 9 FAIL feedback.
        revise_msg = (
            "Add one sentence in Governance and Equitable Funding linking clinic heat-alert "
            "protocols directly to shaded transit shelters [@S3; @S4]."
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

        # Update draft with post-Stage-9-FAIL revision, re-validate (omitting sources), re-render Word.
        post_stage9_sentence = (
            "Joint alert protocols allow clinic nurses to direct vulnerable commuters toward "
            "shaded bus shelters during peak heat warnings [@S3; @S4]."
        )
        sections_v3 = {k: list(v) for k, v in sections_v2.items()}
        sections_v3["Governance and Equitable Funding"][0] += f" {post_stage9_sentence}"
        draft_v3 = _build_draft_payload(seq, title, sections_v3)
        _validate_and_save(writer, seq, draft_v3)
        _render_word_preview_and_save(writer, seq, "7")

        # Stage 9 reviewer returns PASS -> confirm Stage 9 -> confirm Stage 10 (closed=True).
        _review_preview_and_save(reviewer, seq, "9", "PASS", constitution)
        _stage_preview_and_save(
            writer,
            seq,
            "9",
            "Post-revision independent review passed with clinic-transit coordination added.",
        )
        _s10_prev, s10_save = _stage_preview_and_save(
            writer,
            seq,
            "10",
            "Final Word document verified and closed after Stage 9 FAIL recovery.",
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq) / "output" / f"{seq}.docx",
            expected_snippets=[
                module_title,
                title,
                "Joint alert protocols allow clinic nurses to direct vulnerable commuters",
                "Publishing annual ward heat budgets helps residents verify",
            ],
            expected_surnames=("Smith", "Jones", "Patel", "Chen", "Garcia"),
        )


# ---------------------------------------------------------------------------
# Angry Path 3: Version 2 clone, lockChoice, paperChoice, stale FP, Stage 7 "all fine"
# ---------------------------------------------------------------------------


def test_e2e_angry_version2_clone_stale_fingerprint_and_stage7_all_fine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Version 2 clone preserves parent files, handles lock/paper choices, stale FP, and all-fine Stage 7."""
    module = "MOD1011AA"
    replacement_row = (
        "src-6",
        "novak-2025.pdf",
        "Novak, T.",
        "2025",
        "District cooling microgrids for low-income housing estates",
        "Urban Energy Equity",
        "14",
        "2",
        "51-68",
        "10.5555/urban-climate-06",
        "Shared district cooling microgrids lowered household energy burdens during heat waves.",
    )
    extra_row = (
        "src-7",
        "silva-2025.pdf",
        "Silva, D.",
        "2025",
        "Shaded commuter hubs and municipal heat resilience",
        "Journal of Transit Adaptation",
        "10",
        "1",
        "30-46",
        "10.5555/urban-climate-07",
        "Shaded commuter hubs cut afternoon heat exposure at suburban bus interchanges.",
    )

    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir, _mac_dir):
        seq1 = _new_version(writer, module)
        assert seq1 == f"{module}-1"
        module_title, title, topic = _write_heat_brief(module)
        pdf_sources = _seed_pdf_sources(app_dir, module, _HEAT_ROWS)

        stage1_look, _s2, _s3 = _heat_stage1_to_3(writer, seq1, module, module_title, topic)
        _complete_research_4a_4b(
            writer,
            seq1,
            topic,
            pdf_sources,
            bib_look=(
                "Five local PDF sources annotated covering canopy, cool roofs, "
                "permeable paving, clinics, and equitable maintenance grants."
            ),
            crit_look=(
                "Critical review confirms combined cooling measures and sustained ward funding "
                "reduce urban heat risk equitably."
            ),
        )

        # Snapshot MOD1011AA-1 persisted files before cloning.
        parent_state_before = (work_dir(seq1) / "state.json").read_bytes()
        parent_sources_before = (work_dir(seq1) / "sources.json").read_bytes()
        parent_stage_before = (work_dir(seq1) / "tracking" / "stage.json").read_bytes()

        # Clone MOD1011AA-1 -> MOD1011AA-2.
        seq2 = _new_version(writer, module, parent=seq1)
        assert seq2 == f"{module}-2"

        # Stage 1 runs fresh; Stages 2 and 3 inherit parent locks (exercise lockChoice="keep").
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

        # Exercise paperChoice (keep / drop / replace) on annotated-bibliography.
        # Keep src-1, src-2, src-3; drop src-4; replace src-5.
        for kept_src in pdf_sources[:3]:
            res_keep = _call_json(
                writer,
                "essay_stage",
                {
                    "essay_id": seq2,
                    "stage": "annotated-bibliography",
                    "paperChoice": {"paper": kept_src["doi"], "choice": "keep"},
                },
            )
            assert res_keep["ok"] is True and res_keep["choice"] == "keep", res_keep

        res_drop = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq2,
                "stage": "annotated-bibliography",
                "paperChoice": {"paper": pdf_sources[3]["doi"], "choice": "drop"},
            },
        )
        assert res_drop["ok"] is True and res_drop["choice"] == "drop", res_drop
        assert res_drop["unlisted"] is True and res_drop["file_kept"] is True, res_drop

        res_replace = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq2,
                "stage": "annotated-bibliography",
                "paperChoice": {"paper": pdf_sources[4]["doi"], "choice": "replace"},
            },
        )
        assert res_replace["ok"] is True and res_replace["choice"] == "replace", res_replace
        assert res_replace["unlisted"] is True and res_replace["file_kept"] is True, res_replace

        # Seed two replacement PDFs so Version 2 has 5 clean sources (src-1..3 + src-6 + src-7).
        new_sources = _seed_pdf_sources(app_dir, module, [replacement_row, extra_row])
        v2_sources = [*pdf_sources[:3], *new_sources]

        sum2_prev = _call_json(
            writer,
            "essay_research_summary",
            {"essay_id": seq2, "topic": topic, "step": "preview", "sources": v2_sources},
        )
        assert sum2_prev["ok"] is True, sum2_prev
        # Deliberately send a STALE previewFingerprint on confirm save -> clean "preview" refusal, zero disk mutation.
        state2_before_stale = (work_dir(seq2) / "state.json").read_bytes()
        stale_save = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq2,
                "topic": topic,
                "step": "save",
                "sources": v2_sources,
                "previewFingerprint": "0" * 64,
            },
        )
        assert stale_save["ok"] is False, stale_save
        assert stale_save.get("refused") == "preview", stale_save
        assert (work_dir(seq2) / "state.json").read_bytes() == state2_before_stale

        # Retry with the fresh previewFingerprint and succeed.
        sum2_save = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq2,
                "topic": topic,
                "step": "save",
                "sources": v2_sources,
                "previewFingerprint": sum2_prev["previewFingerprint"],
            },
        )
        assert sum2_save["ok"] is True and sum2_save["stored"] is True, sum2_save

        bib2_look = (
            "Version 2 keeps three core PDFs and brings in Novak (2025) and Silva (2025) "
            "for district cooling microgrids and shaded commuter interchanges."
        )
        _stage_preview_and_save(writer, seq2, "annotated-bibliography", bib2_look)

        # Research full + critical-review on Version 2.
        full2_prev = _call_json(
            writer,
            "essay_research_full",
            {
                "essay_id": seq2,
                "topic": topic,
                "step": "preview",
                "sources": v2_sources,
                "clarify_context": _CLARIFY_OPEN,
            },
        )
        assert full2_prev["ok"] is True, full2_prev
        full2_save = _call_json(
            writer,
            "essay_research_full",
            {
                "essay_id": seq2,
                "topic": topic,
                "step": "save",
                "sources": v2_sources,
                "clarify_context": _CLARIFY_OPEN,
                "previewFingerprint": full2_prev["previewFingerprint"],
            },
        )
        assert full2_save["ok"] is True and full2_save["stored"] is True, full2_save
        _stage_preview_and_save(
            writer,
            seq2,
            "critical-review",
            "Critical review confirms canopy, cool roofs, permeable streets, district cooling, "
            "and shaded commuter hubs cut urban heat risk equitably.",
        )

        # Check active short_ids on seq2 (S4 and S5 were dropped/replaced -> monotonic S6, S7!).
        seq2_sources_json = json.loads(
            (work_dir(seq2) / "sources.json").read_text(encoding="utf-8")
        )
        short_ids = [entry["short_id"] for entry in seq2_sources_json["entries"]]
        assert len(short_ids) == 5, short_ids
        assert "S4" not in short_ids and "S5" not in short_ids, short_ids
        cites = tuple(f"@{sid}" for sid in short_ids)
        assert len(cites) == 5

        sections_v2 = _heat_student_sections(cites=cites)
        stage5_look = "\n\n".join(f"## {h}\n\n" + "\n\n".join(ps) for h, ps in sections_v2.items())
        s5 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq2, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert s5["ok"] is True and s5["stored"] is True and s5["current"] == "6", s5

        draft_v2 = _build_draft_payload(seq2, title, sections_v2)
        _validate_and_save(writer, seq2, draft_v2)

        constitution_v2 = (
            "The essay argues that equitable municipal heat adaptation pairs tree canopy, "
            "reflective roofs, and permeable transit streets with district cooling microgrids "
            "and shaded commuter hubs across five Harvard sources."
        )
        _review_preview_and_save(reviewer, seq2, "6", "PASS", constitution_v2)
        _render_word_preview_and_save(writer, seq2, "6")
        _stage_preview_and_save(writer, seq2, "6", "Version 2 first-draft review passed.")

        # Stage 7: ask questions, then reply "all fine" OMITTING edited and OMITTING webCheck.
        ask7 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq2, "stage": "7", "step": "preview", "look": "Ready for Stage 7."},
        )
        assert ask7["ok"] is True and ask7["questions"], ask7
        s7_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq2,
                "stage": "7",
                "step": "preview",
                "look": "Student confirmed the draft is all fine with no edits needed.",
                "answers": "all fine",
            },
        )
        assert s7_prev["ok"] is True and s7_prev["stored"] is False, s7_prev
        s7_save = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq2,
                "stage": "7",
                "step": "save",
                "cardAction": s7_prev["cardAction"],
                "previewFingerprint": s7_prev["previewFingerprint"],
            },
        )
        assert s7_save["ok"] is True and s7_save["stored"] is True, s7_save
        assert s7_save["current"] == "8", s7_save

        _stage_preview_and_save(writer, seq2, "8", "Light redraft check completed with no issues.")
        _validate_and_save(writer, seq2, draft_v2)
        _render_word_preview_and_save(writer, seq2, "7")

        _review_preview_and_save(reviewer, seq2, "9", "PASS", constitution_v2)
        _stage_preview_and_save(writer, seq2, "9", "Final independent review passed on Version 2.")
        _s10_prev, s10_save = _stage_preview_and_save(
            writer, seq2, "10", "Version 2 final Word document verified and closed."
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq2) / "output" / f"{seq2}.docx",
            expected_snippets=[
                module_title,
                "Dense cities face growing summer heat waves",
            ],
            expected_surnames=("Smith", "Jones", "Patel", "Novak", "Silva"),
            forbidden_snippets=("Chen, L.", "Garcia, M."),
        )

        # Confirm MOD1011AA-1 saved files were NEVER corrupted or mutated.
        assert (work_dir(seq1) / "state.json").read_bytes() == parent_state_before
        assert (work_dir(seq1) / "sources.json").read_bytes() == parent_sources_before
        assert (work_dir(seq1) / "tracking" / "stage.json").read_bytes() == parent_stage_before


# ---------------------------------------------------------------------------
# Angry Path 4: Corrupt PDF + retracted source refusal and clean 5-source recovery
# ---------------------------------------------------------------------------


def test_e2e_angry_corrupt_pdf_and_retracted_source_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupt PDF and retracted source refuse cleanly with zero phantom sources, then recover to Stage 10."""
    module = "MOD1011AA"
    with _mcp_env(tmp_path, monkeypatch) as (writer, reviewer, app_dir, _mac_dir):
        seq = _new_version(writer, module)
        module_title, title, topic = _write_heat_brief(module)
        clean_sources = _seed_pdf_sources(app_dir, module, _HEAT_ROWS)

        _heat_stage1_to_3(writer, seq, module, module_title, topic)

        # Seed 1 corrupt/unreadable PDF and 1 retracted source alongside the 5 valid PDFs.
        upload_folder = app_dir / "uploads" / module
        corrupt_pdf = upload_folder / "corrupt-paper.pdf"
        corrupt_pdf.write_bytes(b"NOT A VALID PDF CORRUPT BYTES\x00\xff\xfe")
        corrupt_source: dict[str, Any] = {
            "id": "src-corrupt",
            "origin": "upload",
            "locator": f"uploads/{module}/corrupt-paper.pdf",
            "author": "Broken, X.",
            "year": "2022",
            "title": "Unreadable urban heat file",
            "doi": "10.5555/urban-climate-corrupt",
            "url": "https://example.org/papers/corrupt",
            "quote": "Unreadable quote.",
            "annotation": "Broken, X. (2022) examines unreadable urban heat file.",
        }

        retracted_md = upload_folder / "retracted-paper.md"
        retracted_md.write_text(
            "Fraud, Z. (2019) 'Fabricated urban heat data', Bad Journal, 4(1), pp. 1-9. "
            "doi:10.5555/urban-climate-retracted Available at: https://example.org/papers/retracted\n\n"
            "Fabricated cooling numbers claimed unreal temperature drops across urban blocks.\n",
            encoding="utf-8",
        )
        retracted_source: dict[str, Any] = {
            "id": "src-retracted",
            "origin": "upload",
            "locator": f"uploads/{module}/retracted-paper.md",
            "author": "Fraud, Z.",
            "year": "2019",
            "title": "Fabricated urban heat data",
            "container": "Bad Journal",
            "volume": "4",
            "issue": "1",
            "pages": "1-9",
            "doi": "10.5555/urban-climate-retracted",
            "url": "https://example.org/papers/retracted",
            "retracted": True,
            "retraction_doi": "10.5555/retraction-notice-99",
            "quote": "Fabricated cooling numbers claimed unreal temperature drops across urban blocks.",
            "annotation": "Fraud, Z. (2019) examines fabricated urban heat data.",
        }

        # 1. Corrupt PDF is refused cleanly at Stage 4A with no half-written sources.json.
        bad_corrupt = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq,
                "topic": topic,
                "step": "preview",
                "sources": [*clean_sources, corrupt_source],
            },
        )
        assert bad_corrupt["ok"] is False, bad_corrupt
        assert not (work_dir(seq) / "sources.json").exists()
        state_after_corrupt = json.loads((work_dir(seq) / "state.json").read_text(encoding="utf-8"))
        assert not state_after_corrupt.get("research", {}).get("summary"), state_after_corrupt

        # 2. Retracted source is refused cleanly with code "retracted-source" and no half-written sources.json.
        bad_retracted = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq,
                "topic": topic,
                "step": "preview",
                "sources": [*clean_sources, retracted_source],
            },
        )
        assert bad_retracted["ok"] is False, bad_retracted
        issue_codes = {
            item.get("code")
            for item in (bad_retracted.get("issues") or [])
            if isinstance(item, dict)
        }
        assert (
            "retracted-source" in issue_codes or bad_retracted.get("refused") == "retracted-source"
        ), bad_retracted
        assert not (work_dir(seq) / "sources.json").exists()

        # Also check Stage 4B refuses retracted source cleanly if sent directly.
        bad_retracted_full = _call_json(
            writer,
            "essay_research_full",
            {
                "essay_id": seq,
                "topic": topic,
                "step": "preview",
                "sources": [*clean_sources, retracted_source],
                "clarify_context": _CLARIFY_OPEN,
            },
        )
        assert bad_retracted_full["ok"] is False, bad_retracted_full
        full_issue_codes = {
            item.get("code")
            for item in (bad_retracted_full.get("issues") or [])
            if isinstance(item, dict)
        }
        assert "retracted-source" in full_issue_codes, bad_retracted_full

        # Drop/remove the corrupt PDF and retracted source, keep the 5 clean sources.
        corrupt_pdf.unlink()
        retracted_md.unlink()

        _complete_research_4a_4b(
            writer,
            seq,
            topic,
            clean_sources,
            bib_look=(
                "Five clean PDF sources annotated after excluding one corrupt PDF and one retracted paper."
            ),
            crit_look=(
                "Critical review confirms the five valid studies support combined physical cooling "
                "and targeted ward maintenance grants."
            ),
        )

        # Verify sources.json has ONLY the 5 clean sources (zero leftover/phantom entries).
        stored_sources = json.loads((work_dir(seq) / "sources.json").read_text(encoding="utf-8"))
        entries = stored_sources["entries"]
        assert len(entries) == 5, entries
        stored_ids = {entry.get("source_id") or entry.get("id") for entry in entries}
        assert "src-corrupt" not in stored_ids and "src-retracted" not in stored_ids, stored_ids
        assert not any(entry.get("retracted") for entry in entries), entries

        # Finish cleanly through Stage 10.
        sections = _heat_student_sections()
        stage5_look = "\n\n".join(f"## {h}\n\n" + "\n\n".join(ps) for h, ps in sections.items())
        s5 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert s5["ok"] is True and s5["stored"] is True and s5["current"] == "6", s5

        draft = _build_draft_payload(seq, title, sections)
        _validate_and_save(writer, seq, draft)

        constitution = (
            "The essay argues that equitable municipal heat adaptation combines canopy, "
            "reflective roofs, and permeable transit streets with linked community clinics "
            "and targeted ward funding across five clean Harvard sources."
        )
        _review_preview_and_save(reviewer, seq, "6", "PASS", constitution)
        _render_word_preview_and_save(writer, seq, "6")
        _stage_preview_and_save(writer, seq, "6", "First-draft review passed on clean sources.")

        ask7 = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "7", "step": "preview", "look": "Ready for Stage 7."},
        )
        assert ask7["ok"] is True and ask7["questions"], ask7
        s7_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "preview",
                "look": "Draft confirmed fine with five clean sources.",
                "answers": "all fine",
            },
        )
        assert s7_prev["ok"] is True and s7_prev["stored"] is False, s7_prev
        s7_save = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "save",
                "cardAction": s7_prev["cardAction"],
                "previewFingerprint": s7_prev["previewFingerprint"],
            },
        )
        assert s7_save["ok"] is True and s7_save["current"] == "8", s7_save

        _stage_preview_and_save(writer, seq, "8", "Light polish complete.")
        _validate_and_save(writer, seq, draft)
        _render_word_preview_and_save(writer, seq, "7")

        _review_preview_and_save(reviewer, seq, "9", "PASS", constitution)
        _stage_preview_and_save(writer, seq, "9", "Final independent review passed.")
        _s10_prev, s10_save = _stage_preview_and_save(
            writer, seq, "10", "Final essay Word document verified and closed."
        )
        assert s10_save["closed"] is True, s10_save

        _assert_valid_final_docx(
            work_dir(seq) / "output" / f"{seq}.docx",
            expected_snippets=[
                module_title,
                "Dense cities face growing summer heat waves",
            ],
            expected_surnames=("Smith", "Jones", "Patel", "Chen", "Garcia"),
            forbidden_snippets=("Broken", "Fraud", "Fabricated"),
        )
