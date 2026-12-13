"""Regression tests for Step 4a research parity and essay_intake brief routing."""

from __future__ import annotations

import ast
import base64
import io
import json
import struct
import zipfile
import zlib
from pathlib import Path

from docx import Document
from helpers import CLARIFY_OPEN, TOPIC, open_sequence, store_confirmed_question

from essay_writer.brief.assignment_gate import confirmed_question, read_assignment
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.stages.stage_run import essay_stage
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.intake import essay_intake
from essay_writer.workspace.paths import essay_dir, uploads_dir, work_dir


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_pages(pages: list[str]) -> bytes:
    """Build a minimal multi-page PDF with one content stream per page."""
    chunks = [b"%PDF-1.4\n", b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"]
    page_ids: list[int] = []
    next_id = 3
    body_objs: list[bytes] = []
    for page_text in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        lines = [line for line in page_text.splitlines() if line]
        ops = " ".join(f"({_escape(line)}) Tj" for line in lines)
        stream = f"BT /F1 12 Tf 72 720 Td {ops} ET".encode("latin-1", errors="ignore")
        content = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        body_objs.append(f"{content_id} 0 obj\n".encode() + content + b"\nendobj\n")
        body_objs.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>\nendobj\n".encode()
        )
    kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode()
    chunks.append(
        b"2 0 obj\n<< /Type /Pages /Kids ["
        + kids
        + b"] /Count "
        + str(len(page_ids)).encode()
        + b" >>\nendobj\n"
    )
    chunks.extend(body_objs)
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _write_pdf(folder: Path, name: str, pages: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(_pdf_pages(pages))
    return path


def _write_docx(
    path: Path,
    paragraphs: list[str],
    tables: list[list[list[str]]] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    for rows in tables or []:
        if not rows:
            continue
        table = doc.add_table(rows=len(rows), cols=len(rows[0]))
        for r_idx, row in enumerate(rows):
            for c_idx, cell in enumerate(row):
                table.cell(r_idx, c_idx).text = cell
    doc.save(str(path))
    return path


def _plant_search_results(seq: str, payload: dict) -> None:
    path = work_dir(seq) / "search-results.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _docx_text(payload: bytes) -> str:
    return "\n".join(p.text for p in Document(io.BytesIO(payload)).paragraphs)


# ---------------------------------------------------------------- 1. Step 4a parity


def test_research_summary_batches_all_validation_issues_in_one_preview(workspace):
    module = "URB7010"
    brief_folder = essay_dir(module)
    brief_folder.mkdir(parents=True, exist_ok=True)
    (brief_folder / "brief.md").write_text(
        "Genre: essay\nQuestion: How do urban wetlands mitigate flood peaks?\n",
        encoding="utf-8",
    )
    seq = open_sequence(module)

    _write_pdf(
        uploads_dir(module),
        "tied.pdf",
        [
            "John Smith (2020) Urban wetlands and flood peaks.\n"
            "Urban wetlands attenuate peak runoff across catchments.\n14"
        ],
    )
    _write_pdf(
        uploads_dir(module),
        "untied.pdf",
        ["Adey, P. (2021) Enrolment forms.\nThe office counted enrolment forms.\n7"],
    )
    _write_pdf(
        uploads_dir(module),
        "second.pdf",
        [
            "Lee, K. (2021) Flood peaks in urban catchments.\n"
            "Retention basins slow flood peaks during storms.\n6"
        ],
    )
    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/tied.pdf",
                    "author": "John Smith",
                    "year": "2020",
                    "title": "Urban wetlands and flood peaks",
                    "doi": "10.1000/wetlands",
                }
            ]
        },
    )

    rows = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/tied.pdf",
            "author": "M. Smith",
            "year": "2020",
            "title": "Urban wetlands and flood peaks",
            "doi": "10.1000/wetlands",
            "annotation": "Smith.",
        },
        {
            "id": "src-2",
            "origin": "upload",
            "locator": f"uploads/{module}/untied.pdf",
            "author": "Adey, P.",
            "year": "2021",
            "title": "Enrolment forms",
            "annotation": (
                'Adey reports "Fabricated quote never printed in this PDF." '
                "This paragraph adds a second sentence for shape."
            ),
        },
        {
            "id": "src-3",
            "origin": "upload",
            "locator": f"uploads/{module}/second.pdf",
            "author": "Lee, K.",
            "year": "2021",
            "title": "Flood peaks in urban catchments",
            "annotation": (
                "Lee evaluates retention basins across urban catchments on p. 99. "
                "The study helps explain peak attenuation."
            ),
        },
    ]
    claims = [
        {
            "source_id": "src-1",
            "quote": "Fabricated claim quote not in tied pdf.",
            "page": "14",
        }
    ]
    refused = essay_research_summary(seq, TOPIC, "preview", rows, claims=claims)
    assert refused["ok"] is False
    assert refused["wrote"] is False
    assert refused["invent_forbid"] == "refuse"
    codes = {item["code"] for item in refused["issues"]}
    reasons = [item["reason"] for item in refused["issues"]]
    assert "not-in-sources" in codes
    assert "annotation-prose" in codes
    assert "gathered-set" in codes
    assert any("does not match the looked-up value" in r for r in reasons), reasons
    assert any("needs full sentences" in r for r in reasons), reasons
    assert any("assignment ask" in r for r in reasons), reasons
    assert any("not an exact span" in r for r in reasons), reasons
    assert any("page 99 is not printed" in r for r in reasons), reasons
    assert any("claims[0]" in r and "not an exact span" in r for r in reasons), reasons
    assert refused["reason"] == refused["issues"][0]["reason"]
    assert refused["refused"] == refused["issues"][0]["code"]

    # Case B: clean metadata, but shared annotation paragraph + untied source batched together.
    shared = (
        "The paper examines catchment response under intense rainfall events. "
        "It provides empirical observations useful for this assignment."
    )
    rows_b = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/tied.pdf",
            "author": "John Smith",
            "year": "2020",
            "title": "Urban wetlands and flood peaks",
            "doi": "10.1000/wetlands",
            "annotation": shared,
        },
        {
            "id": "src-2",
            "origin": "upload",
            "locator": f"uploads/{module}/untied.pdf",
            "author": "Adey, P.",
            "year": "2021",
            "title": "Enrolment forms",
            "annotation": shared,
        },
    ]
    refused_b = essay_research_summary(seq, TOPIC, "preview", rows_b)
    assert refused_b["ok"] is False
    assert refused_b["refused"] == "gathered-set"
    reasons_b = [item["reason"] for item in refused_b["issues"]]
    assert any("same annotation paragraph" in r for r in reasons_b), reasons_b
    assert any("assignment ask" in r for r in reasons_b), reasons_b


def test_research_summary_reconciles_verified_lookup_initials_and_title_punctuation(workspace):
    module = "URB7011"
    seq = open_sequence(module)

    _write_pdf(
        uploads_dir(module),
        "mcdonald.pdf",
        [
            "Robert I. McDonald and Jane Doe (2020) Urban green infrastructure.\n"
            "doi:10.1000/urban-green\n"
            "Green roofs reduce runoff peaks.\n12"
        ],
    )
    _write_pdf(
        uploads_dir(module),
        "singh.pdf",
        [
            "A. K. Singh (2022) Surface water drainage.\n"
            "doi:10.1000/drainage\n"
            "Permeable pavements store storm runoff.\n8"
        ],
    )
    _write_pdf(
        uploads_dir(module),
        "manual-doi.pdf",
        [
            "Robert I. McDonald and Jane Doe (2020) "
            "Urban Green Infrastructure: Mitigating Flood Risk.\n"
            "doi:10.1000/doi-verified\n"
            "Bioswales slow surface discharge.\n5"
        ],
    )
    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/mcdonald.pdf",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban Green Infrastructure: Mitigating Flood Risk",
                    "doi": "10.1000/urban-green",
                },
                {
                    "locator": f"uploads/{module}/singh.pdf",
                    "author": "Amit Kumar Singh",
                    "year": "2022",
                    "title": "Cities' Surface-Water Drainage — A Review",
                    "doi": "10.1000/drainage",
                },
            ],
            "abstract_files": [
                {
                    "locator": f"uploads/{module}/other-abstract.md",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban Green Infrastructure: Mitigating Flood Risk",
                    "doi": "10.1000/doi-verified",
                }
            ],
        },
    )

    rows = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert I. McDonald and Jane Doe",
            "year": "2020",
            "title": "Urban green infrastructure - mitigating flood risk.",
            "doi": "10.1000/urban-green",
            "annotation": (
                "McDonald and Doe (2020) measured green roof runoff across urban sites. "
                "The study found substantial peak reduction relevant to flood policy."
            ),
        },
        {
            "id": "src-2",
            "origin": "upload",
            "locator": f"uploads/{module}/singh.pdf",
            "author": "A. K. Singh",
            "year": "2022",
            "title": "Cities’ surface water drainage: a review",
            "doi": "10.1000/drainage",
            "annotation": (
                "Singh (2022) reviewed permeable pavement installations across cities. "
                "The findings support drainage resilience planning."
            ),
        },
        {
            "id": "src-3",
            "origin": "upload",
            "locator": f"uploads/{module}/manual-doi.pdf",
            "author": "McDonald, R. I. and Doe, J.",
            "year": "2020",
            "title": "Urban green infrastructure: mitigating flood risk.",
            "doi": "10.1000/doi-verified",
            "annotation": (
                "This manually uploaded copy reports bioswale discharge observations. "
                "It provides additional evidence on urban runoff control."
            ),
        },
    ]

    preview_4a = essay_research_summary(seq, TOPIC, "preview", rows)
    assert preview_4a["ok"] is True, preview_4a
    by_loc = {item["locator"]: item for item in preview_4a["sources"]}
    assert by_loc[f"uploads/{module}/mcdonald.pdf"]["author"] == "Robert Ian McDonald and Jane Doe"
    assert (
        by_loc[f"uploads/{module}/mcdonald.pdf"]["title"]
        == "Urban Green Infrastructure: Mitigating Flood Risk"
    )
    assert by_loc[f"uploads/{module}/mcdonald.pdf"]["field_sources"]["author"] == "lookup"
    assert by_loc[f"uploads/{module}/mcdonald.pdf"]["field_sources"]["title"] == "lookup"

    assert by_loc[f"uploads/{module}/singh.pdf"]["author"] == "Amit Kumar Singh"
    assert (
        by_loc[f"uploads/{module}/singh.pdf"]["title"]
        == "Cities' Surface-Water Drainage — A Review"
    )
    assert by_loc[f"uploads/{module}/singh.pdf"]["field_sources"]["author"] == "lookup"
    assert by_loc[f"uploads/{module}/singh.pdf"]["field_sources"]["title"] == "lookup"

    assert (
        by_loc[f"uploads/{module}/manual-doi.pdf"]["author"] == "Robert Ian McDonald and Jane Doe"
    )
    assert (
        by_loc[f"uploads/{module}/manual-doi.pdf"]["title"]
        == "Urban Green Infrastructure: Mitigating Flood Risk"
    )

    # Step 4a save via previewFingerprint persists canonicalized lookup metadata in annotation.docx.
    saved_4a = essay_research_summary(
        seq, step="save", previewFingerprint=preview_4a["previewFingerprint"]
    )
    assert saved_4a["ok"] is True, saved_4a
    assert saved_4a["stored"] is True
    ann_text = _docx_text(base64.b64decode(saved_4a["delivery"]["annotation"]["docx_base64"]))
    assert "Urban Green Infrastructure: Mitigating Flood Risk" in ann_text
    assert "Cities' Surface-Water Drainage — A Review" in ann_text

    # Step 4b also accepts the exact same verified title punctuation/casing forms.
    preview_4b = essay_research_full(seq, TOPIC, "preview", rows[:2], clarify_context=CLARIFY_OPEN)
    assert preview_4b["ok"] is True, preview_4b
    by_loc_4b = {item["locator"]: item for item in preview_4b["sources"]}
    assert (
        by_loc_4b[f"uploads/{module}/mcdonald.pdf"]["title"]
        == "Urban Green Infrastructure: Mitigating Flood Risk"
    )


def test_research_summary_strictly_refuses_bad_authors_titles_conflicting_doi_and_unmatched(
    workspace,
):
    module = "URB7012"
    seq = open_sequence(module)

    _write_pdf(
        uploads_dir(module),
        "mcdonald.pdf",
        ["Robert I. McDonald and Jane Doe (2020) Urban water risks.\ndoi:10.1000/urban-water\n12"],
    )
    _write_pdf(
        uploads_dir(module),
        "unmatched.pdf",
        ["J. Smith (2021) Local working paper.\n4"],
    )
    _plant_search_results(
        seq,
        {
            "pdf_files": [
                {
                    "locator": f"uploads/{module}/mcdonald.pdf",
                    "author": "Robert Ian McDonald and Jane Doe",
                    "year": "2020",
                    "title": "Urban Green Infrastructure: Mitigating Flood Risk",
                    "doi": "10.1000/urban-water",
                }
            ]
        },
    )

    refusal_cases = [
        # Mismatched surname
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert I. McDaniel and Jane Doe",
            "year": "2020",
            "title": "Urban Green Infrastructure: Mitigating Flood Risk",
            "doi": "10.1000/urban-water",
        },
        # Wrong middle initial
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert X. McDonald and Jane Doe",
            "year": "2020",
            "title": "Urban Green Infrastructure: Mitigating Flood Risk",
            "doi": "10.1000/urban-water",
        },
        # Different author count
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert I. McDonald",
            "year": "2020",
            "title": "Urban Green Infrastructure: Mitigating Flood Risk",
            "doi": "10.1000/urban-water",
        },
        # Reordered authors
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Jane Doe and Robert I. McDonald",
            "year": "2020",
            "title": "Urban Green Infrastructure: Mitigating Flood Risk",
            "doi": "10.1000/urban-water",
        },
        # Conflicting DOI (must refuse even when author/title would otherwise reconcile)
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert I. McDonald and Jane Doe",
            "year": "2020",
            "title": "Urban green infrastructure - mitigating flood risk.",
            "doi": "10.1000/wrong-doi",
        },
        # Substantively different title
        {
            "locator": f"uploads/{module}/mcdonald.pdf",
            "author": "Robert Ian McDonald and Jane Doe",
            "year": "2020",
            "title": "Urban Green Infrastructure: Policy Guide",
            "doi": "10.1000/urban-water",
        },
        # Unmatched work with unprinted expanded author
        {
            "locator": f"uploads/{module}/unmatched.pdf",
            "author": "John Smith",
            "year": "2021",
            "title": "Local working paper",
        },
        # Unmatched work with altered title not in file
        {
            "locator": f"uploads/{module}/unmatched.pdf",
            "author": "J. Smith",
            "year": "2021",
            "title": "Local working paper: extended",
        },
    ]

    for idx, case in enumerate(refusal_cases):
        row = {"id": f"src-bad-{idx}", "origin": "upload", **case}
        res = essay_research_summary(seq, TOPIC, "preview", [row])
        assert res["ok"] is False, (idx, case, res)
        assert res["refused"] == "not-in-sources", (idx, res)
        assert res["stored"] is False


def test_research_summary_save_reuses_preview_fingerprint_and_guards_integrity(workspace):
    module = "URB7013"
    seq = open_sequence(module)
    store_confirmed_question(seq, "How do chokepoints constrain flows?")
    pdf_path = _write_pdf(
        uploads_dir(module),
        "smith.pdf",
        ["Smith, J. (2020) Chokepoints and crude.\nThe Strait handles a large share of flows.\n14"],
    )
    annotation = (
        "Smith (2020) examined crude shipments through maritime chokepoints. "
        'The study reports "The Strait handles a large share of flows." '
        "This finding directly supports the essay question."
    )
    rows = [
        {
            "id": "src-1",
            "origin": "upload",
            "locator": f"uploads/{module}/smith.pdf",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "quote": "The Strait handles a large share of flows.",
            "annotation": annotation,
        }
    ]
    claims = [
        {
            "source_id": "src-1",
            "quote": "The Strait handles a large share of flows.",
            "page": "14",
        }
    ]

    preview = essay_research_summary(seq, TOPIC, "preview", rows, claims=claims)
    assert preview["ok"] is True, preview
    fp = preview["previewFingerprint"]
    assert isinstance(fp, str) and len(fp) == 64

    # Wrong previewFingerprint must be refused.
    wrong_fp = essay_research_summary(seq, step="save", previewFingerprint="0" * 64)
    assert wrong_fp["ok"] is False
    assert wrong_fp["refused"] == "preview"
    assert wrong_fp["stored"] is False

    # Mismatched topic with valid previewFingerprint must be refused.
    wrong_topic = essay_research_summary(seq, "Different topic", "save", previewFingerprint=fp)
    assert wrong_topic["ok"] is False
    assert wrong_topic["refused"] == "preview"
    assert wrong_topic["stored"] is False

    # Changed optional gate field with valid previewFingerprint must be refused.
    wrong_opt = essay_research_summary(
        seq,
        TOPIC,
        "save",
        exclude_section_ids=["other-section"],
        previewFingerprint=fp,
    )
    assert wrong_opt["ok"] is False
    assert wrong_opt["refused"] == "preview"
    assert wrong_opt["stored"] is False

    # Omitting topic, sources, and claims on save succeeds via previewFingerprint.
    saved = essay_research_summary(seq, step="save", previewFingerprint=fp)
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert "clarify_context" not in saved
    assert saved["topic"] == TOPIC
    assert saved["delivery"]["annotation"]["deliver"] == "chat"
    assert "download_list" in saved["delivery"]
    assert "links" in saved["delivery"]
    assert "papers_zip" in saved["delivery"]
    ann_bytes = base64.b64decode(saved["delivery"]["annotation"]["docx_base64"])
    assert "Chokepoints and crude" in _docx_text(ann_bytes)
    assert "directly supports the essay question" in _docx_text(ann_bytes)
    archive = zipfile.ZipFile(work_dir(seq) / "output" / "papers.zip")
    assert archive.namelist() == ["smith.pdf"]

    # Replaying an already-consumed previewFingerprint must be refused.
    replay = essay_research_summary(seq, step="save", previewFingerprint=fp)
    assert replay["ok"] is False
    assert replay["refused"] == "preview"
    assert replay["stored"] is False

    # Changing the PDF on disk after preview invalidates fingerprint-only save.
    preview2 = essay_research_summary(seq, TOPIC, "preview", rows, claims=claims)
    assert preview2["ok"] is True, preview2
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2020) Chokepoints and crude.\n"
                "The Strait handles a large share of flows.\n"
                "Modified after preview.\n14"
            ]
        )
    )
    stale = essay_research_summary(
        seq,
        step="save",
        previewFingerprint=preview2["previewFingerprint"],
    )
    assert stale["ok"] is False
    assert stale["refused"] == "preview"
    assert stale["stored"] is False
    assert "changed" in stale["reason"].casefold()

    # Full-argument save remains backward compatible.
    pdf_path.write_bytes(
        _pdf_pages(
            [
                "Smith, J. (2020) Chokepoints and crude.\n"
                "The Strait handles a large share of flows.\n14"
            ]
        )
    )
    preview3 = essay_research_summary(seq, TOPIC, "preview", rows, claims=claims)
    assert preview3["ok"] is True, preview3
    saved_full = essay_research_summary(
        seq,
        TOPIC,
        "save",
        rows,
        claims=claims,
        previewFingerprint=preview3["previewFingerprint"],
    )
    assert saved_full["ok"] is True, saved_full
    assert saved_full["stored"] is True


# ---------------------------------------------------------------- 2. essay_intake brief routing


def test_intake_routes_named_markdown_and_text_briefs_to_brief_md(workspace, monkeypatch):
    monkeypatch.setattr(
        "essay_writer.research.search._get_json", lambda url, headers=None: {"results": []}
    )
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)

    md_brief = (
        "Module code: URB7010\n"
        "Genre: essay\n\n"
        "## Essay Question\n"
        "Critically evaluate how urban green infrastructure mitigates surface-water flood risk.\n\n"
        "## Word Count\n"
        "2,500 words (+/- 10%).\n\n"
        "## Mark Scheme\n"
        "| Criterion | Pass (50-59%) | Distinction (70-100%) |\n"
        "| --- | --- | --- |\n"
        "| Argument | Basic thesis | Original, rigorous argument |\n"
    )
    (loose / "URB7010-assignment-brief.md").write_text(md_brief, encoding="utf-8")

    preview = essay_intake("URB7010-assignment-brief.md", "preview", "URB7010")
    assert preview["ok"] is True, preview
    assert preview["kind"] == "brief"
    assert preview["wrote"] is False
    assert not (essay_dir("URB7010") / "brief.md").exists()

    saved = essay_intake("URB7010-assignment-brief.md", "save", "URB7010")
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved["kind"] == "brief"
    assert saved["path"] == "Essay-writer/URB7010/brief.md"
    assert saved["brief_path"] == "Essay-writer/URB7010/brief.md"
    assert (essay_dir("URB7010") / "brief.md").is_file()
    assert not (loose / "URB7010-assignment-brief.md").exists()

    seq = open_sequence("URB7010")
    assert (
        confirmed_question(seq)
        == "Critically evaluate how urban green infrastructure mitigates surface-water flood risk."
    )
    req = read_assignment(seq)
    assert req["format"] == "essay"
    assert req["mark_scheme"] is True
    assert req["highest_band"] == "70-100"

    # essay_search and essay_stage immediately recognize the confirmed question and rubric.
    search_preview = essay_dig(seq, "urban green infrastructure flood risk", "preview")
    assert search_preview["ok"] is True, search_preview
    stage_note = "\n".join(basics_pass_lines(seq)) + "\nInitial brief check complete."
    stage_preview = essay_stage(seq, "1", "preview", stage_note)
    assert stage_preview["ok"] is True, stage_preview

    # Plain-text brief with module prefix.
    txt_brief = (
        "Module: CS101\n"
        "Format: essay\n"
        "Question: Compare Paxos and Raft consensus protocols for replicated state machines.\n"
        "Word count: 2,000 words.\n"
    )
    (loose / "CS101-brief.txt").write_text(txt_brief, encoding="utf-8")
    txt_preview = essay_intake("CS101-brief.txt", "preview", "CS101")
    assert txt_preview["ok"] is True, txt_preview
    assert txt_preview["kind"] == "brief"
    txt_saved = essay_intake("CS101-brief.txt", "save", "CS101")
    assert txt_saved["ok"] is True, txt_saved
    assert txt_saved["kind"] == "brief"
    assert txt_saved["path"] == "Essay-writer/CS101/brief.md"
    assert (essay_dir("CS101") / "brief.md").is_file()
    cs_seq = open_sequence("CS101")
    assert (
        confirmed_question(cs_seq)
        == "Compare Paxos and Raft consensus protocols for replicated state machines."
    )


def test_intake_extracts_docx_and_pdf_briefs_to_brief_md(workspace):
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)

    # 1. Word (.docx) assignment brief with tabular metadata and rubric.
    _write_docx(
        loose / "assignment-brief.docx",
        [
            "Module Code: ECON3042",
            "Task:",
            "Evaluate fiscal multipliers in small open economies using empirical studies.",
            "Word Count: 3,000 words (+/- 10%)",
        ],
        tables=[
            [
                ["Assessment Type", "Individual report"],
            ],
            [
                ["Item/Criteria", "1st (80-100%)", "2:1 (60-69%)", "Pass (50-59%)"],
                ["Analysis", "Original critical synthesis", "Clear analysis", "Basic overview"],
            ],
        ],
    )
    docx_preview = essay_intake("assignment-brief.docx", "preview", "ECON3042")
    assert docx_preview["ok"] is True, docx_preview
    assert docx_preview["kind"] == "brief"
    assert docx_preview["wrote"] is False
    assert not (essay_dir("ECON3042") / "brief.md").exists()

    docx_saved = essay_intake("assignment-brief.docx", "save", "ECON3042")
    assert docx_saved["ok"] is True, docx_saved
    assert docx_saved["kind"] == "brief"
    assert docx_saved["path"] == "Essay-writer/ECON3042/brief.md"
    assert docx_saved["brief_path"] == "Essay-writer/ECON3042/brief.md"
    assert docx_saved["original_path"] == "uploads/ECON3042/assignment-brief.docx"
    assert (essay_dir("ECON3042") / "brief.md").is_file()
    assert (uploads_dir("ECON3042") / "assignment-brief.docx").is_file()
    assert not (loose / "assignment-brief.docx").exists()

    econ_seq = open_sequence("ECON3042")
    econ_req = read_assignment(econ_seq)
    assert econ_req["format"] == "report"
    assert (
        confirmed_question(econ_seq)
        == "Evaluate fiscal multipliers in small open economies using empirical studies."
    )
    assert econ_req["mark_scheme"] is True
    assert econ_req["highest_band"] == "80-100"

    # 2. Multi-page PDF assignment brief (including an indicative reading DOI on page 2).
    _write_pdf(
        loose,
        "module-brief.pdf",
        [
            "Module Code: HIST301\n"
            "Assessment Type: Essay\n"
            "Word Count: 2,500 words (+/- 10%)\n"
            "Question: How did municipal water reforms reshape nineteenth-century public health?\n",
            "Mark Scheme\n"
            "Distinction (70-100): rigorous argument grounded in primary evidence.\n"
            "Pass (50-59): adequate historical summary.\n"
            "Indicative Reading\n"
            "Smith, J. (2019) Municipal sanitation. doi:10.1000/sanitation\n",
        ],
    )
    pdf_preview = essay_intake("module-brief.pdf", "preview", "HIST301")
    assert pdf_preview["ok"] is True, pdf_preview
    assert pdf_preview["kind"] == "brief"
    assert pdf_preview["summary"]["current_words"] > 0
    assert pdf_preview["wrote"] is False
    assert not (essay_dir("HIST301") / "brief.md").exists()

    pdf_saved = essay_intake("module-brief.pdf", "save", "HIST301")
    assert pdf_saved["ok"] is True, pdf_saved
    assert pdf_saved["kind"] == "brief"
    assert pdf_saved["path"] == "Essay-writer/HIST301/brief.md"
    assert pdf_saved["brief_path"] == "Essay-writer/HIST301/brief.md"
    assert pdf_saved["original_path"] == "uploads/HIST301/module-brief.pdf"
    assert (essay_dir("HIST301") / "brief.md").is_file()
    assert (uploads_dir("HIST301") / "module-brief.pdf").is_file()
    assert not (loose / "module-brief.pdf").exists()

    # 3. Content-detected PDF brief without "brief" in the filename also populates brief.md.
    _write_pdf(
        loose,
        "CW1_2026.pdf",
        [
            "Module Code: MATH201\n"
            "Assessment Type: Essay\n"
            "Word Count: 2,000 words (+/- 10%)\n"
            "Question: Evaluate numerical stability in stiff differential equation solvers.\n"
        ],
    )
    cw_preview = essay_intake("CW1_2026.pdf", "preview", "MATH201")
    assert cw_preview["ok"] is True, cw_preview
    assert cw_preview["kind"] == "brief"
    cw_saved = essay_intake("CW1_2026.pdf", "save", "MATH201")
    assert cw_saved["ok"] is True, cw_saved
    assert cw_saved["path"] == "Essay-writer/MATH201/brief.md"
    math_seq = open_sequence("MATH201")
    assert (
        confirmed_question(math_seq)
        == "Evaluate numerical stability in stiff differential equation solvers."
    )

    hist_seq = open_sequence("HIST301")
    assert (
        confirmed_question(hist_seq)
        == "How did municipal water reforms reshape nineteenth-century public health?"
    )
    hist_req = read_assignment(hist_seq)
    assert hist_req["format"] == "essay"
    assert hist_req["mark_scheme"] is True
    assert hist_req["highest_band"] == "Distinction"
    listed = essay_originals(hist_seq, "list")
    assert any(item["name"] == "brief.md" for item in listed["brief"])


def test_intake_never_misclassifies_research_papers_or_policy_briefs_as_brief_md(workspace):
    module = "URB7020"
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)

    _write_pdf(
        loose,
        "mcdonald-2020-urban-water.pdf",
        [
            "Global Urban Water Risk Assessment\n"
            "Robert I. McDonald, Jane Doe\n"
            "Corresponding author: example@example.org\n"
            "doi:10.1000/urban-water\n"
            "Abstract\n"
            "This study addresses the research question of how urban rivers buffer storm peaks.\n",
            "1. Introduction\n"
            "Water security assessments require consistent evaluation criteria.\n"
            "References\n"
            "Smith, J. (2019) Catchment hydrology. Water Research, 12(3), pp. 1-12.\n",
        ],
    )
    _write_pdf(
        loose,
        "oecd-policy-brief-2023.pdf",
        [
            "OECD Policy Brief\n"
            "Urban Flood Resilience in Metropolitan Regions\n"
            "Executive Summary\n"
            "This policy brief outlines financing options for green infrastructure.\n"
        ],
    )
    _write_pdf(
        loose,
        "smith-2021-brief-report.pdf",
        [
            "Brief Report\n"
            "Transit Pricing and Congestion\n"
            "Abstract\n"
            "We evaluate peak-hour congestion charges across three corridors.\n"
            "References\n"
            "Lee, K. (2018) Urban tolls. Transport Policy, 44, pp. 10-18.\n"
        ],
    )
    _write_pdf(
        loose,
        "working-paper-2022.pdf",
        [
            "Working Paper 42\n"
            "Drainage Basins and Municipal Finance\n"
            "Abstract\n"
            "We analyse capital allocation across twenty municipal water districts.\n"
            "References\n"
            "Patel, A. (2020) Public utilities. Urban Studies, 57(4), pp. 200-215.\n"
        ],
    )
    (loose / "reading-notes.md").write_text(
        "# Reading Notes\n\nSummary of coastal adaptation literature.\n",
        encoding="utf-8",
    )

    for filename in (
        "mcdonald-2020-urban-water.pdf",
        "oecd-policy-brief-2023.pdf",
        "smith-2021-brief-report.pdf",
        "working-paper-2022.pdf",
        "reading-notes.md",
    ):
        preview = essay_intake(filename, "preview", module)
        assert preview["ok"] is True, (filename, preview)
        assert preview["kind"] == "supporting", (filename, preview)
        saved = essay_intake(filename, "save", module)
        assert saved["ok"] is True, (filename, saved)
        assert saved["kind"] == "supporting", (filename, saved)
        assert saved["path"].startswith(f"uploads/{module}/"), (filename, saved)
        assert (uploads_dir(module) / filename).is_file(), filename

    assert not (essay_dir(module) / "brief.md").exists()


def test_intake_preserves_existing_brief_md_unless_explicitly_targeted(workspace):
    module = "URB7030"
    original_brief = "Genre: essay\nQuestion: Original confirmed question?\n"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(original_brief, encoding="utf-8")

    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "URB7030-assignment-brief.md").write_text(
        "Genre: essay\nQuestion: Second brief that must not overwrite?\n",
        encoding="utf-8",
    )
    _write_pdf(
        loose,
        "module-brief.pdf",
        ["Module Code: URB7030\nQuestion: PDF brief that must not overwrite?\n"],
    )

    for filename in ("URB7030-assignment-brief.md", "module-brief.pdf"):
        preview = essay_intake(filename, "preview", module)
        assert preview["ok"] is True, preview
        assert preview["kind"] == "supporting", preview
        saved = essay_intake(filename, "save", module)
        assert saved["ok"] is True, saved
        assert saved["kind"] == "supporting"
        assert saved["path"] == f"uploads/{module}/{filename}"

    assert (folder / "brief.md").read_text(encoding="utf-8") == original_brief

    # Explicit brief.md still replaces brief.md per existing intake conventions.
    replacement = "Genre: essay\nQuestion: Explicitly replaced question?\n"
    (loose / "brief.md").write_text(replacement, encoding="utf-8")
    explicit_preview = essay_intake("brief.md", "preview", module)
    assert explicit_preview["ok"] is True
    assert explicit_preview["kind"] == "brief"
    explicit_saved = essay_intake("brief.md", "save", module)
    assert explicit_saved["ok"] is True
    assert explicit_saved["kind"] == "brief"
    assert (folder / "brief.md").read_text(encoding="utf-8") == replacement


def test_intake_brief_routing_enforces_path_confinement_and_toctou_guard(workspace):
    module = "URB7040"
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)

    # Path traversal refused with plain-English reason and next step.
    traversal = essay_intake("../URB7040-assignment-brief.md", "preview", module)
    assert traversal["ok"] is False
    assert traversal["refused"] == "intake"
    assert traversal["wrote"] is False
    assert traversal["stored"] is False
    assert "escapes" in traversal["reason"].casefold()
    assert isinstance(traversal.get("next"), str) and traversal["next"].strip()
    assert "loose/" in traversal["next"]

    # Malformed module code refused with plain-English reason and next step.
    (loose / "URB7040-assignment-brief.md").write_text(
        "Module code: URB7040\nQuestion: How do wetlands store floodwater?\n",
        encoding="utf-8",
    )
    for bad_mod in (
        essay_intake("URB7040-assignment-brief.md", "preview", "../EVIL"),
        essay_intake("URB7040-assignment-brief.md", "preview", "../EVIL", create=True),
    ):
        assert bad_mod["ok"] is False
        assert bad_mod["refused"] == "essay-id"
        assert bad_mod["wrote"] is False
        assert bad_mod["stored"] is False
        assert isinstance(bad_mod.get("reason"), str) and bad_mod["reason"].strip()
        assert "module code" in bad_mod["reason"].casefold()
        assert isinstance(bad_mod.get("next"), str) and bad_mod["next"].strip()
        assert "module code" in bad_mod["next"].casefold()

    # Symlink escaping loose/ and absolute path refused with plain-English next step.
    outside = workspace / "outside-brief.md"
    outside.write_text("Question: Outside secret?\n", encoding="utf-8")
    link = loose / "linked-brief.md"
    link.symlink_to(outside)
    sym = essay_intake("linked-brief.md", "preview", module)
    assert sym["ok"] is False
    assert sym["refused"] == "intake"
    assert sym["wrote"] is False
    assert sym["stored"] is False
    assert "escapes" in sym["reason"].casefold()
    assert isinstance(sym.get("next"), str) and sym["next"].strip()
    assert "loose/" in sym["next"]

    abs_path = essay_intake(str(outside.resolve()), "preview", module)
    assert abs_path["ok"] is False
    assert abs_path["refused"] == "intake"
    assert abs_path["wrote"] is False
    assert abs_path["stored"] is False
    assert "absolute" in abs_path["reason"].casefold()
    assert isinstance(abs_path.get("next"), str) and abs_path["next"].strip()
    assert "loose/" in abs_path["next"]

    # Photo filed with create=True refused as intake with a plain-English next step.
    def _png_chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + _png_chunk(b"IEND", b"")
    )
    (loose / "notes-photo.png").write_bytes(png_bytes)
    photo_create = essay_intake("notes-photo.png", "preview", "../EVIL", create=True)
    assert photo_create["ok"] is False
    assert photo_create["refused"] == "intake"
    assert photo_create["wrote"] is False
    assert photo_create["stored"] is False
    assert isinstance(photo_create.get("reason"), str) and photo_create["reason"].strip()
    assert isinstance(photo_create.get("next"), str) and photo_create["next"].strip()

    # TOCTOU: if brief.md appears between preview and save, save refuses without clobbering.
    preview = essay_intake("URB7040-assignment-brief.md", "preview", module)
    assert preview["ok"] is True
    assert preview["kind"] == "brief"
    brief_path = essay_dir(module) / "brief.md"
    brief_path.write_text("Genre: essay\nQuestion: Planted before save?\n", encoding="utf-8")

    refused = essay_intake("URB7040-assignment-brief.md", "save", module)
    assert refused["ok"] is False
    assert refused["refused"] == "preview"
    assert (
        brief_path.read_text(encoding="utf-8") == "Genre: essay\nQuestion: Planted before save?\n"
    )


def test_every_intake_refusal_includes_plain_english_next():
    intake_path = (
        Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "workspace" / "intake.py"
    )
    tree = ast.parse(intake_path.read_text(encoding="utf-8"))
    refuse_calls: list[ast.Call] = []
    missing_next: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name != "refuse":
            continue
        refuse_calls.append(node)
        next_kw = next((kw for kw in node.keywords if kw.arg == "next"), None)
        if next_kw is None:
            missing_next.append(node.lineno)
            continue
        val = next_kw.value
        if isinstance(val, ast.Constant):
            if not isinstance(val.value, str) or not val.value.strip():
                missing_next.append(node.lineno)
        elif isinstance(val, ast.JoinedStr):
            has_text = any(
                isinstance(part, ast.Constant)
                and isinstance(part.value, str)
                and bool(part.value.strip())
                for part in val.values
            )
            if not has_text:
                missing_next.append(node.lineno)
        else:
            missing_next.append(node.lineno)

    assert len(refuse_calls) >= 20
    assert missing_next == [], f"refuse() calls in intake.py missing next=: {missing_next}"


def test_intake_classifies_diary_briefs_and_keeps_unrelated_diary_notes_as_supporting(workspace):
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)

    # 1. diary_brief.pdf classifies as brief even with minimal body prose (filename context token).
    _write_pdf(
        loose,
        "diary_brief.pdf",
        ["Reflect on four studio workshops using theory and evidence.\n"],
    )
    pdf_prev = essay_intake("diary_brief.pdf", "preview", "DIA7020")
    assert pdf_prev["ok"] is True, pdf_prev
    assert pdf_prev["kind"] == "brief", pdf_prev

    # 2. reflective_diary.md containing a diary assignment brief classifies as brief.
    (loose / "reflective_diary.md").write_text(
        "Assignment title: Individual reflective diary\n"
        "Aim: Understand sustainability in practice by reflecting on your own decisions.\n"
        "Assignment task: Write four entries analysing one decision per entry with theory.\n",
        encoding="utf-8",
    )
    md_prev = essay_intake("reflective_diary.md", "preview", "DIA7021")
    assert md_prev["ok"] is True, md_prev
    assert md_prev["kind"] == "brief", md_prev

    # 3. Negative guard: unrelated supporting diary/reflection notes stay supporting.
    (loose / "diary_notes.md").write_text(
        "# Diary Notes\n\nToday I observed the seminar discussion and wrote down three takeaways.\n",
        encoding="utf-8",
    )
    (loose / "reflection_jottings.md").write_text(
        "Aim: capture quick thoughts after the lecture.\nNo rubric or assignment headings here.\n",
        encoding="utf-8",
    )
    for note_name in ("diary_notes.md", "reflection_jottings.md"):
        note_prev = essay_intake(note_name, "preview", "DIA7022")
        assert note_prev["ok"] is True, (note_name, note_prev)
        assert note_prev["kind"] == "supporting", (note_name, note_prev)


def test_intake_brief_next_survives_hide_curtain_and_hashes_existing_brief_in_fingerprint(
    workspace,
):
    from essay_writer.tool_reply import hide_curtain

    module = "CUR7010"
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    brief_body = (
        f"Module code: {module}\n"
        "Genre: essay\n"
        "Question: How do port investments shape corridor resilience?\n"
        "Word count: 2,000 words.\n"
    )
    (loose / f"{module}-assignment-brief.md").write_text(brief_body, encoding="utf-8")

    # 1. Both preview and save next strings must survive hide_curtain() untouched.
    prev = essay_intake(f"{module}-assignment-brief.md", "preview", module)
    assert prev["ok"] is True, prev
    assert prev["kind"] == "brief"
    assert hide_curtain(prev["next"]) == prev["next"], prev["next"]
    assert "Essay-writer/" not in prev["next"]

    saved = essay_intake(f"{module}-assignment-brief.md", "save", module)
    assert saved["ok"] is True, saved
    assert hide_curtain(saved["next"]) == saved["next"], saved["next"]
    assert "Essay-writer/" not in saved["next"]

    # 2. Replacing an existing brief.md must invalidate preview if brief.md changes before Confirm.
    brief_path = essay_dir(module) / "brief.md"
    assert brief_path.is_file()
    (loose / "brief.md").write_text(
        f"Module code: {module}\nGenre: essay\nQuestion: Replacement question?\n",
        encoding="utf-8",
    )
    rep_prev = essay_intake("brief.md", "preview", module)
    assert rep_prev["ok"] is True, rep_prev
    assert rep_prev["kind"] == "brief"

    # Modify the existing brief.md between Preview and Confirm.
    modified = f"Module code: {module}\nGenre: essay\nQuestion: Edited mid-confirm!\n"
    brief_path.write_text(modified, encoding="utf-8")

    stale = essay_intake("brief.md", "save", module)
    assert stale["ok"] is False, stale
    assert stale["refused"] == "preview"
    assert brief_path.read_text(encoding="utf-8") == modified


def test_intake_rejects_symlinked_loose_dir_and_skips_dangling_symlinks(workspace, tmp_path):
    from essay_writer.workspace.intake import (
        _photo_pair,
        _unique,
        essay_unassigned_collect,
    )

    # 1. _unique and _photo_pair must skip dangling symlinks.
    target_dir = uploads_dir("SYM7010")
    target_dir.mkdir(parents=True, exist_ok=True)
    dangling_target = tmp_path / "does-not-exist-secret.txt"
    (target_dir / "notes.md").symlink_to(dangling_target)
    assert _unique(target_dir, "notes.md") == target_dir / "notes-2.md"

    (target_dir / "scan.png.txt").symlink_to(dangling_target)
    img_dest, txt_dest = _photo_pair(target_dir, "scan.png")
    assert img_dest == target_dir / "scan-2.png"
    assert txt_dest == target_dir / "scan-2.png.txt"

    # 2. Symlinked loose/ holding dir must be refused by essay_intake and essay_unassigned_collect.
    real_outside = tmp_path / "outside-loose"
    real_outside.mkdir()
    (real_outside / "note.md").write_text("Outside note\n", encoding="utf-8")
    loose = workspace / "loose"
    if loose.exists():
        import shutil

        shutil.rmtree(loose)
    loose.symlink_to(real_outside)

    intake_ref = essay_intake("note.md", "preview", "SYM7010")
    assert intake_ref["ok"] is False, intake_ref
    assert intake_ref["refused"] == "intake"
    assert intake_ref["wrote"] is False

    collect_ref = essay_unassigned_collect("preview")
    assert collect_ref["ok"] is False, collect_ref
    assert collect_ref["refused"] == "intake"
    assert collect_ref["wrote"] is False
